#!/bin/bash
# Makes Awesome Keyboard start automatically in Game Mode (as an overlay on top of games).
# Undo with:  bash ~/padkeys/install-gamemode.sh --remove
set -e
UNIT=~/.config/systemd/user/padkeys-gamescope.service

if [ "$1" = "--remove" ]; then
    systemctl --user disable padkeys-gamescope.service 2>/dev/null || true
    rm -f "$UNIT"
    systemctl --user daemon-reload
    echo "REMOVED - Awesome Keyboard will no longer start in Game Mode"
    exit 0
fi

mkdir -p ~/.config/systemd/user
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
