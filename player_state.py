"""Realtime player: devices, SSE pub/sub, authoritative per-user playback state, transfer + remote control."""
from __future__ import annotations

import queue
import random
import re
import threading
import uuid

import core
from core import ApiError, jdump, jload, now

DEVICE_TIMEOUT = 20.0     # active device without heartbeat for this long -> pause + unset
DRIFT_MS = 1500           # accepted divergence between server-extrapolated and reported position
MAX_DEVICES = 50
STALE_DEVICE_S = 14 * 86400   # devices unseen this long are forgotten when a new one registers
DEVICE_TYPES = ("web", "mobile", "desktop", "tv", "speaker", "other")


# --------------------------------------------------------------------------- pub/sub
class Sub:
    def __init__(self, uid, device_id):
        self.uid, self.device_id = uid, device_id
        self.q: queue.Queue = queue.Queue(maxsize=500)
        self.closed = False


class Hub:
    def __init__(self):
        self.lock = threading.Lock()
        self.subs: dict[int, list[Sub]] = {}

    def subscribe(self, uid, device_id) -> Sub:
        s = Sub(uid, device_id)
        with self.lock:
            self.subs.setdefault(uid, []).append(s)
        return s

    def unsubscribe(self, s: Sub):
        s.closed = True
        with self.lock:
            lst = self.subs.get(s.uid, [])
            if s in lst:
                lst.remove(s)
            if not lst:
                self.subs.pop(s.uid, None)

    def publish(self, uid, event, data, device_id=None):
        with self.lock:
            targets = list(self.subs.get(uid, []))
        for s in targets:
            if device_id is not None and s.device_id != device_id:
                continue
            try:
                s.q.put_nowait((event, data))
            except queue.Full:
                s.closed = True

    def connected_devices(self, uid) -> set:
        with self.lock:
            return {s.device_id for s in self.subs.get(uid, []) if not s.closed}


_locks: dict[int, threading.RLock] = {}
_locks_guard = threading.Lock()


def user_lock(uid) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault(uid, threading.RLock())


# --------------------------------------------------------------------------- persistence
def load(gs, uid) -> dict:
    d = gs.db
    d.x("INSERT OR IGNORE INTO playback_state(user_id) VALUES (?)", (uid,))
    d.x("INSERT OR IGNORE INTO queue_state(user_id) VALUES (?)", (uid,))
    p = d.one("SELECT * FROM playback_state WHERE user_id=?", (uid,))
    q = d.one("SELECT * FROM queue_state WHERE user_id=?", (uid,))
    return {
        "active": p["active_device_id"], "idx": p["queue_index"], "pos": p["position_ms"], "ts": p["server_ts"] or now(),
        "playing": bool(p["is_playing"]), "volume": p["volume"], "shuffle": bool(p["shuffle"]), "repeat": p["repeat"],
        "context": jload(p["context"]), "version": p["version"],
        "queue": jload(q["items"], []), "next_qid": q["next_qid"],
    }


def save(gs, uid, st):
    d = gs.db
    with d.tx():
        d.x("""UPDATE playback_state SET active_device_id=?, queue_index=?, position_ms=?, server_ts=?, is_playing=?, volume=?,
               shuffle=?, repeat=?, context=?, version=? WHERE user_id=?""",
            (st["active"], st["idx"], int(st["pos"]), st["ts"], int(st["playing"]), st["volume"], int(st["shuffle"]),
             st["repeat"], jdump(st["context"]) if st["context"] else None, st["version"], uid))
        d.x("UPDATE queue_state SET items=?, next_qid=? WHERE user_id=?", (jdump(st["queue"]), st["next_qid"], uid))


def current_item(st):
    if 0 <= st["idx"] < len(st["queue"]):
        return st["queue"][st["idx"]]
    return None


def _duration(gs, track_id):
    if not track_id:
        return None
    r = gs.db.one("SELECT duration_ms FROM tracks WHERE id=?", (track_id,))
    return r["duration_ms"] if r else None


def live_position(st, t, gs=None) -> int:
    pos = st["pos"]
    if st["playing"]:
        pos += (t - st["ts"]) * 1000
    pos = max(0, int(pos))
    if gs is not None:
        it = current_item(st)
        dur = _duration(gs, it["track_id"]) if it else None
        if dur:
            pos = min(pos, dur)
    return pos


def _device(gs, uid, did):
    if not did:
        return None
    return gs.db.one("SELECT * FROM devices WHERE id=? AND user_id=?", (did, uid))


