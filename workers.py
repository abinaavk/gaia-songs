"""Audio/image processing and the persisted in-process job queue."""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

import core
from core import ApiError, jdump, jload, now

log = logging.getLogger("gaia.workers")

ALLOWED_EXT = {".mp3", ".flac", ".wav", ".aiff", ".aif", ".m4a", ".mp4", ".ogg", ".oga", ".opus", ".aac"}
ALLOWED_FORMATS = {"mp3", "flac", "wav", "aiff", "mov", "mp4", "m4a", "ogg", "aac"}
MAX_DURATION_S = 6 * 3600
IMG_SIZES = (96, 300, 800)
MAX_IMAGE_BYTES = 12 * 1024 * 1024
RIGHTS_BASES = ("own", "licensed", "public_domain", "permission")


# --------------------------------------------------------------------------- ffmpeg helpers
def _bin(c, name):
    p = c.ffmpeg if name == "ffmpeg" else c.ffprobe
    if not p:
        raise ApiError(503, "ffmpeg_missing", f"{name} is not installed (set GSONGS_{name.upper()} or install ffmpeg).")
    return p


def run(cmd, timeout=600, capture=True):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, stdin=subprocess.DEVNULL)


STALL_S = 120          # ffmpeg that reports no progress for this long is stopped
JOB_STALE_S = 180      # a running job with no sign of life for this long is recovered
MAX_ATTEMPTS = 3


def run_progress(cmd, duration_ms=None, on_progress=None, timeout=1800, stall=STALL_S):
    """Run an ffmpeg command, reporting 0..1 through on_progress, and stop it if it stops moving.

    ffmpeg must not write its output to stdout: progress lines arrive there.
    """
    cmd = [cmd[0], "-progress", "pipe:1", "-nostats", *cmd[1:]]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
    lines: queue.Queue = queue.Queue()
    err = []
    threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True).start()

    def _read():
        for ln in p.stdout:
            lines.put(ln)
        lines.put(None)

    threading.Thread(target=_read, daemon=True).start()
    start = last = time.time()
    total_us = (duration_ms or 0) * 1000
    try:
        while True:
            try:
                ln = lines.get(timeout=2)
            except queue.Empty:
                ln = b""
            t = time.time()
            if ln is None:
                break
            if ln:
                last = t
                if ln.startswith((b"out_time_us=", b"out_time_ms=")) and total_us and on_progress:
                    try:
                        on_progress(min(1.0, max(0.0, int(ln.split(b"=", 1)[1]) / total_us)))
                    except ValueError:
                        pass
            if t - last > stall:
                raise RuntimeError(f"ffmpeg stopped responding (no progress for {stall} s)")
            if t - start > timeout:
                raise RuntimeError(f"ffmpeg took longer than {timeout} s")
        rc = p.wait(timeout=30)
    except BaseException:
        p.kill()
        p.wait()
        raise
    stderr = err[0] if err else b""
    return subprocess.CompletedProcess(cmd, rc, b"", stderr)


