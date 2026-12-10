-- Search index (diacritic-insensitive, prefix), perf indexes, idempotency + oauth state.
CREATE VIRTUAL TABLE search_idx USING fts5(
  kind UNINDEXED, ref UNINDEXED, t1, t2, t3,
  tokenize = 'unicode61 remove_diacritics 2',
  prefix = '2 3 4'
);

CREATE INDEX idx_tracks_pub_title ON tracks(title COLLATE NOCASE) WHERE status='published' AND deleted_at IS NULL;
CREATE INDEX idx_tracks_pub_added ON tracks(published_at DESC) WHERE status='published' AND deleted_at IS NULL;
CREATE INDEX idx_tracks_status ON tracks(status, deleted_at);
CREATE INDEX idx_tracks_hash ON tracks(audio_hash);
CREATE INDEX idx_tracks_filehash ON tracks(file_hash);
CREATE INDEX idx_tracks_artist ON tracks(artist_id);
CREATE INDEX idx_tracks_album ON tracks(album_id, disc_no, track_no);

CREATE TABLE idempotency_keys (
  token_id INTEGER NOT NULL,
  key TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  status INTEGER NOT NULL,
  body TEXT NOT NULL,
  created_at REAL NOT NULL,
  PRIMARY KEY (token_id, key)
);

CREATE TABLE oauth_states (
  state TEXT PRIMARY KEY,
  nonce TEXT NOT NULL,
  verifier TEXT NOT NULL,
  user_id INTEGER,
  created_at REAL NOT NULL
);

CREATE TABLE pending_links (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  google_sub TEXT NOT NULL,
  expires_at REAL NOT NULL
);
