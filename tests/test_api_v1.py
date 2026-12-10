"""Agent API /api/v1: Bearer auth, scopes, rate limits, audit, uploads, URL import (SSRF), idempotency, playlists, docs."""
import json
import socket

import pytest

import auth
import core
import scanner_import
from conftest import add_user, seed_track
from test_fixtures_audio import ffmpeg_paths, make_tone, needs_ffmpeg

ALL = ["tracks:read", "tracks:write", "playlists:write", "library:read", "publish"]
RIGHTS = {"confirmed": True, "licence": "CC BY 4.0", "credit_text": "Tester, CC BY 4.0"}


# --------------------------------------------------------------------------- fixtures / helpers
@pytest.fixture()
def api(make_app):
    ff, fp = ffmpeg_paths()
    return make_app(ffmpeg=ff or "", ffprobe=fp or "")


def mk_token(app, uid, scopes=ALL, rate_limit=120, expires_at=None, name="agent"):
    raw = auth.new_token()
    d = app.extensions["gs"].db
    cur = d.x("INSERT INTO api_tokens(user_id,name,token_hash,prefix,scopes,rate_limit,expires_at,created_at) VALUES (?,?,?,?,?,?,?,?)",
              (uid, name, core.sha256_hex(raw), raw[:8], json.dumps(list(scopes)), rate_limit, expires_at, core.now()))
    return raw, cur.lastrowid


def H(tok, **extra):
    return {"Authorization": "Bearer " + tok, **extra}


@pytest.fixture()
def uid(api):
    return add_user(api, "agent-owner@example.com", name="Owner")


@pytest.fixture()
def tok(api, uid):
    return mk_token(api, uid)[0]


@pytest.fixture()
def c(api):
    return api.test_client()


def run_jobs(app):
    app.extensions["gs"].jobs.run_all()


def upload(c, tok, path, meta=None, rights=RIGHTS, name=None, **form):
    data = {"file": (open(path, "rb"), name or path.name)}
    if meta is not None:
        data["metadata"] = json.dumps(meta)
    if rights is not None:
        data["rights"] = json.dumps(rights)
    data.update(form)
    return c.post("/api/v1/tracks", data=data, headers=H(tok), content_type="multipart/form-data", csrf=False)


@pytest.fixture(scope="module")
def tone(tmp_path_factory):
    if not ffmpeg_paths()[0]:
        pytest.skip("ffmpeg not available")
    return make_tone(tmp_path_factory.mktemp("tone") / "one.mp3", 1.5, 440)


# --------------------------------------------------------------------------- auth
def test_requires_bearer_token(c):
    r = c.get("/api/v1/tracks")
    assert r.status_code == 401 and r.get_json()["error"] == "unauthorized"
    assert "Bearer" in r.headers["WWW-Authenticate"]
    assert c.get("/api/v1/tracks", headers=H("gsk_nope")).status_code == 401


def test_cookie_session_does_not_authenticate(api, c, uid):
    from conftest import login
    login(c, "agent-owner@example.com")
    assert c.get("/api/v1/tracks").status_code == 401


def test_revoked_expired_and_disabled(api, c, uid):
    t1, i1 = mk_token(api, uid)
    api.extensions["gs"].db.x("UPDATE api_tokens SET revoked=1 WHERE id=?", (i1,))
    assert c.get("/api/v1/tracks", headers=H(t1)).status_code == 401
    t2, _ = mk_token(api, uid, expires_at=core.now() - 5)
    assert c.get("/api/v1/tracks", headers=H(t2)).status_code == 401
    t3, _ = mk_token(api, uid)
    api.extensions["gs"].db.x("UPDATE users SET disabled=1 WHERE id=?", (uid,))
    assert c.get("/api/v1/tracks", headers=H(t3)).status_code == 401


def test_no_csrf_header_needed_for_writes(c, tok):
    r = c.post("/api/v1/playlists", json={"name": "x"}, headers=H(tok), csrf=False)
    assert r.status_code == 201
    # ...but the browser API still demands it, and tokens do not reach it
    assert c.post("/api/playlists", json={"name": "x"}, csrf=False).status_code == 403
    assert c.get("/api/admin/dashboard", headers=H(tok)).status_code in (401, 403, 404)


