"""Game Mode: make Steam's own text boxes open Awesome Keyboard instead of Steam's keyboard.

Talks to Steam's UI through its debugging port (see steamcdp.py). It replaces
Steam's "show the keyboard" step with a call back to Awesome Keyboard. Safety: the
replacement only takes over while Awesome Keyboard keeps sending a heartbeat, so if
Awesome Keyboard stops or crashes, Steam's own keyboard comes back by itself within a
few seconds.
"""
import os
import socket
import sys
import time

from gi.repository import GLib

from steamcdp import CDP, find_page

BINDING = "padkeysSteamKeyboard"
ALIVE_MS = 6000   # Steam falls back to its own keyboard this long after Awesome Keyboard goes quiet

_MGR = "SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance?.m_VirtualKeyboardManager"

INSTALL_JS = """(() => {
  const m = %(mgr)s;
  if (!m) return "nomgr";
  window.__pkAlive = Date.now();
  if (m.__pkPatched === 3) return "ok";
  const orig = Object.getPrototypeOf(m).SetVirtualKeyboardShownInternal;
  m.SetVirtualKeyboardShownInternal = function (show) {
    if (show && this.m_KeyboardOwners.size != 0
        && Date.now() - (window.__pkAlive || 0) < %(alive)d
        && Date.now() > (window.__pkAllowUntil || 0)
        && typeof window.%(bind)s === "function") {
      const vis = (o) => o && "m_currentValue" in o ? o.m_currentValue : o;
      // a modal request is Steam + X (the Armoury Crate hold): that one is
      // for Steam's own keyboard, so let it through untouched - catching it
      // and handing it back later makes Steam close it again. Only right
      // after the Xbox button (Xbox + X opens Awesome Keyboard) is it caught.
      if (vis(this.m_bIsVirtualKeyboardModal)
          && Date.now() > (window.__pkBlockModalUntil || 0))
        return orig.call(this, show);
      try {
        // tell PadKeys where the text box is, so the keyboard can avoid it
        window.%(bind)s(JSON.stringify({
          modal: !!vis(this.m_bIsVirtualKeyboardModal),
          field: this.m_textFieldLocation || null,
          dpr: window.devicePixelRatio || 1}));
        return;
      } catch (e) {}
    }
    return orig.call(this, show);
  };
  m.__pkPatched = 3;
  return "patched";
})()""" % {"mgr": _MGR, "alive": ALIVE_MS, "bind": BINDING}

# A game asked Steam for text (Steam's "Please enter text" box). Make that box
# invisible - it keeps working underneath, Awesome Keyboard types into it and
# shows the text itself. Returns the box's current text, or null if none.
_DLG = """(() => {
  const m = %s;
  const win = m && m.m_ownerWindow, doc = win && win.document;
  if (!doc) return null;
  const lab = doc.querySelector('.DialogInputLabelGroup');
  const form = lab && lab.closest('form');
  const inputs = form ? form.querySelectorAll('input, textarea') : [];
  if (inputs.length !== 1) return null;      // only simple one-line text boxes
  const input = inputs[0];
  // the dialog frame: the biggest ancestor that is still smaller than the window
  let frame = lab, p = lab;
  while (p.parentElement) {
    const r = p.parentElement.getBoundingClientRect();
    if (r.width >= win.innerWidth - 1 && r.height >= win.innerHeight - 1) break;
    p = p.parentElement; frame = p;
  }
  %%s
})()""" % _MGR

HIDE_DIALOG_JS = _DLG % """
  frame.style.opacity = '0';
  window.__pkDlg = {input, frame};
  return input.value;"""

DIALOG_TEXT_JS = """(() => {
  const d = window.__pkDlg;
  return d && d.input.isConnected ? d.input.value : null;
})()"""

UNHIDE_DIALOG_JS = """(() => {
  const d = window.__pkDlg;
  window.__pkDlg = null;
  if (d && d.input.isConnected) { d.frame.style.opacity = ''; d.input.focus(); return true; }
  return false;
})()"""

CANCEL_DIALOG_JS = """(() => {
  const d = window.__pkDlg;
  window.__pkDlg = null;
  if (!d || !d.input.isConnected) return false;
  // the buttons are Submit, Cancel: press the last one
  const b = d.frame.querySelectorAll('button, .DialogButton');
  if (b.length) b[b.length - 1].click();
  return true;
})()"""

