"""Contribution flow for any signed-in user (/api/contribute*) and job status polling (/api/jobs/<id>).
Review (list/edit/approve/reject) lives in routes/admin.py."""
from __future__ import annotations

from flask import current_app, Blueprint, g, jsonify, request

import core
import workers
from auth import is_admin, login_required
from core import ApiError, cfg, db, gs, jload, now
from routes import common, uploads

bp = Blueprint("contribute", __name__)

RATE_LIMIT = 20          # contributions per user per hour
RATE_WINDOW = 3600


def _check(d, c, uid, meta, rights):
    """Shared checks for both contribution paths (single request and chunked upload)."""
    if not core.get_setting(d, "allow_contribute"):
        raise ApiError(403, "contributions_closed", "Contributions are currently disabled.")
    core.require_disk(c)
    # Contributors must attest to their rights; admins review the claim before anything becomes public.
    if not rights or not rights.get("confirmed"):
        raise ApiError(422, "rights_required", "Confirm that you have the rights to share this recording.")
    if not (rights.get("basis") or rights.get("licence")):
        raise ApiError(422, "rights_required", "State the basis of your rights (own, licensed, public_domain or permission).")
    ok, retry = core.rate_hit(d, f"contribute:{uid}", RATE_LIMIT, RATE_WINDOW)
    if not ok:
        raise ApiError(429, "rate_limited", "Too many contributions; try again later.", retry_after=retry)


def _submit(d, uid, path, filename, meta, rights, cover_bytes=None):
    try:
        tid, jid = workers.submit_file(gs(), uid, path, filename, meta=meta, rights=rights, after="draft", submission=True)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    if cover_bytes:
        try:
            iid = common.make_image(gs(), cover_bytes, "cover", uid)
            d.x("UPDATE tracks SET cover_id=? WHERE id=?", (iid, tid))
        except ApiError:
            pass                                             # a bad optional cover never blocks the contribution
    sub = d.one("SELECT id FROM submissions WHERE track_id=?", (tid,))
    core.log_activity(d, uid, "contribute", {"track_id": tid, "submission_id": sub["id"], "filename": filename})
    core.audit(d, "contribute.submit", tid, {"submission_id": sub["id"], "job_id": jid}, user_id=uid)
    return jsonify(submission_id=sub["id"], job_id=jid, track_id=tid), 201


@bp.post("/api/contribute")
@login_required
def contribute():
    d, c = db(), cfg()
    uid = g.user["id"]
    if not core.get_setting(d, "allow_contribute"):
        raise ApiError(403, "contributions_closed", "Contributions are currently disabled.")
    f = request.files.get("file")
    if not f:
        raise ApiError(400, "no_file", "Attach an audio file as multipart field 'file'.")
    meta, rights = common.request_meta_and_rights(request.form)
    _check(d, c, uid, meta, rights)
    common.audio_ext(f.filename or "")                      # cheap extension check before streaming to disk
    tmp = common.save_upload(f, c)
    path = common.staged_copy(tmp, f.filename)
    cover = request.files.get("cover")
    cover_bytes = cover.read(workers.MAX_IMAGE_BYTES + 1) if cover else None
    return _submit(d, uid, path, f.filename, meta, rights, cover_bytes)


@bp.post("/api/contribute/uploads/<up>/complete")
@login_required
def contribute_upload(up):
    """Finish a chunked upload (see routes/uploads.py) as a contribution. Body: {metadata fields, rights}."""
    d, c = db(), cfg()
    uid = g.user["id"]
    meta, rights = common.request_meta_and_rights(core.body())
    uploads.require_complete(d, c, up)                       # before the rate limit counts this attempt
    _check(d, c, uid, meta, rights)
    r, staged = uploads.take_complete(d, c, up)
    return _submit(d, uid, staged, r["filename"], meta, rights)


@bp.get("/api/contribute/mine")
@login_required
def mine():
    d = db()
    rows = d.q("""SELECT s.id,s.status,s.note,s.created_at,s.track_id,s.job_id,t.title,
                         (SELECT a.name FROM track_artists ta JOIN artists a ON a.id=ta.artist_id
                           WHERE ta.track_id=t.id ORDER BY ta.position LIMIT 1) artist
                  FROM submissions s JOIN tracks t ON t.id=s.track_id
                  WHERE s.user_id=? ORDER BY s.id DESC LIMIT 500""", (g.user["id"],))
    return jsonify([{"id": r["id"], "title": r["title"], "artist": r["artist"] or "", "status": r["status"], "note": r["note"],
                     "created_at": r["created_at"], "track_id": r["track_id"], "job_id": r["job_id"]} for r in rows])


@bp.get("/api/jobs/<int:jid>")
@login_required
def job(jid):
    d = db()
    r = d.one("SELECT * FROM upload_jobs WHERE id=?", (jid,))
    if not r or (r["user_id"] != g.user["id"] and not is_admin()):
        raise ApiError(404, "not_found", "Job not found.")
    out = workers.job_out(r, getattr(current_app.extensions["gs"], "jobs", None))
    p = jload(r["payload"], {})
    out["filename"] = p.get("filename")
    sub = d.one("SELECT id,status,note FROM submissions WHERE job_id=?", (jid,))
    if sub:
        out["submission"] = {"id": sub["id"], "status": sub["status"], "note": sub["note"]}
    return jsonify(out)
