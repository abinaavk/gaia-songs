# Changelog

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/); versions follow SemVer.

## [Unreleased]

### Changed
- Uploads are no longer converted. Each song is stored exactly as uploaded, its tags, cover and volume level are read with mutagen, and it plays within a second. A 5.5-minute song used to take about 23 seconds of ffmpeg work on 4 cores; now it takes well under one. Streams use the uploaded file with range requests.
- Conversion with ffmpeg is now an opt-in setting for stronger servers (Admin > Settings > Audio files > Convert uploads with ffmpeg). While it is off, the streaming quality setting and the Reconvert buttons are hidden, and ffmpeg is not needed at all.
- Familiar layout, drawn from scratch with Gaia Songs' own colours and icons: a near-black canvas, flat player bar, a Now playing side panel on PC (cover, artist, credits, next in queue) beside the queue, filter chips on Home, and a flat bottom tab bar on phones.

### Added
- Contract test that checks every API path the web app calls exists on the server with the method it uses, and an end-to-end API test of a listener's whole journey (upload, publish, home, search, album and artist, stream, queue, playlists, liked songs) on a server without ffmpeg.
- Contributors can upload several songs at once, by drag and drop or the phone's file picker. Each file is sent in resumable 5 MB chunks that start right away, survive dropped connections and continue after a page reload. Title and artist are optional per file; album, genres and rights apply to the whole batch.
- Shared chunked upload API at `/api/uploads` for every signed-in user, plus `POST /api/contribute/uploads/<id>/complete`.
- Files are checked for type and size before uploading, and the screen stays awake while uploads run.
- "Auto" streaming quality: Low with Data Saver or a slow link, Normal on mobile data, High otherwise.
- Phone gestures: swipe the mini player left or right to change track and up to open the full player; swipe down to close it.
- New look for phone and PC. The colours of the song that is playing now tint the player, the queue, page headers and the full player. Dark and light themes have their own palette instead of copying Spotify's greys.
- Phone: a floating four-tab bar (Home, Search, Library, You), a floating mini player, a full player you can scroll down to the lyrics, and the queue as a sheet over the full player.
- Tablets and the collapsed sidebar use a navigation rail with labels.
- Shortcuts: 0 to 9 jump through the track, [ collapses or expands the sidebar.
- The admin dashboard opens on what needs your attention (drafts to publish, contributions to review, failed jobs), and admin settings use plain labels grouped by topic.

### Fixed
- Uploads show what the server is doing and how far it has got ("Converting · 52%") instead of a bar stuck at a tenth.
- A processing job that stops making progress is noticed: ffmpeg that goes silent for two minutes is stopped, a job whose worker died is tried again up to three times, and then it fails with a reason. Stuck and failed uploads have a Try again button, and the uploaded file is kept for a week so a retry works.
- The server log now says when each job starts, how long each step took, and why a job failed, and warns at start-up when ffmpeg is missing.
- Songs that finish as drafts because the rights box was not ticked publish themselves as soon as it is ticked, and the rights box is highlighted until then.
- Songs an admin uploads now go live. The upload page has one "Details for these uploads" box where you tick the rights confirmation once for the batch, and each song publishes itself as soon as it finishes processing. Before, every upload stayed a hidden draft, so listeners saw an empty library.
- "Publish all" now says how many songs were published and why the rest were not, instead of reporting success when every publish failed. Publishing a song without the rights box ticked opens its editor instead of failing quietly.
- Pressing play plays on the device you are using. Before, it could send the song to another tab or phone that was no longer open.
- Two tabs in the same browser no longer share one player, so a song no longer plays twice.
- The player no longer stops working after many sign-ins: devices not seen for two weeks are forgotten, and a full device list makes room for the new tab.
- Drafts show a "Not published" tag in the admin track list.

### Changed
- Upload chunks are streamed to disk in small pieces instead of being read into memory whole, with per-chunk and per-user limits.
- Large cover images are decoded at reduced size, so a 50 megapixel JPEG no longer needs hundreds of MB of RAM.
- Offline downloads stream straight into browser storage, and at most four offline songs are kept unpacked in memory at once.
- The per-track transcode locks no longer grow forever.

## [1.0.0] - 2026-12-10
Initial release.

### Added
- Self-hosted music library: albums, artists, genres, playlists (including smart playlists), likes, lyrics (plain and synced LRC), full-text search.
- Chunked, resumable admin uploads with background ffmpeg conversion (AAC main file; optional original, Opus, FLAC), cover extraction and loudness analysis.
- `/contribute`: any signed-in user can submit a track with rights information; admins review and approve or reject before it is published.
- Accounts: email and password (argon2), optional Google sign-in, invites, password reset, per-device sessions.
- Spotify-Connect-style multi-device playback: one active device, other devices act as remotes (play, pause, seek, volume, queue, transfer) over Server-Sent Events.
- Personal activity log, listening stats and a yearly Wrapped summary; admin-wide activity and audit log.
- Agent API (`/api/v1`) with scoped bearer tokens.
- Installable PWA, media-session controls, keyboard shortcuts.
- `install.py` one-step installer, systemd unit, nginx and cloudflared examples.
