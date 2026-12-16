"""Connection helper: WAL, foreign keys, busy timeout, explicit transactions."""
from __future__ import annotations

import pathlib
import sqlite3


def connect(db_path: str) -> sqlite3.Connection:
    if db_path != ":memory:":
        pathlib.Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn
