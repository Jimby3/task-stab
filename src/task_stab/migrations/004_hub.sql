CREATE TABLE corrections (
  id INTEGER PRIMARY KEY,
  draft_id INTEGER NOT NULL REFERENCES drafts(id),
  message_id TEXT NOT NULL UNIQUE,
  author_id TEXT, text TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX corrections_draft ON corrections(draft_id, id);
ALTER TABLE print_jobs ADD COLUMN reported_message TEXT;
