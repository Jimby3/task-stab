from datetime import datetime, timezone

from .drafts import NotFound, _draft_row, _tx

__all__ = ["JobError", "confirm", "reprint", "cancel", "get", "list_for_snapshot", "cancel_queued_for_draft",
           "unreported", "mark_reported"]


class JobError(Exception):
    """A 409 case. `code` is the short machine code the API returns."""

    def __init__(self, code, message=None):
        super().__init__(message or code)
        self.code = code


def _now():
    return datetime.now(timezone.utc).isoformat()


def _cal(conn):
    return conn.execute(
        "SELECT c.* FROM calibrations c JOIN settings s ON s.active_calibration = c.version"
    ).fetchone()


def _insert(conn, snapshot, key, kind):
    now = _now()
    jid = conn.execute(
        "INSERT INTO print_jobs (snapshot_id, confirmation_key, state, image_sha256, created_at, updated_at, kind)"
        " VALUES (?, ?, 'queued', ?, ?, ?, ?)",
        (snapshot["id"], key, snapshot["image_sha256"], now, now, kind),
    ).lastrowid
    return jid


def confirm(conn, draft_id, revision, key):
    with _tx(conn):
        prior = conn.execute("SELECT j.id, j.kind, s.draft_id, s.revision FROM print_jobs j"
                             " JOIN snapshots s ON s.id = j.snapshot_id WHERE confirmation_key=?", (key,)).fetchone()
        if prior:
            if (prior["kind"], prior["draft_id"], prior["revision"]) != ("confirm", draft_id, revision):
                raise JobError("key_reuse")
            return get(conn, prior["id"])
        d = _draft_row(conn, draft_id)
        if d["state"] == "canceled":
            raise JobError("draft_canceled")
        if d["revision"] != revision or d["state"] != "ready":
            raise JobError("stale_revision")
        snap = conn.execute("SELECT * FROM snapshots WHERE draft_id=? AND revision=? ORDER BY id DESC LIMIT 1",
                            (draft_id, revision)).fetchone()
        if snap["calibration_version"] != _cal(conn)["version"]:
            raise JobError("preview_outdated")
        if conn.execute("SELECT 1 FROM print_jobs WHERE snapshot_id=? AND kind='confirm' AND state!='canceled'",
                        (snap["id"],)).fetchone():
            raise JobError("already_confirmed")
        jid = _insert(conn, snap, key, "confirm")
    return get(conn, jid)


def reprint(conn, snapshot_id, key):
    with _tx(conn):
        snap = conn.execute("SELECT * FROM snapshots WHERE id=?", (snapshot_id,)).fetchone()
        if snap is None:
            raise NotFound(f"snapshot {snapshot_id}")
        prior = conn.execute("SELECT id, snapshot_id FROM print_jobs WHERE confirmation_key=?", (key,)).fetchone()
        if prior:
            if prior["snapshot_id"] != snapshot_id:
                raise JobError("key_reuse")
            return get(conn, prior["id"])
        if conn.execute("SELECT 1 FROM print_jobs WHERE snapshot_id=? AND state IN ('queued','sending')",
                        (snapshot_id,)).fetchone():
            raise JobError("job_active")
        cal = _cal(conn)
        transmitted = conn.execute("SELECT 1 FROM print_jobs WHERE snapshot_id=? AND state IN ('sent','uncertain')",
                                   (snapshot_id,)).fetchone()
        if not transmitted and snap["calibration_version"] != cal["version"]:
            raise JobError("preview_outdated")
        if transmitted and snap["width"] > cal["width_px"]:
            raise JobError("does_not_fit")
        jid = _insert(conn, snap, key, "reprint")
    return get(conn, jid)


def cancel(conn, job_id):
    with _tx(conn):
        n = conn.execute("UPDATE print_jobs SET state='canceled', latest_error='canceled', updated_at=?"
                         " WHERE id=? AND state='queued'", (_now(), job_id)).rowcount
        if n == 0:
            if conn.execute("SELECT 1 FROM print_jobs WHERE id=?", (job_id,)).fetchone() is None:
                raise NotFound(f"job {job_id}")
            raise JobError("not_queued")
    return get(conn, job_id)


def cancel_queued_for_draft(conn, draft_id):
    """Caller owns the transaction."""
    conn.execute("UPDATE print_jobs SET state='canceled', latest_error='draft canceled', updated_at=?"
                 " WHERE state='queued' AND snapshot_id IN (SELECT id FROM snapshots WHERE draft_id=?)",
                 (_now(), draft_id))


def _view(conn, j):
    attempts = conn.execute("SELECT * FROM print_attempts WHERE job_id=? ORDER BY number", (j["id"],)).fetchall()
    return {
        "id": j["id"], "snapshot_id": j["snapshot_id"], "kind": j["kind"], "state": j["state"],
        "image_sha256": j["image_sha256"], "error": j["latest_error"],
        "created_at": j["created_at"], "updated_at": j["updated_at"],
        "attempts": [{k: a[k] for k in ("number", "started_at", "ended_at", "delivery_state", "error",
                                         "transport_settings")} for a in attempts],
    }


def get(conn, job_id):
    j = conn.execute("SELECT * FROM print_jobs WHERE id=?", (job_id,)).fetchone()
    if j is None:
        raise NotFound(f"job {job_id}")
    return _view(conn, j)


def list_for_snapshot(conn, snapshot_id):
    rows = conn.execute("SELECT * FROM print_jobs WHERE snapshot_id=? ORDER BY id DESC", (snapshot_id,)).fetchall()
    return [_view(conn, r) for r in rows]


def unreported(conn):
    """Finished jobs of drafts with a Discord thread that Hub has not yet posted."""
    rows = conn.execute(
        "SELECT j.id AS job_id, s.draft_id, c.thread, j.state, j.latest_error AS error, s.order_number,"
        " j.kind, j.snapshot_id FROM print_jobs j JOIN snapshots s ON s.id=j.snapshot_id"
        " JOIN discord_context c ON c.draft_id=s.draft_id"
        " WHERE j.state IN ('sent','failed','uncertain') AND j.reported_message IS NULL"
        " AND c.thread IS NOT NULL ORDER BY j.id").fetchall()
    return [dict(r) for r in rows]


def mark_reported(conn, job_id, message_id):
    with _tx(conn):
        if conn.execute("UPDATE print_jobs SET reported_message=? WHERE id=?",
                        (message_id, job_id)).rowcount == 0:
            raise NotFound(f"job {job_id}")
