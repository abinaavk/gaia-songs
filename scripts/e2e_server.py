"""Start Gaia Songs for browser tests / screenshots on a throw-away data directory.

  python scripts/e2e_server.py [--port N] [--data DIR]

* Port defaults to $E2E_PORT, otherwise a free port is picked.  Binds 127.0.0.1 only.
* Seeds generated sine-wave audio (ffmpeg), generated placeholder covers, an admin, users, a published
  library (one track has synced lyrics).  No real music or images are used.
* Google sign-in is mocked: RS256 tokens signed by a throw-away key, JWKS + token endpoint stubbed in process.
  The browser side (accounts.google.com redirect) is stubbed by the Playwright tests.
* Writes <data dir>/e2e-info.json (and $E2E_INFO if set) and prints READY once serving.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PASSWORD = "e2e-password-123"
GOOGLE_CLIENT_ID = "e2e-client.apps.googleusercontent.com"
LAST = {"nonce": ""}
GOOGLE_IDENTITY = {"sub": "g-e2e-1", "email": "gina@example.com", "name": "Gina Google"}


def find_ffmpeg():
    p = os.environ.get("GSONGS_FFMPEG") or shutil.which("ffmpeg")
    if p:
        return p
    for c in sorted(Path("/tmp/ffx").glob("ffmpeg-*/ffmpeg")) + [ROOT / "bin" / "ffmpeg"]:
        if Path(c).is_file():
            return str(c)
    return None


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def make_audio(ff, path, seconds, freq):
    r = subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
                        "-ar", "44100", "-ac", "2", "-c:a", "libmp3lame", "-b:a", "64k", str(path)], capture_output=True)
    if r.returncode != 0:
        raise SystemExit("ffmpeg failed: " + r.stderr.decode())
    return path


def make_cover_png(path, c1, c2, size=600):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (size, size), c1)
    px = im.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size)
            px[x, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
    d = ImageDraw.Draw(im)
    d.ellipse((size * .25, size * .25, size * .75, size * .75), outline=(255, 255, 255), width=size // 40)
    im.save(path)
    return path


LRC = "\n".join(f"[00:{i * 2:02d}.00] Generated lyric line {i + 1}" for i in range(14))

# title, artist, album, year, genre, track no, freq, seconds, cover index
TRACKS = [
    ("Aurora Drift", "Nova Ensemble", "Glass Horizons", 2021, "Ambient", 1, 330, 40, 0),
    ("Slow Tide", "Nova Ensemble", "Glass Horizons", 2021, "Ambient", 2, 392, 40, 0),
    ("Paper Lanterns", "Nova Ensemble", "Glass Horizons", 2021, "Ambient", 3, 440, 40, 0),
    ("Copper Streets", "The Static Bloom", "Night Markets", 2019, "Electronic", 1, 262, 40, 1),
    ("Velvet Static", "The Static Bloom", "Night Markets", 2019, "Electronic", 2, 294, 40, 1),
    ("Harbor Lights", "Mira Okonkwo", "Salt and Cedar", 2023, "Folk", 1, 349, 40, 2),
    ("Cedar Smoke", "Mira Okonkwo", "Salt and Cedar", 2023, "Folk", 2, 415, 40, 2),
    ("Quiet Engines", "Mira Okonkwo", None, 2022, "Folk", None, 370, 40, None),
]
COVERS = [((38, 70, 83), (42, 157, 143)), ((74, 20, 140), (233, 30, 99)), ((230, 126, 34), (241, 196, 15))]


def seed(app, fx: Path, ff):
    import auth
    import core
    import workers

    gs = app.extensions["gs"]
    d, c = gs.db, gs.cfg
    t = core.now()
    auth.create_user(d, "admin@example.com", PASSWORD, "Ada Admin", "admin")
    auth.create_user(d, "user@example.com", PASSWORD, "Uma User", "user")
    auth.create_user(d, "contrib@example.com", PASSWORD, "Cal Contributor", "user")
    auth.create_user(d, "remote@example.com", PASSWORD, "Rex Remote", "user")
    auth.create_user(d, "likes@example.com", PASSWORD, "Lia Likes", "user")

    covers = []
    for i, (a, b) in enumerate(COVERS):
        p = make_cover_png(fx / f"cover{i}.png", a, b)
        covers.append(workers.process_image(gs, p.read_bytes(), "cover", None))
    albums = {}
    for n, (title, artist, album, year, genre, no, freq, secs, ci) in enumerate(TRACKS):
        audio = make_audio(ff, fx / f"seed{n}.mp3", secs, freq)
        aid = core.get_artist(d, artist)
        alid = None
        if album:
            if album not in albums:
                albums[album] = core.get_album(d, album, aid, year)
                d.x("UPDATE albums SET cover_id=? WHERE id=?", (covers[ci], albums[album]))
            alid = albums[album]
        lyr = LRC if n == 0 else None
        cur = d.x("INSERT INTO tracks(title,artist_id,album_id,track_no,disc_no,year,genres,explicit,duration_ms,status,has_lyrics,"
                  "lyrics_lrc,lyrics_text,created_at,updated_at,published_at,codec,cover_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (title, aid, alid, no, 1 if no else None, year, core.jdump([genre]), 0, secs * 1000, "published", 1 if lyr else 0,
                   lyr, None, t, t, t - n, "mp3", covers[ci] if (ci is not None and not album) else None))
        tid = cur.lastrowid
        core.set_track_artists(d, tid, [artist])
        core.reindex_track(d, tid)
        rel = f"library/t{tid}.mp3"
        shutil.copyfile(audio, c.data / rel)
        d.x("INSERT INTO track_files(track_id,kind,tier,path,mime,codec,size,created_at,last_access) VALUES (?,?,?,?,?,?,?,?,?)",
            (tid, "main", "high", rel, "audio/mpeg", "mp3", audio.stat().st_size, t, t))


def install_google_mock(app):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from flask import request
    from urllib.parse import parse_qs, urlparse
    import oauth_google

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="e2e", alg="RS256", use="sig")
    oauth_google.http_get_jwks = lambda: {"keys": [jwk]}

    def token(data):
        now = int(time.time())
        claims = {"iss": "https://accounts.google.com", "aud": GOOGLE_CLIENT_ID, "sub": GOOGLE_IDENTITY["sub"],
                  "email": GOOGLE_IDENTITY["email"], "email_verified": True, "name": GOOGLE_IDENTITY["name"],
                  "iat": now, "exp": now + 600, "nonce": LAST["nonce"]}
        return {"id_token": jwt.encode(claims, key, algorithm="RS256", headers={"kid": "e2e"})}

    oauth_google.http_post_token = token

    @app.after_request
    def _remember_nonce(resp):   # the callback deletes the state row before the token call, so remember the nonce here
        if request.path == "/api/auth/google/start" and resp.status_code == 302:
            LAST["nonce"] = parse_qs(urlparse(resp.headers["Location"]).query)["nonce"][0]
        return resp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("E2E_PORT") or 0))
    ap.add_argument("--data", default=os.environ.get("E2E_DATA", ""))
    a = ap.parse_args()
    ff = find_ffmpeg()
    if not ff:
        raise SystemExit("ffmpeg not found (set GSONGS_FFMPEG)")
    port = a.port or free_port()
    base = Path(a.data) if a.data else Path(tempfile.mkdtemp(prefix="gaia-e2e-"))
    if base.exists():
        shutil.rmtree(base)
    data, fx = base / "data", base / "fixtures"
    fx.mkdir(parents=True, exist_ok=True)

    import app as appmod
    import core

    ffprobe = Path(ff).with_name("ffprobe")
    conf = {"DATA": str(data), "HOST": "127.0.0.1", "PORT": port, "REGISTRATION": "open", "WORKERS": 2, "FFMPEG": ff,
            "FFPROBE": str(ffprobe) if ffprobe.exists() else "",
            "GOOGLE_CLIENT_ID": GOOGLE_CLIENT_ID, "GOOGLE_CLIENT_SECRET": "e2e-secret",
            "BASE_URL": f"http://127.0.0.1:{port}"}
    app = appmod.create_app(core.Config(conf))
    seed(app, fx, ff)
    install_google_mock(app)

    make_audio(ff, fx / "upload-one.mp3", 6, 500)
    make_audio(ff, fx / "upload-two.mp3", 6, 600)
    make_audio(ff, fx / "contrib.mp3", 6, 700)
    make_cover_png(fx / "upload-cover.png", (20, 20, 120), (200, 80, 160), 400)

    info = {"port": port, "base": f"http://127.0.0.1:{port}", "fixtures": str(fx), "password": PASSWORD,
            "google_email": GOOGLE_IDENTITY["email"]}
    (base / "e2e-info.json").write_text(json.dumps(info))
    if os.environ.get("E2E_INFO"):
        Path(os.environ["E2E_INFO"]).parent.mkdir(parents=True, exist_ok=True)
        Path(os.environ["E2E_INFO"]).write_text(json.dumps(info))
    from waitress import serve
    print(f"READY http://127.0.0.1:{port} (data: {data})", flush=True)
    serve(app, host="127.0.0.1", port=port, threads=16, ident="GaiaSongsE2E")


if __name__ == "__main__":
    main()
