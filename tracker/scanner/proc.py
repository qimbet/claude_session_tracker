"""Process helpers reading /proc (M3)."""
from __future__ import annotations

from pathlib import Path

PROC = Path("/proc")


def _stat_fields(pid: int) -> tuple[str, list[str]] | None:
    """Return (comm, fields after comm starting at field 3) or None."""
    try:
        with open(PROC / str(pid) / "stat", "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except (OSError, ValueError):
        return None
    lp, rp = raw.find("("), raw.rfind(")")
    if lp < 0 or rp < lp:
        return None
    return raw[lp + 1:rp], raw[rp + 1:].split()


def pid_alive(pid: int, proc_start: str | None) -> bool:
    """True iff /proc/<pid> exists and (if given) stat field 22 == proc_start."""
    parsed = _stat_fields(pid)
    if parsed is None:
        return False
    if proc_start is None:
        return True
    fields = parsed[1]
    # fields[0] is field 3 (state) -> field 22 is index 19
    if len(fields) < 20:
        return False
    return fields[19] == str(proc_start)


def parent_chain(pid: int, max_depth: int = 8) -> list[tuple[int, str]]:
    """[(pid, comm), (parent, comm), ...] starting at pid, up to max_depth entries."""
    chain: list[tuple[int, str]] = []
    seen: set[int] = set()
    cur = pid
    while cur > 0 and len(chain) < max_depth and cur not in seen:
        parsed = _stat_fields(cur)
        if parsed is None:
            break
        seen.add(cur)
        chain.append((cur, parsed[0]))
        try:
            cur = int(parsed[1][1])  # field 4 = ppid
        except (IndexError, ValueError):
            break
    return chain
