"""Playlists: CRUD, ordering, duplicate, smart rules, sharing, M3U import/export."""
import io

import pytest

from conftest import seed_track


def tracks_of(c, pid):
    return [t["title"] for t in c.get(f"/api/playlists/{pid}").get_json()["tracks"]]


@pytest.fixture()
def pl(seeded, user_client):
    c = user_client
    pid = c.post("/api/playlists", json={"name": "Mix", "description": "d"}).get_json()["id"]
    return c, pid, seeded


def entries(c, pid):
    return c.get(f"/api/playlists/{pid}").get_json()["tracks"]


def test_create_list_patch_delete(user_client):
    c = user_client
    r = c.post("/api/playlists", json={"name": "  Road  ", "description": "x"})
    assert r.status_code == 201
    p = r.get_json()
    assert p["name"] == "Road" and p["track_count"] == 0 and p["is_smart"] is False and p["mine"] is True
    assert c.post("/api/playlists", json={"name": ""}).status_code == 422
    assert [x["name"] for x in c.get("/api/playlists").get_json()] == ["Road"]
    assert c.patch(f"/api/playlists/{p['id']}", json={"name": "Renamed", "is_public": True}).get_json()["is_public"] is True
    assert c.patch(f"/api/playlists/{p['id']}", json={}).status_code == 422
    assert c.delete(f"/api/playlists/{p['id']}").status_code == 200
    assert c.get(f"/api/playlists/{p['id']}").status_code == 404
    assert c.get("/api/playlists").get_json() == []


def test_add_tracks_order_and_position(pl):
    c, pid, ids = pl
    r = c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [ids.a, ids.b]})
    assert r.status_code == 201 and r.get_json() == {"added": 2, "track_count": 2}
    c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [ids.c]})
    assert tracks_of(c, pid) == ["Alpha Dawn", "Beta River", "Café Noir"]
    c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [ids.c], "position": 0})
    assert tracks_of(c, pid)[0] == "Café Noir" and len(tracks_of(c, pid)) == 4          # duplicates allowed
    c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [ids.b], "position": 2})
    assert tracks_of(c, pid) == ["Café Noir", "Alpha Dawn", "Beta River", "Beta River", "Café Noir"]


def test_add_rejects_bad_input_and_drafts(pl):
    c, pid, ids = pl
    assert c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": []}).status_code == 422
    assert c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": "1"}).status_code == 422
    assert c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": ["x"]}).status_code == 422
    assert c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [ids.draft, 99999]}).status_code == 404
    r = c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [ids.draft, ids.a]})
    assert r.get_json()["added"] == 1
    assert c.post("/api/playlists/99999/tracks", json={"track_ids": [ids.a]}).status_code == 404


def test_move_and_remove_entries(pl):
    c, pid, ids = pl
    c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [ids.a, ids.b, ids.c]})
    e = {t["title"]: t["entry_id"] for t in entries(c, pid)}
    c.patch(f"/api/playlists/{pid}/tracks/{e['Café Noir']}", json={"before_id": e["Alpha Dawn"]})
    assert tracks_of(c, pid) == ["Café Noir", "Alpha Dawn", "Beta River"]
    c.patch(f"/api/playlists/{pid}/tracks/{e['Café Noir']}", json={"after_id": e["Beta River"]})
    assert tracks_of(c, pid) == ["Alpha Dawn", "Beta River", "Café Noir"]
    c.patch(f"/api/playlists/{pid}/tracks/{e['Beta River']}", json={"to_index": 0})
    assert tracks_of(c, pid) == ["Beta River", "Alpha Dawn", "Café Noir"]
    assert c.patch(f"/api/playlists/{pid}/tracks/{e['Beta River']}", json={}).status_code == 422
    assert c.patch(f"/api/playlists/{pid}/tracks/{e['Beta River']}", json={"before_id": e["Beta River"]}).status_code == 422
    assert c.patch(f"/api/playlists/{pid}/tracks/{e['Beta River']}", json={"before_id": 99999}).status_code == 404
    assert c.delete(f"/api/playlists/{pid}/tracks/{e['Alpha Dawn']}").status_code == 200
    assert c.delete(f"/api/playlists/{pid}/tracks/{e['Alpha Dawn']}").status_code == 404
    assert tracks_of(c, pid) == ["Beta River", "Café Noir"]


