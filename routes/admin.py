"""Admin API (/api/admin/*): dashboard, library management, uploads, jobs, users, tokens, settings, audit, stats, import,
and the contribution review queue. Every endpoint is admin-only; every mutating action is audited."""
from __future__ import annotations

import os
import secrets
import uuid
from pathlib import Path

from flask import Blueprint, g, jsonify, request

import auth
import core
import workers
from auth import admin_required
from core import ApiError, body, cfg, clean_str, db, gs, jdump, jload, now, sha256_hex, to_int
from routes import common
from routes.library import build_track_query

bp = Blueprint("admin", __name__)

CHUNK_SIZE = 5 * 1024 * 1024
MAX_CHUNK = 16 * 1024 * 1024
UPLOAD_TTL = 24 * 3600
BULK_MAX = 500
TRACK_STATUSES = ("processing", "draft", "published", "failed")


def _uid():
    return g.user["id"]


def _audit(_action, _target=None, **detail):
    core.audit(db(), _action, _target, detail, user_id=_uid())


def _need(row, what="Item"):
    if not row:
        raise ApiError(404, "not_found", f"{what} not found.")
    return row


def _bad(msg, code="bad_value"):
    raise ApiError(422, code, msg)


def _page():
    return core.page_args(50, 200)


# =========================================================================== dashboard
@bp.get("/api/admin/dashboard")
@admin_required
def dashboard():
    d, c = db(), cfg()
    by_status = {s: 0 for s in TRACK_STATUSES}
    for r in d.q("SELECT status, COUNT(*) n FROM tracks WHERE deleted_at IS NULL GROUP BY status"):
        by_status[r["status"]] = r["n"]
    jobs = {s: 0 for s in ("queued", "running", "done", "failed", "cancelled")}
    for r in d.q("SELECT state, COUNT(*) n FROM upload_jobs GROUP BY state"):
        jobs[r["state"]] = r["n"]
    storage = d.one("SELECT COALESCE(SUM(size),0) s FROM track_files WHERE kind!='cache'")["s"]
    cache = d.one("SELECT COALESCE(SUM(size),0) s FROM track_files WHERE kind='cache'")["s"]
    t = now()
    return jsonify(
        tracks=by_status, tracks_total=sum(by_status.values()),
        deleted_tracks=d.one("SELECT COUNT(*) n FROM tracks WHERE deleted_at IS NOT NULL")["n"],
        albums=d.one("SELECT COUNT(*) n FROM albums")["n"], artists=d.one("SELECT COUNT(*) n FROM artists")["n"],
        users=d.one("SELECT COUNT(*) n FROM users")["n"],
        active_users_7d=d.one("SELECT COUNT(DISTINCT user_id) n FROM play_history WHERE ts>=?", (t - 7 * 86400,))["n"],
        plays_7d=d.one("SELECT COUNT(*) n FROM play_history WHERE ts>=?", (t - 7 * 86400,))["n"],
        plays_total=d.one("SELECT COUNT(*) n FROM play_history")["n"],
        pending_submissions=d.one("SELECT COUNT(*) n FROM submissions WHERE status='pending'")["n"],
        jobs=jobs, storage_bytes=storage, cache_bytes=cache, disk=core.disk_status(c),
        ffmpeg=bool(c.ffmpeg and c.ffprobe), version=core.VERSION,
        recent_audit=[_audit_out(r, d) for r in d.q("SELECT * FROM audit_log ORDER BY id DESC LIMIT 8")],
    )


# =========================================================================== tracks
def _track_extras(d, items, rows):
    ids = [r["id"] for r in rows]
    if not ids:
        return items
    ph = ",".join("?" * len(ids))
    owners = {r["id"]: r["email"] for r in d.q(
        f"SELECT u.id,u.email FROM users u WHERE u.id IN (SELECT owner_id FROM tracks WHERE id IN ({ph}))", ids)}
    rights = {r["track_id"]: r["confirmed"] for r in d.q(f"SELECT track_id,confirmed FROM track_rights WHERE track_id IN ({ph})", ids)}
    for it, r in zip(items, rows):
        it["owner_id"], it["owner_email"] = r["owner_id"], owners.get(r["owner_id"])
        it["created_at"], it["published_at"], it["deleted_at"] = r["created_at"], r["published_at"], r["deleted_at"]
        it["rights_confirmed"] = bool(rights.get(r["id"]))
    return items


TRACK_SORTS = {"created": "t.created_at", "title": "t.title COLLATE NOCASE", "updated": "t.updated_at",
               "duration": "t.duration_ms", "published": "t.published_at"}


@bp.get("/api/admin/tracks")
@admin_required
def tracks_list():
    d = db()
    status = request.args.get("status") or ""
    if status == "deleted":
        vis = "t.deleted_at IS NOT NULL"
    elif status in TRACK_STATUSES:
        vis = "t.deleted_at IS NULL AND t.status=?"
    elif status in ("", "all"):
        vis = "t.deleted_at IS NULL"
    else:
        _bad("status must be processing|draft|published|failed|deleted|all.")
    where, params = build_track_query(vis, request.args, _uid())
    if status in TRACK_STATUSES:
        params.insert(0, status)   # the visibility clause's '?' is the first placeholder in `where`
    offset, limit = _page()
    sort = TRACK_SORTS.get(request.args.get("sort"), TRACK_SORTS["created"])
    order = "ASC" if (request.args.get("order") or "desc").lower() == "asc" else "DESC"
    total = d.one(f"SELECT COUNT(*) c FROM tracks t WHERE {where}", params)["c"]
    rows = d.q(f"SELECT t.* FROM tracks t WHERE {where} ORDER BY {sort} {order}, t.id DESC LIMIT ? OFFSET ?", [*params, limit, offset])
    items = _track_extras(d, core.tracks_out(d, rows, _uid()), rows)
    return jsonify(total=total, items=items)


@bp.get("/api/admin/tracks/<int:tid>")
@admin_required
def track_get(tid):
    return jsonify(_need(common.track_detail(db(), tid, _uid()), "Track"))


def _track_row(d, tid):
    return _need(d.one("SELECT * FROM tracks WHERE id=?", (tid,)), "Track")


@bp.patch("/api/admin/tracks/<int:tid>")
@admin_required
def track_patch(tid):
    d, b = db(), body()
    _track_row(d, tid)
    meta = workers.clean_meta({**(b.get("metadata") if isinstance(b.get("metadata"), dict) else {}), **b})
    if "title" in meta and not clean_str(meta["title"], 300):
        _bad("title cannot be empty.")
    rights = workers.rights_from_body(b)
    if not meta and not rights:
        _bad("Nothing to update.", "empty_update")
    with d.tx():
        if meta:
            workers.apply_metadata(d, tid, meta)
        if rights:
            workers.save_rights(d, tid, rights, _uid())
        _audit("track.update", tid, fields=sorted(meta) + (["rights"] if rights else []))
    return jsonify(common.track_detail(d, tid, _uid()))


