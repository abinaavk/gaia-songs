"""Authentication helpers: passwords, sessions, API tokens, decorators, and the admin CLI."""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
import secrets
import sys
from functools import wraps

from flask import g, request

import core
from core import ApiError, db, cfg, now, sha256_hex

SESSION_COOKIE = "gs_session"
SESSION_DAYS = 30
MIN_PASSWORD = 10
LOGIN_LIMIT = 5
LOGIN_WINDOW = 15 * 60
ALL_SCOPES = ["tracks:read", "tracks:write", "playlists:write", "library:read", "publish"]

try:  # argon2 preferred, scrypt fallback
    from argon2 import PasswordHasher
    from argon2.exceptions import VerifyMismatchError, InvalidHashError, VerificationError
    _ph = PasswordHasher()
except Exception:  # pragma: no cover
    _ph = None


def hash_password(pw: str) -> str:
    if _ph:
        return _ph.hash(pw)
    salt = os.urandom(16)  # pragma: no cover
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def verify_password(stored: str | None, pw: str) -> bool:
    if not stored:
        return False
    if stored.startswith("scrypt$"):
        try:
            _, s, h = stored.split("$")
            calc = hashlib.scrypt(pw.encode(), salt=base64.b64decode(s), n=2 ** 14, r=8, p=1, dklen=32)
            return hmac.compare_digest(calc, base64.b64decode(h))
        except Exception:
            return False
    if not _ph:
        return False
    try:
        return _ph.verify(stored, pw)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


_DUMMY = None


def dummy_verify(pw: str):
    """Burn comparable time for unknown users (timing-safe login)."""
    global _DUMMY
    if _DUMMY is None:
        _DUMMY = hash_password("dummy-password-for-timing")
    verify_password(_DUMMY, pw)


def check_password_policy(pw):
    if not isinstance(pw, str) or len(pw) < MIN_PASSWORD:
        raise ApiError(422, "weak_password", f"Password must be at least {MIN_PASSWORD} characters.")
    if len(pw) > 256:
        raise ApiError(422, "weak_password", "Password is too long.")


