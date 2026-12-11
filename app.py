"""Gaia Songs application factory, Waitress launcher and maintenance CLI.

Usage:
  python app.py [serve]            run the server (Waitress, 16 threads)
  python app.py migrate            apply database migrations
  python app.py backup <dir>       consistent DB snapshot + copy of library/covers
  python app.py create-admin ...   (see auth.py)  /  set-password ...
"""
from __future__ import annotations

import importlib
import logging
import os
import shutil
import socket
import sqlite3
import sys
import threading
from pathlib import Path

from flask import Flask, g, jsonify, make_response, request, send_from_directory
from werkzeug.exceptions import HTTPException

import auth
import core
from core import ApiError, Config, GS

BLUEPRINTS = ["auth", "library", "stream", "player", "me", "playlists", "admin", "uploads", "contribute", "api_v1"]
THREADS = 16
SWEEP_INTERVAL = 5.0
MAINTENANCE_INTERVAL = 3600.0

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "media-src 'self' blob:; font-src 'self'; connect-src 'self'; worker-src 'self'; manifest-src 'self'; "
       "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self' https://accounts.google.com")

log = logging.getLogger("gaia")


def _register_blueprints(app: Flask):
    for name in BLUEPRINTS:
        try:
            mod = importlib.import_module(f"routes.{name}")
        except ModuleNotFoundError as e:
            if e.name == f"routes.{name}":
                log.info("blueprint routes.%s not present; skipped", name)
                continue
            raise
        app.register_blueprint(mod.bp)
    import oauth_google
    app.register_blueprint(oauth_google.bp)


def _error_json(status, code, message, **extra):
    resp = jsonify(error=code, message=message, **extra)
    resp.status_code = status
    return resp


def _install_handlers(app: Flask):
    @app.errorhandler(ApiError)
    def api_error(e: ApiError):
        resp = _error_json(e.status, e.code, e.message, **e.extra)
        if e.status == 429 and "retry_after" in e.extra:
            resp.headers["Retry-After"] = str(e.extra["retry_after"])
        return resp

    codes = {400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed",
             408: "timeout", 413: "too_large", 415: "unsupported_media_type", 416: "range_not_satisfiable", 429: "rate_limited"}

    @app.errorhandler(HTTPException)
    def http_error(e: HTTPException):
        if e.code == 404 and not request.path.startswith("/api/"):
            return spa(request.path.lstrip("/"))
        if e.code and e.code < 400:
            return e
        resp = _error_json(e.code or 500, codes.get(e.code, "error"), e.description or e.name)
        if e.code == 405 and getattr(e, "valid_methods", None):
            resp.headers["Allow"] = ", ".join(e.valid_methods)
        if e.code == 416:
            return e
        return resp

    @app.errorhandler(Exception)
    def crash(e):
        log.exception("unhandled error on %s %s", request.method, request.path)
        return _error_json(500, "server_error", "Something went wrong on the server.")

    def spa(path):
        return app.view_functions["spa"](path)


def _install_hooks(app: Flask):
    @app.before_request
    def _identity():
        if not request.path.startswith("/api/"):
            g.user = None
            return
        auth.load_identity()
        auth.csrf_check()

    @app.after_request
    def _headers(resp):
        h = resp.headers
        h.setdefault("Content-Security-Policy", CSP)
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if core.cfg().secure_cookie:
            h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.path.startswith("/api/") and "Cache-Control" not in h:
            h["Cache-Control"] = "no-store"
        return resp


