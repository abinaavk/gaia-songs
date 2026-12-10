"""Library reads: FTS search, visibility of drafts, listing, likes, history, settings, export/import."""
import pytest

import core
from conftest import new_client, seed_track


def titles(items):
    return [i["title"] for i in items]


# ------------------------------------------------------------------ visibility
def test_drafts_and_trashed_invisible_to_users_everywhere(app, seeded, user_client):
    c = user_client
    assert "Secret Draft" not in titles(c.get("/api/tracks").get_json()["items"])
    assert c.get("/api/tracks").get_json()["total"] == 3
    assert c.get(f"/api/tracks/{seeded.draft}").status_code == 404
    assert c.get(f"/api/tracks/{seeded.trashed}").status_code == 404
    assert c.get(f"/api/tracks/{seeded.draft}/lyrics").status_code == 404
    assert c.get("/api/search?q=secret").get_json()["songs"] == []
    assert c.get("/api/search?q=hidden").get_json()["artists"] == []
    assert c.get("/api/tracks?q=secret").get_json()["total"] == 0
    assert c.post(f"/api/tracks/{seeded.draft}/like").status_code == 404
    assert c.post("/api/history", json={"track_id": seeded.draft, "ms_played": 1000}).status_code == 404
    assert "Hidden Act" not in [a["name"] for a in c.get("/api/artists").get_json()["items"]]
    assert all(a["title"] != "Hidden" for a in c.get("/api/albums").get_json()["items"])
    home = c.get("/api/home").get_json()
    assert "Secret Draft" not in str(home)


def test_admin_sees_drafts_but_not_trashed(app, seeded, admin_client):
    c = admin_client
    assert "Secret Draft" in titles(c.get("/api/tracks").get_json()["items"])
    assert "Deleted Song" not in titles(c.get("/api/tracks").get_json()["items"])
    assert c.get(f"/api/tracks/{seeded.draft}").get_json()["status"] == "pending"
    assert "Secret Draft" in titles(c.get("/api/search?q=secret").get_json()["songs"])


def test_track_becomes_visible_when_published(app, seeded, user_client):
    d = app.extensions["gs"].db
    d.x("UPDATE tracks SET status='published', published_at=? WHERE id=?", (core.now(), seeded.draft))
    assert user_client.get(f"/api/tracks/{seeded.draft}").status_code == 200
    assert "Secret Draft" in titles(user_client.get("/api/search?q=secret").get_json()["songs"])


def test_playlist_hides_tracks_that_get_unpublished(app, seeded, user_client):
    c = user_client
    pid = c.post("/api/playlists", json={"name": "P", "track_ids": [seeded.a, seeded.b]}).get_json()["id"]
    app.extensions["gs"].db.x("UPDATE tracks SET status='pending' WHERE id=?", (seeded.a,))
    pl = c.get(f"/api/playlists/{pid}").get_json()
    assert titles(pl["tracks"]) == ["Beta River"] and pl["track_count"] == 1


# ------------------------------------------------------------------ tracks listing
def test_track_object_shape(seeded, user_client):
    t = user_client.get(f"/api/tracks/{seeded.a}").get_json()
    for k in ("id", "title", "artist", "artists", "album", "album_artist", "track_no", "disc_no", "year", "genres", "explicit",
              "duration_ms", "cover_id", "color", "liked", "play_count", "has_lyrics", "status", "info"):
        assert k in t, k
    assert t["artist"]["name"] == "Aurora Band" and t["album"]["title"] == "First Light" and t["genres"] == ["Ambient"]
    assert t["status"] == "published" and t["liked"] is False and isinstance(t["id"], int)


def test_list_sort_order_pagination_filters(seeded, user_client):
    c = user_client
    r = c.get("/api/tracks?sort=title").get_json()
    assert titles(r["items"]) == ["Alpha Dawn", "Beta River", "Café Noir"] and r["total"] == 3
    assert titles(c.get("/api/tracks?sort=title&order=desc").get_json()["items"]) == ["Café Noir", "Beta River", "Alpha Dawn"]
    assert titles(c.get("/api/tracks?sort=year&order=asc").get_json()["items"])[0] == "Café Noir"
    page = c.get("/api/tracks?limit=2&offset=2").get_json()
    assert titles(page["items"]) == ["Café Noir"] and page["total"] == 3
    assert titles(c.get("/api/tracks?genre=jazz").get_json()["items"]) == ["Café Noir"]
    assert c.get("/api/tracks?limit=abc&offset=-5&sort=;DROP TABLE tracks").status_code == 200
    assert c.get("/api/tracks?limit=100000").get_json()["total"] == 3
    assert c.get("/api/tracks/99999").status_code == 404