# --------------------------------------------------------------------------- sessions
def device_label(ua: str) -> str:
    ua = ua or ""
    browser = next((n for k, n in (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"), ("curl/", "curl"), ("python", "Python")) if k in ua), "Browser")
    os_ = next((n for k, n in (("Android", "Android"), ("iPhone", "iOS"), ("iPad", "iPadOS"), ("Windows", "Windows"), ("Mac OS", "macOS"), ("Linux", "Linux")) if k in ua), "")
    return f"{browser} on {os_}" if os_ else browser


def create_session(user_id: int, device_name: str | None = None) -> str:
    d = db()
    raw = secrets.token_urlsafe(32)
    t = now()
    d.x("INSERT INTO sessions(token_hash,user_id,device_name,ip,created_at,last_seen,expires_at) VALUES (?,?,?,?,?,?,?)",
        (sha256_hex(raw), user_id, (device_name or device_label(request.headers.get("User-Agent", "")))[:80],
         core.client_ip(), t, t, t + SESSION_DAYS * 86400))
    return raw


def set_cookie(resp, raw):
    resp.set_cookie(SESSION_COOKIE, raw, max_age=SESSION_DAYS * 86400, httponly=True, samesite="Lax",
                    secure=cfg().secure_cookie, path="/")
    return resp


def clear_cookie(resp):
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


def user_public(u) -> dict:
    return {"id": u["id"], "email": u["email"], "display_name": u["display_name"], "avatar_id": u["avatar_id"],
            "role": u["role"], "google_linked": bool(u["google_sub"]), "has_password": bool(u["password_hash"])}


def _load_session():
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        return
    d = db()
    r = d.one("SELECT s.id sid,s.last_seen,s.expires_at,u.* FROM sessions s JOIN users u ON u.id=s.user_id "
              "WHERE s.token_hash=?", (sha256_hex(raw),))
    if not r or r["expires_at"] < now() or r["disabled"]:
        return
    t = now()
    if t - r["last_seen"] > 60:
        d.x("UPDATE sessions SET last_seen=?, expires_at=? WHERE id=?", (t, t + SESSION_DAYS * 86400, r["sid"]))
    g.user = r
    g.session_id = r["sid"]


def _load_bearer():
    h = request.headers.get("Authorization", "")
    if not h.lower().startswith("bearer "):
        return
    raw = h[7:].strip()
    d = db()
    tok = d.one("SELECT * FROM api_tokens WHERE token_hash=?", (sha256_hex(raw),))
    if not tok or tok["revoked"] or (tok["expires_at"] and tok["expires_at"] < now()):
        return
    u = d.one("SELECT * FROM users WHERE id=?", (tok["user_id"],))
    if not u or u["disabled"]:
        return
    g.user, g.token = u, tok
    g.scopes = set(core.jload(tok["scopes"], []))


def load_identity():
    g.user = None
    g.token = None
    g.scopes = set()
    g.session_id = None
    if request.path.startswith("/api/v1/"):
        _load_bearer()   # agent API: Bearer only, cookies ignored
    else:
        _load_session()


CSRF_EXEMPT_PREFIX = ("/api/v1/",)


def csrf_check():
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path.startswith("/api/"):
        if request.path.startswith(CSRF_EXEMPT_PREFIX):
            return
        if request.headers.get("X-Request") != "GaiaSongs":
            raise ApiError(403, "csrf", "Missing X-Request header.")


def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if not g.user:
            raise ApiError(401, "unauthorized", "Sign in required.")
        return f(*a, **k)
    return w


def admin_required(f):
    @wraps(f)
    def w(*a, **k):
        if not g.user:
            raise ApiError(401, "unauthorized", "Sign in required.")
        if g.user["role"] != "admin":
            raise ApiError(403, "forbidden", "Admin only.")
        return f(*a, **k)
    return w


def scope_required(scope):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            if not g.user or not g.token:
                raise ApiError(401, "unauthorized", "Valid Bearer token required.")
            d = db()
            # per-token rate limit (SQLite sliding window, 60s)
            ok, retry = core.rate_hit(d, f"tok:{g.token['id']}", g.token["rate_limit"], 60)
            if not ok:
                raise ApiError(429, "rate_limited", "Token rate limit exceeded.", retry_after=retry)
            d.x("UPDATE api_tokens SET last_used=? WHERE id=?", (now(), g.token["id"]))
            if scope and scope not in g.scopes:
                raise ApiError(403, "insufficient_scope", f"Token lacks scope '{scope}'.", required=scope)
            return f(*a, **k)
        return w
    return deco


def is_admin() -> bool:
    return bool(g.user and g.user["role"] == "admin")


def new_token() -> str:
    return "gsk_" + secrets.token_urlsafe(32)


# --------------------------------------------------------------------------- CLI
def _open():
    c = core.Config()
    c.ensure_dirs()
    d = core.Database(c.db_path)
    core.migrate(d)
    return c, d


def create_user(d, email, password, display_name="", role="user"):
    email = email.strip().lower()
    if not core.valid_email(email):
        raise ApiError(422, "bad_email", "Invalid email.")
    check_password_policy(password)
    if d.one("SELECT 1 FROM users WHERE email=?", (email,)):
        raise ApiError(409, "email_taken", "Email already registered.")
    cur = d.x("INSERT INTO users(email,display_name,password_hash,role,created_at) VALUES (?,?,?,?,?)",
              (email, display_name or email.split("@")[0], hash_password(password), role, now()))
    return cur.lastrowid


def _prompt_password(stdin=False):
    if stdin:
        return sys.stdin.readline().rstrip("\n")
    a = getpass.getpass("Password (hidden, min 10 chars): ")
    b = getpass.getpass("Repeat password: ")
    if a != b:
        raise SystemExit("Passwords do not match.")
    return a


def cli(argv=None):
    ap = argparse.ArgumentParser(prog="gaia-auth")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("create-admin", "set-password"):
        p = sub.add_parser(name)
        p.add_argument("email", nargs="?", help="account email")
        p.add_argument("--email", dest="email_opt", help=argparse.SUPPRESS)  # legacy spelling
        p.add_argument("--name", default="")
        p.add_argument("--password-stdin", action="store_true", help="read password from stdin (scripting)")
    a = ap.parse_args(argv)
    a.email = a.email or a.email_opt
    if not a.email:
        ap.error("email is required")
    c, d = _open()
    try:
        pw = _prompt_password(a.password_stdin)
        if a.cmd == "create-admin":
            uid = create_user(d, a.email, pw, a.name, "admin")
            print(f"Admin created (id {uid}).")
        else:
            check_password_policy(pw)
            r = d.one("SELECT id FROM users WHERE email=?", (a.email.strip().lower(),))
            if not r:
                raise SystemExit("No such user.")
            d.x("UPDATE users SET password_hash=? WHERE id=?", (hash_password(pw), r["id"]))
            d.x("DELETE FROM sessions WHERE user_id=?", (r["id"],))
            print("Password updated; all sessions signed out.")
    except ApiError as e:
        raise SystemExit(f"Error: {e.message}")


if __name__ == "__main__":
    cli()
