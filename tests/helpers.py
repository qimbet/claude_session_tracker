"""Shared test helpers (M15): temp DB factory, fake clock, fake gdbus, ephemeral server."""
from __future__ import annotations

import contextlib
import http.server
import pathlib
import shutil
import socket
import sqlite3
import tempfile
import threading

TESTS = pathlib.Path(__file__).resolve().parent
ROOT = TESTS.parent
FIXTURES = TESTS / "fixtures"
CLAUDE_HOME_FIXTURE = FIXTURES / "claude_home"
SCHEMA_SQL = ROOT / "tracker" / "db" / "schema.sql"


def copy_claude_home(dest_parent: str | pathlib.Path) -> pathlib.Path:
    """Copy the synthetic claude_home fixture into a writable temp location."""
    dest = pathlib.Path(dest_parent) / "claude_home"
    shutil.copytree(CLAUDE_HOME_FIXTURE, dest)
    return dest


@contextlib.contextmanager
def temp_dir():
    d = tempfile.mkdtemp(prefix="tracker-test-")
    try:
        yield pathlib.Path(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def make_temp_db(directory: str | pathlib.Path | None = None, apply_schema: bool = True):
    """Return (path, sqlite3.Connection). Applies tracker/db/schema.sql if it exists.

    Caller owns cleanup when `directory` is given; otherwise a temp dir is created and
    its path is `path.parent`.
    """
    d = pathlib.Path(directory) if directory else pathlib.Path(tempfile.mkdtemp(prefix="tracker-db-"))
    path = d / "test.db"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys=ON")
    if apply_schema and SCHEMA_SQL.exists():
        conn.executescript(SCHEMA_SQL.read_text())
        conn.commit()
    return path, conn


class FakeClock:
    """Controllable clock. now() -> seconds float; now_ms() -> int ms."""

    def __init__(self, start_ms: int = 1795200000000):
        self._ms = int(start_ms)

    def now(self) -> float:
        return self._ms / 1000.0

    def now_ms(self) -> int:
        return self._ms

    __call__ = now

    def advance(self, seconds: float = 0, ms: int = 0) -> int:
        self._ms += int(seconds * 1000) + int(ms)
        return self._ms


class FakeGdbus:
    """Fake runner standing in for a `gdbus` subprocess call.

    runner(argv) -> (returncode, stdout, stderr); records calls in .calls.
    """

    def __init__(self, returncode: int = 0, stdout: str = "(true,)\n", stderr: str = ""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr
        self.calls: list[list[str]] = []

    def __call__(self, argv, *args, **kwargs):
        self.calls.append(list(argv))
        return self.returncode, self.stdout, self.stderr


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def ephemeral_server(handler_cls=None):
    """Run an HTTP server on 127.0.0.1:<free port> in a thread; yields (host, port)."""
    handler_cls = handler_cls or http.server.SimpleHTTPRequestHandler
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield srv.server_address[0], srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)
