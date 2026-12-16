-- Session tracker schema v1 (PLAN.md section 5). Times are integer ms since epoch (UTC).
CREATE TABLE sessions (
  session_id        TEXT PRIMARY KEY,
  pid               INTEGER,
  proc_start        TEXT,
  launch_cwd        TEXT NOT NULL,
  current_cwd       TEXT,
  project_key       TEXT,
  transcript_path   TEXT,
  auto_name         TEXT,
  user_name         TEXT,
  model             TEXT,
  status            TEXT NOT NULL DEFAULT 'unknown',
  status_since      INTEGER NOT NULL,
  raw_status        TEXT,
  context_tokens    INTEGER,
  context_window    INTEGER,
  window_inferred   INTEGER NOT NULL DEFAULT 0,
  last_prompt       TEXT,
  last_activity_at  INTEGER,
  started_at        INTEGER,
  closed_at         INTEGER,
  user_created      INTEGER NOT NULL DEFAULT 1,
  seen_at           INTEGER,
  transcript_offset INTEGER NOT NULL DEFAULT 0,
  created_at        INTEGER NOT NULL,
  updated_at        INTEGER NOT NULL
);
CREATE INDEX sessions_open ON sessions(closed_at);
CREATE INDEX sessions_project ON sessions(project_key);

CREATE TABLE cards (
  card_id     INTEGER PRIMARY KEY,
  title       TEXT NOT NULL,
  default_cwd TEXT,
  position    INTEGER NOT NULL,
  collapsed   INTEGER NOT NULL DEFAULT 0,
  created_at  INTEGER NOT NULL,
  updated_at  INTEGER NOT NULL
);

CREATE TABLE card_membership (
  session_id TEXT PRIMARY KEY REFERENCES sessions(session_id) ON DELETE CASCADE,
  card_id    INTEGER NOT NULL REFERENCES cards(card_id) ON DELETE CASCADE,
  position   INTEGER NOT NULL,
  pinned     INTEGER NOT NULL DEFAULT 0,
  added_at   INTEGER NOT NULL
);
CREATE INDEX membership_card ON card_membership(card_id, position);

CREATE TABLE pending_launches (
  pid        INTEGER PRIMARY KEY,
  card_id    INTEGER REFERENCES cards(card_id) ON DELETE SET NULL,
  cwd        TEXT,
  resume_of  TEXT,
  created_at INTEGER NOT NULL
);

CREATE TABLE status_history (
  id         INTEGER PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
  status     TEXT NOT NULL,
  at         INTEGER NOT NULL,
  detail     TEXT
);
CREATE INDEX status_history_session ON status_history(session_id, at);

CREATE TABLE snapshots (
  snapshot_id    INTEGER PRIMARY KEY,
  session_id     TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE NO ACTION,
  project_key    TEXT,
  cwd            TEXT,
  created_at     INTEGER NOT NULL,
  kind           TEXT NOT NULL DEFAULT 'manual',
  title          TEXT NOT NULL,
  summary_md     TEXT NOT NULL,
  context_tokens INTEGER,
  tags           TEXT,
  files_touched  TEXT
);
CREATE INDEX snapshots_project ON snapshots(project_key, created_at);
CREATE VIRTUAL TABLE snapshots_fts USING fts5(title, summary_md, tags,
  content='snapshots', content_rowid='snapshot_id');

CREATE TRIGGER snapshots_ai AFTER INSERT ON snapshots BEGIN
  INSERT INTO snapshots_fts(rowid, title, summary_md, tags)
  VALUES (new.snapshot_id, new.title, new.summary_md, new.tags);
END;
CREATE TRIGGER snapshots_ad AFTER DELETE ON snapshots BEGIN
  INSERT INTO snapshots_fts(snapshots_fts, rowid, title, summary_md, tags)
  VALUES ('delete', old.snapshot_id, old.title, old.summary_md, old.tags);
END;
CREATE TRIGGER snapshots_au AFTER UPDATE ON snapshots BEGIN
  INSERT INTO snapshots_fts(snapshots_fts, rowid, title, summary_md, tags)
  VALUES ('delete', old.snapshot_id, old.title, old.summary_md, old.tags);
  INSERT INTO snapshots_fts(rowid, title, summary_md, tags)
  VALUES (new.snapshot_id, new.title, new.summary_md, new.tags);
END;

CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
