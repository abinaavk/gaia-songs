"""Google OIDC with a mocked provider: real RS256 tokens signed by a throw-away key, JWKS + token endpoint stubbed."""
import json
import time
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

import core
import oauth_google
from conftest import PASSWORD, add_user

CID = "test-client-id.apps.googleusercontent.com"


@pytest.fixture(scope="module")
def keypair():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture()
def gapp(make_app, keypair, monkeypatch):
    a = make_app(registration="open", google_client_id=CID, google_client_secret="secret")
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(keypair.public_key()))
    jwk.update(kid="k1", alg="RS256", use="sig")
    monkeypatch.setattr(oauth_google, "http_get_jwks", lambda: {"keys": [jwk]})
    oauth_google._jwks_cache.update(keys=None, at=0.0)
    add_user(a, "admin@example.com", role="admin")
    return a


class Provider:
    """Drives start -> (fake Google) -> callback."""

    def __init__(self, app, keypair, monkeypatch):
        self.app, self.key, self.mp = app, keypair, monkeypatch
        self.token_requests = []

    def start(self, client, link=False):
        r = client.get("/api/auth/google/start" + ("?link=1" if link else ""))
        assert r.status_code == 302
        u = urlparse(r.headers["Location"])
        assert u.netloc == "accounts.google.com"
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        return q

    def token(self, q, nonce=None, **over):
        now = int(time.time())
        claims = {"iss": "https://accounts.google.com", "aud": CID, "sub": "g-sub-1", "email": "gina@example.com",
                  "email_verified": True, "name": "Gina G", "iat": now, "exp": now + 600, "nonce": q["nonce"] if nonce is None else nonce}
        claims.update(over)
        claims = {k: v for k, v in claims.items() if v is not ...}
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "k1"})

    def callback(self, client, q, id_token, code="authcode"):
        def fake(data):
            self.token_requests.append(data)
            return {"id_token": id_token}
        self.mp.setattr(oauth_google, "http_post_token", fake)
        return client.get("/api/auth/google/callback", query_string={"state": q["state"], "code": code})


@pytest.fixture()
def gp(gapp, keypair, monkeypatch):
    return Provider(gapp, keypair, monkeypatch)


def location(r):
    return r.headers["Location"]


def test_hidden_when_not_configured(client):
    assert client.get("/api/auth/google/start").status_code == 404
    assert client.get("/api/auth/google/callback").status_code == 404
    assert client.get("/api/auth/config").get_json()["google"] is False


def test_start_redirect_has_pkce_state_nonce(gapp, gp):
    c = gapp.test_client()
    assert c.get("/api/auth/config").get_json()["google"] is True
    q = gp.start(c)
    assert q["client_id"] == CID and q["response_type"] == "code" and "openid" in q["scope"]
    assert q["code_challenge_method"] == "S256" and q["code_challenge"] and q["state"] and q["nonce"]
    assert q["redirect_uri"].endswith("/api/auth/google/callback")
    assert gapp.extensions["gs"].db.one("SELECT COUNT(*) c FROM oauth_states")["c"] == 1


def test_happy_path_registers_new_user_in_open_mode(gapp, gp):
    c = gapp.test_client()
    q = gp.start(c)
    r = gp.callback(c, q, gp.token(q))
    assert r.status_code == 302 and location(r) == "/"
    me = c.get("/api/me").get_json()["user"]
    assert me["email"] == "gina@example.com" and me["google_linked"] and not me["has_password"] and me["display_name"] == "Gina G"
    sent = gp.token_requests[0]
    assert sent["code"] == "authcode" and sent["code_verifier"] and sent["client_secret"] == "secret"


def test_state_is_single_use_and_unknown_state_rejected(gapp, gp):
    c = gapp.test_client()
    q = gp.start(c)
    tok = gp.token(q)
    assert location(gp.callback(c, q, tok)) == "/"
    r = gp.callback(gapp.test_client(), q, tok)                       # replay
    assert "google_bad_state" in location(r)
    r = gapp.test_client().get("/api/auth/google/callback", query_string={"state": "forged", "code": "x"})
    assert "google_bad_state" in location(r)


def test_state_expires(gapp, gp, monkeypatch):
    c = gapp.test_client()
    q = gp.start(c)
    t0 = core.now()
    monkeypatch.setattr(core, "_clock", lambda: t0 + oauth_google.STATE_TTL + 5)
    assert "google_bad_state" in location(gp.callback(c, q, gp.token(q)))


def test_bad_nonce_rejected(gapp, gp):
    c = gapp.test_client()
    q = gp.start(c)
    r = gp.callback(c, q, gp.token(q, nonce="attacker-nonce"))
    assert "google_bad_nonce" in location(r)
    assert c.get("/api/me").status_code == 401


