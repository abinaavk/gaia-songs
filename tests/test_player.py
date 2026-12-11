"""Devices, transfer, remote commands, offline takeover and position drift with simulated devices."""
import queue

import pytest

import core
import player_state as ps
from conftest import add_user, login, new_client, seed_track


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


@pytest.fixture()
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(core, "_clock", c)
    return c


@pytest.fixture()
def world(app, clock):
    uid = add_user(app, "user@example.com")
    c = new_client(app, "user@example.com")
    ids = [seed_track(app, f"Song {i}", "Band", duration_ms=240_000) for i in range(5)]
    return app, c, uid, ids


def reg(c, name, typ="web", did=None):
    body = {"name": name, "type": typ}
    if did:
        body["id"] = did
    r = c.post("/api/devices/register", json=body)
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()["device_id"]


def cmd(c, dev, name, expect=200, **args):
    r = c.post("/api/player/command", json={"device_id": dev, "cmd": name, **args})
    assert r.status_code == expect, (name, r.get_json())
    return r.get_json()


def state(c):
    return c.get("/api/player/state").get_json()


def hb(c, dev, **body):
    r = c.post(f"/api/devices/{dev}/heartbeat", json=body)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


# ------------------------------------------------------------------ devices
def test_register_and_list_devices(world):
    app, c, uid, ids = world
    a = reg(c, "Laptop", "desktop")
    b = reg(c, "Phone", "mobile")
    assert a != b
    devs = c.get("/api/devices").get_json()
    assert {(d["name"], d["type"]) for d in devs} == {("Laptop", "desktop"), ("Phone", "mobile")}
    assert all(d["online"] for d in devs) and not any(d["active"] for d in devs)
    assert reg(c, "Laptop renamed", "desktop", did=a) == a            # idempotent re-register keeps id
    assert len(c.get("/api/devices").get_json()) == 2


def test_register_chosen_id_and_invalid_type_and_name_fallback(world):
    app, c, uid, ids = world
    did = reg(c, "", "toaster", did="my-device-0001")
    assert did == "my-device-0001"
    d = c.get("/api/devices").get_json()[0]
    assert d["name"] == "Unnamed device" and d["type"] == "other"
    assert reg(c, "x", did="../etc") != "../etc"                       # unsafe ids replaced


def test_rename_and_delete_device(world):
    app, c, uid, ids = world
    a = reg(c, "Laptop")
    assert c.patch(f"/api/devices/{a}", json={"name": "Desk"}).status_code == 200
    assert c.get("/api/devices").get_json()[0]["name"] == "Desk"
    assert c.patch("/api/devices/nonexistent", json={"name": "x"}).status_code == 404
    cmd(c, a, "play", track_ids=ids[:2])
    assert state(c)["active_device_id"] == a
    assert c.delete(f"/api/devices/{a}").status_code == 200
    st = state(c)
    assert st["active_device_id"] is None and st["is_playing"] is False and st["devices"] == []


def test_device_limit(world):
    app, c, uid, ids = world
    for i in range(ps.MAX_DEVICES):
        reg(c, f"d{i}")
    assert c.post("/api/devices/register", json={"name": "one too many"}).status_code == 429


def test_full_device_list_makes_room_for_a_new_tab(world, clock):
    app, c, uid, ids = world
    first = [reg(c, f"d{i}") for i in range(ps.MAX_DEVICES)]
    cmd(c, first[0], "play", track_ids=ids[:2])            # the active device must survive
    clock.advance(ps.DEVICE_TIMEOUT + 60)
    hb(c, first[0])
    new = reg(c, "new tab")                                  # the oldest offline device makes room
    have = {d["id"] for d in state(c)["devices"]}
    assert new in have and first[0] in have and len(have) == ps.MAX_DEVICES
    assert first[1] not in have


def test_long_unseen_devices_are_forgotten(world, clock):
    app, c, uid, ids = world
    old = reg(c, "old laptop")
    clock.advance(ps.STALE_DEVICE_S + 10)
    reg(c, "phone")
    assert old not in {d["id"] for d in state(c)["devices"]}


