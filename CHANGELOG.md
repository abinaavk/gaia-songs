# Changelog

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/); versions follow SemVer.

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