def test_missing_nonce_rejected(gapp, gp):
    c = gapp.test_client()
    q = gp.start(c)
    assert "google_bad_nonce" in location(gp.callback(c, q, gp.token(q, nonce=...)))


def test_wrong_audience_rejected(gapp, gp):
    c = gapp.test_client()
    q = gp.start(c)
    assert "google_bad_audience" in location(gp.callback(c, q, gp.token(q, aud="someone-elses-app")))
    assert c.get("/api/me").status_code == 401


def test_expired_token_rejected(gapp, gp):
    c = gapp.test_client()
    q = gp.start(c)
    past = int(time.time()) - 3600
    assert "google_token_expired" in location(gp.callback(c, q, gp.token(q, iat=past - 600, exp=past)))


def test_unverified_email_rejected(gapp, gp):
    c = gapp.test_client()
    q = gp.start(c)
    assert "google_unverified_email" in location(gp.callback(c, q, gp.token(q, email_verified=False)))
    q = gp.start(c)
    assert "google_unverified_email" in location(gp.callback(c, q, gp.token(q, email_verified="false")))
    assert gapp.extensions["gs"].db.one("SELECT 1 FROM users WHERE email='gina@example.com'") is None


def test_wrong_issuer_rejected(gapp, gp):
    c = gapp.test_client()
    q = gp.start(c)
    assert "google_bad_issuer" in location(gp.callback(c, q, gp.token(q, iss="https://evil.example.com")))


def test_token_signed_by_unknown_key_rejected(gapp, gp):
    c = gapp.test_client()
    q = gp.start(c)
    evil = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    bad = jwt.encode({"iss": "https://accounts.google.com", "aud": CID, "sub": "x", "email": "gina@example.com", "email_verified": True,
                      "iat": now, "exp": now + 60, "nonce": q["nonce"]}, evil, algorithm="RS256", headers={"kid": "k1"})
    assert "google_bad_token" in location(gp.callback(c, q, bad))


def test_alg_none_and_hs256_rejected(gapp, gp):
    c = gapp.test_client()
    now = int(time.time())
    claims = {"iss": "https://accounts.google.com", "aud": CID, "sub": "x", "email": "gina@example.com", "email_verified": True,
              "iat": now, "exp": now + 60}
    for tok in (jwt.encode({**claims, "nonce": "n"}, None, algorithm="none", headers={"kid": "k1"}),
                jwt.encode({**claims, "nonce": "n"}, "secret" * 8, algorithm="HS256", headers={"kid": "k1"}), "garbage.token.here"):
        q = gp.start(c)
        assert "google_bad_token" in location(gp.callback(c, q, tok))
    assert c.get("/api/me").status_code == 401


def test_user_denied_at_google(gapp):
    r = gapp.test_client().get("/api/auth/google/callback", query_string={"error": "access_denied"})
    assert "google_denied" in location(r)


def test_returning_google_user_logs_in_by_sub(gapp, gp):
    c = gapp.test_client()
    q = gp.start(c)
    gp.callback(c, q, gp.token(q))
    c2 = gapp.test_client()
    q = gp.start(c2)
    gp.callback(c2, q, gp.token(q, email="changed@example.com"))      # same sub, new email
    assert c2.get("/api/me").get_json()["user"]["email"] == "gina@example.com"
    assert gapp.extensions["gs"].db.one("SELECT COUNT(*) c FROM users")["c"] == 2


def test_invite_mode_needs_email_bound_invite(make_app, keypair, monkeypatch):
    a = make_app(registration="invite", google_client_id=CID, google_client_secret="s")
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(keypair.public_key()))
    jwk.update(kid="k1")
    monkeypatch.setattr(oauth_google, "http_get_jwks", lambda: {"keys": [jwk]})
    oauth_google._jwks_cache.update(keys=None, at=0.0)
    add_user(a, "admin@example.com", role="admin")
    gp = Provider(a, keypair, monkeypatch)
    c = a.test_client()
    q = gp.start(c)
    assert "invite_required" in location(gp.callback(c, q, gp.token(q)))
    a.extensions["gs"].db.x("INSERT INTO invites(code_hash,email,created_at) VALUES ('h','gina@example.com',?)", (core.now(),))
    q = gp.start(c)
    assert location(gp.callback(c, q, gp.token(q))) == "/"
    assert a.extensions["gs"].db.one("SELECT uses FROM invites")["uses"] == 1