# Awesome Keyboard is opening: close Steam's own keyboard if it is showing.
CLOSE_STEAM_KB_JS = """(() => {
  const vis = (o) => o && typeof o === "object" && "m_currentValue" in o ? o.m_currentValue : o;
  const ms = [%s, ...((SteamUIStore?.WindowStore?.SteamUIWindows || [])
                       .map(w => w.m_VirtualKeyboardManager))].filter(Boolean);
  const open = ms.filter(m => vis(m.m_bIsVirtualKeyboardShowing));
  if (!open.length) return false;
  for (const m of open) {
    try { m.SetVirtualKeyboardHidden(); } catch (e) {}
  }
  try { SteamUIStore.OnDismissKeyboardMessage(); } catch (e) {}
  return true;
})()""" % _MGR

DESKTOP_KB_TITLE = "Steam Input On-screen Keyboard"

# Desktop Mode: does the Steam window you're in have a text box selected?
# true / false, or null when no Steam window has the focus.
DESKTOP_TEXT_JS = """(() => {
  let ws = [window];
  try { ws = ws.concat(Array.from(g_PopupManager.GetPopups() || [], p => p.m_popup || p.window)); }
  catch (e) {}
  for (const w of ws) {
    try {
      const d = w && w.document;
      if (!d || !d.hasFocus()) continue;
      const a = d.activeElement;
      if (!a) return false;
      if (a.isContentEditable || a.tagName === "TEXTAREA") return true;
      return a.tagName === "INPUT" && /^(text|search|email|password|url|tel|number|)$/.test(a.type || "");
    } catch (e) {}
  }
  return null;
})()"""


class DesktopSteamText:
    """Desktop Mode: asks Steam's UI whether a Steam text box is selected."""

    def __init__(self):
        self.cdp = None

    def focused(self):
        for _ in range(2):
            try:
                if self.cdp is None:
                    url = find_page()
                    if not url:
                        return None
                    self.cdp = CDP(url, timeout=1)
                return self.cdp.eval(DESKTOP_TEXT_JS)
            except Exception:
                if self.cdp:
                    try:
                        self.cdp.close()
                    except Exception:
                        pass
                self.cdp = None
        return None


def close_desktop_steam_keyboard(keep_going=None, watch=2.5):
    """Desktop Mode: close Steam's on-screen keyboard window if it is open.
    Steam may open it a moment later (it sees Xbox + X too), so keep watching
    for `watch` seconds while keep_going() is true. Blocking: call from a thread."""
    import time
    end = time.monotonic() + watch
    closed = False
    while True:
        if _close_desktop_once():
            closed = True
            time.sleep(0.4)          # its window takes a moment to go away
        if time.monotonic() > end or (keep_going and not keep_going()):
            return closed
        time.sleep(0.12)


def _close_desktop_once(check=True):
    try:
        if check and not find_page(DESKTOP_KB_TITLE):
            return False
        ws = find_page()
        if not ws:
            return False
        c = CDP(ws)
        try:
            c.eval("SteamUIStore.OnDismissKeyboardMessage(); true")
        finally:
            c.close()
        return True
    except Exception as e:
        log("can't close Steam's keyboard:", e)
        return False