def probe(c, path) -> dict:
    try:
        r = run([_bin(c, "ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], timeout=60)
    except subprocess.TimeoutExpired:
        raise ApiError(415, "invalid_audio", "Probe timed out.")
    if r.returncode != 0:
        raise ApiError(415, "invalid_audio", "File is not valid audio.")
    try:
        return json.loads(r.stdout or b"{}")
    except ValueError:
        raise ApiError(415, "invalid_audio", "File is not valid audio.")


def _tags(info) -> dict:
    out = {}
    for src in [info.get("format", {}).get("tags") or {}] + [s.get("tags") or {} for s in info.get("streams", [])]:
        for k, v in src.items():
            out.setdefault(k.lower(), v)
    return out


def validate_audio(c, path, filename="") -> dict:
    """Real-content validation via ffprobe. Raises ApiError(415) for non-audio / disallowed."""
    ext = Path(filename or str(path)).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise ApiError(415, "unsupported_type", f"Extension '{ext}' is not an allowed audio type.")
    light = light_probe(path, filename)
    if light is not None:
        if light["duration_ms"] <= 0 or light["duration_ms"] > MAX_DURATION_S * 1000:
            raise ApiError(415, "invalid_audio", "Audio has no valid duration.")
        return light
    if not c.ffprobe:
        raise ApiError(415, "invalid_audio", "File content is not a supported audio format.")
    info = probe(c, path)
    audio = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    fmts = set((info.get("format", {}).get("format_name") or "").split(","))
    if not audio or not (fmts & ALLOWED_FORMATS):
        raise ApiError(415, "invalid_audio", "File content is not a supported audio format.")
    try:
        dur = float(info["format"].get("duration") or audio[0].get("duration") or 0)
    except (TypeError, ValueError):
        dur = 0
    if dur <= 0 or dur > MAX_DURATION_S:
        raise ApiError(415, "invalid_audio", "Audio has no valid duration.")
    a = audio[0]
    br = a.get("bit_rate") or info["format"].get("bit_rate")
    return {
        "duration_ms": int(dur * 1000), "codec": a.get("codec_name"), "format": sorted(fmts)[0],
        "bitrate": core.to_int(br), "sample_rate": core.to_int(a.get("sample_rate")), "channels": a.get("channels"),
        "tags": _tags(info), "has_video": any(s.get("codec_type") == "video" for s in info.get("streams", [])),
    }


# mutagen type name -> (format name, codec)
_MUTAGEN_KIND = {"MP3": ("mp3", "mp3"), "EasyMP3": ("mp3", "mp3"), "MP4": ("mp4", "aac"), "EasyMP4": ("mp4", "aac"),
                 "FLAC": ("flac", "flac"), "OggVorbis": ("ogg", "vorbis"), "OggOpus": ("ogg", "opus"), "OggFLAC": ("ogg", "flac"),
                 "WAVE": ("wav", "pcm"), "AIFF": ("aiff", "pcm"), "AAC": ("aac", "aac")}


def light_probe(path, filename="") -> dict | None:
    """Read duration, codec, tags and the cover picture with mutagen: no ffmpeg, little memory.
    Returns None when mutagen cannot read the file as audio."""
    import mutagen
    try:
        f = mutagen.File(str(path))
    except Exception:
        return None
    if f is None or not getattr(f, "info", None):
        return None
    kind = _MUTAGEN_KIND.get(type(f).__name__)
    if not kind:
        return None
    dur = float(getattr(f.info, "length", 0) or 0)
    codec = kind[1]
    if kind[0] == "mp4":
        codec = (getattr(f.info, "codec", "") or "aac").split(".")[0].replace("mp4a", "aac")
    tags, cover = {}, None
    try:
        e = mutagen.File(str(path), easy=True)
        for k, v in (getattr(e, "tags", None) or {}).items():
            v = v if isinstance(v, (list, tuple)) else [v]
            if v:
                tags.setdefault(k.lower(), ";".join(str(x) for x in v))
    except Exception:
        pass
    raw = getattr(f, "tags", None)
    try:
        if raw is not None:
            for k in getattr(raw, "keys", lambda: [])():
                key = str(k)
                if key.startswith("APIC") and cover is None:
                    cover = raw[k].data
                elif key.upper().startswith("TXXX:REPLAYGAIN_TRACK_GAIN") or key.lower() == "replaygain_track_gain":
                    v = raw[k]
                    tags.setdefault("replaygain_track_gain", str(getattr(v, "text", [v])[0] if hasattr(v, "text") else (v[0] if isinstance(v, list) else v)))
            if cover is None and "covr" in raw and raw["covr"]:
                cover = bytes(raw["covr"][0])
        if cover is None and getattr(f, "pictures", None):
            cover = f.pictures[0].data
        if cover is None and raw is not None and "metadata_block_picture" in raw:
            import base64
            from mutagen.flac import Picture
            cover = Picture(base64.b64decode(raw["metadata_block_picture"][0])).data
    except Exception as ex:
        log.debug("cover read failed: %s", ex)
    return {"duration_ms": int(dur * 1000), "codec": codec, "format": kind[0],
            "bitrate": core.to_int(getattr(f.info, "bitrate", None)), "sample_rate": core.to_int(getattr(f.info, "sample_rate", None)),
            "channels": getattr(f.info, "channels", None), "tags": tags, "has_video": False, "cover": cover, "light": True}


def _first_int(s):
    m = re.match(r"\s*(\d+)", str(s or ""))
    return int(m.group(1)) if m else None


def tags_to_meta(tags: dict, filename: str = "") -> dict:
    g = lambda *ks: next((str(tags[k]).strip() for k in ks if tags.get(k) not in (None, "")), "")
    genres = [x.strip() for x in re.split(r"[;\x00]", g("genre")) if x.strip()]
    artist = g("artist")
    meta = {
        "title": g("title"), "artists": [x.strip() for x in artist.split(";") if x.strip()],
        "album": g("album"), "album_artist": g("album_artist", "albumartist"),
        "track_no": _first_int(g("track", "tracknumber")), "disc_no": _first_int(g("disc", "discnumber")),
        "year": _first_int(g("date", "year", "originaldate")), "genres": genres,
        "composer": g("composer"), "label": g("publisher", "label"), "isrc": g("isrc"),
        "lyrics_text": g("lyrics", "unsyncedlyrics", "unsynclyrics"),
    }
    if not meta["title"]:
        meta["title"] = Path(filename).stem[:200] if filename else ""
    return {k: v for k, v in meta.items() if v not in ("", None, [])}


def audio_hash(c, src) -> str | None:
    try:
        r = run([_bin(c, "ffmpeg"), "-nostdin", "-v", "error", "-i", str(src), "-map", "0:a:0", "-c:a", "pcm_s16le", "-f", "hash", "-hash", "sha256", "-"], timeout=900)
        m = re.search(rb"SHA256=([0-9a-f]+)", r.stdout)
        return m.group(1).decode() if m else None
    except Exception as e:
        log.warning("audio hash failed: %s", e)
        return None


def measure_loudness(c, src, duration_ms=None, on_progress=None):
    try:
        r = run_progress([_bin(c, "ffmpeg"), "-nostdin", "-hide_banner", "-i", str(src), "-map", "0:a:0", "-af", "loudnorm=I=-14:TP=-1:LRA=11:print_format=json", "-f", "null", os.devnull],
                         duration_ms, on_progress, timeout=900)
        m = re.search(rb"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
        if not m:
            return None
        v = float(json.loads(m.group(0))["input_i"])
        return v if v > -70 else None
    except Exception as e:
        log.warning("loudness failed: %s", e)
        return None


def convert_audio(c, src, dst, codec, bitrate_k=256, duration_ms=None, on_progress=None):
    cmd = [_bin(c, "ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", str(src), "-map", "0:a:0", "-vn", "-map_metadata", "-1"]
    if codec == "aac":
        cmd += ["-c:a", "aac", "-profile:a", "aac_low", "-b:a", f"{bitrate_k}k", "-movflags", "+faststart"]
    elif codec == "opus":
        cmd += ["-c:a", "libopus", "-b:a", f"{min(bitrate_k, 192)}k"]
    elif codec == "flac":
        cmd += ["-c:a", "flac"]
    else:
        raise ValueError(codec)
    cmd.append(str(dst))
    r = run_progress(cmd, duration_ms, on_progress, timeout=1800)
    if r.returncode != 0 or not Path(dst).exists():
        raise RuntimeError("ffmpeg convert failed: " + r.stderr.decode(errors="replace")[-300:])


def extract_cover(c, src, out) -> bool:
    try:
        r = run([_bin(c, "ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", str(src), "-an", "-map", "0:v:0", "-frames:v", "1", str(out)], timeout=60)
        return r.returncode == 0 and Path(out).exists() and Path(out).stat().st_size > 0
    except Exception:
        return False


def embed_tags(path, meta: dict, cover_bytes: bytes | None):
    from mutagen.mp4 import MP4, MP4Cover
    try:
        f = MP4(str(path))
        if f.tags is None:
            f.add_tags()
        t = f.tags
        if meta.get("title"):
            t["\xa9nam"] = [meta["title"]]
        if meta.get("artist_names"):
            t["\xa9ART"] = ["; ".join(meta["artist_names"])]
        if meta.get("album"):
            t["\xa9alb"] = [meta["album"]]
        if meta.get("album_artist"):
            t["aART"] = [meta["album_artist"]]
        if meta.get("track_no"):
            t["trkn"] = [(meta["track_no"], 0)]
        if meta.get("disc_no"):
            t["disk"] = [(meta["disc_no"], 0)]
        if meta.get("year"):
            t["\xa9day"] = [str(meta["year"])]
        if meta.get("genres"):
            t["\xa9gen"] = ["; ".join(meta["genres"])]
        if meta.get("composer"):
            t["\xa9wrt"] = [meta["composer"]]
        if meta.get("lyrics_text"):
            t["\xa9lyr"] = [meta["lyrics_text"]]
        if cover_bytes:
            t["covr"] = [MP4Cover(cover_bytes, imageformat=MP4Cover.FORMAT_JPEG)]
        f.save()
    except Exception as e:
        log.warning("tag embed failed: %s", e)


# --------------------------------------------------------------------------- images
def _dominant_color(img) -> str:
    from PIL import Image
    small = img.convert("RGB").resize((48, 48))
    q = small.quantize(colors=6, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()
    counts = sorted(q.getcolors() or [], reverse=True)
    best = None
    for n, idx in counts:
        r, g, b = pal[idx * 3: idx * 3 + 3]
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        if 25 < lum < 235:
            best = (r, g, b)
            break
    if best is None and counts:
        i = counts[0][1]
        best = tuple(pal[i * 3: i * 3 + 3])
    best = best or (40, 40, 40)
    return "#%02x%02x%02x" % best


DECODE_MAX = 1600   # largest stored size is 800 px; decoding bigger only costs memory


def shrink_on_load(im):
    """Let JPEG decode at reduced scale (DCT scaling): a 6000x6000 cover decodes as ~1500x1500,
    using about 1/16 of the memory. Other formats are unaffected."""
    if im.format == "JPEG":
        try:
            im.draft("RGB", (DECODE_MAX, DECODE_MAX))
        except Exception:
            pass


def process_image(gs, data: bytes, kind="cover", owner_id=None) -> int:
    """Validate with Pillow, re-encode (strips metadata/polyglots), write 96/300/800 JPEGs. Returns image id."""
    from PIL import Image, UnidentifiedImageError
    if len(data) > MAX_IMAGE_BYTES:
        raise ApiError(413, "image_too_large", "Image exceeds 12 MB.")
    Image.MAX_IMAGE_PIXELS = 60_000_000
    try:
        im = Image.open(io.BytesIO(data))
        if im.format not in ("JPEG", "PNG", "WEBP", "GIF", "BMP"):
            raise ApiError(415, "invalid_image", "Unsupported image format.")
        shrink_on_load(im)
        im.load()
    except ApiError:
        raise
    except (UnidentifiedImageError, Exception):
        raise ApiError(415, "invalid_image", "File is not a valid image.")
    im = im.convert("RGB")
    d, c = gs.db, gs.cfg
    sha = hashlib.sha256(data).hexdigest()
    cur = d.x("INSERT INTO images(owner_id,kind,path,color,width,height,sha256,created_at) VALUES (?,?,?,?,?,?,?,?)",
              (owner_id, kind, "", _dominant_color(im), im.width, im.height, sha, now()))
    iid = cur.lastrowid
    rel = f"covers/{iid}"
    folder = c.data / rel
    folder.mkdir(parents=True, exist_ok=True)
    side = min(im.width, im.height)
    sq = im.crop(((im.width - side) // 2, (im.height - side) // 2, (im.width + side) // 2, (im.height + side) // 2)) if kind in ("avatar", "artist") else im
    for s in IMG_SIZES:
        t = sq.copy()
        t.thumbnail((s, s), Image.LANCZOS)
        t.save(folder / f"{s}.jpg", "JPEG", quality=86, optimize=True)
    d.x("UPDATE images SET path=? WHERE id=?", (rel, iid))
    return iid


def delete_image_files(gs, iid):
    r = gs.db.one("SELECT path FROM images WHERE id=?", (iid,))
    if r and r["path"]:
        shutil.rmtree(core.data_path(gs.cfg, r["path"]), ignore_errors=True)


# --------------------------------------------------------------------------- track creation / metadata
def apply_metadata(d, tid, meta: dict):
    """Apply a metadata dict (user-facing keys) to a track row and refresh the search index."""
    row = d.one("SELECT * FROM tracks WHERE id=?", (tid,))
    sets, args = [], []

    def put(col, val):
        sets.append(f"{col}=?")
        args.append(val)

    if "title" in meta and core.clean_str(meta["title"], 300):
        put("title", core.clean_str(meta["title"], 300))
    for k in ("track_no", "disc_no", "year"):
        if k in meta:
            put(k, core.to_int(meta[k]))
    if "explicit" in meta:
        put("explicit", 1 if meta["explicit"] else 0)
    if "genres" in meta:
        gl = meta["genres"] if isinstance(meta["genres"], list) else [x for x in re.split(r"[;,]", str(meta["genres"])) if x.strip()]
        put("genres", jdump([core.clean_str(x, 60) for x in gl][:12]))
    for k in ("composer", "label", "isrc", "notes", "lyrics_text", "lyrics_lrc"):
        if k in meta:
            put(k, core.clean_str(meta[k], 20000 if k.startswith("lyrics") else 1000))
    if "lyrics_text" in meta or "lyrics_lrc" in meta:
        lt = meta.get("lyrics_text", row["lyrics_text"]) or ""
        ll = meta.get("lyrics_lrc", row["lyrics_lrc"]) or ""
        put("has_lyrics", 1 if (lt or ll) else 0)
    names = None
    if "artists" in meta and isinstance(meta["artists"], list):
        names = [core.clean_str(x, 200) for x in meta["artists"] if core.clean_str(x, 200)]
    elif "artist" in meta:
        names = [x.strip() for x in str(meta["artist"] or "").split(";") if x.strip()]
    if sets:
        put("updated_at", now())
        d.x(f"UPDATE tracks SET {','.join(sets)} WHERE id=?", (*args, tid))
    if names is not None:
        core.set_track_artists(d, tid, names)
    if any(k in meta for k in ("album", "album_artist", "year")):
        row = d.one("SELECT * FROM tracks WHERE id=?", (tid,))
        cur_al = d.one("SELECT al.title, a.name an FROM albums al LEFT JOIN artists a ON a.id=al.album_artist_id WHERE al.id=?",
                       (row["album_id"],)) if row["album_id"] else None
        title = core.clean_str(meta["album"], 300) if "album" in meta else (cur_al["title"] if cur_al else "")
        aa = core.clean_str(meta["album_artist"], 200) if "album_artist" in meta else ((cur_al["an"] or "") if cur_al else "")
        if title:
            alid = core.get_album(d, title, core.get_artist(d, aa) if aa else None, row["year"])
            d.x("UPDATE tracks SET album_id=? WHERE id=?", (alid, tid))
            core.reindex_album(d, alid)
        else:
            d.x("UPDATE tracks SET album_id=NULL WHERE id=?", (tid,))
    core.reindex_track(d, tid)


def infer_basis(licence) -> str:
    l = (licence or "").lower()
    if "public domain" in l or l == "cc0":
        return "public_domain"
    if "own work" in l:
        return "own"
    if l.startswith("cc") or "licen" in l:
        return "licensed"
    return "permission"


def rights_from_body(b) -> dict | None:
    """Accept nested {rights:{...}} and the flat form fields used by the admin/contribute UI."""
    if not isinstance(b, dict):
        return None
    r = dict(b["rights"]) if isinstance(b.get("rights"), dict) else {}
    for k in ("licence", "credit_text", "source_url", "statement", "basis"):
        if k in b and k not in r:
            r[k] = b[k]
    if "rights_holder" in b and "holder" not in r:
        r["holder"] = b["rights_holder"]
    if "rights_confirmed" in b and "confirmed" not in r:
        r["confirmed"] = b["rights_confirmed"]
    return r or None


def save_rights(d, tid, rights: dict | None, user_id):
    """Merge partial rights info into the track's rights row."""
    if not rights:
        return
    cur = d.one("SELECT * FROM track_rights WHERE track_id=?", (tid,))
    m = dict(cur) if cur else {}
    for k in ("basis", "licence", "credit_text", "source_url", "statement", "holder"):
        if k in rights:
            m[k] = core.clean_str(rights[k], 2000 if k == "statement" else 500)
    if "confirmed" in rights:
        m["confirmed"] = 1 if rights["confirmed"] else 0
    m.setdefault("confirmed", 0)
    basis = m.get("basis") or infer_basis(m.get("licence"))
    if basis not in RIGHTS_BASES:
        raise ApiError(422, "rights_invalid", f"rights.basis must be one of {', '.join(RIGHTS_BASES)}.")
    conf = m["confirmed"]
    d.x("""INSERT INTO track_rights(track_id,basis,confirmed,licence,credit_text,source_url,statement,holder,confirmed_by,confirmed_at)
           VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(track_id) DO UPDATE SET basis=excluded.basis, confirmed=excluded.confirmed,
           licence=excluded.licence, credit_text=excluded.credit_text, source_url=excluded.source_url, statement=excluded.statement,
           holder=excluded.holder, confirmed_by=excluded.confirmed_by, confirmed_at=excluded.confirmed_at""",
        (tid, basis, conf, m.get("licence"), m.get("credit_text"), m.get("source_url"), m.get("statement"), m.get("holder"),
         user_id if conf else None, now() if conf else None))


def rights_ok(d, tid) -> bool:
    r = d.one("SELECT confirmed FROM track_rights WHERE track_id=?", (tid,))
    return bool(r and r["confirmed"])


def publish_track(d, tid, user_id=None):
    t = d.one("SELECT id,status,deleted_at FROM tracks WHERE id=?", (tid,))
    if not t or t["deleted_at"]:
        raise ApiError(404, "not_found", "Track not found.")
    if t["status"] in ("processing", "failed"):
        raise ApiError(409, "not_ready", f"Track is {t['status']}; it cannot be published.")
    if not rights_ok(d, tid):
        raise ApiError(422, "rights_required", "Confirmed rights information is required before publishing.")
    d.x("UPDATE tracks SET status='published', published_at=COALESCE(published_at,?), updated_at=? WHERE id=?", (now(), now(), tid))


def clean_meta(meta) -> dict:
    allowed = {"title", "artist", "artists", "album", "album_artist", "track_no", "disc_no", "year", "genres", "explicit",
               "composer", "label", "isrc", "notes", "lyrics_text", "lyrics_lrc"}
    return {k: v for k, v in (meta or {}).items() if k in allowed}


def lib_dir(c, tid) -> Path:
    p = c.data / "library" / str(tid // 1000) / str(tid)
    p.mkdir(parents=True, exist_ok=True)
    return p


def submit_file(gs, user_id, path: Path, filename: str, meta=None, rights=None, after="draft",
                external=False, autopublish=False, cover_bytes=None, submission=False, source_note=""):
    """Validate, create the track row and enqueue the ingest job. Returns (track_id, job_id)."""
    c, d = gs.cfg, gs.db
    core.require_disk(c)
    info = validate_audio(c, path, filename)   # raises 415
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    fhash = h.hexdigest()
    dup = d.one("SELECT id FROM tracks WHERE file_hash=? AND deleted_at IS NULL AND status!='failed'", (fhash,))
    if dup:
        raise ApiError(409, "duplicate", "This exact file is already in the library.", track_id=dup["id"])
    meta = clean_meta(meta)
    cover_id = process_image(gs, cover_bytes, "cover", user_id) if cover_bytes else None
    with d.tx():
        cur = d.x("INSERT INTO tracks(title,status,owner_id,file_hash,duration_ms,original_name,cover_id,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                  (meta.get("title") or Path(filename).stem[:200] or "Untitled", "processing", user_id, fhash, info["duration_ms"],
                   Path(filename).name[:255], cover_id, now(), now()))
        tid = cur.lastrowid
        save_rights(d, tid, rights, user_id)
        job_id = gs.jobs.enqueue("ingest", {"src": str(path), "filename": filename, "meta": meta, "after": after, "external": external,
                                            "autopublish": autopublish, "has_user_cover": bool(cover_id), "source_note": source_note},
                                 user_id=user_id, track_id=tid)
        if submission:
            d.x("INSERT INTO submissions(track_id,user_id,job_id,status,created_at) VALUES (?,?,?,?,?)", (tid, user_id, job_id, "processing", now()))
    return tid, job_id


# --------------------------------------------------------------------------- ingest pipeline
def _fail_track(gs, tid, msg):
    d = gs.db
    d.x("UPDATE tracks SET status='failed', updated_at=? WHERE id=?", (now(), tid))
    d.x("UPDATE submissions SET status='failed', note=? WHERE track_id=? AND status='processing'", (msg[:300], tid))


def job_reporter(gs, job):
    """Return report(stage, progress) that records what a job is doing, at most about once a second."""
    state = {"t": 0.0, "stage": None, "t0": time.time()}

    def report(stage, progress=None, force=False):
        t = time.time()
        if stage != state["stage"]:
            if state["stage"]:
                log.info("job %s: %s took %.1f s", job["id"], state["stage"], t - state["t0"])
            state["stage"], state["t0"], force = stage, t, True
        if not force and t - state["t"] < 1.0:
            return
        state["t"] = t
        try:
            gs.db.x("UPDATE upload_jobs SET stage=?, progress=?, heartbeat_at=? WHERE id=?",
                    (stage, None if progress is None else round(progress, 3), t, job["id"]))
        except Exception as e:   # progress is best effort; never fail a job over it
            log.debug("progress update failed: %s", e)

    return report


def _span(report, stage, lo, hi):
    return lambda f: report(stage, lo + (hi - lo) * f)


# Errors where the uploaded file is useless, so it is not kept for a retry.
_DROP_SOURCE = {"duplicate", "unsupported", "unsupported_format", "too_long", "invalid_audio", "unsupported_type", "source_missing"}


def _replay_gain(tags):
    m = re.match(r"\s*([-+]?\d+(?:\.\d+)?)", str(tags.get("replaygain_track_gain") or ""))
    return float(m.group(1)) if m else None


def _finish_light(gs, job, p, tid, src, info, meta, cover_id, folder, external, report) -> dict:
    """Store the upload as it is and stream it directly: no conversion, done in a moment."""
    c, d = gs.cfg, gs.db
    ext = src.suffix.lower() or Path(p.get("filename", "")).suffix.lower()
    dest = folder / ("original" + ext)
    report("Saving", 0.90)
    shutil.copy2(src, dest) if external else shutil.move(str(src), str(dest))
    d.x("DELETE FROM track_files WHERE track_id=? AND kind!='cache'", (tid,))
    d.x("INSERT INTO track_files(track_id,kind,tier,path,mime,codec,bitrate,size,created_at,last_access) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (tid, "main", None, core.rel_path(c, dest), MIME.get(ext, "application/octet-stream"), info["codec"], info["bitrate"],
         dest.stat().st_size, now(), now()))
    after = p.get("after", "draft")
    gain = _replay_gain(info.get("tags") or {})
    with d.tx():
        d.x("""UPDATE tracks SET duration_ms=?, codec=?, bitrate=?, sample_rate=?, channels=?, replay_gain=?, cover_id=?, status=?, updated_at=?
               WHERE id=?""", (info["duration_ms"], info["codec"], info["bitrate"], info["sample_rate"], info["channels"], gain, cover_id, after, now(), tid))
        apply_metadata(d, tid, meta)
        r = d.one("SELECT album_id FROM tracks WHERE id=?", (tid,))
        if cover_id and r["album_id"]:
            d.x("UPDATE albums SET cover_id=? WHERE id=? AND cover_id IS NULL", (cover_id, r["album_id"]))
        d.x("UPDATE submissions SET status='pending' WHERE track_id=? AND status='processing'", (tid,))
        if p.get("autopublish") and rights_ok(d, tid):
            publish_track(d, tid, job["user_id"])
    core.log_activity(d, job["user_id"], "upload", {"track_id": tid, "title": meta.get("title")})
    return {"track_id": tid, "status": d.one("SELECT status FROM tracks WHERE id=?", (tid,))["status"]}


def run_ingest(gs, job) -> dict:
    c, d = gs.cfg, gs.db
    p = jload(job["payload"], {})
    tid = job["track_id"]
    src = Path(p["src"])
    external = p.get("external", False)
    report = job_reporter(gs, job)
    try:
        if not src.exists():
            raise ApiError(410, "source_missing", "The uploaded file is gone. Upload it again.")
        report("Checking the file", 0.02)
        info = validate_audio(c, src, p.get("filename", src.name))
        dur = info.get("duration_ms")
        convert = core.transcoding(gs)
        report("Checking for duplicates", 0.05)
        ahash = audio_hash(c, src) if convert else None      # without ffmpeg, the upload's file hash already catches duplicates
        if ahash:
            dup = d.one("SELECT id FROM tracks WHERE audio_hash=? AND id!=? AND deleted_at IS NULL AND status!='failed'", (ahash, tid))
            if dup:
                raise ApiError(409, "duplicate", f"Same audio already exists as track {dup['id']}.", track_id=dup["id"])
        if convert:
            report("Measuring loudness", 0.10)
            lufs = measure_loudness(c, src, dur, _span(report, "Measuring loudness", 0.10, 0.30))
        else:
            report("Reading tags", 0.30)
            lufs = None
        settings = core.get_settings(d)
        meta = tags_to_meta(info["tags"], p.get("filename", ""))
        user_meta = {k: v for k, v in (p.get("meta") or {}).items() if v not in (None, "", [])}
        if "artist" in user_meta or "artists" in user_meta:
            meta.pop("artists", None)
        meta.update(user_meta)
        # cover
        cover_id = d.one("SELECT cover_id FROM tracks WHERE id=?", (tid,))["cover_id"]
        cover_bytes = None
        if not cover_id and info.get("cover"):
            try:
                cover_bytes = info["cover"]
                cover_id = process_image(gs, cover_bytes, "cover", job["user_id"])
            except ApiError:
                cover_id, cover_bytes = None, None
        elif not cover_id and info["has_video"] and convert:
            tmpc = c.data / "tmp" / f"cover_{uuid.uuid4().hex}.jpg"
            try:
                if extract_cover(c, src, tmpc):
                    cover_bytes = tmpc.read_bytes()
                    try:
                        cover_id = process_image(gs, cover_bytes, "cover", job["user_id"])
                    except ApiError:
                        cover_id = None
            finally:
                tmpc.unlink(missing_ok=True)
        elif cover_id:
            ip = d.one("SELECT path FROM images WHERE id=?", (cover_id,))
            f = core.data_path(c, ip["path"]) / "800.jpg"
            cover_bytes = f.read_bytes() if f.exists() else None
        folder = lib_dir(c, tid)
        if not convert:
            return _finish_light(gs, job, p, tid, src, info, meta, cover_id, folder, external, report)
        main = folder / "main.m4a"
        report("Converting", 0.30)
        convert_audio(c, src, main, "aac", int(settings.get("aac_bitrate_k") or 256), dur, _span(report, "Converting", 0.30, 0.85))
        names = meta.get("artists") or ([meta["artist"]] if meta.get("artist") else [])
        if isinstance(meta.get("artist"), str) and not meta.get("artists"):
            names = [x.strip() for x in meta["artist"].split(";") if x.strip()]
        embed_tags(main, {**meta, "artist_names": names}, cover_bytes)
        files = [("main", None, main, "audio/mp4", "aac", int(settings.get("aac_bitrate_k") or 256) * 1000)]
        ext = src.suffix.lower()
        best_src = src
        if settings.get("keep_original", True):
            orig = folder / ("original" + ext)
            best_src = orig
            shutil.copy2(src, orig) if external else shutil.move(str(src), str(orig))
            files.append(("original", None, orig, MIME.get(ext, "application/octet-stream"), info["codec"], info["bitrate"]))
        for flag, kind, codec, fext, mime in (("make_opus", "opus", "opus", ".opus", "audio/ogg; codecs=opus"), ("make_flac", "flac", "flac", ".flac", "audio/flac")):
            if settings.get(flag):
                out = folder / ("alt" + fext)
                try:
                    report(f"Making a {kind.upper()} copy", 0.86)
                    convert_audio(c, best_src if best_src.exists() else main, out, codec, 160, dur, _span(report, f"Making a {kind.upper()} copy", 0.86, 0.95))
                    files.append((kind, None, out, mime, codec, None))
                except Exception as e:
                    log.warning("optional %s failed: %s", kind, e)
        d.x("DELETE FROM track_files WHERE track_id=? AND kind!='cache'", (tid,))
        for kind, tier, path, mime, codec, br in files:
            d.x("INSERT INTO track_files(track_id,kind,tier,path,mime,codec,bitrate,size,created_at,last_access) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (tid, kind, tier, core.rel_path(c, path), mime, codec, br, path.stat().st_size, now(), now()))
        if not external and src.exists():
            src.unlink(missing_ok=True)
        after = p.get("after", "draft")
        report("Saving", 0.97)
        with d.tx():
            d.x("""UPDATE tracks SET duration_ms=?, codec=?, bitrate=?, sample_rate=?, channels=?, audio_hash=?, loudness_lufs=?,
                   replay_gain=?, cover_id=?, status=?, updated_at=? WHERE id=?""",
                (info["duration_ms"], info["codec"], info["bitrate"], info["sample_rate"], info["channels"], ahash, lufs,
                 None if lufs is None else round(-18.0 - lufs, 2), cover_id, after, now(), tid))
            apply_metadata(d, tid, meta)
            r = d.one("SELECT album_id FROM tracks WHERE id=?", (tid,))
            if cover_id and r["album_id"]:
                d.x("UPDATE albums SET cover_id=? WHERE id=? AND cover_id IS NULL", (cover_id, r["album_id"]))
            d.x("UPDATE submissions SET status='pending' WHERE track_id=? AND status='processing'", (tid,))
            if p.get("autopublish") and rights_ok(d, tid):
                publish_track(d, tid, job["user_id"])
        core.log_activity(d, job["user_id"], "upload", {"track_id": tid, "title": meta.get("title")})
        return {"track_id": tid, "status": d.one("SELECT status FROM tracks WHERE id=?", (tid,))["status"]}
    except Exception as e:
        msg = e.message if isinstance(e, ApiError) else str(e)
        _fail_track(gs, tid, msg)
        # Keep the upload so the job can be retried, unless the file itself is the problem.
        if not external and src.exists() and isinstance(e, ApiError) and e.code in _DROP_SOURCE:
            src.unlink(missing_ok=True)
        raise


MIME = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".wav": "audio/wav", ".aiff": "audio/aiff", ".aif": "audio/aiff",
        ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg; codecs=opus", ".aac": "audio/aac"}


def run_reconvert(gs, job) -> dict:
    c, d = gs.cfg, gs.db
    tid = job["track_id"]
    if not core.transcoding(gs):
        raise ApiError(409, "conversion_off", "Audio conversion is turned off in Settings, so there is nothing to reconvert.")
    orig = d.one("SELECT path FROM track_files WHERE track_id=? AND kind='original'", (tid,))
    if not orig:
        raise ApiError(409, "no_original", "Original file was not kept; cannot reconvert.")
    src = core.data_path(c, orig["path"])
    main = lib_dir(c, tid) / "main.m4a"
    k = int(core.get_setting(d, "aac_bitrate_k") or 256)
    convert_audio(c, src, main, "aac", k)
    t = d.one("SELECT t.*, (SELECT path FROM images WHERE id=t.cover_id) cp FROM tracks t WHERE t.id=?", (tid,))
    cov = None
    if t["cp"]:
        f = core.data_path(c, t["cp"]) / "800.jpg"
        cov = f.read_bytes() if f.exists() else None
    names = [x["name"] for x in d.q("SELECT a.name FROM track_artists ta JOIN artists a ON a.id=ta.artist_id WHERE track_id=? ORDER BY position", (tid,))]
    alb = d.one("SELECT title FROM albums WHERE id=?", (t["album_id"],)) if t["album_id"] else None
    embed_tags(main, {"title": t["title"], "artist_names": names, "album": alb["title"] if alb else None, "year": t["year"],
                      "track_no": t["track_no"], "disc_no": t["disc_no"], "genres": jload(t["genres"], [])}, cov)
    d.x("UPDATE track_files SET size=?, bitrate=?, last_access=? WHERE track_id=? AND kind='main'", (main.stat().st_size, k * 1000, now(), tid))
    for r in d.q("SELECT id,path FROM track_files WHERE track_id=? AND kind='cache'", (tid,)):
        core.data_path(c, r["path"]).unlink(missing_ok=True)
    d.x("DELETE FROM track_files WHERE track_id=? AND kind='cache'", (tid,))
    return {"track_id": tid}


def run_import_url(gs, job) -> dict:
    import scanner_import
    c, d = gs.cfg, gs.db
    p = jload(job["payload"], {})
    tid = job["track_id"]
    tmp = None
    try:
        tmp, fname = scanner_import.download_audio(gs, p["url"])
        p2 = dict(p, src=str(tmp), filename=fname)
        d.x("UPDATE upload_jobs SET payload=? WHERE id=?", (jdump(p2), job["id"]))
        job = dict(job)
        job["payload"] = jdump(p2)
        return run_ingest(gs, job)
    except Exception as e:
        msg = e.message if isinstance(e, ApiError) else str(e)
        _fail_track(gs, tid, msg)
        if tmp:
            Path(tmp).unlink(missing_ok=True)
        raise


HANDLERS = {"ingest": run_ingest, "reconvert": run_reconvert, "import_url": run_import_url}


# --------------------------------------------------------------------------- transcode cache
_tc_locks: dict = {}
_tc_guard = threading.Lock()
TIER_BITRATE = {"normal": 128, "low": 64}


def transcode_tier(gs, tid, tier) -> dict:
    """Return track_files row (dict) for cached on-demand transcode of tier (normal/low)."""
    key = (tid, tier)
    with _tc_guard:                     # [lock, users]; dropped when nobody needs it, so the map stays small
        ent = _tc_locks.setdefault(key, [threading.Lock(), 0])
        ent[1] += 1
    try:
        with ent[0]:
            return _transcode_locked(gs, tid, tier)
    finally:
        with _tc_guard:
            ent[1] -= 1
            if ent[1] <= 0 and _tc_locks.get(key) is ent:
                del _tc_locks[key]


def _transcode_locked(gs, tid, tier) -> dict:
    c, d = gs.cfg, gs.db
    r = d.one("SELECT * FROM track_files WHERE track_id=? AND kind='cache' AND tier=?", (tid, tier))
    if r and core.data_path(c, r["path"]).exists():
        d.x("UPDATE track_files SET last_access=? WHERE id=?", (now(), r["id"]))
        return dict(r)
    main = d.one("SELECT * FROM track_files WHERE track_id=? AND kind='main'", (tid,))
    if not main:
        raise ApiError(404, "no_audio", "Audio not available.")
    out = c.data / "cache" / f"{tid}_{tier}.m4a"
    out.parent.mkdir(parents=True, exist_ok=True)
    convert_audio(c, core.data_path(c, main["path"]), out, "aac", TIER_BITRATE[tier])
    if r:
        d.x("DELETE FROM track_files WHERE id=?", (r["id"],))
    cur = d.x("INSERT INTO track_files(track_id,kind,tier,path,mime,codec,bitrate,size,created_at,last_access) VALUES (?,?,?,?,?,?,?,?,?,?)",
              (tid, "cache", tier, core.rel_path(c, out), "audio/mp4", "aac", TIER_BITRATE[tier] * 1000, out.stat().st_size, now(), now()))
    enforce_cache_cap(gs, keep_id=cur.lastrowid)
    return dict(d.one("SELECT * FROM track_files WHERE id=?", (cur.lastrowid,)))


def enforce_cache_cap(gs, keep_id=None):
    c, d = gs.cfg, gs.db
    cap = int(core.get_setting(d, "transcode_cache_mb") or 2048) * 1024 * 1024
    rows = d.q("SELECT id,path,size FROM track_files WHERE kind='cache' ORDER BY last_access ASC")
    total = sum(r["size"] for r in rows)
    for r in rows:
        if total <= cap:
            break
        if r["id"] == keep_id:
            continue
        try:
            core.data_path(c, r["path"]).unlink(missing_ok=True)
        except ApiError:
            pass
        d.x("DELETE FROM track_files WHERE id=?", (r["id"],))
        total -= r["size"]


def purge_deleted(gs, older_than_days=30):
    """Hard-delete tracks soft-deleted more than N days ago (files + rows)."""
    c, d = gs.cfg, gs.db
    cutoff = now() - older_than_days * 86400
    n = 0
    for r in d.q("SELECT id FROM tracks WHERE deleted_at IS NOT NULL AND deleted_at<?", (cutoff,)):
        shutil.rmtree(c.data / "library" / str(r["id"] // 1000) / str(r["id"]), ignore_errors=True)
        for f in d.q("SELECT path FROM track_files WHERE track_id=? AND kind='cache'", (r["id"],)):
            try:
                core.data_path(c, f["path"]).unlink(missing_ok=True)
            except ApiError:
                pass
        d.x("DELETE FROM search_idx WHERE rowid=?", (r["id"] * 4,))
        d.x("DELETE FROM tracks WHERE id=?", (r["id"],))
        n += 1
    return n


# --------------------------------------------------------------------------- job queue
class JobQueue:
    def __init__(self, gs, workers=2):
        self.gs, self.n = gs, workers
        self.wake = threading.Event()
        self.stop_flag = threading.Event()
        self.threads = []
        self.active: set[int] = set()        # job ids running in this process
        self._lock = threading.Lock()
        self._last_check = 0.0
        self._last_clean = 0.0

    def enqueue(self, kind, payload, user_id=None, track_id=None) -> int:
        t = now()
        cur = self.gs.db.x("INSERT INTO upload_jobs(kind,state,payload,user_id,track_id,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                           (kind, "queued", jdump(payload), user_id, track_id, t, t))
        self.wake.set()
        return cur.lastrowid

    def start(self):
        # persisted queue: anything left running by a crash goes back to queued
        n = self.gs.db.x("UPDATE upload_jobs SET state='queued', stage=NULL, progress=NULL WHERE state='running'").rowcount
        if n:
            log.warning("requeued %d job(s) that were running when the server stopped", n)
        waiting = self.gs.db.one("SELECT COUNT(*) c FROM upload_jobs WHERE state='queued'")["c"]
        c = self.gs.cfg
        if not c.ffmpeg:
            log.error("ffmpeg not found: uploads cannot be processed. Install ffmpeg or set GSONGS_FFMPEG.")
        log.info("job queue started: %d worker(s), %d job(s) waiting, ffmpeg=%s", self.n, waiting, c.ffmpeg or "MISSING")
        for i in range(self.n):
            th = threading.Thread(target=self._loop, name=f"gs-worker-{i}", daemon=True)
            th.start()
            self.threads.append(th)

    def stop(self):
        self.stop_flag.set()
        self.wake.set()

    def _loop(self):
        while not self.stop_flag.is_set():
            try:
                did = self.run_one()
            except Exception:
                log.exception("worker loop error")
                did = False
            if not did:
                try:
                    self.recover_stalled()
                except Exception:
                    log.exception("stalled job check failed")
                self.wake.wait(1.0)
                self.wake.clear()

    def is_stalled(self, r, t=None) -> bool:
        """A running job that no worker in this process owns and that has shown no sign of life for a while."""
        if r["state"] != "running" or r["id"] in self.active:
            return False
        seen = _col(r, "heartbeat_at") or r["updated_at"]
        return (t or now()) - seen > JOB_STALE_S

    def recover_stalled(self, force=False) -> int:
        """Requeue (or give up on) jobs whose worker died. Runs at most every 30 s unless forced."""
        t = now()
        with self._lock:
            if not force and t - self._last_check < 30:
                return 0
            self._last_check = t
        d, n = self.gs.db, 0
        for r in d.q("SELECT * FROM upload_jobs WHERE state='running'"):
            if not self.is_stalled(r, t):
                continue
            p = jload(r["payload"], {})
            src_ok = r["kind"] != "ingest" or (p.get("src") and Path(p["src"]).exists())
            if r["attempts"] < MAX_ATTEMPTS and src_ok:
                d.x("UPDATE upload_jobs SET state='queued', stage=NULL, progress=NULL, updated_at=? WHERE id=? AND state='running'", (t, r["id"]))
                log.warning("job %s (%s) stopped making progress during '%s'; trying again (attempt %d of %d)",
                            r["id"], r["kind"], _col(r, "stage") or "start", r["attempts"] + 1, MAX_ATTEMPTS)
                self.wake.set()
            else:
                msg = ("Processing stopped before it finished, several times. The server may be short of memory or ffmpeg may be "
                       "failing on this file. Check the server log, then retry it from Jobs.") if src_ok else \
                      "Processing stopped and the uploaded file is gone. Upload it again."
                d.x("UPDATE upload_jobs SET state='failed', error=?, updated_at=? WHERE id=? AND state='running'", (msg, t, r["id"]))
                if r["track_id"] and r["kind"] in ("ingest", "import_url"):
                    _fail_track(self.gs, r["track_id"], msg)
                log.error("job %s (%s) gave up after %d attempts: %s", r["id"], r["kind"], r["attempts"], msg)
            n += 1
        if t - self._last_clean > 3600:
            self._last_clean = t
            self.drop_old_sources(t)
        return n

    def drop_old_sources(self, t=None, keep_days=7) -> int:
        """Uploads kept for retrying a failed job are deleted after a week."""
        t, n = t or now(), 0
        for r in self.gs.db.q("SELECT payload FROM upload_jobs WHERE kind='ingest' AND state IN ('failed','cancelled') AND updated_at<?",
                              (t - keep_days * 86400,)):
            p = jload(r["payload"], {})
            if p.get("src") and not p.get("external"):
                f = Path(p["src"])
                if f.exists():
                    f.unlink(missing_ok=True)
                    n += 1
        if n:
            log.info("deleted %d upload(s) of failed jobs older than %d days", n, keep_days)
        return n

    def run_one(self) -> bool:
        d = self.gs.db
        rows = d.q("""UPDATE upload_jobs SET state='running', attempts=attempts+1, stage=NULL, progress=0, heartbeat_at=?, updated_at=?
                      WHERE id=(SELECT id FROM upload_jobs WHERE state='queued' ORDER BY id LIMIT 1) RETURNING *""", (now(), now()))
        if not rows:
            return False
        job = rows[0]
        name = jload(job["payload"], {}).get("filename") or ""
        log.info("job %s (%s%s) started, attempt %d", job["id"], job["kind"], f", {name}" if name else "", job["attempts"])
        t0 = time.time()
        h = HANDLERS.get(job["kind"])
        with self._lock:
            self.active.add(job["id"])
        try:
            if not h:
                raise RuntimeError("unknown job kind")
            res = h(self.gs, job)
            cur = d.one("SELECT state FROM upload_jobs WHERE id=?", (job["id"],))
            if cur and cur["state"] == "cancelled":
                log.info("job %s was cancelled while it ran", job["id"])
                return True
            _retry_db(lambda: d.x("UPDATE upload_jobs SET state='done', result=?, error=NULL, stage=NULL, progress=1, heartbeat_at=?, updated_at=? WHERE id=?",
                                  (jdump(res or {}), now(), now(), job["id"])))
            log.info("job %s done in %.1f s%s", job["id"], time.time() - t0,
                     f" (track {res.get('track_id')} is {res.get('status')})" if isinstance(res, dict) and res.get("status") else "")
        except Exception as e:
            msg = e.message if isinstance(e, ApiError) else f"{type(e).__name__}: {e}"
            if isinstance(e, ApiError):
                log.warning("job %s failed after %.1f s: %s", job["id"], time.time() - t0, msg)
            else:
                log.exception("job %s failed after %.1f s", job["id"], time.time() - t0)
            extra = getattr(e, "extra", {}) if isinstance(e, ApiError) else {}
            _retry_db(lambda: d.x("UPDATE upload_jobs SET state='failed', error=?, result=?, stage=NULL, updated_at=? WHERE id=?",
                                  (msg[:500], jdump(extra), now(), job["id"])))
        finally:
            with self._lock:
                self.active.discard(job["id"])
        return True

    def run_all(self, limit=1000):
        n = 0
        while n < limit and self.run_one():
            n += 1
        return n

    def wait(self, job_id, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            r = self.gs.db.one("SELECT state FROM upload_jobs WHERE id=?", (job_id,))
            if r and r["state"] in ("done", "failed", "cancelled"):
                return r["state"]
            if self.n == 0:
                self.run_one()
            else:
                time.sleep(0.05)
        return "timeout"


def _col(r, k):
    try:
        return r[k]
    except (IndexError, KeyError):
        return None


def _retry_db(fn, tries=5):
    """Writing the final job state must not be lost to a briefly locked database."""
    for i in range(tries):
        try:
            return fn()
        except Exception as e:
            if i == tries - 1 or "locked" not in str(e).lower():
                raise
            log.warning("database busy while saving a job result; retrying")
            time.sleep(1 + i)


def job_out(r, queue_=None) -> dict:
    seen = _col(r, "heartbeat_at") or r["updated_at"]
    quiet = now() - seen if r["state"] == "running" else 0
    stalled = queue_.is_stalled(r) if queue_ is not None else quiet > JOB_STALE_S
    return {"id": r["id"], "kind": r["kind"], "state": r["state"], "track_id": r["track_id"], "error": r["error"],
            "result": jload(r["result"], {}), "attempts": r["attempts"], "created_at": r["created_at"], "updated_at": r["updated_at"],
            "stage": _col(r, "stage"), "progress": _col(r, "progress"), "quiet_s": round(quiet), "stalled": bool(stalled)}