def is_online(gs, row, t, connected=()) -> bool:
    return bool(row and (t - row["last_seen"] <= DEVICE_TIMEOUT or row["id"] in connected))


def check_timeout(gs, uid, st, t) -> bool:
    """If the active device went silent, pause and unset it. Returns True if state changed."""
    if not st["active"]:
        return False
    dev = _device(gs, uid, st["active"])
    if dev and t - dev["last_seen"] <= DEVICE_TIMEOUT:
        return False
    last = dev["last_seen"] if dev else t
    st["pos"] = live_position(st, min(t, max(last, st["ts"])), gs)
    st["playing"] = False
    gone = dev["name"] if dev else "Device"
    st["active"] = None
    st["ts"] = t
    st["version"] += 1
    gs.hub.publish(uid, "toast", {"message": f"{gone} went offline; playback paused.", "kind": "warning"})
    return True


# --------------------------------------------------------------------------- serialization
def devices_out(gs, uid, st, t) -> list[dict]:
    conn = gs.hub.connected_devices(uid)
    out = []
    for r in gs.db.q("SELECT * FROM devices WHERE user_id=? ORDER BY created_at", (uid,)):
        out.append({"id": r["id"], "name": r["name"], "type": r["type"], "online": is_online(gs, r, t, conn),
                    "volume": r["volume"], "active": r["id"] == st["active"]})
    return out


def state_out(gs, uid, st, t=None, is_admin=False) -> dict:
    t = t or now()
    ids = [i["track_id"] for i in st["queue"]]
    tmap = {x["id"]: x for x in core.tracks_by_ids(gs.db, list(dict.fromkeys(ids)), uid, is_admin)}
    queue_out, new_idx = [], 0
    cur = current_item(st)
    for i, it in enumerate(st["queue"]):
        tr = tmap.get(it["track_id"])
        if not tr:
            continue
        if i == st["idx"]:
            new_idx = len(queue_out)
        queue_out.append({"qid": it["qid"], "track": tr, "source": it.get("source", "context")})
    track = tmap.get(cur["track_id"]) if cur else None
    if cur and not track:
        new_idx = min(new_idx, max(0, len(queue_out) - 1))
    return {
        "active_device_id": st["active"], "track": track,
        "position_ms": live_position(st, t, gs) if track else 0, "server_ts": t,
        "is_playing": bool(st["playing"] and track), "volume": st["volume"], "shuffle": st["shuffle"], "repeat": st["repeat"],
        "queue": queue_out, "queue_index": new_idx if queue_out else -1, "context": st["context"],
        "devices": devices_out(gs, uid, st, t), "version": st["version"],
    }


def _user_admin(gs, uid) -> bool:
    r = gs.db.one("SELECT role FROM users WHERE id=?", (uid,))
    return bool(r and r["role"] == "admin")


def broadcast(gs, uid, st):
    t = now()
    gs.hub.publish(uid, "state", state_out(gs, uid, st, t, _user_admin(gs, uid)))


def broadcast_devices(gs, uid, st=None):
    st = st or load(gs, uid)
    gs.hub.publish(uid, "devices", devices_out(gs, uid, st, now()))


def get_state(gs, uid, is_admin=False) -> dict:
    with user_lock(uid):
        t = now()
        st = load(gs, uid)
        if check_timeout(gs, uid, st, t):
            save(gs, uid, st)
            broadcast(gs, uid, st)
            broadcast_devices(gs, uid, st)
        return state_out(gs, uid, st, t, is_admin)


def reap_all(gs) -> int:
    n = 0
    for r in gs.db.q("SELECT user_id FROM playback_state WHERE active_device_id IS NOT NULL"):
        uid = r["user_id"]
        with user_lock(uid):
            st = load(gs, uid)
            if check_timeout(gs, uid, st, now()):
                save(gs, uid, st)
                broadcast(gs, uid, st)
                broadcast_devices(gs, uid, st)
                n += 1
    return n


# --------------------------------------------------------------------------- devices
_DEV_ID = re.compile(r"^[A-Za-z0-9_\-]{8,64}$")


