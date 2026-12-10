"""Contribution flow: upload, validation, rights attestation, job polling, review by admins."""
import io
import json
import shutil
from pathlib import Path

import pytest

from conftest import add_user, find_ffmpeg, login, make_audio, seed_track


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
RIGHTS = {"basis": "own", "confirmed": True, "licence": "Own work", "statement": "I made this."}


def form(audio_bytes, name="song.mp3", meta=None, **extra):
    data = {"file": (io.BytesIO(audio_bytes), name), "metadata": json.dumps(meta if meta is not None else {"title": "Mine", "artist": "Me", "rights": RIGHTS})}
    data.update(extra)
    return data


@pytest.fixture()
def audio_bytes(tmp_path):
    return make_audio(tmp_path / "c.mp3", 1.5, freq=700).read_bytes()


def test_requires_login(client):
    assert client.post("/api/contribute", data={}).status_code == 401
    assert client.get("/api/contribute/mine").status_code == 401
    assert client.get("/api/jobs/1").status_code == 401


def test_csrf(user_client, audio_bytes):
    assert user_client.post("/api/contribute", data=form(audio_bytes), csrf=False).status_code == 403


@needs_ffmpeg
def test_contribute_end_to_end(admin_client, user_client, user_id, app, audio_bytes):
    r = user_client.post("/api/contribute", data=form(audio_bytes), content_type="multipart/form-data")
    assert r.status_code == 201, r.get_data(as_text=True)
    j = r.get_json()
    mine = user_client.get("/api/contribute/mine").get_json()
    assert [m["status"] for m in mine] == ["processing"] and mine[0]["id"] == j["submission_id"] and mine[0]["title"] == "Mine"
    assert user_client.get(f"/api/jobs/{j['job_id']}").get_json()["state"] == "queued"
    app.extensions["gs"].jobs.run_all()
    job = user_client.get(f"/api/jobs/{j['job_id']}").get_json()
    assert job["state"] == "done" and job["submission"]["status"] == "pending"
    mine = user_client.get("/api/contribute/mine").get_json()
    assert mine[0]["status"] == "pending" and mine[0]["artist"] == "Me"
    # not public until approved
    tid = job["track_id"]
    assert user_client.get(f"/api/tracks/{tid}").status_code == 404
    pending = admin_client.get("/api/admin/submissions?status=pending").get_json()
    assert pending["total"] == 1 and pending["items"][0]["rights"]["confirmed"] is True
    r = admin_client.post(f"/api/admin/submissions/{j['submission_id']}/approve")
    assert r.status_code == 200
    assert user_client.get(f"/api/tracks/{tid}").status_code == 200
    assert user_client.get("/api/contribute/mine").get_json()[0]["status"] == "approved"
    act = user_client.get("/api/activity?type=contribute").get_json()
    assert (act["items"] if isinstance(act, dict) else act)


@needs_ffmpeg
def test_rights_attestation_required(user_client, audio_bytes):
    for meta in ({"title": "x"}, {"title": "x", "rights": {"basis": "own", "confirmed": False}},
                 {"title": "x", "rights": {"confirmed": True}}):
        r = user_client.post("/api/contribute", data=form(audio_bytes, meta=meta))
        assert r.status_code == 422 and r.get_json()["error"] == "rights_required", meta
    r = user_client.post("/api/contribute", data=form(audio_bytes, meta={"title": "x", "rights": {"basis": "stolen", "confirmed": True}}))
    assert r.status_code == 422
    assert user_client.get("/api/contribute/mine").get_json() == []


@needs_ffmpeg
def test_flat_form_fields_accepted(user_client, audio_bytes):
    data = {"file": (io.BytesIO(audio_bytes), "a.mp3"), "title": "Flat", "artist": "F", "basis": "own", "rights_confirmed": "true", "licence": "Own work"}
    assert user_client.post("/api/contribute", data=data).status_code == 201


