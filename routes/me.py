"""Per-user data: play history, activity log, stats, Wrapped, data export/import.
(Profile, password, avatar and sessions live in routes/auth.py; settings and home in routes/library.py.)"""
from __future__ import annotations

import datetime
import time

from flask import Blueprint, Response, g, jsonify, request

import core
from auth import login_required, is_admin
from core import ApiError, body, db, jdump, jload, now, tracks_out, visible_sql

bp = Blueprint("me", __name__)

RANGES = {"week": 7, "month": 30, "year": 365}
MAX_IMPORT_BYTES = 20 * 1024 * 1024


def _uid():
    return g.user["id"]


# --------------------------------------------------------------------------- history
@bp.post("/api/history")
@login_required
def history():
    d, b = db(), body()
    tid = core.to_int(b.get("track_id"))
    if tid is None:
        raise ApiError(422, "bad_value", "track_id required.")
    t = core.track_visible(d, tid, is_admin())
    if not t:
        raise ApiError(404, "not_found", "Track not found.")
    ms = core.to_int(b.get("ms_played"), 0)
    if ms < 0:
        raise ApiError(422, "bad_value", "ms_played must be >= 0.")
    cap = max(t["duration_ms"] or 0, 1) * 3 if t["duration_ms"] else 6 * 3600 * 1000
    ms = min(ms, cap)
    completed = 1 if b.get("completed") in (True, 1, "1", "true") else 0
    did = core.clean_str(b.get("device_id"), 64) or None
    with d.tx():
        cur = d.x("INSERT INTO play_history(user_id,track_id,ms_played,completed,device_id,ts) VALUES (?,?,?,?,?,?)",
                  (_uid(), tid, ms, completed, did, now()))
        core.log_activity(d, _uid(), "play", {"track_id": tid, "title": t["title"], "ms_played": ms, "completed": bool(completed)})
    return jsonify(ok=True, id=cur.lastrowid), 201


# --------------------------------------------------------------------------- activity
@bp.get("/api/activity")
@login_required
def activity():
    d = db()
    offset, limit = core.page_args(50, 200)
    typ = request.args.get("type")
    where, params = "user_id=?", [_uid()]
    if typ:
        types = [x for x in typ.split(",") if x][:20]
        where += " AND type IN (%s)" % ",".join("?" * len(types))
        params += types
    total = d.one(f"SELECT COUNT(*) c FROM activity_log WHERE {where}", params)["c"]
    rows = d.q(f"SELECT id,type,detail,created_at FROM activity_log WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?", [*params, limit, offset])
    resp = jsonify([{"id": r["id"], "type": r["type"], "detail": jload(r["detail"], {}), "created_at": r["created_at"]} for r in rows])
    resp.headers["X-Total-Count"] = str(total)
    return resp


# --------------------------------------------------------------------------- stats
def _top_blocks(d, uid, since, until, vis, n_tracks=20, n_artists=10, n_genres=10):
    """Aggregate play_history rows in [since, until) restricted to visible tracks."""
    args = (uid, since, until)
    base = f"FROM play_history p JOIN tracks t ON t.id=p.track_id WHERE p.user_id=? AND p.ts>=? AND p.ts<? AND {vis}"
    tot = d.one(f"SELECT COALESCE(SUM(p.ms_played),0) ms, COUNT(*) plays, COUNT(DISTINCT p.track_id) uniq {base}", args)
    top_rows = d.q(f"SELECT t.*, COUNT(*) pc, SUM(p.ms_played) pms {base} GROUP BY t.id ORDER BY pc DESC, pms DESC, t.id LIMIT ?", (*args, n_tracks))
    outs = tracks_out(d, top_rows, uid)
    top_tracks = []
    for o, r in zip(outs, top_rows):
        o = dict(o)
        o["plays"], o["ms"] = r["pc"], r["pms"] or 0
        top_tracks.append(o)
    arts = d.q(f"""SELECT a.id,a.name,a.image_id,COUNT(*) plays,SUM(p.ms_played) ms
                   FROM play_history p JOIN tracks t ON t.id=p.track_id JOIN track_artists ta ON ta.track_id=t.id JOIN artists a ON a.id=ta.artist_id
                   WHERE p.user_id=? AND p.ts>=? AND p.ts<? AND {vis} GROUP BY a.id ORDER BY plays DESC, ms DESC, a.id LIMIT ?""", (*args, n_artists))
    top_artists = [{"id": r["id"], "name": r["name"], "image_id": r["image_id"], "plays": r["plays"], "ms": r["ms"] or 0} for r in arts]
    gen = d.q(f"""SELECT j.value name, COUNT(*) plays, SUM(p.ms_played) ms
                  FROM play_history p JOIN tracks t ON t.id=p.track_id, json_each(t.genres) j
                  WHERE p.user_id=? AND p.ts>=? AND p.ts<? AND {vis} GROUP BY j.value COLLATE NOCASE ORDER BY plays DESC, ms DESC, name LIMIT ?""", (*args, n_genres))
    top_genres = [{"name": r["name"], "plays": r["plays"], "ms": r["ms"] or 0, "color": core.genre_color(r["name"])} for r in gen]
    return tot, top_tracks, top_artists, top_genres


