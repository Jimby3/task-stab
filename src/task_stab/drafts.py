import hashlib
from contextlib import contextmanager
from datetime import datetime, timezone

from .render import Overflow, render

__all__ = ["Conflict", "NotFound", "Overflow", "create", "correct", "cancel", "set_discord",
           "get", "by_thread", "add_correction", "current_image", "snapshot_image", "recent"]

DISCORD_FIELDS = ("guild", "channel", "source_message", "thread", "preview_message", "current_question")
UNSET = object()


class Conflict(Exception):
    pass


class NotFound(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _tx(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _active_cal(conn):
    return conn.execute(
        "SELECT c.* FROM calibrations c JOIN settings s ON s.active_calibration = c.version"
    ).fetchone()


def _draft_row(conn, draft_id):
    row = conn.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
    if row is None:
        raise NotFound(f"draft {draft_id}")
    return row


def _snapshot(conn, draft, cal):
    png = render(draft["title"], draft["description"], draft["order_number"], cal,
                 draft["due_date"], draft["assignee"])
    conn.execute(
        "INSERT INTO snapshots (draft_id, revision, calibration_version, order_number, png, width,"
        " height, image_sha256, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (draft["id"], draft["revision"], cal["version"], draft["order_number"], png,
         cal["width_px"], cal["height_px"], hashlib.sha256(png).hexdigest(), _now()),
    )


def _make_ready(conn, draft_id, expected_revision, title, description, due_date=None, assignee=None):
    """Apply a valid title and description. Caller owns the transaction."""
    d = _draft_row(conn, draft_id)
    if d["state"] == "canceled" or d["revision"] != expected_revision:
        raise Conflict("stale revision or canceled draft")
    order = d["order_number"]
    if order is None:
        order = conn.execute("UPDATE order_seq SET last = last + 1 RETURNING last").fetchone()[0]
    conn.execute(
        "UPDATE drafts SET title=?, description=?, due_date=?, assignee=?, revision=revision+1, state='ready',"
        " order_number=?, updated_at=? WHERE id=?",
        (title, description, d["due_date"] if due_date is UNSET else due_date,
         d["assignee"] if assignee is UNSET else assignee, order, _now(), draft_id),
    )
    _snapshot(conn, _draft_row(conn, draft_id), _active_cal(conn))


def create(conn, key, text, discord=None, title=None, description=None, due_date=None, assignee=None):
    """Returns (draft, created). The source commits before any rendering."""
    with _tx(conn):
        src = conn.execute("SELECT id FROM sources WHERE idempotency_key=?", (key,)).fetchone()
        if src:
            d = conn.execute("SELECT id FROM drafts WHERE source_id=?", (src["id"],)).fetchone()
            existing = d["id"]
        else:
            existing = None
            sid = conn.execute(
                "INSERT INTO sources (idempotency_key, text, created_at) VALUES (?,?,?)",
                (key, text, _now()),
            ).lastrowid
            now = _now()
            did = conn.execute(
                "INSERT INTO drafts (source_id, state, created_at, updated_at)"
                " VALUES (?, 'incomplete', ?, ?)", (sid, now, now),
            ).lastrowid
            ctx = {k: (discord or {}).get(k) for k in DISCORD_FIELDS}
            conn.execute(
                f"INSERT INTO discord_context (draft_id, {', '.join(DISCORD_FIELDS)})"
                f" VALUES (?{', ?' * len(DISCORD_FIELDS)})", (did, *ctx.values()),
            )
    if existing is not None:
        return get(conn, existing), False
    if title:
        with _tx(conn):
            _make_ready(conn, did, 0, title, description, due_date, assignee)
    return get(conn, did), True


def correct(conn, draft_id, expected_revision, title, description, due_date=UNSET, assignee=UNSET):
    with _tx(conn):
        _make_ready(conn, draft_id, expected_revision, title, description, due_date, assignee)
    return get(conn, draft_id)


def cancel(conn, draft_id, expected_revision):
    with _tx(conn):
        d = _draft_row(conn, draft_id)
        if d["state"] == "canceled" or d["revision"] != expected_revision:
            raise Conflict("stale revision or canceled draft")
        conn.execute("UPDATE drafts SET state='canceled', updated_at=? WHERE id=?", (_now(), draft_id))
        from .jobs import cancel_queued_for_draft  # jobs imports this module

        cancel_queued_for_draft(conn, draft_id)
    return get(conn, draft_id)


def set_discord(conn, draft_id, **fields):
    fields = {k: v for k, v in fields.items() if k in DISCORD_FIELDS}
    with _tx(conn):
        _draft_row(conn, draft_id)
        if fields:
            sets = ", ".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE discord_context SET {sets} WHERE draft_id=?", (*fields.values(), draft_id))
    return get(conn, draft_id)


def _view(conn, d):
    source = conn.execute("SELECT text FROM sources WHERE id=?", (d["source_id"],)).fetchone()
    last = conn.execute("SELECT text FROM corrections WHERE draft_id=? ORDER BY id DESC LIMIT 5",
                        (d["id"],)).fetchall()
    confirmed = conn.execute(
        "SELECT 1 FROM print_jobs j JOIN snapshots s ON s.id=j.snapshot_id"
        " WHERE s.draft_id=? AND j.kind='confirm' AND j.state!='canceled'", (d["id"],)).fetchone()
    ctx = conn.execute("SELECT * FROM discord_context WHERE draft_id=?", (d["id"],)).fetchone()
    snap = conn.execute(
        "SELECT id FROM snapshots WHERE draft_id=? AND revision=? ORDER BY id DESC LIMIT 1",
        (d["id"], d["revision"]),
    ).fetchone()
    return {
        "id": d["id"], "title": d["title"], "description": d["description"],
        "due_date": d["due_date"], "assignee": d["assignee"],
        "revision": d["revision"], "state": d["state"], "order_number": d["order_number"],
        "discord": {k: ctx[k] for k in DISCORD_FIELDS},
        "current_snapshot_id": snap["id"] if snap else None,
        "source_text": source["text"], "confirmed": confirmed is not None,
        "recent_corrections": [r["text"] for r in reversed(last)],
    }


def get(conn, draft_id):
    return _view(conn, _draft_row(conn, draft_id))


def by_thread(conn, thread):
    row = conn.execute("SELECT d.* FROM drafts d JOIN discord_context c ON c.draft_id=d.id WHERE c.thread=?",
                       (thread,)).fetchone()
    if row is None:
        raise NotFound(f"thread {thread}")
    return _view(conn, row)


def add_correction(conn, draft_id, message_id, author_id, text):
    """A known message_id is a no-op. A confirmed or canceled draft refuses."""
    with _tx(conn):
        d = _draft_row(conn, draft_id)
        if conn.execute("SELECT 1 FROM corrections WHERE message_id=?", (message_id,)).fetchone() is None:
            if d["state"] == "canceled" or _view(conn, d)["confirmed"]:
                raise Conflict("draft is confirmed or canceled")
            conn.execute("INSERT INTO corrections (draft_id, message_id, author_id, text, created_at)"
                         " VALUES (?,?,?,?,?)", (draft_id, message_id, author_id, text, _now()))
    return get(conn, draft_id)


def current_image(conn, draft_id):
    d = _draft_row(conn, draft_id)
    if d["state"] == "incomplete":
        raise NotFound("draft has no image yet")
    cal = _active_cal(conn)
    q = "SELECT png FROM snapshots WHERE draft_id=? AND revision=? AND calibration_version=?"
    row = conn.execute(q, (draft_id, d["revision"], cal["version"])).fetchone()
    if row is None:
        with _tx(conn):
            _snapshot(conn, d, cal)
        row = conn.execute(q, (draft_id, d["revision"], cal["version"])).fetchone()
    return row["png"]


def snapshot_image(conn, snapshot_id):
    row = conn.execute("SELECT png FROM snapshots WHERE id=?", (snapshot_id,)).fetchone()
    if row is None:
        raise NotFound(f"snapshot {snapshot_id}")
    return row["png"]


def recent(conn, limit=20):
    rows = conn.execute(
        "SELECT * FROM drafts WHERE state IN ('ready','canceled') ORDER BY order_number DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [_view(conn, r) for r in rows]
