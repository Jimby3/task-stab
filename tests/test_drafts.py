import pytest

from task_stab import drafts
from task_stab.db import connect, migrate


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "t.db"); migrate(c)
    return c


def test_idempotent_create(conn):
    a, ca = drafts.create(conn, "k1", "text")
    b, cb = drafts.create(conn, "k1", "other")
    assert a["id"] == b["id"] and ca and not cb
    assert conn.execute("SELECT count(*) FROM sources").fetchone()[0] == 1


def test_incomplete_then_ready(conn):
    d, _ = drafts.create(conn, "k", "text")
    assert d["state"] == "incomplete" and d["revision"] == 0 and d["order_number"] is None
    with pytest.raises(drafts.NotFound):
        drafts.current_image(conn, d["id"])
    d = drafts.correct(conn, d["id"], 0, "Trash", None)
    assert d["state"] == "ready" and d["revision"] == 1 and d["order_number"] == 1
    assert drafts.current_image(conn, d["id"]).startswith(b"\x89PNG")


def test_create_with_title_is_ready(conn):
    d, _ = drafts.create(conn, "k", "text", title="Trash", discord={"thread": "T1"},
                         due_date="2026-10-25", assignee="Alex")
    assert d["state"] == "ready" and d["revision"] == 1 and d["discord"]["thread"] == "T1"
    assert d["due_date"] == "2026-10-25" and d["assignee"] == "Alex"


def test_correction_updates_metadata_and_keeps_old_snapshot(conn):
    d, _ = drafts.create(conn, "k", "text", title="Trash", due_date="2026-10-25", assignee="Alex")
    old = drafts.current_image(conn, d["id"])
    changed = drafts.correct(conn, d["id"], 1, "Trash", None, "2026-10-26", "Sam")
    assert changed["due_date"] == "2026-10-26" and changed["assignee"] == "Sam"
    assert drafts.snapshot_image(conn, 1) == old
    assert drafts.current_image(conn, d["id"]) != old


def test_stale_revision(conn):
    d, _ = drafts.create(conn, "k", "t", title="A")
    with pytest.raises(drafts.Conflict):
        drafts.correct(conn, d["id"], 0, "B", None)
    with pytest.raises(drafts.Conflict):
        drafts.cancel(conn, d["id"], 0)


def test_canceled(conn):
    d, _ = drafts.create(conn, "k", "t", title="A")
    drafts.cancel(conn, d["id"], 1)
    with pytest.raises(drafts.Conflict):
        drafts.correct(conn, d["id"], 1, "B", None)
    assert drafts.current_image(conn, d["id"])  # snapshots stay
    assert drafts.recent(conn)[0]["state"] == "canceled"


def test_overflow_saves_nothing(conn):
    d, _ = drafts.create(conn, "k", "t", title="A")
    with pytest.raises(drafts.Overflow):
        drafts.correct(conn, d["id"], 1, "word " * 60, None)
    after = drafts.get(conn, d["id"])
    assert after["revision"] == 1 and after["title"] == "A"
    assert conn.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 1


def test_overflow_on_first_ready_keeps_source_and_number(conn):
    with pytest.raises(drafts.Overflow):
        drafts.create(conn, "k", "t", title="word " * 60)
    assert conn.execute("SELECT count(*) FROM sources").fetchone()[0] == 1
    d, _ = drafts.create(conn, "k2", "t", title="ok")
    assert d["order_number"] == 1


def test_order_number_stable(conn):
    d, _ = drafts.create(conn, "k", "t", title="A")
    e, _ = drafts.create(conn, "k2", "t", title="B")
    d2 = drafts.correct(conn, d["id"], 1, "A2", None)
    assert d["order_number"] == d2["order_number"] == 1 and e["order_number"] == 2


def test_calibration_change_new_snapshot_old_bytes_same(conn):
    d, _ = drafts.create(conn, "k", "t", title="A")
    old = drafts.current_image(conn, d["id"])
    conn.execute("INSERT INTO calibrations SELECT 'm-1', 576, 800, dpi, margin_px, title_start_px,"
                 " title_min_px, description_px, 0, feed_lines FROM calibrations WHERE version='munbyn-itpp047-2026-10-24'")
    conn.execute("UPDATE settings SET active_calibration='m-1'")
    new = drafts.current_image(conn, d["id"])
    assert new != old
    assert conn.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 2
    first = conn.execute("SELECT id FROM snapshots ORDER BY id").fetchone()[0]
    assert drafts.snapshot_image(conn, first) == old
