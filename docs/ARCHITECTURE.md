# Architecture

## Overview
- Backend: Flask app served by waitress (threaded), one process. Modules: `core.py` (config, SQLite access, migrations, helpers), `auth.py` (passwords, sessions, tokens, admin CLI), `oauth_google.py`, `workers.py` (upload jobs: tags and cover read with mutagen, file stored as uploaded; optional ffmpeg conversion), `scanner_import.py` (folder and URL import), `player_state.py` (devices, realtime hub, playback state), `routes/` (HTTP blueprints).
- Storage: SQLite (WAL, foreign keys on, one connection per thread) plus files under `GSONGS_DATA`. Schema changes are numbered SQL files in `migrations/`, applied in order inside a transaction and tracked in `schema_version`.
- Frontend: React single-page app built by Vite to `dist/`, served at `/` with SPA fallback for non-`/api` paths. Installable as a PWA.
- Security: session cookie `gs_session` (30 days, hashed server side), CSRF protection by requiring `X-Request: GaiaSongs` on browser writes, argon2 password hashing, SQLite-backed rate limits (login: 5 failures per 15 minutes), bearer tokens only on `/api/v1`.

## Audio pipeline
Upload (chunked, resumable) -> validation by extension and ffprobe -> job queue (`GSONGS_WORKERS` threads) -> AAC main file (and optionally original, Opus, FLAC) + cover extraction + loudness -> `track_files` rows. Streaming picks the best file for the requested quality and serves HTTP Range (206) with ETag. Transcodes are cached and trimmed to the configured size.

## Device sync (Spotify-Connect-style)
This follows the publicly described idea of "one device plays, the others are remote controls". It is an independent implementation, not Spotify code or protocol.

1. Every client registers a device (`POST /api/devices/register`) and opens one SSE stream (`GET /api/realtime?device_id=`).
2. The server keeps one authoritative playback state per user: active device, queue, index, position, server timestamp, play flag, volume, shuffle, repeat, and a version counter.
3. Any device sends `POST /api/player/command` (play, pause, seek, volume, queue edits, transfer, ...). The server mutates the state, bumps the version and publishes a `state` event to all of that user's streams. Commands targeted at a specific device (for example volume on the speaker) arrive there as `device_command`.
4. Only the active device makes sound. It reports progress (`report`) and heartbeats. Other devices render the state and extrapolate the position from `position_ms + (now - server_ts)`, so they stay in step without constant traffic.
5. Transfer sets the new active device and sends it the current track and position; it resumes there and the old device stops.
6. If the active device sends no heartbeat for 20 seconds, the server pauses, clears the active device and notifies the rest. Reported positions that drift more than 1.5 s from the server's extrapolation are accepted as corrections.
7. `ping` events every 10 seconds keep proxies from closing idle streams; clients reconnect and fetch `GET /api/player/state` to resync.

### Takeover
- Explicit takeover: a play/resume command that names another device as target moves playback there (same as transfer) and continues from the live position.
- Dead-device takeover: after the 20 s timeout there is no active device. The next `resume`/`toggle` from any device makes the sender the active device and continues from the last extrapolated position, so a crashed or closed player never strands the queue.
- Pause never transfers playback.

## Known limits of device sync
Browsers cannot play audio in the background on every platform (iOS may suspend a PWA, Android battery savers may kill it). A phone is most reliable as a remote; see README, Known limits.

## Single-process SSE limit
The pub/sub hub (`player_state.Hub`) is an in-memory dictionary of per-user queues (500 events each, dropped subscribers when full). Events published in one process are invisible to another. Therefore:
- Run exactly one server process. Threads are fine; multiple workers or replicas will split a user's devices into groups that never see each other.
- Each open SSE stream holds one server thread, so size waitress threads for expected concurrent listeners.
- Restarting the process drops all streams; clients reconnect automatically and state is restored from the database (`playback_state`, `queue_state`).
Scaling out would need a shared broker (for example Redis pub/sub) behind the same `Hub` interface; this is not implemented.

## Activity, stats and Wrapped
Notable actions append to `activity_log`; plays also write `play_history` (ms played, completed, device, timestamp). Stats and Wrapped are queries over `play_history`; there are no external analytics.

## Contributions
`POST /api/contribute` stores the file as a track in a non-public state with a `submissions` row and rights information. Conversion runs as a normal job. An admin edits metadata and approves (publishes) or rejects with a note. Non-admins only ever see `published` tracks.