def test_command_requires_registered_device(world):
    app, c, uid, ids = world
    assert cmd(c, "nope", "pause", expect=400)["error"] == "unknown_device"
    assert cmd(c, None, "pause", expect=400)["error"] == "unknown_device"
    a = reg(c, "A")
    assert cmd(c, a, "explode", expect=400)["error"] == "bad_command"
    assert c.post("/api/player/command", json={"device_id": a}).status_code == 422


# ------------------------------------------------------------------ basic playback + queue
def test_play_pause_resume_seek_volume_repeat_shuffle(world, clock):
    app, c, uid, ids = world
    a = reg(c, "A")
    st = cmd(c, a, "play", track_ids=ids)
    assert st["active_device_id"] == a and st["is_playing"] and st["track"]["id"] == ids[0] and len(st["queue"]) == 5
    clock.advance(10)
    assert abs(state(c)["position_ms"] - 10_000) < 50
    st = cmd(c, a, "pause")
    assert not st["is_playing"] and abs(st["position_ms"] - 10_000) < 50
    clock.advance(30)
    assert abs(state(c)["position_ms"] - 10_000) < 50                  # paused: no movement
    st = cmd(c, a, "resume")
    assert st["is_playing"]
    st = cmd(c, a, "seek", position_ms=100_000)
    assert st["position_ms"] == 100_000
    cmd(c, a, "seek", position_ms=-5, expect=422)
    assert cmd(c, a, "volume", value=33)["volume"] == 33
    cmd(c, a, "volume", value=101, expect=422)
    assert cmd(c, a, "repeat", value="all")["repeat"] == "all"
    cmd(c, a, "repeat", value="sometimes", expect=422)
    assert cmd(c, a, "shuffle", value=True)["shuffle"] is True
    st = state(c)
    assert sorted(i["track"]["id"] for i in st["queue"]) == sorted(ids) and st["track"]["id"] == ids[0]


def test_position_clamped_to_duration(world, clock):
    app, c, uid, ids = world
    a = reg(c, "A")
    short = seed_track(app, "Short", "Band", duration_ms=5000)
    cmd(c, a, "play", track_ids=[short])
    clock.advance(10)
    assert state(c)["position_ms"] == 5000


def test_next_prev_and_repeat_modes(world, clock):
    app, c, uid, ids = world
    a = reg(c, "A")
    cmd(c, a, "play", track_ids=ids[:3])
    assert cmd(c, a, "next")["track"]["id"] == ids[1]
    assert cmd(c, a, "next")["track"]["id"] == ids[2]
    st = cmd(c, a, "next")                                              # end of queue, repeat off
    assert not st["is_playing"]
    cmd(c, a, "repeat", value="all")
    st = cmd(c, a, "play", track_ids=ids[:3], index=2)
    assert cmd(c, a, "next")["track"]["id"] == ids[0]                   # wraps
    clock.advance(1)
    assert cmd(c, a, "prev")["track"]["id"] == ids[2]                   # <3s -> previous (wrap)
    clock.advance(10)
    st = cmd(c, a, "prev")
    assert st["track"]["id"] == ids[2] and st["position_ms"] < 100      # >3s -> restart


def test_report_ended_advances_and_repeat_one_loops(world, clock):
    app, c, uid, ids = world
    a = reg(c, "A")
    cmd(c, a, "play", track_ids=ids[:2])
    st = cmd(c, a, "report", track_id=ids[0], ended=True)
    assert st["track"]["id"] == ids[1]
    cmd(c, a, "repeat", value="one")
    st = cmd(c, a, "report", track_id=ids[1], ended=True)
    assert st["track"]["id"] == ids[1] and st["is_playing"]
    # stale report for a track that is no longer current is ignored
    v = state(c)["version"]
    cmd(c, a, "report", track_id=ids[0], ended=True)
    assert state(c)["track"]["id"] == ids[1] and state(c)["version"] == v


