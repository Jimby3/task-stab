import sqlite3

import pytest

from scripts.restore import restore_backup
from task_stab import drafts
from task_stab.db import connect, migrate
from task_stab.jobs import confirm


def make_job(conn, key, state):
    draft, _ = drafts.create(conn, key, "source", title=key)
    job = confirm(conn, draft["id"], 1, key)
    conn.execute("UPDATE print_jobs SET state=? WHERE id=?", (state, job["id"]))
    return job["id"]


def test_restore_quarantines_queued_and_sending_jobs(tmp_path):
    source = tmp_path / "source.db"
    conn = connect(source)
    migrate(conn)
    queued = make_job(conn, "queued", "queued")
    sending = make_job(conn, "sending", "sending")
    sent = make_job(conn, "sent", "sent")
    conn.execute("INSERT INTO print_attempts (job_id, started_at, transport_settings) VALUES (?, 'now', '{}')",
                 (sending,))
    conn.close()
    backup = tmp_path / "backup.db"
    read = sqlite3.connect(source)
    saved = sqlite3.connect(backup)
    read.backup(saved)
    saved.close()
    read.close()

    restored = restore_backup(backup, tmp_path / "restored.db")

    check = sqlite3.connect(restored)
    states = dict(check.execute("SELECT id, state FROM print_jobs"))
    assert states == {queued: "canceled", sending: "uncertain", sent: "sent"}
    attempt = check.execute("SELECT ended_at, delivery_state FROM print_attempts").fetchone()
    assert attempt[0] and attempt[1] == "uncertain"
    assert check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert check.execute("PRAGMA foreign_key_check").fetchall() == []
    check.close()
    assert restored.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        restore_backup(backup, restored)