def _install_frontend(app: Flask, dist: Path):
    @app.get("/api/health")
    def health():
        d = core.db()
        d.one("SELECT 1")
        return jsonify(ok=True, version=core.VERSION, schema=core.current_version(d))

    @app.route("/api/<path:rest>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def api_404(rest):
        raise ApiError(404, "not_found", "No such endpoint.")

    @app.get("/sw.js")
    def sw():
        f = dist / "sw.js"
        if not f.is_file():
            raise ApiError(404, "not_found", "No service worker.")
        resp = send_from_directory(dist, "sw.js", mimetype="text/javascript", max_age=0)
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        resp.headers["Service-Worker-Allowed"] = "/"
        return resp

    @app.get("/", defaults={"path": ""})
    @app.get("/<path:path>")
    def spa(path):
        if path.startswith("api/") or path == "api":
            raise ApiError(404, "not_found", "No such endpoint.")
        index = dist / "index.html"
        if not index.is_file():
            resp = make_response("Gaia Songs frontend is not built. Run: npm install && npm run build", 503)
            resp.mimetype = "text/plain"
            return resp
        if path:
            f = (dist / path).resolve()
            if dist.resolve() in f.parents and f.is_file():
                resp = send_from_directory(dist, path, max_age=0)
                if path.startswith("assets/"):
                    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
                elif path.endswith(".html"):
                    resp.headers["Cache-Control"] = "no-cache"
                else:
                    resp.headers["Cache-Control"] = "public, max-age=3600"
                return resp
            if "." in path.rsplit("/", 1)[-1]:   # missing asset: real 404, not the app shell
                raise ApiError(404, "not_found", "File not found.")
        resp = send_from_directory(dist, "index.html", max_age=0)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


# --------------------------------------------------------------------------- background threads
def maintenance_once(gs: GS):
    d, t = gs.db, core.now()
    d.x("DELETE FROM sessions WHERE expires_at<?", (t,))
    d.x("DELETE FROM rate_limits WHERE ts<?", (t - 86400,))
    d.x("DELETE FROM idempotency_keys WHERE created_at<?", (t - 86400,))
    d.x("DELETE FROM oauth_states WHERE created_at<?", (t - 3600,))
    d.x("DELETE FROM pending_links WHERE expires_at<?", (t,))
    d.x("DELETE FROM password_resets WHERE expires_at<?", (t - 86400,))
    try:
        import workers
        workers.purge_deleted(gs)
    except Exception:
        log.exception("purge_deleted failed")


def _loop(stop: threading.Event, interval, fn, name):
    while not stop.wait(interval):
        try:
            fn()
        except Exception:
            log.exception("%s failed", name)


def start_background(app: Flask, gs: GS):
    import player_state
    stop = threading.Event()
    gs.stop = stop
    for name, interval, fn in (("sweeper", SWEEP_INTERVAL, lambda: player_state.reap_all(gs)),
                               ("maintenance", MAINTENANCE_INTERVAL, lambda: maintenance_once(gs))):
        threading.Thread(target=_loop, args=(stop, interval, fn, name), name="gs-" + name, daemon=True).start()


# --------------------------------------------------------------------------- factory
def create_app(config=None) -> Flask:
    c = config if isinstance(config, Config) else Config(config)
    c.ensure_dirs()
    logging.basicConfig(level=logging.INFO if not c.testing else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = Flask(__name__, static_folder=None)
    app.config.update(TESTING=c.testing, MAX_CONTENT_LENGTH=(c.max_upload_mb + 8) * 1024 * 1024, JSON_SORT_KEYS=False)
    app.json.sort_keys = False
    app.json.ensure_ascii = False

    gs = GS(c)
    app.extensions["gs"] = gs
    core.migrate(gs.db)

    import player_state
    import workers
    gs.hub = player_state.Hub()
    gs.jobs = workers.JobQueue(gs, c.workers)
    gs.stop = threading.Event()

    if c.trust_proxy:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    dist = Path(os.environ.get("GSONGS_DIST") or core.ROOT / "dist")
    _install_hooks(app)
    _register_blueprints(app)
    _install_frontend(app, dist)
    _install_handlers(app)

    if c.workers > 0:
        gs.jobs.start()
    if c.background and not c.testing:
        start_background(app, gs)
    return app


# Lazy WSGI entry point so `gunicorn app:app` works. Built on first access only, so
# importing this module (tests, CLI) has no side effects. Run ONE process only
# (e.g. `gunicorn -w 1 --threads 16 app:app`): realtime state lives in memory.
_wsgi_app = None


def __getattr__(name):
    global _wsgi_app
    if name in ("app", "application"):
        if _wsgi_app is None:
            _wsgi_app = create_app()
        return _wsgi_app
    raise AttributeError(name)


# --------------------------------------------------------------------------- CLI
def port_free(host, port) -> bool:
    s = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def serve():
    c = Config()
    if not port_free(c.host, c.port):
        print(f"ERROR: {c.host}:{c.port} is already in use. Stop the other process or set GSONGS_PORT to a free port.",
              file=sys.stderr)
        return 1
    app = create_app(c)
    from waitress import serve as wserve
    print(f"Gaia Songs {core.VERSION} listening on http://{c.host}:{c.port}  (data: {c.data})")
    if not c.ffmpeg:
        print("WARNING: ffmpeg not found; uploads cannot be processed. Install ffmpeg or set GSONGS_FFMPEG.", file=sys.stderr)
    wserve(app, host=c.host, port=c.port, threads=THREADS, ident="GaiaSongs", channel_timeout=120,
           max_request_body_size=(c.max_upload_mb + 8) * 1024 * 1024)
    return 0


def backup(dest) -> int:
    c = Config()
    dest = Path(dest).expanduser().resolve()
    if c.data == dest or c.data in dest.parents:
        print("ERROR: backup destination must be outside the data directory.", file=sys.stderr)
        return 1
    dest.mkdir(parents=True, exist_ok=True)
    if not c.db_path.exists():
        print("ERROR: no database at " + str(c.db_path), file=sys.stderr)
        return 1
    src = sqlite3.connect(str(c.db_path))
    out = sqlite3.connect(str(dest / "gaia.db"))
    try:
        src.backup(out)
    finally:
        out.close()
        src.close()
    for sub in ("library", "covers", "uploads"):
        if (c.data / sub).is_dir():
            shutil.copytree(c.data / sub, dest / sub, dirs_exist_ok=True)
    print(f"Backup written to {dest}")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "serve"
    if cmd == "serve":
        return serve()
    if cmd == "migrate":
        c = Config()
        c.ensure_dirs()
        v = core.migrate(core.Database(c.db_path))
        print(f"Database at schema version {v}.")
        return 0
    if cmd == "backup":
        if len(argv) < 2:
            print("usage: python app.py backup <dir>", file=sys.stderr)
            return 2
        return backup(argv[1])
    if cmd in ("create-admin", "set-password"):
        auth.cli(argv)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
