"""Create the entries that recurring rules have made due. Run daily by a systemd timer.

Safe to run as often as you like: each (rule, date) is created once. Prints a count only.
"""

from __future__ import annotations

import sys
from contextlib import closing

from app import config, db, recurring


def main() -> int:
    with closing(db.connect(config.db_path())) as conn:
        db.migrate(conn)
        created = recurring.generate_due(conn, config.today())
    print(f"recurring: {created} entr{'y' if created == 1 else 'ies'} created")
    return 0


if __name__ == "__main__":
    sys.exit(main())
