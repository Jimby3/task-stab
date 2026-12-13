import os
import signal
import subprocess
import sys
import time
import hashlib
import io

import pytest

from task_stab import drafts, escpos_bytes, jobs, transport, worker
from task_stab.db import connect, migrate
from tests.fake_printer import FakePrinter, closed_port


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "t.db"); migrate(c)
    return c


def queue(conn, port, key="k", title="Trash"):
    conn.execute("UPDATE settings SET printer_host='127.0.0.1', printer_port=?", (port,))
    d, _ = drafts.create(conn, key, "text", title=title)
    return jobs.confirm(conn, d["id"], 1, key)


def snapshot_png(conn, job):
    return conn.execute("SELECT png FROM snapshots WHERE id=?", (job["snapshot_id"],)).fetchone()["png"]


def run_once(conn, **kw):
    job = worker.claim(conn)
    assert job
    worker.run_job(conn, job, 1, 1, delays=kw.get("delays", (0, 0)), sleep=lambda s: None)
    return job


def test_exact_bytes_and_order(conn):
    p = FakePrinter()
    j = queue(conn, p.port)
    job = run_once(conn)
    time.sleep(0.2)
    got = p.received[0]
    cal = conn.execute("SELECT c.feed_lines FROM calibrations c JOIN settings s"
                       " ON s.active_calibration=c.version WHERE s.id=1").fetchone()[0]
    assert got == escpos_bytes.build(snapshot_png(conn, j), j["image_sha256"], cal)
    assert got.index(b"\x1d" b"v0") < got.index(b"\x1bd" + bytes([cal])) < got.rindex(escpos_bytes.CUT)
    assert got.count(escpos_bytes.CUT) == 1
    assert jobs.get(conn, j["id"])["state"] == "sent"
    a = jobs.get(conn, j["id"])["attempts"][0]
    assert a["delivery_state"] == "sent" and "127.0.0.1" in a["transport_settings"]


def test_hash_mismatch_raises(conn):
    with pytest.raises(ValueError):
        escpos_bytes.build(b"x", "0" * 64, 4)


def test_connect_retry_then_failed(conn):
    j = queue(conn, closed_port())
    run_once(conn)
    r = jobs.get(conn, j["id"])
    assert r["state"] == "failed" and len(r["attempts"]) == 3
    assert [a["delivery_state"] for a in r["attempts"]] == ["not_connected"] * 3


@pytest.mark.parametrize("mode", ["close_after", "stall_after"])
def test_uncertain_no_retry(conn, mode):
    import hashlib
    import io
    from PIL import Image
    # tall noise image: the payload is larger than the socket buffers, so the failure shows during sendall
    img = Image.frombytes("L", (576, 30000), os.urandom(576 * 30000)).convert("1")
    buf = io.BytesIO(); img.save(buf, "PNG"); png = buf.getvalue()
    p = FakePrinter(mode, 50)
    j = {"id": 1, "png": png, "sha": hashlib.sha256(png).hexdigest(), "host": "127.0.0.1", "port": p.port,
         "cal": "c", "feed": 4}
    conn.execute("UPDATE settings SET printer_host='x'")
    d, _ = drafts.create(conn, "k", "t", title="T")
    real = jobs.confirm(conn, d["id"], 1, "k")
    j["id"] = real["id"]
    worker.claim(conn)
    worker.run_job(conn, j, 1, 1, delays=(0, 0), sleep=lambda s: None)
    r = jobs.get(conn, real["id"])
    assert r["state"] == "uncertain" and len(r["attempts"]) == 1 and p.connections == 1


def test_later_job_sends_after_uncertain_job(conn):
    p = FakePrinter("close_after", 50)
    from PIL import Image

    draft, _ = drafts.create(conn, "interrupted", "source", title="Interrupted")
    image = Image.effect_noise((576, 30000), 100).convert("1")
    png = io.BytesIO()
    image.save(png, "PNG")
    cal = conn.execute("SELECT active_calibration FROM settings WHERE id=1").fetchone()[0]
    conn.execute("INSERT INTO snapshots (draft_id, revision, calibration_version, order_number, png, width, height,"
                 " image_sha256, created_at) VALUES (?, 2, ?, 2, ?, 576, 30000, ?, 'now')",
                 (draft["id"], cal, png.getvalue(), hashlib.sha256(png.getvalue()).hexdigest()))
    conn.execute("INSERT INTO print_jobs (snapshot_id, confirmation_key, state, image_sha256, created_at, updated_at)"
                 " VALUES (2, 'interrupted-job', 'queued', ?, 'now', 'now')",
                 (hashlib.sha256(png.getvalue()).hexdigest(),))
    first_id = conn.execute("SELECT id FROM print_jobs WHERE confirmation_key='interrupted-job'").fetchone()[0]
    later = queue(conn, p.port, "later", "Later")

    run_once(conn)
    assert jobs.get(conn, first_id)["state"] == "uncertain"

    p.mode = "ok"
    run_once(conn)

    assert jobs.get(conn, later["id"])["state"] == "sent"
    assert p.connections == 2


