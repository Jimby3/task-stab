import sqlite3

import pytest

from scripts.backup import create_backup


def make_db(path):
    conn = sqlite3.connect(path)
    conn.executescript("CREATE TABLE parent (id INTEGER PRIMARY KEY);"
                       "CREATE TABLE child (parent_id INTEGER REFERENCES parent(id));"
                       "INSERT INTO parent VALUES (1); INSERT INTO child VALUES (1);")
    conn.commit()
    conn.close()


def test_backup_is_consistent_private_and_retained(tmp_path):
    source = tmp_path / "live.db"
    backups = tmp_path / "backups"
    make_db(source)
    for i in range(15):
        (backups / f"task-stab-20261024T00000{i:02d}Z.db").parent.mkdir(exist_ok=True)
        (backups / f"task-stab-20261024T00000{i:02d}Z.db").write_bytes(b"old")

    saved = create_backup(source, backups)

    assert saved.stat().st_mode & 0o777 == 0o600
    assert len(list(backups.glob("task-stab-*.db"))) == 14
    conn = sqlite3.connect(f"file:{saved}?mode=ro", uri=True)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT * FROM child").fetchall() == [(1,)]
    conn.close()


def test_failed_backup_keeps_prior_success(tmp_path):
    source = tmp_path / "bad.db"
    backups = tmp_path / "backups"
    backups.mkdir()
    previous = backups / "task-stab-20261023T000000Z.db"
    previous.write_bytes(b"previous backup")
    source.write_bytes(b"not a sqlite database")

    with pytest.raises(sqlite3.DatabaseError):
        create_backup(source, backups)

    assert previous.read_bytes() == b"previous backup"
    assert list(backups.glob(".task-stab-*.tmp")) == []
