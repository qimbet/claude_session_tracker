"""M7 launcher: open a new Ptyxis window running claude via bin/tracker-launch."""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import urllib.request

from tracker.config import ROOT

TRACKER_LAUNCH = ROOT / "bin" / "tracker-launch"


class LaunchError(ValueError):
    """Bad launch request (e.g. cwd missing); the API maps this to HTTP 400."""


def build_command(cfg, cwd: str, card_id: int | None = None, resume_id: str | None = None,
                  launch_bin: str | os.PathLike | None = None, name: str | None = None) -> list[str]:
    """Pure: argv for `<terminal> <new_window_args…> <tracker-launch> [--card N] [--resume SID] [--name N]`.

    Each argv element is a separate list item, so spaces in cwd need no quoting.
    """
    argv = [cfg.launch.terminal]
    argv += [a.replace("{cwd}", cwd) for a in cfg.launch.new_window_args]
    argv.append(str(launch_bin or TRACKER_LAUNCH))
    if card_id is not None:
        argv += ["--card", str(card_id)]
    if resume_id:
        argv += ["--resume", resume_id]
    if name:
        argv += ["--name", name]
    argv += ["--cwd", cwd]
    return argv


SCOPE_PREFIX = ["systemd-run", "--user", "--scope", "--collect", "--quiet", "--"]


def detach_argv(argv: list[str], which=shutil.which) -> list[str]:
    """D4: run the terminal in its own transient scope so it outlives (and is not killed with)
    claude-session-tracker.service. Falls back to the plain argv if systemd-run is missing."""
    if which("systemd-run"):
        return SCOPE_PREFIX + list(argv)
    return list(argv)


def _default_runner(argv: list[str]):
    return subprocess.Popen(detach_argv(argv), start_new_session=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _spawn(cfg, cwd, card_id, resume_id, runner, launch_bin, name=None) -> dict:
    cwd = os.path.expanduser(cwd or "")
    if not cwd or not os.path.isdir(cwd):
        raise LaunchError(f"cwd does not exist: {cwd!r}")
    argv = build_command(cfg, cwd, card_id, resume_id, launch_bin, name)
    (runner or _default_runner)(argv)
    return {"ok": True, "command": argv}


def launch_new(card_id: int | None, cwd: str, cfg, runner=None, launch_bin=None,
               name: str | None = None) -> dict:
    """Spawn a terminal window with a fresh claude session (optionally named; card_id None =
    unsorted). `runner(argv)` is injectable."""
    return _spawn(cfg, cwd, card_id, None, runner, launch_bin, (name or "").strip() or None)


def launch_resume(session_id: str, cwd: str, card_id: int | None, cfg, runner=None,
                  launch_bin=None) -> dict:
    """Spawn a terminal window running `claude --resume <session_id>`."""
    if not session_id:
        raise LaunchError("session_id required")
    return _spawn(cfg, cwd, card_id, session_id, runner, launch_bin)


def register_launch(cfg, pid: int, card_id: int | None, cwd: str | None,
                    resume_of: str | None, timeout: float = 1.0) -> bool:
    """POST /api/launches to the daemon; never raises (launching works with daemon down)."""
    try:
        body = json.dumps({"pid": pid, "card_id": card_id, "cwd": cwd,
                           "resume_of": resume_of}).encode()
        req = urllib.request.Request(
            f"http://{cfg.server.host}:{cfg.server.port}/api/launches", data=body,
            headers={"Content-Type": "application/json",
                     "X-Tracker-Client": "tracker-launch"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


def claude_argv(cfg, resume_of: str | None, extra: list[str], name: str | None = None) -> list[str]:
    return ([cfg.launch.claude_cmd] + (["--resume", resume_of] if resume_of else [])
            + (["--name", name] if name else []) + list(extra))


def main(argv: list[str] | None = None, cfg=None, execvp=os.execvp) -> None:
    """Entry for bin/tracker-launch: register pending launch, then exec claude (same PID)."""
    import argparse
    from tracker.config import load_config
    p = argparse.ArgumentParser(prog="tracker-launch")
    p.add_argument("--card", type=int)
    p.add_argument("--resume")
    p.add_argument("--cwd")
    p.add_argument("--name")
    ns, extra = p.parse_known_args(argv)
    if extra and extra[0] == "--":
        extra = extra[1:]
    cfg = cfg or load_config()
    if ns.cwd and os.path.isdir(ns.cwd):
        os.chdir(ns.cwd)
    register_launch(cfg, os.getpid(), ns.card, ns.cwd or os.getcwd(), ns.resume)
    cmd = claude_argv(cfg, ns.resume, extra, ns.name)
    execvp(cmd[0], cmd)
