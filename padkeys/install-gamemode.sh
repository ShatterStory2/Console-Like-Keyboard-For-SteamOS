#!/bin/bash
# Makes Awesome Keyboard start automatically in Game Mode (as an overlay on top of games).
# Undo with:  bash ~/padkeys/install-gamemode.sh --remove
set -e
UNIT=~/.config/systemd/user/padkeys-gamescope.service

if [ "$1" = "--remove" ]; then
    systemctl --user disable padkeys-gamescope.service 2>/dev/null || true
    rm -f "$UNIT" ~/padkeys/start-gamemode.sh
    systemctl --user daemon-reload
    echo "REMOVED - Awesome Keyboard will no longer start in Game Mode"
    exit 0
fi

mkdir -p ~/.config/systemd/user

# Bazzite / ChimeraOS: Game Mode is gamescope-session-plus@<client>.service and
# no gamescope-environment file is written, so take the display from Steam.
if [ -f /usr/lib/systemd/user/gamescope-session-plus@.service ]; then
    START=~/padkeys/start-gamemode.sh
    cat > "$START" <<'EOF'
#!/bin/bash
# Waits for Game Mode's Steam, copies its gamescope display, starts the keyboard.
for _ in $(seq 120); do
    for pid in $(pgrep -u "$UID" -x steam); do
        env=$(tr '\0' '\n' < /proc/$pid/environ 2>/dev/null) || continue
        gw=$(sed -n 's/^GAMESCOPE_WAYLAND_DISPLAY=//p' <<<"$env")
        dp=$(sed -n 's/^DISPLAY=//p' <<<"$env")
        if [ -n "$gw" ] && [ -n "$dp" ]; then
            export DISPLAY="$dp" GAMESCOPE_WAYLAND_DISPLAY="$gw"
            xa=$(sed -n 's/^XAUTHORITY=//p' <<<"$env"); [ -n "$xa" ] && export XAUTHORITY="$xa"
            exec /usr/bin/python3 "$HOME/padkeys/padkeys.py" --gamescope --background
        fi
    done
    sleep 1
done
echo "Game Mode Steam not found" >&2
exit 1
EOF
    chmod +x "$START"
    SESSIONS=$(ls /usr/share/wayland-sessions/ 2>/dev/null \
        | sed -n 's/^gamescope-session-\(.*\)\.desktop$/gamescope-session-plus@\1.service/p' | tr '\n' ' ')
    [ -n "$SESSIONS" ] || SESSIONS="gamescope-session-plus@steam.service"
    systemctl --user disable padkeys-gamescope.service 2>/dev/null || true
    cat > "$UNIT" <<EOF
[Unit]
Description=Awesome Keyboard controller keyboard (Game Mode overlay)
After=$SESSIONS
PartOf=$SESSIONS

[Service]
Type=exec
ExecStart=%h/padkeys/start-gamemode.sh
Restart=on-failure
RestartSec=3

[Install]
WantedBy=$SESSIONS
EOF
    systemctl --user daemon-reload
    systemctl --user enable padkeys-gamescope.service
    echo "DONE - Awesome Keyboard will start in Game Mode (gamescope-session-plus)"
    exit 0
fi

cat > "$UNIT" <<'EOF'
[Unit]
Description=Awesome Keyboard controller keyboard (Game Mode overlay)
After=gamescope-session.service
BindsTo=gamescope-session.service

[Service]
Type=exec
ExecStart=/usr/bin/python3 %h/padkeys/padkeys.py --gamescope --background
Restart=on-failure
RestartSec=3
EnvironmentFile=%t/gamescope-environment

[Install]
WantedBy=gamescope-session.target
EOF
systemctl --user daemon-reload
systemctl --user enable padkeys-gamescope.service
echo "DONE - Awesome Keyboard will start in Game Mode"
