"""Authentication: passwords, rate limiting, CSRF, sessions, invites, registration modes, CLI."""
import io

import pytest

import app as appmod
import auth
import core
from conftest import PASSWORD, add_user, login, new_client


def make_invite(app, code="INVITE-1", email=None, max_uses=1, expires_at=None, role="user"):
    d = app.extensions["gs"].db
    d.x("INSERT INTO invites(code_hash,code_hint,email,role,max_uses,expires_at,created_at) VALUES (?,?,?,?,?,?,?)",
        (core.sha256_hex(code), code[:3], email, role, max_uses, expires_at, core.now()))
    return code


# ------------------------------------------------------------------ password login
def test_login_success_sets_httponly_cookie(app, user_id):
    c = app.test_client()
    r = login(c, "user@example.com")
    sc = r.headers["Set-Cookie"]
    assert "gs_session=" in sc and "HttpOnly" in sc and "SameSite=Lax" in sc
    me = c.get("/api/me").get_json()["user"]
    assert me["email"] == "user@example.com" and me["role"] == "user" and me["has_password"] is True
    assert "password_hash" not in me


def test_login_email_case_insensitive(app, user_id):
    login(app.test_client(), "USER@Example.COM")


def test_login_wrong_password_and_unknown_user_same_error(app, user_id):
    c = app.test_client()
    a = c.post("/api/auth/login", json={"email": "user@example.com", "password": "nope-nope-nope"})
    b = c.post("/api/auth/login", json={"email": "ghost@example.com", "password": "nope-nope-nope"})
    assert a.status_code == b.status_code == 401
    assert a.get_json() == b.get_json()
    assert a.get_json()["error"] == "invalid_credentials"


def test_login_garbage_bodies_do_not_500(app, user_id):
    c = app.test_client()
    for payload in ({}, {"email": None, "password": None}, {"email": "user@example.com", "password": 123},
                    {"email": ["x"], "password": {"a": 1}}):
        r = c.post("/api/auth/login", json=payload)
        assert r.status_code in (401, 422), payload
    assert c.post("/api/auth/login", data="not json", content_type="text/plain").status_code == 401


def test_disabled_user_cannot_login_and_session_dies(app, user_id):
    c = new_client(app, "user@example.com")
    assert c.get("/api/me").status_code == 200
    app.extensions["gs"].db.x("UPDATE users SET disabled=1 WHERE id=?", (user_id,))
    assert c.get("/api/me").status_code == 401
    login(app.test_client(), "user@example.com", expect=401)


def test_passwords_are_hashed_not_plain(app, user_id):
    h = app.extensions["gs"].db.one("SELECT password_hash FROM users WHERE id=?", (user_id,))["password_hash"]
    assert PASSWORD not in h and h.startswith(("$argon2", "scrypt$"))


def test_password_policy():
    with pytest.raises(core.ApiError):
        auth.check_password_policy("short")
    with pytest.raises(core.ApiError):
        auth.check_password_policy(None)
    with pytest.raises(core.ApiError):
        auth.check_password_policy("x" * 300)
    auth.check_password_policy("x" * 10)


# ------------------------------------------------------------------ rate limit
def test_login_rate_limit_locks_after_five_failures(app, user_id, monkeypatch):
    c = app.test_client()
    for _ in range(5):
        assert c.post("/api/auth/login", json={"email": "user@example.com", "password": "wrong-wrong"}).status_code == 401
    r = c.post("/api/auth/login", json={"email": "user@example.com", "password": PASSWORD})   # correct pw, still locked
    assert r.status_code == 429
    assert r.get_json()["error"] == "rate_limited"
    assert int(r.headers["Retry-After"]) > 0
    # a different account from the same IP is not locked
    add_user(app, "second@example.com")
    login(c, "second@example.com")
    # window expires
    t0 = core.now()
    monkeypatch.setattr(core, "_clock", lambda: t0 + auth.LOGIN_WINDOW + 5)
    login(c, "user@example.com")


def test_successful_login_resets_failure_counter(app, user_id):
    c = app.test_client()
    for _ in range(4):
        c.post("/api/auth/login", json={"email": "user@example.com", "password": "wrong-wrong"})
    login(c, "user@example.com")
    for _ in range(4):
        assert c.post("/api/auth/login", json={"email": "user@example.com", "password": "wrong-wrong"}).status_code == 401