def test_scopes_enforced(api, c, uid):
    ro, _ = mk_token(api, uid, ["tracks:read"])
    assert c.get("/api/v1/tracks", headers=H(ro)).status_code == 200
    r = c.post("/api/v1/playlists", json={"name": "n"}, headers=H(ro), csrf=False)
    assert r.status_code == 403 and r.get_json()["error"] == "insufficient_scope"
    assert c.get("/api/v1/playlists", headers=H(ro)).status_code == 403
    assert c.delete("/api/v1/tracks/1", headers=H(ro), csrf=False).status_code == 403


def test_rate_limit_per_token(api, c, uid):
    t, _ = mk_token(api, uid, rate_limit=3)
    other, _ = mk_token(api, uid, rate_limit=3)
    for _ in range(3):
        assert c.get("/api/v1/tracks", headers=H(t)).status_code == 200
    r = c.get("/api/v1/tracks", headers=H(t))
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1 and r.get_json()["error"] == "rate_limited"
    assert c.get("/api/v1/tracks", headers=H(other)).status_code == 200


def test_every_call_is_audited(api, c, tok, uid):
    c.get("/api/v1/tracks?q=abc", headers=H(tok))
    c.get("/api/v1/tracks")                               # unauthenticated
    c.post("/api/v1/playlists", json={"name": "A"}, headers=H(tok), csrf=False)
    rows = api.extensions["gs"].db.q("SELECT * FROM audit_log WHERE action='api_v1.call' ORDER BY id")
    assert len(rows) == 3
    assert rows[0]["actor_token_id"] and rows[0]["actor_user_id"] == uid and "q" in rows[0]["detail"]
    assert "abc" not in rows[0]["detail"] and tok not in rows[0]["detail"]
    assert rows[1]["actor_token_id"] is None and json.loads(rows[1]["detail"])["status"] == 401
    assert json.loads(rows[2]["detail"])["status"] == 201


# --------------------------------------------------------------------------- upload
@needs_ffmpeg
def test_upload_requires_rights_and_file(c, tok, tone):
    assert upload(c, tok, tone, {"title": "x"}, rights=None).get_json()["error"] == "rights_required"
    assert upload(c, tok, tone, {"title": "x"}, rights={"confirmed": False, "licence": "CC0", "credit_text": "a"}).status_code == 422
    assert upload(c, tok, tone, {"title": "x"}, rights={"confirmed": True, "licence": "CC0"}).status_code == 422
    r = c.post("/api/v1/tracks", data={"rights": json.dumps(RIGHTS)}, headers=H(tok), content_type="multipart/form-data")
    assert r.status_code == 400 and r.get_json()["error"] == "no_file"


@needs_ffmpeg
def test_upload_rejects_non_audio(c, tok, tmp_path):
    f = tmp_path / "fake.mp3"
    f.write_bytes(b"this is not audio at all" * 50)
    r = upload(c, tok, f, {"title": "x"})
    assert r.status_code == 415
    g = tmp_path / "evil.exe"
    g.write_bytes(b"MZ")
    assert upload(c, tok, g, {"title": "x"}).status_code == 415


@needs_ffmpeg
def test_upload_draft_without_publish_scope(api, c, uid, tone):
    t, _ = mk_token(api, uid, ["tracks:write", "tracks:read"])
    r = upload(c, t, tone, {"title": "Agent Song", "artist": "Bot", "genres": ["Ambient"]})
    assert r.status_code == 202, r.get_data(as_text=True)
    j = r.get_json()
    assert j["will_publish"] is False
    run_jobs(api)
    job = c.get(f"/api/v1/jobs/{j['job_id']}", headers=H(t)).get_json()
    assert job["state"] == "done" and job["done"], job
    tr = c.get(f"/api/v1/tracks/{j['track_id']}", headers=H(t)).get_json()
    assert tr["status"] == "draft" and tr["title"] == "Agent Song" and tr["artist"]["name"] == "Bot"
    assert tr["info"]["licence"] == "CC BY 4.0" and tr["info"]["rights_confirmed"] is True
    # asking to publish without the scope is refused
    r = upload(c, t, tone, {"title": "x"}, publish="true")
    assert r.status_code == 403
    # invisible to other users' tokens
    other = add_user(api, "o@example.com")
    ot, _ = mk_token(api, other)
    assert c.get(f"/api/v1/tracks/{j['track_id']}", headers=H(ot)).status_code == 404
    assert c.get("/api/v1/tracks", headers=H(ot)).get_json()["total"] == 0


