"""Shared pytest fixtures for Gaia Songs.

Every test gets a fresh app bound to a temp GSONGS_DATA directory (no background threads, no worker pool).
Helpers are exposed through the `gs` namespace fixture and as importable module functions.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("GSONGS_TESTING", "1")

import auth  # noqa: E402
import core  # noqa: E402
from flask.testing import FlaskClient  # noqa: E402

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True, scope="session")
def _fast_password_hashing():
    """Cheap argon2 parameters so fixtures that create users stay fast (production params are untouched)."""
    if auth._ph is not None:
        from argon2 import PasswordHasher
        old = auth._ph
        auth._ph = PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)
        auth._DUMMY = None
        yield
        auth._ph = old
    else:
        yield


# --------------------------------------------------------------------------- ffmpeg + tiny audio
def find_ffmpeg() -> str | None:
    p = os.environ.get("GSONGS_FFMPEG") or shutil.which("ffmpeg")
    if p:
        return p
    # install.py convention / static build fallback
    for cand in sorted(Path("/tmp/ffx").glob("ffmpeg-*/ffmpeg")) + [ROOT / "bin" / "ffmpeg", ROOT / ".venv" / "bin" / "ffmpeg"]:
        if Path(cand).is_file():
            return str(cand)
    return None


def make_audio(path: Path, seconds: float = 2.0, fmt: str = "mp3", freq: int = 440) -> Path:
    """Generate a tiny real audio file (sine) with ffmpeg lavfi; falls back to a hand-built WAV."""
    path = Path(path)
    ff = find_ffmpeg()
    if ff:
        codec = {"mp3": ["-c:a", "libmp3lame", "-b:a", "64k"], "m4a": ["-c:a", "aac", "-b:a", "64k"],
                 "flac": ["-c:a", "flac"], "wav": []}.get(fmt, [])
        r = subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
                            "-ar", "44100", "-ac", "1", *codec, str(path)], capture_output=True)
        if r.returncode == 0 and path.exists():
            return path
    import struct
    import wave
    path = path.with_suffix(".wav")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        n = int(8000 * seconds)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * ((i // 20) % 2 * 2 - 1))) for i in range(n)))
    return path


@pytest.fixture(scope="session")
def audio_file(tmp_path_factory) -> Path:
    return make_audio(tmp_path_factory.mktemp("audio") / "tone.mp3")


# --------------------------------------------------------------------------- client
class GSClient(FlaskClient):
    """Test client that always sends the CSRF header (override with csrf=False)."""

    def open(self, *args, csrf=True, **kwargs):
        if csrf:
            h = dict(kwargs.get("headers") or {})
            h.setdefault("X-Request", "GaiaSongs")
            kwargs["headers"] = h
        return super().open(*args, **kwargs)


def build_app(tmp_path, **overrides):
    import app as appmod
    conf = {"DATA": str(tmp_path / "data"), "TESTING": True, "BACKGROUND": False, "WORKERS": 0,
            "REGISTRATION": "invite", "GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": ""}
    conf.update({k.upper(): v for k, v in overrides.items()})
    a = appmod.create_app(conf)
    a.test_client_class = GSClient
    return a


@pytest.fixture()
def app(tmp_path):
    a = build_app(tmp_path)
    yield a
    gs = a.extensions["gs"]
    gs.stop.set()
    gs.db.close_all()


@pytest.fixture()
def make_app(tmp_path):
    """Factory for apps with custom config (registration mode, google...)."""
    made = []

    def f(**overrides):
        a = build_app(tmp_path / f"app{len(made)}", **overrides)
        made.append(a)
        return a
    yield f
    for a in made:
        a.extensions["gs"].db.close_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def db(app):
    return app.extensions["gs"].db


# --------------------------------------------------------------------------- users
def add_user(app, email="user@example.com", password=PASSWORD, role="user", name="", **cols):
    d = app.extensions["gs"].db
    uid = auth.create_user(d, email, password, name, role)
    for k, v in cols.items():
        d.x(f"UPDATE users SET {k}=? WHERE id=?", (v, uid))
    return uid


def login(client, email, password=PASSWORD, expect=200):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == expect, r.get_data(as_text=True)
    return r


def new_client(app, email=None, password=PASSWORD, role="user", name=""):
    """Create a user (if email given and not existing) and return a logged-in new client."""
    c = app.test_client()
    if email:
        d = app.extensions["gs"].db
        if not d.one("SELECT 1 FROM users WHERE email=?", (email,)):
            add_user(app, email, password, role, name)
        login(c, email, password)
    return c


@pytest.fixture()
def admin_id(app):
    return add_user(app, "admin@example.com", role="admin", name="Admin")


@pytest.fixture()
def user_id(app):
    return add_user(app, "user@example.com", name="User")


@pytest.fixture()
def admin_client(app, admin_id):
    c = app.test_client()
    login(c, "admin@example.com")
    return c


@pytest.fixture()
def user_client(app, user_id):
    c = app.test_client()
    login(c, "user@example.com")
    return c


@pytest.fixture()
def other_client(app):
    add_user(app, "other@example.com", name="Other")
    c = app.test_client()
    login(c, "other@example.com")
    return c


# --------------------------------------------------------------------------- seeding
def seed_track(app, title="Song", artist="Artist", album=None, status="published", genres=None, duration_ms=2000,
               year=None, track_no=None, audio=None, owner_id=None, deleted=False, lyrics=None, explicit=0, replay_gain=None):
    """Insert a track directly in SQLite (with artist/album/FTS rows). `audio` = path of a file to copy into the library."""
    gs = app.extensions["gs"]
    d, c, t = gs.db, gs.cfg, core.now()
    from core import jdump
    artists = artist if isinstance(artist, (list, tuple)) else [artist]
    aid = core.get_artist(d, artists[0]) if artists[0] else None
    alid = core.get_album(d, album, aid, year) if album else None
    cur = d.x("INSERT INTO tracks(title,artist_id,album_id,track_no,disc_no,year,genres,explicit,duration_ms,status,owner_id,"
              "has_lyrics,lyrics_text,replay_gain,created_at,updated_at,published_at,deleted_at,codec) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (title, aid, alid, track_no, 1 if track_no else None, year, jdump(genres or []), explicit, duration_ms, status, owner_id,
               1 if lyrics else 0, lyrics, replay_gain, t, t, t if status == "published" else None, t if deleted else None, "mp3"))
    tid = cur.lastrowid
    core.set_track_artists(d, tid, [a for a in artists if a])
    core.reindex_track(d, tid)
    if audio:
        src = Path(audio)
        rel = f"library/t{tid}{src.suffix}"
        shutil.copyfile(src, c.data / rel)
        mime = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".flac": "audio/flac", ".m4a": "audio/mp4"}.get(src.suffix, "application/octet-stream")
        d.x("INSERT INTO track_files(track_id,kind,tier,path,mime,codec,size,created_at,last_access) VALUES (?,?,?,?,?,?,?,?,?)",
            (tid, "main", "high", rel, mime, src.suffix[1:], src.stat().st_size, t, t))
    return tid


def seed_many(app, n, prefix="Track"):
    """Bulk insert n published tracks (fast path used for the 20k perf test)."""
    gs = app.extensions["gs"]
    d, t = gs.db, core.now()
    words = ["Aurora", "Blue", "Cascade", "Dawn", "Ember", "Forest", "Glacier", "Harbor", "Ivory", "Jade", "Kite", "Lunar"]
    with d.tx():
        n_art = 500
        for i in range(n_art):
            core.get_artist(d, f"Band {i}")
        art_ids = [r["id"] for r in d.q("SELECT id FROM artists ORDER BY id")]
        for i in range(n):
            title = f"{prefix} {words[i % 12]} {words[(i // 12) % 12]} {i}"
            aid = art_ids[i % len(art_ids)]
            cur = d.x("INSERT INTO tracks(title,artist_id,genres,duration_ms,status,created_at,updated_at,published_at) "
                      "VALUES (?,?,?,?,?,?,?,?)", (title, aid, '["Rock"]', 180000, "published", t, t, t - i))
            tid = cur.lastrowid
            d.x("INSERT INTO track_artists(track_id,artist_id,position) VALUES (?,?,0)", (tid, aid))
            d.x("INSERT INTO search_idx(rowid,kind,ref,t1,t2,t3) VALUES (?,?,?,?,?,?)",
                (tid * 4, "track", tid, title, f"Band {aid}", "Rock"))


@pytest.fixture()
def gs_helpers(app):
    return SimpleNamespace(add_user=lambda *a, **k: add_user(app, *a, **k), seed_track=lambda *a, **k: seed_track(app, *a, **k),
                           seed_many=lambda *a, **k: seed_many(app, *a, **k))


@pytest.fixture()
def seeded(app, audio_file):
    """A small published library: 3 audio-backed tracks + a draft and a trashed track."""
    ids = SimpleNamespace(
        a=seed_track(app, "Alpha Dawn", "Aurora Band", "First Light", genres=["Ambient"], year=2020, track_no=1, audio=audio_file),
        b=seed_track(app, "Beta River", "Aurora Band", "First Light", genres=["Ambient"], year=2020, track_no=2, audio=audio_file),
        c=seed_track(app, "Café Noir", "Zed Quartet", "Nights", genres=["Jazz"], year=2019, track_no=1, audio=audio_file),
        draft=seed_track(app, "Secret Draft", "Hidden Act", status="pending", audio=audio_file),
        trashed=seed_track(app, "Deleted Song", "Hidden Act", deleted=True, audio=audio_file),
    )
    return ids