def test_queue_add_next_remove_move_clear(world):
    app, c, uid, ids = world
    a = reg(c, "A")
    cmd(c, a, "play", track_ids=ids[:2])
    st = cmd(c, a, "queue_add", track_ids=[ids[3]])   # user-queued tracks go before the rest of the context
    assert [q["track"]["id"] for q in st["queue"]] == [ids[0], ids[3], ids[1]]
    st = cmd(c, a, "queue_add", track_ids=[ids[4]])   # ...after earlier queued ones
    assert [q["track"]["id"] for q in st["queue"]] == [ids[0], ids[3], ids[4], ids[1]]
    st = cmd(c, a, "queue_add", track_ids=[ids[2]], next=True)   # play next goes first
    assert [q["track"]["id"] for q in st["queue"]] == [ids[0], ids[2], ids[3], ids[4], ids[1]]
    assert st["queue"][1]["source"] == "queue"
    qids = [q["qid"] for q in st["queue"]]
    assert len(set(qids)) == 5
    st = cmd(c, a, "queue_move", qid=qids[4], to_index=0)
    assert [q["track"]["id"] for q in st["queue"]][0] == ids[1] and st["track"]["id"] == ids[0]   # current preserved
    st = cmd(c, a, "queue_remove", qid=qids[1])
    assert ids[2] not in [q["track"]["id"] for q in st["queue"]]
    cmd(c, a, "queue_remove", qid=99999, expect=404)
    st = cmd(c, a, "queue_clear")
    assert [q["track"]["id"] for q in st["queue"]] == [ids[0]]


def test_queue_removing_current_track_stops_at_end(world):
    app, c, uid, ids = world
    a = reg(c, "A")
    st = cmd(c, a, "play", track_ids=ids[:1])
    st = cmd(c, a, "queue_remove", qid=st["queue"][0]["qid"])
    assert st["queue"] == [] and st["track"] is None and st["queue_index"] == -1 and not st["is_playing"]


def test_queue_rejects_drafts_unknown_and_overflow(world, app):
    app, c, uid, ids = world
    draft = seed_track(app, "Draft", "Band", status="pending")
    a = reg(c, "A")
    cmd(c, a, "play", track_ids=[draft], expect=404)
    cmd(c, a, "play", track_ids=[], expect=422)
    cmd(c, a, "play", track_ids=[ids[0]])
    cmd(c, a, "queue_add", track_ids=[draft, 99999], expect=404)
    st = cmd(c, a, "queue_add", track_ids=[draft, ids[1]])
    assert [q["track"]["id"] for q in st["queue"]] == [ids[0], ids[1]]
    core.set_setting(app.extensions["gs"].db, "max_queue", 2)
    cmd(c, a, "queue_add", track_ids=[ids[2]], expect=422)


def test_play_context_album_and_likes(world, app):
    app, c, uid, ids = world
    t1 = seed_track(app, "A1", "Band", "Album X", track_no=1)
    t2 = seed_track(app, "A2", "Band", "Album X", track_no=2)
    al = app.extensions["gs"].db.one("SELECT id FROM albums")["id"]
    a = reg(c, "A")
    st = cmd(c, a, "play", context={"type": "album", "id": al}, index=1)
    assert [q["track"]["id"] for q in st["queue"]] == [t1, t2] and st["track"]["id"] == t2
    assert st["context"]["type"] == "album" and st["context"]["title"] == "Album X"
    cmd(c, a, "play", context={"type": "nonsense", "id": 1}, expect=400)
    c.post(f"/api/tracks/{ids[2]}/like")
    st = cmd(c, a, "play", context={"type": "likes"})
    assert [q["track"]["id"] for q in st["queue"]] == [ids[2]]


