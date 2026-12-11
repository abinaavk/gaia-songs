"""Gaia Songs core: config, database, migrations, shared helpers."""
from __future__ import annotations

import colorsys
import hashlib
import json
import logging
import os
import re
import shutil
import smtplib
import sqlite3
import threading
import time
import unicodedata
from contextlib import contextmanager
from email.message import EmailMessage
from pathlib import Path

from flask import current_app, request

VERSION = "1.0.0"
ROOT = Path(__file__).resolve().parent
log = logging.getLogger("gaia")

_clock = time.time


def now() -> float:
    """Wall clock (monkeypatchable in tests)."""
    return _clock()


# --------------------------------------------------------------------------- config
def _bool(v, default=False):
    if v is None or v == "":
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")


class Config:
    def __init__(self, overrides: dict | None = None):
        o = {k.upper(): v for k, v in (overrides or {}).items()}

        def g(key, default=None):
            if key in o:
                return o[key]
            return os.environ.get("GSONGS_" + key, default)

        self.host = g("HOST", "127.0.0.1")
        self.port = int(g("PORT", 8004))
        self.data = Path(g("DATA", ROOT / "data")).expanduser().resolve()
        self.base_url = (g("BASE_URL", "") or "").rstrip("/")
        self.secure_cookie = _bool(g("SECURE_COOKIE"), False)
        self.trust_proxy = _bool(g("TRUST_PROXY"), False)
        self.registration = (g("REGISTRATION", "invite") or "invite").lower()
        self.google_client_id = g("GOOGLE_CLIENT_ID", "") or ""
        self.google_client_secret = g("GOOGLE_CLIENT_SECRET", "") or ""
        self.max_upload_mb = int(g("MAX_UPLOAD_MB", 500))
        self.import_allowlist = [p.strip() for p in (g("IMPORT_ALLOWLIST", "") or "").split(",") if p.strip()]
        self.smtp_host = g("SMTP_HOST", "") or ""
        self.smtp_port = int(g("SMTP_PORT", 587) or 587)
        self.smtp_user = g("SMTP_USER", "") or ""
        self.smtp_password = g("SMTP_PASSWORD", "") or ""
        self.smtp_from = g("SMTP_FROM", "") or "gaia-songs@localhost"
        self.workers = int(g("WORKERS", 2))
        self.ffmpeg = g("FFMPEG", "") or shutil.which("ffmpeg") or ""
        self.ffprobe = g("FFPROBE", "") or shutil.which("ffprobe") or ""
        self.background = _bool(o.get("BACKGROUND"), True)  # reaper/maintenance threads
        self.testing = bool(o.get("TESTING", False))

    @property
    def db_path(self) -> Path:
        return self.data / "gaia.db"

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    def ensure_dirs(self):
        for d in ("library", "covers", "tmp", "uploads", "cache", "backups"):
            (self.data / d).mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- errors
class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str = "", **extra):
        super().__init__(message or code)
        self.status, self.code, self.message, self.extra = status, code, message or code, extra


def abort_api(status, code, message=""):
    raise ApiError(status, code, message)


# --------------------------------------------------------------------------- database
class Database:
    def __init__(self, path):
        self.path = str(path)
        self._local = threading.local()
        self._all = []
        self._lock = threading.Lock()

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA busy_timeout=30000")
            self._local.conn = c
            self._local.depth = 0
            with self._lock:
                self._all.append(c)
        return c

    def q(self, sql, args=()):
        return self.conn.execute(sql, args).fetchall()

    def one(self, sql, args=()):
        return self.conn.execute(sql, args).fetchone()

    def x(self, sql, args=()):
        return self.conn.execute(sql, args)

    def many(self, sql, rows):
        return self.conn.executemany(sql, rows)

    @contextmanager
    def tx(self):
        c = self.conn
        if self._local.depth > 0:
            self._local.depth += 1
            try:
                yield c
            finally:
                self._local.depth -= 1
            return
        c.execute("BEGIN IMMEDIATE")
        self._local.depth = 1
        try:
            yield c
            c.execute("COMMIT")
        except BaseException:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            self._local.depth = 0

    def close_all(self):
        with self._lock:
            for c in self._all:
                try:
                    c.close()
                except Exception:
                    pass
            self._all.clear()
        self._local = threading.local()


