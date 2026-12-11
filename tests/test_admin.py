"""Admin API: access control, library management, chunked uploads, jobs, users/invites/tokens, settings, audit, import."""
import io
import os
import shutil
from pathlib import Path

import pytest

import core
from conftest import add_user, find_ffmpeg, login, make_audio, seed_track

H = {"X-Request": "GaiaSongs"}


@pytest.fixture(autouse=True)
def ffenv(monkeypatch):
    ff = find_ffmpeg()
    if ff:
        monkeypatch.setenv("GSONGS_FFMPEG", ff)
        probe = Path(ff).with_name("ffprobe")
        probe = str(probe) if probe.exists() else shutil.which("ffprobe")
        if probe:
            monkeypatch.setenv("GSONGS_FFPROBE", probe)


needs_ffmpeg = pytest.mark.skipif(find_ffmpeg() is None, reason="ffmpeg not available")


def last_audit(db, action):
    return db.one("SELECT * FROM audit_log WHERE action=? ORDER BY id DESC", (action,))


def rights(confirmed=True):
    return {"basis": "own", "confirmed": confirmed, "licence": "Own work", "statement": "mine"}


# ------------------------------------------------------------------ access control
ADMIN_GETS = ["/api/admin/dashboard", "/api/admin/tracks", "/api/admin/jobs", "/api/admin/albums", "/api/admin/artists",
              "/api/admin/users", "/api/admin/invites", "/api/admin/tokens", "/api/admin/settings", "/api/admin/audit",
              "/api/admin/activity", "/api/admin/stats", "/api/admin/submissions"]


@pytest.mark.parametrize("url", ADMIN_GETS)
def test_admin_only(url, admin_client, user_client, client):
    assert client.get(url).status_code == 401
    r = user_client.get(url)
    assert r.status_code == 403 and r.get_json()["error"] == "forbidden"
    assert admin_client.get(url).status_code == 200


def test_writes_need_csrf_and_admin(admin_client, user_client):
    assert admin_client.post("/api/admin/albums", json={"title": "X"}, csrf=False).status_code == 403
    assert user_client.post("/api/admin/albums", json={"title": "X"}).status_code == 403
    assert user_client.post("/api/admin/tracks/bulk", json={"ids": [1], "action": "delete"}).status_code == 403
    assert user_client.put("/api/admin/settings", json={}).status_code == 403


def test_dashboard(admin_client, app):
    seed_track(app, "A")
    seed_track(app, "B", status="draft")
    j = admin_client.get("/api/admin/dashboard").get_json()
    assert j["tracks"]["published"] == 1 and j["tracks"]["draft"] == 1
    assert j["disk"]["level"] in ("ok", "warn", "block") and "jobs" in j


# ------------------------------------------------------------------ tracks
def test_track_list_filters_and_detail(admin_client, app):
    a = seed_track(app, "Alpha Song", "Zed")
    b = seed_track(app, "Beta Draft", "Zed", status="draft")
    c = seed_track(app, "Gone", status="published", deleted=True)
    ids = lambda q: [t["id"] for t in admin_client.get("/api/admin/tracks" + q).get_json()["items"]]
    assert set(ids("")) == {a, b}
    assert ids("?status=draft") == [b]
    assert ids("?status=published") == [a]
    assert ids("?status=deleted") == [c]
    assert ids("?q=alpha") == [a]
    assert admin_client.get("/api/admin/tracks?status=bogus").status_code == 422
    d = admin_client.get(f"/api/admin/tracks/{a}").get_json()
    assert d["title"] == "Alpha Song" and "info" in d
    assert admin_client.get("/api/admin/tracks/9999").status_code == 404