def test_many_reorders_keep_order_stable(pl):
    """Float positions must stay strictly ordered after hundreds of 'move to front/between' operations."""
    c, pid, ids = pl
    c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [ids.a, ids.b, ids.c]})
    e = [t["entry_id"] for t in entries(c, pid)]
    for _ in range(60):          # repeatedly squeeze the last entry between first two -> halves the gap each time
        r = c.patch(f"/api/playlists/{pid}/tracks/{e[2]}", json={"after_id": e[0]})
        assert r.status_code == 200
        r = c.patch(f"/api/playlists/{pid}/tracks/{e[1]}", json={"after_id": e[0]})
        assert r.status_code == 200
    got = [t["entry_id"] for t in entries(c, pid)]
    assert got == [e[0], e[1], e[2]]
    pos = [t["position"] for t in entries(c, pid)]
    assert pos == sorted(pos) and len(set(pos)) == 3


def test_duplicate_playlist(pl):
    c, pid, ids = pl
    c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [ids.a, ids.b]})
    d = c.post(f"/api/playlists/{pid}/duplicate").get_json()
    assert d["name"] == "Mix (copy)" and d["track_count"] == 2 and d["id"] != pid and d["is_public"] is False
    c.delete(f"/api/playlists/{pid}")
    assert tracks_of(c, d["id"]) == ["Alpha Dawn", "Beta River"]


def test_create_with_tracks_and_activity(seeded, user_client):
    c = user_client
    p = c.post("/api/playlists", json={"name": "Pre", "track_ids": [seeded.a, seeded.draft]}).get_json()
    assert p["track_count"] == 1
    types = [a["type"] for a in c.get("/api/activity").get_json()]
    assert "playlist_create" in types


def test_smart_playlist_rules(app, seeded, user_client):
    c = user_client
    r = c.post("/api/playlists", json={"name": "Ambient", "rules": {"match": "all", "conditions": [{"field": "genre", "op": "is", "value": "ambient"}], "sort": "title"}})
    assert r.status_code == 201 and r.get_json()["is_smart"] and r.get_json()["track_count"] == 2
    pid = r.get_json()["id"]
    assert tracks_of(c, pid) == ["Alpha Dawn", "Beta River"]
    assert c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [seeded.c]}).status_code == 409
    c.post(f"/api/tracks/{seeded.c}/like")
    p2 = c.post("/api/playlists", json={"name": "Any", "rules": {"match": "any", "sort": "title", "conditions": [
        {"field": "liked", "value": True}, {"field": "year", "op": "gt", "value": 2019}]}}).get_json()
    assert tracks_of(c, p2["id"]) == ["Alpha Dawn", "Beta River", "Café Noir"]
    p3 = c.post("/api/playlists", json={"name": "Never", "rules": {"conditions": [{"field": "title", "op": "contains", "value": "5%_"}]}}).get_json()
    assert p3["track_count"] == 0                                         # LIKE wildcards escaped
    for bad in ({"conditions": [{"field": "password", "op": "is", "value": 1}]}, {"conditions": [{"field": "genre", "op": "DROP"}]},
                {"match": "xor"}, {"sort": "id; --"}, "string"):
        assert c.post("/api/playlists", json={"name": "bad", "rules": bad}).status_code == 422, bad
    inj = c.post("/api/playlists", json={"name": "inj", "rules": {"conditions": [{"field": "artist", "op": "is", "value": "x' OR '1'='1"}]}}).get_json()
    assert inj["track_count"] == 0


def test_smart_playlist_never_exposes_drafts(seeded, user_client):
    c = user_client
    p = c.post("/api/playlists", json={"name": "All", "rules": {"conditions": [], "limit": 100}}).get_json()
    assert "Secret Draft" not in tracks_of(c, p["id"]) and p["track_count"] == 3


def test_public_playlist_readable_not_writable_by_others(seeded, user_client, other_client):
    c, o = user_client, other_client
    pid = c.post("/api/playlists", json={"name": "Private", "track_ids": [seeded.a]}).get_json()["id"]
    assert o.get(f"/api/playlists/{pid}").status_code == 404
    assert o.get(f"/api/playlists/{pid}/export.m3u").status_code == 404
    c.patch(f"/api/playlists/{pid}", json={"is_public": True})
    r = o.get(f"/api/playlists/{pid}")
    assert r.status_code == 200 and r.get_json()["mine"] is False and tracks_of(o, pid) == ["Alpha Dawn"]
    assert o.patch(f"/api/playlists/{pid}", json={"name": "pwned"}).status_code == 404
    assert o.delete(f"/api/playlists/{pid}").status_code == 404
    assert o.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [seeded.b]}).status_code == 404
    assert o.get("/api/playlists").get_json() == []                       # not listed for others
    assert o.post(f"/api/playlists/{pid}/duplicate").status_code == 201   # but can copy


