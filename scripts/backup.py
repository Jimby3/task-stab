"""Create a consistent, private SQLite backup and retain the newest copies."""

import argparse
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote


def create_backup(database: Path, directory: Path, keep: int = 14) -> Path:
    if keep < 1:
        raise ValueError("keep must be at least 1")
    database = database.resolve()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)
    fd, temporary = tempfile.mkstemp(prefix=".task-stab-", suffix=".tmp", dir=directory)
    os.close(fd)
    temp_path = Path(temporary)
    try:
        source = sqlite3.connect(f"file:{quote(str(database), safe='/')}?mode=ro", uri=True)
        destination = sqlite3.connect(temp_path)
        try:
            source.execute("PRAGMA busy_timeout=5000")
            source.backup(destination)
            destination.execute("PRAGMA journal_mode=DELETE")
            if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("backup integrity check failed")
            if destination.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise sqlite3.DatabaseError("backup foreign key check failed")
        finally:
            destination.close()
            source.close()

        os.chmod(temp_path, 0o600)
        with temp_path.open("rb") as backup_file:
            os.fsync(backup_file.fileno())
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        published = directory / f"task-stab-{stamp}.db"
        os.replace(temp_path, published)
        dir_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)

        backups = sorted(directory.glob("task-stab-*.db"), key=lambda path: path.name, reverse=True)
        for old in backups[keep:]:
            old.unlink()
        return published
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path("/data/task-stab.db"))
    parser.add_argument("--directory", type=Path, default=Path("/backups"))
    parser.add_argument("--keep", type=int, default=14)
    args = parser.parse_args()
    print(create_backup(args.database, args.directory, args.keep))


if __name__ == "__main__":
    main()