def test_patch_publish_rights_gate_unpublish_delete_restore(admin_client, app, db):
    t = seed_track(app, "Old", "Someone", status="draft")
    r = admin_client.patch(f"/api/admin/tracks/{t}", json={"title": "New", "artist": "A; B", "album": "Alb", "genres": ["Rock"], "year": 2001})
    assert r.status_code == 200
    j = r.get_json()
    assert j["title"] == "New" and [a["name"] for a in j["artists"]] == ["A", "B"] and j["album"]["title"] == "Alb"
    assert admin_client.patch(f"/api/admin/tracks/{t}", json={"title": " "}).status_code == 422
    assert admin_client.patch(f"/api/admin/tracks/{t}", json={}).status_code == 422
    # rights gate
    r = admin_client.post(f"/api/admin/tracks/{t}/publish")
    assert r.status_code == 422 and r.get_json()["error"] == "rights_required"
    r = admin_client.post(f"/api/admin/tracks/{t}/publish", json={"rights": rights()})
    assert r.status_code == 200 and r.get_json()["status"] == "published"
    assert last_audit(db, "track.publish")["target"] == str(t)
    assert admin_client.post(f"/api/admin/tracks/{t}/unpublish").get_json()["status"] == "draft"
    assert admin_client.post(f"/api/admin/tracks/{t}/unpublish").status_code == 409
    assert admin_client.delete(f"/api/admin/tracks/{t}").status_code == 200
    assert admin_client.delete(f"/api/admin/tracks/{t}").status_code == 409
    assert admin_client.get("/api/admin/tracks?status=deleted").get_json()["total"] == 1
    assert admin_client.post(f"/api/admin/tracks/{t}/restore").get_json()["deleted_at"] is None
    assert admin_client.post(f"/api/admin/tracks/{t}/restore").status_code == 409
    for act in ("track.update", "track.unpublish", "track.delete", "track.restore"):
        assert last_audit(db, act)


def test_processing_track_cannot_publish_and_visibility(admin_client, user_client, app):
    t = seed_track(app, "Busy", status="processing")
    assert admin_client.post(f"/api/admin/tracks/{t}/publish", json={"rights": rights()}).status_code == 409
    p = seed_track(app, "Vis", status="draft")
    assert user_client.get(f"/api/tracks/{p}").status_code == 404
    admin_client.post(f"/api/admin/tracks/{p}/publish", json={"rights": rights()})
    assert user_client.get(f"/api/tracks/{p}").status_code == 200
    admin_client.post(f"/api/admin/tracks/{p}/unpublish")
    assert user_client.get(f"/api/tracks/{p}").status_code == 404


def test_bulk(admin_client, app):
    a, b = seed_track(app, "A", status="draft"), seed_track(app, "B", status="draft")
    admin_client.patch(f"/api/admin/tracks/{a}", json={"rights": rights()})
    r = admin_client.post("/api/admin/tracks/bulk", json={"ids": [a, b, 999], "action": "publish"}).get_json()
    assert r["ok"] == [a]
    assert {f["id"]: f["error"] for f in r["failed"]} == {b: "rights_required", 999: "not_found"}
    assert admin_client.post("/api/admin/tracks/bulk", json={"ids": [a, b], "action": "delete"}).get_json()["ok"] == [a, b]
    assert admin_client.post("/api/admin/tracks/bulk", json={"ids": [a], "action": "restore"}).get_json()["ok"] == [a]
    assert admin_client.post("/api/admin/tracks/bulk", json={"ids": [], "action": "delete"}).status_code == 422
    assert admin_client.post("/api/admin/tracks/bulk", json={"ids": [a], "action": "nuke"}).status_code == 422


def test_reconvert_off_by_default(admin_client, app):
    t = seed_track(app, "R0", status="published")
    r = admin_client.post(f"/api/admin/tracks/{t}/reconvert")
    assert r.status_code == 409 and r.get_json()["error"] == "conversion_off"


def test_reconvert_needs_original(admin_client, app, db):
    import core
    gs_ = app.extensions["gs"]
    core.set_setting(gs_.db, "process_audio", True)
    if not core.transcoding(gs_):
        pytest.skip("ffmpeg not available")
    t = seed_track(app, "R", status="published")
    assert admin_client.post(f"/api/admin/tracks/{t}/reconvert").status_code == 409
    db.x("INSERT INTO track_files(track_id,kind,path,mime,size,created_at,last_access) VALUES (?,?,?,?,?,?,?)",
         (t, "original", "library/x.mp3", "audio/mpeg", 1, 0, 0))
    r = admin_client.post(f"/api/admin/tracks/{t}/reconvert")
    assert r.status_code == 202
    assert db.one("SELECT kind,state FROM upload_jobs WHERE id=?", (r.get_json()["job_id"],))["kind"] == "reconvert"


