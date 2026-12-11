"""One listener's whole journey through the API, the same calls the web app makes, on a server with no ffmpeg:
upload -> publish -> home -> search -> album and artist pages -> stream -> devices and queue -> playlists -> liked songs.
"""
import pytest

from conftest import add_user, find_ffmpeg, make_audio, new_client

H = {"X-Request": "GaiaSongs"}


def _song(tmp_path, name, freq):
    fmt = "mp3" if find_ffmpeg() else "wav"
    return make_audio(tmp_path / f"{name}.{fmt}", seconds=3, fmt=fmt, freq=freq)


def _upload(c, path, **meta):
    data = path.read_bytes()
    up = c.post("/api/uploads", json={"filename": path.name, "size": len(data)}).get_json()
    r = c.put(f"/api/uploads/{up['upload_id']}?offset=0", data=data, headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 200, r.get_json()
    return up["upload_id"]


@pytest.fixture()
def library(app, admin_client, tmp_path):
    """Two published songs on one album, uploaded the way the admin upload page does it, with ffmpeg switched off."""
    gs = app.extensions["gs"]
    files = [_song(tmp_path, "first", 611), _song(tmp_path, "second", 733)]
    gs.cfg.ffmpeg = gs.cfg.ffprobe = ""
    ids = []
    for i, (f, title) in enumerate(zip(files, ["Morning Tide", "Evening Tide"]), 1):
        data = f.read_bytes()
        up = admin_client.post("/api/admin/uploads", json={"filename": f.name, "size": len(data)}).get_json()
        assert admin_client.put(f"/api/admin/uploads/{up['upload_id']}?offset=0", data=data,
                                headers={"Content-Type": "application/octet-stream"}).status_code == 200
        r = admin_client.post(f"/api/admin/uploads/{up['upload_id']}/complete", json={
            "title": title, "artist": "Coastline", "album": "Tides", "track_no": i, "genres": ["Ambient"],
            "rights": {"basis": "own", "confirmed": True}, "rights_confirmed": True, "publish": True})
        assert r.status_code in (200, 201, 202), r.get_json()
        out = r.get_json()
        gs.jobs.run_all()
        job = admin_client.get(f"/api/jobs/{out['job_id']}").get_json()
        assert job["state"] == "done" and job.get("progress", 1) == 1, job
        ids.append(out["track_id"])
    return ids


def test_listener_journey(app, library):
    add_user(app, "listener@example.com")
    c = new_client(app, "listener@example.com")
    a, b = library

    # home shows the new songs
    home = c.get("/api/home").get_json()
    added = next(s for s in home["shelves"] if s["id"] == "recently_added")
    assert {t["id"] for t in added["items"]} >= {a, b}

    # search finds song, artist and album
    s = c.get("/api/search?q=tide").get_json()
    assert {t["id"] for t in s["songs"]} >= {a, b}
    assert c.get("/api/search?q=coastline").get_json()["artists"][0]["name"] == "Coastline"
    alb = c.get("/api/search?q=tides").get_json()["albums"][0]
    album = c.get(f"/api/albums/{alb['id']}").get_json()
    assert [t["title"] for d in album["discs"] for t in d["tracks"]] == ["Morning Tide", "Evening Tide"]
    artist = c.get(f"/api/artists/{album['discs'][0]['tracks'][0]['artist']['id']}").get_json()
    assert artist["artist"]["track_count"] == 2

    # the song streams as uploaded, with range requests
    full = c.get(f"/api/tracks/{a}/stream")
    assert full.status_code == 200 and full.headers.get("Accept-Ranges") == "bytes"
    part = c.get(f"/api/tracks/{a}/stream?quality=normal", headers={"Range": "bytes=10-19"})
    assert part.status_code == 206 and part.data == full.data[10:20]

    # one device plays the album; queue a song next; skip to it
    dev = c.post("/api/devices/register", json={"name": "Phone", "type": "mobile"}).get_json()["device_id"]
    def cmd(name, **kw):
        r = c.post("/api/player/command", json={"device_id": dev, "cmd": name, **kw})
        assert r.status_code == 200, (name, r.get_json())
        return c.get("/api/player/state").get_json()
    st = cmd("play", context={"type": "album", "id": alb["id"]}, index=0)
    assert st["track"]["id"] == a and st["active_device_id"] == dev and st["is_playing"]
    st = cmd("queue_add", track_ids=[a], next=True)
    assert [e["track"]["id"] for e in st["queue"][st["queue_index"] + 1:]][:2] == [a, b]
    st = cmd("next")
    assert st["track"]["id"] == a
    st = cmd("next")
    assert st["track"]["id"] == b
    assert c.post("/api/history", json={"track_id": b, "ms_played": 2500, "completed": True}).status_code in (200, 201, 204)

    # playlists: create, add both, move, remove, rename, delete
    p = c.post("/api/playlists", json={"name": "Shore"}).get_json()
    pid = p.get("id") or p["playlist"]["id"]
    assert c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [a, b]}).status_code in (200, 201)
    pl = c.get(f"/api/playlists/{pid}").get_json()
    entries = pl.get("tracks") or pl.get("items")
    assert [e["id"] for e in entries] == [a, b]
    first, second = (e["entry_id"] for e in entries)
    assert c.patch(f"/api/playlists/{pid}/tracks/{second}", json={"before_id": first}).status_code == 200
    entries = c.get(f"/api/playlists/{pid}").get_json()
    entries = entries.get("tracks") or entries.get("items")
    assert [e["id"] for e in entries] == [b, a]
    assert c.delete(f"/api/playlists/{pid}/tracks/{first}").status_code in (200, 204)
    assert c.patch(f"/api/playlists/{pid}", json={"name": "Shoreline"}).status_code == 200
    lists = c.get("/api/playlists").get_json()
    lists = lists if isinstance(lists, list) else lists.get("playlists") or lists.get("items")
    names = [x.get("name") for x in lists]
    assert "Shoreline" in names
    assert c.delete(f"/api/playlists/{pid}").status_code in (200, 204)

    # liked songs
    assert c.post(f"/api/tracks/{b}/like").status_code in (200, 201, 204)
    assert c.get(f"/api/tracks/{b}").get_json()["liked"] is True
    liked = c.get("/api/tracks?liked=1").get_json()
    assert [t["id"] for t in liked["items"]] == [b]
    assert c.delete(f"/api/tracks/{b}/like").status_code in (200, 204)
    assert c.get("/api/tracks?liked=1").get_json()["items"] == []


def test_contributor_upload_goes_live_after_approval(app, admin_client, tmp_path):
    gs = app.extensions["gs"]
    f = _song(tmp_path, "gift", 857)
    gs.cfg.ffmpeg = gs.cfg.ffprobe = ""
    import core
    core.set_setting(gs.db, "allow_contribute", True)
    add_user(app, "fan@example.com")
    c = new_client(app, "fan@example.com")
    uid = _upload(c, f)
    r = c.post(f"/api/contribute/uploads/{uid}/complete", json={"title": "Gift", "artist": "Fan Band",
               "rights": {"basis": "own", "confirmed": True}})
    assert r.status_code in (200, 201, 202), r.get_json()
    gs.jobs.run_all()
    mine = c.get("/api/contribute/mine").get_json()
    mine = mine if isinstance(mine, list) else mine.get("items") or mine.get("submissions")
    assert mine[0]["status"] == "pending"
    sid = r.get_json()["submission_id"]
    assert admin_client.post(f"/api/admin/submissions/{sid}/approve").status_code == 200
    assert c.get("/api/search?q=gift").get_json()["songs"][0]["title"] == "Gift"
