import sqlite3
import pytest
from task_stab.db import connect, migrate


def test_reopen_keeps_rows(tmp_path):
    p = tmp_path / "a.db"
    c = connect(p); migrate(c)
    c.execute("INSERT INTO sources (idempotency_key, text, created_at) VALUES ('k','t','now')")
    c.close()
    c = connect(p); migrate(c)
    assert c.execute("SELECT text FROM sources").fetchone()[0] == "t"


def test_migrate_twice_noop(tmp_path):
    c = connect(tmp_path / "a.db"); migrate(c); migrate(c)
    assert c.execute("SELECT count(*) FROM calibrations").fetchone()[0] == 2
    assert c.execute("PRAGMA user_version").fetchone()[0] == 6
    cal = c.execute("SELECT width_px, height_px, dpi, feed_lines, provisional FROM calibrations"
                    " WHERE version='munbyn-itpp047-2026-10-24'").fetchone()
    assert tuple(cal) == (576, 480, 203, 5, 0)
    assert c.execute("SELECT active_calibration FROM settings WHERE id=1").fetchone()[0] == "munbyn-itpp047-2026-10-24"


def test_fk_rejects_orphan_snapshot(tmp_path):
    c = connect(tmp_path / "a.db"); migrate(c)
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO snapshots (draft_id, revision, calibration_version, order_number, png, width, height, image_sha256, created_at) VALUES (99,1,'provisional-1',1,x'00',1,1,'h','n')")


def test_snapshot_immutable(tmp_path):
    c = connect(tmp_path / "a.db"); migrate(c)
    c.execute("INSERT INTO sources (idempotency_key, text, created_at) VALUES ('k','t','n')")
    c.execute("INSERT INTO drafts (source_id, state, created_at, updated_at) VALUES (1,'ready','n','n')")
    c.execute("INSERT INTO snapshots (draft_id, revision, calibration_version, order_number, png, width, height, image_sha256, created_at) VALUES (1,1,'provisional-1',1,x'00',1,1,'h','n')")
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("UPDATE snapshots SET png=x'01'")