def _png():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (40, 20), (200, 30, 30)).save(b, "PNG")
    return b.getvalue()


def test_cover_and_artist_image(admin_client, user_client, app, db):
    t = seed_track(app, "C", "Cov Artist", "Cov Album")
    r = admin_client.post(f"/api/admin/tracks/{t}/cover", data={"file": (io.BytesIO(_png()), "c.png")})
    assert r.status_code == 201
    cid = r.get_json()["cover_id"]
    assert user_client.get(f"/api/covers/{cid}?size=96").status_code in (200, 404)  # served by library blueprint
    assert db.one("SELECT cover_id FROM tracks WHERE id=?", (t,))["cover_id"] == cid
    r2 = admin_client.post(f"/api/admin/tracks/{t}/cover", data={"file": (io.BytesIO(_png()), "c.png")})
    assert db.one("SELECT 1 FROM images WHERE id=?", (cid,)) is None   # replaced image is dropped
    aid = db.one("SELECT artist_id a FROM tracks WHERE id=?", (t,))["a"]
    assert admin_client.post(f"/api/admin/artists/{aid}/image", data={"file": (io.BytesIO(_png()), "a.png")}).status_code == 201
    alid = db.one("SELECT album_id a FROM tracks WHERE id=?", (t,))["a"]
    assert admin_client.post(f"/api/admin/albums/{alid}/cover", data={"file": (io.BytesIO(_png()), "a.png")}).status_code == 201
    bad = admin_client.post(f"/api/admin/tracks/{t}/cover", data={"file": (io.BytesIO(b"not an image"), "c.png")})
    assert bad.status_code == 415
    assert admin_client.post(f"/api/admin/tracks/{t}/cover").status_code == 400


# ------------------------------------------------------------------ albums / artists
def test_album_crud_merge(admin_client, app, db):
    r = admin_client.post("/api/admin/albums", json={"title": "Fresh", "album_artist": "Band", "year": 2000})
    assert r.status_code == 201
    al = r.get_json()
    assert al["album_artist"]["name"] == "Band" and al["year"] == 2000
    assert admin_client.post("/api/admin/albums", json={"title": "fresh", "album_artist": "band"}).status_code == 409
    assert admin_client.post("/api/admin/albums", json={}).status_code == 422
    t = seed_track(app, "T1", "Band", "Other", status="published")
    other = db.one("SELECT album_id a FROM tracks WHERE id=?", (t,))["a"]
    assert admin_client.patch(f"/api/admin/albums/{al['id']}", json={"title": "Renamed", "year": 2010}).get_json()["title"] == "Renamed"
    assert admin_client.patch(f"/api/admin/albums/{al['id']}", json={"title": "Other", "album_artist": ""}).status_code == 200
    r = admin_client.post(f"/api/admin/albums/{other}/merge", json={"into_id": al["id"]})
    assert r.status_code == 200 and r.get_json()["track_count"] == 1
    assert db.one("SELECT album_id a FROM tracks WHERE id=?", (t,))["a"] == al["id"]
    assert admin_client.post(f"/api/admin/albums/{al['id']}/merge", json={"into_id": al["id"]}).status_code == 422
    assert admin_client.delete(f"/api/admin/albums/{al['id']}").status_code == 409
    assert admin_client.delete(f"/api/admin/albums/{al['id']}?force=1").status_code == 200
    assert db.one("SELECT album_id a FROM tracks WHERE id=?", (t,))["a"] is None
    assert admin_client.get(f"/api/admin/albums/{al['id']}").status_code == 404