@bp.get("/api/stats")
@login_required
def stats():
    d, uid = db(), _uid()
    rng = request.args.get("range", "month")
    if rng not in RANGES and rng != "all":
        raise ApiError(422, "bad_value", "range must be week|month|year|all.")
    t = now()
    since = 0 if rng == "all" else t - RANGES[rng] * 86400
    vis = visible_sql(is_admin())
    tot, tt, ta, tg = _top_blocks(d, uid, since, t + 1, vis)
    by_day = [{"day": r["day"], "ms": r["ms"] or 0, "plays": r["plays"]} for r in d.q(
        f"""SELECT date(p.ts,'unixepoch') day, SUM(p.ms_played) ms, COUNT(*) plays FROM play_history p JOIN tracks t ON t.id=p.track_id
            WHERE p.user_id=? AND p.ts>=? AND p.ts<? AND {vis} GROUP BY day ORDER BY day""", (uid, since, t + 1))]
    return jsonify(range=rng, total_ms=tot["ms"], plays=tot["plays"], unique_tracks=tot["uniq"],
                   top_tracks=tt, top_artists=ta, top_genres=tg, by_day=by_day)


def _longest_streak(days: list[str]):
    best = cur = 0
    best_end = start = None
    prev = None
    cur_start = None
    for s in days:
        dt = datetime.date.fromisoformat(s)
        if prev is not None and (dt - prev).days == 1:
            cur += 1
        else:
            cur, cur_start = 1, dt
        if cur > best:
            best, best_end, start = cur, dt, cur_start
        prev = dt
    if not best:
        return {"days": 0, "start": None, "end": None}
    return {"days": best, "start": start.isoformat(), "end": best_end.isoformat()}


