import fcntl
import json
import os
import signal
import sys
import time
from datetime import datetime, timezone

from . import escpos_bytes, transport
from .db import connect, migrate
from .drafts import _tx

RETRY_DELAYS = (5, 10)  # waits between the 3 connect attempts


def _now():
    return datetime.now(timezone.utc).isoformat()


def recover(conn):
    with _tx(conn):
        conn.execute("UPDATE print_jobs SET state='uncertain', latest_error='interrupted by restart', updated_at=?"
                     " WHERE state='sending'", (_now(),))
        conn.execute("UPDATE print_attempts SET ended_at=?, delivery_state='uncertain', error='interrupted by restart'"
                     " WHERE ended_at IS NULL", (_now(),))


def claim(conn):
    """One transaction. Returns a job to send, or None."""
    with _tx(conn):
        job = conn.execute("SELECT * FROM print_jobs WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
        if job is None:
            return None
        snap = conn.execute("SELECT * FROM snapshots WHERE id=?", (job["snapshot_id"],)).fetchone()
        st = conn.execute("SELECT * FROM settings WHERE id=1").fetchone()
        cal = conn.execute("SELECT * FROM calibrations WHERE version=?", (st["active_calibration"],)).fetchone()
        transmitted = conn.execute("SELECT 1 FROM print_jobs WHERE snapshot_id=? AND state IN ('sent','uncertain')",
                                   (snap["id"],)).fetchone()
        reason = None
        if not transmitted and snap["calibration_version"] != cal["version"]:
            reason = "preview outdated"
        elif transmitted and snap["width"] > cal["width_px"]:
            reason = "does not fit"
        if reason:
            conn.execute("UPDATE print_jobs SET state='canceled', latest_error=?, updated_at=? WHERE id=?",
                         (reason, _now(), job["id"]))
            return None
        conn.execute("UPDATE print_jobs SET state='sending', updated_at=? WHERE id=?", (_now(), job["id"]))
        return {"id": job["id"], "sha": job["image_sha256"], "png": snap["png"], "host": st["printer_host"],
                "port": st["printer_port"], "cal": cal["version"], "feed": cal["feed_lines"]}


def _start_attempt(conn, job, number):
    settings = json.dumps({"host": job["host"], "port": job["port"], "calibration": job["cal"]})
    with _tx(conn):
        conn.execute("INSERT INTO print_attempts (job_id, started_at, transport_settings, number) VALUES (?,?,?,?)",
                     (job["id"], _now(), settings, number))


def _end(conn, job, state, delivery, error=None):
    with _tx(conn):
        conn.execute("UPDATE print_attempts SET ended_at=?, delivery_state=?, error=?"
                     " WHERE job_id=? AND ended_at IS NULL", (_now(), delivery, error, job["id"]))
        if state:
            conn.execute("UPDATE print_jobs SET state=?, latest_error=?, updated_at=? WHERE id=?",
                         (state, error, _now(), job["id"]))


def run_job(conn, job, connect_timeout, send_timeout, delays=RETRY_DELAYS, sleep=time.sleep):
    if not job["host"]:
        return _end(conn, job, "failed", "not_connected", "printer host not set")
    try:
        data = escpos_bytes.build(job["png"], job["sha"], job["feed"])
    except Exception as e:
        return _end(conn, job, "failed", "not_connected", f"build failed: {e}")
    for number in range(1, len(delays) + 2):
        _start_attempt(conn, job, number)
        try:
            transport.send(job["host"], job["port"], data, connect_timeout, send_timeout)
        except transport.NotConnected as e:
            last = number > len(delays)
            _end(conn, job, "failed" if last else None, "not_connected", str(e))
            if last:
                return
            sleep(delays[number - 1])
        except transport.Uncertain as e:
            return _end(conn, job, "uncertain", "uncertain", str(e))
        else:
            return _end(conn, job, "sent", "sent")


def main():
    db = os.environ.get("TASK_STAB_DB", "/data/task-stab.db")
    lock = open(os.path.join(os.path.dirname(os.path.abspath(db)), "worker.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another worker holds the lock", file=sys.stderr)
        sys.exit(1)
    conn = connect(db)
    migrate(conn)
    recover(conn)
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    ct = float(os.environ.get("TASK_STAB_CONNECT_TIMEOUT", 3))
    st = float(os.environ.get("TASK_STAB_SEND_TIMEOUT", 15))
    poll = float(os.environ.get("TASK_STAB_POLL_SECONDS", 1))
    delays = tuple(float(x) for x in os.environ.get("TASK_STAB_RETRY_DELAYS", "5,10").split(","))
    while not stop:
        job = claim(conn)
        if job:
            run_job(conn, job, ct, st, delays)
        elif not stop:
            time.sleep(poll)


if __name__ == "__main__":
    main()
