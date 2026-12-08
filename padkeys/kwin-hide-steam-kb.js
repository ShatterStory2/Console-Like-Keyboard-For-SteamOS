// Awesome Keyboard (Desktop Mode): loaded only for a moment around Xbox + X,
// which Steam also uses to open its own keyboard. Makes that window invisible
// from its first frame; Awesome Keyboard then closes it through Steam.
function hide(w) {
    if (w && w.resourceClass == "steam" && w.caption == "Steam Input On-screen Keyboard") {
        w.opacity = 0;
        w.skipTaskbar = true;
        w.skipSwitcher = true;
    }
}
workspace.windowAdded.connect(hide);