class DesktopKeyboardGuard:
    """Desktop Mode: Steam opens its own keyboard for Xbox + X in native code,
    so the request can't be caught. Instead, while armed, Steam's debugger
    reports every new window the moment it is created, and Steam's keyboard
    window is closed before it has really drawn."""

    KWIN_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "kwin-hide-steam-kb.js")
    KWIN_NAME = "padkeys-hide-steam-kb"

    def __init__(self):
        import queue, threading
        self.armed_until = 0.0
        self.kwin_loaded = None
        self.q = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._kwin_worker, daemon=True).start()
        self.q.put("sync")

    def arm(self, secs):
        import time
        self.armed_until = max(self.armed_until, time.monotonic() + secs)
        self.q.put("sync")

    def disarm(self):
        self.armed_until = 0.0
        self.q.put("sync")

    # ---- KWin: hide the window from its first frame while armed ----
    def _qdbus(self, *args):
        import shutil, subprocess
        q = shutil.which("qdbus6") or shutil.which("qdbus")
        if not q:  # Bazzite / Fedora keep it outside PATH
            import os
            q = next((p for p in ("/usr/lib64/qt6/bin/qdbus",
                                  "/usr/lib/qt6/bin/qdbus")
                      if os.access(p, os.X_OK)), None)
        if not q:
            return None
        r = subprocess.run([q, "org.kde.KWin", "/Scripting"] + list(args),
                           capture_output=True, text=True, timeout=3)
        return r.stdout.strip()

    def _kwin_set(self, on):
        if on == self.kwin_loaded:
            return
        try:
            self._qdbus("org.kde.kwin.Scripting.unloadScript", self.KWIN_NAME)
            if on:
                self._qdbus("org.kde.kwin.Scripting.loadScript",
                            self.KWIN_SCRIPT, self.KWIN_NAME)
                self._qdbus("org.kde.kwin.Scripting.start")
            self.kwin_loaded = on
        except Exception as e:
            log("KWin script:", e)

    def _kwin_worker(self):
        import queue, time
        while True:
            left = self.armed_until - time.monotonic()
            try:
                self.q.get(timeout=max(0.05, left) if left > 0 else None)
            except queue.Empty:
                pass
            self._kwin_set(time.monotonic() < self.armed_until)

    def stop(self):
        """Unload the KWin script (called at exit)."""
        self.armed_until = 0.0
        self.kwin_loaded = None
        try:
            self._qdbus("org.kde.kwin.Scripting.unloadScript", self.KWIN_NAME)
        except Exception:
            pass

    @staticmethod
    def _is_keyboard(ti):
        url = ti.get("url", "") or ti.get("title", "")
        return (ti.get("title") == DESKTOP_KB_TITLE
                or ("browserType=4" in url and "Gamepad" in url))

    def _run(self):
        import json as _json, time, urllib.request
        while True:
            b = None
            try:
                with urllib.request.urlopen(
                        "http://127.0.0.1:8080/json/version", timeout=2) as r:
                    ws = _json.load(r)["webSocketDebuggerUrl"]
                b = CDP(ws)
                b.call("Target.setDiscoverTargets", discover=True)
                b.events.clear()
                b.sock.settimeout(None)
                while True:
                    m = b.recv()
                    if not m.get("method", "").startswith("Target.target"):
                        continue
                    ti = m.get("params", {}).get("targetInfo", {})
                    if time.monotonic() < self.armed_until and self._is_keyboard(ti):
                        _close_desktop_once(check=False)
                        log("closed Steam's keyboard (Xbox + X is Awesome Keyboard's)")
            except Exception as e:
                pass
            finally:
                if b:
                    b.close()
            time.sleep(3)      # Steam not running yet / restarted: try again


UNINSTALL_JS = """(() => {
  const m = %s;
  window.__pkAlive = 0;
  if (m && m.__pkPatched) { delete m.SetVirtualKeyboardShownInternal; delete m.__pkPatched; }
  return true;
})()""" % _MGR

SHOW_STEAM_KB_JS = """(() => {
  const m = %s;
  window.__pkAllowUntil = Date.now() + 1500;
  m.SetVirtualKeyboardVisible();
  return true;
})()""" % _MGR

OPEN_MODAL_JS = """(() => {
  const s = SteamUIStore;
  window.__pkBlockModalUntil = 0;   // this one is for Steam's keyboard
  s.OnModalKeyboardMessage({nAppID: s.MainRunningAppID || 0, bChordInvoked: true,
    bEnterDismissesKeyboard: false, nXPosition: 0, nYPosition: 0, nWidth: 0, nHeight: 0});
  return true;
})()"""

UI_IDLE_JS = """(() => {
  const w = SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance;
  if (!w) return true;
  // the Steam home screen in front moves gamescope's focus to Steam itself,
  // so only Steam's menus over the app need checking here: the side menus
  // (Steam button / Quick Access) and pop-ups such as the power menu
  if (w.m_MenuStore?.m_eOpenSideMenu) return false;
  if (w.m_ModalManager?.m_rgModals?.length) return false;
  const g = w.m_bShowingGlobalModal;
  if (g && typeof g === "object" ? g.m_currentValue ?? g.Value : g) return false;
  return true;
})()"""

# Steam's own UI sound player (the one its keyboard uses), found once in its
# webpack modules and kept on window. Steam only makes these sounds in Game
# Mode's interface and follows its own sound settings.
# Steam's Performance Overlay (MangoHud) and Awesome Keyboard share gamescope's
# single external-overlay slot, and MangoHud wins. While the keyboard is open
# the overlay level is set to 0, and the user's level is put back on close.
# The store (SetPerfOverlayLevel / msgSettingsGlobal) is found once in
# Steam's webpack modules and kept on window.
PERF_JS = """(() => {
  let s = window.__pkPerf;
  if (s === undefined) {
    s = null;
    try {
      let req;
      window.webpackChunksteamui.push([[Symbol()], {}, r => { req = r; }]);
      for (const id in req.m) {
        let m; try { m = req(id); } catch (e) { continue; }
        if (!m || typeof m !== "object") continue;
        for (const k in m) {
          try {
            const v = m[k];
            if (v && typeof v.Get === "function" &&
                typeof v.prototype?.SetPerfOverlayLevel === "function") {
              s = v.Get(); break;
            }
          } catch (e) {}
        }
        if (s) break;
      }
    } catch (e) {}
    window.__pkPerf = s;
  }
  if (!s) return -1;
  const want = %d;
  const cur = s.msgSettingsGlobal?.perf_overlay_level ?? 0;
  if (want >= 0 && want !== cur) s.SetPerfOverlayLevel(want);
  return cur;
})()"""

