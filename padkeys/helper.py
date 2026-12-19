#!/usr/bin/env python3
"""padkeys root helper.

Reads the Ally X controller hardware directly (hidraw), which keeps working
while InputPlumber has the controller locked, and prints events as JSON lines.

Commands on stdin:
    intercept 1   lock the controller so Steam and games ignore it
    intercept 0   unlock it
    steamkb       press Steam + X (opens Steam's on-screen keyboard)
When stdin closes (the keyboard app exits or crashes) the controller is always
unlocked before this helper exits.
"""
import glob
import json
import os
import select
import signal
import subprocess
import sys
import time

IP_BUS = "org.shadowblip.InputPlumber"
IP_MGR = "/org/shadowblip/InputPlumber"
IP_IFACE = "org.shadowblip.Input.CompositeDevice"
ASUS_HID_ID = "00000B05:00001B4C"

# Byte 13 of the 0x0B gamepad report
BTN13 = {0x01: "A", 0x02: "B", 0x04: "X", 0x08: "Y",
         0x10: "LB", 0x20: "RB", 0x40: "VIEW", 0x80: "MENU"}
BTN14 = {0x01: "L3", 0x02: "R3", 0x04: "GUIDE"}   # GUIDE = Xbox button
# D-pad hat in the low nibble of byte 15: 1 = up, clockwise to 8 = up-left
HAT = {0: (0, 0), 1: (0, -1), 2: (1, -1), 3: (1, 0), 4: (1, 1),
       5: (0, 1), 6: (-1, 1), 7: (-1, 0), 8: (-1, -1)}
F21_USAGE = 0x70      # sent by holding the Armoury Crate button
ARMOURY_SHORT = 0xA6  # vendor code for a quick press


def out(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def asus_hidraws():
    paths = []
    for h in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            with open(h + "/device/uevent") as f:
                if ASUS_HID_ID in f.read():
                    paths.append("/dev/" + os.path.basename(h))
        except OSError:
            pass
    return paths


def composite_devices():
    try:
        r = subprocess.run(["busctl", "--system", "--list", "tree", IP_BUS],
                           capture_output=True, text=True, timeout=5)
    except Exception:
        return []
    return [l.strip() for l in r.stdout.splitlines()
            if l.strip().startswith(IP_MGR + "/CompositeDevice")]


def set_intercept(on):
    for dev in composite_devices():
        subprocess.run(["busctl", "--system", "set-property", IP_BUS, dev,
                        IP_IFACE, "InterceptMode", "u", "2" if on else "0"],
                       capture_output=True, timeout=5)


def release_guide_to_steam():
    """OpenGamepadUI (Bazzite's ogui-steam session) puts the controller in
    "pass" intercept mode: holding the Xbox button then sends everything to
    OpenGamepadUI and Steam only gets a quick tap afterwards, so Steam's
    Xbox-button chords (right stick = mouse...) never work. While this
    keyboard is closed, switch that back off, like SteamOS."""
    for dev in composite_devices():
        if ip_prop(dev, "InterceptMode") == "1":
            subprocess.run(["busctl", "--system", "set-property", IP_BUS, dev,
                            IP_IFACE, "InterceptMode", "u", "0"],
                           capture_output=True, timeout=5)


def steam_keyboard_chord():
    """Press Steam + X on the virtual controller Steam reads."""
    for dev in composite_devices():
        subprocess.run(["busctl", "--system", "call", IP_BUS, dev, IP_IFACE,
                        "SendButtonChord", "as", "2",
                        "Gamepad:Button:Guide", "Gamepad:Button:North"],
                       capture_output=True, timeout=5)


PADKEYS_PROFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "inputplumber-profile.yaml")
NOA_PROFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "inputplumber-profile-noa.yaml")
DEFAULT_PROFILE = "/usr/share/inputplumber/profiles/default.yaml"
original_profile = DEFAULT_PROFILE


def ip_prop(dev, name):
    r = subprocess.run(["busctl", "--system", "get-property", IP_BUS, dev, IP_IFACE, name],
                       capture_output=True, text=True, timeout=5)
    # output looks like: s "/path/to/profile.yaml" (or: u 1)
    return r.stdout.strip().partition(" ")[2].strip('"')


OUR_PROFILE_NAMES = ("Awesome Keyboard", "Awesome Keyboard (A held back)")
wanted_profile = PADKEYS_PROFILE


def load_profile(path):
    global wanted_profile
    if path in (PADKEYS_PROFILE, NOA_PROFILE):
        wanted_profile = path
    for dev in composite_devices():
        subprocess.run(["busctl", "--system", "call", IP_BUS, dev, IP_IFACE,
                        "LoadProfilePath", "s", path], capture_output=True, timeout=5)


def use_padkeys_profile():
    """Armoury Crate tap -> Awesome Keyboard only; hold -> Steam keyboard."""
    global original_profile
    devs = composite_devices()
    if devs:
        cur = ip_prop(devs[0], "ProfilePath")
        if cur and cur not in (PADKEYS_PROFILE, NOA_PROFILE):
            original_profile = cur
    load_profile(PADKEYS_PROFILE)