@needs_ffmpeg
def test_upload_publishes_with_publish_scope_and_dedups_by_audio(api, c, tok, tone, tmp_path):
    r = upload(c, tok, tone, {"title": "Pub"})
    assert r.status_code == 202 and r.get_json()["will_publish"] is True
    run_jobs(api)
    tid = r.get_json()["track_id"]
    assert c.get(f"/api/v1/tracks/{tid}", headers=H(tok)).get_json()["status"] == "published"
    # byte-different container, identical decoded audio is not guaranteed; same bytes under another name is
    r2 = upload(c, tok, tone, {"title": "Again"}, name="renamed.mp3")
    assert r2.status_code == 409 and r2.get_json()["error"] == "duplicate" and r2.get_json()["track_id"] == tid
    # a different tone is fine
    other = make_tone(tmp_path / "two.mp3", 1.2, 880)
    assert upload(c, tok, other, {"title": "Two"}).status_code == 202


@needs_ffmpeg
def test_publish_false_keeps_draft(api, c, tok, tone):
    r = upload(c, tok, tone, {"title": "Keep"}, publish="false")
    run_jobs(api)
    assert c.get(f"/api/v1/tracks/{r.get_json()['track_id']}", headers=H(tok)).get_json()["status"] == "draft"


@needs_ffmpeg
def test_upload_idempotency_key(api, c, tok, tone, tmp_path):
    def go(path, key="k-1"):
        data = {"file": (open(path, "rb"), path.name), "metadata": json.dumps({"title": "Idem"}), "rights": json.dumps(RIGHTS)}
        return c.post("/api/v1/tracks", data=data, headers=H(tok, **{"Idempotency-Key": key}), content_type="multipart/form-data")
    a, b = go(tone), go(tone)
    assert a.status_code == b.status_code == 202
    assert b.headers["Idempotent-Replay"] == "true" and a.get_json() == b.get_json()
    assert api.extensions["gs"].db.one("SELECT COUNT(*) n FROM tracks")["n"] == 1
    other = make_tone(tmp_path / "x.mp3", 1.1, 300)
    r = go(other)
    assert r.status_code == 422 and r.get_json()["error"] == "idempotency_key_reused"


# --------------------------------------------------------------------------- track CRUD + search
def test_patch_delete_and_search(api, c, uid, tok):
    mine = seed_track(api, "Moonlight Sonata", "Beethoven", status="draft", owner_id=uid)
    pub = seed_track(api, "Moonrise", "Someone Else", status="published", owner_id=None)
    gone = seed_track(api, "Moon Gone", "X", status="published", owner_id=uid, deleted=True)
    secret = seed_track(api, "Moon Secret", "Y", status="draft", owner_id=None)
    items = c.get("/api/v1/tracks?q=moon", headers=H(tok)).get_json()["items"]
    assert {i["id"] for i in items} == {mine, pub}
    assert [i["id"] for i in c.get("/api/v1/tracks?mine=1", headers=H(tok)).get_json()["items"]] == [mine]
    assert c.get(f"/api/v1/tracks/{secret}", headers=H(tok)).status_code == 404
    assert c.get(f"/api/v1/tracks/{gone}", headers=H(tok)).status_code == 404
    assert c.get("/api/v1/tracks?q=moon&status=nope", headers=H(tok)).status_code == 422
    # edit own
    r = c.patch(f"/api/v1/tracks/{mine}", json={"title": "Moonlight", "genres": ["Classical"], "year": 1801}, headers=H(tok), csrf=False)
    assert r.status_code == 200 and r.get_json()["title"] == "Moonlight" and r.get_json()["genres"] == ["Classical"]
    # cannot edit a public track owned by someone else
    assert c.patch(f"/api/v1/tracks/{pub}", json={"title": "Hax"}, headers=H(tok), csrf=False).status_code == 403
    assert c.delete(f"/api/v1/tracks/{pub}", headers=H(tok), csrf=False).status_code == 403
    # publish needs scope + confirmed rights
    ro, _ = mk_token(api, uid, ["tracks:write", "tracks:read"])
    assert c.patch(f"/api/v1/tracks/{mine}", json={"status": "published"}, headers=H(ro), csrf=False).status_code == 403
    r = c.patch(f"/api/v1/tracks/{mine}", json={"status": "published"}, headers=H(tok), csrf=False)
    assert r.status_code == 422 and r.get_json()["error"] == "rights_required"
    r = c.patch(f"/api/v1/tracks/{mine}", json={"rights": RIGHTS, "status": "published"}, headers=H(tok), csrf=False)
    assert r.status_code == 200 and r.get_json()["status"] == "published"
    assert c.patch(f"/api/v1/tracks/{mine}", json={"status": "draft"}, headers=H(tok), csrf=False).get_json()["status"] == "draft"
    # delete
    assert c.delete(f"/api/v1/tracks/{mine}", headers=H(tok), csrf=False).status_code == 200
    assert c.get(f"/api/v1/tracks/{mine}", headers=H(tok)).status_code == 404