def test_closed_mode_blocks_new_google_users(make_app, keypair, monkeypatch):
    a = make_app(registration="closed", google_client_id=CID, google_client_secret="s")
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(keypair.public_key()))
    jwk.update(kid="k1")
    monkeypatch.setattr(oauth_google, "http_get_jwks", lambda: {"keys": [jwk]})
    oauth_google._jwks_cache.update(keys=None, at=0.0)
    add_user(a, "admin@example.com", role="admin")
    gp = Provider(a, keypair, monkeypatch)
    c = a.test_client()
    q = gp.start(c)
    assert "registration_closed" in location(gp.callback(c, q, gp.token(q)))


def test_no_auto_link_onto_password_account_requires_password(gapp, gp):
    add_user(gapp, "gina@example.com", name="Gina")
    c = gapp.test_client()
    q = gp.start(c)
    r = gp.callback(c, q, gp.token(q))
    assert location(r) == "/login?link=1"
    assert c.get("/api/me").status_code == 401                         # NOT signed in
    d = gapp.extensions["gs"].db
    assert d.one("SELECT google_sub FROM users WHERE email='gina@example.com'")["google_sub"] is None
    # wrong password
    assert c.post("/api/auth/google/link", json={"password": "wrong-wrong-wrong"}).status_code == 403
    assert d.one("SELECT google_sub FROM users WHERE email='gina@example.com'")["google_sub"] is None
    # no pending cookie
    assert gapp.test_client().post("/api/auth/google/link", json={"password": PASSWORD}).status_code == 400
    # right password
    r = c.post("/api/auth/google/link", json={"password": PASSWORD})
    assert r.status_code == 200 and r.get_json()["user"]["google_linked"] is True
    assert c.get("/api/me").status_code == 200
    # pending link is single use
    assert c.post("/api/auth/google/link", json={"password": PASSWORD}).status_code == 400


def test_link_password_brute_force_limited(gapp, gp):
    add_user(gapp, "gina@example.com")
    c = gapp.test_client()
    q = gp.start(c)
    gp.callback(c, q, gp.token(q))
    codes = [c.post("/api/auth/google/link", json={"password": "nope-nope-nope"}).status_code for _ in range(6)]
    assert codes[:5] == [403] * 5 and codes[5] == 429


def test_link_expires(gapp, gp, monkeypatch):
    add_user(gapp, "gina@example.com")
    c = gapp.test_client()
    q = gp.start(c)
    gp.callback(c, q, gp.token(q))
    t0 = core.now()
    monkeypatch.setattr(core, "_clock", lambda: t0 + 700)
    assert c.post("/api/auth/google/link", json={"password": PASSWORD}).status_code == 400


def test_password_less_existing_account_is_linked_by_verified_email(gapp, gp):
    uid = add_user(gapp, "gina@example.com")
    gapp.extensions["gs"].db.x("UPDATE users SET password_hash=NULL WHERE id=?", (uid,))
    c = gapp.test_client()
    q = gp.start(c)
    assert location(gp.callback(c, q, gp.token(q))) == "/"
    assert c.get("/api/me").get_json()["user"]["id"] == uid


def test_explicit_link_when_signed_in(gapp, gp):
    uid = add_user(gapp, "me@example.com")
    c = gapp.test_client()
    c.post("/api/auth/login", json={"email": "me@example.com", "password": PASSWORD})
    q = gp.start(c, link=True)
    r = gp.callback(c, q, gp.token(q, email="different@gmail.com", sub="g-sub-me"))
    assert location(r) == "/?google=linked"
    assert c.get("/api/me").get_json()["user"]["google_linked"] is True
    assert gapp.extensions["gs"].db.one("SELECT google_sub FROM users WHERE id=?", (uid,))["google_sub"] == "g-sub-me"


def test_link_to_sub_owned_by_someone_else_refused(gapp, gp):
    add_user(gapp, "owner@example.com")
    gapp.extensions["gs"].db.x("UPDATE users SET google_sub='g-taken' WHERE email='owner@example.com'")
    add_user(gapp, "me@example.com")
    c = gapp.test_client()
    c.post("/api/auth/login", json={"email": "me@example.com", "password": PASSWORD})
    q = gp.start(c, link=True)
    assert "google_in_use" in location(gp.callback(c, q, gp.token(q, sub="g-taken")))


def test_disabled_account_cannot_google_login(gapp, gp):
    uid = add_user(gapp, "gina@example.com")
    d = gapp.extensions["gs"].db
    d.x("UPDATE users SET google_sub='g-sub-1', disabled=1 WHERE id=?", (uid,))
    c = gapp.test_client()
    q = gp.start(c)
    assert "account_disabled" in location(gp.callback(c, q, gp.token(q)))
    assert c.get("/api/me").status_code == 401