SOUND_JS = """(() => {
  let s = window.__pkSound;
  if (s === undefined) {
    s = null;
    try {
      let req;
      window.webpackChunksteamui.push([[Symbol()], {}, r => { req = r; }]);
      for (const id in req.m) {
        let m; try { m = req(id); } catch (e) { continue; }
        if (!m) continue;
        for (const k in m) {
          try {
            if (m[k] && typeof m[k].PlayNavSound === "function" && m.PN && "Typing" in m.PN) {
              s = {player: m[k], names: m.PN}; break;
            }
          } catch (e) {}
        }
        if (s) break;
      }
    } catch (e) {}
    window.__pkSound = s;
  }
  if (s && %s in s.names) s.player.PlayNavSound(s.names[%s], true);
  return !!s;
})()"""

# Desktop Mode: Steam's interface stays quiet there, so its sound files are
# played straight through Steam's own audio player (same path, no delay).
DESKTOP_SOUND_JS = """(() => {
  const a = window.g_FriendsUIApp?.AudioPlaybackManager;
  if (!a || typeof a.PlayAudioURL !== "function") return false;
  a.PlayAudioURL(%s);
  return true;
})()"""


class DesktopSound:
    """Plays Steam's UI sound files through the Steam client (Desktop Mode).
    play() returns False when Steam can't be reached, so the caller can
    fall back to playing the file itself."""

    def __init__(self):
        self.cdp = None
        self.retry_at = 0.0
        self.last = 0.0

    def play(self, filename):
        now = time.monotonic()
        if now - self.last < 0.05:      # Steam's own rule: one sound per 50 ms
            return True
        if self.cdp is None:
            if now < self.retry_at:
                return False
            try:
                url = find_page()
                self.cdp = CDP(url, timeout=0.5) if url else None
            except Exception:
                self.cdp = None
            if self.cdp is None:
                self.retry_at = now + 10
                return False
        try:
            ok = self.cdp.eval(DESKTOP_SOUND_JS % _js_str("/sounds/" + filename))
            self.cdp.events.clear()
        except Exception:
            self.cdp.close()
            self.cdp = None
            self.retry_at = now + 2
            return False
        if ok:
            self.last = now
        return bool(ok)


# Awesome Keyboard names -> the key names Steam's keyboard uses
STEAM_KEYS = {"\b": "Backspace", "\n": "Enter", "LEFT": "ArrowLeft", "RIGHT": "ArrowRight"}


def log(*a):
    print("padkeys/steam:", *a, file=sys.stderr, flush=True)


