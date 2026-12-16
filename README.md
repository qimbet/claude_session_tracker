# Claude Session Tracker

Local tracker for running Claude Code sessions: daemon + API (127.0.0.1 only), web UI, GTK window,
GNOME Shell focus extension, `/snapshot` skill. See `PLAN.md` for the full spec.

## Install (user-level, no sudo)

    bin/tracker-ctl install --dry-run      # list every action, change nothing
    bin/tracker-ctl install                # units, launcher, extension, skill
    bin/tracker-ctl install --hooks --claude-md   # also merge hooks / CLAUDE.md block

Creates (each logged in `~/claude-workspace/LEDGER.md`):
- `~/.config/systemd/user/claude-session-tracker.service` (Restart=on-failure), enabled and started
- `~/.local/share/applications/claude-session-tracker.desktop`
- `~/.local/share/gnome-shell/extensions/session-tracker-focus@claude-workspace.local/` (copy)
- `~/.claude/skills/snapshot` symlink to `skill/snapshot`
- optional, only with `--hooks` / `--claude-md` (or `y` at the prompt): hooks in
  `~/.claude/settings.json` and the snapshot block in `~/.claude/CLAUDE.md`, each backed up first
  as `<file>.bak-claude-YYYYMMDD`.

After installing, log out and back in, then run
`gnome-extensions enable session-tracker-focus@claude-workspace.local`.
The extension exposes window list/activate on the user session bus; any session-bus client of
this user can call it (acceptable for a single-user desktop).

Re-running is safe: unchanged items report "ok" and the run ends with "Nothing to do." Existing
files that this installer did not create are never overwritten.

## Uninstall

    bin/tracker-ctl uninstall [--dry-run] [--purge]

Removes only installer-created items (marker comment / marker file / our symlink) and reverts
the hooks and CLAUDE.md block. Backups, LEDGER lines and `data/` stay (`--purge` also deletes `data/`).

## tracker-ctl

`start | stop | restart | status | logs | open | doctor | snapshots on|off|status | install | uninstall`

`snapshots off` removes `config/snapshot-prompts.enabled`; `on` recreates it.
`doctor` checks prerequisites, installed files, service and API.

## Tests

    python3 -m unittest discover -s tests

Installer tests use a temporary HOME and a stub `systemctl`.