@needs_ffmpeg
def test_rejects_non_audio_and_bad_ext(user_client, app):
    r = user_client.post("/api/contribute", data=form(b"MZ\x90\x00 definitely not audio" * 20, "song.mp3"))
    assert r.status_code == 415 and r.get_json()["error"] in ("invalid_audio", "unsupported_type")
    r = user_client.post("/api/contribute", data=form(b"abc", "song.exe"))
    assert r.status_code == 415
    r = user_client.post("/api/contribute", data={"metadata": json.dumps({"rights": RIGHTS})})
    assert r.status_code == 400 and r.get_json()["error"] == "no_file"
    assert list((app.extensions["gs"].cfg.data / "tmp").glob("up_*")) == []        # no leftovers
    assert user_client.get("/api/contribute/mine").get_json() == []


@needs_ffmpeg
def test_duplicate_rejected(user_client, audio_bytes):
    assert user_client.post("/api/contribute", data=form(audio_bytes)).status_code == 201
    r = user_client.post("/api/contribute", data=form(audio_bytes))
    assert r.status_code == 409 and r.get_json()["error"] == "duplicate"


@needs_ffmpeg
def test_too_large(make_app, audio_bytes):
    app = make_app(MAX_UPLOAD_MB=0)   # 0 MB -> everything is oversized
    add_user(app, "u@example.com")
    c = app.test_client()
    login(c, "u@example.com")
    r = c.post("/api/contribute", data=form(audio_bytes))
    assert r.status_code in (400, 413)


def test_disk_guard(user_client, audio_bytes, monkeypatch):
    import core
    monkeypatch.setattr(core, "disk_usage", lambda p: type("U", (), {"used": 99, "total": 100, "free": 1})())
    r = user_client.post("/api/contribute", data=form(audio_bytes))
    assert r.status_code == 507


def test_contributions_can_be_disabled(admin_client, user_client, audio_bytes):
    admin_client.put("/api/admin/settings", json={"allow_contribute": False})
    r = user_client.post("/api/contribute", data=form(audio_bytes))
    assert r.status_code == 403 and r.get_json()["error"] == "contributions_closed"


@needs_ffmpeg
def test_failed_processing_surfaces_to_contributor(user_client, user_id, app, db, tmp_path, audio_bytes):
    r = user_client.post("/api/contribute", data=form(audio_bytes)).get_json()
    # corrupt the staged file so the worker fails
    p = json.loads(db.one("SELECT payload FROM upload_jobs WHERE id=?", (r["job_id"],))["payload"])["src"]
    Path(p).write_bytes(b"garbage" * 100)
    app.extensions["gs"].jobs.run_all()
    job = user_client.get(f"/api/jobs/{r['job_id']}").get_json()
    assert job["state"] == "failed" and job["error"]
    m = user_client.get("/api/contribute/mine").get_json()[0]
    assert m["status"] == "failed" and m["note"]


@needs_ffmpeg
def test_job_visibility(user_client, other_client, admin_client, audio_bytes):
    r = user_client.post("/api/contribute", data=form(audio_bytes)).get_json()
    assert other_client.get(f"/api/jobs/{r['job_id']}").status_code == 404
    assert admin_client.get(f"/api/jobs/{r['job_id']}").status_code == 200
    assert other_client.get("/api/contribute/mine").get_json() == []
    assert user_client.get("/api/jobs/99999").status_code == 404


def test_non_admin_cannot_review(user_client, user_id, app):
    t = seed_track(app, "x", status="draft", owner_id=user_id)
    d = app.extensions["gs"].db
    import core
    sid = d.x("INSERT INTO submissions(track_id,user_id,status,created_at) VALUES (?,?,?,?)", (t, user_id, "pending", core.now())).lastrowid
    for method, url in (("get", "/api/admin/submissions"), ("post", f"/api/admin/submissions/{sid}/approve"),
                        ("post", f"/api/admin/submissions/{sid}/reject"), ("patch", f"/api/admin/submissions/{sid}")):
        assert getattr(user_client, method)(url).status_code == 403