@bp.get("/api/wrapped")
@login_required
def wrapped():
    d, uid = db(), _uid()
    vis = visible_sql(is_admin())
    year = core.to_int(request.args.get("year"), datetime.datetime.fromtimestamp(now(), datetime.timezone.utc).year)
    if not 1970 <= year <= 3000:
        raise ApiError(422, "bad_value", "Invalid year.")
    since = datetime.datetime(year, 1, 1, tzinfo=datetime.timezone.utc).timestamp()
    until = datetime.datetime(year + 1, 1, 1, tzinfo=datetime.timezone.utc).timestamp()
    tot, songs, artists, genres = _top_blocks(d, uid, since, until, vis, 10, 5, 5)
    args = (uid, since, until)
    base = f"FROM play_history p JOIN tracks t ON t.id=p.track_id WHERE p.user_id=? AND p.ts>=? AND p.ts<? AND {vis}"
    busiest = d.one(f"SELECT date(p.ts,'unixepoch') day, SUM(p.ms_played) ms, COUNT(*) plays {base} GROUP BY day ORDER BY ms DESC, plays DESC, day LIMIT 1", args)
    first = d.one(f"SELECT t.*, p.ts pts {base} ORDER BY p.ts ASC, p.id ASC LIMIT 1", args)
    last = d.one(f"SELECT t.*, p.ts pts {base} ORDER BY p.ts DESC, p.id DESC LIMIT 1", args)
    days = [r["day"] for r in d.q(f"SELECT DISTINCT date(p.ts,'unixepoch') day {base} ORDER BY day", args)]
    months = {r["m"]: r for r in d.q(f"SELECT CAST(strftime('%m',p.ts,'unixepoch') AS INTEGER) m, SUM(p.ms_played) ms, COUNT(*) plays {base} GROUP BY m", args)}
    by_month = [{"month": m, "ms": (months[m]["ms"] or 0) if m in months else 0, "plays": months[m]["plays"] if m in months else 0}
                for m in range(1, 13)]

    def song(r):
        if not r:
            return None
        o = tracks_out(d, [r], uid)[0]
        return {"track": o, "ts": r["pts"]}
    years = [int(r["y"]) for r in d.q("SELECT DISTINCT strftime('%Y',ts,'unixepoch') y FROM play_history WHERE user_id=? ORDER BY y DESC", (uid,))]
    return jsonify(year=year, total_ms=tot["ms"], minutes=round(tot["ms"] / 60000), plays=tot["plays"], unique_tracks=tot["uniq"],
                   top_songs=songs, top_artists=artists, top_genres=genres,
                   busiest_day=({"day": busiest["day"], "ms": busiest["ms"] or 0, "plays": busiest["plays"]} if busiest else None),
                   first_song=song(first), last_song=song(last), longest_streak=_longest_streak(days),
                   by_month=by_month, years=years)


# --------------------------------------------------------------------------- export / import
def _track_ref(r):
    return {"id": r["id"], "title": r["title"], "artist": r["artist"], "album": r["album"], "duration_ms": r["duration_ms"]}


_REF_SQL = ("SELECT t.id,t.title,t.duration_ms,a.name artist,al.title album FROM tracks t "
            "LEFT JOIN artists a ON a.id=t.artist_id LEFT JOIN albums al ON al.id=t.album_id ")


@bp.get("/api/me/export")
@login_required
def export():
    d, uid, u = db(), _uid(), g.user
    s = d.one("SELECT value FROM user_settings WHERE user_id=?", (uid,))
    likes = [{**_track_ref(r), "ts": r["ts"]} for r in d.q(
        _REF_SQL.replace("t.id,", "l.ts,t.id,") + "JOIN likes l ON l.track_id=t.id WHERE l.user_id=? ORDER BY l.ts", (uid,))]
    pls = []
    for p in d.q("SELECT * FROM playlists WHERE user_id=? ORDER BY id", (uid,)):
        tr = [_track_ref(r) for r in d.q(
            _REF_SQL + "JOIN playlist_tracks pt ON pt.track_id=t.id WHERE pt.playlist_id=? ORDER BY pt.position, pt.id", (p["id"],))]
        pls.append({"name": p["name"], "description": p["description"], "rules": jload(p["rules"]), "is_public": bool(p["is_public"]),
                    "created_at": p["created_at"], "tracks": tr})
    hist = [{"track_id": r["track_id"], "title": r["title"], "artist": r["artist"], "ms_played": r["ms_played"],
             "completed": bool(r["completed"]), "ts": r["ts"]} for r in d.q(
        "SELECT p.track_id,p.ms_played,p.completed,p.ts,t.title,a.name artist FROM play_history p JOIN tracks t ON t.id=p.track_id "
        "LEFT JOIN artists a ON a.id=t.artist_id WHERE p.user_id=? ORDER BY p.ts", (uid,))]
    data = {"format": "gaia-songs-export", "version": 1, "exported_at": now(),
            "user": {"email": u["email"], "display_name": u["display_name"]},
            "settings": jload(s["value"], {}) if s else {}, "likes": likes, "playlists": pls, "history": hist}
    resp = Response(jdump(data), mimetype="application/json")
    resp.headers["Content-Disposition"] = 'attachment; filename="gaia-songs-export.json"'
    return resp


