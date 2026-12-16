#!/usr/bin/env python3
"""Installer / uninstaller for the Claude Session Tracker (M14). User-level, no sudo.

Honors HOME, XDG_CONFIG_HOME, XDG_DATA_HOME, TRACKER_CLAUDE_HOME, TRACKER_LEDGER (tests use temp dirs).
Only files carrying the installer marker (or a symlink to our skill) are ever removed.
"""
import argparse
import datetime
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "install"))
import apply_claude_md  # noqa: E402
import apply_hooks  # noqa: E402

MARK = "installed-by: claude-session-tracker"
UUID = "session-tracker-focus@claude-workspace.local"
UNIT = "claude-session-tracker.service"
DESKTOP = "claude-session-tracker.desktop"
EXT_MARK = ".installed-by-claude-session-tracker"


def home():
    return pathlib.Path(os.environ.get("HOME") or pathlib.Path.home())


def xdg(var, default):
    return pathlib.Path(os.environ.get(var) or home() / default)


def claude_home():
    return pathlib.Path(os.environ.get("TRACKER_CLAUDE_HOME") or home() / ".claude")


def ledger_path():
    return pathlib.Path(os.environ.get("TRACKER_LEDGER") or ROOT.parent.parent / "LEDGER.md")


def paths():
    return {
        "unit": xdg("XDG_CONFIG_HOME", ".config") / "systemd/user" / UNIT,
        "desktop": xdg("XDG_DATA_HOME", ".local/share") / "applications" / DESKTOP,
        "ext": xdg("XDG_DATA_HOME", ".local/share") / "gnome-shell/extensions" / UUID,
        "skill": claude_home() / "skills" / "snapshot",
        "settings": claude_home() / "settings.json",
        "claude_md": claude_home() / "CLAUDE.md",
    }


class Ctx:
    def __init__(self, dry, systemctl=True, yes=False, hooks=None, claude_md=None):
        self.dry, self.systemctl, self.yes = dry, systemctl, yes
        self.hooks, self.claude_md = hooks, claude_md
        self.todo = 0

    def say(self, msg):
        print(("[dry-run] " if self.dry else "") + msg)

    def ledger(self, text):
        line = f"- {datetime.date.today().isoformat()}: session-tracker M14: {text}\n"
        lp = ledger_path()
        body = lp.read_text() if lp.exists() else ""
        if line.split(": ", 1)[1] in body:
            return
        if self.dry:
            self.say(f"LEDGER += {line.strip()}")
            return
        with open(lp, "a") as f:
            if body and not body.endswith("\n"):
                f.write("\n")
            f.write(line)

    def sysctl(self, *args):
        if not self.systemctl or not shutil.which("systemctl"):
            self.say("skip: systemctl --user " + " ".join(args))
            return
        if self.dry:
            self.say("systemctl --user " + " ".join(args))
            return
        r = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)
        if r.returncode:
            print(f"warning: systemctl --user {' '.join(args)}: {r.stderr.strip()}", file=sys.stderr)


def render(src):
    return (ROOT / "install" / src).read_text().replace("@ROOT@", str(ROOT))


def is_ours_file(p):
    try:
        return MARK in p.read_text()
    except OSError:
        return False


def put_text_file(ctx, dest, text, label):
    """Create/update a marker-carrying file; refuse to clobber a foreign file."""
    if dest.exists() and not is_ours_file(dest):
        ctx.say(f"SKIP {label}: {dest} exists and was not created by this installer")
        return False
    if dest.exists() and dest.read_text() == text:
        ctx.say(f"ok   {label}: already installed")
        return False
    ctx.todo += 1
    ctx.say(f"{'update' if dest.exists() else 'create'} {dest}")
    if not ctx.dry:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text)
    ctx.ledger(f"created {dest} ({label}; remove with tracker-ctl uninstall)")
    return True


def ext_src():
    return ROOT / "extension" / UUID


def install_extension(ctx, dest):
    if dest.exists() and not (dest / EXT_MARK).exists():
        ctx.say(f"SKIP extension: {dest} exists and was not created by this installer")
        return
    same = dest.exists() and all(
        (dest / f.name).exists() and (dest / f.name).read_bytes() == f.read_bytes()
        for f in ext_src().iterdir() if f.is_file())
    if same:
        ctx.say("ok   extension: already installed")
        return
    ctx.todo += 1
    ctx.say(f"copy extension -> {dest}")
    if not ctx.dry:
        dest.mkdir(parents=True, exist_ok=True)
        for f in ext_src().iterdir():
            if f.is_file():
                shutil.copy2(f, dest / f.name)
        (dest / EXT_MARK).write_text(MARK + "\n")
    ctx.ledger(f"created directory {dest} (shell extension copy; log out/in, then "
               f"`gnome-extensions enable {UUID}`)")


def install_skill(ctx, link):
    target = ROOT / "skill" / "snapshot"
    if link.is_symlink() and pathlib.Path(os.readlink(link)) == target:
        ctx.say("ok   skill: symlink already in place")
        return
    if link.exists() or link.is_symlink():
        ctx.say(f"SKIP skill: {link} exists and is not our symlink (resolve manually)")
        return
    ctx.todo += 1
    ctx.say(f"symlink {link} -> {target}")
    if not ctx.dry:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
    ctx.ledger(f"created symlink {link} -> {target}")


