"""Audio streaming (Range/ETag/quality tiers) and cover images."""
from __future__ import annotations

import os

from flask import Blueprint, g, request, send_file

import core
import workers
from auth import login_required, is_admin
from core import ApiError, cfg, db

bp = Blueprint("stream", __name__)
QUALITIES = ("original", "high", "normal", "low")


def pick_file(gs, tid, quality, fmt=None):
    d = gs.db
    if fmt in ("opus", "flac"):
        r = d.one("SELECT * FROM track_files WHERE track_id=? AND kind=?", (tid, fmt))
        if r:
            return r
    if quality in ("normal", "low") and core.transcoding(gs):
        return workers.transcode_tier(gs, tid, quality)
    if quality == "original":
        r = d.one("SELECT * FROM track_files WHERE track_id=? AND kind='original'", (tid,))
        if r:
            return r
    r = d.one("SELECT * FROM track_files WHERE track_id=? AND kind='main'", (tid,))
    if not r:
        raise ApiError(404, "no_audio", "Audio not available for this track.")
    return r


def serve_track(tid, admin, quality, fmt=None):
    gs = core.gs()
    t = core.track_visible(gs.db, tid, admin)
    if not t:
        raise ApiError(404, "not_found", "Track not found.")
    if quality not in QUALITIES:
        raise ApiError(400, "bad_quality", "quality must be original|high|normal|low.")
    f = pick_file(gs, tid, quality, fmt)
    path = core.data_path(gs.cfg, f["path"])
    if not path.is_file():
        raise ApiError(404, "no_audio", "Audio file is missing.")
    st = path.stat()
    resp = send_file(path, mimetype=f["mime"], conditional=True, etag=f"{f['id']}-{st.st_size}-{int(st.st_mtime)}",
                     max_age=3600, last_modified=st.st_mtime)
    resp.headers["Accept-Ranges"] = "bytes"
    resp.headers["Cache-Control"] = "private, max-age=3600"
    if t["replay_gain"] is not None:
        resp.headers["X-ReplayGain-dB"] = str(t["replay_gain"])
    return resp


@bp.get("/api/tracks/<int:tid>/stream")
@login_required
def stream(tid):
    return serve_track(tid, is_admin(), request.args.get("quality", "high"), request.args.get("format"))


def image_allowed(d, r, uid, admin) -> bool:
    if admin or r["owner_id"] == uid:
        return True
    if r["kind"] == "avatar":
        return False
    iid, vis = r["id"], core.VISIBLE
    if d.one(f"SELECT 1 FROM tracks t WHERE t.cover_id=? AND {vis} LIMIT 1", (iid,)):
        return True
    if d.one(f"SELECT 1 FROM albums al WHERE al.cover_id=? AND EXISTS (SELECT 1 FROM tracks t WHERE t.album_id=al.id AND {vis}) LIMIT 1", (iid,)):
        return True
    if d.one("SELECT 1 FROM artists WHERE image_id=? LIMIT 1", (iid,)):
        return True
    return bool(d.one("SELECT 1 FROM playlists WHERE cover_id=? AND user_id=? LIMIT 1", (iid, uid)))


@bp.get("/api/covers/<int:iid>")
@login_required
def cover(iid):
    d = db()
    r = d.one("SELECT * FROM images WHERE id=?", (iid,))
    if not r or not r["path"] or not image_allowed(d, r, g.user["id"], is_admin()):
        raise ApiError(404, "not_found", "Image not found.")
    try:
        size = int(request.args.get("size", 300))
    except ValueError:
        size = 300
    size = next((s for s in workers.IMG_SIZES if size <= s), workers.IMG_SIZES[-1])
    f = core.data_path(cfg(), r["path"]) / f"{size}.jpg"
    if not f.is_file():
        raise ApiError(404, "not_found", "Image not found.")
    resp = send_file(f, mimetype="image/jpeg", conditional=True, etag=f"{iid}-{size}-{r['sha256'][:12] if r['sha256'] else ''}", max_age=86400)
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp
