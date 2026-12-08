"""Read 32-bit properties of the X root window through libX11 directly.

Game Mode checks gamescope's focus properties several times a second. Doing
that by running `xprop` meant starting a new process each time and blocking
the main loop while it ran; this keeps one X connection open instead.
"""

import ctypes
import ctypes.util
import os

_c_ulong_p = ctypes.POINTER(ctypes.c_ulong)


class RootProps:
    def __init__(self, display=None):
        name = display or os.environ.get("DISPLAY", ":0")
        path = ctypes.util.find_library("X11") or "libX11.so.6"
        x = ctypes.CDLL(path)
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XDefaultRootWindow.restype = ctypes.c_ulong
        x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x.XInternAtom.restype = ctypes.c_ulong
        x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x.XGetWindowProperty.restype = ctypes.c_int
        x.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long,
            ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_void_p)]
        x.XFree.argtypes = [ctypes.c_void_p]
        self.x = x
        self.dpy = x.XOpenDisplay(name.encode())
        if not self.dpy:
            raise OSError("cannot open X display %s" % name)
        self.root = x.XDefaultRootWindow(self.dpy)
        self.atoms = {}

    def _atom(self, name):
        a = self.atoms.get(name)
        if not a:
            # only_if_exists: 0 means gamescope hasn't set it yet; try again later
            a = self.x.XInternAtom(self.dpy, name.encode(), 1)
            if a:
                self.atoms[name] = a
        return a

    def get(self, name):
        """The property's values as a list of ints, or None if it isn't set."""
        atom = self._atom(name)
        if not atom:
            return None
        typ, fmt = ctypes.c_ulong(), ctypes.c_int()
        n, after, data = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_void_p()
        ok = self.x.XGetWindowProperty(
            self.dpy, self.root, atom, 0, 4096, 0, 0,   # 0 = AnyPropertyType
            ctypes.byref(typ), ctypes.byref(fmt), ctypes.byref(n),
            ctypes.byref(after), ctypes.byref(data))
        try:
            if ok != 0 or not data or fmt.value != 32:
                return None
            # Xlib hands 32-bit properties back as an array of C longs
            arr = ctypes.cast(data, _c_ulong_p)
            return [arr[i] & 0xFFFFFFFF for i in range(n.value)]
        finally:
            if data:
                self.x.XFree(data)
