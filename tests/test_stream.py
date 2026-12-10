"""Audio streaming: Range/206/416/ETag, quality validation, visibility and path traversal."""
import os
import re

import pytest

from conftest import new_client, seed_track


@pytest.fixture()
def lib(app, seeded, user_client):
    path = next(app.extensions["gs"].cfg.data.glob(f"library/t{seeded.a}.*"))
    return seeded, user_client, path.stat().st_size


def url(tid, **q):
    return f"/api/tracks/{tid}/stream" + ("?" + "&".join(f"{k}={v}" for k, v in q.items()) if q else "")


def test_full_response_headers(lib):
    ids, c, size = lib
    r = c.get(url(ids.a))
    assert r.status_code == 200 and len(r.data) == size
    assert r.headers["Accept-Ranges"] == "bytes"
    assert r.headers["ETag"] and r.headers["Content-Length"] == str(size)
    assert r.mimetype == "audio/mpeg" or r.mimetype.startswith("audio/")
    assert "private" in r.headers["Cache-Control"]


def test_range_first_bytes_is_206(lib):
    ids, c, size = lib
    full = c.get(url(ids.a)).data
    r = c.get(url(ids.a), headers={"Range": "bytes=0-99"})
    assert r.status_code == 206
    assert r.headers["Content-Range"] == f"bytes 0-99/{size}" and r.headers["Content-Length"] == "100"
    assert r.data == full[:100]


def test_range_middle_open_ended_and_suffix(lib):
    ids, c, size = lib
    full = c.get(url(ids.a)).data
    r = c.get(url(ids.a), headers={"Range": "bytes=100-199"})
    assert r.status_code == 206 and r.data == full[100:200]
    r = c.get(url(ids.a), headers={"Range": "bytes=500-"})
    assert r.status_code == 206 and r.data == full[500:] and r.headers["Content-Range"] == f"bytes 500-{size - 1}/{size}"
    r = c.get(url(ids.a), headers={"Range": "bytes=-64"})
    assert r.status_code == 206 and r.data == full[-64:]


def test_range_end_beyond_size_is_clamped(lib):
    ids, c, size = lib
    r = c.get(url(ids.a), headers={"Range": f"bytes={size - 10}-{size + 5000}"})
    assert r.status_code == 206 and len(r.data) == 10
    assert r.headers["Content-Range"] == f"bytes {size - 10}-{size - 1}/{size}"
    r = c.get(url(ids.a), headers={"Range": "bytes=0-99999999"})
    assert r.status_code == 206 and len(r.data) == size


def test_range_last_byte_and_single_byte(lib):
    ids, c, size = lib
    r = c.get(url(ids.a), headers={"Range": f"bytes={size - 1}-{size - 1}"})
    assert r.status_code == 206 and len(r.data) == 1
    r = c.get(url(ids.a), headers={"Range": "bytes=0-0"})
    assert r.status_code == 206 and len(r.data) == 1


@pytest.mark.parametrize("rng", ["bytes={size}-", "bytes={big}-{big2}", "bytes=-0"])
def test_unsatisfiable_ranges_are_416(lib, rng):
    ids, c, size = lib
    r = c.get(url(ids.a), headers={"Range": rng.format(size=size, big=size + 1000, big2=size + 2000)})
    assert r.status_code == 416
    assert r.headers.get("Content-Range") == f"bytes */{size}"


@pytest.mark.parametrize("rng", ["bytes=abc", "bytes=5-2", "items=0-5", "bytes=", "bytes=--1", "garbage"])
def test_malformed_ranges_never_crash(lib, rng):
    ids, c, size = lib
    r = c.get(url(ids.a), headers={"Range": rng})
    assert r.status_code in (200, 206, 400, 416)       # ignored or rejected, never a 500
    if r.status_code == 200:
        assert len(r.data) == size


def test_multi_range_does_not_crash(lib):
    ids, c, size = lib
    r = c.get(url(ids.a), headers={"Range": "bytes=0-9,20-29"})
    assert r.status_code in (200, 206, 416)


def test_etag_conditional_requests(lib):
    ids, c, size = lib
    r = c.get(url(ids.a))
    etag = r.headers["ETag"]
    r2 = c.get(url(ids.a), headers={"If-None-Match": etag})
    assert r2.status_code == 304 and r2.data == b""
    assert c.get(url(ids.a), headers={"If-None-Match": '"other"'}).status_code == 200
    # If-Range with matching etag honours the range; stale etag returns the whole body
    ok = c.get(url(ids.a), headers={"Range": "bytes=0-9", "If-Range": etag})
    assert ok.status_code == 206
    stale = c.get(url(ids.a), headers={"Range": "bytes=0-9", "If-Range": '"stale"'})
    assert stale.status_code == 200 and len(stale.data) == size


