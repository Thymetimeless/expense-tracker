"""Manage users from the command line.

  python -m app.users add NAME            (prompts for the password)
  python -m app.users add NAME --password-stdin
  python -m app.users passwd NAME
  python -m app.users list

The database is taken from EXPENSE_DB (see app/config.py).
"""

from __future__ import annotations

import argparse
import getpass
import sys

from . import config, db


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("New password: ")
    if first != getpass.getpass("Repeat password: "):
        raise ValueError("Passwords do not match.")
    return first


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.users")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("add", "passwd"):
        command = sub.add_parser(name)
        command.add_argument("username")
        command.add_argument("--password-stdin", action="store_true")
    sub.add_parser("list")
    args = parser.parse_args(argv)

    conn = db.connect(config.db_path())
    try:
        db.migrate(conn)
        if args.command == "list":
            for user in db.list_users(conn):
                print(f"{user['id']}\t{user['username']}\t{user['created_at']}")
            return 0
        try:
            password = _read_password(args.password_stdin)
            if args.command == "add":
                db.create_user(conn, args.username, password)
                print(f"User '{args.username}' created.")
            else:
                db.set_user_password(conn, args.username, password)
                print(f"Password changed for '{args.username}'.")
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