def test_failed_logins_are_audited(app, user_id):
    app.test_client().post("/api/auth/login", json={"email": "user@example.com", "password": "wrong-wrong"})
    assert app.extensions["gs"].db.one("SELECT 1 FROM audit_log WHERE action='login_failed'")


# ------------------------------------------------------------------ CSRF
def test_csrf_header_required_on_unsafe_methods(app, user_id):
    c = app.test_client()
    r = c.post("/api/auth/login", json={"email": "user@example.com", "password": PASSWORD}, csrf=False)
    assert r.status_code == 403 and r.get_json()["error"] == "csrf"
    login(c, "user@example.com")
    for method in ("post", "put", "patch", "delete"):
        r = getattr(c, method)("/api/playlists", json={"name": "x"}, csrf=False)
        assert r.status_code == 403, method
    r = c.post("/api/auth/login", json={}, headers={"X-Request": "wrong"}, csrf=False)
    assert r.status_code == 403


def test_csrf_not_needed_for_get(app, user_id):
    c = new_client(app, "user@example.com")
    assert c.get("/api/me", csrf=False).status_code == 200


def test_cross_site_form_post_is_rejected(app, user_id):
    c = new_client(app, "user@example.com")
    r = c.post("/api/auth/logout-all", data={"a": "b"}, content_type="application/x-www-form-urlencoded", csrf=False)
    assert r.status_code == 403
    assert c.get("/api/me").status_code == 200


# ------------------------------------------------------------------ sessions
def test_unauthenticated_is_401_json(client):
    for path in ("/api/me", "/api/tracks", "/api/home", "/api/player/state", "/api/playlists", "/api/me/sessions"):
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.get_json()["error"] == "unauthorized"


def test_bogus_cookie_is_unauthenticated(client):
    client.set_cookie("gs_session", "totally-fake", domain="localhost")
    assert client.get("/api/me").status_code == 401


def test_session_expiry(app, user_id, monkeypatch):
    c = new_client(app, "user@example.com")
    t0 = core.now()
    monkeypatch.setattr(core, "_clock", lambda: t0 + (auth.SESSION_DAYS + 1) * 86400)
    assert c.get("/api/me").status_code == 401


def test_session_sliding_renewal(app, user_id, monkeypatch):
    c = new_client(app, "user@example.com")
    t0 = core.now()
    monkeypatch.setattr(core, "_clock", lambda: t0 + 20 * 86400)
    assert c.get("/api/me").status_code == 200       # renews expiry
    monkeypatch.setattr(core, "_clock", lambda: t0 + 40 * 86400)
    assert c.get("/api/me").status_code == 200


def test_session_token_stored_hashed(app, user_id):
    c = new_client(app, "user@example.com")
    raw = c.get_cookie("gs_session").value
    rows = app.extensions["gs"].db.q("SELECT token_hash FROM sessions")
    assert rows and all(r["token_hash"] != raw for r in rows)
    assert rows[0]["token_hash"] == core.sha256_hex(raw)


def test_logout_invalidates_server_side(app, user_id):
    c = new_client(app, "user@example.com")
    raw = c.get_cookie("gs_session").value
    assert c.post("/api/auth/logout").status_code == 200
    c.set_cookie("gs_session", raw, domain="localhost")     # replay the old cookie
    assert c.get("/api/me").status_code == 401


def test_per_device_sign_out(app, user_id):
    a = new_client(app, "user@example.com")
    b = new_client(app, "user@example.com")
    sess = a.get("/api/me/sessions").get_json()
    assert len(sess) == 2 and sum(s["current"] for s in sess) == 1
    other = next(s for s in sess if not s["current"])
    assert a.delete(f"/api/me/sessions/{other['id']}").status_code == 200
    assert b.get("/api/me").status_code == 401
    assert a.get("/api/me").status_code == 200
    assert a.delete(f"/api/me/sessions/{other['id']}").status_code == 404
    cur = a.get("/api/me/sessions").get_json()[0]
    assert a.delete(f"/api/me/sessions/{cur['id']}").status_code == 200
    assert a.get("/api/me").status_code == 401


