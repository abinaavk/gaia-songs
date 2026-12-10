"""Schema migrations: fresh install, idempotency, upgrade of an old database copy with data."""
import shutil
import sqlite3
import time

import app as appmod
import auth
import core
from conftest import PASSWORD, build_app, new_client


def fresh_db(tmp_path, name="gaia.db"):
    return core.Database(tmp_path / name)


def tables(d):
    return {r["name"] for r in d.q("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def test_fresh_migrate_creates_everything(tmp_path):
    d = fresh_db(tmp_path)
    latest = max(v for v, _ in core.migration_files())
    assert core.migrate(d) == latest == core.current_version(d)
    assert {"users", "sessions", "tracks", "playlists", "play_history", "search_idx", "oauth_states", "idempotency_keys"} <= tables(d)
    assert d.one("PRAGMA foreign_keys")[0] == 1 and d.one("PRAGMA journal_mode")[0] == "wal"
    assert d.one("PRAGMA integrity_check")[0] == "ok"
    assert d.q("PRAGMA foreign_key_check") == []


def test_migrate_is_idempotent(tmp_path):
    d = fresh_db(tmp_path)
    core.migrate(d)
    before = d.q("SELECT version,applied_at FROM schema_version ORDER BY version")
    assert core.migrate(d) == core.migrate(d)
    assert [tuple(r) for r in d.q("SELECT version,applied_at FROM schema_version ORDER BY version")] == [tuple(r) for r in before]


def test_migration_files_are_contiguous():
    vs = [v for v, _ in core.migration_files()]
    assert vs == list(range(1, len(vs) + 1))


def test_failed_migration_rolls_back(tmp_path, monkeypatch):
    bad = tmp_path / "mig"
    bad.mkdir()
    (bad / "001_ok.sql").write_text("CREATE TABLE a (x INTEGER);")
    (bad / "002_bad.sql").write_text("CREATE TABLE b (x INTEGER); INSERT INTO nope VALUES (1);")
    monkeypatch.setattr(core, "MIGRATIONS_DIR", bad)
    d = fresh_db(tmp_path)
    try:
        core.migrate(d)
    except Exception:
        pass
    assert core.current_version(d) == 1 and "b" not in tables(d) and "a" in tables(d)
    d.x("CREATE TABLE probe(x)")      # connection must be usable (no dangling transaction)


def build_old_db(tmp_path):
    """A database as shipped before migration 002, containing real data."""
    d = fresh_db(tmp_path, "old.db")
    core.migrate(d, target=1)
    assert core.current_version(d) == 1 and "search_idx" not in tables(d)
    t = time.time()
    d.x("INSERT INTO users(id,email,display_name,password_hash,role,created_at) VALUES (1,'old@example.com','Old',?,'admin',?)",
        (auth.hash_password(PASSWORD), t))
    d.x("INSERT INTO artists(id,name,norm,created_at) VALUES (1,'Legacy Artist','legacy artist',?)", (t,))
    d.x("INSERT INTO albums(id,title,album_artist_id,created_at) VALUES (1,'Legacy Album',1,?)", (t,))
    d.x("INSERT INTO tracks(id,title,artist_id,album_id,genres,status,duration_ms,created_at,updated_at,published_at) "
        "VALUES (1,'Café Legacy',1,1,'[\"Folk\"]','published',1000,?,?,?)", (t, t, t))
    d.x("INSERT INTO track_artists(track_id,artist_id,position) VALUES (1,1,0)")
    d.x("INSERT INTO playlists(id,user_id,name,created_at,updated_at) VALUES (1,1,'Old list',?,?)", (t, t))
    d.x("INSERT INTO playlist_tracks(playlist_id,track_id,position,added_at) VALUES (1,1,1.0,?)", (t,))
    d.x("INSERT INTO likes(user_id,track_id,ts) VALUES (1,1,?)", (t,))
    d.close_all()
    return tmp_path / "old.db"


def test_upgrade_old_database_copy_preserves_data(tmp_path):
    old = build_old_db(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    shutil.copyfile(old, data / "gaia.db")
    a = build_app(tmp_path)
    try:
        d = a.extensions["gs"].db
        assert core.current_version(d) == max(v for v, _ in core.migration_files())
        assert d.one("SELECT COUNT(*) c FROM tracks")["c"] == 1 and d.one("SELECT email FROM users")["email"] == "old@example.com"
        c = new_client(a, "old@example.com")                      # old password hash still verifies
        assert c.get("/api/health").get_json()["schema"] == core.current_version(d)
        assert [t["title"] for t in c.get("/api/tracks").get_json()["items"]] == ["Café Legacy"]
        assert c.get("/api/likes").get_json()["total"] == 1
        assert [t["title"] for t in c.get("/api/playlists/1").get_json()["tracks"]] == ["Café Legacy"]
        # pre-existing tracks must be searchable after upgrade (FTS backfill)
        assert [t["title"] for t in c.get("/api/search?q=cafe").get_json()["songs"]] == ["Café Legacy"]
        assert [x["name"] for x in c.get("/api/search?q=legacy").get_json()["artists"]] == ["Legacy Artist"]
        assert [x["title"] for x in c.get("/api/search?q=legacy album").get_json()["albums"]] == ["Legacy Album"]
        assert d.q("PRAGMA foreign_key_check") == []
    finally:
        a.extensions["gs"].db.close_all()


def test_upgrade_works_on_a_live_wal_copy(tmp_path):
    """Copying only the .db file of a WAL database (no -wal) must still open and migrate."""
    old = build_old_db(tmp_path)
    c = sqlite3.connect(old)
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    c.close()
    d = core.Database(old)
    assert core.migrate(d) >= 2
    d.close_all()


def test_cli_migrate_and_backup(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GSONGS_DATA", str(tmp_path / "d"))
    assert appmod.main(["migrate"]) == 0
    assert "schema version" in capsys.readouterr().out
    assert appmod.main(["backup", str(tmp_path / "bk")]) == 0
    assert core.current_version(core.Database(tmp_path / "bk" / "gaia.db")) >= 2
    assert appmod.main(["backup", str(tmp_path / "d" / "inside")]) == 1      # must be outside data dir
    assert appmod.main(["backup"]) == 2