class SteamHook:
    def __init__(self, on_request):
        self.on_request = on_request   # called when a Steam text box wants a keyboard
        self.cdp = None
        self.watch = None
        GLib.timeout_add_seconds(2, self._heartbeat)
        self._heartbeat()

    # ---------------- connection ----------------
    def _connect(self):
        try:
            url = find_page()
            if not url:
                return False
            c = CDP(url, timeout=2)
            c.call("Runtime.addBinding", name=BINDING)
            res = c.eval(INSTALL_JS)
        except Exception as e:   # Steam not up yet / port closed
            if self.cdp is None:
                pass
            return False
        self.cdp = c
        self.watch = GLib.io_add_watch(c.fileno(), GLib.PRIORITY_DEFAULT,
                                       GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._on_data)
        log("connected to Steam UI:", res)
        self._drain_events()
        return True

    def _drop(self, why):
        if self.cdp:
            log("lost Steam UI:", why)
            if self.watch:
                GLib.source_remove(self.watch)
            self.cdp.close()
        self.cdp = None
        self.watch = None

    def _heartbeat(self):
        if self.cdp is None:
            self._connect()
        else:
            # re-runs the install too, in case Steam's UI reloaded
            self._eval(INSTALL_JS)
        return True

    def _eval(self, js):
        if self.cdp is None:
            return None
        try:
            r = self.cdp.eval(js)
        except (OSError, ConnectionError, ValueError) as e:
            self._drop(e)
            return None
        except RuntimeError as e:   # JavaScript error
            log("js error:", e)
            return None
        self._drain_events()
        return r

    def _drain_events(self):
        if not self.cdp:
            return
        evs, self.cdp.events = self.cdp.events, []
        for m in evs:
            self._event(m)

    def _on_data(self, fd, cond):
        if cond & (GLib.IO_HUP | GLib.IO_ERR):
            self._drop("hangup")
            return False
        try:
            self._event(self.cdp.recv())
            while self.cdp and self.cdp.has_buffered():
                self._event(self.cdp.recv())
        except (OSError, ConnectionError, ValueError, socket.timeout) as e:
            self._drop(e)
            return False
        return True

    def _event(self, m):
        if m.get("method") == "Runtime.bindingCalled" and \
                m.get("params", {}).get("name") == BINDING:
            import json
            try:
                info = json.loads(m["params"].get("payload") or "{}")
            except ValueError:
                info = {}
            if not isinstance(info, dict):
                info = {}
            log("keyboard request:", info)
            GLib.idle_add(self._fire, info)

    def _fire(self, info):
        self.on_request(info)
        return False

    # ---------------- used by Awesome Keyboard ----------------
    @property
    def connected(self):
        return self.cdp is not None

    def show_steam_keyboard(self):
        """Let Steam's own keyboard open this once (Armoury Crate hold)."""
        self._eval(SHOW_STEAM_KB_JS)

    def close_steam_keyboard(self):
        """Close Steam's own keyboard if it is showing (Awesome Keyboard is opening)."""
        return self._eval(CLOSE_STEAM_KB_JS)

    def open_modal_keyboard(self):
        """Open Steam's own keyboard the way Steam + X does, for the app in
        front (used when the controller is locked to Awesome Keyboard, so
        Steam never saw the Armoury Crate hold)."""
        return self._eval(OPEN_MODAL_JS)

    def block_modal(self, ms):
        """Catch Steam + X keyboard requests for the next ms milliseconds
        (the Xbox button is down: Xbox + X is for Awesome Keyboard)."""
        self._eval("window.__pkBlockModalUntil = Date.now() + %d; true" % int(ms))

    def ui_idle(self):
        """True when no Steam menu is in front of the running app."""
        r = self._eval(UI_IDLE_JS)
        return True if r is None else bool(r)

    def perf_overlay_level(self, level=-1):
        """Read Steam's Performance Overlay level; with level >= 0 also set it.
        Returns the level it had before (or -1 if it can't be found)."""
        r = self._eval(PERF_JS % int(level))
        return -1 if r is None else int(r)

    def sound(self, name):
        """Play one of Steam's UI sounds ("Typing", "BasicNav", ...)."""
        n = _js_str(name)
        self._eval(SOUND_JS % (n, n))

    def key(self, k):
        """Type into whatever Steam's keyboard would type into."""
        k = STEAM_KEYS.get(k, k)
        self._eval("%s?.HandleVirtualKeyDown(%s)" % (_MGR, _js_str(k)))

    def hide_text_dialog(self):
        """Hide Steam's "Please enter text" box. Its text, or None if there is none."""
        return self._eval(HIDE_DIALOG_JS)

    def dialog_text(self):
        return self._eval(DIALOG_TEXT_JS)

    def unhide_text_dialog(self):
        """Show Steam's text box again (handing over to Steam's keyboard)."""
        return self._eval(UNHIDE_DIALOG_JS)

    def cancel_text_dialog(self):
        """Close the hidden box without sending (keyboard closed with B)."""
        return self._eval(CANCEL_DIALOG_JS)

    def close(self):
        self.cancel_text_dialog()
        self._eval(UNINSTALL_JS)
        self._drop("exit")


def _js_str(s):
    import json
    return json.dumps(s)


class SteamTyper:
    """Same interface as Typer, but types through Steam (for Steam's text boxes)."""

    def __init__(self, hook, fallback):
        self.hook = hook
        self.fallback = fallback

    def char(self, ch):
        self.hook.key(ch)

    def text(self, s):
        for ch in s:
            self.hook.key(ch)

    def backspace(self, n=1):
        for _ in range(n):
            self.hook.key("\b")

    def enter(self):
        self.hook.key("\n")

    mods = ()   # Steam's text boxes take no Ctrl/Alt shortcuts

    def key(self, name):
        k = {"ESC": "Escape", "TAB": "Tab", "DELETE": "Delete", "HOME": "Home",
             "END": "End", "PAGEUP": "PageUp", "PAGEDOWN": "PageDown",
             "UP": "ArrowUp", "DOWN": "ArrowDown", "LEFT": "ArrowLeft",
             "RIGHT": "ArrowRight"}.get(name)
        if k:
            self.hook.key(k)

    def arrow(self, d):
        self.hook.key("LEFT" if d < 0 else "RIGHT")

    def park_pointer(self):
        self.fallback.park_pointer()