def test_artist_crud_and_merge(admin_client, app, db):
    t1 = seed_track(app, "S1", "Beatles", "Abbey")
    t2 = seed_track(app, "S2", ["The Beatles", "Guest"], "Abbey")
    by_name = lambda n: db.one("SELECT id FROM artists WHERE name=?", (n,))["id"]
    a, b = by_name("Beatles"), by_name("The Beatles")
    assert admin_client.post("/api/admin/artists", json={"name": "beatles"}).status_code == 409
    assert admin_client.patch(f"/api/admin/artists/{a}", json={"name": "the BEATLES"}).status_code == 409
    r = admin_client.patch(f"/api/admin/artists/{a}", json={"bio": "Fab four"})
    assert r.get_json()["bio"] == "Fab four"
    r = admin_client.post(f"/api/admin/artists/{a}/merge", json={"into_id": b})
    assert r.status_code == 200 and r.get_json()["track_count"] == 2
    assert db.one("SELECT 1 FROM artists WHERE id=?", (a,)) is None
    assert db.one("SELECT artist_id x FROM tracks WHERE id=?", (t1,))["x"] == b
    assert [x["name"] for x in admin_client.get(f"/api/admin/tracks/{t2}").get_json()["artists"]] == ["The Beatles", "Guest"]
    assert admin_client.post(f"/api/admin/artists/{b}/merge", json={"into_id": 9999}).status_code == 404
    assert admin_client.delete(f"/api/admin/artists/{b}").status_code == 409
    new = admin_client.post("/api/admin/artists", json={"name": "Solo"}).get_json()
    assert admin_client.delete(f"/api/admin/artists/{new['id']}").status_code == 200
    assert last_audit(db, "artist.merge")


# ------------------------------------------------------------------ chunked uploads
@needs_ffmpeg
def test_chunked_upload_resume_complete_and_ingest(admin_client, app, tmp_path, db):
    audio = make_audio(tmp_path / "tone.mp3", 2.0)
    data = audio.read_bytes()
    r = admin_client.post("/api/admin/uploads", json={"filename": "tone.mp3", "size": len(data)})
    assert r.status_code == 201
    up, cs = r.get_json()["upload_id"], r.get_json()["chunk_size"]
    assert cs > 0
    half = len(data) // 2
    assert admin_client.put(f"/api/admin/uploads/{up}?offset=0", data=data[:half]).get_json()["received"] == half
    # wrong offset reports where to resume
    bad = admin_client.put(f"/api/admin/uploads/{up}?offset=5", data=b"zz")
    assert bad.status_code == 409 and bad.get_json()["received"] == half
    assert admin_client.get(f"/api/admin/uploads/{up}").get_json()["received"] == half
    assert admin_client.post(f"/api/admin/uploads/{up}/complete", json={}).status_code == 409
    assert admin_client.put(f"/api/admin/uploads/{up}?offset={half}", data=data[half:]).get_json()["received"] == len(data)
    r = admin_client.post(f"/api/admin/uploads/{up}/complete", json={"title": "Uploaded", "artist": "Up Artist", "rights": rights()})
    assert r.status_code == 201, r.get_data(as_text=True)
    j = r.get_json()
    assert app.extensions["gs"].jobs.run_all() >= 1
    job = admin_client.get(f"/api/jobs/{j['job_id']}").get_json()
    assert job["state"] == "done", job
    t = admin_client.get(f"/api/admin/tracks/{j['track_id']}").get_json()
    assert t["title"] == "Uploaded" and t["artist"]["name"] == "Up Artist" and t["status"] == "draft"
    assert admin_client.get(f"/api/admin/uploads/{up}").status_code == 404
    assert admin_client.post(f"/api/admin/tracks/{t['id']}/publish").get_json()["status"] == "published"
    # same file again -> duplicate
    r = admin_client.post("/api/admin/uploads", json={"filename": "tone.mp3", "size": len(data)}).get_json()
    admin_client.put(f"/api/admin/uploads/{r['upload_id']}?offset=0", data=data)
    dup = admin_client.post(f"/api/admin/uploads/{r['upload_id']}/complete", json={})
    assert dup.status_code == 409 and dup.get_json()["error"] == "duplicate"


@needs_ffmpeg
def test_upload_rejects_non_audio_and_bad_requests(admin_client, app, tmp_path):
    assert admin_client.post("/api/admin/uploads", json={"filename": "evil.exe", "size": 10}).status_code == 415
    assert admin_client.post("/api/admin/uploads", json={"filename": "a.mp3", "size": 0}).status_code == 422
    assert admin_client.post("/api/admin/uploads", json={"filename": "", "size": 5}).status_code == 422
    junk = b"this is not audio at all" * 50
    r = admin_client.post("/api/admin/uploads", json={"filename": "fake.mp3", "size": len(junk)}).get_json()
    assert admin_client.put(f"/api/admin/uploads/{r['upload_id']}?offset=0", data=b"").status_code == 400
    assert admin_client.put(f"/api/admin/uploads/{r['upload_id']}?offset=0", data=junk + b"x").status_code == 413
    admin_client.put(f"/api/admin/uploads/{r['upload_id']}?offset=0", data=junk)
    c = admin_client.post(f"/api/admin/uploads/{r['upload_id']}/complete", json={})
    assert c.status_code == 415
    assert list((app.extensions["gs"].cfg.data / "uploads").iterdir()) == []   # nothing left behind