@bp.delete("/api/admin/tracks/<int:tid>")
@admin_required
def track_delete(tid):
    d = db()
    r = _track_row(d, tid)
    if r["deleted_at"]:
        raise ApiError(409, "already_deleted", "Track is already deleted.")
    with d.tx():
        d.x("UPDATE tracks SET deleted_at=?, updated_at=? WHERE id=?", (now(), now(), tid))
        _audit("track.delete", tid, title=r["title"])
    return jsonify(ok=True)


def _do_publish(d, tid, rights=None):
    if rights:
        workers.save_rights(d, tid, rights, _uid())
    workers.publish_track(d, tid, _uid())
    d.x("UPDATE submissions SET status='approved', reviewed_by=?, reviewed_at=? WHERE track_id=? AND status='pending'",
        (_uid(), now(), tid))
    _audit("track.publish", tid)


def _do_unpublish(d, tid):
    r = _track_row(d, tid)
    if r["deleted_at"]:
        raise ApiError(404, "not_found", "Track not found.")
    if r["status"] != "published":
        raise ApiError(409, "not_published", "Track is not published.")
    d.x("UPDATE tracks SET status='draft', updated_at=? WHERE id=?", (now(), tid))
    _audit("track.unpublish", tid)


def _do_reconvert(d, tid):
    r = _track_row(d, tid)
    if r["deleted_at"]:
        raise ApiError(404, "not_found", "Track not found.")
    if r["status"] in ("processing", "failed"):
        raise ApiError(409, "not_ready", f"Track is {r['status']}; it cannot be reconverted.")
    if not d.one("SELECT 1 FROM track_files WHERE track_id=? AND kind='original'", (tid,)):
        raise ApiError(409, "no_original", "Original file was not kept; cannot reconvert.")
    jid = gs().jobs.enqueue("reconvert", {}, user_id=_uid(), track_id=tid)
    _audit("track.reconvert", tid, job_id=jid)
    return jid


def _do_restore(d, tid):
    r = _track_row(d, tid)
    if not r["deleted_at"]:
        raise ApiError(409, "not_deleted", "Track is not deleted.")
    d.x("UPDATE tracks SET deleted_at=NULL, updated_at=? WHERE id=?", (now(), tid))
    core.reindex_track(d, tid)
    _audit("track.restore", tid)


@bp.post("/api/admin/tracks/<int:tid>/publish")
@admin_required
def track_publish(tid):
    d = db()
    _track_row(d, tid)
    with d.tx():
        _do_publish(d, tid, workers.rights_from_body(body()))
    return jsonify(common.track_detail(d, tid, _uid()))


@bp.post("/api/admin/tracks/<int:tid>/unpublish")
@admin_required
def track_unpublish(tid):
    d = db()
    with d.tx():
        _do_unpublish(d, tid)
    return jsonify(common.track_detail(d, tid, _uid()))


@bp.post("/api/admin/tracks/<int:tid>/reconvert")
@admin_required
def track_reconvert(tid):
    d = db()
    with d.tx():
        jid = _do_reconvert(d, tid)
    return jsonify(job_id=jid), 202


@bp.post("/api/admin/tracks/<int:tid>/restore")
@admin_required
def track_restore(tid):
    d = db()
    with d.tx():
        _do_restore(d, tid)
    return jsonify(common.track_detail(d, tid, _uid()))


@bp.post("/api/admin/tracks/bulk")
@admin_required
def tracks_bulk():
    d, b = db(), body()
    ids = b.get("ids")
    action = b.get("action")
    if not isinstance(ids, list) or not ids or len(ids) > BULK_MAX:
        _bad(f"ids must be a list of 1-{BULK_MAX} track ids.")
    ids = [i for i in (to_int(x) for x in ids) if i is not None]
    acts = {"publish": lambda t: _do_publish(d, t), "unpublish": lambda t: _do_unpublish(d, t),
            "delete": lambda t: _bulk_delete(d, t), "restore": lambda t: _do_restore(d, t),
            "reconvert": lambda t: _do_reconvert(d, t)}
    if action not in acts:
        _bad("action must be one of " + "|".join(acts) + ".")
    ok, failed = [], []
    for tid in dict.fromkeys(ids):
        try:
            with d.tx():
                acts[action](tid)
            ok.append(tid)
        except ApiError as e:
            failed.append({"id": tid, "error": e.code, "message": e.message})
    with d.tx():
        _audit("track.bulk", None, action=action, ok=ok, failed=[f["id"] for f in failed])
    return jsonify(ok=ok, failed=failed)


def _bulk_delete(d, tid):
    r = _track_row(d, tid)
    if r["deleted_at"]:
        raise ApiError(409, "already_deleted", "Track is already deleted.")
    d.x("UPDATE tracks SET deleted_at=?, updated_at=? WHERE id=?", (now(), now(), tid))
    _audit("track.delete", tid, title=r["title"])


# =========================================================================== cover / image upload
def _image_response(new_id):
    return jsonify(cover_id=new_id, image_id=new_id), 201


@bp.post("/api/admin/tracks/<int:tid>/cover")
@admin_required
def track_cover(tid):
    d = db()
    _track_row(d, tid)
    data = common.read_image_upload()
    with d.tx():
        iid = common.make_image(gs(), data, "cover", _uid())
        common.replace_image(gs(), "tracks", tid, "cover_id", iid)
        _audit("track.cover", tid, image_id=iid)
    return _image_response(iid)


@bp.post("/api/admin/albums/<int:alid>/cover")
@admin_required
def album_cover(alid):
    d = db()
    _need(d.one("SELECT 1 FROM albums WHERE id=?", (alid,)), "Album")
    data = common.read_image_upload()
    with d.tx():
        iid = common.make_image(gs(), data, "cover", _uid())
        common.replace_image(gs(), "albums", alid, "cover_id", iid)
        _audit("album.cover", alid, image_id=iid)
    return _image_response(iid)


@bp.post("/api/admin/artists/<int:aid>/image")
@admin_required
def artist_image(aid):
    d = db()
    _need(d.one("SELECT 1 FROM artists WHERE id=?", (aid,)), "Artist")
    data = common.read_image_upload()
    with d.tx():
        iid = common.make_image(gs(), data, "artist", _uid())
        common.replace_image(gs(), "artists", aid, "image_id", iid)
        _audit("artist.image", aid, image_id=iid)
    return _image_response(iid)


# =========================================================================== chunked uploads
def _upload_row(d, uid_):
    r = _need(d.one("SELECT * FROM uploads WHERE id=? AND user_id=?", (uid_, _uid())), "Upload")
    return r


def _upload_path(c, r) -> Path:
    return core.data_path(c, r["path"])


def _sweep_uploads(d, c):
    for r in d.q("SELECT id,path FROM uploads WHERE created_at<?", (now() - UPLOAD_TTL,)):
        try:
            _upload_path(c, r).unlink(missing_ok=True)
        except ApiError:
            pass
        d.x("DELETE FROM uploads WHERE id=?", (r["id"],))


