"""Restore a SQLite backup without making historical queued jobs printable."""

import argparse
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote


def restore_backup(backup: Path, database: Path) -> Path:
    database = database.resolve()
    if database.exists():
        raise FileExistsError(f"restore target already exists: {database}")
    backup = backup.resolve()
    fd, temporary = tempfile.mkstemp(prefix=".task-stab-restore-", suffix=".tmp", dir=database.parent)
    os.close(fd)
    temp_path = Path(temporary)
    try:
        source = sqlite3.connect(f"file:{quote(str(backup), safe='/')}?mode=ro&immutable=1", uri=True)
        destination = sqlite3.connect(temp_path)
        try:
            source.backup(destination)
            now = datetime.now(timezone.utc).isoformat()
            destination.execute("BEGIN IMMEDIATE")
            destination.execute(
                "UPDATE print_jobs SET state='canceled', latest_error=?, updated_at=? WHERE state='queued'",
                ("quarantined after restore for operator review", now),
            )
            destination.execute(
                "UPDATE print_jobs SET state='uncertain', latest_error=?, updated_at=? WHERE state='sending'",
                ("quarantined after restore for operator review", now),
            )
            destination.execute(
                "UPDATE print_attempts SET ended_at=?, delivery_state='uncertain', error=? WHERE ended_at IS NULL",
                (now, "quarantined after restore for operator review"),
            )
            destination.commit()
            if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("restored database integrity check failed")
            if destination.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise sqlite3.DatabaseError("restored database foreign key check failed")
        finally:
            destination.close()
            source.close()

        os.chmod(temp_path, 0o600)
        with temp_path.open("rb") as restored_file:
            os.fsync(restored_file.fileno())
        os.link(temp_path, database)
        temp_path.unlink()
        dir_fd = os.open(database.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        return database
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    parser.add_argument("database", type=Path, nargs="?", default=Path("/data/task-stab.db"))
    args = parser.parse_args()
    print(restore_backup(args.backup, args.database))


if __name__ == "__main__":
    main()