def test_upload_limits_and_isolation(make_app, monkeypatch):
    app = make_app(MAX_UPLOAD_MB=1)
    add_user(app, "ad@example.com", role="admin")
    add_user(app, "ad2@example.com", role="admin")
    c1, c2 = app.test_client(), app.test_client()
    login(c1, "ad@example.com")
    login(c2, "ad2@example.com")
    assert c1.post("/api/admin/uploads", json={"filename": "big.mp3", "size": 2 * 1024 * 1024}).status_code == 413
    up = c1.post("/api/admin/uploads", json={"filename": "ok.mp3", "size": 100}).get_json()["upload_id"]
    assert c2.get(f"/api/admin/uploads/{up}").status_code == 404           # other admins cannot touch it
    assert c2.put(f"/api/admin/uploads/{up}?offset=0", data=b"x").status_code == 404
    assert c1.delete(f"/api/admin/uploads/{up}").status_code == 200
    assert c1.get(f"/api/admin/uploads/{up}").status_code == 404
    monkeypatch.setattr(core, "disk_usage", lambda p: type("U", (), {"used": 96, "total": 100, "free": 4})())
    r = c1.post("/api/admin/uploads", json={"filename": "ok.mp3", "size": 100})
    assert r.status_code == 507 and r.get_json()["error"] == "disk_full"


# ------------------------------------------------------------------ jobs
def test_jobs_retry_cancel(admin_client, app, db, tmp_path):
    gs = app.extensions["gs"]
    t = seed_track(app, "J", status="processing")
    src = tmp_path / "x.mp3"
    src.write_bytes(b"x")
    jid = gs.jobs.enqueue("ingest", {"src": str(src), "filename": "x.mp3", "external": True}, user_id=1, track_id=t)
    assert admin_client.post(f"/api/admin/jobs/{jid}/retry").status_code == 409     # still queued
    r = admin_client.post(f"/api/admin/jobs/{jid}/cancel")
    assert r.status_code == 200 and r.get_json()["state"] == "cancelled"
    assert db.one("SELECT status FROM tracks WHERE id=?", (t,))["status"] == "failed"
    assert admin_client.post(f"/api/admin/jobs/{jid}/cancel").status_code == 409
    r = admin_client.post(f"/api/admin/jobs/{jid}/retry")           # src still exists (external-ish)
    assert r.status_code == 200 and r.get_json()["state"] == "queued"
    assert db.one("SELECT status FROM tracks WHERE id=?", (t,))["status"] == "processing"
    # failed job whose file vanished cannot be retried
    db.x("UPDATE upload_jobs SET state='failed' WHERE id=?", (jid,))
    src.unlink()
    assert admin_client.post(f"/api/admin/jobs/{jid}/retry").get_json()["error"] == "source_missing"
    assert admin_client.get("/api/admin/jobs?state=failed").get_json()["total"] == 1
    assert admin_client.post("/api/admin/jobs/9999/retry").status_code == 404


# ------------------------------------------------------------------ users / invites / tokens
def test_users_patch_guards(admin_client, admin_id, user_id, app, db):
    lst = admin_client.get("/api/admin/users").get_json()
    assert lst["total"] == 2 and "password_hash" not in lst["items"][0]
    assert admin_client.get("/api/admin/users?q=user@").get_json()["total"] == 1
    assert admin_client.patch(f"/api/admin/users/{admin_id}", json={"role": "user"}).status_code == 409
    assert admin_client.patch(f"/api/admin/users/{admin_id}", json={"disabled": True}).status_code == 409
    assert admin_client.patch(f"/api/admin/users/{user_id}", json={"role": "root"}).status_code == 422
    uc = app.test_client()
    login(uc, "user@example.com")
    assert uc.get("/api/me").status_code == 200
    r = admin_client.patch(f"/api/admin/users/{user_id}", json={"disabled": True, "display_name": "Renamed"})
    assert r.status_code == 200 and r.get_json()["disabled"] is True
    assert uc.get("/api/me").status_code == 401                          # sessions revoked
    login(app.test_client(), "user@example.com", expect=401)
    r = admin_client.patch(f"/api/admin/users/{user_id}", json={"role": "admin", "disabled": False})
    assert r.get_json()["role"] == "admin"
    assert admin_client.patch("/api/admin/users/9999", json={"role": "user"}).status_code == 404
    assert last_audit(db, "user.update")


