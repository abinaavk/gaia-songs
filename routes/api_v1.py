"""Agent API  /api/v1  (Bearer token).

Auth, scope and CSRF handling live in auth.py (`load_identity` reads the Bearer token on /api/v1/ only,
`csrf_check` exempts /api/v1/). This module adds: per-call audit log, scope decorators, Idempotency-Key replay,
the track / playlist / job endpoints, and the self-hosted docs (openapi.json, /api/docs, /llms.txt).

Agent tokens never act as admins: they see published tracks plus the tracks their own user owns.
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit

from flask import current_app, Blueprint, Response, g, jsonify, make_response, request

import auth
import core
import scanner_import
import workers
from core import ApiError, body, db, jdump, jload, now, page_args
from routes import common

log = logging.getLogger("gaia.api_v1")
bp = Blueprint("api_v1", __name__)
V1 = "/api/v1"
SCOPES = auth.ALL_SCOPES


# =========================================================================== audit
def audit_note(**kw):
    """Attach extra detail (track_id, job_id, ...) to this call's audit row."""
    if not hasattr(g, "audit_extra"):
        g.audit_extra = {}
    g.audit_extra.update(kw)


def _audit_after(resp):
    """Every /api/v1 call (authenticated or not, success or error) lands in audit_log."""
    try:
        if not request.path.startswith(V1 + "/"):
            return resp
        tok = getattr(g, "token", None)
        user = getattr(g, "user", None)
        detail = {"method": request.method, "path": request.path, "status": resp.status_code,
                  "authenticated": bool(tok), **getattr(g, "audit_extra", {})}
        if request.query_string:
            detail["query_keys"] = sorted(request.args.keys())[:20]
        core.audit(db(), "api_v1.call", f"{request.method} {request.path}"[:200], detail,
                   user_id=user["id"] if user else None, token_id=tok["id"] if tok else None)
        if resp.status_code == 401:
            resp.headers.setdefault("WWW-Authenticate", 'Bearer realm="gaia-songs"')
    except Exception:
        log.exception("api_v1 audit failed")
    return resp


@bp.record_once
def _install_audit(state):
    state.app.after_request(_audit_after)


# =========================================================================== auth decorators
def agent(*scopes):
    """Require a valid Bearer token holding ANY of `scopes` (none = any valid token). Rate-limited per token."""
    def deco(f):
        inner = auth.scope_required(None)(f)

        @wraps(f)
        def w(*a, **k):
            if g.user and g.token and scopes and not (set(scopes) & g.scopes):
                # still count the call against the rate limit, then refuse
                ok, retry = core.rate_hit(db(), f"tok:{g.token['id']}", g.token["rate_limit"], 60)
                if not ok:
                    raise ApiError(429, "rate_limited", "Token rate limit exceeded.", retry_after=retry)
                raise ApiError(403, "insufficient_scope", f"Token lacks scope '{scopes[0]}'.", required=scopes[0])
            return inner(*a, **k)
        return w
    return deco


def _uid() -> int:
    return g.user["id"]


def _visible(alias="t") -> tuple[str, list]:
    return f"{alias}.deleted_at IS NULL AND ({alias}.status='published' OR {alias}.owner_id=?)", [_uid()]


def _get_track(tid, write=False):
    r = db().one("SELECT * FROM tracks WHERE id=? AND deleted_at IS NULL", (tid,))
    if not r or not (r["status"] == "published" or r["owner_id"] == _uid()):
        raise ApiError(404, "not_found", "Track not found.")
    if write and r["owner_id"] != _uid():
        raise ApiError(403, "forbidden", "Agents can only modify tracks owned by their token's user.")
    return r


# =========================================================================== idempotency
def _idem_key():
    k = request.headers.get("Idempotency-Key", "").strip()
    if k and len(k) > 200:
        raise ApiError(400, "bad_idempotency_key", "Idempotency-Key must be at most 200 characters.")
    return k or None


