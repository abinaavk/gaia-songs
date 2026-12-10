-- Gaia Songs initial schema
CREATE TABLE users (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  display_name TEXT NOT NULL DEFAULT '',
  password_hash TEXT,
  role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user','admin')),
  google_sub TEXT UNIQUE,
  avatar_id INTEGER,
  disabled INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL
);

CREATE TABLE sessions (
  id INTEGER PRIMARY KEY,
  token_hash TEXT NOT NULL UNIQUE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  device_name TEXT NOT NULL DEFAULT '',
  ip TEXT,
  created_at REAL NOT NULL,
  last_seen REAL NOT NULL,
  expires_at REAL NOT NULL
);
CREATE INDEX idx_sessions_user ON sessions(user_id);

CREATE TABLE devices (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  type TEXT NOT NULL DEFAULT 'web',
  volume INTEGER NOT NULL DEFAULT 80,
  last_seen REAL NOT NULL DEFAULT 0,
  created_at REAL NOT NULL
);
CREATE INDEX idx_devices_user ON devices(user_id);

CREATE TABLE invites (
  id INTEGER PRIMARY KEY,
  code_hash TEXT NOT NULL UNIQUE,
  code_hint TEXT NOT NULL DEFAULT '',
  email TEXT COLLATE NOCASE,
  role TEXT NOT NULL DEFAULT 'user',
  max_uses INTEGER NOT NULL DEFAULT 1,
  uses INTEGER NOT NULL DEFAULT 0,
  expires_at REAL,
  created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at REAL NOT NULL
);

CREATE TABLE api_tokens (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  prefix TEXT NOT NULL DEFAULT '',
  scopes TEXT NOT NULL DEFAULT '[]',
  rate_limit INTEGER NOT NULL DEFAULT 120,
  expires_at REAL,
  last_used REAL,
  revoked INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL
);

CREATE TABLE audit_log (
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  actor_user_id INTEGER,
  actor_token_id INTEGER,
  action TEXT NOT NULL,
  target TEXT,
  detail TEXT,
  ip TEXT
);
CREATE INDEX idx_audit_ts ON audit_log(ts);

CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE user_settings (user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, value TEXT NOT NULL DEFAULT '{}');

CREATE TABLE images (
  id INTEGER PRIMARY KEY,
  owner_id INTEGER,
  kind TEXT NOT NULL DEFAULT 'cover',
  path TEXT NOT NULL,
  color TEXT,
  width INTEGER, height INTEGER,
  sha256 TEXT,
  created_at REAL NOT NULL
);

CREATE TABLE artists (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  norm TEXT NOT NULL UNIQUE,
  image_id INTEGER REFERENCES images(id) ON DELETE SET NULL,
  bio TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL
);

CREATE TABLE albums (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  album_artist_id INTEGER REFERENCES artists(id) ON DELETE SET NULL,
  year INTEGER,
  cover_id INTEGER REFERENCES images(id) ON DELETE SET NULL,
  created_at REAL NOT NULL
);
CREATE UNIQUE INDEX idx_albums_unique ON albums(title COLLATE NOCASE, IFNULL(album_artist_id,0));

CREATE TABLE tracks (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  artist_id INTEGER REFERENCES artists(id) ON DELETE SET NULL,
  album_id INTEGER REFERENCES albums(id) ON DELETE SET NULL,
  track_no INTEGER, disc_no INTEGER,
  year INTEGER,
  genres TEXT NOT NULL DEFAULT '[]',
  explicit INTEGER NOT NULL DEFAULT 0,
  duration_ms INTEGER NOT NULL DEFAULT 0,
  cover_id INTEGER REFERENCES images(id) ON DELETE SET NULL,
  status TEXT NOT NULL DEFAULT 'processing',
  owner_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  audio_hash TEXT, file_hash TEXT,
  loudness_lufs REAL, replay_gain REAL,
  codec TEXT, bitrate INTEGER, sample_rate INTEGER, channels INTEGER,
  composer TEXT, label TEXT, isrc TEXT, notes TEXT,
  lyrics_text TEXT, lyrics_lrc TEXT,
  has_lyrics INTEGER NOT NULL DEFAULT 0,
  original_name TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  published_at REAL,
  deleted_at REAL
);