def _match_track(d, ref, vis, cache):
    """Resolve an exported track reference to a visible track id on this server."""
    if not isinstance(ref, dict):
        return None
    title = core.clean_str(ref.get("title"), 300)
    artist = core.clean_str(ref.get("artist"), 200)
    key = (core.norm_text(title), core.norm_text(artist))
    if key in cache:
        return cache[key]
    tid = core.to_int(ref.get("id"))
    found = None
    if tid is not None and title:
        r = d.one(f"SELECT t.id FROM tracks t WHERE t.id=? AND t.title=? COLLATE NOCASE AND {vis}", (tid, title))
        found = r["id"] if r else None
    if found is None and title:
        for r in d.q(f"SELECT t.id,a.name an FROM tracks t LEFT JOIN artists a ON a.id=t.artist_id WHERE t.title=? COLLATE NOCASE AND {vis} ORDER BY t.id LIMIT 20", (title,)):
            if not artist or core.norm_text(r["an"] or "") == key[1]:
                found = r["id"]
                break
    cache[key] = found
    return found


@bp.post("/api/me/import")
@login_required
def import_data():
    if request.content_length and request.content_length > MAX_IMPORT_BYTES:
        raise ApiError(413, "too_large", "Import file is too large.")
    data = request.get_json(silent=True)
    if not isinstance(data, dict) and request.files.get("file"):
        import json
        try:
            data = json.loads(request.files["file"].read(MAX_IMPORT_BYTES + 1).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            data = None
    if not isinstance(data, dict) or data.get("format") != "gaia-songs-export":
        raise ApiError(422, "bad_import", "This is not a Gaia Songs export file.")
    d, uid = db(), _uid()
    vis = visible_sql(is_admin())
    cache: dict = {}
    res = {"likes": 0, "playlists": 0, "playlist_tracks": 0, "history": 0, "skipped": 0, "settings": False}
    with d.tx():
        for it in (data.get("likes") or [])[:50000]:
            tid = _match_track(d, it, vis, cache)
            if tid is None:
                res["skipped"] += 1
                continue
            ts = it.get("ts") if isinstance(it.get("ts"), (int, float)) else now()
            if d.x("INSERT OR IGNORE INTO likes(user_id,track_id,ts) VALUES (?,?,?)", (uid, tid, ts)).rowcount:
                res["likes"] += 1
        for p in (data.get("playlists") or [])[:500]:
            if not isinstance(p, dict):
                continue
            name = core.clean_str(p.get("name"), 200) or "Imported playlist"
            rules = p.get("rules") if isinstance(p.get("rules"), dict) else None
            t = now()
            pid = d.x("INSERT INTO playlists(user_id,name,description,rules,is_public,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                      (uid, name, core.clean_str(p.get("description"), 2000), jdump(rules) if rules else None, 0, t, t)).lastrowid
            res["playlists"] += 1
            if rules:
                continue
            pos = 0.0
            for ref in (p.get("tracks") or [])[:20000]:
                tid = _match_track(d, ref, vis, cache)
                if tid is None:
                    res["skipped"] += 1
                    continue
                pos += 1.0
                d.x("INSERT INTO playlist_tracks(playlist_id,track_id,position,added_at) VALUES (?,?,?,?)", (pid, tid, pos, t))
                res["playlist_tracks"] += 1
        for h in (data.get("history") or [])[:200000]:
            if not isinstance(h, dict) or not isinstance(h.get("ts"), (int, float)):
                continue
            tid = _match_track(d, h, vis, cache)
            if tid is None:
                res["skipped"] += 1
                continue
            if d.one("SELECT 1 FROM play_history WHERE user_id=? AND track_id=? AND ts=?", (uid, tid, h["ts"])):
                continue
            d.x("INSERT INTO play_history(user_id,track_id,ms_played,completed,ts) VALUES (?,?,?,?,?)",
                (uid, tid, max(0, core.to_int(h.get("ms_played"), 0)), 1 if h.get("completed") else 0, h["ts"]))
            res["history"] += 1
        st = data.get("settings")
        if isinstance(st, dict) and st and len(jdump(st)) <= 32768:
            d.x("INSERT INTO user_settings(user_id,value) VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET value=excluded.value", (uid, jdump(st)))
            res["settings"] = True
    core.log_activity(d, uid, "settings_change", {"import": {k: v for k, v in res.items() if k != "settings"}})
    return jsonify(res)