def idem_lookup(fp: str):
    """Return a replay Response when this key was already used with the same request, else None."""
    key = _idem_key()
    if not key:
        return None
    fp = core.sha256_hex(f"{request.method} {request.path}\n{fp}")
    g.idem_fp = fp
    r = db().one("SELECT * FROM idempotency_keys WHERE token_id=? AND key=?", (g.token["id"], key))
    if not r:
        return None
    if r["fingerprint"] != fp:
        raise ApiError(422, "idempotency_key_reused", "This Idempotency-Key was already used with a different request.")
    resp = make_response(r["body"], r["status"])
    resp.mimetype = "application/json"
    resp.headers["Idempotent-Replay"] = "true"
    audit_note(idempotent_replay=True)
    return resp


def reply(obj, status=200):
    resp = jsonify(obj)
    resp.status_code = status
    key = _idem_key()
    if key and status < 300 and getattr(g, "idem_fp", None):
        db().x("INSERT OR IGNORE INTO idempotency_keys(token_id,key,fingerprint,status,body,created_at) VALUES (?,?,?,?,?,?)",
               (g.token["id"], key, g.idem_fp, status, resp.get_data(as_text=True), now()))
    return resp


def _json_fp() -> str:
    return jdump(request.get_json(silent=True) or {})


# =========================================================================== helpers
RIGHTS_REQUIRED_MSG = ("Rights are required: send rights {confirmed:true, licence, credit_text} "
                       "(optional basis: own|licensed|public_domain|permission, source_url, statement, holder).")


def _need_rights(rights):
    r = rights or {}
    if not r.get("confirmed") or not core.clean_str(r.get("licence")) or not core.clean_str(r.get("credit_text")):
        raise ApiError(422, "rights_required", RIGHTS_REQUIRED_MSG)
    if r.get("basis") and r["basis"] not in workers.RIGHTS_BASES:
        raise ApiError(422, "rights_invalid", f"rights.basis must be one of {', '.join(workers.RIGHTS_BASES)}.")


def _want_publish(src) -> bool:
    """Publish only if the token has the `publish` scope (default yes when it has it; `publish:false` opts out)."""
    has = "publish" in g.scopes
    raw = src.get("publish")
    want = has if raw in (None, "") else common.truthy(raw)
    if want and not has:
        raise ApiError(403, "insufficient_scope", "Token lacks scope 'publish'; the track will be saved as a draft.", required="publish")
    return want


def _track_t(rows):
    return core.tracks_out(db(), rows, _uid())


def _note() -> str:
    return f"agent token '{g.token['name']}'"[:200]


def _unlink(*paths):
    for p in paths:
        if p:
            Path(p).unlink(missing_ok=True)


# =========================================================================== tracks
@bp.post(V1 + "/tracks")
@agent("tracks:write")
def upload_track():
    c, gs = core.cfg(), core.gs()
    f = request.files.get("file")
    if not f or not f.filename:
        raise ApiError(400, "no_file", "Attach the audio as multipart field 'file'.")
    meta, rights = common.request_meta_and_rights()
    _need_rights(rights)
    publish = _want_publish(request.form)
    core.require_disk(c)
    common.audio_ext(f.filename)
    tmp = common.save_upload(f, c)
    path = None
    try:
        path = common.staged_copy(tmp, f.filename)
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        replay = idem_lookup(jdump([h.hexdigest(), meta, rights, publish]))
        if replay:
            _unlink(path)
            return replay
        workers.validate_audio(c, path, f.filename)
        dup = common.audio_duplicate(c, gs.db, path)
        if dup:
            raise ApiError(409, "duplicate", "The same audio is already in the library.", track_id=dup["id"])
        tid, jid = workers.submit_file(gs, _uid(), path, f.filename, meta=meta, rights=rights, after="draft",
                                       autopublish=publish, source_note=_note())
    except BaseException:
        _unlink(tmp, path)
        raise
    audit_note(track_id=tid, job_id=jid, publish=publish)
    core.log_activity(gs.db, _uid(), "upload", {"track_id": tid, "via": "agent_api"})
    return reply(_accepted(tid, jid, publish), 202)


def _accepted(tid, jid, publish):
    return {"track_id": tid, "job_id": jid, "status": "processing", "will_publish": publish,
            "status_url": f"{V1}/jobs/{jid}", "track_url": f"{V1}/tracks/{tid}"}


