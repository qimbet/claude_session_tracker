# Environment requirements

The stack this tracker is built and used on. Other versions may work but have not been tried.

| Part | Version used | Needed for |
|---|---|---|
| Fedora Linux | 44 | tested system |
| Python | 3.14 (3.11 or newer needed) | service, scripts, tests; standard library only |
| PyGObject (`python3-gobject`) | 3.56 | GTK window |
| GObject introspection (`gobject-introspection`) | 1.x | GTK window |
| GTK 4 (`gtk4`) | 4.22 | GTK window |
| libadwaita (`libadwaita`) | 1.9 | GTK window |
| WebKitGTK 6 (`webkitgtk6.0`) | 2.54 | GTK window |
| GNOME Shell | 50 | focus extension (click to raise a window) |
| Ptyxis | 50 | opening new session terminals |
| systemd user services | | running the service |
| Git | | cloning with the colour submodule |
| Claude Code (`claude`) | | the sessions being tracked, and tile summaries |

There is no `pip install` step and no web build step.

## Install the packages (Fedora)

    sudo dnf install python3 python3-gobject gtk4 libadwaita webkitgtk6.0 gobject-introspection gnome-shell ptyxis git

Install Claude Code separately, following Anthropic's instructions.

## Container check

`tests/container/Containerfile` installs the packages in a clean Fedora 44 image and runs the tests
and a service start. It cannot check the GNOME extension, the terminal launch, systemd or a real
Claude Code session.
