#!/usr/bin/env python3
"""Awesome Keyboard - a controller-driven on-screen keyboard with word suggestions.

Controls (Steam-keyboard style; while the keyboard is open):
    D-pad / left stick   move between keys (up from the top row = suggestions)
    A                    press key (hold to repeat it)
    X                    backspace (hold to keep deleting)
    B                    close the keyboard
    Y                    space (double tap after a word = ". ")
    LT                   hold = capitals while held;
                         double tap = caps lock (double tap again or hold LT to turn off)
    RT / Menu (☰)        Enter (in Steam's own text boxes it also closes the keyboard)
    RB                   jump to the leftmost suggestion; A picks one and goes
                         back to the keys (D-pad for others; RB/B to go back)
    LB                   switch letters / numbers & symbols
                         (hold: Esc, Tab, Ctrl, Alt, F1-F12, arrows...;
                         tap Ctrl/Alt/Super, then a key, for shortcuts like Ctrl+C)
    View (⧉)             close the keyboard too
    Right stick          move the keyboard around the screen
    Tap Armoury Crate    open / close the keyboard (hold it for Steam's keyboard)
    A on a text box      opens the keyboard automatically (Desktop Mode, KDE;
                         Game Mode: Steam's own text boxes, and A in Konsole)
"""
import json
import math
import os
import re
import signal
import subprocess
import sys
import time

os.environ["GDK_BACKEND"] = "x11"  # XWayland: lets the window position itself

import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

import gi
gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

import evdev  # noqa: E402
from evdev import ecodes as ec  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.expanduser("~/.local/share/padkeys")
WORDS_FILE = os.path.join(DATA, "words.txt")
LEARN_FILE = os.path.join(DATA, "learned.json")
STATE_FILE = os.path.join(DATA, "state.json")
# Game Mode (gamescope) draws the keyboard as an overlay on top of games
GAMESCOPE = "--gamescope" in sys.argv

# the files Steam's keyboard plays (Desktop Mode plays them directly)
_STEAM_SOUNDS = os.path.expanduser("~/.steam/steam/steamui/sounds")
DESKTOP_SOUNDS = {
    "Typing": os.path.join(_STEAM_SOUNDS, "deck_ui_typing.wav"),
    "BasicNav": os.path.join(_STEAM_SOUNDS, "deck_ui_navigation.wav"),
}
PID_FILE = os.path.join(DATA, "pid-gamescope" if GAMESCOPE else "pid")

DEADZONE = 0.18
MOVE_SPEED = 1400.0       # pixels per second at full right-stick tilt
REPEAT_DELAY = 0.35
REPEAT_RATE = 0.09
BKSP_DELAY = 0.4          # hold B this long before it repeats
BKSP_RATE = 0.06          # then delete one character this often
A_DELAY = 0.4             # hold A this long before the key repeats
A_RATE = 0.08             # then type it again this often
A_REPEATS = ("c:", "space", "bksp", "k:LEFT", "k:RIGHT", "k:UP", "k:DOWN",
             "k:DELETE")   # keys that repeat while A is held
LT_HOLD = 0.3             # seconds LT must be held to count as "hold"
LT_DOUBLE = 0.4           # max gap between two LT taps for caps lock
Y_DOUBLE = 0.4            # two Y taps this close after a word = ". "
LB_HOLD = 0.5             # hold LB this long for the special keys (Esc, Ctrl...)
HISTORY_MAX = 50         # sent messages remembered for the green suggestion
WORD_RE = re.compile(r"[\w']+")
# Game Mode: apps where pressing A opens the keyboard (process names)
TEXT_APPS = {"konsole", "kate", "kwrite"}


# --------------------------------------------------------------------------
# Word prediction
# --------------------------------------------------------------------------
# The word list has its apostrophes stripped ("youll", "dont"): put them back.
CONTRACTIONS = """
i'm i'll i'd i've you're you'll you'd you've he's he'll he'd she's she'll she'd
it's it'll it'd we're we'll we'd we've they're they'll they'd they've
that's that'll that'd there's there'll there'd here's what's what'll what'd
where's where'd who's who'll who'd how's how'd why's when's let's
don't doesn't didn't can't couldn't won't wouldn't shouldn't isn't aren't
wasn't weren't hasn't haven't hadn't mustn't needn't mightn't ain't y'all
could've would've should've might've must've o'clock ma'am
""".split()
# stripped forms that are real words too: offer both
BOTH_WAYS = {"its", "were", "well", "hell", "ill", "id", "wed", "shell", "shed",
             "cant", "wont", "lets", "hed", "whos", "whore", "theyd", "youd"}


def bare(w):
    return w.replace("'", "")


class Predictor:
    def __init__(self):
        self.base_score = {}
        try:
            with open(WORDS_FILE) as f:
                for line in f:
                    w, c = line.split()
                    self.base_score[w] = math.log(int(c))
        except OSError:
            pass
        # put the apostrophes back
        self.fix = {}            # stripped form -> contraction, when certain
        for c in CONTRACTIONS:
            b = bare(c)
            sc = self.base_score.get(b, 6.0)
            if b in BOTH_WAYS:
                self.base_score[c] = sc - 0.3
            else:
                self.base_score.pop(b, None)
                self.base_score[c] = sc
                self.fix[b] = c
        # pieces of split-up contractions ("weren" + "t") are not words
        for junk in ("doesn", "didn", "couldn", "wouldn", "shouldn", "isn", "wasn",
                     "weren", "hasn", "hadn", "aren", "mustn", "needn", "mightn",
                     "ll", "ve", "re", "nt"):
            self.base_score.pop(junk, None)
        # (word, word without apostrophes, score)
        # learned words rank above the most common dictionary word
        self.floor = max(self.base_score.values(), default=0.0)
        self.base = sorted(((w, bare(w), s) for w, s in self.base_score.items()),
                           key=lambda t: -t[2])
        self.words = {}
        self.bigrams = {}
        self.history = []        # messages you sent, newest first (lists of words)
        try:
            with open(LEARN_FILE) as f:
                d = json.load(f)
            self.words = d.get("words", {})
            self.bigrams = d.get("bigrams", {})
            self.history = d.get("history") or ([d["last"]] if d.get("last") else [])
        except (OSError, ValueError):
            pass
        # words learned before the apostrophes were back: "youll" -> "you'll"
        for old, new in self.fix.items():
            if old in self.words:
                self.words[new] = self.words.get(new, 0) + self.words.pop(old)
            if old in self.bigrams:
                b = self.bigrams.setdefault(new, {})
                for w, n in self.bigrams.pop(old).items():
                    b[w] = b.get(w, 0) + n
            for b in self.bigrams.values():
                if old in b:
                    b[new] = b.get(new, 0) + b.pop(old)
        self.dirty = False

    def save(self):
        if not self.dirty:
            return
        tmp = LEARN_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"words": self.words, "bigrams": self.bigrams,
                       "history": self.history}, f)
        os.replace(tmp, LEARN_FILE)
        self.dirty = False

    def learn(self, word, prev):
        w = word.lower().strip("'")
        if not w or not any(ch.isalpha() for ch in w):
            return
        w = self.fix.get(w, w)
        self.words[w] = self.words.get(w, 0) + 1
        if prev:
            p = prev.lower()
            p = self.fix.get(p, p)
            b = self.bigrams.setdefault(p, {})
            b[w] = b.get(w, 0) + 1
        self.dirty = True

    def remember(self, msg):
        """msg = the words of a message you just sent (like a console's
        learning dictionary, whole messages are kept, newest first)"""
        if not msg:
            return
        key = [bare(w.lower()) for w in msg]
        self.history = [m for m in self.history
                        if [bare(w.lower()) for w in m] != key]
        self.history.insert(0, list(msg))
        del self.history[HISTORY_MAX:]
        self.dirty = True

    def recall(self, msg, prefix, prev, n=3):
        """Words you typed before, in the same place, like a console's
        learning dictionary: if the last few words you typed also came
        before some word in a message you sent (or earlier in this one),
        that word is offered. The more words that line up, the higher it
        ranks; ties go to the newest message. Returns up to n words.
        msg = words typed so far in this message, prefix = word being typed."""
        ctx = [bare(w.lower()) for w in msg]
        p = bare(prefix.lower())
        if not ctx and not p:
            return []
        best = {}                      # bare word -> (score, word as typed)
        for age, old in enumerate([msg] + self.history):
            ob = [bare(w.lower()) for w in old]
            for j, w in enumerate(ob):
                if p and (w == p or not w.startswith(p)):
                    continue
                k = 0                  # how many words before it line up
                while k < 4 and k < j and k < len(ctx) and ob[j - 1 - k] == ctx[-1 - k]:
                    k += 1
                if k == 0 and not (j == 0 and not ctx):
                    continue           # (or: the first word of a message)
                score = 100 * (k or 1) - age
                if j == len(ctx) and k == len(ctx):
                    score += 50        # the same message from the start
                if w not in best or score > best[w][0]:
                    best[w] = (score, old[j])
        out = []
        for _, cand in sorted(best.values(), key=lambda t: -t[0])[:n]:
            fixed = self.fix.get(cand.lower())
            out.append(match_case(fixed, cand) if fixed else cand)   # youll -> you'll
        return out

    def _learned_score(self, w):
        """Words you have used rank above every dictionary word you haven't,
        so a fresh install picks up your words right away. A word that is
        not in the dictionary and was typed only once (maybe a typo) ranks
        just above the dictionary, below your other words."""
        n = self.words.get(w, 0)
        base = self.base_score.get(w)
        if base is None and n < 2:
            return self.floor + 1
        return self.floor + 3 + 3 * math.log1p(n) + 0.3 * (base or 0)

    def suggest(self, prefix, prev, n=4):
        p = prefix.lower()
        if prev:
            prev = self.fix.get(prev.lower(), prev.lower())
        if not p:
            if prev and prev in self.bigrams:
                nxt = sorted(self.bigrams[prev].items(),
                             key=lambda kv: -kv[1])
                return [w for w, _ in nxt[:n]]
            return []
        bp = bare(p)       # "youl" and "you'l" both find "you'll"
        scores = {}
        for w, b, s in self.base:
            if b.startswith(bp) and w != p:
                scores[w] = s
        for w in self.words:
            if bare(w).startswith(bp) and w != p:
                scores[w] = self._learned_score(w)
        if prev:
            for w, c in self.bigrams.get(prev, {}).items():
                if w in scores:
                    scores[w] += 3 + 2 * math.log1p(c)
        best = sorted(scores, key=lambda w: -scores[w])[:n]
        return best