@bp.post("/api/admin/uploads")
@admin_required
def upload_start():
    d, c, b = db(), cfg(), body()
    name = Path(clean_str(b.get("filename"), 255)).name
    size = to_int(b.get("size"))
    if not name:
        _bad("filename required.")
    common.audio_ext(name)                      # 415 for non-audio extensions
    if size is None or size <= 0:
        _bad("size must be a positive integer.")
    if size > c.max_upload_mb * 1024 * 1024:
        raise ApiError(413, "too_large", f"File exceeds {c.max_upload_mb} MB.")
    core.require_disk(c)
    if core.disk_usage(c.data).free < size * 2:
        raise ApiError(507, "disk_full", "Not enough free disk space for this upload.")
    _sweep_uploads(d, c)
    uid_ = uuid.uuid4().hex
    rel = f"uploads/{uid_}.part"
    d.x("INSERT INTO uploads(id,user_id,filename,size,received,path,created_at) VALUES (?,?,?,?,0,?,?)", (uid_, _uid(), name, size, rel, now()))
    (c.data / rel).write_bytes(b"")
    return jsonify(upload_id=uid_, chunk_size=CHUNK_SIZE, size=size), 201


@bp.get("/api/admin/uploads/<up>")
@admin_required
def upload_status(up):
    r = _upload_row(db(), up)
    return jsonify(received=r["received"], size=r["size"], filename=r["filename"])


@bp.put("/api/admin/uploads/<up>")
@admin_required
def upload_chunk(up):
    d, c = db(), cfg()
    r = _upload_row(d, up)
    offset = to_int(request.args.get("offset"))
    if offset is None or offset < 0:
        _bad("offset query parameter required.")
    if offset != r["received"]:
        raise ApiError(409, "offset_mismatch", "Offset does not match bytes received; resume from 'received'.", received=r["received"])
    core.require_disk(c)
    if request.content_length is not None and request.content_length > MAX_CHUNK:
        raise ApiError(413, "chunk_too_large", f"Chunks must be at most {MAX_CHUNK} bytes.")
    data = request.get_data(cache=False)
    if not data:
        raise ApiError(400, "empty_chunk", "Empty chunk.")
    if len(data) > MAX_CHUNK:
        raise ApiError(413, "chunk_too_large", f"Chunks must be at most {MAX_CHUNK} bytes.")
    if offset + len(data) > r["size"]:
        raise ApiError(413, "too_large", "Chunk exceeds the declared file size.")
    path = _upload_path(c, r)
    mode = "r+b" if path.exists() else "w+b"
    with open(path, mode) as fh:
        fh.seek(offset)
        fh.write(data)
        fh.truncate()
    received = offset + len(data)
    d.x("UPDATE uploads SET received=? WHERE id=?", (received, up))
    return jsonify(received=received)


@bp.delete("/api/admin/uploads/<up>")
@admin_required
def upload_abort(up):
    d, c = db(), cfg()
    r = _upload_row(d, up)
    _upload_path(c, r).unlink(missing_ok=True)
    d.x("DELETE FROM uploads WHERE id=?", (up,))
    return jsonify(ok=True)


@bp.post("/api/admin/uploads/<up>/complete")
@admin_required
def upload_complete(up):
    d, c = db(), cfg()
    r = _upload_row(d, up)
    path = _upload_path(c, r)
    if r["received"] != r["size"] or not path.exists() or path.stat().st_size != r["size"]:
        raise ApiError(409, "incomplete", "Upload is not complete.", received=r["received"], size=r["size"])
    b = body()
    meta, rights = common.request_meta_and_rights(b)
    staged = path.with_name(up + common.audio_ext(r["filename"]))
    path.rename(staged)
    try:
        tid, jid = workers.submit_file(gs(), _uid(), staged, r["filename"], meta=meta, rights=rights, after="draft",
                                       autopublish=common.truthy(b.get("publish", False)))
    except BaseException:
        staged.unlink(missing_ok=True)
        d.x("DELETE FROM uploads WHERE id=?", (up,))
        raise
    d.x("DELETE FROM uploads WHERE id=?", (up,))
    _audit("track.upload", tid, filename=r["filename"], job_id=jid)
    core.log_activity(d, _uid(), "upload", {"track_id": tid, "filename": r["filename"]})
    return jsonify(job_id=jid, track_id=tid), 201


# =========================================================================== jobs
def _job_out(d, r):
    out = workers.job_out(r)
    p = jload(r["payload"], {})
    out["filename"] = p.get("filename") or p.get("url")
    out["user_id"] = r["user_id"]
    return out


@bp.get("/api/admin/jobs")
@admin_required
def jobs_list():
    d = db()
    offset, limit = _page()
    state = request.args.get("state")
    where, params = "1", []
    if state:
        where, params = "state=?", [state]
    total = d.one(f"SELECT COUNT(*) c FROM upload_jobs WHERE {where}", params)["c"]
    rows = d.q(f"SELECT * FROM upload_jobs WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?", [*params, limit, offset])
    return jsonify(total=total, items=[_job_out(d, r) for r in rows])


def _job(d, jid):
    return _need(d.one("SELECT * FROM upload_jobs WHERE id=?", (jid,)), "Job")


@bp.post("/api/admin/jobs/<int:jid>/retry")
@admin_required
def job_retry(jid):
    d = db()
    j = _job(d, jid)
    if j["state"] not in ("failed", "cancelled"):
        raise ApiError(409, "bad_state", f"Only failed or cancelled jobs can be retried (job is {j['state']}).")
    p = jload(j["payload"], {})
    if j["kind"] == "ingest" and not (p.get("src") and Path(p["src"]).exists()):
        raise ApiError(409, "source_missing", "The uploaded file is gone; upload it again.")
    with d.tx():
        d.x("UPDATE upload_jobs SET state='queued', error=NULL, result=NULL, updated_at=? WHERE id=?", (now(), jid))
        if j["track_id"] and j["kind"] in ("ingest", "import_url"):
            d.x("UPDATE tracks SET status='processing', updated_at=? WHERE id=? AND status='failed'", (now(), j["track_id"]))
            d.x("UPDATE submissions SET status='processing', note='' WHERE track_id=? AND status='failed'", (j["track_id"],))
        _audit("job.retry", jid, kind=j["kind"])
    gs().jobs.wake.set()
    return jsonify(_job_out(d, _job(d, jid)))


@bp.post("/api/admin/jobs/<int:jid>/cancel")
@admin_required
def job_cancel(jid):
    d = db()
    j = _job(d, jid)
    if j["state"] not in ("queued", "running"):
        raise ApiError(409, "bad_state", f"Job is already {j['state']}.")
    with d.tx():
        cur = d.x("UPDATE upload_jobs SET state='cancelled', updated_at=? WHERE id=? AND state IN ('queued','running')", (now(), jid))
        if cur.rowcount and j["track_id"] and j["kind"] in ("ingest", "import_url"):
            d.x("UPDATE tracks SET status='failed', updated_at=? WHERE id=? AND status='processing'", (now(), j["track_id"]))
            d.x("UPDATE submissions SET status='failed', note='Cancelled by an administrator.' WHERE track_id=? AND status='processing'", (j["track_id"],))
        _audit("job.cancel", jid, kind=j["kind"])
    p = jload(j["payload"], {})
    if j["kind"] == "ingest" and not p.get("external") and j["state"] == "queued" and p.get("src"):
        Path(p["src"]).unlink(missing_ok=True)
    return jsonify(_job_out(d, _job(d, jid)))