def test_logout_all_signs_out_every_device(app, user_id):
    a, b = new_client(app, "user@example.com"), new_client(app, "user@example.com")
    assert a.post("/api/auth/logout-all").status_code == 200
    assert a.get("/api/me").status_code == 401 and b.get("/api/me").status_code == 401


def test_cannot_delete_another_users_session(app, user_id):
    a = new_client(app, "user@example.com")
    o = new_client(app, "other@example.com")
    sid = o.get("/api/me/sessions").get_json()[0]["id"]
    assert a.delete(f"/api/me/sessions/{sid}").status_code == 404
    assert o.get("/api/me").status_code == 200


def test_change_password_keeps_current_kills_others(app, user_id):
    a, b = new_client(app, "user@example.com"), new_client(app, "user@example.com")
    assert a.post("/api/me/password", json={"current": "wrong", "new": "brand new password"}).status_code == 403
    assert a.post("/api/me/password", json={"current": PASSWORD, "new": "short"}).status_code == 422
    assert a.post("/api/me/password", json={"current": PASSWORD, "new": "brand new password"}).status_code == 200
    assert a.get("/api/me").status_code == 200
    assert b.get("/api/me").status_code == 401
    login(app.test_client(), "user@example.com", PASSWORD, expect=401)
    login(app.test_client(), "user@example.com", "brand new password")


def test_password_reset_flow(app, user_id, monkeypatch):
    sent = []
    monkeypatch.setattr(core, "send_mail", lambda c, to, subj, text: sent.append((to, text)) or True)
    c = new_client(app, "user@example.com")
    anon = app.test_client()
    r1 = anon.post("/api/auth/reset/request", json={"email": "user@example.com"})
    r2 = anon.post("/api/auth/reset/request", json={"email": "ghost@example.com"})
    assert r1.status_code == r2.status_code == 200 and r1.get_json() == r2.get_json()
    assert len(sent) == 1
    token = sent[0][1].split("token=")[1].split()[0]
    assert anon.post("/api/auth/reset/confirm", json={"token": "bad", "password": "another long pw"}).status_code == 400
    assert anon.post("/api/auth/reset/confirm", json={"token": token, "password": "weak"}).status_code == 422
    assert anon.post("/api/auth/reset/confirm", json={"token": token, "password": "another long pw"}).status_code == 200
    assert anon.post("/api/auth/reset/confirm", json={"token": token, "password": "yet another pw!"}).status_code == 400  # single use
    assert c.get("/api/me").status_code == 401        # old sessions revoked
    login(anon, "user@example.com", "another long pw")


def test_reset_token_expires(app, user_id, monkeypatch):
    sent = []
    monkeypatch.setattr(core, "send_mail", lambda c, to, subj, text: sent.append(text) or True)
    anon = app.test_client()
    anon.post("/api/auth/reset/request", json={"email": "user@example.com"})
    token = sent[0].split("token=")[1].split()[0]
    t0 = core.now()
    monkeypatch.setattr(core, "_clock", lambda: t0 + 3700)
    assert anon.post("/api/auth/reset/confirm", json={"token": token, "password": "another long pw"}).status_code == 400


def test_delete_account_requires_password_and_protects_last_admin(app, admin_id, user_id):
    u = new_client(app, "user@example.com")
    assert u.delete("/api/me", json={"password": "bad"}).status_code == 403
    assert u.delete("/api/me", json={"password": PASSWORD}).status_code == 200
    assert app.extensions["gs"].db.one("SELECT 1 FROM users WHERE id=?", (user_id,)) is None
    a = new_client(app, "admin@example.com")
    r = a.delete("/api/me", json={"password": PASSWORD})
    assert r.status_code == 409 and r.get_json()["error"] == "last_admin"


def test_profile_patch(app, user_id):
    c = new_client(app, "user@example.com")
    assert c.patch("/api/me", json={"display_name": "  New Name "}).get_json()["user"]["display_name"] == "New Name"
    assert c.patch("/api/me", json={"display_name": " "}).status_code == 422


# ------------------------------------------------------------------ registration modes + invites
def reg(c, email="new@example.com", password=PASSWORD, invite=None, name="New"):
    body = {"email": email, "password": password, "display_name": name}
    if invite is not None:
        body["invite"] = invite
    return c.post("/api/auth/register", json=body)


