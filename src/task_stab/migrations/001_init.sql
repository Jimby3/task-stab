CREATE TABLE calibrations (
  version TEXT PRIMARY KEY,
  width_px INTEGER NOT NULL, height_px INTEGER NOT NULL, dpi INTEGER NOT NULL,
  margin_px INTEGER NOT NULL, title_start_px INTEGER NOT NULL, title_min_px INTEGER NOT NULL,
  description_px INTEGER NOT NULL, provisional INTEGER NOT NULL DEFAULT 0
);
INSERT INTO calibrations VALUES ('provisional-1', 576, 640, 203, 16, 112, 56, 28, 1);

CREATE TABLE settings (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  printer_host TEXT NOT NULL DEFAULT '',
  printer_port INTEGER NOT NULL DEFAULT 9100 CHECK (printer_port BETWEEN 1 AND 65535),
  active_calibration TEXT NOT NULL REFERENCES calibrations(version)
);
INSERT INTO settings (id, active_calibration) VALUES (1, 'provisional-1');

CREATE TABLE order_seq (id INTEGER PRIMARY KEY CHECK (id = 1), last INTEGER NOT NULL);
INSERT INTO order_seq VALUES (1, 0);

CREATE TABLE sources (
  id INTEGER PRIMARY KEY,
  idempotency_key TEXT NOT NULL UNIQUE,
  text TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE drafts (
  id INTEGER PRIMARY KEY,
  source_id INTEGER NOT NULL UNIQUE REFERENCES sources(id),
  title TEXT, description TEXT,
  revision INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL CHECK (state IN ('incomplete','ready','canceled')),
  order_number INTEGER UNIQUE,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE discord_context (
  draft_id INTEGER PRIMARY KEY REFERENCES drafts(id),
  guild TEXT, channel TEXT, source_message TEXT, thread TEXT,
  preview_message TEXT, current_question TEXT
);

CREATE TABLE snapshots (
  id INTEGER PRIMARY KEY,
  draft_id INTEGER NOT NULL REFERENCES drafts(id),
  revision INTEGER NOT NULL,
  calibration_version TEXT NOT NULL REFERENCES calibrations(version),
  order_number INTEGER NOT NULL,
  png BLOB NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
  image_sha256 TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE (draft_id, revision, calibration_version)
);
CREATE TRIGGER snapshots_immutable BEFORE UPDATE ON snapshots
BEGIN SELECT RAISE(ABORT, 'snapshots are immutable'); END;

CREATE TABLE print_jobs (
  id INTEGER PRIMARY KEY,
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  confirmation_key TEXT NOT NULL UNIQUE,
  state TEXT NOT NULL CHECK (state IN ('queued','sending','sent','failed','uncertain','canceled')),
  image_sha256 TEXT NOT NULL, created_at TEXT NOT NULL, latest_error TEXT
);

CREATE TABLE print_attempts (
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL REFERENCES print_jobs(id),
  started_at TEXT NOT NULL, ended_at TEXT, delivery_state TEXT, error TEXT,
  transport_settings TEXT NOT NULL
);

CREATE TABLE notifications (
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL REFERENCES print_jobs(id),
  kind TEXT NOT NULL, discord_channel TEXT, discord_message TEXT,
  state TEXT NOT NULL, error TEXT
);
