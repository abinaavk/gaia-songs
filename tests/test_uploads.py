"""Chunked uploads for every signed-in user (/api/uploads*), chunk streaming, and the memory guards
(transcode lock map, reduced JPEG decode)."""
import io
import shutil
import threading
from pathlib import Path

import pytest

import workers
from conftest import find_ffmpeg, make_audio

needs_ffmpeg = pytest.mark.skipif(find_ffmpeg() is None, reason="ffmpeg not available")
RIGHTS = {"basis": "own", "confirmed": True, "licence": "Own work"}


@pytest.fixture(autouse=True)
def ffenv(monkeypatch):
    ff = find_ffmpeg()
    if ff:
        monkeypatch.setenv("GSONGS_FFMPEG", ff)
        probe = Path(ff).with_name("ffprobe")
        probe = str(probe) if probe.exists() else shutil.which("ffprobe")
        if probe:
            monkeypatch.setenv("GSONGS_FFPROBE", probe)


@pytest.fixture()
def audio(tmp_path):
    return make_audio(tmp_path / "u.mp3", 1.5, freq=520).read_bytes()


def send(c, data, name="song.mp3", chunk=4096, prefix="/api/uploads"):
    r = c.post(prefix, json={"filename": name, "size": len(data)})
    assert r.status_code == 201, r.get_data(as_text=True)
    up = r.get_json()["upload_id"]
    off = 0
    while off < len(data):
        part = data[off:off + chunk]
        j = c.put(f"{prefix}/{up}?offset={off}", data=part)
        assert j.status_code == 200, j.get_data(as_text=True)
        off = j.get_json()["received"]
    return up


def test_requires_login(client):
    assert client.get("/api/uploads/limits").status_code == 401
    assert client.post("/api/uploads", json={"filename": "a.mp3", "size": 5}).status_code == 401


def test_limits(user_client):
    j = user_client.get("/api/uploads/limits").get_json()
    assert j["max_upload_mb"] > 0 and j["chunk_size"] > 0 and ".mp3" in j["extensions"] and ".exe" not in j["extensions"]
    assert j["contributions"] is True


@needs_ffmpeg
def test_contributor_chunked_end_to_end(app, user_client, admin_client, audio):
    up = send(user_client, audio)
    assert user_client.get(f"/api/uploads/{up}").get_json()["received"] == len(audio)
    r = user_client.post(f"/api/contribute/uploads/{up}/complete", json={"title": "Chunky", "artist": "Me", "rights": RIGHTS})
    assert r.status_code == 201, r.get_data(as_text=True)
    j = r.get_json()
    assert user_client.get(f"/api/uploads/{up}").status_code == 404              # consumed
    app.extensions["gs"].jobs.run_all()
    job = user_client.get(f"/api/jobs/{j['job_id']}").get_json()
    assert job["state"] == "done" and job["submission"]["status"] == "pending"
    pending = admin_client.get("/api/admin/submissions?status=pending").get_json()
    assert pending["total"] == 1 and pending["items"][0]["track"]["title"] == "Chunky"
    assert user_client.get(f"/api/tracks/{job['track_id']}").status_code == 404   # still under review
    assert list((app.extensions["gs"].cfg.data / "uploads").iterdir()) == []