def test_albums_artists_genres(seeded, user_client):
    c = user_client
    albums = c.get("/api/albums").get_json()["items"]
    assert sorted(titles(albums)) == ["First Light", "Nights"] and albums[0]["track_count"] in (1, 2)
    al = next(a for a in albums if a["title"] == "First Light")
    detail = c.get(f"/api/albums/{al['id']}").get_json()
    assert [t["track_no"] for t in detail["discs"][0]["tracks"]] == [1, 2]
    ar = next(a for a in c.get("/api/artists").get_json()["items"] if a["name"] == "Aurora Band")
    d = c.get(f"/api/artists/{ar['id']}").get_json()
    assert d["artist"]["name"] == "Aurora Band" and len(d["top_tracks"]) == 2 and len(d["albums"]) == 1
    g = {x["name"]: x["count"] for x in c.get("/api/genres").get_json()}
    assert g == {"Ambient": 2, "Jazz": 1}
    assert titles(c.get("/api/genres/Jazz").get_json()["items"]) == ["Café Noir"]
    assert c.get("/api/albums/99999").status_code == 404 and c.get("/api/artists/99999").status_code == 404


def test_lyrics_endpoint(app, user_client):
    tid = seed_track(app, "Sing", "Singer", lyrics="la la la")
    assert user_client.get(f"/api/tracks/{tid}/lyrics").get_json()["text"] == "la la la"
    assert user_client.get(f"/api/tracks/{tid}").get_json()["has_lyrics"] is True


# ------------------------------------------------------------------ FTS search
def test_search_prefix_and_diacritics(seeded, user_client):
    c = user_client
    assert titles(c.get("/api/search?q=alp").get_json()["songs"]) == ["Alpha Dawn"]
    assert titles(c.get("/api/search?q=cafe").get_json()["songs"]) == ["Café Noir"]       # unaccented query matches accented title
    assert titles(c.get("/api/search?q=CAFÉ").get_json()["songs"]) == ["Café Noir"]
    assert titles(c.get("/api/search?q=beta river").get_json()["songs"]) == ["Beta River"]
    assert titles(c.get("/api/search?q=river beta").get_json()["songs"]) == ["Beta River"]   # AND of tokens, any order


def test_search_artist_album_genre_and_top_result(seeded, user_client):
    c = user_client
    r = c.get("/api/search?q=aurora").get_json()
    assert [a["name"] for a in r["artists"]] == ["Aurora Band"]
    assert len(r["songs"]) == 2                                                       # songs matched via their artist
    assert r["top"]["type"] == "artist" or r["top"]["type"] == "track"
    r = c.get("/api/search?q=aurora band").get_json()
    assert r["top"]["type"] == "artist" and r["top"]["item"]["name"] == "Aurora Band"
    r = c.get("/api/search?q=nights").get_json()
    assert titles(r["albums"]) == ["Nights"]
    assert titles(c.get("/api/search?q=jazz").get_json()["songs"]) == ["Café Noir"]    # genre is indexed
    assert titles(c.get("/api/tracks?q=dawn").get_json()["items"]) == ["Alpha Dawn"]


def test_search_no_results_and_empty(seeded, user_client):
    c = user_client
    r = c.get("/api/search?q=zzzzqqq").get_json()
    assert r["top"] is None and r["songs"] == [] and r["artists"] == []
    assert c.get("/api/search").get_json()["songs"] == []
    assert c.get("/api/search?q=%20%20").get_json()["songs"] == []
    assert c.get("/api/tracks?q=!!!").get_json()["total"] == 0


@pytest.mark.parametrize("q", ['"', '"unbalanced', "a*", "AND", "OR NOT", "NEAR(", ")(", "'; DROP TABLE tracks;--", "a" * 500, "title:alpha",
                               "-alpha", "^alpha", "alpha OR beta", "\\", "😀", "col1:x*", "alpha\x00beta"])
def test_search_never_errors_on_hostile_input(seeded, user_client, q):
    for path in ("/api/search", "/api/tracks"):
        r = user_client.get(path, query_string={"q": q})
        assert r.status_code == 200, (path, q, r.get_data(as_text=True)[:200])
    assert user_client.get("/api/tracks").get_json()["total"] == 3         # table survived


def test_search_reflects_retitle_and_playlists_by_name(app, seeded, user_client):
    c = user_client
    d = app.extensions["gs"].db
    d.x("UPDATE tracks SET title='Zeppelin Rising' WHERE id=?", (seeded.a,))
    assert c.get("/api/search?q=zeppelin").get_json()["songs"] == []       # stale until reindexed
    core.reindex_track(d, seeded.a)
    assert titles(c.get("/api/search?q=zeppelin").get_json()["songs"]) == ["Zeppelin Rising"]
    assert c.get("/api/search?q=alpha").get_json()["songs"] == []
    c.post("/api/playlists", json={"name": "Road Trip"})
    assert [p["name"] for p in c.get("/api/search?q=road").get_json()["playlists"]] == ["Road Trip"]


def test_search_is_logged_as_activity(seeded, user_client):
    user_client.get("/api/search?q=alpha")
    assert any(a["type"] == "search" for a in user_client.get("/api/activity").get_json())