def reassert_profile():
    """OpenGamepadUI loads its own profile whenever the focused window changes,
    which silently drops ours (Xbox + X etc. stop working until a restart).
    Put ours back, remembering theirs to restore on exit."""
    global original_profile
    devs = composite_devices()
    if not devs:
        return
    name = ip_prop(devs[0], "ProfileName")
    if name and name not in OUR_PROFILE_NAMES:
        cur = ip_prop(devs[0], "ProfilePath")
        if cur and cur not in (PADKEYS_PROFILE, NOA_PROFILE):
            original_profile = cur
        load_profile(wanted_profile)


def restore_and_exit(*_):
    set_intercept(False)
    load_profile(original_profile)
    os._exit(0)


def u16(d, i):
    return d[i] | d[i + 1] << 8


def main():
    for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(s, restore_and_exit)
    set_intercept(False)
    use_padkeys_profile()

    fds = []
    for p in asus_hidraws():
        try:
            fds.append(os.open(p, os.O_RDONLY | os.O_NONBLOCK))
        except OSError:
            pass
    if not fds:
        out({"t": "error", "msg": "Ally X controller not found"})
        restore_and_exit()
    out({"t": "ready"})

    stdin = sys.stdin.fileno()
    held = set()
    # Lock the controller only once no buttons are held: a button still down
    # at that moment (e.g. the Xbox button from Xbox + X) never shows its
    # release to Steam, which then thinks it is stuck down (in Desktop Mode
    # that turns off the stick/trackpad mouse until it is pressed again).
    intercept_pending = False
    intercepting = False
    last_axes = {}
    hat = (0, 0)
    last_check = time.monotonic()
    try:
        while True:
            r, _, _ = select.select(fds + [stdin], [], [], 1.0)
            if time.monotonic() - last_check >= 1.0:
                last_check = time.monotonic()
                try:
                    reassert_profile()
                    if not intercepting and not intercept_pending:
                        release_guide_to_steam()
                except Exception:
                    pass
            if stdin in r:
                data = os.read(stdin, 4096)
                if not data:
                    break  # the keyboard app went away
                for cmd in data.decode(errors="ignore").splitlines():
                    if cmd.strip() == "intercept 1":
                        intercepting = True
                        if held:
                            intercept_pending = True
                        else:
                            set_intercept(True)
                    elif cmd.strip() == "intercept 0":
                        intercepting = False
                        intercept_pending = False
                        set_intercept(False)
                    elif cmd.strip() == "noa 1":
                        load_profile(NOA_PROFILE)
                    elif cmd.strip() == "noa 0":
                        load_profile(PADKEYS_PROFILE)
                    elif cmd.strip() == "steamkb":
                        intercepting = False
                        intercept_pending = False
                        set_intercept(False)
                        steam_keyboard_chord()
            for fd in r:
                if fd == stdin:
                    continue
                try:
                    d = os.read(fd, 128)
                except OSError:
                    continue
                if len(d) == 16 and d[0] == 0x0B:
                    now = set()
                    for m, n in BTN13.items():
                        if d[13] & m:
                            now.add(n)
                    for m, n in BTN14.items():
                        if d[14] & m:
                            now.add(n)
                    for n in now - held:
                        out({"t": "b", "n": n, "v": 1})
                    for n in held - now:
                        out({"t": "b", "n": n, "v": 0})
                    held = now
                    if intercept_pending and not held:
                        intercept_pending = False
                        set_intercept(True)
                    axes = {
                        "LX": u16(d, 1) / 32767.5 - 1, "LY": u16(d, 3) / 32767.5 - 1,
                        "RX": u16(d, 5) / 32767.5 - 1, "RY": u16(d, 7) / 32767.5 - 1,
                        "LT": min(1.0, u16(d, 9) / 1023), "RT": min(1.0, u16(d, 11) / 1023),
                    }
                    for k, v in axes.items():
                        v = round(v, 2)
                        if last_axes.get(k) != v:
                            last_axes[k] = v
                            out({"t": "a", "n": k, "v": v})
                    h = HAT.get(d[15] & 0x0F, (0, 0))
                    if h != hat:
                        hat = h
                        out({"t": "a", "n": "HX", "v": h[0]})
                        out({"t": "a", "n": "HY", "v": h[1]})
                elif len(d) >= 4 and d[0] == 0x01 and F21_USAGE in d[1:]:
                    out({"t": "b", "n": "ARMOURY_HOLD", "v": 1})
                    out({"t": "b", "n": "ARMOURY_HOLD", "v": 0})
                elif len(d) >= 2 and d[0] == 0x5A and d[1] == ARMOURY_SHORT:
                    out({"t": "b", "n": "ARMOURY", "v": 1})
                    out({"t": "b", "n": "ARMOURY", "v": 0})
    except (OSError, BrokenPipeError):
        pass
    finally:
        restore_and_exit()


if __name__ == "__main__":
    main()