def match_case(word, typed):
    if word == "i" or word.startswith("i'"):
        word = "I" + word[1:]
    if typed and typed[0].isupper():
        if len(typed) > 1 and typed.isupper():
            return word.upper()
        return word[0].upper() + word[1:]
    return word


# --------------------------------------------------------------------------
# Typing into the focused app (virtual keyboard via uinput)
# --------------------------------------------------------------------------
SHIFTED = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7",
    "*": "8", "(": "9", ")": "0", "_": "-", "+": "=", "{": "[", "}": "]",
    "|": "\\", ":": ";", '"': "'", "<": ",", ">": ".", "?": "/", "~": "`",
}
PLAIN = {
    "-": ec.KEY_MINUS, "=": ec.KEY_EQUAL, "[": ec.KEY_LEFTBRACE,
    "]": ec.KEY_RIGHTBRACE, "\\": ec.KEY_BACKSLASH, ";": ec.KEY_SEMICOLON,
    "'": ec.KEY_APOSTROPHE, ",": ec.KEY_COMMA, ".": ec.KEY_DOT,
    "/": ec.KEY_SLASH, "`": ec.KEY_GRAVE, " ": ec.KEY_SPACE,
}


class Typer:
    def __init__(self):
        keys = list(range(ec.KEY_ESC, ec.KEY_MICMUTE))
        self.ui = evdev.UInput({ec.EV_KEY: keys}, name="Awesome Keyboard virtual keyboard")
        self.mouse = evdev.UInput({ec.EV_KEY: [ec.BTN_LEFT, ec.BTN_RIGHT],
                                   ec.EV_REL: [ec.REL_X, ec.REL_Y]},
                                  name="Awesome Keyboard virtual mouse")
        time.sleep(0.3)  # let the compositor pick up the new device

    mods = ()   # modifier keys (Ctrl/Alt/Super) held for the next key only

    def key(self, name):
        """A special key by name, e.g. "ESC", "TAB", "F5", "LEFT"."""
        self._tap(getattr(ec, "KEY_" + name))

    def _tap(self, code, shift=False):
        for m in self.mods:
            self.ui.write(ec.EV_KEY, m, 1)
        if self.mods:
            self.ui.syn()
        self._tap1(code, shift)
        for m in self.mods:
            self.ui.write(ec.EV_KEY, m, 0)
        if self.mods:
            self.ui.syn()

    def _tap1(self, code, shift=False):
        if shift:
            self.ui.write(ec.EV_KEY, ec.KEY_LEFTSHIFT, 1)
            self.ui.syn()
        self.ui.write(ec.EV_KEY, code, 1)
        self.ui.syn()
        self.ui.write(ec.EV_KEY, code, 0)
        self.ui.syn()
        if shift:
            self.ui.write(ec.EV_KEY, ec.KEY_LEFTSHIFT, 0)
            self.ui.syn()
        time.sleep(0.004)

    def char(self, ch):
        if ch.isalpha() and ch.isascii():
            self._tap(getattr(ec, "KEY_" + ch.upper()), ch.isupper())
        elif ch.isdigit():
            self._tap(getattr(ec, "KEY_" + ch))
        elif ch in PLAIN:
            self._tap(PLAIN[ch])
        elif ch in SHIFTED:
            base = SHIFTED[ch]
            code = PLAIN.get(base) or getattr(ec, "KEY_" + base)
            self._tap(code, True)

    def text(self, s):
        for ch in s:
            self.char(ch)

    def backspace(self, n=1):
        for _ in range(n):
            self._tap(ec.KEY_BACKSPACE)

    def enter(self):
        self._tap(ec.KEY_ENTER)

    def park_pointer(self):
        """Push the mouse pointer to the right edge so it's out of the way."""
        # first into the top-right corner (nothing lives there)...
        for _ in range(12):
            self.mouse.write(ec.EV_REL, ec.REL_X, 400)
            self.mouse.write(ec.EV_REL, ec.REL_Y, -400)
            self.mouse.syn()
            time.sleep(0.003)
        # ...then slowly down the right edge, away from the panel and corners
        for _ in range(40):
            self.mouse.write(ec.EV_REL, ec.REL_Y, 10)
            self.mouse.syn()
            time.sleep(0.003)

    def arrow(self, d):
        self._tap(ec.KEY_LEFT if d < 0 else ec.KEY_RIGHT)


# --------------------------------------------------------------------------
# Layouts
# --------------------------------------------------------------------------
# (label, action, width-in-units)
def K(label, key, units=2):
    return (label, "k:" + key, units)


# Console-style layout: an 11-wide grid, then two rows of function keys.
# A label "text\tHINT" shows HINT (the controller button) in the corner.
def W(chars, units=2):
    return [(c, "c:" + c, units) for c in chars]


TABS = [("ABC", "page:abc", 7 / 3), ("@#:", "page:sym", 7 / 3),
        ("à\tR3", "page:acc", 7 / 3)]
BOTTOM = [
    [("Ctrl…\tL3", "page:extra", 3), ("⇧\tLT", "shift", 3)] + TABS +
    [("↵", "newline", 2), ("␣\tY", "space", 4), ("⌫\tX", "bksp", 3)],
    [("◀\tLB", "k:LEFT", 2), ("▶\tRB", "k:RIGHT", 2), K("▲", "UP"), K("▼", "DOWN"),
     ("•••\t≡", "page:opts", 3), ("✕\tB", "hide", 3), ("Paste", "paste", 3),
     ("Send\tRT", "enter", 5)],
]
LETTERS = [
    W("1234567890@"),
    W("qwertyuiop#"),
    W("asdfghjkl'/"),
    W("zxcvbnm-_?!"),
] + BOTTOM
SYMBOLS = [
    W("!?\"'#%()/\\~"),
    W("-_,.:;*&+=^"),
    W("<>@[]{}|$`", 2.2),
] + BOTTOM
# accented letters: these type in Steam's text boxes; apps and games get
# keys from a virtual US keyboard, which has none
ACCENTS = [
    W("àáâãäåąæçć", 2.2),
    W("èéêëęğìíîï", 2.2),
    W("ıłñńòóôõöø", 2.2),
    W("œśşšßùúûüý", 2.2),
    W("ÿźżžđþ", 2.2),
] + BOTTOM
# special keys: hold LB to get here
EXTRA = [
    [K("Esc", "ESC"), K("Tab", "TAB"), K("Ins", "INSERT"), K("Del", "DELETE"),
     K("Home", "HOME"), K("End", "END"), K("PgUp", "PAGEUP"), K("PgDn", "PAGEDOWN"),
     K("↑", "UP"), ("⌫", "bksp", 2)],
    [K("F%d" % i, "F%d" % i, 2) for i in range(1, 11)],
    [("Ctrl", "mod:LEFTCTRL", 3), ("Alt", "mod:LEFTALT", 3), ("Super", "mod:LEFTMETA", 3),
     K("F11", "F11"), K("F12", "F12"), K("←", "LEFT"), K("↓", "DOWN"), K("→", "RIGHT")],
] + BOTTOM
# ••• (Menu button): copy and paste, like a console's Options
OPTS = [
    [("Select all", "combo:A", 4.4), ("Copy", "combo:C", 4.4), ("Cut", "combo:X", 4.4),
     ("Paste", "combo:V", 4.4), ("Undo", "combo:Z", 4.4)],
    [K("Home", "HOME", 4.4), K("End", "END", 4.4), K("Del", "DELETE", 4.4),
     K("Esc", "ESC", 4.4), K("Tab", "TAB", 4.4)],
] + BOTTOM
CANDS = []    # ▾ on the suggestions: more of them, built when shown
PAGES = {"abc": LETTERS, "sym": SYMBOLS, "acc": ACCENTS, "extra": EXTRA,
         "opts": OPTS}