# ------------------------------------------------------------------ likes + history
def test_like_unlike_idempotent_and_listing(seeded, user_client):
    c = user_client
    assert c.post(f"/api/tracks/{seeded.a}/like").get_json() == {"liked": True}
    assert c.post(f"/api/tracks/{seeded.a}/like").status_code == 200
    c.post(f"/api/tracks/{seeded.c}/like")
    likes = c.get("/api/likes").get_json()
    assert likes["total"] == 2 and titles(likes["items"]) == ["Café Noir", "Alpha Dawn"]      # newest first
    assert c.get(f"/api/tracks/{seeded.a}").get_json()["liked"] is True
    assert titles(c.get("/api/tracks?liked=1").get_json()["items"]) == ["Alpha Dawn", "Café Noir"]
    assert c.delete(f"/api/tracks/{seeded.a}/like").get_json() == {"liked": False}
    assert c.delete(f"/api/tracks/{seeded.a}/like").status_code == 200
    assert c.get("/api/likes").get_json()["total"] == 1
    assert c.post("/api/tracks/99999/like").status_code == 404
    like_events = [a["type"] for a in c.get("/api/activity").get_json()]
    assert like_events.count("like") == 2 and like_events.count("unlike") == 1


def test_history_play_count_and_stats(seeded, user_client):
    c = user_client
    assert c.post("/api/history", json={"track_id": seeded.a, "ms_played": 2000, "completed": True}).status_code == 201
    c.post("/api/history", json={"track_id": seeded.a, "ms_played": 1000})
    c.post("/api/history", json={"track_id": seeded.b, "ms_played": 500})
    assert c.post("/api/history", json={}).status_code == 422
    assert c.post("/api/history", json={"track_id": seeded.a, "ms_played": -1}).status_code == 422
    assert c.get(f"/api/tracks/{seeded.a}").get_json()["play_count"] == 2
    st = c.get("/api/stats?range=week").get_json()
    assert st["plays"] == 3 and st["total_ms"] == 3500 and st["top_tracks"][0]["title"] == "Alpha Dawn"
    assert st["top_artists"][0]["name"] == "Aurora Band" and st["top_genres"][0]["name"] == "Ambient" and len(st["by_day"]) == 1
    assert c.get("/api/stats?range=bogus").status_code == 422
    w = c.get("/api/wrapped").get_json()
    assert w["plays"] == 3 and w["first_song"] and w["longest_streak"]["days"] == 1
    assert c.get("/api/wrapped?year=1800").status_code == 422
    home = c.get("/api/home").get_json()
    assert "recently_played" in [s["id"] for s in home["shelves"]] and home["greeting"].startswith("Good")


def test_history_ms_capped(seeded, user_client):
    user_client.post("/api/history", json={"track_id": seeded.a, "ms_played": 10 ** 12})
    assert user_client.get("/api/stats?range=all").get_json()["total_ms"] <= 2000 * 3


def test_settings_blob_roundtrip_and_limits(user_client):
    c = user_client
    assert c.get("/api/settings").get_json() == {}
    assert c.put("/api/settings", json={"theme": "dark", "eq": [1, 2]}).get_json()["theme"] == "dark"
    assert c.get("/api/settings").get_json()["eq"] == [1, 2]
    assert c.put("/api/settings", json=[1]).status_code == 422
    assert c.put("/api/settings", json={"x": "y" * 40000}).status_code == 413


def test_export_import_roundtrip_between_users(app, seeded, user_client, other_client):
    c = user_client
    c.post(f"/api/tracks/{seeded.a}/like")
    c.post("/api/playlists", json={"name": "Mine", "track_ids": [seeded.a, seeded.c]})
    c.post("/api/history", json={"track_id": seeded.b, "ms_played": 1000})
    c.put("/api/settings", json={"theme": "dark"})
    exp = c.get("/api/me/export")
    assert exp.status_code == 200 and "attachment" in exp.headers["Content-Disposition"]
    data = exp.get_json()
    assert data["format"] == "gaia-songs-export" and "password_hash" not in exp.get_data(as_text=True)
    res = other_client.post("/api/me/import", json=data).get_json()
    assert res["likes"] == 1 and res["playlists"] == 1 and res["playlist_tracks"] == 2 and res["history"] == 1 and res["settings"]
    assert other_client.get("/api/likes").get_json()["total"] == 1
    assert other_client.post("/api/me/import", json={"format": "other"}).status_code == 422
    assert other_client.post("/api/me/import", json=data).get_json()["likes"] == 0       # likes idempotent


def test_import_cannot_smuggle_draft_tracks(app, seeded, user_client, other_client):
    bad = {"format": "gaia-songs-export", "likes": [{"id": seeded.draft, "title": "Secret Draft", "artist": "Hidden Act"}],
           "playlists": [{"name": "p", "tracks": [{"id": seeded.draft, "title": "Secret Draft"}]}]}
    res = other_client.post("/api/me/import", json=bad).get_json()
    assert res["likes"] == 0 and res["playlist_tracks"] == 0 and res["skipped"] == 2
