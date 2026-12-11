"""Uploads without ffmpeg: the file is stored as it is, tags and cover come from mutagen, and it streams directly."""
import io

import pytest
from PIL import Image

from conftest import find_ffmpeg, make_audio

needs_ffmpeg = pytest.mark.skipif(not find_ffmpeg(), reason="ffmpeg is needed to make the test file")


def _tagged_mp3(path, freq=523):
    from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TXXX
    make_audio(path, seconds=3, fmt="mp3", freq=freq)
    buf = io.BytesIO()
    Image.new("RGB", (300, 300), (200, 40, 90)).save(buf, "JPEG")
    tags = ID3()
    tags.add(TIT2(encoding=3, text="Hi Sonna"))
    tags.add(TPE1(encoding=3, text="Hiphop Tamizha"))
    tags.add(TALB(encoding=3, text="Comali"))
    tags.add(TXXX(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text="-6.20 dB"))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=buf.getvalue()))
    tags.save(str(path))
    return path


def _upload(c, path, name):
    data = path.read_bytes()
    up = c.post("/api/admin/uploads", json={"filename": name, "size": len(data)}).get_json()
    assert c.put(f"/api/admin/uploads/{up['upload_id']}?offset=0", data=data, headers={"Content-Type": "application/octet-stream"}).status_code == 200
    return c.post(f"/api/admin/uploads/{up['upload_id']}/complete",
                  json={"rights": {"basis": "own", "confirmed": True}, "rights_confirmed": True, "publish": True})


@needs_ffmpeg
@pytest.mark.parametrize("without_ffmpeg", [False, True])
def test_upload_is_stored_as_is_and_streams_directly(admin_client, app, db, tmp_path, without_ffmpeg):
    gs = app.extensions["gs"]
    src = _tagged_mp3(tmp_path / "song.mp3", freq=523 + without_ffmpeg)
    if without_ffmpeg:
        gs.cfg.ffmpeg = gs.cfg.ffprobe = ""
    r = _upload(admin_client, src, "Comali - Hi Sonna.mp3")
    assert r.status_code in (200, 201, 202), r.get_json()
    out = r.get_json()
    gs.jobs.run_all()
    job = admin_client.get(f"/api/jobs/{out['job_id']}").get_json()
    assert job["state"] == "done", job
    t = db.one("SELECT * FROM tracks WHERE id=?", (out["track_id"],))
    assert t["title"] == "Hi Sonna" and t["cover_id"] and t["status"] == "published"
    assert t["codec"] == "mp3" and t["duration_ms"] > 2500 and t["replay_gain"] == -6.2
    files = db.q("SELECT kind, mime FROM track_files WHERE track_id=?", (t["id"],))
    assert [(f["kind"], f["mime"]) for f in files] == [("main", "audio/mpeg")]
    assert db.one("SELECT a.name FROM track_artists ta JOIN artists a ON a.id=ta.artist_id WHERE ta.track_id=?", (t["id"],))["name"] == "Hiphop Tamizha"
    # every quality is the same untouched file, with range support
    for q in ("high", "normal", "low", "original"):
        s = admin_client.get(f"/api/tracks/{t['id']}/stream?quality={q}", headers={"Range": "bytes=0-99"})
        assert s.status_code == 206 and s.headers["Content-Type"] == "audio/mpeg" and len(s.data) == 100
    full = admin_client.get(f"/api/tracks/{t['id']}/stream").data
    assert full == src.read_bytes()
    assert admin_client.get(f"/api/covers/{t['cover_id']}?size=300").status_code == 200


def test_non_audio_is_rejected_without_ffmpeg(admin_client, app):
    gs = app.extensions["gs"]
    gs.cfg.ffmpeg = gs.cfg.ffprobe = ""
    data = b"this is not audio at all " * 400
    up = admin_client.post("/api/admin/uploads", json={"filename": "fake.mp3", "size": len(data)}).get_json()
    admin_client.put(f"/api/admin/uploads/{up['upload_id']}?offset=0", data=data, headers={"Content-Type": "application/octet-stream"})
    r = admin_client.post(f"/api/admin/uploads/{up['upload_id']}/complete", json={})
    assert r.status_code == 415


def test_conversion_is_off_by_default_and_reported(admin_client, app):
    s = admin_client.get("/api/admin/settings").get_json()
    assert s["process_audio"] is False and "ffmpeg_available" in s
    assert app.test_client().get("/api/auth/config").get_json()["transcoding"] is False
    assert admin_client.put("/api/admin/settings", json={**s, "process_audio": True}).get_json()["process_audio"] is True