def test_etag_changes_when_file_changes(app, lib):
    ids, c, size = lib
    e1 = c.get(url(ids.a)).headers["ETag"]
    path = next(app.extensions["gs"].cfg.data.glob(f"library/t{ids.a}.*"))
    with open(path, "ab") as f:
        f.write(b"\0" * 10)
    os.utime(path, (path.stat().st_atime + 5, path.stat().st_mtime + 5))
    assert c.get(url(ids.a)).headers["ETag"] != e1


def test_requires_login(app, seeded):
    assert app.test_client().get(url(seeded.a)).status_code == 401


def test_unknown_track_and_bad_quality(lib):
    ids, c, size = lib
    assert c.get(url(99999)).status_code == 404
    assert c.get(url(ids.a, quality="ultra")).status_code == 400
    assert c.get(url(ids.a, quality="original")).status_code == 200    # falls back to main when no original
    assert c.get("/api/tracks/abc/stream").status_code == 404


def test_draft_and_trashed_tracks_hidden_from_users_visible_to_admin(app, seeded, user_client, admin_client):
    assert user_client.get(url(seeded.draft)).status_code == 404
    assert user_client.get(url(seeded.trashed)).status_code == 404
    assert admin_client.get(url(seeded.draft)).status_code == 200
    assert admin_client.get(url(seeded.trashed)).status_code == 404       # soft-deleted stays hidden for everyone
    app.extensions["gs"].db.x("UPDATE tracks SET status='published', deleted_at=NULL WHERE id=?", (seeded.draft,))
    assert user_client.get(url(seeded.draft)).status_code == 200


def test_missing_audio_row_or_file(app, lib):
    ids, c, size = lib
    tid = seed_track(app, "No audio", "X")
    assert c.get(url(tid)).get_json()["error"] == "no_audio"
    next(app.extensions["gs"].cfg.data.glob(f"library/t{ids.b}.*")).unlink()
    assert c.get(url(ids.b)).status_code == 404


# ------------------------------------------------------------------ path traversal
@pytest.mark.parametrize("evil", ["../../../../etc/passwd", "../gaia.db", "library/../../outside.txt", "/etc/passwd", "library/../../../etc/hostname"])
def test_db_stored_path_cannot_escape_data_dir(app, lib, evil):
    ids, c, size = lib
    app.extensions["gs"].db.x("UPDATE track_files SET path=? WHERE track_id=?", (evil, ids.a))
    r = c.get(url(ids.a))
    assert r.status_code in (400, 404)
    assert b"root:" not in r.data


def test_symlink_escape_blocked(app, lib, tmp_path):
    ids, c, size = lib
    secret = tmp_path / "secret.mp3"
    secret.write_bytes(b"TOP-SECRET")
    link = app.extensions["gs"].cfg.data / "library" / "evil.mp3"
    link.symlink_to(secret)
    app.extensions["gs"].db.x("UPDATE track_files SET path='library/evil.mp3' WHERE track_id=?", (ids.a,))
    r = c.get(url(ids.a))
    assert r.status_code == 400 and b"TOP-SECRET" not in r.data


def test_cover_path_traversal(app, lib):
    ids, c, size = lib
    d = app.extensions["gs"].db
    cid = d.x("INSERT INTO images(kind,path,created_at) VALUES ('cover','../..',0)").lastrowid
    d.x("UPDATE tracks SET cover_id=? WHERE id=?", (cid, ids.a))
    r = c.get(f"/api/covers/{cid}")
    assert r.status_code in (400, 404)
    assert c.get("/api/covers/99999").status_code == 404
    assert c.get("/api/covers/../../etc/passwd").status_code in (404, 400)


def test_url_traversal_attempts_do_not_leak_files(app, lib, tmp_path, monkeypatch):
    ids, c, size = lib
    for p in ("/api/tracks/../../etc/passwd", "/api/%2e%2e/%2e%2e/etc/passwd", "/..%2f..%2fetc/passwd", "/%2e%2e/%2e%2e/etc/passwd",
              "/assets/../../etc/passwd", "/assets/..%2f..%2f..%2fetc%2fpasswd"):
        r = c.get(p)
        assert b"root:" not in r.data, p
        assert r.status_code != 500, p
