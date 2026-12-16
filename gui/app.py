#!/usr/bin/env python3
"""M12 - GUI shell: Adw window hosting a WebKit 6 WebView on the tracker daemon."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import urllib.request
from urllib.parse import urlparse

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("WebKit", "6.0")
from gi.repository import Adw, Gio, GLib, Gtk, WebKit  # noqa: E402

APP_ID = "local.claudeworkspace.SessionTracker"
TITLE = "Claude Sessions"
STATE_FILE = ROOT / "data" / "gui-state.ini"
SERVICE = "claude-session-tracker"
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def is_local_url(url: str) -> bool:
    """True for about:/data: pages and http(s) URLs on loopback."""
    try:
        u = urlparse(url)
    except ValueError:
        return False
    if u.scheme in ("about", "data", "blob"):
        return True
    return u.scheme in ("http", "https") and u.hostname in LOCAL_HOSTS


def base_url(host: str, port: int) -> str:
    return f"http://{host}:{port}/"


def health_ok(base: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(base + "api/health", timeout=timeout) as r:
            return bool(json.load(r).get("ok"))
    except Exception:
        return False


def load_server():
    try:
        from tracker.config import load_config
        c = load_config().server
        return c.host, c.port
    except Exception:
        return "127.0.0.1", 47821


def read_size(path=STATE_FILE, default=(1200, 800)):
    kf = GLib.KeyFile()
    try:
        kf.load_from_file(str(path), GLib.KeyFileFlags.NONE)
        w, h = kf.get_integer("window", "width"), kf.get_integer("window", "height")
        if w >= 300 and h >= 200:
            return w, h
    except GLib.Error:
        pass
    return default


def write_size(w, h, path=STATE_FILE):
    kf = GLib.KeyFile()
    kf.set_integer("window", "width", int(w))
    kf.set_integer("window", "height", int(h))
    try:
        pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
        kf.save_to_file(str(path))
    except (GLib.Error, OSError):
        pass


class TrackerWindow(Adw.ApplicationWindow):
    def __init__(self, app, base):
        super().__init__(application=app, title=TITLE)
        self.base = base
        w, h = read_size()
        self.set_default_size(w, h)

        self.web = WebKit.WebView()
        s = self.web.get_settings()
        s.set_property("javascript-can-access-clipboard", True)
        try:
            s.set_property("enable-developer-extras", False)
        except TypeError:
            pass
        # The page's Restart button (next to "?") posts to this handler.
        ucm = self.web.get_user_content_manager()
        ucm.register_script_message_handler("restart", None)
        ucm.connect("script-message-received::restart", self._on_restart)
        self.web.connect("decide-policy", self._on_policy)
        self.web.connect("load-failed", self._on_load_failed)

        self.status = Adw.StatusPage(
            title="Tracker service not running",
            description="Could not reach " + base + ". Start the service and retry.",
            icon_name="network-offline-symbolic")
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12,
                      halign=Gtk.Align.CENTER)
        start = Gtk.Button(label="Start service")
        start.add_css_class("suggested-action")
        start.add_css_class("pill")
        start.connect("clicked", self._on_start)
        retry = Gtk.Button(label="Retry")
        retry.add_css_class("pill")
        retry.connect("clicked", lambda *_: self.retry())
        box.append(start)
        box.append(retry)
        self.status.set_child(box)

        self.stack = Gtk.Stack()
        self.stack.add_named(self.web, "web")
        self.stack.add_named(self.status, "down")
        # Real titlebar: drag handle + minimize/maximize/close (layout forced; GNOME's default omits min/max).
        header = Adw.HeaderBar()
        header.set_decoration_layout(":minimize,maximize,close")
        header.set_title_widget(Adw.WindowTitle(title=TITLE, subtitle=""))
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(self.stack)
        self.set_content(view)
        self.connect("close-request", self._on_close)
        self.retry()

    def retry(self):
        # health check off the UI thread
        import threading

        def work():
            ok = health_ok(self.base)
            GLib.idle_add(self._apply, ok)
        threading.Thread(target=work, daemon=True).start()

    def _apply(self, ok):
        if ok:
            self.stack.set_visible_child_name("web")
            self.web.load_uri(self.base)
        else:
            self.stack.set_visible_child_name("down")
        return False

    def _on_start(self, *_):
        try:
            subprocess.Popen(["systemctl", "--user", "start", SERVICE],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
        # poll for recovery
        self._tries = 0

        def poll():
            self._tries += 1
            self.retry()
            return self._tries < 8 and self.stack.get_visible_child_name() == "down"
        GLib.timeout_add_seconds(1, poll)

    def _on_policy(self, web, decision, ptype):
        if ptype == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
            uri = decision.get_navigation_action().get_request().get_uri()
            if uri and not is_local_url(uri):
                decision.ignore()
                Gtk.UriLauncher.new(uri).launch(self, None, None, None)
                return True
        return False

    def _on_load_failed(self, web, event, uri, error):
        if uri and uri.startswith(self.base):
            self.stack.set_visible_child_name("down")
        return False

    def _on_restart(self, *_):
        # Dev helper: restart the daemon (picks up Python changes), then relaunch this window.
        # A detached shell does it after we exit, because the app is single-instance.
        write_size(self.get_width(), self.get_height())
        script = pathlib.Path(__file__).resolve()
        cmd = (f"systemctl --user restart {SERVICE} >/dev/null 2>&1; sleep 1; "
               f"exec {sys.executable} {script}")
        try:
            subprocess.Popen(["sh", "-c", cmd], start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return
        self.get_application().quit()

    def _on_close(self, *_):
        write_size(self.get_width(), self.get_height())
        return False


class TrackerApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.win = None

    def do_activate(self):
        if self.win is None:
            host, port = load_server()
            self.win = TrackerWindow(self, base_url(host, port))
        self.win.present()  # second launch re-activates the primary instance


def main():
    if not Gtk.init_check():
        print("claude-sessions: no display available", file=sys.stderr)
        return 1
    return TrackerApp().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
