# Gaia Songs — internal API contract (backend <-> frontend)

All JSON. Browser writes (POST/PUT/PATCH/DELETE) need header `X-Request: GaiaSongs`. Session cookie `gs_session`.
Errors: `{"error": "<code>", "message": "<human text>"}` with proper HTTP status. Never tracebacks.
Only `published` tracks are visible to non-admins. IDs are integers. Track object (`T`):
`{id,title,artist:{id,name},artists:[{id,name}],album:{id,title}|null,album_artist,track_no,disc_no,year,genres:[],explicit,duration_ms,cover_id|null,color|null,liked:bool,play_count,has_lyrics,status}`
Cover image: `GET /api/covers/<id>?size=96|300|800`. Artist image: `/api/covers/<image_id>` too.

## Auth  (/api/auth)
- GET  /api/auth/config -> {registration, google:bool, setup_needed:bool, transcoding:bool}  (transcoding false: every quality streams the uploaded file)
- GET  /api/me -> {user:{id,email,display_name,avatar_id,role,google_linked,has_password}} | 401
- POST /api/auth/login {email,password}; POST /api/auth/register {email,password,display_name,invite}; POST /api/auth/logout; POST /api/auth/logout-all
- GET  /api/auth/google/start -> 302 ; GET /api/auth/google/callback ; POST /api/auth/google/link {password}
- POST /api/auth/reset/request {email}; POST /api/auth/reset/confirm {token,password}
- PATCH /api/me {display_name}; POST /api/me/password {current,new}; POST /api/me/avatar (multipart image); DELETE /api/me {password}
- GET /api/me/sessions -> [{id,device_name,last_seen,current}]; DELETE /api/me/sessions/<id>
- GET /api/me/export ; POST /api/me/import

## Library (read, auth required)
- GET /api/home -> {greeting, shelves:[{id,title,kind:'tracks'|'albums'|'artists'|'playlists'|'mixes',items:[...]}]}
- GET /api/tracks?sort=&order=&offset=&limit=&q=&genre=&liked=1 -> {total,items:[T]}
- GET /api/tracks/<id> -> T + {info:{codec,bitrate,sample_rate,channels,licence,credit_text,source_url,composer,label,isrc,lyrics_text,lyrics_lrc,notes}}
- GET /api/albums?offset&limit&sort ; GET /api/albums/<id> -> {album, discs:[{disc_no,tracks:[T]}]}
- GET /api/artists ; GET /api/artists/<id> -> {artist,top_tracks:[T],albums:[],appears_on:[]}
- GET /api/genres -> [{name,count,color}] ; GET /api/genres/<name>
- GET /api/search?q= -> {top,songs,artists,albums,playlists}
- GET /api/tracks/<id>/stream?quality=original|high|normal|low  (Range, 206, ETag, Accept-Ranges)
- GET /api/tracks/<id>/lyrics -> {lrc,text}
- POST /api/tracks/<id>/like ; DELETE /api/tracks/<id>/like ; GET /api/likes
- POST /api/history {track_id, ms_played, completed}
- GET /api/stats?range=week|month|year|all -> {total_ms,top_tracks,top_artists,top_genres,by_day:[{day,ms}]}
- GET /api/wrapped?year= -> wrapped summary (top songs/artists/genres/minutes/busiest day/first & last song/streak)
- GET /api/activity?offset&limit&type= -> personal activity log [{id,type,detail,created_at}]
- Playlists: GET/POST /api/playlists; GET/PATCH/DELETE /api/playlists/<id>; POST /api/playlists/<id>/tracks {track_ids,position?}; DELETE /api/playlists/<id>/tracks/<entry_id>; PATCH .../tracks/<entry_id> {before_id|after_id}; POST /api/playlists/<id>/duplicate; GET /api/playlists/<id>/export.m3u; POST /api/playlists/import-m3u; smart rules in `rules` JSON.
- Settings: GET/PUT /api/settings (user settings blob)

## Realtime / player
- GET /api/realtime?device_id=  SSE. events: `state` (full state), `devices` (list), `device_command` (targeted at that device), `toast`, `ping` every 10s.
- POST /api/devices/register {id?,name,type} -> {device_id}; POST /api/devices/<id>/heartbeat {position_ms?,playing?}; PATCH /api/devices/<id> {name}; DELETE /api/devices/<id>
- GET /api/player/state -> state:
  `{active_device_id,track:T|null,position_ms,server_ts,is_playing,volume(0-100),shuffle,repeat:'off'|'all'|'one',queue:[{qid,track:T,source}],queue_index,context:{type,id,title}|null,devices:[{id,name,type,online,volume,active}],version}`
