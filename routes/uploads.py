"""Chunked, resumable uploads for every signed-in user (/api/uploads*).

The same flow backs the admin uploader (/api/admin/uploads*, kept as aliases) and the contribute page:

  POST   /api/uploads                 {filename, size}        -> {upload_id, chunk_size, size}
  PUT    /api/uploads/<id>?offset=N   raw bytes (one chunk)   -> {received}
  GET    /api/uploads/<id>                                    -> {received, size, filename}
  DELETE /api/uploads/<id>
  GET    /api/uploads/limits                                  -> {max_upload_mb, chunk_size, extensions}

Finishing an upload is role specific: admins call /api/admin/uploads/<id>/complete, everyone else calls
/api/contribute/uploads/<id>/complete (which creates a submission for review).

Memory: chunks are streamed from the request body to disk in small pieces, so a request never holds a
whole chunk (or file) in RAM, whatever the chunk size the client picks.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from flask import Blueprint, g, jsonify, request

import core
import workers
from auth import is_admin, login_required
from core import ApiError, body, cfg, clean_str, db, now, to_int
from routes import common

bp = Blueprint("uploads", __name__)

CHUNK_SIZE = 5 * 1024 * 1024
MAX_CHUNK = 16 * 1024 * 1024
UPLOAD_TTL = 24 * 3600
COPY_BUF = 256 * 1024
MAX_OPEN_USER = 20           # unfinished uploads a non-admin may have at once (disk abuse guard)


def _uid():
    return g.user["id"]


def row(d, up):
    r = d.one("SELECT * FROM uploads WHERE id=? AND user_id=?", (up, _uid()))
    if not r:
        raise ApiError(404, "not_found", "Upload not found.")
    return r


def path_of(c, r) -> Path:
    return core.data_path(c, r["path"])


def sweep(d, c):
    """Drop uploads older than UPLOAD_TTL (abandoned partial files)."""
    for r in d.q("SELECT id,path FROM uploads WHERE created_at<?", (now() - UPLOAD_TTL,)):
        try:
            path_of(c, r).unlink(missing_ok=True)
        except ApiError:
            pass
        d.x("DELETE FROM uploads WHERE id=?", (r["id"],))


def start():
    d, c, b = db(), cfg(), body()
    name = Path(clean_str(b.get("filename"), 255)).name
    size = to_int(b.get("size"))
    if not name:
        raise ApiError(422, "bad_value", "filename required.")
    common.audio_ext(name)                      # 415 for non-audio extensions
    if size is None or size <= 0:
        raise ApiError(422, "bad_value", "size must be a positive integer.")
    if size > c.max_upload_mb * 1024 * 1024:
        raise ApiError(413, "too_large", f"File exceeds {c.max_upload_mb} MB.")
    core.require_disk(c)
    if core.disk_usage(c.data).free < size * 2:
        raise ApiError(507, "disk_full", "Not enough free disk space for this upload.")
    sweep(d, c)
    if not is_admin():
        if not core.get_setting(d, "allow_contribute"):
            raise ApiError(403, "contributions_closed", "Contributions are currently disabled.")
        n = d.one("SELECT COUNT(*) n FROM uploads WHERE user_id=?", (_uid(),))["n"]
        if n >= MAX_OPEN_USER:
            raise ApiError(429, "too_many_uploads", "Finish or cancel some uploads before starting more.")
    up = uuid.uuid4().hex
    rel = f"uploads/{up}.part"
    d.x("INSERT INTO uploads(id,user_id,filename,size,received,path,created_at) VALUES (?,?,?,?,0,?,?)", (up, _uid(), name, size, rel, now()))
    (c.data / rel).write_bytes(b"")
    return jsonify(upload_id=up, chunk_size=CHUNK_SIZE, size=size), 201


def status(up):
    r = row(db(), up)
    return jsonify(received=r["received"], size=r["size"], filename=r["filename"])


def put_chunk(up):
    d, c = db(), cfg()
    r = row(d, up)
    offset = to_int(request.args.get("offset"))
    if offset is None or offset < 0:
        raise ApiError(422, "bad_value", "offset query parameter required.")
    if offset != r["received"]:
        raise ApiError(409, "offset_mismatch", "Offset does not match bytes received; resume from 'received'.", received=r["received"])
    core.require_disk(c)
    declared = request.content_length
    if declared is not None:
        if declared > MAX_CHUNK:
            raise ApiError(413, "chunk_too_large", f"Chunks must be at most {MAX_CHUNK} bytes.")
        if declared == 0:
            raise ApiError(400, "empty_chunk", "Empty chunk.")
        if offset + declared > r["size"]:
            raise ApiError(413, "too_large", "Chunk exceeds the declared file size.")
    limit = min(MAX_CHUNK, r["size"] - offset)
    path = path_of(c, r)
    stream = request.stream
    n = 0
    with open(path, "r+b" if path.exists() else "w+b") as fh:
        fh.seek(offset)
        try:
            while True:
                buf = stream.read(COPY_BUF)
                if not buf:
                    break
                n += len(buf)
                if n > limit:
                    code, msg = ("chunk_too_large", f"Chunks must be at most {MAX_CHUNK} bytes.") if n > MAX_CHUNK \
                        else ("too_large", "Chunk exceeds the declared file size.")
                    raise ApiError(413, code, msg)
                fh.write(buf)
        except BaseException:
            fh.truncate(offset)           # never keep half a chunk: the client resumes from 'received'
            raise
        fh.truncate(offset + n)
    if n == 0:
        raise ApiError(400, "empty_chunk", "Empty chunk.")
    received = offset + n
    d.x("UPDATE uploads SET received=? WHERE id=?", (received, up))
    return jsonify(received=received)


def abort(up):
    d, c = db(), cfg()
    r = row(d, up)
    path_of(c, r).unlink(missing_ok=True)
    d.x("DELETE FROM uploads WHERE id=?", (up,))
    return jsonify(ok=True)


def require_complete(d, c, up) -> dict:
    r = row(d, up)
    path = path_of(c, r)
    if r["received"] != r["size"] or not path.exists() or path.stat().st_size != r["size"]:
        raise ApiError(409, "incomplete", "Upload is not complete.", received=r["received"], size=r["size"])
    return r


def take_complete(d, c, up) -> tuple[dict, Path]:
    """Check an upload is whole and move it to a staged path with its real extension.
    The uploads row is deleted; the caller owns the staged file from here on."""
    r = require_complete(d, c, up)
    path = path_of(c, r)
    staged = path.with_name(up + common.audio_ext(r["filename"]))
    path.rename(staged)
    d.x("DELETE FROM uploads WHERE id=?", (up,))
    return dict(r), staged


# ---------------------------------------------------------------------------- routes
@bp.get("/api/uploads/limits")
@login_required
def limits():
    c = cfg()
    return jsonify(max_upload_mb=c.max_upload_mb, chunk_size=CHUNK_SIZE, max_chunk=MAX_CHUNK,
                   extensions=sorted(workers.ALLOWED_EXT),
                   contributions=bool(core.get_setting(db(), "allow_contribute")))


@bp.post("/api/uploads")
@login_required
def r_start():
    return start()


@bp.get("/api/uploads/<up>")
@login_required
def r_status(up):
    return status(up)


@bp.put("/api/uploads/<up>")
@login_required
def r_put(up):
    return put_chunk(up)


@bp.delete("/api/uploads/<up>")
@login_required
def r_abort(up):
    return abort(up)