# =========================================================================== albums / artists
def _album_out(r):
    return {"id": r["id"], "title": r["title"], "album_artist": {"id": r["aid"], "name": r["an"]} if r["aid"] else None,
            "year": r["year"], "cover_id": r["cover_id"], "track_count": r["n"]}


ALBUM_SQL = ("SELECT al.*, a.id aid, a.name an, (SELECT COUNT(*) FROM tracks t WHERE t.album_id=al.id AND t.deleted_at IS NULL) n "
             "FROM albums al LEFT JOIN artists a ON a.id=al.album_artist_id")


@bp.get("/api/admin/albums")
@admin_required
def albums_list():
    d = db()
    offset, limit = _page()
    where, params = "1", []
    q = clean_str(request.args.get("q"), 100)
    if q:
        where, params = "(al.title LIKE ? ESCAPE '\\' OR a.name LIKE ? ESCAPE '\\')", [_like(q)] * 2
    total = d.one(f"SELECT COUNT(*) c FROM albums al LEFT JOIN artists a ON a.id=al.album_artist_id WHERE {where}", params)["c"]
    rows = d.q(f"{ALBUM_SQL} WHERE {where} ORDER BY al.title COLLATE NOCASE, al.id LIMIT ? OFFSET ?", [*params, limit, offset])
    return jsonify(total=total, items=[_album_out(r) for r in rows])


def _like(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _album(d, alid):
    return _need(d.one(f"{ALBUM_SQL} WHERE al.id=?", (alid,)), "Album")


@bp.get("/api/admin/albums/<int:alid>")
@admin_required
def album_get(alid):
    d = db()
    out = _album_out(_album(d, alid))
    rows = d.q("SELECT t.* FROM tracks t WHERE t.album_id=? AND t.deleted_at IS NULL ORDER BY t.disc_no, t.track_no, t.id", (alid,))
    out["tracks"] = core.tracks_out(d, rows, _uid())
    return jsonify(out)


def _artist_id_for(d, name):
    name = clean_str(name, 200)
    return core.get_artist(d, name) if name else None


@bp.post("/api/admin/albums")
@admin_required
def album_create():
    d, b = db(), body()
    title = clean_str(b.get("title"), 300)
    if not title:
        _bad("title required.")
    with d.tx():
        aa = _artist_id_for(d, b.get("album_artist"))
        if d.one("SELECT 1 FROM albums WHERE title=? COLLATE NOCASE AND IFNULL(album_artist_id,0)=?", (title, aa or 0)):
            raise ApiError(409, "exists", "An album with this title and artist already exists.")
        cur = d.x("INSERT INTO albums(title,album_artist_id,year,created_at) VALUES (?,?,?,?)", (title, aa, to_int(b.get("year")), now()))
        core.reindex_album(d, cur.lastrowid)
        _audit("album.create", cur.lastrowid, title=title)
    return jsonify(_album_out(_album(d, cur.lastrowid))), 201


@bp.patch("/api/admin/albums/<int:alid>")
@admin_required
def album_patch(alid):
    d, b = db(), body()
    cur = _album(d, alid)
    title = clean_str(b["title"], 300) if "title" in b else cur["title"]
    if not title:
        _bad("title cannot be empty.")
    with d.tx():
        aa = _artist_id_for(d, b["album_artist"]) if "album_artist" in b else cur["album_artist_id"]
        clash = d.one("SELECT id FROM albums WHERE title=? COLLATE NOCASE AND IFNULL(album_artist_id,0)=? AND id!=?", (title, aa or 0, alid))
        if clash:
            raise ApiError(409, "exists", "Another album has this title and artist; use merge.", album_id=clash["id"])
        year = to_int(b["year"]) if "year" in b else cur["year"]
        d.x("UPDATE albums SET title=?, album_artist_id=?, year=? WHERE id=?", (title, aa, year, alid))
        core.reindex_album(d, alid)
        for r in d.q("SELECT id FROM tracks WHERE album_id=?", (alid,)):
            core.reindex_track(d, r["id"])
        _audit("album.update", alid, fields=sorted(k for k in ("title", "album_artist", "year") if k in b))
    return jsonify(_album_out(_album(d, alid)))


def _merge_albums(d, src, dst):
    d.x("UPDATE tracks SET album_id=?, updated_at=? WHERE album_id=?", (dst, now(), src))
    d.x("UPDATE albums SET cover_id=(SELECT cover_id FROM albums WHERE id=?) WHERE id=? AND cover_id IS NULL", (src, dst))
    d.x("UPDATE albums SET year=(SELECT year FROM albums WHERE id=?) WHERE id=? AND year IS NULL", (src, dst))
    d.x("UPDATE albums SET cover_id=NULL WHERE id=?", (src,))   # keep the image alive for dst
    d.x("DELETE FROM albums WHERE id=?", (src,))
    core.reindex_album(d, src)
    core.reindex_album(d, dst)


@bp.post("/api/admin/albums/<int:alid>/merge")
@admin_required
def album_merge(alid):
    d, b = db(), body()
    into = to_int(b.get("into_id"))
    _album(d, alid)
    if into is None or into == alid:
        _bad("into_id must be a different album id.")
    _album(d, into)
    with d.tx():
        ids = [r["id"] for r in d.q("SELECT id FROM tracks WHERE album_id=?", (alid,))]
        _merge_albums(d, alid, into)
        for t in ids:
            core.reindex_track(d, t)
        _audit("album.merge", alid, into_id=into, tracks=len(ids))
    return jsonify(_album_out(_album(d, into)))


@bp.delete("/api/admin/albums/<int:alid>")
@admin_required
def album_delete(alid):
    d = db()
    a = _album(d, alid)
    n = d.one("SELECT COUNT(*) c FROM tracks WHERE album_id=?", (alid,))["c"]
    if n and request.args.get("force") not in ("1", "true"):
        raise ApiError(409, "not_empty", f"Album has {n} track(s); pass ?force=1 to detach them.", track_count=n)
    with d.tx():
        ids = [r["id"] for r in d.q("SELECT id FROM tracks WHERE album_id=?", (alid,))]
        d.x("UPDATE tracks SET album_id=NULL WHERE album_id=?", (alid,))
        d.x("DELETE FROM albums WHERE id=?", (alid,))
        core.reindex_album(d, alid)
        for t in ids:
            core.reindex_track(d, t)
        _audit("album.delete", alid, title=a["title"], detached=len(ids))
    return jsonify(ok=True)


ARTIST_SQL = ("SELECT a.*, (SELECT COUNT(*) FROM track_artists ta JOIN tracks t ON t.id=ta.track_id "
              "WHERE ta.artist_id=a.id AND t.deleted_at IS NULL) n, "
              "(SELECT COUNT(*) FROM albums al WHERE al.album_artist_id=a.id) albums FROM artists a")


def _artist_out(r):
    return {"id": r["id"], "name": r["name"], "bio": r["bio"], "image_id": r["image_id"], "track_count": r["n"], "album_count": r["albums"]}


def _artist(d, aid):
    return _need(d.one(f"{ARTIST_SQL} WHERE a.id=?", (aid,)), "Artist")


@bp.get("/api/admin/artists")
@admin_required
def artists_list():
    d = db()
    offset, limit = _page()
    where, params = "1", []
    q = clean_str(request.args.get("q"), 100)
    if q:
        where, params = "a.name LIKE ? ESCAPE '\\'", [_like(q)]
    total = d.one(f"SELECT COUNT(*) c FROM artists a WHERE {where}", params)["c"]
    rows = d.q(f"{ARTIST_SQL} WHERE {where} ORDER BY a.name COLLATE NOCASE, a.id LIMIT ? OFFSET ?", [*params, limit, offset])
    return jsonify(total=total, items=[_artist_out(r) for r in rows])


@bp.get("/api/admin/artists/<int:aid>")
@admin_required
def artist_get(aid):
    return jsonify(_artist_out(_artist(db(), aid)))


@bp.post("/api/admin/artists")
@admin_required
def artist_create():
    d, b = db(), body()
    name = clean_str(b.get("name"), 200)
    if not name:
        _bad("name required.")
    with d.tx():
        if d.one("SELECT 1 FROM artists WHERE norm=?", (core.norm_text(name),)):
            raise ApiError(409, "exists", "An artist with this name already exists.")
        aid = core.get_artist(d, name)
        if "bio" in b:
            d.x("UPDATE artists SET bio=? WHERE id=?", (clean_str(b["bio"], 5000), aid))
        _audit("artist.create", aid, name=name)
    return jsonify(_artist_out(_artist(d, aid))), 201


@bp.patch("/api/admin/artists/<int:aid>")
@admin_required
def artist_patch(aid):
    d, b = db(), body()
    cur = _artist(d, aid)
    name = clean_str(b["name"], 200) if "name" in b else cur["name"]
    if not name:
        _bad("name cannot be empty.")
    with d.tx():
        clash = d.one("SELECT id FROM artists WHERE norm=? AND id!=?", (core.norm_text(name), aid))
        if clash:
            raise ApiError(409, "exists", "Another artist has this name; use merge.", artist_id=clash["id"])
        bio = clean_str(b["bio"], 5000) if "bio" in b else cur["bio"]
        d.x("UPDATE artists SET name=?, norm=?, bio=? WHERE id=?", (name, core.norm_text(name), bio, aid))
        core.reindex_artist(d, aid)
        for r in d.q("SELECT DISTINCT track_id FROM track_artists WHERE artist_id=?", (aid,)):
            core.reindex_track(d, r["track_id"])
        for r in d.q("SELECT id FROM albums WHERE album_artist_id=?", (aid,)):
            core.reindex_album(d, r["id"])
        _audit("artist.update", aid, fields=sorted(k for k in ("name", "bio") if k in b))
    return jsonify(_artist_out(_artist(d, aid)))


@bp.post("/api/admin/artists/<int:aid>/merge")
@admin_required
def artist_merge(aid):
    d, b = db(), body()
    into = to_int(b.get("into_id"))
    src = _artist(d, aid)
    if into is None or into == aid:
        _bad("into_id must be a different artist id.")
    dst = _artist(d, into)
    with d.tx():
        affected = [r["track_id"] for r in d.q("SELECT track_id FROM track_artists WHERE artist_id=?", (aid,))]
        for r in d.q("SELECT track_id, position FROM track_artists WHERE artist_id=?", (aid,)):
            if d.one("SELECT 1 FROM track_artists WHERE track_id=? AND artist_id=?", (r["track_id"], into)):
                d.x("DELETE FROM track_artists WHERE track_id=? AND artist_id=?", (r["track_id"], aid))
            else:
                d.x("UPDATE track_artists SET artist_id=? WHERE track_id=? AND artist_id=?", (into, r["track_id"], aid))
        d.x("UPDATE tracks SET artist_id=? WHERE artist_id=?", (into, aid))
        for al in d.q("SELECT id,title FROM albums WHERE album_artist_id=?", (aid,)):
            twin = d.one("SELECT id FROM albums WHERE title=? COLLATE NOCASE AND album_artist_id=?", (al["title"], into))
            if twin:
                for t in d.q("SELECT id FROM tracks WHERE album_id=?", (al["id"],)):
                    affected.append(t["id"])
                _merge_albums(d, al["id"], twin["id"])
            else:
                d.x("UPDATE albums SET album_artist_id=? WHERE id=?", (into, al["id"]))
                core.reindex_album(d, al["id"])
        if not dst["image_id"] and src["image_id"]:
            d.x("UPDATE artists SET image_id=? WHERE id=?", (src["image_id"], into))
            d.x("UPDATE artists SET image_id=NULL WHERE id=?", (aid,))
        if not dst["bio"] and src["bio"]:
            d.x("UPDATE artists SET bio=? WHERE id=?", (src["bio"], into))
        d.x("DELETE FROM artists WHERE id=?", (aid,))
        core.reindex_artist(d, aid)
        for t in dict.fromkeys(affected):
            core.reindex_track(d, t)
        _audit("artist.merge", aid, into_id=into, name=src["name"], tracks=len(set(affected)))
    return jsonify(_artist_out(_artist(d, into)))


@bp.delete("/api/admin/artists/<int:aid>")
@admin_required
def artist_delete(aid):
    d = db()
    a = _artist(d, aid)
    if (a["n"] or a["albums"]) and request.args.get("force") not in ("1", "true"):
        raise ApiError(409, "not_empty", "Artist still has tracks or albums; merge it or pass ?force=1.",
                       track_count=a["n"], album_count=a["albums"])
    with d.tx():
        affected = [r["track_id"] for r in d.q("SELECT track_id FROM track_artists WHERE artist_id=?", (aid,))]
        d.x("DELETE FROM artists WHERE id=?", (aid,))
        core.reindex_artist(d, aid)
        for t in affected:
            r = d.one("SELECT artist_id FROM track_artists WHERE track_id=? ORDER BY position LIMIT 1", (t,))
            d.x("UPDATE tracks SET artist_id=? WHERE id=?", (r["artist_id"] if r else None, t))
            core.reindex_track(d, t)
        _audit("artist.delete", aid, name=a["name"])
    return jsonify(ok=True)


# =========================================================================== users / invites
def _user_out(r):
    return {"id": r["id"], "email": r["email"], "display_name": r["display_name"], "role": r["role"], "disabled": bool(r["disabled"]),
            "google_linked": bool(r["google_sub"]), "has_password": bool(r["password_hash"]), "created_at": r["created_at"],
            "last_seen": r["last_seen"], "play_count": r["plays"], "upload_count": r["uploads"]}


USER_SQL = ("SELECT u.*, (SELECT MAX(last_seen) FROM sessions s WHERE s.user_id=u.id) last_seen, "
            "(SELECT COUNT(*) FROM play_history p WHERE p.user_id=u.id) plays, "
            "(SELECT COUNT(*) FROM tracks t WHERE t.owner_id=u.id) uploads FROM users u")


@bp.get("/api/admin/users")
@admin_required
def users_list():
    d = db()
    offset, limit = core.page_args(100, 500)
    where, params = "1", []
    q = clean_str(request.args.get("q"), 100)
    if q:
        where, params = "(u.email LIKE ? ESCAPE '\\' OR u.display_name LIKE ? ESCAPE '\\')", [_like(q)] * 2
    total = d.one(f"SELECT COUNT(*) c FROM users u WHERE {where}", params)["c"]
    rows = d.q(f"{USER_SQL} WHERE {where} ORDER BY u.id LIMIT ? OFFSET ?", [*params, limit, offset])
    return jsonify(total=total, items=[_user_out(r) for r in rows])


def _user(d, uid_):
    return _need(d.one(f"{USER_SQL} WHERE u.id=?", (uid_,)), "User")


@bp.patch("/api/admin/users/<int:uid_>")
@admin_required
def user_patch(uid_):
    d, b = db(), body()
    u = _user(d, uid_)
    sets, args, changes = [], [], {}
    if "role" in b:
        if b["role"] not in ("user", "admin"):
            _bad("role must be user or admin.")
        sets.append("role=?"), args.append(b["role"])
        changes["role"] = b["role"]
    if "disabled" in b:
        sets.append("disabled=?"), args.append(1 if common.truthy(b["disabled"]) else 0)
        changes["disabled"] = common.truthy(b["disabled"])
    if "display_name" in b:
        name = clean_str(b["display_name"], 100)
        if not name:
            _bad("display_name cannot be empty.")
        sets.append("display_name=?"), args.append(name)
        changes["display_name"] = name
    if not sets:
        _bad("Nothing to update.", "empty_update")
    if uid_ == _uid() and (changes.get("role") == "user" or changes.get("disabled")):
        raise ApiError(409, "self_lockout", "You cannot demote or disable your own account.")
    with d.tx():
        losing_admin = u["role"] == "admin" and (changes.get("role") == "user" or (changes.get("disabled") and not u["disabled"]))
        if losing_admin and d.one("SELECT COUNT(*) c FROM users WHERE role='admin' AND disabled=0 AND id!=?", (uid_,))["c"] == 0:
            raise ApiError(409, "last_admin", "At least one active admin is required.")
        d.x(f"UPDATE users SET {','.join(sets)} WHERE id=?", (*args, uid_))
        if changes.get("disabled"):
            d.x("DELETE FROM sessions WHERE user_id=?", (uid_,))
        _audit("user.update", uid_, email=u["email"], **changes)
    return jsonify(_user_out(_user(d, uid_)))


@bp.post("/api/admin/users/<int:uid_>/reset-link")
@admin_required
def user_reset_link(uid_):
    from routes.auth import make_reset_link
    d, c = db(), cfg()
    u = _user(d, uid_)
    with d.tx():
        link = make_reset_link(d, c, uid_)
        _audit("user.reset_link", uid_, email=u["email"])
    return jsonify(link=link, expires_at=now() + 3600), 201


def _invite_out(r):
    return {"id": r["id"], "hint": r["code_hint"], "email": r["email"], "role": r["role"], "max_uses": r["max_uses"], "uses": r["uses"],
            "expires_at": r["expires_at"], "created_by": r["created_by"], "created_at": r["created_at"],
            "active": r["uses"] < r["max_uses"] and (not r["expires_at"] or r["expires_at"] > now())}


@bp.get("/api/admin/invites")
@admin_required
def invites_list():
    return jsonify(items=[_invite_out(r) for r in db().q("SELECT * FROM invites ORDER BY id DESC LIMIT 500")])


@bp.post("/api/admin/invites")
@admin_required
def invite_create():
    d, b = db(), body()
    email = clean_str(b.get("email"), 254).lower() or None
    if email and not core.valid_email(email):
        _bad("Invalid email.", "bad_email")
    role = b.get("role", "user")
    if role not in ("user", "admin"):
        _bad("role must be user or admin.")
    max_uses = to_int(b.get("max_uses"), 1)
    if not 1 <= max_uses <= 1000:
        _bad("max_uses must be between 1 and 1000.")
    days = b.get("expires_in_days", 7)
    exp = None
    if days not in (None, "", 0):
        days = to_int(days)
        if days is None or not 1 <= days <= 365:
            _bad("expires_in_days must be between 1 and 365.")
        exp = now() + days * 86400
    code = secrets.token_urlsafe(12)
    with d.tx():
        cur = d.x("INSERT INTO invites(code_hash,code_hint,email,role,max_uses,uses,expires_at,created_by,created_at) VALUES (?,?,?,?,?,0,?,?,?)",
                  (sha256_hex(code), code[:4] + "…", email, role, max_uses, exp, _uid(), now()))
        _audit("invite.create", cur.lastrowid, email=email, role=role, max_uses=max_uses)
    out = _invite_out(d.one("SELECT * FROM invites WHERE id=?", (cur.lastrowid,)))
    out["code"] = code     # shown exactly once
    base = cfg().base_url or request.host_url.rstrip("/")
    out["link"] = f"{base}/register?invite={code}"
    return jsonify(out), 201


@bp.delete("/api/admin/invites/<int:iid>")
@admin_required
def invite_delete(iid):
    d = db()
    _need(d.one("SELECT 1 FROM invites WHERE id=?", (iid,)), "Invite")
    with d.tx():
        d.x("DELETE FROM invites WHERE id=?", (iid,))
        _audit("invite.delete", iid)
    return jsonify(ok=True)


# =========================================================================== API tokens
def _token_out(r):
    return {"id": r["id"], "name": r["name"], "prefix": r["prefix"], "scopes": jload(r["scopes"], []), "rate_limit": r["rate_limit"],
            "user_id": r["user_id"], "user_email": r["email"], "expires_at": r["expires_at"], "last_used": r["last_used"],
            "revoked": bool(r["revoked"]), "created_at": r["created_at"]}


TOKEN_SQL = "SELECT k.*, u.email FROM api_tokens k JOIN users u ON u.id=k.user_id"


@bp.get("/api/admin/tokens")
@admin_required
def tokens_list():
    return jsonify(items=[_token_out(r) for r in db().q(f"{TOKEN_SQL} ORDER BY k.id DESC LIMIT 500")])


@bp.post("/api/admin/tokens")
@admin_required
def token_create():
    d, b = db(), body()
    name = clean_str(b.get("name"), 100)
    if not name:
        _bad("name required.")
    scopes = b.get("scopes", auth.ALL_SCOPES)
    if not isinstance(scopes, list) or not scopes or any(s not in auth.ALL_SCOPES for s in scopes):
        _bad("scopes must be a non-empty list drawn from: " + ", ".join(auth.ALL_SCOPES))
    rate = to_int(b.get("rate_limit"), 120)
    if not 1 <= rate <= 100000:
        _bad("rate_limit must be between 1 and 100000 requests/minute.")
    owner = to_int(b.get("user_id"), _uid())
    _need(d.one("SELECT 1 FROM users WHERE id=? AND disabled=0", (owner,)), "User")
    exp = None
    if b.get("expires_in_days") not in (None, "", 0):
        days = to_int(b.get("expires_in_days"))
        if days is None or not 1 <= days <= 3650:
            _bad("expires_in_days must be between 1 and 3650.")
        exp = now() + days * 86400
    raw = auth.new_token()
    with d.tx():
        cur = d.x("INSERT INTO api_tokens(user_id,name,token_hash,prefix,scopes,rate_limit,expires_at,created_at) VALUES (?,?,?,?,?,?,?,?)",
                  (owner, name, sha256_hex(raw), raw[:8], jdump(sorted(set(scopes))), rate, exp, now()))
        _audit("token.create", cur.lastrowid, name=name, scopes=sorted(set(scopes)), user_id=owner)
    out = _token_out(d.one(f"{TOKEN_SQL} WHERE k.id=?", (cur.lastrowid,)))
    out["token"] = raw     # shown exactly once; only the SHA-256 is stored
    return jsonify(out), 201


@bp.delete("/api/admin/tokens/<int:tid>")
@admin_required
def token_revoke(tid):
    d = db()
    r = _need(d.one("SELECT * FROM api_tokens WHERE id=?", (tid,)), "Token")
    with d.tx():
        d.x("UPDATE api_tokens SET revoked=1 WHERE id=?", (tid,))
        _audit("token.revoke", tid, name=r["name"])
    return jsonify(ok=True)


# =========================================================================== settings
def _setting_checks():
    def boolean(v):
        if not isinstance(v, bool):
            _bad("Expected true or false.")
        return v

    def intr(lo, hi):
        def f(v):
            n = v if isinstance(v, int) and not isinstance(v, bool) else None
            if n is None or not lo <= n <= hi:
                _bad(f"Expected an integer between {lo} and {hi}.")
            return n
        return f

    def reg(v):
        if v is not None and v not in ("invite", "open", "closed"):
            _bad("registration must be invite, open, closed or null.")
        return v

    return {"registration": reg, "keep_original": boolean, "make_opus": boolean, "make_flac": boolean,
            "aac_bitrate_k": intr(64, 512), "transcode_cache_mb": intr(0, 1_000_000), "allow_contribute": boolean,
            "max_queue": intr(10, 100000)}


def _settings_view(d):
    s = core.get_settings(d)
    s["registration_effective"] = core.registration_mode(d, cfg())
    return s


@bp.get("/api/admin/settings")
@admin_required
def settings_get():
    return jsonify(_settings_view(db()))


@bp.put("/api/admin/settings")
@admin_required
def settings_put():
    d, b = db(), body()
    checks = _setting_checks()
    unknown = [k for k in b if k not in checks and k != "registration_effective"]
    if unknown:
        _bad("Unknown setting(s): " + ", ".join(sorted(unknown)), "unknown_setting")
    changed = {}
    with d.tx():
        old = core.get_settings(d)
        for k, v in b.items():
            if k not in checks:
                continue
            v = checks[k](v)
            if old.get(k) != v:
                core.set_setting(d, k, v)
                changed[k] = {"from": old.get(k), "to": v}
        if changed:
            _audit("settings.update", None, changes=changed)
            core.log_activity(d, _uid(), "settings_change", {"keys": sorted(changed)})
    return jsonify(_settings_view(d))


# =========================================================================== audit / activity / stats
def _audit_out(r, d):
    actor = None
    if r["actor_user_id"]:
        u = d.one("SELECT id,email,display_name FROM users WHERE id=?", (r["actor_user_id"],))
        actor = {"id": u["id"], "email": u["email"], "display_name": u["display_name"]} if u else {"id": r["actor_user_id"], "email": None}
    return {"id": r["id"], "ts": r["ts"], "actor": actor, "token_id": r["actor_token_id"], "action": r["action"],
            "target": r["target"], "detail": jload(r["detail"], {}), "ip": r["ip"]}


@bp.get("/api/admin/audit")
@admin_required
def audit_list():
    d = db()
    offset, limit = core.page_args(50, 500)
    where, params = ["1"], []
    actor = clean_str(request.args.get("actor"), 254)
    if actor:
        if actor.isdigit():
            where.append("actor_user_id=?")
            params.append(int(actor))
        else:
            where.append("actor_user_id IN (SELECT id FROM users WHERE email LIKE ? ESCAPE '\\')")
            params.append(_like(actor))
    action = clean_str(request.args.get("action"), 100)
    if action:
        where.append("(action=? OR action LIKE ? ESCAPE '\\')")
        esc = action.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params += [action, esc + ".%"]
    w = " AND ".join(where)
    total = d.one(f"SELECT COUNT(*) c FROM audit_log WHERE {w}", params)["c"]
    rows = d.q(f"SELECT * FROM audit_log WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?", [*params, limit, offset])
    return jsonify(total=total, items=[_audit_out(r, d) for r in rows])


@bp.get("/api/admin/activity")
@admin_required
def activity_list():
    d = db()
    offset, limit = core.page_args(50, 500)
    where, params = ["1"], []
    uid_ = to_int(request.args.get("user_id"))
    if uid_ is not None:
        where.append("a.user_id=?")
        params.append(uid_)
    typ = request.args.get("type")
    if typ:
        types = [x for x in typ.split(",") if x][:20]
        where.append("a.type IN (%s)" % ",".join("?" * len(types)))
        params += types
    w = " AND ".join(where)
    total = d.one(f"SELECT COUNT(*) c FROM activity_log a WHERE {w}", params)["c"]
    rows = d.q(f"SELECT a.*, u.email, u.display_name FROM activity_log a LEFT JOIN users u ON u.id=a.user_id WHERE {w} "
               "ORDER BY a.id DESC LIMIT ? OFFSET ?", [*params, limit, offset])
    return jsonify(total=total, items=[{"id": r["id"], "user": {"id": r["user_id"], "email": r["email"], "display_name": r["display_name"]},
                                        "type": r["type"], "detail": jload(r["detail"], {}), "created_at": r["created_at"]} for r in rows])


RANGES = {"week": 7, "month": 30, "year": 365}


@bp.get("/api/admin/stats")
@admin_required
def stats():
    d = db()
    rng = request.args.get("range", "month")
    if rng not in RANGES and rng != "all":
        _bad("range must be week|month|year|all.")
    t = now()
    since = 0 if rng == "all" else t - RANGES[rng] * 86400
    base = "FROM play_history p JOIN tracks t ON t.id=p.track_id WHERE p.ts>=? AND p.ts<=?"
    a = (since, t + 1)
    tot = d.one(f"SELECT COALESCE(SUM(p.ms_played),0) ms, COUNT(*) plays, COUNT(DISTINCT p.track_id) uniq, COUNT(DISTINCT p.user_id) users {base}", a)
    rows = d.q(f"SELECT t.*, COUNT(*) pc, SUM(p.ms_played) pms {base} GROUP BY t.id ORDER BY pc DESC, pms DESC, t.id LIMIT 20", a)
    top_tracks = []
    for o, r in zip(core.tracks_out(d, rows, None), rows):
        top_tracks.append({**o, "plays": r["pc"], "ms": r["pms"] or 0})
    top_artists = [{"id": r["id"], "name": r["name"], "image_id": r["image_id"], "plays": r["plays"], "ms": r["ms"] or 0} for r in d.q(
        """SELECT ar.id,ar.name,ar.image_id,COUNT(*) plays,SUM(p.ms_played) ms FROM play_history p JOIN track_artists ta ON ta.track_id=p.track_id
           JOIN artists ar ON ar.id=ta.artist_id WHERE p.ts>=? AND p.ts<=? GROUP BY ar.id ORDER BY plays DESC, ms DESC, ar.id LIMIT 10""", a)]
    top_genres = [{"name": r["name"], "plays": r["plays"], "ms": r["ms"] or 0, "color": core.genre_color(r["name"])} for r in d.q(
        f"""SELECT j.value name, COUNT(*) plays, SUM(p.ms_played) ms FROM play_history p JOIN tracks t ON t.id=p.track_id, json_each(t.genres) j
            WHERE p.ts>=? AND p.ts<=? GROUP BY j.value COLLATE NOCASE ORDER BY plays DESC, ms DESC, name LIMIT 10""", a)]
    by_day = [{"day": r["day"], "ms": r["ms"] or 0, "plays": r["plays"]} for r in d.q(
        f"SELECT date(p.ts,'unixepoch') day, SUM(p.ms_played) ms, COUNT(*) plays {base} GROUP BY day ORDER BY day", a)]
    top_users = [{"id": r["id"], "email": r["email"], "display_name": r["display_name"], "plays": r["plays"], "ms": r["ms"] or 0} for r in d.q(
        """SELECT u.id,u.email,u.display_name,COUNT(*) plays,SUM(p.ms_played) ms FROM play_history p JOIN users u ON u.id=p.user_id
           WHERE p.ts>=? AND p.ts<=? GROUP BY u.id ORDER BY plays DESC, u.id LIMIT 10""", a)]
    return jsonify(range=rng, total_ms=tot["ms"], plays=tot["plays"], unique_tracks=tot["uniq"], active_users=tot["users"],
                   top_tracks=top_tracks, top_artists=top_artists, top_genres=top_genres, top_users=top_users, by_day=by_day)


# =========================================================================== folder import
@bp.post("/api/admin/import-folder")
@admin_required
def import_folder():
    import scanner_import
    b = body()
    path = clean_str(b.get("path"), 4096)
    if not path:
        _bad("path required.")
    rights = workers.rights_from_body(b)
    if rights and "confirmed" in rights:
        rights["confirmed"] = common.truthy(rights["confirmed"])
    res = scanner_import.import_folder(gs(), _uid(), path, after="draft", rights=rights)
    _audit("library.import_folder", path, queued=res["queued"], skipped=res["skipped_duplicates"], errors=len(res["errors"]))
    return jsonify(res), 202


# =========================================================================== submissions (contribution review)
SUB_STATUSES = ("processing", "pending", "approved", "rejected", "failed")


def _sub_out(d, r, detail=False):
    t = d.one("SELECT * FROM tracks WHERE id=?", (r["track_id"],))
    u = d.one("SELECT id,email,display_name FROM users WHERE id=?", (r["user_id"],))
    out = {"id": r["id"], "status": r["status"], "note": r["note"], "created_at": r["created_at"], "job_id": r["job_id"],
           "track_id": r["track_id"], "reviewed_by": r["reviewed_by"], "reviewed_at": r["reviewed_at"],
           "user": dict(u) if u else None}
    if t:
        out["track"] = common.track_detail(d, t["id"], _uid()) if detail else core.tracks_out(d, [t], _uid())[0]
        rt = d.one("SELECT * FROM track_rights WHERE track_id=?", (t["id"],))
        out["rights"] = {"basis": rt["basis"], "confirmed": bool(rt["confirmed"]), "licence": rt["licence"], "credit_text": rt["credit_text"],
                         "source_url": rt["source_url"], "statement": rt["statement"], "holder": rt["holder"]} if rt else None
    return out


def _sub(d, sid):
    return _need(d.one("SELECT * FROM submissions WHERE id=?", (sid,)), "Submission")


@bp.get("/api/admin/submissions")
@admin_required
def submissions_list():
    d = db()
    offset, limit = _page()
    status = request.args.get("status")
    where, params = "1", []
    if status:
        if status not in SUB_STATUSES:
            _bad("status must be " + "|".join(SUB_STATUSES) + ".")
        where, params = "status=?", [status]
    total = d.one(f"SELECT COUNT(*) c FROM submissions WHERE {where}", params)["c"]
    rows = d.q(f"SELECT * FROM submissions WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?", [*params, limit, offset])
    return jsonify(total=total, items=[_sub_out(d, r) for r in rows])


@bp.get("/api/admin/submissions/<int:sid>")
@admin_required
def submission_get(sid):
    d = db()
    return jsonify(_sub_out(d, _sub(d, sid), detail=True))


@bp.patch("/api/admin/submissions/<int:sid>")
@admin_required
def submission_patch(sid):
    d, b = db(), body()
    s = _sub(d, sid)
    if s["status"] in ("approved", "rejected"):
        raise ApiError(409, "already_reviewed", f"Submission is already {s['status']}.")
    meta = workers.clean_meta({**(b.get("metadata") if isinstance(b.get("metadata"), dict) else {}), **b})
    if "title" in meta and not clean_str(meta["title"], 300):
        _bad("title cannot be empty.")
    rights = workers.rights_from_body(b)
    if not meta and not rights and "note" not in b:
        _bad("Nothing to update.", "empty_update")
    with d.tx():
        if meta:
            workers.apply_metadata(d, s["track_id"], meta)
        if rights:
            workers.save_rights(d, s["track_id"], rights, _uid())
        if "note" in b:
            d.x("UPDATE submissions SET note=? WHERE id=?", (clean_str(b["note"], 1000), sid))
        _audit("submission.update", sid, track_id=s["track_id"], fields=sorted(meta) + (["rights"] if rights else []))
    return jsonify(_sub_out(d, _sub(d, sid), detail=True))


@bp.post("/api/admin/submissions/<int:sid>/approve")
@admin_required
def submission_approve(sid):
    d, b = db(), body()
    s = _sub(d, sid)
    if s["status"] != "pending":
        raise ApiError(409, "bad_state", f"Only pending submissions can be approved (this one is {s['status']}).")
    with d.tx():
        rights = workers.rights_from_body(b)
        if rights:
            workers.save_rights(d, s["track_id"], rights, _uid())
        workers.publish_track(d, s["track_id"], _uid())    # 422 rights_required when rights are not confirmed
        d.x("UPDATE submissions SET status='approved', note=?, reviewed_by=?, reviewed_at=? WHERE id=?",
            (clean_str(b.get("note"), 1000) or s["note"], _uid(), now(), sid))
        _audit("submission.approve", sid, track_id=s["track_id"])
    return jsonify(_sub_out(d, _sub(d, sid), detail=True))


@bp.post("/api/admin/submissions/<int:sid>/reject")
@admin_required
def submission_reject(sid):
    d, b = db(), body()
    s = _sub(d, sid)
    if s["status"] not in ("pending", "processing", "failed"):
        raise ApiError(409, "bad_state", f"Submission is already {s['status']}.")
    note = clean_str(b.get("note"), 1000)
    with d.tx():
        d.x("UPDATE submissions SET status='rejected', note=?, reviewed_by=?, reviewed_at=? WHERE id=?", (note, _uid(), now(), sid))
        d.x("UPDATE tracks SET status='draft', updated_at=? WHERE id=? AND status='published'", (now(), s["track_id"]))
        _audit("submission.reject", sid, track_id=s["track_id"], note=note)
    return jsonify(_sub_out(d, _sub(d, sid), detail=True))