def _prune_devices(gs, uid, t):
    """Forget devices that have not been seen for a long time, and make room when the list is full.

    Every browser tab, private window and reinstalled app registers a device, so without this the list
    fills up and new tabs could no longer start the player. Online and active devices are never removed."""
    d = gs.db
    conn = gs.hub.connected_devices(uid)
    active = (d.one("SELECT active_device_id a FROM playback_state WHERE user_id=?", (uid,)) or {"a": None})["a"]
    rows = d.q("SELECT id,last_seen FROM devices WHERE user_id=? ORDER BY last_seen", (uid,))
    gone = [r["id"] for r in rows if r["id"] != active and r["id"] not in conn and t - r["last_seen"] > STALE_DEVICE_S]
    room = len(rows) - len(gone) - (MAX_DEVICES - 1)
    if room > 0:
        for r in rows:
            if room <= 0:
                break
            if r["id"] in gone or r["id"] == active or r["id"] in conn or t - r["last_seen"] <= DEVICE_TIMEOUT:
                continue
            gone.append(r["id"])
            room -= 1
    for did in gone:
        d.x("DELETE FROM devices WHERE id=? AND user_id=?", (did, uid))


def register_device(gs, uid, did, name, typ) -> str:
    d = gs.db
    name = core.clean_str(name, 60) or "Unnamed device"
    typ = typ if typ in DEVICE_TYPES else "other"
    t = now()
    row = d.one("SELECT * FROM devices WHERE id=?", (did,)) if did and _DEV_ID.match(str(did)) else None
    if row and row["user_id"] == uid:
        d.x("UPDATE devices SET name=?, type=?, last_seen=? WHERE id=?", (name, typ, t, did))
        dev_id = did
    else:
        _prune_devices(gs, uid, t)
        if d.one("SELECT COUNT(*) c FROM devices WHERE user_id=?", (uid,))["c"] >= MAX_DEVICES:
            raise ApiError(429, "too_many_devices", "Device limit reached; remove unused devices.")
        dev_id = did if (did and _DEV_ID.match(str(did)) and not row) else uuid.uuid4().hex
        d.x("INSERT INTO devices(id,user_id,name,type,last_seen,created_at) VALUES (?,?,?,?,?,?)", (dev_id, uid, name, typ, t, t))
    broadcast_devices(gs, uid)
    return dev_id


def rename_device(gs, uid, did, name):
    if not _device(gs, uid, did):
        raise ApiError(404, "not_found", "Device not found.")
    gs.db.x("UPDATE devices SET name=? WHERE id=?", (core.clean_str(name, 60) or "Unnamed device", did))
    broadcast_devices(gs, uid)


def delete_device(gs, uid, did):
    with user_lock(uid):
        if not _device(gs, uid, did):
            raise ApiError(404, "not_found", "Device not found.")
        st = load(gs, uid)
        if st["active"] == did:
            t = now()
            st["pos"] = live_position(st, t, gs)
            st["playing"], st["active"], st["ts"] = False, None, t
            st["version"] += 1
            save(gs, uid, st)
            broadcast(gs, uid, st)
        gs.db.x("DELETE FROM devices WHERE id=?", (did,))
        broadcast_devices(gs, uid, st)


def heartbeat(gs, uid, did, pos=None, playing=None) -> dict:
    with user_lock(uid):
        dev = _device(gs, uid, did)
        if not dev:
            raise ApiError(404, "unknown_device", "Device is not registered; call /api/devices/register.")
        t = now()
        was_online = t - dev["last_seen"] <= DEVICE_TIMEOUT
        gs.db.x("UPDATE devices SET last_seen=? WHERE id=?", (t, did))
        st = load(gs, uid)
        changed = False
        if st["active"] == did and (pos is not None or playing is not None):
            changed = _apply_report(gs, st, t, pos, playing)
            save(gs, uid, st)
            if changed:
                broadcast(gs, uid, st)
        elif st["active"] and st["active"] != did:
            if check_timeout(gs, uid, st, t):   # someone else's stale active gets reaped opportunistically
                save(gs, uid, st)
                broadcast(gs, uid, st)
        if not was_online:
            broadcast_devices(gs, uid, st)
        return {"ok": True, "active": st["active"] == did}


def _apply_report(gs, st, t, pos, playing) -> bool:
    """Adopt a device-reported position/playing flag. Returns True when clients should be notified."""
    changed = False
    if pos is not None:
        live = live_position(st, t)
        if abs(int(pos) - live) > DRIFT_MS:
            changed = True
        st["pos"] = max(0, int(pos))
        st["ts"] = t
    if playing is not None and bool(playing) != st["playing"]:
        if pos is None:
            st["pos"] = live_position(st, t)
            st["ts"] = t
        st["playing"] = bool(playing)
        changed = True
    elif pos is not None:
        st["ts"] = t
    if changed:
        st["version"] += 1
    return changed