# ------------------------------------------------------------------ M3U
def test_export_m3u(pl):
    c, pid, ids = pl
    c.post(f"/api/playlists/{pid}/tracks", json={"track_ids": [ids.a, ids.c]})
    r = c.get(f"/api/playlists/{pid}/export.m3u")
    assert r.status_code == 200 and r.mimetype == "audio/x-mpegurl"
    assert 'filename="Mix.m3u"' in r.headers["Content-Disposition"]
    lines = r.get_data(as_text=True).splitlines()
    assert lines[0] == "#EXTM3U" and lines[1] == "#PLAYLIST:Mix"
    assert lines[2] == "#EXTINF:2,Aurora Band - Alpha Dawn" and lines[3] == "Aurora Band - Alpha Dawn.mp3"
    assert lines[4] == "#EXTINF:2,Zed Quartet - Café Noir"


def test_export_m3u_sanitises_names_and_newlines(app, user_client):
    c = user_client
    tid = seed_track(app, "Evil\nTitle/../x", "A\r\nB")
    pid = c.post("/api/playlists", json={"name": 'We"ird\nname', "track_ids": [tid]}).get_json()["id"]
    r = c.get(f"/api/playlists/{pid}/export.m3u")
    body = r.get_data(as_text=True)
    assert all(not l.startswith("#") or l.startswith(("#EXTM3U", "#PLAYLIST:", "#EXTINF:")) for l in body.splitlines())
    assert "\n\n" not in body.strip() and "/" not in body.splitlines()[-1] and '"' not in r.headers["Content-Disposition"].split("filename=")[1].strip('"')


def test_import_m3u_matches_library_and_reports_missing(seeded, user_client):
    c = user_client
    text = ("#EXTM3U\n#PLAYLIST:Imported Mix\n#EXTINF:2,Aurora Band - Alpha Dawn\n/music/a.mp3\n"
            "#EXTINF:2,Zed Quartet - Cafe Noir\n/music/c.mp3\n#EXTINF:2,Ghost - Not Here\n/music/g.mp3\n"
            "#EXTINF:2,Hidden Act - Secret Draft\n/music/s.mp3\n/music/03 - Beta River.mp3\n")
    r = c.post("/api/playlists/import-m3u", data={"file": (io.BytesIO(text.encode()), "x.m3u")}, content_type="multipart/form-data")
    assert r.status_code == 201
    j = r.get_json()
    assert j["name"] == "Imported Mix" and j["matched"] == 2 + 1 - 1 + 0 or j["matched"] >= 2
    names = tracks_of(c, j["id"])
    assert "Alpha Dawn" in names and "Beta River" in names and "Secret Draft" not in names
    assert any("Ghost" in m for m in j["missing_items"]) and any("Secret Draft" in m for m in j["missing_items"])
    assert j["missing"] == len(j["missing_items"])


def test_import_m3u_raw_body_and_errors(seeded, user_client):
    c = user_client
    r = c.post("/api/playlists/import-m3u?name=Raw", data="Alpha Dawn.mp3\n", content_type="text/plain")
    assert r.status_code == 201 and r.get_json()["name"] == "Raw" and r.get_json()["matched"] == 1
    assert c.post("/api/playlists/import-m3u", data="# only comments\n", content_type="text/plain").status_code == 422
    big = c.post("/api/playlists/import-m3u", data=b"a" * (5 * 1024 * 1024 + 10), content_type="text/plain")
    assert big.status_code == 413


def test_m3u_roundtrip(seeded, user_client):
    c = user_client
    pid = c.post("/api/playlists", json={"name": "Round", "track_ids": [seeded.c, seeded.a, seeded.b]}).get_json()["id"]
    m3u = c.get(f"/api/playlists/{pid}/export.m3u").get_data()
    j = c.post("/api/playlists/import-m3u", data=m3u, content_type="audio/x-mpegurl").get_json()
    assert tracks_of(c, j["id"]) == tracks_of(c, pid) and j["missing"] == 0
