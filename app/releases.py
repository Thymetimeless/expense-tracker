"""Android app releases served to the owner's own devices (the in-app updater).

A release is two files in the releases folder, put there by the publish script:
  latest.json              {"version_code": 2, "version_name": "1.1", "file": "expense-notifier-2.apk", "notes": "..."}
  expense-notifier-2.apk   the signed APK

The server never trusts a hash from the JSON: it measures the file itself. The phone checks that hash
after downloading, and Android refuses to install an APK that is not signed with the same key as the
installed app, so even a tampered server cannot push a different app.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

LATEST = "latest.json"
FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.apk$")
MAX_APK_BYTES = 50 * 1024 * 1024
MAX_NOTES = 1000
_hash_cache: dict[tuple[str, int, int], str] = {}


@dataclass(frozen=True)
class Release:
    version_code: int
    version_name: str
    notes: str
    path: Path
    size: int
    sha256: str

    def as_json(self) -> dict:
        return {
            "version_code": self.version_code,
            "version_name": self.version_name,
            "notes": self.notes,
            "size": self.size,
            "sha256": self.sha256,
        }


def _sha256(path: Path) -> str:
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    cached = _hash_cache.get(key)
    if cached:
        return cached
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    _hash_cache.clear()  # one release at a time is enough
    _hash_cache[key] = digest.hexdigest()
    return digest.hexdigest()


def latest(directory: Path) -> Release | None:
    """The published release, or None when there is none or the folder is not in a usable state."""
    try:
        # utf-8-sig: Windows PowerShell writes a byte-order mark in front of "utf8" files.
        meta = json.loads((directory / LATEST).read_text(encoding="utf-8-sig"))
        code = meta["version_code"]
        name = meta["version_name"]
        filename = meta["file"]
        if isinstance(code, bool) or not isinstance(code, int) or code < 1:
            return None
        if not isinstance(name, str) or not 1 <= len(name) <= 40 or not isinstance(filename, str):
            return None
        if not FILE_RE.match(filename):  # also rules out any path separator
            return None
        path = directory / filename
        if not path.is_file():
            return None
        size = path.stat().st_size
        if not 0 < size <= MAX_APK_BYTES:
            return None
        notes = meta.get("notes", "")
        notes = notes[:MAX_NOTES] if isinstance(notes, str) else ""
        return Release(code, name, notes, path, size, _sha256(path))
    except (OSError, ValueError, KeyError, TypeError):
        return None