# --------------------------------------------------------------------------- queue helpers
def _new_item(st, track_id, source):
    it = {"qid": st["next_qid"], "track_id": int(track_id), "source": source}
    st["next_qid"] += 1
    return it


def _visible_ids(gs, uid, ids, admin) -> list[int]:
    ids = [int(i) for i in ids if str(i).lstrip("-").isdigit()]
    if not ids:
        return []
    out = set()
    for i in range(0, len(ids), 500):
        ch = ids[i:i + 500]
        ph = ",".join("?" * len(ch))
        out.update(r["id"] for r in gs.db.q(f"SELECT t.id FROM tracks t WHERE t.id IN ({ph}) AND {core.visible_sql(admin)}", ch))
    return [i for i in ids if i in out]


def resolve_context(gs, uid, admin, ctx: dict):
    from routes import library, playlists
    typ, cid = ctx.get("type"), ctx.get("id")
    d = gs.db
    vis = core.visible_sql(admin)
    if typ == "album":
        rows = d.q(f"SELECT t.id FROM tracks t WHERE t.album_id=? AND {vis} ORDER BY IFNULL(t.disc_no,1), IFNULL(t.track_no,9999), t.id", (core.to_int(cid, -1),))
        title = (d.one("SELECT title FROM albums WHERE id=?", (core.to_int(cid, -1),)) or {"title": "Album"})["title"]
    elif typ == "artist":
        rows = d.q(f"SELECT t.id FROM tracks t JOIN track_artists ta ON ta.track_id=t.id WHERE ta.artist_id=? AND {vis} "
                   "ORDER BY t.album_id, IFNULL(t.disc_no,1), IFNULL(t.track_no,9999), t.id", (core.to_int(cid, -1),))
        title = (d.one("SELECT name FROM artists WHERE id=?", (core.to_int(cid, -1),)) or {"name": "Artist"})["name"]
    elif typ == "playlist":
        ids, title = playlists.playlist_track_ids(gs, uid, core.to_int(cid, -1), admin)
        return ids, title
    elif typ == "likes":
        rows = d.q(f"SELECT t.id FROM likes l JOIN tracks t ON t.id=l.track_id WHERE l.user_id=? AND {vis} ORDER BY l.ts DESC", (uid,))
        title = "Liked Songs"
    elif typ == "genre":
        rows = d.q(f"SELECT t.id FROM tracks t WHERE EXISTS (SELECT 1 FROM json_each(t.genres) g WHERE g.value=? COLLATE NOCASE) AND {vis} ORDER BY t.title COLLATE NOCASE", (str(cid),))
        title = str(cid)
    elif typ == "mix":
        ids, title = library.mix_track_ids(gs, uid, str(cid), admin)
        return ids, title
    elif typ == "library":
        rows = d.q(f"SELECT t.id FROM tracks t WHERE {vis} ORDER BY t.title COLLATE NOCASE LIMIT 2000")
        title = "Library"
    else:
        raise ApiError(400, "bad_context", "Unknown context type.")
    return [r["id"] for r in rows], title


def _goto(st, idx, t, play=True):
    st["idx"] = idx
    st["pos"] = 0
    st["ts"] = t
    st["playing"] = play


def _advance(st, t, natural=False):
    """Move to the next track honouring repeat. natural=True when the track ended by itself."""
    n = len(st["queue"])
    if n == 0:
        st["playing"] = False
        return
    if natural and st["repeat"] == "one":
        _goto(st, st["idx"], t, True)
    elif st["idx"] + 1 < n:
        _goto(st, st["idx"] + 1, t, True)
    elif st["repeat"] == "all":
        _goto(st, 0, t, True)
    else:   # end of queue
        st["pos"], st["ts"], st["playing"] = 0, t, False
        st["idx"] = 0 if natural else st["idx"]


# --------------------------------------------------------------------------- commands
CMDS = {"play", "pause", "resume", "toggle", "next", "prev", "seek", "volume", "shuffle", "repeat", "queue_add",
        "queue_remove", "queue_move", "queue_clear", "transfer", "report"}