def test_job_visible_only_to_owner(api, c, uid, tok):
    d = api.extensions["gs"].db
    jid = api.extensions["gs"].jobs.enqueue("ingest", {}, user_id=uid)
    assert c.get(f"/api/v1/jobs/{jid}", headers=H(tok)).get_json()["state"] == "queued"
    ot, _ = mk_token(api, add_user(api, "o2@example.com"))
    assert c.get(f"/api/v1/jobs/{jid}", headers=H(ot)).status_code == 404
    assert c.get("/api/v1/jobs/99999", headers=H(tok)).status_code == 404


# --------------------------------------------------------------------------- playlists
def test_playlists_flow(api, c, uid, tok):
    t1 = seed_track(api, "One", "A")
    t2 = seed_track(api, "Two", "A")
    hidden = seed_track(api, "Hidden", "A", status="draft", owner_id=None)
    r = c.post("/api/v1/playlists", json={"name": "Mix", "description": "d", "track_ids": [t1]}, headers=H(tok), csrf=False)
    assert r.status_code == 201
    pid = r.get_json()["id"]
    assert r.get_json()["track_count"] == 1
    r = c.post(f"/api/v1/playlists/{pid}/tracks", json={"track_ids": [t2]}, headers=H(tok), csrf=False)
    assert r.status_code == 201 and [t["id"] for t in r.get_json()["tracks"]] == [t1, t2]
    assert c.post(f"/api/v1/playlists/{pid}/tracks", json={"track_ids": [hidden]}, headers=H(tok), csrf=False).status_code == 404
    assert c.post(f"/api/v1/playlists/{pid}/tracks", json={"track_ids": ["x"]}, headers=H(tok), csrf=False).status_code == 422
    assert c.delete(f"/api/v1/playlists/{pid}/tracks/{t1}", headers=H(tok), csrf=False).status_code == 200
    assert c.delete(f"/api/v1/playlists/{pid}/tracks/{t1}", headers=H(tok), csrf=False).status_code == 404
    got = c.get(f"/api/v1/playlists/{pid}", headers=H(tok)).get_json()
    assert [t["id"] for t in got["tracks"]] == [t2]
    assert [p["id"] for p in c.get("/api/v1/playlists", headers=H(tok)).get_json()["items"]] == [pid]
    assert c.post("/api/v1/playlists", json={}, headers=H(tok), csrf=False).status_code == 422
    # other user cannot touch it
    ot, _ = mk_token(api, add_user(api, "o3@example.com"))
    assert c.get(f"/api/v1/playlists/{pid}", headers=H(ot)).status_code == 404
    assert c.post(f"/api/v1/playlists/{pid}/tracks", json={"track_ids": [t1]}, headers=H(ot), csrf=False).status_code == 404


def test_playlist_create_idempotent(api, c, tok):
    h = H(tok, **{"Idempotency-Key": "pl-1"})
    a = c.post("/api/v1/playlists", json={"name": "Once"}, headers=h, csrf=False)
    b = c.post("/api/v1/playlists", json={"name": "Once"}, headers=h, csrf=False)
    assert a.status_code == b.status_code == 201 and a.get_json()["id"] == b.get_json()["id"]
    assert len(c.get("/api/v1/playlists", headers=H(tok)).get_json()["items"]) == 1


# --------------------------------------------------------------------------- import-url / SSRF
class FakeResp:
    def __init__(self, status=200, headers=None, body=b""):
        self.status_code, self.headers, self._body = status, headers or {}, body

    def iter_content(self, n):
        for i in range(0, len(self._body), n):
            yield self._body[i:i + n]

    def close(self):
        pass