def test_last_admin_protected(admin_client, admin_id, user_id, app):
    admin_client.patch(f"/api/admin/users/{user_id}", json={"role": "admin"})
    c2 = app.test_client()
    login(c2, "user@example.com")
    assert c2.patch(f"/api/admin/users/{admin_id}", json={"role": "user"}).status_code == 200
    assert c2.patch(f"/api/admin/users/{user_id}", json={"role": "user"}).status_code == 409


def test_reset_link_works(admin_client, user_id, app):
    r = admin_client.post(f"/api/admin/users/{user_id}/reset-link")
    assert r.status_code == 201
    token = r.get_json()["link"].split("token=")[1]
    c = app.test_client()
    assert c.post("/api/auth/reset/confirm", json={"token": token, "password": "brand new passphrase"}).status_code == 200
    login(c, "user@example.com", "brand new passphrase")


def test_invites_hashed_shown_once_and_usable(admin_client, db, make_app):
    r = admin_client.post("/api/admin/invites", json={"email": "new@example.com", "max_uses": 1})
    assert r.status_code == 201
    j = r.get_json()
    code = j["code"]
    row = db.one("SELECT * FROM invites WHERE id=?", (j["id"],))
    assert row["code_hash"] == core.sha256_hex(code) and code not in str(dict(row))
    assert "code" not in admin_client.get("/api/admin/invites").get_json()["items"][0]
    reg = admin_client.application.test_client()
    r = reg.post("/api/auth/register", json={"email": "new@example.com", "password": "a long enough pass", "display_name": "N", "invite": code}, headers=H)
    assert r.status_code in (200, 201), r.get_data(as_text=True)
    assert admin_client.post("/api/admin/invites", json={"max_uses": 0}).status_code == 422
    assert admin_client.post("/api/admin/invites", json={"email": "bad"}).status_code == 422
    assert admin_client.delete(f"/api/admin/invites/{j['id']}").status_code == 200
    assert admin_client.delete(f"/api/admin/invites/{j['id']}").status_code == 404


def test_tokens_hashed_shown_once_revocable(admin_client, db):
    r = admin_client.post("/api/admin/tokens", json={"name": "agent", "scopes": ["tracks:read"], "rate_limit": 30, "expires_in_days": 30})
    assert r.status_code == 201
    j = r.get_json()
    raw = j["token"]
    assert raw.startswith("gsk_") and j["prefix"] == raw[:8]
    row = db.one("SELECT * FROM api_tokens WHERE id=?", (j["id"],))
    assert row["token_hash"] == core.sha256_hex(raw) and raw not in str(dict(row))
    listing = admin_client.get("/api/admin/tokens").get_json()["items"]
    assert listing[0]["id"] == j["id"] and "token" not in listing[0] and "token_hash" not in listing[0]
    assert admin_client.post("/api/admin/tokens", json={"name": "x", "scopes": ["root"]}).status_code == 422
    assert admin_client.post("/api/admin/tokens", json={"scopes": ["tracks:read"]}).status_code == 422
    assert admin_client.delete(f"/api/admin/tokens/{j['id']}").status_code == 200
    assert db.one("SELECT revoked FROM api_tokens WHERE id=?", (j["id"],))["revoked"] == 1
    assert admin_client.delete("/api/admin/tokens/9999").status_code == 404
    assert last_audit(db, "token.create") and last_audit(db, "token.revoke")
    assert raw not in str([dict(r) for r in db.q("SELECT detail FROM audit_log")])   # secrets never audited


