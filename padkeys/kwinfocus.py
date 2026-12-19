"""Desktop Mode: which window is in front, straight from KWin.

A tiny KWin script reports every window activation to us over D-Bus
(apps' own accessibility reports go stale when a window that doesn't use them,
like Steam's, comes to the front).
"""
import os

from gi.repository import Gio, GLib

IFACE = "padkeys.Focus"
PATH = "/padkeys/Focus"
SCRIPT_NAME = "padkeys-focus"
XML = """<node><interface name="%s">
<method name="Active"><arg type="i" name="pid" direction="in"/>
<arg type="s" name="cls" direction="in"/></method>
</interface></node>""" % IFACE

JS = """function report(w) {
    callDBus("%(bus)s", "%(path)s", "%(iface)s", "Active",
             w ? w.pid : 0, w ? String(w.resourceClass) : "");
}
workspace.windowActivated.connect(report);
report(workspace.activeWindow);
"""


class KWinFocus:
    def __init__(self):
        self.pid = None     # the window in front: its process...
        self.cls = ""       # ...and its window class ("steam", "org.kde.konsole"...)
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        node = Gio.DBusNodeInfo.new_for_xml(XML)
        self.reg = self.bus.register_object(PATH, node.interfaces[0], self._call, None, None)
        path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "padkeys-focus.js")
        with open(path, "w") as f:
            f.write(JS % {"bus": self.bus.get_unique_name(), "path": PATH, "iface": IFACE})
        self._scripting("unloadScript", GLib.Variant("(s)", (SCRIPT_NAME,)))
        self._scripting("loadScript", GLib.Variant("(ss)", (path, SCRIPT_NAME)))
        self._scripting("start", None)

    def _scripting(self, method, args):
        return self.bus.call_sync("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting",
                                  method, args, None, Gio.DBusCallFlags.NONE, 3000, None)

    def _call(self, conn, sender, path, iface, method, params, inv):
        self.pid, self.cls = params.unpack()
        inv.return_value(None)

    def stop(self):
        try:
            self._scripting("unloadScript", GLib.Variant("(s)", (SCRIPT_NAME,)))
        except GLib.Error:
            pass