# ------------------------------------------------------------------ transfer / remote control
def test_transfer_preserves_position_drift_under_1s(world, clock):
    """Two simulated devices hand playback back and forth; server position never drifts >1s from true elapsed."""
    app, c, uid, ids = world
    a, b = reg(c, "Laptop"), reg(c, "Phone")
    cmd(c, a, "play", track_ids=ids)
    true_pos = 0.0
    active, other = a, b
    for step in range(6):
        dt = 7.3 + step
        clock.advance(dt)
        true_pos += dt * 1000
        st = state(c)
        assert abs(st["position_ms"] - true_pos) < 1000, (step, st["position_ms"], true_pos)
        # active device reports its (slightly jittery) player position as a heartbeat
        hb(c, active, position_ms=int(true_pos + 120), playing=True)
        st = cmd(c, other, "transfer", target_device_id=other)          # remote hands over to the *other* device
        assert st["active_device_id"] == other and st["is_playing"]
        assert abs(st["position_ms"] - true_pos) < 1000
        active, other = other, active
    clock.advance(4)
    true_pos += 4000
    assert abs(state(c)["position_ms"] - true_pos) < 1000
    ev = [e["type"] for e in c.get("/api/activity?type=device_transfer").get_json()]
    assert ev.count("device_transfer") == 6


def test_transfer_to_offline_or_foreign_device_rejected(world, clock):
    app, c, uid, ids = world
    a, b = reg(c, "A"), reg(c, "B")
    cmd(c, a, "play", track_ids=ids)
    clock.advance(30)
    hb(c, a)
    r = cmd(c, a, "transfer", target_device_id=b, expect=409)
    assert r["error"] == "device_offline"
    cmd(c, a, "transfer", target_device_id="ghost-device", expect=404)
    cmd(c, a, "transfer", expect=422)
    other = new_client(app, "other@example.com")
    od = reg(other, "Others")
    cmd(c, a, "transfer", target_device_id=od, expect=404)


def test_remote_commands_control_active_device(world, clock):
    app, c, uid, ids = world
    gs = app.extensions["gs"]
    a, b = reg(c, "Speaker", "speaker"), reg(c, "Phone", "mobile")
    sub_a = gs.hub.subscribe(uid, a)
    sub_b = gs.hub.subscribe(uid, b)
    cmd(c, a, "play", track_ids=ids)
    while not sub_a.q.empty():
        sub_a.q.get_nowait()
    while not sub_b.q.empty():
        sub_b.q.get_nowait()
    clock.advance(5)
    st = cmd(c, b, "pause")                                             # phone (not active) acts as remote
    assert not st["is_playing"] and st["active_device_id"] == a
    evs_a = []
    while not sub_a.q.empty():
        evs_a.append(sub_a.q.get_nowait())
    names = [e for e, _ in evs_a]
    assert "state" in names and "device_command" in names
    dc = next(d for e, d in evs_a if e == "device_command")
    assert dc["cmd"] == "pause" and dc["from_device_id"] == b
    evs_b = []
    while not sub_b.q.empty():
        evs_b.append(sub_b.q.get_nowait())
    assert "state" in [e for e, _ in evs_b] and "device_command" not in [e for e, _ in evs_b]   # targeted only at active device
    cmd(c, b, "next")
    cmd(c, b, "volume", value=20)
    assert state(c)["volume"] == 20 and state(c)["track"]["id"] == ids[1]
    types = [e["type"] for e in c.get("/api/activity").get_json()]
    assert types.count("remote_command") == 3
    gs.hub.unsubscribe(sub_a)
    gs.hub.unsubscribe(sub_b)


def test_per_device_volume_only_changes_target(world):
    app, c, uid, ids = world
    a, b = reg(c, "A"), reg(c, "B")
    cmd(c, a, "play", track_ids=ids)
    cmd(c, a, "volume", value=10, target_device_id=b)
    devs = {d["id"]: d for d in state(c)["devices"]}
    assert devs[b]["volume"] == 10 and devs[a]["volume"] == 80
    assert state(c)["volume"] == 80


# ------------------------------------------------------------------ offline takeover
def test_active_device_timeout_pauses_and_unsets(world, clock):
    app, c, uid, ids = world
    a, b = reg(c, "A"), reg(c, "B")
    cmd(c, a, "play", track_ids=ids)
    clock.advance(5)
    hb(c, a, position_ms=5000, playing=True)
    clock.advance(ps.DEVICE_TIMEOUT + 10)
    hb(c, b)                                                            # b stays alive, a is silent
    st = state(c)
    assert st["active_device_id"] is None and st["is_playing"] is False
    assert abs(st["position_ms"] - 5000) < 1000                         # frozen at the last sign of life
    devs = {d["id"]: d for d in st["devices"]}
    assert devs[a]["online"] is False and devs[b]["online"] is True