# ------------------------------------------------------------------ settings / audit / activity / stats
def test_settings_validation_and_audit(admin_client, db):
    s = admin_client.get("/api/admin/settings").get_json()
    assert s["keep_original"] is True and s["registration_effective"] == "invite"
    r = admin_client.put("/api/admin/settings", json={"registration": "open", "aac_bitrate_k": 192, "make_opus": True})
    assert r.status_code == 200 and r.get_json()["registration_effective"] == "open"
    assert core.get_setting(db, "aac_bitrate_k") == 192
    for bad in ({"aac_bitrate_k": "high"}, {"aac_bitrate_k": 9999}, {"registration": "wild"}, {"keep_original": "yes"}, {"nope": 1}):
        assert admin_client.put("/api/admin/settings", json=bad).status_code == 422
    assert last_audit(db, "settings.update")


def test_audit_list_filters(admin_client, admin_id, db):
    admin_client.post("/api/admin/albums", json={"title": "A1"})
    admin_client.post("/api/admin/artists", json={"name": "Ar1"})
    j = admin_client.get("/api/admin/audit").get_json()
    assert j["total"] >= 2 and j["items"][0]["actor"]["email"] == "admin@example.com"
    assert [i["action"] for i in admin_client.get("/api/admin/audit?action=album.create").get_json()["items"]] == ["album.create"]
    assert admin_client.get("/api/admin/audit?action=album").get_json()["total"] == 1   # group prefix
    assert admin_client.get("/api/admin/audit?action=albu").get_json()["total"] == 0
    assert admin_client.get(f"/api/admin/audit?actor={admin_id}&limit=1").get_json()["items"].__len__() == 1
    assert admin_client.get("/api/admin/audit?actor=nobody@x.org").get_json()["total"] == 0
    assert admin_client.get("/api/admin/audit?actor=admin@").get_json()["total"] >= 2


def test_activity_and_stats(admin_client, user_client, user_id, app, db):
    t = seed_track(app, "Played", "Pa", genres=["Rock"])
    assert user_client.post("/api/history", json={"track_id": t, "ms_played": 1500, "completed": True}).status_code == 201
    j = admin_client.get(f"/api/admin/activity?user_id={user_id}&type=play").get_json()
    assert j["total"] == 1 and j["items"][0]["user"]["email"] == "user@example.com" and j["items"][0]["detail"]["track_id"] == t
    assert admin_client.get("/api/admin/activity?user_id=99999").get_json()["total"] == 0
    s = admin_client.get("/api/admin/stats?range=week").get_json()
    assert s["plays"] == 1 and s["total_ms"] == 1500 and s["top_tracks"][0]["id"] == t and s["top_genres"][0]["name"] == "Rock"
    assert s["top_users"][0]["id"] == user_id and s["by_day"]
    assert admin_client.get("/api/admin/stats?range=bogus").status_code == 422


def test_sql_injection_params_are_safe(admin_client, app):
    seed_track(app, "Normal")
    for url in ("/api/admin/tracks?q=%22%27%3B--", "/api/admin/albums?q=%25%27%3B--", "/api/admin/audit?action=%27%20OR%201%3D1--",
                "/api/admin/artists?q=%5C", "/api/admin/activity?type=x%27%29--", "/api/admin/users?q=%25"):
        assert admin_client.get(url).status_code == 200


# ------------------------------------------------------------------ folder import
def test_import_folder_requires_allowlist(admin_client, tmp_path):
    r = admin_client.post("/api/admin/import-folder", json={"path": str(tmp_path)})
    assert r.status_code == 403 and r.get_json()["error"] == "import_disabled"
    assert admin_client.post("/api/admin/import-folder", json={}).status_code == 422


@needs_ffmpeg
def test_import_folder_copies_and_leaves_source(make_app, tmp_path):
    src = tmp_path / "music"
    (src / "sub").mkdir(parents=True)
    make_audio(src / "one.mp3", 1.5, freq=330)
    make_audio(src / "sub" / "two.mp3", 1.5, freq=550)
    (src / "notes.txt").write_text("hi")
    before = {p.name: p.stat().st_size for p in src.rglob("*.mp3")}
    app = make_app(IMPORT_ALLOWLIST=str(src))
    add_user(app, "ad@example.com", role="admin")
    c = app.test_client()
    login(c, "ad@example.com")
    assert c.post("/api/admin/import-folder", json={"path": str(tmp_path)}).status_code == 403   # outside allowlist
    assert c.post("/api/admin/import-folder", json={"path": str(src / ".." / "music" / ".." )}).status_code == 403
    r = c.post("/api/admin/import-folder", json={"path": str(src), "rights": {"basis": "own", "confirmed": True}})
    assert r.status_code == 202 and r.get_json()["queued"] == 2
    app.extensions["gs"].jobs.run_all()
    assert c.get("/api/admin/tracks?status=draft").get_json()["total"] == 2
    assert {p.name: p.stat().st_size for p in src.rglob("*.mp3")} == before    # source untouched
    again = c.post("/api/admin/import-folder", json={"path": str(src)}).get_json()
    assert again["queued"] == 0 and again["skipped_duplicates"] == 2
    assert last_audit(app.extensions["gs"].db, "library.import_folder")