@needs_ffmpeg
def test_contributor_complete_checks(app, user_client, audio):
    up = send(user_client, audio[: len(audio) // 2] + b"", chunk=1 << 20)
    # declared size is the half; make a second upload that is NOT complete
    r = user_client.post("/api/uploads", json={"filename": "b.mp3", "size": len(audio)}).get_json()
    inc = user_client.post(f"/api/contribute/uploads/{r['upload_id']}/complete", json={"title": "x", "rights": RIGHTS})
    assert inc.status_code == 409 and inc.get_json()["error"] == "incomplete"
    no_rights = user_client.post(f"/api/contribute/uploads/{up}/complete", json={"title": "x"})
    assert no_rights.status_code == 422 and no_rights.get_json()["error"] == "rights_required"
    assert user_client.get(f"/api/uploads/{up}").status_code == 200              # a refused complete keeps the upload


def test_uploads_are_private(user_client, other_client):
    up = user_client.post("/api/uploads", json={"filename": "a.mp3", "size": 10}).get_json()["upload_id"]
    assert other_client.get(f"/api/uploads/{up}").status_code == 404
    assert other_client.put(f"/api/uploads/{up}?offset=0", data=b"x").status_code == 404
    assert other_client.post(f"/api/contribute/uploads/{up}/complete", json={"rights": RIGHTS}).status_code == 404
    assert user_client.delete(f"/api/uploads/{up}").status_code == 200


def test_validation_and_caps(app, user_client, admin_client, monkeypatch):
    assert user_client.post("/api/uploads", json={"filename": "evil.exe", "size": 10}).status_code == 415
    assert user_client.post("/api/uploads", json={"filename": "a.mp3", "size": 0}).status_code == 422
    monkeypatch.setattr("routes.uploads.MAX_OPEN_USER", 2)
    for _ in range(2):
        assert user_client.post("/api/uploads", json={"filename": "a.mp3", "size": 10}).status_code == 201
    r = user_client.post("/api/uploads", json={"filename": "a.mp3", "size": 10})
    assert r.status_code == 429 and r.get_json()["error"] == "too_many_uploads"
    assert admin_client.post("/api/uploads", json={"filename": "a.mp3", "size": 10}).status_code == 201  # admins not capped
    admin_client.put("/api/admin/settings", json={"allow_contribute": False})
    r = user_client.post("/api/uploads", json={"filename": "b.mp3", "size": 10})
    assert r.status_code == 403 and r.get_json()["error"] == "contributions_closed"


def test_chunk_streaming_limits(app, user_client, monkeypatch):
    data = b"0123456789" * 100
    up = user_client.post("/api/uploads", json={"filename": "a.mp3", "size": len(data)}).get_json()["upload_id"]
    assert user_client.put(f"/api/uploads/{up}?offset=0", data=data[:300]).get_json()["received"] == 300
    # past the declared size
    r = user_client.put(f"/api/uploads/{up}?offset=300", data=data[300:] + b"extra")
    assert r.status_code == 413
    # oversized chunk with no Content-Length (chunked transfer): rejected while streaming, partial bytes dropped
    monkeypatch.setattr("routes.uploads.MAX_CHUNK", 200)
    monkeypatch.setattr("routes.uploads.COPY_BUF", 64)
    from werkzeug.test import EnvironBuilder
    from werkzeug.test import run_wsgi_app
    cookie = user_client.get_cookie("gs_session").value
    env = EnvironBuilder(path=f"/api/uploads/{up}", method="PUT", query_string={"offset": 300},
                         input_stream=io.BytesIO(data[300:800]),
                         headers={"X-Request": "GaiaSongs", "Cookie": f"gs_session={cookie}"}).get_environ()
    env.pop("CONTENT_LENGTH", None)                    # like a streamed (chunked) request body
    env["wsgi.input_terminated"] = True
    _, status, _ = run_wsgi_app(app, env, buffered=True)
    assert status.startswith("413")
    path = app.extensions["gs"].cfg.data / "uploads" / f"{up}.part"
    assert path.stat().st_size == 300
    assert user_client.get(f"/api/uploads/{up}").get_json()["received"] == 300
    assert user_client.put(f"/api/uploads/{up}?offset=300", data=data[300:500]).get_json()["received"] == 500
    assert path.read_bytes() == data[:500]


def test_admin_aliases_still_work(admin_client):
    r = admin_client.post("/api/admin/uploads", json={"filename": "a.mp3", "size": 4}).get_json()
    assert admin_client.put(f"/api/admin/uploads/{r['upload_id']}?offset=0", data=b"abcd").get_json()["received"] == 4
    # the same upload is visible on the shared path for its owner
    assert admin_client.get(f"/api/uploads/{r['upload_id']}").get_json()["received"] == 4


@needs_ffmpeg
def test_transcode_lock_map_is_cleaned(app, user_id, tmp_path):
    from conftest import seed_track
    tid = seed_track(app, audio=make_audio(tmp_path / "t.m4a", 1.0, fmt="m4a"))
    gs = app.extensions["gs"]
    with app.app_context():
        results = []
        ths = [threading.Thread(target=lambda: results.append(workers.transcode_tier(gs, tid, "low"))) for _ in range(3)]
        [t.start() for t in ths]
        [t.join() for t in ths]
    assert len({r["id"] for r in results}) == 1           # converted once, shared
    assert workers._tc_locks == {}


def test_large_jpeg_decodes_small(app, admin_id):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (4000, 4000), (200, 30, 30)).save(buf, "JPEG", quality=80)
    im = Image.open(io.BytesIO(buf.getvalue()))
    workers.shrink_on_load(im)
    im.load()
    assert max(im.size) <= 2 * workers.DECODE_MAX and max(im.size) >= workers.DECODE_MAX
    gs = app.extensions["gs"]
    iid = workers.process_image(gs, buf.getvalue(), "cover", admin_id)
    folder = gs.cfg.data / "covers" / str(iid)
    assert sorted(p.name for p in folder.iterdir()) == ["300.jpg", "800.jpg", "96.jpg"]
    assert Image.open(folder / "800.jpg").size == (800, 800)
