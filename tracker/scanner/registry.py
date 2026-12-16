"""Live session registry reader: <claude_home>/sessions/<pid>.json (M3)."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)
_warned: set[str] = set()


@dataclass
class RegistryEntry:
    pid: int
    session_id: str
    cwd: str | None
    started_at: int | None
    proc_start: str | None
    name: str | None
    name_source: str | None
    status: str | None
    updated_at: int | None
    status_updated_at: int | None
    kind: str | None
    version: str | None


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _warn_once(path: Path, why: str) -> None:
    key = str(path)
    if key not in _warned:
        _warned.add(key)
        log.warning("skipping registry file %s: %s", path, why)


def read_registry(sessions_dir: Path) -> list[RegistryEntry]:
    out: list[RegistryEntry] = []
    sessions_dir = Path(sessions_dir)
    try:
        names = sorted(p for p in sessions_dir.iterdir() if p.name.endswith(".json"))
    except OSError:
        return out
    for p in names:
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError) as e:
            _warn_once(p, str(e))
            continue
        if not isinstance(d, dict):
            _warn_once(p, "not an object")
            continue
        pid, sid = d.get("pid"), d.get("sessionId")
        if pid is None and p.stem.isdigit():
            pid = int(p.stem)
        if not isinstance(pid, int) or not isinstance(sid, str) or not sid:
            _warn_once(p, "missing pid/sessionId")
            continue
        ps = d.get("procStart")
        out.append(RegistryEntry(
            pid=pid, session_id=sid, cwd=d.get("cwd"), started_at=_int(d.get("startedAt")),
            proc_start=str(ps) if ps is not None else None, name=d.get("name"),
            name_source=d.get("nameSource"), status=d.get("status"),
            updated_at=_int(d.get("updatedAt")), status_updated_at=_int(d.get("statusUpdatedAt")),
            kind=d.get("kind"), version=d.get("version")))
    return out
