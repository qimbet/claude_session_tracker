// Session Tracker Focus - exports a small D-Bus API to list/activate windows. ESM (GNOME >= 45).
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const OBJECT_PATH = '/org/gnome/Shell/Extensions/SessionTrackerFocus';
const IFACE_XML = `
<node>
  <interface name="org.gnome.Shell.Extensions.SessionTrackerFocus">
    <method name="ListWindows"><arg type="s" direction="out" name="json"/></method>
    <method name="Activate"><arg type="u" direction="in" name="id"/><arg type="b" direction="out" name="found"/></method>
    <method name="ActivateByTitle">
      <arg type="s" direction="in" name="needle"/><arg type="s" direction="in" name="wm_class"/>
      <arg type="b" direction="out" name="found"/>
    </method>
    <method name="Version"><arg type="u" direction="out" name="version"/></method>
  </interface>
</node>`;

function normalWindows() {
    return global.display.list_all_windows()
        .filter(w => w.get_window_type() === Meta.WindowType.NORMAL);
}

class Service {
    ListWindows() {
        const focus = global.display.focus_window;
        return JSON.stringify(normalWindows().map(w => ({
            id: w.get_id(),
            title: w.get_title() ?? '',
            pid: w.get_pid(),
            wm_class: w.get_wm_class() ?? '',
            app_id: w.get_gtk_application_id() ?? '',
            workspace: w.get_workspace()?.index() ?? -1,
            focused: focus !== null && w === focus,
            minimized: w.minimized,
        })));
    }

    _activate(win) {
        Main.activateWindow(win);
        return true;
    }

    Activate(id) {
        const win = normalWindows().find(w => w.get_id() === id);
        return win ? this._activate(win) : false;
    }

    ActivateByTitle(needle, wmClass) {
        const n = (needle ?? '').toLowerCase();
        const c = (wmClass ?? '').toLowerCase();
        if (!n)
            return false;
        const win = normalWindows().find(w =>
            (w.get_title() ?? '').toLowerCase().includes(n) &&
            (c === '' || (w.get_wm_class() ?? '').toLowerCase() === c));
        return win ? this._activate(win) : false;
    }

    Version() {
        return 1;
    }
}

export default class SessionTrackerFocus extends Extension {
    enable() {
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE_XML, new Service());
        this._dbus.export(Gio.DBus.session, OBJECT_PATH);
    }

    disable() {
        if (this._dbus) {
            this._dbus.unexport();
            this._dbus = null;
        }
    }
}