def test_config_endpoint(app, make_app):
    cfg = app.test_client().get("/api/auth/config").get_json()
    assert cfg == {"registration": "invite", "google": False, "setup_needed": True, "transcoding": False}
    add_user(app, "a@example.com")
    assert app.test_client().get("/api/auth/config").get_json()["setup_needed"] is False


def test_register_blocked_until_first_admin_exists(app):
    r = reg(app.test_client())
    assert r.status_code == 403 and r.get_json()["error"] == "setup_needed"


def test_invite_mode_requires_valid_code(app, admin_id):
    c = app.test_client()
    assert reg(c).status_code == 403
    assert reg(c, invite="nope").get_json()["error"] == "invalid_invite"
    code = make_invite(app)
    r = reg(c, invite=code)
    assert r.status_code == 201 and r.get_json()["user"]["role"] == "user"
    assert c.get("/api/me").status_code == 200        # registered + logged in
    assert reg(app.test_client(), "second@example.com", invite=code).status_code == 403   # single use


def test_invite_multi_use_expiry_and_email_binding(app, admin_id):
    multi = make_invite(app, "MULTI", max_uses=2)
    assert reg(app.test_client(), "m1@example.com", invite=multi).status_code == 201
    assert reg(app.test_client(), "m2@example.com", invite=multi).status_code == 201
    assert reg(app.test_client(), "m3@example.com", invite=multi).status_code == 403
    bound = make_invite(app, "BOUND", email="only@example.com")
    assert reg(app.test_client(), "other@example.com", invite=bound).status_code == 403
    assert reg(app.test_client(), "ONLY@example.com", invite=bound).status_code == 201
    old = make_invite(app, "OLD", expires_at=core.now() - 10)
    assert reg(app.test_client(), "late@example.com", invite=old).status_code == 403


def test_invite_can_grant_admin_role(app, admin_id):
    code = make_invite(app, "ADM", role="admin")
    assert reg(app.test_client(), "newadmin@example.com", invite=code).get_json()["user"]["role"] == "admin"


def test_failed_registration_does_not_consume_invite(app, admin_id):
    code = make_invite(app)
    assert reg(app.test_client(), "bad", invite=code).status_code == 422
    assert reg(app.test_client(), "x@example.com", password="short", invite=code).status_code == 422
    assert reg(app.test_client(), "admin@example.com", invite=code).status_code == 409
    assert app.extensions["gs"].db.one("SELECT uses FROM invites")["uses"] == 0
    assert reg(app.test_client(), "x@example.com", invite=code).status_code == 201


def test_open_registration(make_app):
    a = make_app(registration="open")
    add_user(a, "admin@example.com", role="admin")
    c = a.test_client()
    r = reg(c)
    assert r.status_code == 201 and r.get_json()["user"]["role"] == "user"
    assert reg(c, "new@example.com").status_code == 409
    assert reg(a.test_client(), "bad-email").status_code == 422
    assert reg(a.test_client(), "x@example.com", password="1234").status_code == 422


def test_open_registration_cannot_escalate_role(make_app):
    a = make_app(registration="open")
    add_user(a, "admin@example.com", role="admin")
    r = a.test_client().post("/api/auth/register", json={"email": "e@example.com", "password": PASSWORD, "role": "admin"})
    assert r.get_json()["user"]["role"] == "user"


def test_closed_registration_even_with_invite(make_app):
    a = make_app(registration="closed")
    add_user(a, "admin@example.com", role="admin")
    code = make_invite(a)
    r = reg(a.test_client(), invite=code)
    assert r.status_code == 403 and r.get_json()["error"] == "registration_closed"


def test_registration_setting_overrides_env(make_app):
    a = make_app(registration="open")
    add_user(a, "admin@example.com", role="admin")
    core.set_setting(a.extensions["gs"].db, "registration", "closed")
    assert reg(a.test_client()).status_code == 403
    assert a.test_client().get("/api/auth/config").get_json()["registration"] == "closed"


def test_registration_rate_limited_per_ip(make_app):
    a = make_app(registration="open")
    add_user(a, "admin@example.com", role="admin")
    c = a.test_client()
    codes = [reg(c, f"u{i}@example.com", password="x").status_code for i in range(21)]
    assert codes[:20] == [422] * 20 and codes[20] == 429