- POST /api/player/command {device_id(sender), cmd, target_device_id?, ...args}
  cmds: play {track_ids|context:{type,id},index?,position_ms?}, pause, resume, toggle, next, prev, seek {position_ms}, volume {value, target_device_id?}, shuffle {value}, repeat {value}, queue_add {track_ids,next:bool}, queue_remove {qid}, queue_move {qid,to_index}, queue_clear, transfer {target_device_id}, report {position_ms,is_playing,track_id,ended?} (sent by active device on progress/ended).
  The active device receives state events and plays; non-active devices act as remotes. Server computes live position from position_ms+server_ts. Active device with no heartbeat for 20s -> server pauses and sets active=null.

## Contribute (/contribute) — any signed-in user
- POST /api/contribute (multipart: file + metadata JSON incl. rights) -> {submission_id, job_id}
- Chunked, resumable (preferred for large files and phones): upload with /api/uploads (below), then POST /api/contribute/uploads/<id>/complete {title?,artist?,album?,year?,genres?,explicit?,rights} -> {submission_id, job_id, track_id}. Blank title or artist falls back to the file's own tags.
- GET /api/contribute/mine -> submissions [{id,title,artist,status:'processing'|'pending'|'approved'|'rejected'|'failed',note,created_at}]
- GET /api/jobs/<id>
- Admin: GET /api/admin/submissions?status= ; GET/PATCH /api/admin/submissions/<id> (edit metadata before approval); POST .../approve ; POST .../reject {note}. Approval publishes the track (public to all users).

## Uploads (/api/uploads) — any signed-in user
- GET /api/uploads/limits -> {max_upload_mb, chunk_size, max_chunk, extensions, contributions}
- POST /api/uploads {filename,size} -> {upload_id,chunk_size}. Non-admins need contributions turned on and may hold at most 20 open uploads (429 too_many_uploads).
- PUT /api/uploads/<id>?offset=N (raw bytes, at most max_chunk per request; streamed to disk) -> {received}; 409 with {received} when the offset is stale
- GET /api/uploads/<id> -> {received,size}; DELETE /api/uploads/<id> cancels. Uploads are private to their owner and expire after 24 hours.

## Admin (/api/admin, admin role)
- GET /api/admin/dashboard; GET /api/admin/tracks?status=&q= ; PATCH/DELETE /api/admin/tracks/<id>; POST /api/admin/tracks/<id>/publish|unpublish|reconvert|restore; POST /api/admin/tracks/bulk {ids,action}
- Upload (same as /api/uploads; kept for older clients): POST /api/admin/uploads {filename,size} -> {upload_id,chunk_size}; PUT /api/admin/uploads/<id>?offset=N (raw bytes); GET /api/admin/uploads/<id> -> {received}; POST /api/admin/uploads/<id>/complete -> {job_id,track_id}
- Jobs: GET /api/admin/jobs ; POST /api/admin/jobs/<id>/retry|cancel
- Albums/Artists CRUD+merge: /api/admin/albums, /api/admin/artists, POST /api/admin/artists/<id>/merge {into_id}; cover upload POST /api/admin/tracks/<id>/cover (multipart), /api/admin/artists/<id>/image
- Users: GET/PATCH /api/admin/users ; invites: GET/POST/DELETE /api/admin/invites ; POST /api/admin/users/<id>/reset-link
- Tokens: GET/POST/DELETE /api/admin/tokens
- Settings: GET/PUT /api/admin/settings
- Audit: GET /api/admin/audit?offset&limit&actor&action ; Activity (all users): GET /api/admin/activity?user_id=&type= ; GET /api/admin/stats (global listening stats)
- POST /api/admin/import-folder {path}

## Agent API /api/v1 (Bearer token) — see openapi.json
Scopes: tracks:read tracks:write playlists:write library:read publish.

## Activity log event types
login, logout, register, password_change, play, like, unlike, playlist_create, playlist_edit, device_transfer, remote_command, upload, contribute, search, settings_change. Plays are also stored in play_history (ms_played, completed, device_id, ts) and power Stats and Wrapped.

Frontend served from `dist/` at `/`, SPA fallback for non-/api paths. `/admin` and `/contribute` are SPA routes.
