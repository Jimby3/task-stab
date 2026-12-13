CREATE TABLE web_sessions (
  id_hash TEXT PRIMARY KEY,
  csrf TEXT NOT NULL,
  verifier_gen TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE login_failures (id INTEGER PRIMARY KEY, client TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX login_failures_client ON login_failures(client, at);
