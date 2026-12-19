"""Desktop Mode: is the thing you just pressed A on a text box?

KWin's "activeClientSupportsTextInput" is true for a whole app (a browser, a
chat app) as long as it can take text at all, so pressing A anywhere in it
looked like pressing A on a text box. This asks the accessibility bus
(AT-SPI) which widget actually has the focus, and whether it takes text.
"""
import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gio, GLib

TEXT_ROLES = {
    Atspi.Role.TEXT, Atspi.Role.ENTRY, Atspi.Role.PASSWORD_TEXT,
    Atspi.Role.TERMINAL, Atspi.Role.EDITBAR, Atspi.Role.PARAGRAPH,
    Atspi.Role.DOCUMENT_TEXT, Atspi.Role.SPIN_BUTTON,
}
_ready = False
_listener = None
_wlistener = None


def enable():
    """Turn on the accessibility bus so apps tell us where their focus is
    (apps started after this, and Qt apps already running, take notice)."""
    global _ready
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync("org.a11y.Bus", "/org/a11y/bus",
                      "org.freedesktop.DBus.Properties", "Set",
                      GLib.Variant("(ssv)", ("org.a11y.Status", "IsEnabled",
                                             GLib.Variant("b", True))),
                      None, Gio.DBusCallFlags.NONE, 1000, None)
        Atspi.init()
        Atspi.set_timeout(300, 1000)
        global _listener
        _listener = Atspi.EventListener.new(_on_focus)
        _listener.register("object:state-changed:focused")
        global _wlistener
        _wlistener = Atspi.EventListener.new(_on_window)
        _wlistener.register("window:activate")
        _wlistener.register("window:deactivate")
        _ready = True
    except Exception:
        _ready = False
    return _ready


def _is_text(acc):
    st = acc.get_state_set()
    if st.contains(Atspi.StateType.EDITABLE):
        return True
    return acc.get_role() in TEXT_ROLES and not st.contains(Atspi.StateType.READ_ONLY)


def _comm(acc):
    try:
        with open("/proc/%d/comm" % acc.get_process_id()) as f:
            return f.read().strip()
    except (OSError, GLib.Error):
        return ""


_focused = None     # the widget that last got the focus, anywhere
_active_pid = None  # the app whose window is in front (if it tells us)


def _on_focus(ev):
    global _focused
    if ev.detail1:
        _focused = ev.source


def _pid(acc):
    try:
        return acc.get_process_id()
    except GLib.Error:
        return None


def _on_window(ev):
    global _active_pid
    pid = _pid(ev.source)
    if ev.type.endswith("activate") and not ev.type.endswith("deactivate"):
        _active_pid = pid
    elif pid == _active_pid:
        _active_pid = None    # its window went to the back: front app unknown


def text_box_focused(text_apps=(), front_pid=None):
    """True: the focused widget takes text. False: it's something else (a
    button, a page...). None: can't tell (the app doesn't talk AT-SPI)."""
    acc = _focused
    front = front_pid or _active_pid
    if not _ready or acc is None or front is None:
        return None
    if _pid(acc) != front:
        return None           # that focus is in a window that's not in front
    try:
        if not acc.get_state_set().contains(Atspi.StateType.FOCUSED):
            return None       # focus went somewhere that doesn't report it
        if _comm(acc) in text_apps:
            return True       # Konsole, Kate...: all of it is text
        return _is_text(acc)
    except Exception:
        return None
