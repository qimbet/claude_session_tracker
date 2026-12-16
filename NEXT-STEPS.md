# Next steps after logging back in

1. Enable the focus extension (needed for click-to-raise):

       gnome-extensions enable session-tracker-focus@claude-workspace.local

2. Confirm the service is up: `systemctl --user status claude-session-tracker`
3. Open "Claude Sessions" from the app grid.
4. Verify the items in `tests/fixtures/REGISTRY-STATUS-NOTES.md` and `extension/TITLE-NOTES.md`.
5. Optional: install hooks (30% context reminders, better status):
   `python3 install/install.py install --hooks`
6. Restore this build's context: `/snapshot recall session-tracker`
