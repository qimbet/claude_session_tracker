"""Schema creation and versioning via PRAGMA user_version."""
from __future__ import annotations

import pathlib
import sqlite3

SCHEMA_SQL = pathlib.Path(__file__).resolve().parent / "schema.sql"
LATEST_VERSION = 1
# Future migrations: version N -> SQL script that upgrades from N-1 to N.
MIGRATIONS: dict[int, str] = {}


def migrate(conn: sqlite3.Connection) -> int:
    """Bring the database to LATEST_VERSION. Idempotent. Returns the resulting version."""
    ver = conn.execute("PRAGMA user_version").fetchone()[0]
    if ver == 0:
        conn.executescript(SCHEMA_SQL.read_text())
        conn.execute(f"PRAGMA user_version={LATEST_VERSION}")
        return LATEST_VERSION
    if ver > LATEST_VERSION:
        raise RuntimeError(f"database schema v{ver} is newer than supported v{LATEST_VERSION}")
    for v in range(ver + 1, LATEST_VERSION + 1):
        conn.executescript(MIGRATIONS[v])
        conn.execute(f"PRAGMA user_version={v}")
    return LATEST_VERSION
