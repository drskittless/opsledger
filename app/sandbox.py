"""Every visitor gets a private copy of seed.db, so one visitor's refund never affects another."""

import os
import re
import secrets
import shutil
import sqlite3
import time
from collections import defaultdict
from pathlib import Path
from threading import Lock

from app import db

VAR = Path(__file__).parent.parent / "var"
MAX_AGE_SECONDS = 24 * 60 * 60
MAX_COPIES = 500  # protects the host's small disk

_ID = re.compile(r"[0-9a-f]{32}")
_locks: defaultdict[str, Lock] = defaultdict(Lock)


def create() -> str:
    """Make a fresh copy and return its random ID."""
    _expire()
    sandbox_id = secrets.token_hex(16)
    path = _path(sandbox_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(VAR / "seed.db", path)
    return sandbox_id


def is_valid(sandbox_id: str | None) -> bool:
    return bool(sandbox_id and _ID.fullmatch(sandbox_id))


def exists(sandbox_id: str | None) -> bool:
    return is_valid(sandbox_id) and _path(sandbox_id).is_file()


def connect(sandbox_id: str) -> sqlite3.Connection:
    path = _path(sandbox_id)
    os.utime(path)  # marks it as used, so it isn't expired
    return db.connect(path)


def lock(sandbox_id: str) -> Lock:
    """Held while a refund runs, so approval and recovery never run together for one visitor."""
    return _locks[sandbox_id]


def _path(sandbox_id: str) -> Path:
    # The ID comes from a cookie. Check it here so no caller can turn it into another path.
    if not is_valid(sandbox_id):
        raise ValueError("invalid sandbox id")
    return VAR / "sandboxes" / f"{sandbox_id}.db"


def _expire() -> None:
    """Delete copies unused for a day, then the longest unused if there are still too many."""
    newest_first = sorted((VAR / "sandboxes").glob("*.db"), key=_last_used, reverse=True)
    cutoff = time.time() - MAX_AGE_SECONDS
    for position, path in enumerate(newest_first):
        if position >= MAX_COPIES - 1 or _last_used(path) < cutoff:
            try:
                path.unlink()
            except OSError:
                continue  # open in another request, or already gone
            _locks.pop(path.stem, None)


def _last_used(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0