CREATE TABLE track_artists (
  track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
  artist_id INTEGER NOT NULL REFERENCES artists(id) ON DELETE CASCADE,
  position INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (track_id, artist_id)
);
CREATE INDEX idx_track_artists_artist ON track_artists(artist_id);

CREATE TABLE track_files (
  id INTEGER PRIMARY KEY,
  track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,           -- main | original | opus | flac | cache
  tier TEXT,
  path TEXT NOT NULL,           -- relative to data dir
  mime TEXT NOT NULL,
  codec TEXT, bitrate INTEGER,
  size INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  last_access REAL NOT NULL
);
CREATE INDEX idx_track_files_track ON track_files(track_id, kind);

CREATE TABLE track_rights (
  track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
  basis TEXT NOT NULL,          -- own | licensed | public_domain | permission
  confirmed INTEGER NOT NULL DEFAULT 0,
  licence TEXT, credit_text TEXT, source_url TEXT, statement TEXT, holder TEXT,
  confirmed_by INTEGER, confirmed_at REAL
);

CREATE TABLE upload_jobs (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'queued',  -- queued running done failed cancelled
  payload TEXT NOT NULL DEFAULT '{}',
  result TEXT,
  error TEXT,
  track_id INTEGER,
  user_id INTEGER,
  attempts INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX idx_jobs_state ON upload_jobs(state);

CREATE TABLE uploads (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  size INTEGER NOT NULL,
  received INTEGER NOT NULL DEFAULT 0,
  path TEXT NOT NULL,
  created_at REAL NOT NULL
);

CREATE TABLE playlists (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  cover_id INTEGER,
  rules TEXT,
  is_public INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX idx_playlists_user ON playlists(user_id);

CREATE TABLE playlist_tracks (
  id INTEGER PRIMARY KEY,
  playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
  track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
  position REAL NOT NULL,
  added_at REAL NOT NULL
);
CREATE INDEX idx_pt_pl ON playlist_tracks(playlist_id, position);

CREATE TABLE likes (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
  ts REAL NOT NULL,
  PRIMARY KEY (user_id, track_id)
);

CREATE TABLE play_history (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
  ms_played INTEGER NOT NULL DEFAULT 0,
  completed INTEGER NOT NULL DEFAULT 0,
  device_id TEXT,
  ts REAL NOT NULL
);
CREATE INDEX idx_ph_user_ts ON play_history(user_id, ts);
CREATE INDEX idx_ph_user_track ON play_history(user_id, track_id);

CREATE TABLE queue_state (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  items TEXT NOT NULL DEFAULT '[]',
  next_qid INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE playback_state (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  active_device_id TEXT,
  queue_index INTEGER NOT NULL DEFAULT 0,
  position_ms INTEGER NOT NULL DEFAULT 0,
  server_ts REAL NOT NULL DEFAULT 0,
  is_playing INTEGER NOT NULL DEFAULT 0,
  volume INTEGER NOT NULL DEFAULT 80,
  shuffle INTEGER NOT NULL DEFAULT 0,
  repeat TEXT NOT NULL DEFAULT 'off',
  context TEXT,
  version INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE activity_log (
  id INTEGER PRIMARY KEY,
  user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '{}',
  created_at REAL NOT NULL
);
CREATE INDEX idx_activity_user ON activity_log(user_id, id);
CREATE INDEX idx_activity_type ON activity_log(type, id);

CREATE TABLE submissions (
  id INTEGER PRIMARY KEY,
  track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  job_id INTEGER,
  status TEXT NOT NULL DEFAULT 'processing',  -- processing pending approved rejected failed
  note TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL,
  reviewed_by INTEGER,
  reviewed_at REAL
);
CREATE INDEX idx_sub_status ON submissions(status);

CREATE TABLE password_resets (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  expires_at REAL NOT NULL,
  used INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE rate_limits (
  key TEXT NOT NULL,
  ts REAL NOT NULL
);
CREATE INDEX idx_rl ON rate_limits(key, ts);
