"""Nightly backup: consistent SQLite snapshot -> tar.gz -> age encryption -> optional git push.

Environment:
  EXPENSE_DB             path of the database (default data/expense.db)
  EXPENSE_AGE_RECIPIENT  age PUBLIC key (age1...). Required. The private key never lives here.
  EXPENSE_BACKUP_DIR     where encrypted files are kept (default data/backups)
  EXPENSE_BACKUP_KEEP    how many encrypted files to keep locally (default 14)
  EXPENSE_BACKUP_REPO    optional path of a SEPARATE private git working copy to push to

The plain snapshot only ever exists in a temporary directory and is deleted afterwards.
Nothing about entries is printed.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def make_snapshot(db_path: Path, dest: Path) -> None:
    """Copy a live SQLite database with the online backup API (safe while the app runs)."""
    source = sqlite3.connect(str(db_path))
    target = sqlite3.connect(str(dest))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def make_archive(snapshot: Path, archive: Path, extra_dirs: list[Path]) -> None:
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(snapshot, arcname="expense.db")
        for directory in extra_dirs:
            if directory.is_dir():
                tar.add(directory, arcname=directory.name)


def prune(directory: Path, keep: int) -> None:
    files = sorted(directory.glob("expense-*.tar.gz.age"))
    for old in files[:-keep] if keep > 0 else files:
        old.unlink()


def run(cmd: list[str], cwd: Path | None = None) -> None:
    subprocess.run(cmd, cwd=cwd, check=True)


def main() -> int:
    recipient = os.environ.get("EXPENSE_AGE_RECIPIENT", "")
    if not recipient.startswith("age1"):
        print("EXPENSE_AGE_RECIPIENT must be an age public key (age1...).", file=sys.stderr)
        return 2
    if shutil.which("age") is None:
        print("The 'age' binary is not on PATH.", file=sys.stderr)
        return 2

    db_path = Path(os.environ.get("EXPENSE_DB", "data/expense.db"))
    out_dir = Path(os.environ.get("EXPENSE_BACKUP_DIR", "data/backups"))
    keep = int(os.environ.get("EXPENSE_BACKUP_KEEP", "14"))
    repo = os.environ.get("EXPENSE_BACKUP_REPO")
    if not db_path.is_file():
        print(f"Database not found: {db_path}", file=sys.stderr)
        return 2

    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    encrypted = out_dir / f"expense-{stamp}.tar.gz.age"

    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "expense.db"
        archive = Path(tmp) / "expense.tar.gz"
        make_snapshot(db_path, snapshot)
        make_archive(snapshot, archive, [db_path.parent / "receipts"])
        run(["age", "-r", recipient, "-o", str(encrypted), str(archive)])

    prune(out_dir, keep)
    print(f"Backup written: {encrypted.name}")

    if repo:
        repo_path = Path(repo)
        shutil.copy2(encrypted, repo_path / encrypted.name)
        prune(repo_path, keep)
        run(["git", "add", "-A"], cwd=repo_path)
        run(["git", "commit", "-m", f"backup {stamp}"], cwd=repo_path)
        run(["git", "push"], cwd=repo_path)
        print("Pushed to backup repository.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