class GS:
    """Application-wide state holder (stored in app.extensions['gs'])."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.db = Database(cfg.db_path)
        self.hub = None
        self.jobs = None


def gs() -> GS:
    return current_app.extensions["gs"]


def db() -> Database:
    return current_app.extensions["gs"].db


def cfg() -> Config:
    return current_app.extensions["gs"].cfg


# --------------------------------------------------------------------------- migrations
MIGRATIONS_DIR = ROOT / "migrations"


def migration_files():
    out = []
    for p in sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql")):
        out.append((int(p.name[:3]), p))
    return out


def current_version(d: Database) -> int:
    try:
        r = d.one("SELECT MAX(version) v FROM schema_version")
        return r["v"] or 0
    except sqlite3.Error:
        return 0


def migrate(d: Database, target: int | None = None) -> int:
    d.x("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, name TEXT, applied_at REAL)")
    cur = current_version(d)
    applied = False
    for ver, path in migration_files():
        if ver <= cur or (target is not None and ver > target):
            continue
        sql = path.read_text(encoding="utf-8")
        c = d.conn
        try:
            c.executescript("BEGIN IMMEDIATE;\n" + sql + "\n;")
            c.execute("INSERT INTO schema_version(version,name,applied_at) VALUES (?,?,?)", (ver, path.stem, now()))
            c.execute("COMMIT")
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        log.info("applied migration %s", path.name)
        cur = ver
        applied = True
    if applied:
        _backfill_search(d)
    return cur


def _backfill_search(d: Database):
    """Databases upgraded from before the FTS migration have tracks/artists/albums but an empty index."""
    try:
        if d.one("SELECT 1 FROM search_idx LIMIT 1"):
            return
    except sqlite3.Error:
        return
    with d.tx():
        for r in d.q("SELECT id FROM artists"):
            reindex_artist(d, r["id"])
        for r in d.q("SELECT id FROM albums"):
            reindex_album(d, r["id"])
        for r in d.q("SELECT id FROM tracks WHERE deleted_at IS NULL"):
            reindex_track(d, r["id"])


# --------------------------------------------------------------------------- generic helpers
def jdump(v) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def jload(s, default=None):
    if s is None or s == "":
        return default
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return default


def sha256_hex(s: str | bytes) -> str:
    if isinstance(s, str):
        s = s.encode()
    return hashlib.sha256(s).hexdigest()


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip().casefold()


def body() -> dict:
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else {}


def qint(name, default, lo=0, hi=10**9):
    try:
        v = int(request.args.get(name, default))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def page_args(default=50, maximum=200):
    return qint("offset", 0, 0), qint("limit", default, 1, maximum)


def client_ip() -> str:
    return request.remote_addr or "0.0.0.0"


EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


def valid_email(e: str) -> bool:
    return bool(e) and len(e) <= 254 and bool(EMAIL_RE.match(e))


def clean_str(v, maxlen=500) -> str:
    if v is None:
        return ""
    return str(v).strip()[:maxlen]


def to_int(v, default=None):
    try:
        if v is None or v == "":
            return default
        return int(v)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- settings
DEFAULT_SETTINGS = {
    "registration": None,          # None -> use env
    "process_audio": False,        # False: store uploads as they are, no ffmpeg; True: convert to AAC and make quality tiers
    "keep_original": True,
    "make_opus": False,
    "make_flac": False,
    "aac_bitrate_k": 256,
    "transcode_cache_mb": 2048,
    "allow_contribute": True,
    "max_queue": 2000,
}


def get_settings(d: Database) -> dict:
    out = dict(DEFAULT_SETTINGS)
    for r in d.q("SELECT key,value FROM settings"):
        out[r["key"]] = jload(r["value"])
    return out


def transcoding(gs) -> bool:
    """Whether uploads are converted and quality tiers made. Off by default, and always off without ffmpeg."""
    return bool(gs.cfg.ffmpeg) and bool(get_setting(gs.db, "process_audio"))


def get_setting(d: Database, key):
    r = d.one("SELECT value FROM settings WHERE key=?", (key,))
    if r:
        return jload(r["value"])
    return DEFAULT_SETTINGS.get(key)


def set_setting(d: Database, key, value):
    d.x("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, jdump(value)))


def registration_mode(d: Database, c: Config) -> str:
    v = get_setting(d, "registration") or c.registration
    return v if v in ("invite", "open", "closed") else "invite"


# --------------------------------------------------------------------------- logging
def audit(d: Database, action, target=None, detail=None, user_id=None, token_id=None):
    try:
        ip = client_ip()
    except RuntimeError:
        ip = None
    d.x("INSERT INTO audit_log(ts,actor_user_id,actor_token_id,action,target,detail,ip) VALUES (?,?,?,?,?,?,?)",
        (now(), user_id, token_id, action, None if target is None else str(target), jdump(detail or {}), ip))


def log_activity(d: Database, user_id, type_, detail=None):
    d.x("INSERT INTO activity_log(user_id,type,detail,created_at) VALUES (?,?,?,?)", (user_id, type_, jdump(detail or {}), now()))


# --------------------------------------------------------------------------- rate limits (SQLite)
def rate_count(d: Database, key, window):
    t = now()
    d.x("DELETE FROM rate_limits WHERE key=? AND ts<?", (key, t - window))
    return d.one("SELECT COUNT(*) c FROM rate_limits WHERE key=?", (key,))["c"]


def rate_add(d: Database, key):
    d.x("INSERT INTO rate_limits(key,ts) VALUES (?,?)", (key, now()))


def rate_clear(d: Database, key):
    d.x("DELETE FROM rate_limits WHERE key=?", (key,))


def rate_hit(d: Database, key, limit, window):
    """Register a hit; returns (allowed, retry_after_seconds)."""
    n = rate_count(d, key, window)
    if n >= limit:
        oldest = d.one("SELECT MIN(ts) m FROM rate_limits WHERE key=?", (key,))["m"] or now()
        return False, max(1, int(oldest + window - now()) + 1)
    rate_add(d, key)
    return True, 0


# --------------------------------------------------------------------------- mail
def send_mail(c: Config, to: str, subject: str, text: str) -> bool:
    if not c.smtp_host:
        log.info("MAIL (smtp not configured) to=%s subject=%s\n%s", to, subject, text)
        return False
    try:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = c.smtp_from, to, subject
        m.set_content(text)
        with smtplib.SMTP(c.smtp_host, c.smtp_port, timeout=15) as s:
            try:
                s.starttls()
            except smtplib.SMTPException:
                pass
            if c.smtp_user:
                s.login(c.smtp_user, c.smtp_password)
            s.send_message(m)
        return True
    except Exception as e:  # pragma: no cover
        log.warning("mail failed: %s", e)
        return False


# --------------------------------------------------------------------------- disk + binaries + paths
def disk_usage(path):
    return shutil.disk_usage(path)


def disk_status(c: Config) -> dict:
    u = disk_usage(c.data)
    pct = round(u.used / u.total * 100, 1) if u.total else 0.0
    level = "block" if pct >= 95 else "warn" if pct >= 80 else "ok"
    return {"percent": pct, "free_bytes": u.free, "total_bytes": u.total, "level": level}


def require_disk(c: Config):
    if disk_status(c)["level"] == "block":
        raise ApiError(507, "disk_full", "Storage is more than 95% full; uploads are blocked.")


def data_path(c: Config, rel: str) -> Path:
    """Resolve a DB-stored relative path, refusing anything outside the data dir."""
    base = c.data.resolve()
    p = (base / rel).resolve()
    if base != p and base not in p.parents:
        raise ApiError(400, "bad_path", "Path escapes data directory.")
    return p


def rel_path(c: Config, p: Path) -> str:
    return str(Path(p).resolve().relative_to(c.data.resolve()))


def genre_color(name: str) -> str:
    h = int(hashlib.md5(name.casefold().encode()).hexdigest()[:6], 16) % 360
    r, g, b = colorsys.hls_to_rgb(h / 360, 0.38, 0.55)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


# --------------------------------------------------------------------------- library helpers
def get_artist(d: Database, name: str) -> int | None:
    name = clean_str(name, 200)
    if not name:
        return None
    n = norm_text(name)
    r = d.one("SELECT id FROM artists WHERE norm=?", (n,))
    if r:
        return r["id"]
    cur = d.x("INSERT INTO artists(name,norm,created_at) VALUES (?,?,?)", (name, n, now()))
    aid = cur.lastrowid
    reindex_artist(d, aid)
    return aid


def get_album(d: Database, title: str, album_artist_id=None, year=None) -> int | None:
    title = clean_str(title, 300)
    if not title:
        return None
    r = d.one("SELECT id,year FROM albums WHERE title=? COLLATE NOCASE AND IFNULL(album_artist_id,0)=?", (title, album_artist_id or 0))
    if r:
        if year and not r["year"]:
            d.x("UPDATE albums SET year=? WHERE id=?", (year, r["id"]))
        return r["id"]
    cur = d.x("INSERT INTO albums(title,album_artist_id,year,created_at) VALUES (?,?,?,?)", (title, album_artist_id, year, now()))
    reindex_album(d, cur.lastrowid)
    return cur.lastrowid


KIND_CODE = {"track": 0, "artist": 1, "album": 2}


def _fts_put(d, kind, ref, t1="", t2="", t3=""):
    rid = ref * 4 + KIND_CODE[kind]
    d.x("DELETE FROM search_idx WHERE rowid=?", (rid,))
    d.x("INSERT INTO search_idx(rowid,kind,ref,t1,t2,t3) VALUES (?,?,?,?,?,?)", (rid, kind, ref, t1, t2, t3))


def reindex_track(d: Database, tid: int):
    r = d.one("SELECT t.title,t.genres,al.title album FROM tracks t LEFT JOIN albums al ON al.id=t.album_id WHERE t.id=?", (tid,))
    if not r:
        d.x("DELETE FROM search_idx WHERE rowid=?", (tid * 4,))
        return
    names = " ".join(x["name"] for x in d.q(
        "SELECT a.name FROM track_artists ta JOIN artists a ON a.id=ta.artist_id WHERE ta.track_id=? ORDER BY ta.position", (tid,)))
    genres = " ".join(jload(r["genres"], []) or [])
    _fts_put(d, "track", tid, r["title"], names, f"{r['album'] or ''} {genres}")


def reindex_artist(d: Database, aid: int):
    r = d.one("SELECT name FROM artists WHERE id=?", (aid,))
    if r:
        _fts_put(d, "artist", aid, r["name"])
    else:
        d.x("DELETE FROM search_idx WHERE rowid=?", (aid * 4 + 1,))


def reindex_album(d: Database, alid: int):
    r = d.one("SELECT al.title, a.name an FROM albums al LEFT JOIN artists a ON a.id=al.album_artist_id WHERE al.id=?", (alid,))
    if r:
        _fts_put(d, "album", alid, r["title"], r["an"] or "")
    else:
        d.x("DELETE FROM search_idx WHERE rowid=?", (alid * 4 + 2,))


def set_track_artists(d: Database, tid: int, names: list[str]):
    ids = []
    for n in names:
        a = get_artist(d, n)
        if a and a not in ids:
            ids.append(a)
    d.x("DELETE FROM track_artists WHERE track_id=?", (tid,))
    for i, a in enumerate(ids):
        d.x("INSERT INTO track_artists(track_id,artist_id,position) VALUES (?,?,?)", (tid, a, i))
    d.x("UPDATE tracks SET artist_id=? WHERE id=?", (ids[0] if ids else None, tid))


def fts_query(q: str) -> str | None:
    toks = re.findall(r"\w+", norm_text(q), flags=re.UNICODE)
    toks = [t for t in toks if t][:8]
    if not toks:
        return None
    return " AND ".join('"%s"*' % t.replace('"', "") for t in toks)


VISIBLE = "t.status='published' AND t.deleted_at IS NULL"


def visible_sql(is_admin: bool) -> str:
    return "t.deleted_at IS NULL" if is_admin else VISIBLE


def _chunks(seq, n=500):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def tracks_out(d: Database, rows, uid) -> list[dict]:
    """Serialize track rows (must contain t.* columns) to the contract's T object."""
    rows = list(rows)
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    arts: dict[int, list] = {}
    liked: set = set()
    plays: dict[int, int] = {}
    for ch in _chunks(ids):
        ph = ",".join("?" * len(ch))
        for r in d.q(f"SELECT ta.track_id tid,a.id,a.name FROM track_artists ta JOIN artists a ON a.id=ta.artist_id "
                     f"WHERE ta.track_id IN ({ph}) ORDER BY ta.position", ch):
            arts.setdefault(r["tid"], []).append({"id": r["id"], "name": r["name"]})
        if uid:
            for r in d.q(f"SELECT track_id FROM likes WHERE user_id=? AND track_id IN ({ph})", [uid, *ch]):
                liked.add(r["track_id"])
            for r in d.q(f"SELECT track_id,COUNT(*) c FROM play_history WHERE user_id=? AND track_id IN ({ph}) GROUP BY track_id", [uid, *ch]):
                plays[r["track_id"]] = r["c"]
    alb_ids = sorted({r["album_id"] for r in rows if r["album_id"]})
    albums = {}
    for ch in _chunks(alb_ids):
        ph = ",".join("?" * len(ch))
        for r in d.q(f"SELECT al.id,al.title,al.cover_id,a.name an FROM albums al LEFT JOIN artists a ON a.id=al.album_artist_id WHERE al.id IN ({ph})", ch):
            albums[r["id"]] = r
    cover_ids = set()
    covers = {}
    for r in rows:
        cid = r["cover_id"] or (albums[r["album_id"]]["cover_id"] if r["album_id"] in albums else None)
        covers[r["id"]] = cid
        if cid:
            cover_ids.add(cid)
    colors = {}
    for ch in _chunks(sorted(cover_ids)):
        ph = ",".join("?" * len(ch))
        for r in d.q(f"SELECT id,color FROM images WHERE id IN ({ph})", ch):
            colors[r["id"]] = r["color"]
    out = []
    for r in rows:
        al = albums.get(r["album_id"])
        a_list = arts.get(r["id"], [])
        cid = covers[r["id"]]
        out.append({
            "id": r["id"], "title": r["title"],
            "artist": a_list[0] if a_list else {"id": None, "name": ""},
            "artists": a_list,
            "album": {"id": al["id"], "title": al["title"]} if al else None,
            "album_artist": al["an"] if al else None,
            "track_no": r["track_no"], "disc_no": r["disc_no"], "year": r["year"],
            "genres": jload(r["genres"], []) or [],
            "explicit": bool(r["explicit"]), "duration_ms": r["duration_ms"] or 0,
            "cover_id": cid, "color": colors.get(cid) if cid else None,
            "liked": r["id"] in liked, "play_count": plays.get(r["id"], 0),
            "has_lyrics": bool(r["has_lyrics"]), "status": r["status"],
        })
    return out