def command(gs, user, sender_id, cmd, a: dict) -> dict:
    uid = user["id"]
    admin = user["role"] == "admin"
    if cmd not in CMDS:
        raise ApiError(400, "bad_command", f"Unknown command '{cmd}'.")
    with user_lock(uid):
        t = now()
        sender = _device(gs, uid, sender_id)
        if not sender:
            raise ApiError(400, "unknown_device", "Register this device first (POST /api/devices/register).")
        gs.db.x("UPDATE devices SET last_seen=? WHERE id=?", (t, sender_id))
        st = load(gs, uid)
        check_timeout(gs, uid, st, t)
        before_active = st["active"]
        remote = bool(st["active"] and st["active"] != sender_id)
        notify = True
        if cmd == "report":
            notify = _cmd_report(gs, st, uid, sender_id, a, t)
        else:
            _dispatch(gs, st, uid, admin, sender_id, cmd, a, t)
            if remote and cmd != "transfer":
                core.log_activity(gs.db, uid, "remote_command", {"cmd": cmd, "from": sender_id, "to": st["active"]})
            if cmd == "transfer":
                core.log_activity(gs.db, uid, "device_transfer", {"from": before_active, "to": st["active"]})
        if notify:
            st["version"] += 1
        save(gs, uid, st)
        if notify:
            broadcast(gs, uid, st)
            if st["active"] != before_active:
                broadcast_devices(gs, uid, st)
            if st["active"] and sender_id != st["active"] and cmd != "report":
                gs.hub.publish(uid, "device_command", {"cmd": cmd, "args": {k: v for k, v in a.items() if k not in ("device_id", "cmd")},
                                                       "from_device_id": sender_id}, device_id=st["active"])
        return state_out(gs, uid, st, t, admin)


def _take_over(gs, st, uid, target, t):
    """Make `target` the active device, preserving the live position."""
    if st["active"] == target:
        return
    st["pos"] = live_position(st, t, gs)
    st["ts"] = t
    st["active"] = target


def _valid_target(gs, uid, target, t, require_online=True):
    dev = _device(gs, uid, target)
    if not dev:
        raise ApiError(404, "unknown_device", "Target device not found.")
    if require_online and not is_online(gs, dev, t, gs.hub.connected_devices(uid)):
        raise ApiError(409, "device_offline", "Target device is offline.")
    return dev