def test_offline_takeover_resumes_from_last_position(world, clock):
    app, c, uid, ids = world
    a, b = reg(c, "A"), reg(c, "B")
    cmd(c, a, "play", track_ids=ids)
    clock.advance(12)
    hb(c, a, position_ms=12_000, playing=True)
    clock.advance(60)                                                   # A dies (laptop lid closed)
    st = state(c)
    assert st["active_device_id"] is None and abs(st["position_ms"] - 12_000) < 1000
    st = cmd(c, b, "resume")                                            # B takes over
    assert st["active_device_id"] == b and st["is_playing"] and st["track"]["id"] == ids[0]
    assert abs(st["position_ms"] - 12_000) < 1000
    clock.advance(3)
    assert abs(state(c)["position_ms"] - 15_000) < 1000


def test_reaper_sweeps_timeouts_without_requests(world, clock):
    app, c, uid, ids = world
    a = reg(c, "A")
    cmd(c, a, "play", track_ids=ids)
    clock.advance(ps.DEVICE_TIMEOUT + 1)
    assert ps.reap_all(app.extensions["gs"]) == 1
    assert ps.reap_all(app.extensions["gs"]) == 0
    assert state(c)["active_device_id"] is None


def test_heartbeat_drift_threshold_controls_broadcast(world, clock):
    app, c, uid, ids = world
    gs = app.extensions["gs"]
    a = reg(c, "A")
    cmd(c, a, "play", track_ids=ids)
    sub = gs.hub.subscribe(uid, a)
    clock.advance(10)
    hb(c, a, position_ms=10_300, playing=True)                          # 300ms jitter: absorbed silently
    assert sub.q.empty()
    clock.advance(10)
    hb(c, a, position_ms=60_000, playing=True)                          # user scrubbed locally: broadcast
    assert not sub.q.empty()
    assert abs(state(c)["position_ms"] - 60_000) < 50
    gs.hub.unsubscribe(sub)


def test_heartbeat_unknown_or_foreign_device(world):
    app, c, uid, ids = world
    assert c.post("/api/devices/nope/heartbeat", json={}).status_code == 404
    other = new_client(app, "other@example.com")
    od = reg(other, "O")
    assert c.post(f"/api/devices/{od}/heartbeat", json={}).status_code == 404
    assert c.delete(f"/api/devices/{od}").status_code == 404


def test_non_active_heartbeat_does_not_move_position(world, clock):
    app, c, uid, ids = world
    a, b = reg(c, "A"), reg(c, "B")
    cmd(c, a, "play", track_ids=ids)
    clock.advance(5)
    hb(c, b, position_ms=999_999, playing=False)
    assert abs(state(c)["position_ms"] - 5000) < 100 and state(c)["is_playing"]


# ------------------------------------------------------------------ SSE
def test_realtime_stream_sends_initial_state_and_requires_known_device(world):
    app, c, uid, ids = world
    assert c.get("/api/realtime").status_code == 404
    assert c.get("/api/realtime?device_id=ghost").status_code == 404
    a = reg(c, "A")
    r = c.get(f"/api/realtime?device_id={a}", buffered=False)
    assert r.status_code == 200 and r.mimetype == "text/event-stream"
    it = iter(r.response)
    first = b"".join([next(it), next(it), next(it)]).decode()
    assert "event: state" in first and "event: devices" in first
    assert app.extensions["gs"].hub.connected_devices(uid) == {a}
    cmd(c, a, "play", track_ids=ids)
    chunk = next(it).decode()
    assert "event: state" in chunk
    r.close()
    assert app.extensions["gs"].hub.connected_devices(uid) == set()


def test_other_users_do_not_receive_my_events(world):
    app, c, uid, ids = world
    gs = app.extensions["gs"]
    ouid = add_user(app, "other@example.com")
    sub_other = gs.hub.subscribe(ouid, "whatever")
    a = reg(c, "A")
    cmd(c, a, "play", track_ids=ids)
    assert sub_other.q.empty()
    gs.hub.unsubscribe(sub_other)
