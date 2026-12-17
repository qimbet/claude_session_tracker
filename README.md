# Claude Session Tracker

A local board for your running Claude Code sessions. It shows which ones are working or waiting
for you, brings their terminal window forward, and keeps short notes on what each one did.

It has a background service with a web UI (on 127.0.0.1 only), a GTK window, a GNOME Shell
extension and a `/snapshot` skill. `PLAN.md` holds the full spec.

## Requirements

See `ENVIRONMENT.md` for versions and the package list.

Linux only for now.

- GNOME Shell 50 (for the window-focus extension)
- Python 3.11 or newer, with PyGObject, GTK 4, libadwaita and WebKitGTK 6
- Claude Code (`claude` on your PATH)
- Ptyxis terminal
- systemd user services

## Privacy

Data stays on your machine, with one exception: **tile summaries are on by default.** A shortened
copy of each session's prompts and replies is sent to Anthropic through your own `claude` CLI
(Haiku model). This counts against your usage.

To turn summaries off, with the service running:

    curl -X PUT http://127.0.0.1:47821/api/settings -H 'X-Tracker-Client: cli' \
      -H 'Content-Type: application/json' -d '{"arc_summaries": "0"}'

## Get the code

Clone to this exact path; the hooks expect it:

    git clone --recurse-submodules https://github.com/qimbet/claude_session_tracker.git ~/claude-workspace/projects/session-tracker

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

## Colours

Colours come from [seasonal-theme](https://github.com/qimbet/seasonal-theme), included as a Git
submodule in `vendor/seasonal-theme`. A copy in `../seasonal-theme/` takes priority, so several
tools can share one palette. To get the latest colours:

    git submodule update --remote vendor/seasonal-theme

## Tests

    python3 -m unittest discover -s tests

Installer tests use a temporary HOME and a stub `systemctl`.