DNS = {"cdn.example.test": "93.184.216.34", "evil.example.test": "10.0.0.5", "other.example.test": "93.184.216.35"}


@pytest.fixture()
def net(monkeypatch):
    """Fake DNS + fake HTTP. `net.routes[url] -> FakeResp`; `net.fetched` records requested URLs."""
    calls = []

    def gai(host, port, *a, **k):
        if host not in DNS:
            raise socket.gaierror("nx")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (DNS[host], port))]

    class N:
        routes, fetched = {}, calls

    def opener(url, headers, timeout):
        calls.append(url)
        return N.routes[url]

    monkeypatch.setattr(scanner_import.socket, "getaddrinfo", gai)
    monkeypatch.setattr(scanner_import, "_opener_override", opener)
    return N


def imp(c, tok, url, **extra):
    return c.post("/api/v1/tracks/import-url", json={"url": url, "metadata": {"title": "Imp"}, "rights": RIGHTS, **extra},
                  headers=H(tok), csrf=False)


@pytest.mark.parametrize("url,code", [
    ("http://cdn.example.test/a.mp3", "https_required"),
    ("ftp://cdn.example.test/a.mp3", "https_required"),
    ("https://127.0.0.1/a.mp3", "ssrf_blocked"),
    ("https://[::1]/a.mp3", "ssrf_blocked"),
    ("https://10.1.2.3/a.mp3", "ssrf_blocked"),
    ("https://192.168.0.1/a.mp3", "ssrf_blocked"),
    ("https://169.254.169.254/latest/meta-data", "ssrf_blocked"),
    ("https://localhost/a.mp3", "ssrf_blocked"),
    ("https://evil.example.test/a.mp3", "ssrf_blocked"),          # DNS resolves to a private address
    ("https://nx.example.test/a.mp3", "dns_failed"),
    ("https://user:pw@cdn.example.test/a.mp3", "bad_url"),
    ("https://cdn.example.test:8443/a.mp3", "bad_port"),
])
def test_import_url_rejects_unsafe(c, tok, net, url, code):
    r = imp(c, tok, url)
    assert r.status_code in (400, 403) and r.get_json()["error"] == code
    assert net.fetched == []


def test_import_url_needs_rights_and_scope(api, c, uid, tok, net):
    r = c.post("/api/v1/tracks/import-url", json={"url": "https://cdn.example.test/a.mp3"}, headers=H(tok), csrf=False)
    assert r.status_code == 422
    ro, _ = mk_token(api, uid, ["tracks:read"])
    assert imp(c, ro, "https://cdn.example.test/a.mp3").status_code == 403
    assert c.post("/api/v1/tracks/import-url", json={}, headers=H(tok), csrf=False).status_code == 400


@needs_ffmpeg
def test_import_url_success(api, c, tok, net, tone):
    net.routes["https://cdn.example.test/a.mp3"] = FakeResp(200, {"Content-Type": "audio/mpeg"}, tone.read_bytes())
    r = imp(c, tok, "https://cdn.example.test/a.mp3", publish="false")
    assert r.status_code == 202, r.get_data(as_text=True)
    j = r.get_json()
    run_jobs(api)
    assert c.get(f"/api/v1/jobs/{j['job_id']}", headers=H(tok)).get_json()["state"] == "done"
    tr = c.get(f"/api/v1/tracks/{j['track_id']}", headers=H(tok)).get_json()
    assert tr["status"] == "draft" and tr["title"] == "Imp" and tr["info"]["source_url"] == "https://cdn.example.test/a.mp3"


@needs_ffmpeg
def test_import_url_follows_safe_redirect_and_blocks_private_hop(api, c, tok, net, tone):
    net.routes["https://cdn.example.test/r.mp3"] = FakeResp(302, {"Location": "https://other.example.test/a.mp3"})
    net.routes["https://other.example.test/a.mp3"] = FakeResp(200, {"Content-Type": "audio/mpeg"}, tone.read_bytes())
    j = imp(c, tok, "https://cdn.example.test/r.mp3", publish="false").get_json()
    run_jobs(api)
    assert c.get(f"/api/v1/jobs/{j['job_id']}", headers=H(tok)).get_json()["state"] == "done"
    assert net.fetched == ["https://cdn.example.test/r.mp3", "https://other.example.test/a.mp3"]
    # redirect to metadata IP / to a host that re-resolves privately is never fetched
    for i, bad in enumerate(("https://169.254.169.254/x", "https://evil.example.test/x", "http://cdn.example.test/x")):
        net.routes[f"https://cdn.example.test/bad{i}.mp3"] = FakeResp(301, {"Location": bad})
        net.fetched.clear()
        j = imp(c, tok, f"https://cdn.example.test/bad{i}.mp3", publish="false").get_json()
        run_jobs(api)
        job = c.get(f"/api/v1/jobs/{j['job_id']}", headers=H(tok)).get_json()
        assert job["state"] == "failed" and net.fetched == [f"https://cdn.example.test/bad{i}.mp3"]
        assert c.get(f"/api/v1/tracks/{j['track_id']}", headers=H(tok)).get_json()["status"] == "failed"