CYCLE = [LETTERS, SYMBOLS, ACCENTS]      # LB tap goes round these

CSS = b"""
#pk-root { background-color: #1e222b; padding: 0px; }
.pk-key { background-color: transparent; border-radius: 6px; }
.pk-key label { color: #ffffff; }
.pk-fn { background-color: #2f3542; border-radius: 0px; }
.pk-fn label { color: #ffffff; }
.pk-tab-on { box-shadow: inset 0 -4px 0 #ffffff; background-color: #434b5e; }
.pk-corner { color: rgba(255,255,255,0.80); }
.pk-sugbar { background-color: #2a303c; }
.pk-sug { background-color: transparent; border-radius: 6px; }
.pk-sug label { color: #ffffff; }
.pk-badge label { color: #1e222b; }
.pk-badge { background-color: #e8eaf0; border-radius: 5px; }
.pk-recall label { color: #9fe6b4; }
.pk-sel { box-shadow: inset 0 0 0 3px #ffffff; background-color: rgba(255,255,255,0.16); border-radius: 6px; }
.pk-sel label { color: #ffffff; }
.pk-on label { color: #7fd1ff; }
.pk-held { background-color: #2f7bff; }
.pk-held label { color: #ffffff; }
.pk-caps { box-shadow: inset 0 0 0 2px #7fd1ff; }
.pk-caps label { color: #7fd1ff; }
.pk-preview { background-color: #262b36; padding: 8px 14px; }
.pk-preview label { color: #ffffff; }
"""