def ask(ctx, flag, question):
    if flag is not None:
        return flag
    if ctx.yes:
        return True
    if sys.stdin.isatty() and not ctx.dry:
        return input(question + " [y/N] ").strip().lower() in ("y", "yes")
    return False


def apply_user_file(ctx, mod, path, label, uninstall=False):
    diff = mod.run(path, uninstall=uninstall, dry_run=True)[0]
    if not diff:
        ctx.say(f"ok   {label}: nothing to {'remove' if uninstall else 'change'}")
        return
    ctx.todo += 1
    ctx.say(f"{'remove from' if uninstall else 'modify'} {path} (backup first)\n{diff}")
    if ctx.dry:
        return
    mod.run(path, uninstall=uninstall)
    bak = path.with_name(path.name + ".bak-claude-" + datetime.date.today().strftime("%Y%m%d"))
    ctx.ledger(f"{'reverted' if uninstall else 'modified'} {path} ({label}); backup {bak}")


def do_install(ctx):
    p = paths()
    print(f"Installing from {ROOT}")
    for tool in ("python3", "gdbus", "gnome-extensions", "ptyxis"):
        if not shutil.which(tool):
            ctx.say(f"warning: prerequisite not found on PATH: {tool}")
    if not (ROOT / "data").exists():
        ctx.say(f"mkdir {ROOT / 'data'}")
        if not ctx.dry:
            (ROOT / "data").mkdir()
    if put_text_file(ctx, p["unit"], render(UNIT), "systemd unit"):
        ctx.sysctl("daemon-reload")
        ctx.sysctl("enable", "--now", UNIT)
    put_text_file(ctx, p["desktop"], render(DESKTOP), "desktop launcher")
    install_extension(ctx, p["ext"])
    install_skill(ctx, p["skill"])
    if ask(ctx, ctx.hooks, "Merge tracker hooks into settings.json?"):
        apply_user_file(ctx, apply_hooks, p["settings"], "hooks")
    else:
        ctx.say("skip hooks (use --hooks to apply)")
    if ask(ctx, ctx.claude_md, "Append snapshot block to CLAUDE.md?"):
        apply_user_file(ctx, apply_claude_md, p["claude_md"], "CLAUDE.md block")
    else:
        ctx.say("skip CLAUDE.md block (use --claude-md to apply)")
    print("Nothing to do." if ctx.todo == 0 else
          f"Done. Log out/in, then run: gnome-extensions enable {UUID}")


def do_uninstall(ctx, purge=False):
    p = paths()
    for key, label in (("unit", "systemd unit"), ("desktop", "desktop launcher")):
        f = p[key]
        if not f.exists():
            continue
        if not is_ours_file(f):
            ctx.say(f"SKIP {label}: {f} not created by this installer")
            continue
        ctx.todo += 1
        if key == "unit":
            ctx.sysctl("disable", "--now", UNIT)
        ctx.say(f"remove {f}")
        if not ctx.dry:
            f.unlink()
        if key == "unit":
            ctx.sysctl("daemon-reload")
        ctx.ledger(f"removed {f}")
    ext = p["ext"]
    if ext.exists():
        if (ext / EXT_MARK).exists():
            ctx.todo += 1
            ctx.say(f"remove {ext}")
            if not ctx.dry:
                shutil.rmtree(ext)
            ctx.ledger(f"removed directory {ext}")
        else:
            ctx.say(f"SKIP extension: {ext} not created by this installer")
    link = p["skill"]
    if link.is_symlink() and pathlib.Path(os.readlink(link)) == ROOT / "skill" / "snapshot":
        ctx.todo += 1
        ctx.say(f"remove symlink {link}")
        if not ctx.dry:
            link.unlink()
        ctx.ledger(f"removed symlink {link}")
    elif link.exists() or link.is_symlink():
        ctx.say(f"SKIP skill: {link} is not our symlink")
    if p["settings"].exists():
        apply_user_file(ctx, apply_hooks, p["settings"], "hooks", uninstall=True)
    if p["claude_md"].exists():
        apply_user_file(ctx, apply_claude_md, p["claude_md"], "CLAUDE.md block", uninstall=True)
    if purge and (ROOT / "data").exists():
        ctx.todo += 1
        ctx.say(f"purge {ROOT / 'data'}")
        if not ctx.dry:
            shutil.rmtree(ROOT / "data")
    print("Nothing to do." if ctx.todo == 0 else "Uninstalled (backups and workspace data kept).")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", nargs="?", default="install", choices=["install", "uninstall"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-systemctl", action="store_true")
    ap.add_argument("--yes", action="store_true", help="answer yes to hooks / CLAUDE.md prompts")
    ap.add_argument("--hooks", dest="hooks", action="store_true", default=None)
    ap.add_argument("--no-hooks", dest="hooks", action="store_false")
    ap.add_argument("--claude-md", dest="claude_md", action="store_true", default=None)
    ap.add_argument("--no-claude-md", dest="claude_md", action="store_false")
    ap.add_argument("--purge", action="store_true", help="uninstall: also delete data/")
    a = ap.parse_args(argv)
    ctx = Ctx(a.dry_run, not a.no_systemctl, a.yes, a.hooks, a.claude_md)
    (do_uninstall(ctx, a.purge) if a.action == "uninstall" else do_install(ctx))
    return 0


if __name__ == "__main__":
    sys.exit(main())