# ------------------------------------------------------------------ CLI
@pytest.fixture()
def cli_env(tmp_path, monkeypatch):
    monkeypatch.setenv("GSONGS_DATA", str(tmp_path / "clidata"))
    return tmp_path / "clidata"


def run_cli(monkeypatch, argv, password):
    monkeypatch.setattr("sys.stdin", io.StringIO(password + "\n"))
    return appmod.main(argv)


def db_of(path):
    return core.Database(path / "gaia.db")


def test_cli_create_admin_then_login(cli_env, monkeypatch, capsys):
    assert run_cli(monkeypatch, ["create-admin", "--email", "Boss@Example.com", "--name", "Boss", "--password-stdin"], PASSWORD) == 0
    assert "Admin created" in capsys.readouterr().out
    u = db_of(cli_env).one("SELECT * FROM users")
    assert u["email"] == "boss@example.com" and u["role"] == "admin" and u["display_name"] == "Boss"
    a = appmod.create_app({"DATA": str(cli_env), "TESTING": True, "BACKGROUND": False, "WORKERS": 0})
    c = a.test_client()
    assert c.post("/api/auth/login", json={"email": "boss@example.com", "password": PASSWORD},
                  headers={"X-Request": "GaiaSongs"}).status_code == 200
    a.extensions["gs"].db.close_all()


def test_cli_create_admin_rejects_weak_password_bad_email_and_duplicate(cli_env, monkeypatch):
    with pytest.raises(SystemExit, match="at least"):
        run_cli(monkeypatch, ["create-admin", "--email", "a@example.com", "--password-stdin"], "short")
    with pytest.raises(SystemExit, match="Invalid email"):
        run_cli(monkeypatch, ["create-admin", "--email", "nope", "--password-stdin"], PASSWORD)
    run_cli(monkeypatch, ["create-admin", "--email", "a@example.com", "--password-stdin"], PASSWORD)
    with pytest.raises(SystemExit, match="already registered"):
        run_cli(monkeypatch, ["create-admin", "--email", "A@example.com", "--password-stdin"], PASSWORD)


def test_cli_set_password_revokes_sessions(cli_env, monkeypatch):
    run_cli(monkeypatch, ["create-admin", "--email", "a@example.com", "--password-stdin"], PASSWORD)
    d = db_of(cli_env)
    d.x("INSERT INTO sessions(token_hash,user_id,created_at,last_seen,expires_at) VALUES ('h',1,0,0,9e12)")
    old_hash = d.one("SELECT password_hash FROM users")["password_hash"]
    run_cli(monkeypatch, ["set-password", "--email", "a@example.com", "--password-stdin"], "a brand new password")
    assert d.one("SELECT COUNT(*) c FROM sessions")["c"] == 0
    new_hash = d.one("SELECT password_hash FROM users")["password_hash"]
    assert new_hash != old_hash and auth.verify_password(new_hash, "a brand new password")
    with pytest.raises(SystemExit, match="No such user"):
        run_cli(monkeypatch, ["set-password", "--email", "ghost@example.com", "--password-stdin"], PASSWORD)
    with pytest.raises(SystemExit, match="at least"):
        run_cli(monkeypatch, ["set-password", "--email", "a@example.com", "--password-stdin"], "short")


def test_account_deletion_cascades_personal_data(app, seeded, admin_id, user_id):
    c = new_client(app, "user@example.com")
    c.post(f"/api/tracks/{seeded.a}/like")
    c.post("/api/playlists", json={"name": "mine", "track_ids": [seeded.a]})
    c.post("/api/history", json={"track_id": seeded.a, "ms_played": 100})
    c.post("/api/devices/register", json={"name": "d"})
    assert c.delete("/api/me", json={"password": PASSWORD}).status_code == 200
    d = app.extensions["gs"].db
    for t in ("sessions", "likes", "playlists", "play_history", "devices", "activity_log"):
        assert d.one(f"SELECT COUNT(*) c FROM {t} WHERE user_id=?", (user_id,))["c"] == 0, t
    assert d.one("SELECT COUNT(*) c FROM tracks")["c"] == 5                  # library untouched
    assert c.get("/api/me").status_code == 401