class Keyboard:
    def __init__(self):
        self.pred = Predictor()
        self.typer = self.uinput_typer = Typer()
        self.steam = None
        self.sound_procs = []
        self.desktop_sound = None
        self.last_hold = 0.0     # last Armoury Crate hold (= wants Steam's keyboard)
        self.ui_busy_at = 0.0    # last time a Steam menu was seen over the app
        self.a_pressed_at_busy = False
        self.guide_x_at = 0.0    # last Xbox button + X
        self.shift_tap = False   # ⇧ was tapped (not the automatic capital)
        self.lt_typed = False    # letters typed while LT was held
        self.helper = None
        self.visible = False
        self.page = LETTERS
        self.shift = False
        self.caps = False
        self.last_shift_press = 0.0
        self.word = ""          # the word currently being typed
        self.prev_word = None   # last finished word, for next-word prediction
        self.line = ""          # text typed in this message (for recall)
        self.sentence_start = True
        self.suggestions = []
        self.sel = (0, 0)       # (row, col); row -1 = suggestion bar
        self.key_sel = None     # key you were on before jumping to suggestions
        self.axes = {k: 0.0 for k in ("LX", "LY", "RX", "RY", "LT", "RT", "HX", "HY")}
        self.buttons = set()
        self.nav_dir = None
        self.nav_next = 0.0
        self.trig_latch = {"LT": False, "RT": False}
        self.bksp_next = 0.0
        self.a_next = 0.0
        self.y_space_at = 0.0     # when Y last typed a space right after a word
        self.mods = set()         # Ctrl/Alt/Super tapped on the special-keys page
        self.lb_down = None       # when LB went down (tap = 123, hold = special keys)
        self.lb_extra = False
        self.a_repeat = False     # only an A press made on the keyboard repeats
        self.a_pressed_at = None
        self.a_down_at = 0.0      # last A press while closed (Steam boxes need one)
        self.steam_info = {}
        self.dialog_hidden = False  # Steam's "Please enter text" box is hidden
        self.perf_saved = 0         # Performance Overlay level to put back on close
        self.preview = None         # its text, shown at the top of the keyboard
        self.saved_pos = None     # your spot, while a Steam text box moved it
        self.submitted = False    # Enter was pressed in a Steam text box
        self.kwin_vk = None
        try:
            self.kwin_vk = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None, "org.kde.KWin",
                "/VirtualKeyboard", "org.kde.kwin.VirtualKeyboard", None)
        except GLib.Error:
            pass
        self.b_deleting = False
        self.lt_down = 0.0
        self.lt_hold = False
        self.lt_long = False
        self.last_lt_tap = 0.0
        self.last_tick = time.monotonic()
        self.comm_pid = None      # the last focused app's pid, and if it's a text app
        self.comm_text = False

        self._build_window()
        self._start_helper()
        if GAMESCOPE:
            try:
                from steamhook import SteamHook
                self.steam = SteamHook(self._on_steam_request)
            except Exception as e:
                print("padkeys: Steam hook unavailable:", e, file=sys.stderr)
        self.kb_guard = None
        if not GAMESCOPE:
            try:
                from steamhook import DesktopKeyboardGuard
                self.kb_guard = DesktopKeyboardGuard()
            except Exception as e:
                print("padkeys: keyboard guard unavailable:", e, file=sys.stderr)
        self.a11y = None
        self.front = None          # KWin: which window is in front
        self.steam_text = None     # Steam's windows: is a text box selected
        if not GAMESCOPE:
            try:
                from kwinfocus import KWinFocus
                self.front = KWinFocus()
            except Exception as e:
                print("padkeys: KWin focus unavailable:", e, file=sys.stderr)
            try:
                from steamhook import DesktopSteamText
                self.steam_text = DesktopSteamText()
            except Exception as e:
                print("padkeys: Steam text check unavailable:", e, file=sys.stderr)
            try:
                import a11yfocus
                if a11yfocus.enable():
                    self.a11y = a11yfocus
            except Exception as e:
                print("padkeys: accessibility focus unavailable:", e, file=sys.stderr)
        self.noa = False          # Steam is not getting A (text app in front)
        self.noa_paused = False   # Steam's keyboard was asked for over a text app
        self.root_props = None
        if GAMESCOPE:
            try:
                from xprops import RootProps
                self.root_props = RootProps()
            except Exception as e:
                print("padkeys: falling back to xprop:", e, file=sys.stderr)
        # the 60 Hz tick only runs while it has something to do (keyboard
        # open, or an A press that may be opening a text box)
        self.tick_id = None
        GLib.timeout_add(250, self._noa_check)
        GLib.timeout_add_seconds(60, self._autosave)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self._on_usr1)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._quit)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self._quit)

    # ---------------- window ----------------
    def _build_window(self):
        prov = Gtk.CssProvider()
        prov.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        mon = Gdk.Display.get_default().get_primary_monitor() or \
            Gdk.Display.get_default().get_monitor(0)
        self.geo = mon.get_geometry()
        self.unit = max(18, int(self.geo.width / 44))
        self.font_px = int(self.unit * 0.9)

        # A popup (override-redirect) window: always on top, never takes focus,
        # so keystrokes go to whatever app you were typing in.
        self.win = Gtk.Window(type=Gtk.WindowType.POPUP)
        self.win.set_accept_focus(False)
        screen = self.win.get_screen()
        visual = screen.get_rgba_visual()
        if visual:
            self.win.set_visual(visual)
        self.win.set_app_paintable(True)
        self.win.connect("draw", self._clear_bg)

        self.root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.root.set_name("pk-root")
        if GAMESCOPE:
            # A full-screen, see-through overlay; the keyboard panel moves inside it
            self.win.move(self.geo.x, self.geo.y)
            self.win.set_default_size(self.geo.width, self.geo.height)
            self.win.resize(self.geo.width, self.geo.height)
            self.fixed = Gtk.Fixed()
            self.panel = Gtk.EventBox()
            self.panel.set_visible_window(False)
            self.panel.set_app_paintable(True)
            self.panel.connect("draw", self._paint_panel)
            self.panel.add(self.root)
            self.fixed.put(self.panel, 0, 0)
            self.win.add(self.fixed)
        else:
            self.win.add(self.root)
        self._render()

        st = self._load_state()
        if GAMESCOPE:
            # newer gamescope may only notice the overlay flag if it is set
            # before the window is first mapped
            self.win.realize()
            self._mark_gamescope_overlay()
        self.win.show_all()
        if GAMESCOPE:
            # gamescope keeps drawing an overlay's last frame after it is
            # unmapped, so the overlay stays mapped and only the panel hides
            self._mark_gamescope_overlay()
            self.panel.hide()
        else:
            self.win.hide()
        widget = self.panel if GAMESCOPE else self.win
        w, h = widget.get_preferred_size()[1].width, widget.get_preferred_size()[1].height
        self.size = (w, h)
        self.pos = [st.get("x", self.geo.x + (self.geo.width - w) / 2),
                    st.get("y", self.geo.y + self.geo.height - h - 30)]
        self._clamp()

    def _mark_gamescope_overlay(self):
        """Tell gamescope to draw this window on top of games (like MangoHud)."""
        from gi.repository import GdkX11  # noqa: F401
        xid = self.win.get_window().get_xid()
        subprocess.run(["xprop", "-id", str(xid), "-f", "GAMESCOPE_EXTERNAL_OVERLAY",
                        "32c", "-set", "GAMESCOPE_EXTERNAL_OVERLAY", "1"],
                       capture_output=True)

    def _place(self):
        if GAMESCOPE:
            self.fixed.move(self.panel, int(self.pos[0] - self.geo.x),
                            int(self.pos[1] - self.geo.y))
        else:
            self.win.move(int(self.pos[0]), int(self.pos[1]))

    def _clear_bg(self, widget, cr):
        # transparent window, then (desktop) a solid rounded panel
        cr.set_source_rgba(0, 0, 0, 0)
        cr.set_operator(0)  # CAIRO_OPERATOR_CLEAR
        cr.paint()
        cr.set_operator(2)  # CAIRO_OPERATOR_OVER
        if GAMESCOPE:
            return False
        return self._paint_panel(widget, cr)

    def _paint_panel(self, widget, cr):
        a = widget.get_allocation()
        rad = 4
        w, h = a.width, a.height
        cr.new_sub_path()
        cr.arc(w - rad, rad, rad, -math.pi / 2, 0)
        cr.arc(w - rad, h - rad, rad, 0, math.pi / 2)
        cr.arc(rad, h - rad, rad, math.pi / 2, math.pi)
        cr.arc(rad, rad, rad, math.pi, 1.5 * math.pi)
        cr.close_path()
        cr.set_source_rgba(0.118, 0.133, 0.169, 0.98)
        cr.fill()
        return False

    def _key_widget(self, text, units, cls, action):
        eb = Gtk.EventBox()
        eb.set_visible_window(True)
        text, _, corner = text.partition("\t")
        lab = Gtk.Label()
        lab.set_markup('<span font_desc="Sans %dpx">%s</span>' % (
            self.font_px, GLib.markup_escape_text(text)))
        if corner:       # the controller button for this key, console-style
            ov = Gtk.Overlay()
            ov.add(lab)
            small = Gtk.Label(halign=Gtk.Align.END, valign=Gtk.Align.START)
            small.set_margin_end(5)
            small.set_margin_top(2)
            small.set_markup('<span font_desc="Sans Bold %dpx">%s</span>' % (
                max(9, int(self.font_px * 0.42)), GLib.markup_escape_text(corner)))
            small.get_style_context().add_class("pk-corner")
            ov.add_overlay(small)
            eb.add(ov)
        else:
            eb.add(lab)
        eb.pk_label = lab    # the main label, even when wrapped in an Overlay
        eb.set_size_request(int(self.unit * units), int(self.unit * 2.1))
        eb.get_style_context().add_class(cls)
        eb.connect("button-press-event", lambda *_: self._activate_action(action) or True)
        return eb

    def _render(self):
        for c in self.root.get_children():
            self.root.remove(c)
        self.rows = []   # list of rows; each row: list of (widget, action)

        # suggestion bar
        done = self.line[:len(self.line) - len(self.word)] if self.word else self.line
        self.recall = None
        if not self.line.strip():
            # nothing typed yet: no suggestions until you start a word
            self.suggestions = []
        else:
            self.recall = self.pred.recall(WORD_RE.findall(done), self.word,
                                           self.prev_word) or None
            got = list(self.recall or [])
            for w in self.pred.suggest(self.word, self.prev_word, 4):
                if len(got) >= 4:
                    break
                if bare(w.lower()) not in (bare(g.lower()) for g in got):
                    got.append(w)
            self.suggestions = got
        if self.dialog_hidden:
            # what you've typed so far (Steam's own box is hidden)
            t = self.steam.dialog_text() if self.steam else None
            if t is not None:
                self.preview = t
            pv = Gtk.Label(xalign=0)
            pv.set_ellipsize(1)       # PANGO_ELLIPSIZE_START: keep the end visible
            pv.set_markup('<span font_desc="Sans %dpx">%s<span foreground="#7fd1ff">▏</span></span>' % (
                self.font_px, GLib.markup_escape_text(self.preview or "")))
            peb = Gtk.EventBox()
            peb.get_style_context().add_class("pk-preview")
            peb.add(pv)
            self.root.pack_start(peb, False, False, 0)

        sbox = Gtk.Box(spacing=6)
        sug_row = []
        badge = Gtk.Label()
        badge.set_markup('<span font_desc="Sans Bold %dpx"> RB </span>' % int(self.font_px * 0.5))
        beb = Gtk.EventBox(valign=Gtk.Align.CENTER)
        beb.add(badge)
        beb.get_style_context().add_class("pk-badge")
        beb.set_margin_start(10)
        sbox.pack_start(beb, False, False, 0)
        row_units = 22
        n = max(1, len(self.suggestions))
        sw = (row_units * self.unit - self.unit * 3.6 - 6 * n) / n
        if self.suggestions:
            for k, s in enumerate(self.suggestions):
                green = self.recall and k < len(self.recall)
                if green:
                    shown = s          # as you typed it last time
                    if self.word[:1].isupper() or self.caps:
                        shown = match_case(s, self.word if self.word else "A")
                else:
                    shown = match_case(s, self.word if self.word else
                                       ("A" if self.sentence_start else ""))
                wdg = self._key_widget(shown, sw / self.unit, "pk-sug", "sug:" + shown)
                if green:
                    wdg.get_style_context().add_class("pk-recall")
                sbox.pack_start(wdg, True, True, 0)
                sug_row.append((wdg, "sug:" + shown))
            wdg = self._key_widget("▾", 1.6, "pk-sug", "more")   # more suggestions
            sbox.pack_start(wdg, False, False, 0)
            sug_row.append((wdg, "more"))
        else:
            wdg = self._key_widget(" ", sw / self.unit, "pk-sug", "noop")
            sbox.pack_start(wdg, True, True, 0)
        sbar = Gtk.EventBox()
        sbar.get_style_context().add_class("pk-sugbar")
        sbar.add(sbox)
        self.root.pack_start(sbar, False, False, 0)
        self.sug_row = sug_row

        page = self.page
        if page is CANDS:
            more = self.suggestions[:]
            for w in self.pred.suggest(self.word, self.prev_word, 16):
                if w.lower() not in (m.lower() for m in more):
                    more.append(w)
            more = [match_case(w, self.word if self.word else
                               ("A" if self.sentence_start else "")) for w in more[:16]]
            page = [[(w, "sug:" + w, 5.5) for w in more[i:i + 4]]
                    for i in range(0, len(more), 4)] + BOTTOM
        for row in page:
            fn = any(row is b for b in BOTTOM)
            box = Gtk.Box(spacing=2 if fn else 6)
            box.set_halign(Gtk.Align.CENTER)
            r = []
            for label, action, units in row:
                text = label
                if action.startswith("c:") and label.isalpha() and len(label) == 1:
                    up = label.upper()
                    text = up if self._upper() and len(up) == 1 else label
                    action = "c:" + text
                wdg = self._key_widget(text, units, "pk-fn" if fn else "pk-key", action)
                if action.startswith("page:") and PAGES.get(action[5:]) is self.page:
                    wdg.get_style_context().add_class("pk-tab-on")
                if action.startswith("mod:") and getattr(ec, "KEY_" + action[4:]) in self.mods:
                    wdg.get_style_context().add_class("pk-caps")
                if action == "shift" and self._upper():
                    ctx = wdg.get_style_context()
                    if self.lt_hold:
                        ctx.add_class("pk-held")      # LT being held: solid blue
                    elif self.caps:
                        ctx.add_class("pk-caps")      # caps lock: outlined + ⇪
                    else:
                        ctx.add_class("pk-on")        # next letter only
                    if self.caps:
                        wdg.pk_label.set_markup(
                            '<span font_desc="Sans %dpx">⇪</span>' % self.font_px)
                box.pack_start(wdg, False, False, 0)
                r.append((wdg, action))
            self.root.pack_start(box, False, False, 0)
            self.rows.append(r)


        # keep selection valid
        r, c = self.sel
        if r == -1 and not self.sug_row:
            r = 0
        if r >= 0:
            r = min(r, len(self.rows) - 1)
            c = min(c, len(self.rows[r]) - 1)
        else:
            c = min(c, len(self.sug_row) - 1)
        self.sel = (r, c)
        self.root.show_all()
        self._paint_sel()
        if getattr(self, "win", None) is not None:
            if not GAMESCOPE:
                self.win.resize(1, 1)       # shrink to fit a shorter page
            GLib.idle_add(self._refit)

    def _refit(self):
        """Pages differ in height: keep the whole keyboard on screen."""
        if self.visible:
            self._clamp()
            self._place()
        return False

    def _row(self, r):
        return self.sug_row if r == -1 else self.rows[r]

    def _paint_sel(self):
        for r in [-1] + list(range(len(self.rows))):
            for i, (w, _) in enumerate(self._row(r)):
                ctx = w.get_style_context()
                if (r, i) == self.sel:
                    ctx.add_class("pk-sel")
                else:
                    ctx.remove_class("pk-sel")

    def _center_x(self, w):
        a = w.get_allocation()
        return a.x + a.width / 2

    def _sound(self, name):
        """Steam's keyboard sounds: through Steam itself in Game Mode, and
        Steam's same sound files played directly in Desktop Mode."""
        if self.steam and self.steam.connected:
            self.steam.sound(name)
            return
        if GAMESCOPE:
            return
        path = DESKTOP_SOUNDS.get(name)
        if not path or not os.path.exists(path):
            return
        if self.desktop_sound is None:
            try:
                from steamhook import DesktopSound
                self.desktop_sound = DesktopSound()
            except Exception:
                self.desktop_sound = False
        if self.desktop_sound and self.desktop_sound.play(os.path.basename(path)):
            return
        # Steam not reachable: play the file directly
        self.sound_procs = [p for p in self.sound_procs if p.poll() is None]
        if len(self.sound_procs) > 6:      # holding a key: don't pile up
            return
        try:
            self.sound_procs.append(subprocess.Popen(
                ["pw-play", path], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        except OSError:
            pass

    def _navigate(self, dx, dy):
        self._sound("BasicNav")
        r, c = self.sel
        if dx:
            row = self._row(r)
            if row:
                c = (c + dx) % len(row)
        elif dy:
            nr = r + dy
            lo = -1 if self.sug_row else 0
            if nr < lo:
                nr = len(self.rows) - 1
            elif nr >= len(self.rows):
                nr = lo
            cur = self._row(r)[c][0] if self._row(r) else None
            x = self._center_x(cur) if cur else 0
            target = self._row(nr)
            c = min(range(len(target)),
                    key=lambda i: abs(self._center_x(target[i][0]) - x))
            if nr == -1 and r >= 0:
                self.key_sel = self.sel   # back here after picking a suggestion
            r = nr
        self.sel = (r, c)
        self._paint_sel()

    # ---------------- actions ----------------
    def _activate_action(self, action):
        if action == "noop":
            return
        self._sound("Typing")
        if action.startswith("c:"):
            self._type_char(action[2:])
        elif action.startswith("sug:"):
            self._accept(action[4:])
        elif action == "space":
            self._type_char(" ")
        elif action == "bksp":
            self._backspace()
        elif action == "enter":
            self._finish_word()
            self._end_message()
            self.typer.enter()
            if self.typer is not self.uinput_typer:
                # Steam's text boxes (search etc.): Enter means done, like
                # Steam's own keyboard
                self.submitted = True
                self.hide()
                return
            self.prev_word = None
            self.sentence_start = True
            self._auto_shift()
            self._render()
        elif action == "shift":
            self._toggle_shift()
        elif action == "page":
            # LB tap: ABC -> @#: -> à -> ABC
            i = next((k for k, pg in enumerate(CYCLE) if pg is self.page), -1)
            self.page = CYCLE[(i + 1) % len(CYCLE)]
            self.lb_extra = False
            self._render()
        elif action == "more":
            self.cand_back = self.page if self.page is not CANDS else LETTERS
            self.page = CANDS
            self.sel = (0, 0)
            self._render()
            return
        elif action == "newline":
            # ↵: a line break without sending (Shift+Enter), like a console
            if hasattr(self.typer, "key"):
                self.mods = {ec.KEY_LEFTSHIFT}
                self._special_key("ENTER")
            else:
                self.typer.enter()
            self.line += "\n"
        elif action == "paste":
            self._paste()
        elif action.startswith("combo:"):
            self.mods = {ec.KEY_LEFTCTRL}       # Select all / Copy / Cut / Paste
            self._special_key(action[6:])
            if self.page is OPTS:
                self.page = LETTERS
                self._render()
        elif action.startswith("page:"):
            pg = PAGES[action[5:]]
            # pressing the button of the page you're on goes back to letters
            self.page = LETTERS if pg is self.page and pg in (EXTRA, OPTS) else pg
            self.lb_extra = False
            self._render()
        elif action == "hide":
            self.hide()
        elif action.startswith("k:"):
            self._special_key(action[2:])
        elif action.startswith("mod:"):
            code = getattr(ec, "KEY_" + action[4:])
            self.mods ^= {code}       # tap Ctrl/Alt/Super: on for the next key
            self._render()

    def _auto_shift(self):
        self.shift_tap = False
        if not self.caps:
            self.shift = self.sentence_start

    def _upper(self):
        return self.shift or self.caps or self.lt_hold

    def _toggle_shift(self):
        """⇧ / LT tap, like a console: next letter capital, press again for
        caps lock, again for lowercase."""
        if self.caps:
            self.caps = False
            self.shift = False
        elif self.shift and self.shift_tap:
            self.caps = True
            self.shift = False
        else:
            self.shift = True
        self.shift_tap = self.shift
        self._render()

    def _finish_word(self):
        if self.word:
            self.pred.learn(self.word, self.prev_word)
            self.prev_word = self.word
            self.word = ""

    def _end_message(self):
        """Enter: remember the message you just sent for the recall suggestion"""
        self.pred.remember(WORD_RE.findall(self.line))
        self.line = ""
        self.pred.save()

    def _paste(self):
        """Paste key: Ctrl+V into apps; Steam's text boxes take no shortcuts,
        so there the clipboard's text is typed in instead."""
        if self.typer is self.uinput_typer:
            self.mods = {ec.KEY_LEFTCTRL}
            self._special_key("V")
            return
        text = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text()
        if not text:
            try:
                text = subprocess.run(["wl-paste", "--no-newline"], capture_output=True,
                                      text=True, timeout=1).stdout
            except (OSError, subprocess.SubprocessError):
                text = ""
        if text:
            self._finish_word()
            self.prev_word = None
            self.typer.text(text)
            self.line += text
            self._render()

    def _special_key(self, name):
        self._finish_word()
        self.prev_word = None
        if hasattr(self.typer, "key"):
            self.typer.mods = tuple(self.mods)
            self.typer.key(name)
            self.typer.mods = ()
        self.mods = set()
        self._render()

    def _type_char(self, ch):
        if self.mods and len(ch) == 1:
            # Ctrl/Alt/Super + key (e.g. Ctrl+C): a shortcut, not typing
            mods = set(self.mods)
            if self.lt_hold or self.caps:
                mods.add(ec.KEY_LEFTSHIFT)      # LT held too: Ctrl+Shift+T etc.
            self.typer.mods = tuple(mods)
            self.typer.char(ch.lower() if ch.isalpha() else ch)
            self.typer.mods = ()
            self.mods = set()
            self.word = ""
            self._render()
            return
        if ch != " ":
            self.y_space_at = 0.0
        if ch.isalpha() and len(ch) == 1:
            ch = ch.upper() if self._upper() else ch.lower()
            if self.lt_hold:
                self.lt_typed = True
        self.typer.char(ch)
        self.line += ch
        if ch.isalnum() or ch == "'":
            self.word += ch
            self.sentence_start = False
        else:
            self._finish_word()
            if ch in ".!?":
                self.prev_word = None
                self.sentence_start = True
            elif ch != " ":
                self.prev_word = None
        if not self.caps:
            self.shift = False
        if ch == " ":
            self._auto_shift()
        self._render()

    def _backspace(self):
        self.y_space_at = 0.0
        self.typer.backspace()
        self.line = self.line[:-1]
        if self.word:
            self.word = self.word[:-1]
        else:
            # back into the word before: edit it again, and the words before
            # it give the next-word guesses
            m = re.search(r"([\w']+)$", self.line)
            if m:
                self.word = m.group(1)
                before = WORD_RE.findall(self.line[:m.start()])
                self.prev_word = before[-1] if before else None
        self._render()

    def _accept(self, shown):
        self.y_space_at = 0.0
        if self.word:
            self.typer.backspace(len(self.word))
            self.line = self.line[:len(self.line) - len(self.word)]
        self.typer.text(shown + " ")
        self.line += shown + " "
        self.pred.learn(shown, self.prev_word)
        self.prev_word = shown
        self.word = ""
        self.sentence_start = False
        if not self.caps:
            self.shift = False
        if self.page is CANDS:
            self.page = getattr(self, "cand_back", LETTERS)
            self.sel = self.key_sel or (0, 0)
        if self.sel[0] == -1:
            self.sel = self.key_sel or (0, 0)   # back to the key you were on
        self._render()

    def _text_box_active(self):
        """True when the thing A was pressed on takes text (KDE desktop)."""
        if self.front and self.front.cls == "steam":
            # Steam's windows don't report their focus: ask Steam itself
            r = self.steam_text.focused() if self.steam_text else None
            return bool(r)
        if self.a11y:
            r = self.a11y.text_box_focused(TEXT_APPS, self.front and self.front.pid)
            if r is not None:
                return r     # the focused widget itself: a text box or not
        # the app doesn't say what has its focus: ask KWin (whole-app answer)
        if not self.kwin_vk:
            return False
        v = self.kwin_vk.get_cached_property("activeClientSupportsTextInput")
        return bool(v and v.unpack())

    def _leave_suggestions(self):
        self.sel = self.key_sel or (0, 0)
        self._paint_sel()

    # ---------------- show / hide ----------------
    def show(self, steam_box=False):
        if self.visible:
            return
        self.visible = True
        self._wake_tick()
        if steam_box and self.steam:
            from steamhook import SteamTyper
            self.typer = SteamTyper(self.steam, self.uinput_typer)
        else:
            self.typer = self.uinput_typer
        self.word = ""
        self.prev_word = None
        self.line = ""
        self.sentence_start = True
        self.page = LETTERS
        self.caps = False
        self.mods = set()
        self.lb_down = None
        self._auto_shift()
        self.sel = (0, 0)
        self._render()
        self._place()
        if GAMESCOPE:
            self.panel.show_all()
            self.win.queue_draw()
        else:
            self.win.show_all()
        self._helper_cmd("intercept 1")
        self.noa_paused = False
        if self.kb_guard and time.monotonic() - self.last_hold > 1.5:
            self.kb_guard.arm(2.5)
        self._close_steam_keyboard()
        self._perf_overlay_off()
        if not GAMESCOPE:
            self.typer.park_pointer()   # Game Mode hides the pointer by itself

    def hide(self):
        if not self.visible:
            return
        self.visible = False
        if GAMESCOPE:
            self.panel.hide()
            self.win.queue_draw()
        else:
            self.win.hide()
        self._perf_overlay_restore()
        self._finish_word()
        self.line = ""          # closed without sending: not remembered
        self._helper_cmd("intercept 0")
        self.pred.save()
        if self.dialog_hidden:
            self.dialog_hidden = False
            self.preview = None
            if not self.submitted:
                self.steam.cancel_text_dialog()   # closed with B: cancel it too
        self.submitted = False
        if self.saved_pos is not None:            # back to where you put it
            self.pos, self.saved_pos = self.saved_pos, None
            self._place()
        self._save_state()

    # ---------------- Game Mode: Steam text boxes / text apps ----------------
    def _on_steam_request(self, info=None):
        """A Steam text box asked for a keyboard."""
        self.steam_info = info or {}
        if time.monotonic() - self.guide_x_at < 1.5:
            return        # Steam saw Xbox + X too; this keyboard handles it
        if not self.visible and time.monotonic() - self.a_down_at > 1.5 \
                and time.monotonic() - self.last_hold > 1.5:
            # nobody pressed A on a text box: Steam (or a game) focused one
            # by itself. Stay closed; pressing A on the box opens it
            print("padkeys: keyboard request without A, ignored",
                  file=sys.stderr, flush=True)
            return
        if time.monotonic() - self.last_hold < 1.5:
            self.steam.show_steam_keyboard()     # Armoury Crate hold wants Steam's
            return
        # give a just-arriving Armoury Crate hold a moment to show up
        GLib.timeout_add(150, self._steam_request_later)

    def _close_steam_keyboard(self):
        """Opening this keyboard closes Steam's, if it is up."""
        try:
            if GAMESCOPE:
                if self.steam and self.steam.close_steam_keyboard():
                    print("padkeys: closed Steam's keyboard", file=sys.stderr)
            else:
                import threading
                from steamhook import close_desktop_steam_keyboard
                threading.Thread(target=close_desktop_steam_keyboard,
                                 args=(lambda: self.visible,),
                                 daemon=True).start()
        except Exception as e:
            print("padkeys: closing Steam's keyboard failed:", e, file=sys.stderr)

    def _switch_to_steam_keyboard(self):
        """Armoury Crate held while this keyboard is up: close it and bring up
        Steam's own keyboard instead, typing into the same place."""
        if not GAMESCOPE:
            # Desktop Mode: Steam's desktop client opens its keyboard by URL
            self.hide()
            self._open_steam_keyboard()
            def _open():
                try:
                    subprocess.Popen(["steam", "steam://open/keyboard"],
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL,
                                     start_new_session=True)
                except Exception as e:
                    print("padkeys: can't open Steam's keyboard:", e, file=sys.stderr)
                return False
            GLib.timeout_add(150, _open)
            return
        if self.typer is self.uinput_typer:
            # an app or game (not a Steam text box): press Steam + X, which
            # brings up Steam's keyboard over anything
            self.hide()
            self._open_steam_keyboard()
            if self.steam:
                # Steam never saw the hold (the controller was locked to this
                # keyboard): open Steam's keyboard the way Steam + X does
                GLib.timeout_add(150, lambda: self.steam.open_modal_keyboard() and False)
            return
        if self.dialog_hidden:
            self.steam.unhide_text_dialog()   # Steam's box comes back...
            self.dialog_hidden = False        # ...and must not be cancelled
            self.preview = None
        self.hide()
        # once the controller is unlocked, open Steam's keyboard
        GLib.timeout_add(120, lambda: self.steam.show_steam_keyboard() and False)

    def _open_steam_keyboard(self):
        """Armoury Crate hold: InputPlumber already sends Steam + X for it and
        the Steam hook lets that through, so only make sure A reaches Steam's
        keyboard."""
        self.noa_paused = True       # Steam's keyboard needs A...
        # ...but reloading the controller profile while Armoury Crate is still
        # held cancels Steam + X (Konsole/Kate/KWrite), so wait for the hold
        GLib.timeout_add(1500, lambda: self._set_noa(False) or False)

    def _steam_request_later(self):
        if time.monotonic() - self.last_hold < 1.5:
            self.steam.show_steam_keyboard()
        elif not self.visible or (GAMESCOPE and self.steam and
                                  self.typer is self.uinput_typer):
            if self.visible:
                # already open from Armoury Crate (typing into the game), and
                # now the game asks Steam for its text box: type into that box
                from steamhook import SteamTyper
                self.typer = SteamTyper(self.steam, self.uinput_typer)
                self.dialog_hidden = False
                print("padkeys: game opened Steam's text box while open",
                      file=sys.stderr, flush=True)
            else:
                self.show(steam_box=True)
                self._avoid_text_box(self.steam_info)
            if GAMESCOPE:
                # a game asking for text gets a big Steam "Please enter text"
                # box on a layer above this keyboard; hide it (it may still be
                # appearing, so try a few times)
                for ms in (0, 150, 400, 900):
                    GLib.timeout_add(ms, self._hide_steam_dialog)
        return False

    def _hide_steam_dialog(self):
        if not self.visible or self.dialog_hidden:
            return False
        text = self.steam.hide_text_dialog()
        print("padkeys: hide Steam text box ->", repr(text), file=sys.stderr, flush=True)
        if text is not None:
            self.dialog_hidden = True
            self.preview = text
            self._render()
        return False

    def _game_in_front(self):
        """Game Mode: is a game (not Steam itself) the app in front?"""
        try:
            appid = self._root_prop("GAMESCOPE_FOCUSED_APP")[0]
        except (TypeError, IndexError):
            return False
        print("padkeys: app in front", appid, file=sys.stderr, flush=True)
        return appid not in (0, 769)    # 769 = Steam's own UI

    def _avoid_text_box(self, info):
        """Steam/a game asked for the keyboard: open it where Steam's own
        keyboard would go, so Steam's text box doesn't cover it. The spot you
        moved it to is restored when it closes."""
        self.saved_pos = list(self.pos)
        a = self.panel.get_allocation() if GAMESCOPE else None
        w, h = (a.width, a.height) if a and a.width > 1 else self.size
        g = self.geo
        x = g.x + (g.width - w) / 2
        y = g.y + g.height - h - 20               # bottom centre
        f = info.get("field") or {}
        try:
            top, bottom = float(f["top"]), float(f["bottom"])
            # a box in the lower part of the screen: sit just above it
            if bottom > top >= 0 and bottom > g.height * 0.55 \
                    and top - 12 - h >= g.y:
                y = top - 12 - h
        except (KeyError, TypeError, ValueError):
            pass
        print("padkeys: steam keyboard at", int(x), int(y), "for", info,
              file=sys.stderr, flush=True)
        self.pos = [x, y]
        self._clamp()
        self._place()

    def _text_app_focused(self):
        """Game Mode: is the app in front a text app such as Konsole?"""
        try:
            focused = self._root_prop("GAMESCOPE_FOCUSED_WINDOW")[0]
            wins = self._root_prop("GAMESCOPE_FOCUSABLE_WINDOWS") or []
            for i in range(0, len(wins) - 2, 3):     # (window, appid, pid) triples
                if wins[i] == focused:
                    pid = wins[i + 2]
                    if pid == self.comm_pid:
                        return self.comm_text
                    with open("/proc/%d/comm" % pid) as f:
                        self.comm_pid = pid
                        self.comm_text = f.read().strip() in TEXT_APPS
                        return self.comm_text
        except (OSError, TypeError, IndexError):
            pass
        return False

    def _root_prop(self, name):
        """A gamescope property of the root window as a list of ints, or None."""
        if self.root_props:
            return self.root_props.get(name)
        try:          # no libX11 through ctypes: ask xprop (slow, a new process)
            out = subprocess.run(
                ["xprop", "-display", os.environ.get("DISPLAY", ":0"), "-root",
                 name], capture_output=True, text=True, timeout=1).stdout
            return [int(x) for x in out.split("=", 1)[1].split(",")]
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            return None

    def _ui_idle(self):
        """No Steam menu over the app; remembers when one last was."""
        if not self.steam or self.steam.ui_idle():
            return True
        now = time.monotonic()
        if now - self.ui_busy_at > 1.0:
            print("padkeys: Steam menu open over the app", file=sys.stderr, flush=True)
        self.ui_busy_at = now
        return False

    def _set_noa(self, on):
        if on != self.noa:
            self.noa = on
            self._helper_cmd("noa 1" if on else "noa 0")

    def _noa_check(self):
        """While A would open Awesome Keyboard (Game Mode: Konsole/Kate/KWrite in
        front with no Steam menu open; Desktop Mode: a text box selected), keep
        A from Steam, which would also send it to the app as Enter (a new empty
        prompt line in Konsole)."""
        if self.visible:
            return True               # Steam gets nothing while it's open anyway
        if GAMESCOPE:
            text_app = self._text_app_focused()
        else:
            text_app = self._text_box_active()
        if not text_app:
            self.noa_paused = False
        idle = self._ui_idle() if text_app else True   # always track menus
        want = text_app and not self.noa_paused and idle
        self._set_noa(want)
        return True

    def toggle(self):
        self.hide() if self.visible else self.show()

    def _on_usr1(self):
        self.toggle()
        return True

    # ---------------- persistence ----------------
    def _load_state(self):
        try:
            with open(STATE_FILE) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save_state(self):
        try:
            with open(STATE_FILE, "w") as f:
                json.dump({"x": self.pos[0], "y": self.pos[1]}, f)
        except OSError:
            pass

    def _autosave(self):
        self.pred.save()
        return True

    # ---------------- controller ----------------
    def _start_helper(self):
        # install.sh puts a root-owned copy of the helper here, so sudo only has
        # to allow that one command; otherwise use the copy next to this file
        helper = "/var/lib/padkeys/helper.py"
        if not os.path.exists(helper):
            helper = os.path.join(HERE, "helper.py")
        cmd = ["sudo", "-n", "/usr/bin/python3", "-I", helper]
        self.helper = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       bufsize=0)
        self.helper_buf = b""
        GLib.io_add_watch(self.helper.stdout.fileno(), GLib.PRIORITY_HIGH,
                          GLib.IO_IN | GLib.IO_HUP, self._on_helper)

    def _helper_cmd(self, s):
        try:
            self.helper.stdin.write((s + "\n").encode())
            self.helper.stdin.flush()
        except (OSError, AttributeError):
            pass

    def _on_helper(self, src, cond):
        data = os.read(self.helper.stdout.fileno(), 65536)
        if not data:
            print("padkeys: controller helper stopped", file=sys.stderr)
            self._quit()
            return False
        self.helper_buf += data
        *lines, self.helper_buf = self.helper_buf.split(b"\n")
        for line in lines:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            t = ev.get("t")
            if t == "a":
                self.axes[ev["n"]] = ev["v"]
            elif t == "b":
                try:
                    self._on_button(ev["n"], ev["v"])
                except Exception:
                    # never let one bad button press stop the controller from
                    # being read (Steam is locked out while we're open)
                    import traceback
                    traceback.print_exc()
            elif t == "error":
                print("padkeys:", ev.get("msg"), file=sys.stderr)
        return True

    def _on_button(self, name, down):
        if down:
            self.buttons.add(name)
        else:
            self.buttons.discard(name)
        if name == "GUIDE" and self.kb_guard:
            # Desktop: Steam also opens its keyboard for Xbox + X; close it
            # the moment it appears
            self.kb_guard.arm(10 if down else 1.0)
        if name == "GUIDE" and self.steam and not self.visible:
            # Xbox + X is ours: catch Steam's keyboard request while the Xbox
            # button is down (and a moment after)
            self.steam.block_modal(10000 if down else 600)
        if down and name == "ARMOURY_HOLD":
            self.last_hold = time.monotonic()
            if self.kb_guard:
                self.kb_guard.disarm()    # this one wants Steam's keyboard
            if self.visible:
                self._switch_to_steam_keyboard()
            else:
                self._open_steam_keyboard()
            return
        if down and name == "ARMOURY":
            self.toggle()
            return
        if down and name == "X" and "GUIDE" in self.buttons:
            # Xbox button + X: open (or close) this keyboard
            self.guide_x_at = time.monotonic()
            self.toggle()
            return
        if name == "A" and not down:
            self.a_repeat = False
        if name == "A" and down and not self.visible:
            self.a_pressed_at = time.monotonic()   # maybe opening a text box
            self.a_down_at = self.a_pressed_at
            # was a Steam menu open just now? (it closes as A goes down)
            self.a_pressed_at_busy = self.a_pressed_at - self.ui_busy_at < 0.6
            self._wake_tick()
        if not (self.visible and down):
            return
        if name == "A":
            self._activate_action(self._row(self.sel[0])[self.sel[1]][1])
            self.a_next = time.monotonic() + A_DELAY
            self.a_repeat = True
        elif name == "B":
            if self.page in (EXTRA, OPTS) or self.page is CANDS:
                self.page = LETTERS          # back out of a sub-page first
                self._render()
            else:
                self.hide()
        elif name == "X":
            self._sound("Typing")
            self._backspace()
            self.bksp_next = time.monotonic() + BKSP_DELAY
        elif name == "Y":
            self._sound("Typing")
            now = time.monotonic()
            if self.y_space_at and now - self.y_space_at < Y_DOUBLE:
                # double tap: turn "word " into "word. "
                self.y_space_at = 0.0
                self.typer.backspace()
                self._type_char(".")
                self._type_char(" ")
            else:
                after_word = bool(self.word)
                self._type_char(" ")
                self.y_space_at = now if after_word else 0.0
        elif name == "MENU":
            self._activate_action("page:opts")     # ••• like a console's Options
        elif name == "L3":
            self._activate_action("page:extra")
        elif name == "R3":
            self._activate_action("page")          # ABC -> @#: -> à
        elif name == "VIEW":
            self.hide()
        elif name == "RB":
            if self.sel[0] == -1:
                self._leave_suggestions()
            elif self.sug_row:
                self.key_sel = self.sel     # remember where you were
                self.sel = (-1, 0)          # the leftmost suggestion
                self._paint_sel()
            else:
                self._special_key("RIGHT")  # no suggestions: cursor right
        elif name == "LB":
            self._special_key("LEFT")       # cursor left, like a console's L1

    def _wake_tick(self):
        if self.tick_id is None:
            self.last_tick = time.monotonic()
            self.tick_id = GLib.timeout_add(16, self._tick)

    def _tick(self):
        try:
            keep = self._tick_body()
        except Exception:
            import traceback
            traceback.print_exc()
            keep = True       # one bad frame must not stop input handling
        if not keep:
            self.tick_id = None
        return bool(keep)

    def _tick_body(self):
        now = time.monotonic()
        dt = min(0.05, now - self.last_tick)
        self.last_tick = now
        if not self.visible:
            # A was just pressed: if a text box is now active, pop up
            if GAMESCOPE and self.a_pressed_at is not None:
                if now - self.a_pressed_at > 0.05:
                    self.a_pressed_at = None
                    # a Steam menu (power menu, Quick Access...) open when A
                    # went down: that A was for the menu, even though the
                    # menu has closed by now
                    if self._text_app_focused() and self._ui_idle() and \
                            self.a_pressed_at_busy is False:
                        self.show()
                return True
            if self.a_pressed_at is not None:
                age = now - self.a_pressed_at
                if age > 0.8:
                    self.a_pressed_at = None
                elif age > 0.2 and self._text_box_active():
                    self.a_pressed_at = None
                    self.show()
            # nothing left to wait for: sleep until show() or an A press
            return self.visible or self.a_pressed_at is not None

        # holding LB: the special keys (Esc, Ctrl, F1...)
        if self.lb_down is not None and now - self.lb_down >= LB_HOLD:
            self.lb_down = None
            self.page = EXTRA
            self.sel = (0, 0)
            self._render()

        # holding X keeps deleting
        # holding A keeps typing the key under the cursor
        if self.a_repeat and "A" in self.buttons and now >= self.a_next \
                and self.sel[0] >= 0:
            action = self._row(self.sel[0])[self.sel[1]][1]
            if action.startswith(A_REPEATS):
                self._activate_action(action)
            self.a_next = now + A_RATE

        if "X" in self.buttons and now >= self.bksp_next:
            self._sound("Typing")
            self._backspace()
            self.bksp_next = now + BKSP_RATE

        # RT: Enter (edge-triggered)
        v = self.axes["RT"]
        if v > 0.6 and not self.trig_latch["RT"]:
            self.trig_latch["RT"] = True
            self._activate_action("enter")
        elif v < 0.3:
            self.trig_latch["RT"] = False

        # LT: capitals the instant it's pressed, for as long as it's held.
        #     A long hold also turns caps lock off; double tap = caps lock on/off
        v = self.axes["LT"]
        if v > 0.3 and not self.trig_latch["LT"]:
            self.trig_latch["LT"] = True
            self.lt_down = now
            self.lt_hold = True
            self._render()
        elif self.trig_latch["LT"] and v > 0.12:
            if self.caps and now - self.lt_down >= LT_HOLD:
                self.caps = False
                self.shift = False
                self.lt_long = True
        elif self.trig_latch["LT"] and v <= 0.12:
            self.trig_latch["LT"] = False
            self.lt_hold = False
            was_long = self.lt_long or now - self.lt_down >= LT_HOLD or self.lt_typed
            self.lt_long = False
            self.lt_typed = False
            if was_long:
                self.shift = False   # held for capitals: done
                self._render()
            else:
                self._sound("Typing")
                self._toggle_shift()     # tap: like a console's L2

        # navigation: d-pad wins over left stick
        hx, hy = self.axes["HX"], self.axes["HY"]
        lx, ly = self.axes["LX"], self.axes["LY"]
        d = None
        if hx or hy:
            d = (int(hx), 0) if hx else (0, int(hy))
        elif max(abs(lx), abs(ly)) > 0.55:
            d = ((1 if lx > 0 else -1), 0) if abs(lx) > abs(ly) else (0, (1 if ly > 0 else -1))
        if d != self.nav_dir:
            self.nav_dir = d
            if d:
                self._navigate(*d)
                self.nav_next = now + REPEAT_DELAY
        elif d and now >= self.nav_next:
            self._navigate(*d)
            self.nav_next = now + REPEAT_RATE

        # right stick moves the window
        rx, ry = self.axes["RX"], self.axes["RY"]
        mag = math.hypot(rx, ry)
        if mag > DEADZONE:
            k = ((mag - DEADZONE) / (1 - DEADZONE)) ** 2 * MOVE_SPEED * dt / mag
            self.pos[0] += rx * k
            self.pos[1] += ry * k
            self._clamp()
            self._place()
        return True

    def _clamp(self):
        if GAMESCOPE:
            a = self.panel.get_allocation()
            w, h = (a.width, a.height) if a.width > 1 else self.size
        else:
            w, h = self.win.get_size() if self.win.get_visible() else self.size
        g = self.geo
        self.pos[0] = max(g.x, min(self.pos[0], g.x + g.width - w))
        self.pos[1] = max(g.y, min(self.pos[1], g.y + g.height - h))


    def _perf_overlay_off(self):
        """Steam's Performance Overlay hides this keyboard in Game Mode (both
        use gamescope's one external-overlay slot), so switch it off while
        the keyboard is open."""
        try:
            if GAMESCOPE and self.steam and self.steam.connected:
                prev = self.steam.perf_overlay_level(0)
                if prev > 0:
                    self.perf_saved = prev
                    print("padkeys: performance overlay off while open (was level %d)" % prev, flush=True)
        except Exception as e:
            print("padkeys: perf overlay off failed:", e, flush=True)

    def _perf_overlay_restore(self):
        try:
            if self.perf_saved and self.steam:
                lvl, self.perf_saved = self.perf_saved, 0
                self.steam.perf_overlay_level(lvl)
                print("padkeys: performance overlay back to level %d" % lvl, flush=True)
        except Exception as e:
            print("padkeys: perf overlay restore failed:", e, flush=True)

    def _quit(self, *_):
        self._perf_overlay_restore()
        try:
            if self.steam:
                self.steam.close()    # give Steam its own keyboard back
            if self.kb_guard:
                self.kb_guard.stop()  # never leave Steam's keyboard invisible
            if self.front:
                self.front.stop()     # unload the KWin script
        except Exception:
            pass
        try:
            self._helper_cmd("intercept 0")
            self.pred.save()
            self._save_state()
            if self.helper:
                self.helper.stdin.close()
                self.helper.wait(timeout=3)
        except Exception:
            pass
        try:
            os.unlink(PID_FILE)
        except OSError:
            pass
        Gtk.main_quit()
        return False


def already_running():
    try:
        pid = int(open(PID_FILE).read())
        if pid == os.getpid():
            return None   # stale file from last boot that reused our PID
        os.kill(pid, 0)
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            if b"padkeys.py" in f.read():
                return pid
    except (OSError, ValueError):
        pass
    return None


def main():
    os.makedirs(DATA, exist_ok=True)
    pid = already_running()
    if pid:
        # Launching again just opens/closes the running keyboard
        if "--background" not in sys.argv:
            os.kill(pid, signal.SIGUSR1)
        return
    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()))
    kb = Keyboard()
    if "--background" not in sys.argv:
        kb.show()
    Gtk.main()


if __name__ == "__main__":
    main()