def _dispatch(gs, st, uid, admin, sender, cmd, a, t):
    max_q = int(core.get_setting(gs.db, "max_queue") or 2000)
    target = a.get("target_device_id")
    if cmd == "play":
        ids = a.get("track_ids")
        ctx = None
        if a.get("context"):
            ids, title = resolve_context(gs, uid, admin, a["context"])
            ctx = {"type": a["context"].get("type"), "id": a["context"].get("id"), "title": title}
        if not isinstance(ids, list) or not ids:
            raise ApiError(422, "nothing_to_play", "Provide track_ids or a context with tracks.")
        ids = _visible_ids(gs, uid, ids, admin)[:max_q] if not a.get("context") else [i for i in ids if i][:max_q]
        if not ids:
            raise ApiError(404, "not_found", "No playable tracks.")
        index = core.to_int(a.get("index"), 0) or 0
        index = max(0, min(index, len(ids) - 1))
        st["queue"] = [_new_item(st, i, "context") for i in ids]
        st["context"] = ctx
        if st["shuffle"] and len(ids) > 1:
            cur = st["queue"].pop(index)
            random.shuffle(st["queue"])
            st["queue"].insert(0, cur)
            index = 0
        st["idx"], st["pos"], st["ts"], st["playing"] = index, max(0, core.to_int(a.get("position_ms"), 0) or 0), t, True
        if target:
            _valid_target(gs, uid, target, t)
            st["active"] = target
        elif not st["active"]:
            st["active"] = sender
        return
    if cmd in ("resume", "toggle", "pause"):
        if target and target != st["active"] and cmd != "pause":
            _valid_target(gs, uid, target, t)
            _take_over(gs, st, uid, target, t)
        want = {"resume": True, "pause": False, "toggle": not st["playing"]}[cmd]
        if want:
            if not current_item(st):
                raise ApiError(409, "nothing_to_play", "Queue is empty.")
            if not st["active"]:     # offline takeover: the sender continues where the dead device stopped
                st["active"] = sender
            st["pos"], st["ts"], st["playing"] = live_position(st, t, gs), t, True
        else:
            st["pos"], st["ts"], st["playing"] = live_position(st, t, gs), t, False
        return
    if cmd == "next":
        _advance(st, t)
        return
    if cmd == "prev":
        if live_position(st, t, gs) > 3000 or st["idx"] == 0 and st["repeat"] != "all":
            st["pos"], st["ts"] = 0, t
        else:
            _goto(st, (st["idx"] - 1) % max(1, len(st["queue"])), t, st["playing"])
        return
    if cmd == "seek":
        pos = core.to_int(a.get("position_ms"))
        if pos is None or pos < 0:
            raise ApiError(422, "bad_value", "position_ms must be >= 0.")
        st["pos"], st["ts"] = pos, t
        return
    if cmd == "volume":
        v = core.to_int(a.get("value"))
        if v is None or not 0 <= v <= 100:
            raise ApiError(422, "bad_value", "value must be 0-100.")
        tgt = target or st["active"] or sender
        _valid_target(gs, uid, tgt, t, require_online=False)
        gs.db.x("UPDATE devices SET volume=? WHERE id=?", (v, tgt))
        if tgt == st["active"] or not st["active"]:
            st["volume"] = v
        return
    if cmd == "shuffle":
        val = bool(a.get("value"))
        if val and not st["shuffle"] and len(st["queue"]) > 2:
            head, tail = st["queue"][:st["idx"] + 1], st["queue"][st["idx"] + 1:]
            random.shuffle(tail)
            st["queue"] = head + tail
        st["shuffle"] = val
        return
    if cmd == "repeat":
        if a.get("value") not in ("off", "all", "one"):
            raise ApiError(422, "bad_value", "value must be off|all|one.")
        st["repeat"] = a["value"]
        return
    if cmd == "queue_add":
        ids = _visible_ids(gs, uid, a.get("track_ids") or [], admin)
        if not ids:
            raise ApiError(404, "not_found", "No valid tracks to add.")
        if len(st["queue"]) + len(ids) > max_q:
            raise ApiError(422, "queue_full", "Queue is full.")
        items = [_new_item(st, i, "queue") for i in ids]
        if st["queue"]:
            at = st["idx"] + 1
            if not a.get("next"):   # after earlier user-queued items, but before the rest of the playing context
                while at < len(st["queue"]) and st["queue"][at].get("source") == "queue":
                    at += 1
            st["queue"][at:at] = items
        else:
            st["queue"].extend(items)
        return
    if cmd == "queue_remove":
        qid = core.to_int(a.get("qid"))
        pos = next((i for i, it in enumerate(st["queue"]) if it["qid"] == qid), None)
        if pos is None:
            raise ApiError(404, "not_found", "qid not in queue.")
        st["queue"].pop(pos)
        if pos < st["idx"]:
            st["idx"] -= 1
        elif pos == st["idx"]:
            st["pos"], st["ts"] = 0, t
            if st["idx"] >= len(st["queue"]):
                st["idx"] = max(0, len(st["queue"]) - 1)
                st["playing"] = False
        return
    if cmd == "queue_move":
        qid, to = core.to_int(a.get("qid")), core.to_int(a.get("to_index"))
        pos = next((i for i, it in enumerate(st["queue"]) if it["qid"] == qid), None)
        if pos is None or to is None:
            raise ApiError(404, "not_found", "qid not in queue.")
        cur_qid = current_item(st)["qid"] if current_item(st) else None
        it = st["queue"].pop(pos)
        to = max(0, min(to, len(st["queue"])))
        st["queue"].insert(to, it)
        if cur_qid is not None:
            st["idx"] = next(i for i, x in enumerate(st["queue"]) if x["qid"] == cur_qid)
        return
    if cmd == "queue_clear":
        cur = current_item(st)
        st["queue"] = [cur] if cur else []
        st["idx"] = 0
        return
    if cmd == "transfer":
        tgt = target or a.get("device_id_to")
        if not tgt:
            raise ApiError(422, "bad_value", "target_device_id required.")
        _valid_target(gs, uid, tgt, t)
        _take_over(gs, st, uid, tgt, t)
        return


def _cmd_report(gs, st, uid, sender, a, t) -> bool:
    """Device progress/ended report. Only the active device is authoritative."""
    if st["active"] != sender:
        return False
    cur = current_item(st)
    tid = core.to_int(a.get("track_id"))
    if tid is not None and (not cur or cur["track_id"] != tid):
        return False    # stale report from before a skip
    if a.get("ended"):
        _advance(st, t, natural=True)
        return True
    return _apply_report(gs, st, t, core.to_int(a.get("position_ms")), a.get("is_playing") if "is_playing" in a else None) and True