def tracks_by_ids(d: Database, ids, uid, is_admin=False, keep_order=True) -> list[dict]:
    ids = list(ids)
    rows = {}
    for ch in _chunks(ids):
        ph = ",".join("?" * len(ch))
        for r in d.q(f"SELECT t.* FROM tracks t WHERE t.id IN ({ph}) AND {visible_sql(is_admin)}", ch):
            rows[r["id"]] = r
    ordered = [rows[i] for i in ids if i in rows]
    return tracks_out(d, ordered, uid)


def track_visible(d: Database, tid, is_admin=False):
    return d.one(f"SELECT t.* FROM tracks t WHERE t.id=? AND {visible_sql(is_admin)}", (tid,))


def track_info(d: Database, r) -> dict:
    rights = d.one("SELECT * FROM track_rights WHERE track_id=?", (r["id"],))
    return {
        "codec": r["codec"], "bitrate": r["bitrate"], "sample_rate": r["sample_rate"], "channels": r["channels"],
        "licence": rights["licence"] if rights else None, "credit_text": rights["credit_text"] if rights else None,
        "source_url": rights["source_url"] if rights else None, "rights_holder": rights["holder"] if rights else None,
        "rights_confirmed": bool(rights and rights["confirmed"]), "rights_basis": rights["basis"] if rights else None,
        "composer": r["composer"], "label": r["label"], "isrc": r["isrc"],
        "lyrics_text": r["lyrics_text"], "lyrics_lrc": r["lyrics_lrc"], "notes": r["notes"],
    }
