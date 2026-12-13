import pytest

from task_stab import drafts, jobs
from task_stab.db import connect, migrate


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "t.db"); migrate(c)
    return c


def ready(conn, key="d", title="Trash"):
    d, _ = drafts.create(conn, key, "text", title=title)
    return d


def code(exc):
    return exc.value.code


def test_confirm_queues_and_replays(conn):
    d = ready(conn)
    a = jobs.confirm(conn, d["id"], 1, "k1")
    b = jobs.confirm(conn, d["id"], 1, "k1")
    assert a["id"] == b["id"] and a["state"] == "queued" and a["kind"] == "confirm"
    assert conn.execute("SELECT count(*) FROM print_jobs").fetchone()[0] == 1


def test_key_reuse_other_payload(conn):
    d, e = ready(conn), ready(conn, "e")
    jobs.confirm(conn, d["id"], 1, "k")
    with pytest.raises(jobs.JobError) as x:
        jobs.confirm(conn, e["id"], 1, "k")
    assert code(x) == "key_reuse"


def test_new_key_on_confirmed_snapshot(conn):
    d = ready(conn)
    jobs.confirm(conn, d["id"], 1, "k1")
    with pytest.raises(jobs.JobError) as x:
        jobs.confirm(conn, d["id"], 1, "k2")
    assert code(x) == "already_confirmed"


def test_stale_revision_and_canceled(conn):
    d = ready(conn)
    drafts.correct(conn, d["id"], 1, "New", None)
    with pytest.raises(jobs.JobError) as x:
        jobs.confirm(conn, d["id"], 1, "k")
    assert code(x) == "stale_revision"
    drafts.cancel(conn, d["id"], 2)
    with pytest.raises(jobs.JobError) as x:
        jobs.confirm(conn, d["id"], 2, "k2")
    assert code(x) == "draft_canceled"


def test_preview_outdated(conn):
    d = ready(conn)
    conn.execute("INSERT INTO calibrations SELECT 'v2', width_px, height_px, dpi, margin_px, title_start_px,"
                 " title_min_px, description_px, 0, feed_lines FROM calibrations WHERE version='munbyn-itpp047-2026-10-24'")
    conn.execute("UPDATE settings SET active_calibration='v2'")
    with pytest.raises(jobs.JobError) as x:
        jobs.confirm(conn, d["id"], 1, "k")
    assert code(x) == "preview_outdated"


def test_reprint_rules(conn):
    d = ready(conn)
    snap = d["current_snapshot_id"]
    j = jobs.confirm(conn, d["id"], 1, "k1")
    with pytest.raises(jobs.JobError) as x:
        jobs.reprint(conn, snap, "r1")
    assert code(x) == "job_active"
    conn.execute("UPDATE print_jobs SET state='sent'")
    r = jobs.reprint(conn, snap, "r1")
    assert r["kind"] == "reprint" and r["snapshot_id"] == snap and r["image_sha256"] == j["image_sha256"]
    assert jobs.reprint(conn, snap, "r1")["id"] == r["id"]
    conn.execute("UPDATE print_jobs SET state='uncertain'")
    conn.execute("UPDATE calibrations SET width_px=100")
    conn.execute("UPDATE print_jobs SET state='sent'")
    with pytest.raises(jobs.JobError) as x:
        jobs.reprint(conn, snap, "r2")
    assert code(x) == "does_not_fit"


def test_reprint_untransmitted_old_calibration(conn):
    d = ready(conn)
    jobs.confirm(conn, d["id"], 1, "k")
    conn.execute("UPDATE print_jobs SET state='failed'")
    conn.execute("INSERT INTO calibrations SELECT 'v2', width_px, height_px, dpi, margin_px, title_start_px,"
                 " title_min_px, description_px, 0, feed_lines FROM calibrations WHERE version='munbyn-itpp047-2026-10-24'")
    conn.execute("UPDATE settings SET active_calibration='v2'")
    with pytest.raises(jobs.JobError) as x:
        jobs.reprint(conn, d["current_snapshot_id"], "r")
    assert code(x) == "preview_outdated"


@pytest.mark.parametrize("state", ["sending", "sent", "failed", "uncertain", "canceled"])
def test_cancel_only_queued(conn, state):
    d = ready(conn)
    j = jobs.confirm(conn, d["id"], 1, "k")
    conn.execute("UPDATE print_jobs SET state=?", (state,))
    with pytest.raises(jobs.JobError) as x:
        jobs.cancel(conn, j["id"])
    assert code(x) == "not_queued"


def test_cancel_queued_and_draft_cancel(conn):
    d = ready(conn)
    j = jobs.confirm(conn, d["id"], 1, "k")
    assert jobs.cancel(conn, j["id"])["state"] == "canceled"
    e = ready(conn, "e")
    j2 = jobs.confirm(conn, e["id"], 1, "k2")
    drafts.cancel(conn, e["id"], 1)
    assert jobs.get(conn, j2["id"])["state"] == "canceled"


def test_unreported_outcomes(conn):
    d, _ = drafts.create(conn, "o", "text", {"thread": "T"}, title="Trash")
    j = jobs.confirm(conn, d["id"], 1, "k")
    assert jobs.unreported(conn) == []  # queued is not an outcome
    conn.execute("UPDATE print_jobs SET state='sent' WHERE id=?", (j["id"],))
    out = jobs.unreported(conn)
    assert [(o["job_id"], o["thread"], o["state"], o["order_number"]) for o in out] == [(j["id"], "T", "sent", 1)]
    jobs.mark_reported(conn, j["id"], "m1")
    assert jobs.unreported(conn) == []
    with pytest.raises(drafts.NotFound):
        jobs.mark_reported(conn, 999, "m")
