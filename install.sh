#!/bin/bash
# Awesome Keyboard installer - controller keyboard with word suggestions for the
# ASUS ROG Xbox Ally X on SteamOS. Run from this folder in Konsole:
#     bash install.sh            install (or update)
#     bash install.sh --remove   uninstall
set -e
SRC="$(cd "$(dirname "$0")" && pwd)"
SUDOERS=/etc/sudoers.d/zzzzzzzzzzzz-padkeys   # must sort last: sudo's last matching rule wins
say() { printf '\n== %s\n' "$*"; }

if [ "$1" = "--remove" ]; then
    pkill -x -f "/usr/bin/python3 $HOME/padkeys/padkeys.py.*" 2>/dev/null || true
    bash ~/padkeys/install-gamemode.sh --remove 2>/dev/null || true
    rm -f ~/.config/autostart/padkeys.desktop
    sudo rm -rf /var/lib/padkeys "$SUDOERS"
    rm -rf ~/padkeys
    echo "REMOVED (your learned words stay in ~/.local/share/padkeys; delete that folder too if you like)"
    exit 0
fi

board=$(cat /sys/class/dmi/id/board_name 2>/dev/null || true)
case "$board" in
    RC73XA|RC73YA) ;;
    *) echo "WARNING: Awesome Keyboard was made for the ROG Xbox Ally X (this device: '$board')."
       echo "The controller buttons will probably not work here."
       read -r -p "Install anyway? [y/N] " a; [ "$a" = y ] || exit 1 ;;
esac

say "1/6 Program files -> ~/padkeys"
mkdir -p ~/padkeys
cp "$SRC"/padkeys/*.py "$SRC"/padkeys/inputplumber-profile*.yaml "$SRC"/padkeys/install-gamemode.sh ~/padkeys/
# zips sent by email ship it as .js.txt because Gmail blocks archives containing .js files
for f in "$SRC"/padkeys/kwin-hide-steam-kb.js "$SRC"/padkeys/kwin-hide-steam-kb.js.txt; do
    [ -f "$f" ] && cp "$f" ~/padkeys/kwin-hide-steam-kb.js
done
chmod +x ~/padkeys/install-gamemode.sh

say "2/6 Controller access (asks for your password once)"
echo "If you never set a password, cancel with Ctrl+C, run 'passwd', then run this again."
sudo install -d -m 755 -o root -g root /var/lib/padkeys
sudo install -m 644 -o root -g root "$SRC/padkeys/helper.py" "$SRC"/padkeys/inputplumber-profile*.yaml /var/lib/padkeys/
# allows exactly one command without a password: the root-owned helper above
echo "$USER ALL=(root) NOPASSWD: /usr/bin/python3 -I /var/lib/padkeys/helper.py" \
    | sudo tee "$SUDOERS" >/dev/null
sudo chmod 440 "$SUDOERS"
sudo visudo -cf "$SUDOERS" >/dev/null

say "3/6 Word list -> ~/.local/share/padkeys"
D=~/.local/share/padkeys
mkdir -p "$D"
if [ ! -s "$D/words.txt" ]; then
    # 30,000 most common English words (FrequencyWords by Hermit Dave, OpenSubtitles 2018)
    curl -fsSL https://raw.githubusercontent.com/hermitdave/FrequencyWords/master/content/2018/en/en_50k.txt \
        | head -n 30000 > "$D/words.txt"
fi
echo "$(wc -l < "$D/words.txt") words"

say "4/6 Let Awesome Keyboard open from Steam's own text boxes in Game Mode"
# Turns on Steam's local UI debugging port (127.0.0.1:8080). Decky Loader does the same.
mkdir -p ~/.steam/steam
touch ~/.steam/steam/.cef-enable-remote-debugging

say "5/6 Start in Desktop Mode"
mkdir -p ~/.config/autostart
cat > ~/.config/autostart/padkeys.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Awesome Keyboard
Comment=Controller keyboard with word suggestions (tap Armoury Crate to open)
Exec=sh -c "exec /usr/bin/python3 $HOME/padkeys/padkeys.py --background >> $HOME/.local/share/padkeys/desktop.log 2>&1"
OnlyShowIn=KDE;
X-KDE-autostart-phase=2
NoDisplay=true
Terminal=false
EOF

say "6/6 Start in Game Mode"
bash ~/padkeys/install-gamemode.sh

say "DONE - restart the Ally, then tap the Armoury Crate button to open Awesome Keyboard"