def test_serial_and_one_connection_each(conn):
    p = FakePrinter()
    queue(conn, p.port, "a", "A")
    queue(conn, p.port, "b", "B")
    run_once(conn); run_once(conn)
    time.sleep(0.2)
    assert p.connections == 2 and p.max_active == 1
    assert worker.claim(conn) is None


def test_missing_host_fails(conn):
    d, _ = drafts.create(conn, "k", "t", title="T")
    j = jobs.confirm(conn, d["id"], 1, "k")
    run_once(conn)
    r = jobs.get(conn, j["id"])
    assert r["state"] == "failed" and "host" in r["error"]


def test_stale_calibration_canceled_at_pickup(conn):
    j = queue(conn, 1)
    conn.execute("INSERT INTO calibrations SELECT 'v2', width_px, height_px, dpi, margin_px, title_start_px,"
                 " title_min_px, description_px, 0, feed_lines FROM calibrations WHERE version='munbyn-itpp047-2026-10-24'")
    conn.execute("UPDATE settings SET active_calibration='v2'")
    assert worker.claim(conn) is None
    r = jobs.get(conn, j["id"])
    assert r["state"] == "canceled" and r["error"] == "preview outdated" and not r["attempts"]


def test_recover_marks_uncertain(conn):
    j = queue(conn, 1)
    worker.claim(conn)
    worker._start_attempt(conn, {"id": j["id"], "host": "h", "port": 1, "cal": "c"}, 1)
    worker.recover(conn)
    r = jobs.get(conn, j["id"])
    assert r["state"] == "uncertain" and r["error"] == "interrupted by restart"
    assert r["attempts"][0]["ended_at"]


def test_failure_preserves_other_rows(conn):
    queue(conn, closed_port(), "x", "X")
    before = [tuple(r) for t in ("drafts", "snapshots", "notifications", "sources")
              for r in conn.execute(f"SELECT * FROM {t}")]
    run_once(conn)
    after = [tuple(r) for t in ("drafts", "snapshots", "notifications", "sources")
             for r in conn.execute(f"SELECT * FROM {t}")]
    assert before == after


def test_no_open_transaction_during_socket_call(conn, monkeypatch):
    queue(conn, closed_port())
    seen = []

    def spy(*a, **k):
        seen.append(conn.in_transaction)
        raise transport.NotConnected("spy")

    monkeypatch.setattr(transport, "send", spy)
    run_once(conn)
    assert seen and not any(seen)


def test_kill_during_send_then_restart(tmp_path):
    db = tmp_path / "w.db"
    c = connect(db); migrate(c)
    p = FakePrinter("stall_after", 100)
    j = queue(c, p.port)
    env = {**os.environ, "TASK_STAB_DB": str(db), "TASK_STAB_SEND_TIMEOUT": "60", "TASK_STAB_POLL_SECONDS": "0.1"}
    w = subprocess.Popen([sys.executable, "-m", "task_stab.worker"], env=env)
    for _ in range(100):
        if p.connections:
            break
        time.sleep(0.1)
    # make sure the worker is blocked in sendall: payload is bigger than the buffer only for large PNGs,
    # so wait until the job is in sending and the printer has seen the bytes.
    time.sleep(0.5)
    w.send_signal(signal.SIGKILL); w.wait()
    assert jobs.get(c, j["id"])["state"] in ("sending", "sent")
    w2 = subprocess.Popen([sys.executable, "-m", "task_stab.worker"], env=env)
    time.sleep(1)
    w2.send_signal(signal.SIGTERM); w2.wait(timeout=5)
    r = jobs.get(c, j["id"])
    assert p.connections == 1
    assert r["state"] in ("uncertain", "sent")


def test_second_worker_exits(tmp_path):
    db = tmp_path / "w.db"
    env = {**os.environ, "TASK_STAB_DB": str(db), "TASK_STAB_POLL_SECONDS": "0.1"}
    w1 = subprocess.Popen([sys.executable, "-m", "task_stab.worker"], env=env)
    time.sleep(1)
    w2 = subprocess.run([sys.executable, "-m", "task_stab.worker"], env=env, timeout=10)
    w1.send_signal(signal.SIGTERM); w1.wait(timeout=5)
    assert w2.returncode == 1
