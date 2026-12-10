"""Security headers, error format, SPA fallback safety."""
import pytest

import app as appmod
from conftest import build_app, new_client


def test_security_headers_on_api_and_spa(app, user_client):
    for r in (user_client.get("/api/me"), user_client.get("/api/health"), user_client.get("/"), user_client.get("/some/spa/route"),
              user_client.get("/api/nope")):
        h = r.headers
        assert h["X-Content-Type-Options"] == "nosniff", r.request.path
        assert h["X-Frame-Options"] == "DENY"
        assert h["Referrer-Policy"] == "same-origin"
        assert "camera=()" in h["Permissions-Policy"]
        assert h["Cross-Origin-Opener-Policy"] == "same-origin"
        csp = h["Content-Security-Policy"]
        assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp and "script-src 'self'" in csp
        assert "unsafe-eval" not in csp and "script-src 'self' 'unsafe" not in csp


def test_api_responses_not_cached(user_client):
    assert user_client.get("/api/me").headers["Cache-Control"] == "no-store"
    assert user_client.get("/api/tracks").headers["Cache-Control"] == "no-store"


def test_hsts_only_with_secure_cookie(make_app):
    plain = make_app()
    assert "Strict-Transport-Security" not in plain.test_client().get("/api/health").headers
    sec = make_app(secure_cookie=True)
    assert "max-age=" in sec.test_client().get("/api/health").headers["Strict-Transport-Security"]


def test_secure_cookie_flag(make_app):
    a = make_app(secure_cookie=True)
    from conftest import add_user
    add_user(a, "u@example.com")
    c = a.test_client()
    r = c.post("/api/auth/login", json={"email": "u@example.com", "password": "correct horse battery"})
    assert "Secure" in r.headers["Set-Cookie"] and "HttpOnly" in r.headers["Set-Cookie"]


def test_errors_are_json_never_tracebacks(app, user_client):
    c = user_client
    r = c.get("/api/does-not-exist")
    assert r.status_code == 404 and r.get_json()["error"] == "not_found"
    r = c.post("/api/does-not-exist", json={})
    assert r.status_code == 404 and r.is_json
    r = c.delete("/api/health")
    assert r.status_code in (404, 405) and r.is_json          # catch-all /api route answers wrong-method calls with 404
    r = c.post("/api/tracks", json={})
    assert r.status_code in (404, 405) and r.is_json
    r = c.post("/api/playlists", data="{broken json", content_type="application/json")
    assert r.status_code == 422 and r.is_json
    assert "Traceback" not in r.get_data(as_text=True)


def test_unhandled_exception_becomes_clean_500(app, user_client, monkeypatch):
    import routes.library as lib

    def boom(*a, **k):
        raise RuntimeError("secret internal detail /etc/passwd")
    monkeypatch.setattr(lib, "list_tracks", boom)
    r = user_client.get("/api/tracks")
    assert r.status_code == 500 and r.get_json()["error"] == "server_error"
    assert "secret internal" not in r.get_data(as_text=True)


def test_health_endpoint_public(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.get_json()["ok"] is True


def test_spa_fallback_and_missing_asset(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>shell</html>")
    (dist / "assets" / "app.abc.js").write_text("console.log(1)")
    (dist / "sw.js").write_text("//sw")
    (tmp_path / "secret.txt").write_text("TOP-SECRET")
    monkeypatch.setenv("GSONGS_DIST", str(dist))
    a = build_app(tmp_path / "run")
    c = a.test_client()
    try:
        assert c.get("/").data == b"<html>shell</html>"
        assert c.get("/admin").data == b"<html>shell</html>" and c.get("/contribute").status_code == 200
        r = c.get("/assets/app.abc.js")
        assert r.status_code == 200 and "immutable" in r.headers["Cache-Control"]
        assert c.get("/assets/missing.js").status_code == 404
        assert c.get("/api/whatever").is_json
        sw = c.get("/sw.js")
        assert sw.status_code == 200 and "no-store" in sw.headers["Cache-Control"] and sw.headers["Service-Worker-Allowed"] == "/"
        assert c.get("/index.html").headers["Cache-Control"] == "no-cache"
        for p in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/assets/../../secret.txt", "/assets/%2e%2e%2f%2e%2e%2fsecret.txt",
                  "//etc/passwd", "/%252e%252e/secret.txt", "/assets/..\\..\\secret.txt"):
            r = c.get(p)
            assert b"TOP-SECRET" not in r.data and b"root:" not in r.data, p
            assert r.status_code != 500, p
    finally:
        a.extensions["gs"].db.close_all()


def test_frontend_not_built_message(tmp_path, monkeypatch):
    monkeypatch.setenv("GSONGS_DIST", str(tmp_path / "nodist"))
    a = build_app(tmp_path / "run")
    try:
        r = a.test_client().get("/")
        assert r.status_code == 503 and b"not built" in r.data
    finally:
        a.extensions["gs"].db.close_all()


def test_sql_injection_in_ids_and_params(seeded, user_client):
    c = user_client
    assert c.get("/api/tracks/1 OR 1=1").status_code == 404
    assert c.get("/api/tracks?genre=' OR 1=1 --").get_json()["total"] == 0
    assert c.get("/api/tracks?sort=title; DROP TABLE tracks").status_code == 200
    assert c.get("/api/genres/' OR '1'='1").get_json()["total"] == 0
    assert c.get("/api/tracks").get_json()["total"] == 3


def test_xss_payload_is_returned_as_json_data_only(app, user_client):
    from conftest import seed_track
    tid = seed_track(app, "<script>alert(1)</script>", "<img src=x onerror=alert(1)>")
    r = user_client.get(f"/api/tracks/{tid}")
    assert r.mimetype == "application/json" and r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.get_json()["title"] == "<script>alert(1)</script>"


def test_upload_size_limit_enforced_by_flask(make_app):
    a = make_app(max_upload_mb=1)
    from conftest import add_user, login
    add_user(a, "u@example.com")
    c = a.test_client()
    login(c, "u@example.com")
    r = c.post("/api/playlists/import-m3u", data=b"x" * (10 * 1024 * 1024), content_type="text/plain")
    assert r.status_code == 413
    assert r.is_json
