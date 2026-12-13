ALTER TABLE calibrations ADD COLUMN feed_lines INTEGER NOT NULL DEFAULT 4;
ALTER TABLE print_jobs ADD COLUMN kind TEXT NOT NULL DEFAULT 'confirm' CHECK (kind IN ('confirm','reprint'));
ALTER TABLE print_jobs ADD COLUMN updated_at TEXT;
ALTER TABLE print_attempts ADD COLUMN number INTEGER NOT NULL DEFAULT 1;
CREATE UNIQUE INDEX one_confirm_per_snapshot ON print_jobs(snapshot_id) WHERE kind = 'confirm' AND state != 'canceled';
CREATE INDEX print_jobs_state ON print_jobs(state, id);