def test_import_url_redirect_limit_content_type_and_size(api, c, tok, net):
    for i in range(5):
        net.routes[f"https://cdn.example.test/h{i}"] = FakeResp(302, {"Location": f"https://cdn.example.test/h{i + 1}"})
    j = imp(c, tok, "https://cdn.example.test/h0").get_json()
    run_jobs(api)
    job = c.get(f"/api/v1/jobs/{j['job_id']}", headers=H(tok)).get_json()
    assert job["state"] == "failed" and "redirect" in job["error"].lower()
    assert len(net.fetched) == 4                                  # original + 3 redirects, then stop
    net.routes["https://cdn.example.test/page.mp3"] = FakeResp(200, {"Content-Type": "text/html"}, b"<html>")
    j = imp(c, tok, "https://cdn.example.test/page.mp3").get_json()
    run_jobs(api)
    assert "not audio" in c.get(f"/api/v1/jobs/{j['job_id']}", headers=H(tok)).get_json()["error"]
    api.extensions["gs"].cfg.max_upload_mb = 0
    net.routes["https://cdn.example.test/big.mp3"] = FakeResp(200, {"Content-Type": "audio/mpeg", "Content-Length": "999"}, b"x" * 999)
    j = imp(c, tok, "https://cdn.example.test/big.mp3").get_json()
    run_jobs(api)
    assert "limit" in c.get(f"/api/v1/jobs/{j['job_id']}", headers=H(tok)).get_json()["error"].lower()


def test_import_url_non_audio_body_fails_ffprobe(api, c, tok, net):
    if not ffmpeg_paths()[1]:
        pytest.skip("ffprobe not available")
    net.routes["https://cdn.example.test/fake.mp3"] = FakeResp(200, {"Content-Type": "audio/mpeg"}, b"not audio" * 100)
    j = imp(c, tok, "https://cdn.example.test/fake.mp3").get_json()
    run_jobs(api)
    job = c.get(f"/api/v1/jobs/{j['job_id']}", headers=H(tok)).get_json()
    assert job["state"] == "failed"


def test_import_url_host_allowlist(make_app, net):
    app = make_app(import_allowlist="/srv/music, other.example.test")
    u = add_user(app, "al@example.com")
    t, _ = mk_token(app, u)
    cl = app.test_client()
    r = imp(cl, t, "https://cdn.example.test/a.mp3")
    assert r.status_code == 403 and r.get_json()["error"] == "host_not_allowed"
    assert imp(cl, t, "https://other.example.test/a.mp3").status_code == 202


# --------------------------------------------------------------------------- docs
def test_openapi_docs_and_llms(c):
    spec = c.get("/api/v1/openapi.json")
    assert spec.status_code == 200
    s = spec.get_json()
    assert s["openapi"].startswith("3.") and "/api/v1/tracks" in s["paths"] and "/api/v1/tracks/import-url" in s["paths"]
    assert "post" in s["paths"]["/api/v1/tracks"] and s["components"]["securitySchemes"]["bearer"]["scheme"] == "bearer"
    assert "/api/v1/jobs/{id}" in s["paths"]
    d = c.get("/api/docs")
    assert d.status_code == 200 and d.mimetype == "text/html"
    html = d.get_data(as_text=True)
    assert "/api/v1/tracks" in html and "http://" not in html.replace("http://localhost", "") and "https://cdn" not in html
    assert "<script" not in html and "<link" not in html
    t = c.get("/llms.txt")
    assert t.status_code == 200 and t.mimetype == "text/plain" and "Authorization: Bearer" in t.get_data(as_text=True)