# ------------------------------------------------------------------ submissions review
def seed_submission(app, status="pending", rights_confirmed=True, user_email="user@example.com"):
    d = app.extensions["gs"].db
    uid = d.one("SELECT id FROM users WHERE email=?", (user_email,))["id"]
    t = seed_track(app, "Contrib", "Someone", status="draft", owner_id=uid)
    if rights_confirmed is not None:
        d.x("INSERT INTO track_rights(track_id,basis,confirmed,licence,statement) VALUES (?,?,?,?,?)", (t, "own", 1 if rights_confirmed else 0, "Own work", "mine"))
    cur = d.x("INSERT INTO submissions(track_id,user_id,status,created_at) VALUES (?,?,?,?)", (t, uid, status, core.now()))
    return cur.lastrowid, t


def test_submission_review_flow(admin_client, user_client, user_id, app, db):
    sid, t = seed_submission(app)
    lst = admin_client.get("/api/admin/submissions?status=pending").get_json()
    assert lst["total"] == 1 and lst["items"][0]["user"]["email"] == "user@example.com"
    assert admin_client.get("/api/admin/submissions?status=bogus").status_code == 422
    assert admin_client.get(f"/api/admin/submissions/{sid}").get_json()["rights"]["confirmed"] is True
    r = admin_client.patch(f"/api/admin/submissions/{sid}", json={"title": "Fixed Title", "album": "Contrib Album"})
    assert r.status_code == 200 and r.get_json()["track"]["title"] == "Fixed Title"
    assert user_client.get(f"/api/tracks/{t}").status_code == 404
    r = admin_client.post(f"/api/admin/submissions/{sid}/approve", json={"note": "thanks"})
    assert r.status_code == 200 and r.get_json()["status"] == "approved"
    assert user_client.get(f"/api/tracks/{t}").status_code == 200                 # public to everyone
    mine = user_client.get("/api/contribute/mine").get_json()
    assert mine[0]["status"] == "approved" and mine[0]["title"] == "Fixed Title" and mine[0]["note"] == "thanks"
    assert admin_client.post(f"/api/admin/submissions/{sid}/approve").status_code == 409
    assert admin_client.patch(f"/api/admin/submissions/{sid}", json={"title": "x"}).status_code == 409
    assert last_audit(db, "submission.approve")


def test_approve_requires_rights_and_reject(admin_client, user_client, user_id, app, db):
    sid, t = seed_submission(app, rights_confirmed=False)
    r = admin_client.post(f"/api/admin/submissions/{sid}/approve")
    assert r.status_code == 422 and r.get_json()["error"] == "rights_required"
    assert db.one("SELECT status FROM submissions WHERE id=?", (sid,))["status"] == "pending"
    r = admin_client.post(f"/api/admin/submissions/{sid}/reject", json={"note": "Not clearly yours"})
    assert r.status_code == 200 and r.get_json()["status"] == "rejected"
    assert user_client.get("/api/contribute/mine").get_json()[0]["note"] == "Not clearly yours"
    assert admin_client.post(f"/api/admin/submissions/{sid}/reject").status_code == 409
    assert db.one("SELECT status FROM tracks WHERE id=?", (t,))["status"] == "draft"
    assert last_audit(db, "submission.reject")
    sid2, _ = seed_submission(app, rights_confirmed=False)
    r = admin_client.post(f"/api/admin/submissions/{sid2}/approve", json={"rights": rights()})
    assert r.status_code == 200 and r.get_json()["track"]["status"] == "published"
