"""Helpers shared by the admin, contribute and agent (api_v1) blueprints."""
from __future__ import annotations

import io
import json
import re
import uuid
from pathlib import Path

from flask import request

import core
import workers
from core import ApiError


def truthy(v) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on") if not isinstance(v, bool) else v


def json_field(raw, what="metadata") -> dict:
    """Parse a JSON object sent as a multipart text field (or already a dict)."""
    if raw in (None, ""):
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw)
    except (TypeError, ValueError):
        raise ApiError(400, "bad_json", f"'{what}' must be a JSON object.")
    if not isinstance(v, dict):
        raise ApiError(400, "bad_json", f"'{what}' must be a JSON object.")
    return v


META_KEYS = {"title", "artist", "artists", "album", "album_artist", "track_no", "disc_no", "year", "genres", "explicit",
             "composer", "label", "isrc", "notes", "lyrics_text", "lyrics_lrc"}


def request_meta_and_rights(src: dict | None = None):
    """Metadata + rights from a multipart form (`metadata` JSON field and/or flat fields) or a JSON body."""
    if src is None:
        src = request.form if request.form else (request.get_json(silent=True) or {})
    meta = dict(json_field(src.get("metadata")))
    for k in META_KEYS:
        if k in src and k not in meta:
            meta[k] = src.get(k)
    if isinstance(meta.get("genres"), str):
        meta["genres"] = [x.strip() for x in re.split(r"[;,]", meta["genres"]) if x.strip()]
    flat = {k: src.get(k) for k in src if k in ("licence", "credit_text", "source_url", "statement", "basis",
                                                  "rights_holder", "rights_confirmed")}
    merged = dict(meta)
    if "rights" in src:
        merged["rights"] = json_field(src.get("rights"), "rights")
    elif isinstance(meta.get("rights"), dict):
        merged["rights"] = meta["rights"]
    merged.update(flat)
    rights = workers.rights_from_body(merged)
    if rights and "confirmed" in rights:
        rights["confirmed"] = truthy(rights["confirmed"])
    return workers.clean_meta(meta), rights


def save_upload(fs, c, max_bytes=None) -> Path:
    """Stream a werkzeug FileStorage into data/tmp (size-capped). Returns the path."""
    max_bytes = max_bytes or c.max_upload_mb * 1024 * 1024
    dest = c.data / "tmp" / f"up_{uuid.uuid4().hex}"
    size = 0
    try:
        with open(dest, "wb") as fh:
            while True:
                chunk = fs.stream.read(1 << 20)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise ApiError(413, "too_large", f"File exceeds {c.max_upload_mb} MB.")
                fh.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    if size == 0:
        dest.unlink(missing_ok=True)
        raise ApiError(400, "empty_file", "The uploaded file is empty.")
    return dest


def audio_ext(name: str) -> str:
    ext = Path(name or "").suffix.lower()
    if ext not in workers.ALLOWED_EXT:
        raise ApiError(415, "unsupported_type", f"Extension '{ext}' is not an allowed audio type.")
    return ext


def staged_copy(path: Path, name: str) -> Path:
    """Give a temp file its real extension (ingest derives mime/original name from it)."""
    final = path.with_name(path.name + audio_ext(name))
    path.rename(final)
    return final


def square_crop(data: bytes) -> bytes:
    """Centre-crop to a square and re-encode as JPEG (validates the image, strips metadata)."""
    from PIL import Image
    if len(data) > workers.MAX_IMAGE_BYTES:
        raise ApiError(413, "image_too_large", "Image exceeds 12 MB.")
    Image.MAX_IMAGE_PIXELS = 60_000_000
    try:
        im = Image.open(io.BytesIO(data))
        if im.format not in ("JPEG", "PNG", "WEBP", "GIF", "BMP"):
            raise ApiError(415, "invalid_image", "Unsupported image format.")
        workers.shrink_on_load(im)
        im.load()
    except ApiError:
        raise
    except Exception:
        raise ApiError(415, "invalid_image", "File is not a valid image.")
    im = im.convert("RGB")
    s = min(im.size)
    im = im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width - s) // 2 + s, (im.height - s) // 2 + s))
    im.thumbnail((workers.DECODE_MAX, workers.DECODE_MAX), Image.LANCZOS)   # nothing larger is ever served
    out = io.BytesIO()
    im.save(out, "JPEG", quality=92)
    return out.getvalue()


def make_image(gs, data: bytes, kind: str, owner_id) -> int:
    return workers.process_image(gs, square_crop(data), kind, owner_id)


def read_image_upload() -> bytes:
    f = request.files.get("file") or request.files.get("image") or request.files.get("cover")
    if not f:
        raise ApiError(400, "no_file", "Attach an image as multipart field 'file'.")
    return f.read(workers.MAX_IMAGE_BYTES + 1)


def replace_image(gs, table: str, row_id: int, col: str, new_id: int):
    """Point table.col at new_id and drop the previous image (if no longer used by that column)."""
    d = gs.db
    old = d.one(f"SELECT {col} c FROM {table} WHERE id=?", (row_id,))["c"]
    d.x(f"UPDATE {table} SET {col}=? WHERE id=?", (new_id, row_id))
    if old and old != new_id:
        used = any(d.one(f"SELECT 1 FROM {t} WHERE {c}=? LIMIT 1", (old,)) for t, c in
                   (("tracks", "cover_id"), ("albums", "cover_id"), ("artists", "image_id"), ("playlists", "cover_id"),
                    ("users", "avatar_id")))
        if not used:
            workers.delete_image_files(gs, old)
            d.x("DELETE FROM images WHERE id=?", (old,))


def track_detail(d, tid, uid=None) -> dict | None:
    """Full track object (T + info + rights + files) regardless of visibility; caller authorises."""
    r = d.one("SELECT t.* FROM tracks t WHERE t.id=?", (tid,))
    if not r:
        return None
    out = core.tracks_out(d, [r], uid)[0]
    out["info"] = core.track_info(d, r)
    out["deleted_at"] = r["deleted_at"]
    out["owner_id"] = r["owner_id"]
    out["created_at"] = r["created_at"]
    out["published_at"] = r["published_at"]
    out["original_name"] = r["original_name"]
    out["files"] = [{"kind": f["kind"], "tier": f["tier"], "mime": f["mime"], "codec": f["codec"], "bitrate": f["bitrate"], "size": f["size"]}
                    for f in d.q("SELECT * FROM track_files WHERE track_id=? AND kind!='cache'", (tid,))]
    return out


def audio_duplicate(c, d, path: Path):
    """Return the existing track row whose decoded-audio hash matches `path` (or None). Skipped when conversion is off."""
    if not core.transcoding(core.gs()):
        return None
    h = workers.audio_hash(c, path)
    if not h:
        return None
    return d.one("SELECT id FROM tracks WHERE audio_hash=? AND deleted_at IS NULL AND status!='failed'", (h,))