def _host_allowed(host: str) -> bool:
    """GSONGS_IMPORT_ALLOWLIST entries that are not filesystem paths are host patterns ('example.org', '*.example.org')."""
    pats = [p.lower() for p in core.cfg().import_allowlist if not p.startswith(("/", "~", ".")) and ":\\" not in p and "\\" not in p]
    if not pats:
        return True
    host = host.lower()
    return any(host == p or (p.startswith("*.") and host.endswith(p[1:])) or (p.startswith(".") and host.endswith(p)) for p in pats)


@bp.post(V1 + "/tracks/import-url")
@agent("tracks:write")
def import_url():
    gs = core.gs()
    b = body()
    url = core.clean_str(b.get("url"), 2000)
    if not url:
        raise ApiError(400, "bad_request", "JSON body needs 'url' (https:// link straight to an audio file).")
    host, _ = scanner_import.validate_url(url)          # https only, no creds/ports, DNS must be public
    if not _host_allowed(host):
        raise ApiError(403, "host_not_allowed", "This host is not in GSONGS_IMPORT_ALLOWLIST.")
    meta, rights = common.request_meta_and_rights(b)
    _need_rights(rights)
    rights.setdefault("source_url", url)
    publish = _want_publish(b)
    core.require_disk(gs.cfg)
    replay = idem_lookup(jdump([url, meta, rights, publish]))
    if replay:
        return replay
    d = gs.db
    title = meta.get("title") or Path(urlsplit(url).path).stem[:200] or "Untitled"
    with d.tx():
        tid = d.x("INSERT INTO tracks(title,status,owner_id,original_name,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                  (title, "processing", _uid(), Path(urlsplit(url).path).name[:255] or None, now(), now())).lastrowid
        workers.save_rights(d, tid, rights, _uid())
        jid = gs.jobs.enqueue("import_url", {"url": url, "filename": Path(urlsplit(url).path).name, "meta": meta, "after": "draft",
                                             "autopublish": publish, "source_note": _note()}, user_id=_uid(), track_id=tid)
    audit_note(track_id=tid, job_id=jid, host=host, publish=publish)
    return reply(_accepted(tid, jid, publish), 202)


@bp.get(V1 + "/jobs/<int:jid>")
@agent("tracks:write", "tracks:read")
def get_job(jid):
    r = db().one("SELECT * FROM upload_jobs WHERE id=? AND user_id=?", (jid, _uid()))
    if not r:
        raise ApiError(404, "not_found", "Job not found.")
    out = workers.job_out(r, getattr(current_app.extensions["gs"], "jobs", None))
    out["done"] = r["state"] in ("done", "failed", "cancelled")
    if r["track_id"] and r["state"] == "failed" and (r["result"] or "").find("track_id") >= 0:
        out["duplicate_of"] = jload(r["result"], {}).get("track_id")
    return jsonify(out)


@bp.get(V1 + "/tracks")
@agent("tracks:read")
def list_tracks():
    d = db()
    offset, limit = page_args(50, 200)
    vis, params = _visible()
    where = [vis]
    if request.args.get("mine") in ("1", "true"):
        where.append("t.owner_id=?")
        params.append(_uid())
    st = request.args.get("status")
    if st:
        if st not in ("processing", "draft", "published", "failed", "pending"):
            raise ApiError(422, "bad_value", "status must be processing, draft, published, pending or failed.")
        where.append("t.status=?")
        params.append(st)
    q = (request.args.get("q") or "").strip()
    if q:
        fq = core.fts_query(q)
        if not fq:
            return jsonify(total=0, items=[], offset=offset, limit=limit)
        where.append("t.id IN (SELECT ref FROM search_idx WHERE search_idx MATCH ? AND kind='track')")
        params.append(fq)
    w = " AND ".join(where)
    total = d.one(f"SELECT COUNT(*) c FROM tracks t WHERE {w}", params)["c"]
    rows = d.q(f"SELECT t.* FROM tracks t WHERE {w} ORDER BY t.id DESC LIMIT ? OFFSET ?", [*params, limit, offset])
    return jsonify(total=total, offset=offset, limit=limit, items=_track_t(rows))


@bp.get(V1 + "/tracks/<int:tid>")
@agent("tracks:read")
def get_track(tid):
    r = _get_track(tid)
    out = common.track_detail(db(), tid, _uid())
    if r["owner_id"] != _uid():                # others see public metadata only
        for k in ("owner_id", "original_name", "files"):
            out.pop(k, None)
    return jsonify(out)


@bp.patch(V1 + "/tracks/<int:tid>")
@agent("tracks:write")
def patch_track(tid):
    d = db()
    r = _get_track(tid, write=True)
    b = body()
    if not b:
        raise ApiError(400, "bad_request", "JSON body required.")
    if r["status"] == "processing":
        raise ApiError(409, "processing", "Track is still processing; try again when the job is done.")
    meta, rights = common.request_meta_and_rights(b)
    want = None
    if "status" in b or "publish" in b:
        want = b.get("status") if "status" in b else ("published" if common.truthy(b["publish"]) else "draft")
        if want not in ("published", "draft"):
            raise ApiError(422, "bad_value", "status must be 'published' or 'draft'.")
        if "publish" not in g.scopes:
            raise ApiError(403, "insufficient_scope", "Token lacks scope 'publish'.", required="publish")
    with d.tx():
        if meta:
            workers.apply_metadata(d, tid, meta)
        if rights:
            if rights.get("basis") and rights["basis"] not in workers.RIGHTS_BASES:
                raise ApiError(422, "rights_invalid", f"rights.basis must be one of {', '.join(workers.RIGHTS_BASES)}.")
            workers.save_rights(d, tid, rights, _uid())
        if want == "published":
            workers.publish_track(d, tid, _uid())
        elif want == "draft" and r["status"] == "published":
            d.x("UPDATE tracks SET status='draft', updated_at=? WHERE id=?", (now(), tid))
        d.x("UPDATE tracks SET updated_at=? WHERE id=?", (now(), tid))
    audit_note(track_id=tid, fields=sorted(meta) + (["rights"] if rights else []) + (["status"] if want else []))
    return jsonify(common.track_detail(d, tid, _uid()))


@bp.delete(V1 + "/tracks/<int:tid>")
@agent("tracks:write")
def delete_track(tid):
    d = db()
    _get_track(tid, write=True)
    d.x("UPDATE tracks SET deleted_at=?, updated_at=? WHERE id=?", (now(), now(), tid))
    audit_note(track_id=tid)
    return jsonify(ok=True, id=tid, note="Moved to trash; an admin can restore it.")


# =========================================================================== library (read)
@bp.get(V1 + "/albums")
@agent("library:read")
def list_albums():
    offset, limit = page_args(50, 200)
    rows = db().q("""SELECT al.id,al.title,al.year,a.name album_artist,COUNT(t.id) track_count FROM albums al
                     LEFT JOIN artists a ON a.id=al.album_artist_id JOIN tracks t ON t.album_id=al.id
                     WHERE t.status='published' AND t.deleted_at IS NULL GROUP BY al.id ORDER BY al.title COLLATE NOCASE LIMIT ? OFFSET ?""",
                  (limit, offset))
    return jsonify(items=[dict(r) for r in rows], offset=offset, limit=limit)


@bp.get(V1 + "/artists")
@agent("library:read")
def list_artists():
    offset, limit = page_args(50, 200)
    rows = db().q("""SELECT a.id,a.name,COUNT(DISTINCT t.id) track_count FROM artists a JOIN track_artists ta ON ta.artist_id=a.id
                     JOIN tracks t ON t.id=ta.track_id WHERE t.status='published' AND t.deleted_at IS NULL
                     GROUP BY a.id ORDER BY a.name COLLATE NOCASE LIMIT ? OFFSET ?""", (limit, offset))
    return jsonify(items=[dict(r) for r in rows], offset=offset, limit=limit)


@bp.get(V1 + "/genres")
@agent("library:read")
def list_genres():
    counts: dict[str, int] = {}
    for r in db().q("SELECT genres FROM tracks WHERE status='published' AND deleted_at IS NULL"):
        for gname in jload(r["genres"], []) or []:
            counts[gname] = counts.get(gname, 0) + 1
    return jsonify(items=[{"name": n, "count": c} for n, c in sorted(counts.items(), key=lambda x: x[0].casefold())])


# =========================================================================== playlists
MAX_PLAYLISTS, MAX_PL_TRACKS = 500, 5000


def _my_playlist(pid, write=False):
    p = db().one("SELECT * FROM playlists WHERE id=?", (pid,))
    if not p or (p["user_id"] != _uid() and (write or not p["is_public"])):
        raise ApiError(404, "not_found", "Playlist not found.")
    return p


def _pl_out(p, with_tracks=False):
    d = db()
    vis, params = _visible()
    r = d.one(f"SELECT COUNT(*) n, COALESCE(SUM(t.duration_ms),0) dur FROM playlist_tracks pt JOIN tracks t ON t.id=pt.track_id "
              f"WHERE pt.playlist_id=? AND {vis}", [p["id"], *params])
    out = {"id": p["id"], "name": p["name"], "description": p["description"], "is_public": bool(p["is_public"]),
           "is_smart": bool(p["rules"]), "owner_id": p["user_id"], "track_count": r["n"], "duration_ms": r["dur"],
           "created_at": p["created_at"], "updated_at": p["updated_at"]}
    if with_tracks:
        rows = d.q(f"SELECT pt.id eid, t.* FROM playlist_tracks pt JOIN tracks t ON t.id=pt.track_id WHERE pt.playlist_id=? AND {vis} "
                   f"ORDER BY pt.position, pt.id", [p["id"], *params])
        items = _track_t(rows)
        for it, row in zip(items, rows):
            it["entry_id"] = row["eid"]
        out["tracks"] = items
    return out


def _add_tracks(pid, ids):
    d = db()
    if not isinstance(ids, list) or not ids or len(ids) > 1000:
        raise ApiError(422, "bad_value", "track_ids must be a list of 1-1000 integers.")
    clean = []
    for x in ids:
        i = core.to_int(x)
        if i is None:
            raise ApiError(422, "bad_value", "track_ids must be integers.")
        clean.append(i)
    vis, params = _visible()
    ok = {r["id"] for r in d.q(f"SELECT t.id FROM tracks t WHERE t.id IN ({','.join('?' * len(clean))}) AND {vis}", [*clean, *params])}
    missing = [i for i in clean if i not in ok]
    if missing:
        raise ApiError(404, "not_found", "Some tracks do not exist or are not visible.", missing=missing[:50])
    if d.one("SELECT COUNT(*) c FROM playlist_tracks WHERE playlist_id=?", (pid,))["c"] + len(clean) > MAX_PL_TRACKS:
        raise ApiError(409, "limit", "Playlist is full.")
    pos = d.one("SELECT COALESCE(MAX(position),0) m FROM playlist_tracks WHERE playlist_id=?", (pid,))["m"]
    t = now()
    for i, tid in enumerate(clean):
        d.x("INSERT INTO playlist_tracks(playlist_id,track_id,position,added_at) VALUES (?,?,?,?)", (pid, tid, pos + 1 + i, t))
    d.x("UPDATE playlists SET updated_at=? WHERE id=?", (t, pid))
    return len(clean)


@bp.get(V1 + "/playlists")
@agent("library:read")
def list_playlists():
    rows = db().q("SELECT * FROM playlists WHERE user_id=? ORDER BY updated_at DESC", (_uid(),))
    return jsonify(items=[_pl_out(p) for p in rows])


@bp.post(V1 + "/playlists")
@agent("playlists:write")
def create_playlist():
    d, b = db(), body()
    name = core.clean_str(b.get("name"), 120)
    if not name:
        raise ApiError(422, "bad_value", "'name' is required.")
    replay = idem_lookup(_json_fp())
    if replay:
        return replay
    if d.one("SELECT COUNT(*) c FROM playlists WHERE user_id=?", (_uid(),))["c"] >= MAX_PLAYLISTS:
        raise ApiError(409, "limit", "Playlist limit reached.")
    t = now()
    with d.tx():
        pid = d.x("INSERT INTO playlists(user_id,name,description,is_public,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                  (_uid(), name, core.clean_str(b.get("description"), 2000), 1 if common.truthy(b.get("is_public", False)) else 0, t, t)).lastrowid
        if b.get("track_ids"):
            _add_tracks(pid, b["track_ids"])
    core.log_activity(d, _uid(), "playlist_create", {"playlist_id": pid, "name": name, "via": "agent_api"})
    audit_note(playlist_id=pid)
    return reply(_pl_out(d.one("SELECT * FROM playlists WHERE id=?", (pid,)), True), 201)


@bp.get(V1 + "/playlists/<int:pid>")
@agent("library:read")
def get_playlist(pid):
    return jsonify(_pl_out(_my_playlist(pid), True))


@bp.post(V1 + "/playlists/<int:pid>/tracks")
@agent("playlists:write")
def playlist_add(pid):
    d, b = db(), body()
    p = _my_playlist(pid, write=True)
    if p["rules"]:
        raise ApiError(409, "smart_playlist", "Smart playlists fill themselves; edit the rules in the app.")
    ids = b.get("track_ids") if "track_ids" in b else ([b["track_id"]] if "track_id" in b else None)
    with d.tx():
        n = _add_tracks(pid, ids)
    audit_note(playlist_id=pid, added=n)
    return jsonify(_pl_out(d.one("SELECT * FROM playlists WHERE id=?", (pid,)), True)), 201


@bp.delete(V1 + "/playlists/<int:pid>/tracks/<int:tid>")
@agent("playlists:write")
def playlist_remove(pid, tid):
    d = db()
    _my_playlist(pid, write=True)
    n = d.x("DELETE FROM playlist_tracks WHERE playlist_id=? AND track_id=?", (pid, tid)).rowcount
    if not n:
        raise ApiError(404, "not_found", "That track is not in the playlist.")
    d.x("UPDATE playlists SET updated_at=? WHERE id=?", (now(), pid))
    audit_note(playlist_id=pid, removed=n)
    return jsonify(ok=True, removed=n)


# =========================================================================== docs (single source: ENDPOINTS)
RIGHTS_DOC = "rights {confirmed:true, licence, credit_text, basis?, source_url?, statement?, holder?}"
E = lambda method, path, scope, summary, query=(), bodydoc=None, ctype="application/json", resp="200": dict(
    method=method, path=path, scope=scope, summary=summary, query=list(query), body=bodydoc, ctype=ctype, resp=resp)
ENDPOINTS = [
    E("POST", "/tracks", "tracks:write", "Upload an audio file (async). Returns 202 with job_id. Saved as a draft unless the token has the publish scope.",
      bodydoc="multipart/form-data: file (required), metadata (JSON object: title, artist, album, year, genres, ...), "
              "rights (JSON object, required): " + RIGHTS_DOC + ", publish (true|false, needs publish scope). Header Idempotency-Key supported.",
      ctype="multipart/form-data", resp="202"),
    E("POST", "/tracks/import-url", "tracks:write", "Import audio from an HTTPS URL (async). SSRF-protected, max 3 redirects, size capped, content checked with ffprobe.",
      bodydoc="JSON: url (https, direct link to an audio file), metadata fields (title, artist, ...), rights (required): " + RIGHTS_DOC + ", publish?", resp="202"),
    E("GET", "/jobs/{id}", "tracks:write or tracks:read", "Poll an upload/import job. state: queued|running|done|failed|cancelled."),
    E("GET", "/tracks", "tracks:read", "List/search tracks (published plus your own drafts).",
      query=[("q", "search text"), ("mine", "1 = only tracks you own"), ("status", "processing|draft|published|failed"), ("offset", "default 0"), ("limit", "default 50, max 200")]),
    E("GET", "/tracks/{id}", "tracks:read", "Track metadata with codec info, licence and credit."),
    E("PATCH", "/tracks/{id}", "tracks:write", "Edit metadata/rights of a track you own. status:'published'|'draft' needs the publish scope.",
      bodydoc="JSON: any of title, artist, artists, album, album_artist, track_no, disc_no, year, genres, explicit, composer, label, isrc, notes, lyrics_text, lyrics_lrc, rights, status"),
    E("DELETE", "/tracks/{id}", "tracks:write", "Move a track you own to the trash (an admin can restore it)."),
    E("GET", "/albums", "library:read", "List albums with published tracks.", query=[("offset", ""), ("limit", "")]),
    E("GET", "/artists", "library:read", "List artists with published tracks.", query=[("offset", ""), ("limit", "")]),
    E("GET", "/genres", "library:read", "List genres with counts."),
    E("GET", "/playlists", "library:read", "List your playlists."),
    E("POST", "/playlists", "playlists:write", "Create a playlist.", bodydoc="JSON: name (required), description, is_public, track_ids", resp="201"),
    E("GET", "/playlists/{id}", "library:read", "Playlist with its tracks (each has entry_id)."),
    E("POST", "/playlists/{id}/tracks", "playlists:write", "Append tracks.", bodydoc="JSON: track_ids [int] (or track_id)", resp="201"),
    E("DELETE", "/playlists/{id}/tracks/{track_id}", "playlists:write", "Remove a track (all its entries) from a playlist."),
    E("GET", "/openapi.json", "none", "This API as OpenAPI 3.1."),
]
ERRORS = [("400", "bad_request / bad_url / https_required"), ("401", "unauthorized (missing, unknown, revoked or expired token)"),
          ("403", "insufficient_scope, ssrf_blocked, host_not_allowed"), ("404", "not_found"),
          ("409", "duplicate (same audio already present; body has track_id), not_ready, processing"),
          ("413", "too_large"), ("415", "unsupported_type / invalid_audio / bad_content_type"),
          ("422", "rights_required, rights_invalid, bad_value, idempotency_key_reused"), ("429", "rate_limited (see Retry-After)")]


def _server_url() -> str:
    return core.cfg().base_url or request.host_url.rstrip("/")


def openapi_spec() -> dict:
    paths: dict = {}
    for e in ENDPOINTS:
        op = {"summary": e["summary"], "operationId": (e["method"] + e["path"]).replace("/", "_").replace("{", "").replace("}", "").lower(),
              "tags": ["agent"], "responses": {e["resp"]: {"description": "Success"}, "default": {"description": "Error",
              "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}}}
        if e["scope"] != "none":
            op["security"] = [{"bearer": [s.strip() for s in e["scope"].replace(" or ", ",").split(",")]}]
        else:
            op["security"] = []
        params = [{"name": n, "in": "path", "required": True, "schema": {"type": "integer"}} for n in
                  [seg[1:-1] for seg in e["path"].split("/") if seg.startswith("{")]]
        params += [{"name": n, "in": "query", "description": d, "schema": {"type": "string"}} for n, d in e["query"]]
        if params:
            op["parameters"] = params
        if e["body"]:
            op["requestBody"] = {"required": True, "description": e["body"], "content": {e["ctype"]: {"schema": {"type": "object"}}}}
        if e["method"] in ("POST", "PATCH"):
            op.setdefault("parameters", []).append({"name": "Idempotency-Key", "in": "header", "required": False, "schema": {"type": "string"},
                                                     "description": "Replays the original response when a request is retried with the same key."})
        paths.setdefault(V1 + e["path"], {})[e["method"].lower()] = op
    return {
        "openapi": "3.1.0",
        "info": {"title": "Gaia Songs Agent API", "version": core.VERSION,
                 "description": "Bearer-token API for scripts and AI agents. Tokens are created by an admin; see docs/AGENT_TOKENS.md. "
                                "Uploads need confirmed rights (licence + credit) and are drafts unless the token has the publish scope."},
        "servers": [{"url": _server_url()}],
        "components": {"securitySchemes": {"bearer": {"type": "http", "scheme": "bearer", "description": "Token starting with gsk_"}},
                       "schemas": {"Error": {"type": "object", "required": ["error", "message"],
                                             "properties": {"error": {"type": "string"}, "message": {"type": "string"}}}}},
        "paths": paths,
    }


@bp.get(V1 + "/openapi.json")
def openapi_json():
    return jsonify(openapi_spec())


@bp.get("/api/docs")
def docs_html():
    h = html.escape
    rows = []
    for e in ENDPOINTS:
        q = "".join(f"<li><code>{h(n)}</code> {h(d)}</li>" for n, d in e["query"])
        rows.append(f"<section><h3><span class='m {e['method']}'>{e['method']}</span> <code>{V1}{h(e['path'])}</code></h3>"
                    f"<p>{h(e['summary'])}</p><p class='s'>Scope: <code>{h(e['scope'])}</code> &middot; success: {e['resp']}</p>"
                    + (f"<ul>{q}</ul>" if q else "") + (f"<p><b>Body</b> ({h(e['ctype'])}): {h(e['body'])}</p>" if e["body"] else "") + "</section>")
    errs = "".join(f"<tr><td>{c}</td><td>{h(m)}</td></tr>" for c, m in ERRORS)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Gaia Songs Agent API</title><style>
body{{font:16px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;background:#111;color:#e8e8e8}}
a{{color:#7fd1ff}}code,pre{{background:#222;padding:.1em .35em;border-radius:4px}}pre{{padding:.8em;overflow:auto}}
section{{border-top:1px solid #333;padding:.5rem 0}}.m{{font-size:.75em;padding:.1em .5em;border-radius:4px;background:#345}}
.GET{{background:#1d5c3a}}.POST{{background:#1d4a7a}}.PATCH{{background:#7a5a1d}}.DELETE{{background:#7a2a2a}}.s{{color:#aaa}}
td{{padding:.2em .8em;border-bottom:1px solid #333}}</style></head><body>
<h1>Gaia Songs Agent API</h1>
<p>Base URL <code>{h(_server_url())}{V1}</code> &middot; machine-readable: <a href="{V1}/openapi.json">openapi.json</a> &middot; <a href="/llms.txt">llms.txt</a></p>
<h2>Authentication</h2>
<p>Create a token in Admin, Tokens (shown once). Send <code>Authorization: Bearer gsk_...</code> over HTTPS. No cookies and no
<code>X-Request</code> header are needed. Scopes: {', '.join(f'<code>{s}</code>' for s in SCOPES)}. Each token has a rate limit per minute
(429 with <code>Retry-After</code>). Every call is written to the audit log.</p>
<pre>curl -H "Authorization: Bearer $GSONGS_TOKEN" -H "Idempotency-Key: $(uuidgen)" \\
  -F file=@song.mp3 -F 'metadata={{"title":"Song","artist":"Me"}}' \\
  -F 'rights={{"confirmed":true,"licence":"CC BY 4.0","credit_text":"Me, CC BY 4.0"}}' {h(_server_url())}{V1}/tracks</pre>
<h2>Rules</h2><ul><li>Only upload audio you have the rights to; <code>rights</code> is mandatory.</li>
<li>Uploads are asynchronous: poll <code>/jobs/{{id}}</code> until <code>done</code>. Drafts become public only through the <code>publish</code> scope or an admin.</li>
<li><code>Idempotency-Key</code> on POST/PATCH makes retries safe; reuse with a different request returns 422.</li>
<li>Duplicate audio is rejected with 409 and the existing <code>track_id</code>.</li>
<li>URL import: HTTPS only, public addresses only (re-checked on every redirect, max 3), size and time limited. No page scraping: link straight to the audio file.</li></ul>
<h2>Endpoints</h2>{''.join(rows)}
<h2>Errors</h2><p>JSON <code>{{"error": code, "message": text}}</code>.</p><table>{errs}</table></body></html>"""
    return Response(page, mimetype="text/html")


@bp.get("/llms.txt")
def llms_txt():
    base = _server_url()
    lines = ["# Gaia Songs", "",
             "> Self-hosted music library. Agents use a Bearer-token JSON API to add songs and manage playlists.", "",
             f"- API base: {base}{V1}", f"- OpenAPI: {base}{V1}/openapi.json", f"- Human docs: {base}/api/docs", "",
             "## Auth", "Authorization: Bearer gsk_... (token from an admin; scopes: " + " ".join(SCOPES) + ").",
             "No cookies or CSRF header needed. Rate limited per token (429 + Retry-After). Use Idempotency-Key on POST/PATCH.", "",
             "## Rules for agents",
             "- Only upload audio you have the right to share. Always send rights {confirmed:true, licence, credit_text}.",
             "- Uploads are drafts unless your token has the publish scope. Do not ask for publish unless you are trusted.",
             "- Duplicate audio returns 409 with the existing track_id: use it instead of re-uploading.",
             "- import-url needs a direct https link to an audio file; no scraping or streaming-site rips.",
             "- Poll GET /jobs/{id} until state is done or failed.", "", "## Endpoints"]
    for e in ENDPOINTS:
        lines.append(f"- {e['method']} {V1}{e['path']} [{e['scope']}]: {e['summary']}")
    return Response("\n".join(lines) + "\n", mimetype="text/plain")
