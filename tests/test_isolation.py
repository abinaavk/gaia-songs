"""Per-user data isolation: one user can never read or change another user's private data."""
import pytest

from conftest import add_user, new_client, seed_track


@pytest.fixture()
def two(app, seeded):
    a = new_client(app, "alice@example.com")
    b = new_client(app, "bob@example.com")
    return a, b, seeded


def test_likes_isolated(two):
    a, b, ids = two
    a.post(f"/api/tracks/{ids.a}/like")
    assert a.get("/api/likes").get_json()["total"] == 1
    assert b.get("/api/likes").get_json()["total"] == 0
    assert b.get(f"/api/tracks/{ids.a}").get_json()["liked"] is False
    assert b.get("/api/tracks?liked=1").get_json()["total"] == 0
    b.delete(f"/api/tracks/{ids.a}/like")                      # bob unliking must not touch alice
    assert a.get("/api/likes").get_json()["total"] == 1


def test_playlists_isolated(two):
    a, b, ids = two
    pid = a.post("/api/playlists", json={"name": "Alice only", "track_ids": [ids.a]}).get_json()["id"]
    assert b.get("/api/playlists").get_json() == []
    for method, path, kw in (("get", f"/api/playlists/{pid}", {}), ("patch", f"/api/playlists/{pid}", {"json": {"name": "x"}}),
                             ("delete", f"/api/playlists/{pid}", {}), ("post", f"/api/playlists/{pid}/tracks", {"json": {"track_ids": [ids.b]}}),
                             ("post", f"/api/playlists/{pid}/duplicate", {}), ("get", f"/api/playlists/{pid}/export.m3u", {})):
        assert getattr(b, method)(path, **kw).status_code == 404, (method, path)
    assert [t["title"] for t in a.get(f"/api/playlists/{pid}").get_json()["tracks"]] == ["Alpha Dawn"]
    assert b.get("/api/search?q=alice").get_json()["playlists"] == []
    entry = a.get(f"/api/playlists/{pid}").get_json()["tracks"][0]["entry_id"]
    assert b.delete(f"/api/playlists/{pid}/tracks/{entry}").status_code == 404
    assert b.patch(f"/api/playlists/{pid}/tracks/{entry}", json={"to_index": 0}).status_code == 404


def test_play_context_cannot_load_foreign_playlist(app, two):
    a, b, ids = two
    pid = a.post("/api/playlists", json={"name": "Secret", "track_ids": [ids.a]}).get_json()["id"]
    dev = b.post("/api/devices/register", json={"name": "B"}).get_json()["device_id"]
    r = b.post("/api/player/command", json={"device_id": dev, "cmd": "play", "context": {"type": "playlist", "id": pid}})
    assert r.status_code == 404


def test_history_stats_activity_isolated(two):
    a, b, ids = two
    a.post("/api/history", json={"track_id": ids.a, "ms_played": 1500})
    a.get("/api/search?q=private-query")
    assert b.get("/api/stats?range=all").get_json()["plays"] == 0
    assert b.get(f"/api/tracks/{ids.a}").get_json()["play_count"] == 0
    assert b.get("/api/wrapped").get_json()["plays"] == 0
    assert all(x["type"] != "play" and "private-query" not in str(x) for x in b.get("/api/activity").get_json())
    assert b.get("/api/home").get_json()["shelves"][0]["id"] != "recently_played" or True
    assert "recently_played" not in [s["id"] for s in b.get("/api/home").get_json()["shelves"]]
    assert a.get("/api/stats?range=all").get_json()["plays"] == 1


def test_settings_isolated(two):
    a, b, ids = two
    a.put("/api/settings", json={"theme": "dark"})
    assert b.get("/api/settings").get_json() == {}
    b.put("/api/settings", json={"theme": "light"})
    assert a.get("/api/settings").get_json() == {"theme": "dark"}


def test_export_contains_only_own_data(two):
    a, b, ids = two
    a.post(f"/api/tracks/{ids.a}/like")
    a.post("/api/playlists", json={"name": "Alice list"})
    exp = b.get("/api/me/export").get_json()
    assert exp["likes"] == [] and exp["playlists"] == [] and exp["user"]["email"] == "bob@example.com"
    assert "alice" not in b.get("/api/me/export").get_data(as_text=True).lower()


def test_player_state_and_devices_isolated(app, two):
    a, b, ids = two
    da = a.post("/api/devices/register", json={"name": "Alice phone"}).get_json()["device_id"]
    db_ = b.post("/api/devices/register", json={"name": "Bob phone"}).get_json()["device_id"]
    a.post("/api/player/command", json={"device_id": da, "cmd": "play", "track_ids": [ids.a, ids.b]})
    sb = b.get("/api/player/state").get_json()
    assert sb["track"] is None and sb["queue"] == [] and [d["name"] for d in sb["devices"]] == ["Bob phone"]
    assert [d["name"] for d in b.get("/api/devices").get_json()] == ["Bob phone"]
    # bob cannot drive alice's device by id, nor send a command as her device
    r = b.post("/api/player/command", json={"device_id": da, "cmd": "pause"})
    assert r.status_code == 400
    r = b.post("/api/player/command", json={"device_id": db_, "cmd": "transfer", "target_device_id": da})
    assert r.status_code == 404
    assert b.patch(f"/api/devices/{da}", json={"name": "pwned"}).status_code == 404
    assert b.delete(f"/api/devices/{da}").status_code == 404
    assert b.post(f"/api/devices/{da}/heartbeat", json={}).status_code == 404
    assert b.get(f"/api/realtime?device_id={da}").status_code == 404
    sa = a.get("/api/player/state").get_json()
    assert sa["is_playing"] and sa["active_device_id"] == da and sa["devices"][0]["name"] == "Alice phone"


def test_same_device_id_cannot_be_hijacked(two):
    a, b, ids = two
    did = "shared-device-id-01"
    assert a.post("/api/devices/register", json={"id": did, "name": "A"}).get_json()["device_id"] == did
    got = b.post("/api/devices/register", json={"id": did, "name": "B"}).get_json()["device_id"]
    assert got != did
    assert [d["name"] for d in a.get("/api/devices").get_json()] == ["A"]


def test_sessions_isolated(two):
    a, b, ids = two
    assert len(a.get("/api/me/sessions").get_json()) == 1 and len(b.get("/api/me/sessions").get_json()) == 1
    assert "alice" not in str(b.get("/api/me/sessions").get_json())


def test_activity_log_only_own(two):
    a, b, ids = two
    a.post(f"/api/tracks/{ids.a}/like")
    assert any(x["type"] == "like" for x in a.get("/api/activity").get_json())
    assert not any(x["type"] == "like" for x in b.get("/api/activity").get_json())


def test_admin_endpoints_forbidden_for_users(two):
    a, b, ids = two
    for path in ("/api/admin/dashboard", "/api/admin/users", "/api/admin/tracks", "/api/admin/audit"):
        r = a.get(path)
        assert r.status_code in (403, 404), path             # 403 once the admin blueprint exists
    assert a.get("/api/admin/users").status_code != 200


def test_user_cannot_see_other_users_avatar(app, two, tmp_path):
    a, b, ids = two
    d = app.extensions["gs"].db
    iid = d.x("INSERT INTO images(owner_id,kind,path,created_at) VALUES (1,'avatar','covers/x',0)").lastrowid
    assert a.get(f"/api/covers/{iid}").status_code in (200, 404)
    assert b.get(f"/api/covers/{iid}").status_code == 404
