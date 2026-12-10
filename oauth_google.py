"""Google sign-in: OpenID Connect authorization-code flow with PKCE, state and nonce.
The feature is hidden (404 + google:false in /api/auth/config) unless GSONGS_GOOGLE_CLIENT_ID/SECRET are set."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from urllib.parse import urlencode

from flask import Blueprint, g, jsonify, redirect, request

import auth
import core
from core import ApiError, body, cfg, db, now, sha256_hex

bp = Blueprint("google", __name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
STATE_TTL = 600
LINK_COOKIE = "gs_link"

_jwks_cache = {"keys": None, "at": 0.0}
_jwks_lock = threading.Lock()


# --- network seams (monkeypatched in tests) ---------------------------------
def http_post_token(data: dict) -> dict:
    import requests
    r = requests.post(TOKEN_URL, data=data, timeout=15)
    if r.status_code != 200:
        raise ApiError(502, "google_token_failed", "Google rejected the sign-in code.")
    return r.json()


def http_get_jwks() -> dict:
    import requests
    r = requests.get(JWKS_URL, timeout=15)
    r.raise_for_status()
    return r.json()


def get_jwks(force=False) -> list:
    with _jwks_lock:
        if force or not _jwks_cache["keys"] or time.time() - _jwks_cache["at"] > 3600:
            _jwks_cache["keys"] = http_get_jwks().get("keys", [])
            _jwks_cache["at"] = time.time()
        return _jwks_cache["keys"]


def redirect_uri(c) -> str:
    return (c.base_url or request.host_url.rstrip("/")) + "/api/auth/google/callback"


def pkce_pair():
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def verify_id_token(c, id_token: str, nonce: str) -> dict:
    """Verify signature (JWKS), iss, aud, exp, nonce and email_verified. Raises ApiError(400,'google_*')."""
    import jwt
    try:
        header = jwt.get_unverified_header(id_token)
        if header.get("alg") != "RS256":
            raise ApiError(400, "google_bad_token", "Unexpected token algorithm.")
        keys = get_jwks()
        jwk = next((k for k in keys if k.get("kid") == header.get("kid")), None)
        if not jwk:
            jwk = next((k for k in get_jwks(force=True) if k.get("kid") == header.get("kid")), None)
        if not jwk:
            raise ApiError(400, "google_bad_token", "Unknown signing key.")
        claims = jwt.decode(id_token, jwt.PyJWK(jwk).key, algorithms=["RS256"], audience=c.google_client_id,
                            options={"require": ["exp", "iat", "iss", "aud", "sub"]}, leeway=30)
    except ApiError:
        raise
    except jwt.ExpiredSignatureError:
        raise ApiError(400, "google_token_expired", "Sign-in token expired.")
    except jwt.InvalidAudienceError:
        raise ApiError(400, "google_bad_audience", "Token was issued for another application.")
    except jwt.PyJWTError:
        raise ApiError(400, "google_bad_token", "Token verification failed.")
    if claims.get("iss") not in ISSUERS:
        raise ApiError(400, "google_bad_issuer", "Unexpected token issuer.")
    if not hmac.compare_digest(str(claims.get("nonce") or ""), nonce):
        raise ApiError(400, "google_bad_nonce", "Nonce mismatch.")
    if claims.get("email_verified") not in (True, "true", "True"):
        raise ApiError(400, "google_unverified_email", "Google account email is not verified.")
    if not claims.get("email"):
        raise ApiError(400, "google_no_email", "Google did not return an email.")
    return claims


def _fail(code):
    return redirect(f"/login?error={code}")


@bp.get("/api/auth/google/start")
def start():
    c, d = cfg(), db()
    if not c.google_enabled:
        raise ApiError(404, "not_found", "Google sign-in is not configured.")
    uid = g.user["id"] if g.get("user") and request.args.get("link") else None
    ok, _ = core.rate_hit(d, f"gstart:{core.client_ip()}", 30, 600)
    if not ok:
        raise ApiError(429, "rate_limited", "Slow down.")
    d.x("DELETE FROM oauth_states WHERE created_at<?", (now() - STATE_TTL,))
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    verifier, challenge = pkce_pair()
    d.x("INSERT INTO oauth_states(state,nonce,verifier,user_id,created_at) VALUES (?,?,?,?,?)", (state, nonce, verifier, uid, now()))
    q = urlencode({"client_id": c.google_client_id, "redirect_uri": redirect_uri(c), "response_type": "code",
                   "scope": "openid email profile", "state": state, "nonce": nonce, "code_challenge": challenge,
                   "code_challenge_method": "S256", "prompt": "select_account"})
    return redirect(f"{AUTH_URL}?{q}", 302)


@bp.get("/api/auth/google/callback")
def callback():
    c, d = cfg(), db()
    if not c.google_enabled:
        raise ApiError(404, "not_found", "Google sign-in is not configured.")
    if request.args.get("error"):
        return _fail("google_denied")
    st = d.one("SELECT * FROM oauth_states WHERE state=?", (request.args.get("state", ""),))
    if not st or st["created_at"] < now() - STATE_TTL:
        return _fail("google_bad_state")
    d.x("DELETE FROM oauth_states WHERE state=?", (st["state"],))     # single use
    code = request.args.get("code")
    if not code:
        return _fail("google_no_code")
    try:
        tok = http_post_token({"code": code, "client_id": c.google_client_id, "client_secret": c.google_client_secret,
                               "redirect_uri": redirect_uri(c), "grant_type": "authorization_code", "code_verifier": st["verifier"]})
        claims = verify_id_token(c, tok.get("id_token", ""), st["nonce"])
        return finish_login(c, d, claims, st["user_id"])
    except ApiError as e:
        core.audit(d, "google_login_failed", None, {"code": e.code})
        return _fail(e.code)


def finish_login(c, d, claims, link_user_id):
    sub, email = claims["sub"], claims["email"].lower()
    by_sub = d.one("SELECT * FROM users WHERE google_sub=?", (sub,))
    if link_user_id:
        if by_sub and by_sub["id"] != link_user_id:
            return _fail("google_in_use")
        d.x("UPDATE users SET google_sub=? WHERE id=?", (sub, link_user_id))
        core.audit(d, "google_linked", link_user_id, user_id=link_user_id)
        return redirect("/?google=linked")
    user = by_sub
    if not user:
        existing = d.one("SELECT * FROM users WHERE email=?", (email,))
        if existing:
            if existing["disabled"]:
                return _fail("account_disabled")
            if existing["password_hash"]:
                # never auto-link onto a password account: require proof of the password
                raw = secrets.token_urlsafe(32)
                d.x("INSERT INTO pending_links(token_hash,user_id,google_sub,expires_at) VALUES (?,?,?,?)",
                    (sha256_hex(raw), existing["id"], sub, now() + 600))
                resp = redirect("/login?link=1")
                resp.set_cookie(LINK_COOKIE, raw, max_age=600, httponly=True, samesite="Lax", secure=c.secure_cookie, path="/api/auth/google")
                return resp
            d.x("UPDATE users SET google_sub=? WHERE id=?", (sub, existing["id"]))
            user = d.one("SELECT * FROM users WHERE id=?", (existing["id"],))
        else:
            user = _google_register(c, d, claims)
            if isinstance(user, str):
                return _fail(user)
    if user["disabled"]:
        return _fail("account_disabled")
    core.log_activity(d, user["id"], "login", {"via": "google"})
    resp = redirect("/")
    return auth.set_cookie(resp, auth.create_session(user["id"], "Google sign-in"))


def _google_register(c, d, claims):
    email = claims["email"].lower()
    if d.one("SELECT COUNT(*) c FROM users")["c"] == 0:
        return "setup_needed"
    mode = core.registration_mode(d, c)
    role, inv = "user", None
    if mode == "closed":
        return "registration_closed"
    if mode == "invite":
        inv = d.one("SELECT * FROM invites WHERE email=? AND uses<max_uses AND (expires_at IS NULL OR expires_at>?)", (email, now()))
        if not inv:
            return "invite_required"
        role = inv["role"]
    with d.tx():
        if inv:
            d.x("UPDATE invites SET uses=uses+1 WHERE id=?", (inv["id"],))
        cur = d.x("INSERT INTO users(email,display_name,password_hash,role,google_sub,created_at) VALUES (?,?,?,?,?,?)",
                  (email, (claims.get("name") or email.split("@")[0])[:60], None, role, claims["sub"], now()))
    core.log_activity(d, cur.lastrowid, "register", {"via": "google"})
    return d.one("SELECT * FROM users WHERE id=?", (cur.lastrowid,))


@bp.post("/api/auth/google/link")
def link():
    d = db()
    raw = request.cookies.get(LINK_COOKIE, "")
    pl = d.one("SELECT * FROM pending_links WHERE token_hash=?", (sha256_hex(raw),)) if raw else None
    if not pl or pl["expires_at"] < now():
        raise ApiError(400, "no_pending_link", "No pending Google link; start again.")
    key = f"login:{core.client_ip()}:link{pl['user_id']}"
    if core.rate_count(d, key, auth.LOGIN_WINDOW) >= auth.LOGIN_LIMIT:
        raise ApiError(429, "rate_limited", "Too many attempts.")
    u = d.one("SELECT * FROM users WHERE id=?", (pl["user_id"],))
    if not u or not auth.verify_password(u["password_hash"], body().get("password") or ""):
        core.rate_add(d, key)
        raise ApiError(403, "wrong_password", "Password is incorrect.")
    d.x("UPDATE users SET google_sub=? WHERE id=?", (pl["google_sub"], u["id"]))
    d.x("DELETE FROM pending_links WHERE token_hash=?", (pl["token_hash"],))
    core.audit(d, "google_linked", u["id"], user_id=u["id"])
    core.log_activity(d, u["id"], "login", {"via": "google"})
    resp = jsonify(user=auth.user_public(d.one("SELECT * FROM users WHERE id=?", (u["id"],))))
    resp.delete_cookie(LINK_COOKIE, path="/api/auth/google")
    return auth.set_cookie(resp, auth.create_session(u["id"], "Google sign-in"))
