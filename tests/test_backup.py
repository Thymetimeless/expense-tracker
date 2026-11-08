import sqlite3
import tarfile

from app import db
from scripts import backup


def test_snapshot_contains_rows_and_is_independent(db_file, tmp_path):
    conn = db.connect(db_file)
    conn.execute(
        "INSERT INTO entries (id, direction, amount_minor, occurred_on, status, created_at, updated_at)"
        " VALUES ('a', 'expense', 500, '2026-11-01', 'confirmed', 'x', 'x')"
    )
    conn.commit()
    conn.close()

    snapshot = tmp_path / "snap.db"
    backup.make_snapshot(db_file, snapshot)

    copy = sqlite3.connect(snapshot)
    try:
        assert copy.execute("SELECT amount_minor FROM entries").fetchall() == [(500,)]
    finally:
        copy.close()


def test_archive_roundtrip(db_file, tmp_path):
    snapshot = tmp_path / "snap.db"
    backup.make_snapshot(db_file, snapshot)
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    (receipts / "r1.txt").write_text("x")
    archive = tmp_path / "out.tar.gz"
    backup.make_archive(snapshot, archive, [receipts, tmp_path / "missing"])
    with tarfile.open(archive) as tar:
        names = sorted(tar.getnames())
    assert "expense.db" in names
    assert "receipts/r1.txt" in names


def test_prune_keeps_newest(tmp_path):
    for day in range(1, 6):
        (tmp_path / f"expense-2026110{day}-000000.tar.gz.age").write_text("x")
    backup.prune(tmp_path, keep=2)
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == [
        "expense-20261104-000000.tar.gz.age",
        "expense-20261105-000000.tar.gz.age",
    ]


def test_main_refuses_without_recipient(monkeypatch):
    monkeypatch.delenv("EXPENSE_AGE_RECIPIENT", raising=False)
    assert backup.main() == 2
