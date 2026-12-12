# Console Like Keyboard For SteamOS

**Awesome Keyboard**: a console-style on-screen keyboard you drive with the controller, with word suggestions, for the ASUS ROG Xbox Ally X running SteamOS.

## Install

**You need:** an ASUS ROG Xbox Ally X running SteamOS, an internet connection (the installer downloads a word list), and a password for your user. If you have never set one, open Konsole and run `passwd` first.

1. **Switch to Desktop Mode.** Press the Steam button, go to **Power**, then **Switch to Desktop**.
2. **Download it.** Go to the [latest release](https://github.com/ShatterStory2/Console-Like-Keyboard-For-SteamOS/releases/latest) and download `Console-Like-Keyboard-For-SteamOS.zip` under **Assets**.
3. **Unzip it.** Open your **Downloads** folder in Dolphin (the file manager), right-click `Console-Like-Keyboard-For-SteamOS.zip` and choose **Extract → Extract archive here**.
4. **Open a terminal in that folder.** Open the new `Console-Like-Keyboard-For-SteamOS` folder, right-click an empty spot and choose **Open Terminal Here** (or press **Shift+F4**).
5. **Run the installer:**
   ```bash
   bash install.sh
   ```
   It asks for your password once, so it can install the small helper that reads the controller. It finishes with `DONE`.
6. **Restart the Ally.** Awesome Keyboard then starts by itself in both Desktop Mode and Game Mode.
7. **Try it:** tap the **Armoury Crate** button to open or close the keyboard.

Prefer git? This does the same thing as steps 2 to 5:
```bash
git clone https://github.com/ShatterStory2/Console-Like-Keyboard-For-SteamOS.git
cd Console-Like-Keyboard-For-SteamOS
bash install.sh
```

### Update

Download the zip from the [latest release](https://github.com/ShatterStory2/Console-Like-Keyboard-For-SteamOS/releases/latest) (or `git pull`), then run `bash install.sh` again from the new folder and restart. The words it has learned are kept.

### Uninstall

From the same folder, run:
```bash
bash install.sh --remove
```
Then restart. Your learned words stay in `~/.local/share/padkeys`. Delete that folder too if you don't want to keep them.

### If something goes wrong

- **`sudo: a password is required` or the password is refused:** set one with `passwd`, then run `bash install.sh` again.
- **It warns that this is not an Ally X:** the controller buttons will most likely not work on other handhelds.
- **Nothing happens when you tap Armoury Crate:** restart the Ally once more. In Desktop Mode, the log is at `~/.local/share/padkeys/desktop.log`.
- **Moving the keyboard is choppy in a game:** give the game a frame limit (Quick Access > Performance, Framerate Limit 80 or lower, "Disable Frame Limit" off). See Known issues below.
- **Your Performance Overlay stats vanish while you type:** that's on purpose. Game Mode can show only one of them at a time, so the keyboard turns the overlay off while it's open and puts it back when it closes.
- **SteamOS updates:** they leave your home folder alone, but if the keyboard stops opening after an update, run `bash install.sh` again.

## Full guide

```
WHAT IT DOES
A full on-screen keyboard you drive with the controller, with a bar of word
suggestions that learns the words you use. Works in Desktop Mode and in Game
Mode (on top of games and in Steam's own search and text boxes).
Key presses and moves make the same sounds as Steam's keyboard, in both
modes. In Game Mode they follow Steam's interface sound setting.

OPENING IT
- Tap Armoury Crate: open or close Awesome Keyboard (anywhere, any game).
- Hold the Xbox button and press X: open or close Awesome Keyboard
  (anywhere, any game).
- Hold Armoury Crate: Steam's own keyboard instead. Holding it while Awesome
  Keyboard is open closes it and brings up Steam's keyboard (both modes).
- Opening Awesome Keyboard while Steam's keyboard is up closes Steam's.
- A on a text box opens it by itself in Desktop Mode, in Steam's text boxes
  in Game Mode, in Konsole/Kate/KWrite, and in games that ask Steam for a
  keyboard (for example Elder Scrolls Online's chat). In those games Steam's
  big "Please enter text" box is hidden and what you type shows at the top
  of the keyboard instead.
- Games that never ask Steam for a keyboard: select the text box, then tap
  Armoury Crate.
- Wherever A opens the keyboard (a selected text box in Desktop Mode, or
  Konsole/Kate/KWrite in Game Mode), that A press opens the keyboard and does
  nothing else: Steam would otherwise also send Enter to the app. Use RT on
  the keyboard for Enter there.

LAYOUT
Console-style: 1-0 and @ on top, then qwertyuiop#, asdfghjkl'/, zxcvbnm-_?!
Comma and full stop are on the @#: page (or double tap Y). Two rows of grey
keys sit at the bottom of every page; the small label in each key's corner
is the controller button that does the same thing.
Pages: ABC (letters) -> @#: (symbols) -> à (accents; these only type in
Steam's text boxes), plus Ctrl... (special keys) and ••• (options).

CONTROLS (while it is open)
D-pad / left stick   move between keys
A                    press key (hold to repeat it)
B or View            close (on Ctrl... / ••• / more suggestions: back to letters)
X                    backspace (hold to keep deleting)
Y                    space (double tap after a word = ". ")
LT                   tap: one capital -> caps lock -> off. Hold: capitals
                     while held
RT                   Send / Enter (in Steam's and games' text boxes it also
                     sends and closes the keyboard)
LB                   move the text cursor left
RB                   jump to the leftmost word suggestion. A picks it and takes
                     you back to the keys; D-pad for the others, RB or B to
                     go back without picking. With no suggestions: cursor right
L3 (press left stick)   Ctrl... page: Esc, Tab, Ins, Del, Home, End, PgUp,
                     PgDn, F1-F12, arrows, Ctrl, Alt, Super
R3 (press right stick)  next page: ABC -> @#: -> à
Menu                 ••• options: Select all, Copy, Cut, Paste, Undo, Home,
                     End, Del, Esc, Tab
↵ key                new line without sending (Shift+Enter)
▾ (end of the suggestion bar)  up to 16 suggestions
Right stick          move the keyboard around the screen
While it is open the game does not receive your button presses.

WORD SUGGESTIONS
- The bar stays empty until you start typing, then suggests words and learns
  the ones you use.
- Words you have typed before come first, ahead of dictionary words, so
  your own words (names, slang, game terms) show up right away. A word that
  is not in the dictionary and was typed only once (maybe a typo) still
  shows, but after your other words.
- Your learned words stay on your device, in ~/.local/share/padkeys. Every
  new install starts with an empty list.
- It remembers the messages you send (with RT/Enter), like a console. When
  the last few words you type match something you sent before (even in the
  middle of a different sentence), the word that came next shows in green on
  the left (up to 3 of them; the longest, newest match first): RB, then A,
  word after word.
- Apostrophes come for free: type "youll" or "dont" and you'll / don't are
  suggested.

SHORTCUTS (Ctrl+T and so on)
Press L3, press A on Ctrl (it lights up), press B to go back to the letters,
then press A on T. Hold LT while pressing the letter to add Shift
(Ctrl+Shift+T). Tap Ctrl again to cancel it. Copy and paste are quicker from
the ••• page (Menu).

KNOWN ISSUES
- Moving the keyboard with the right stick is choppy over a game that runs
  with no frame limit: the game takes the whole GPU and the keyboard only gets
  a few frames a second. Fix: in Quick Access > Performance, turn off
  "Disable Frame Limit" and set a Framerate Limit. On the Ally X, 80 or lower
  kept it smooth in Elder Scrolls Online; 85 and up was choppy again.
- Steam's Performance Overlay (the FPS counter) and the keyboard can't share
  the screen in Game Mode, so the keyboard turns the overlay off while it's
  open and restores your level when it closes.
- If a Steam update stops the "Please enter text" box from being hidden,
  hold Armoury Crate to use Steam's keyboard instead.

WHAT THE INSTALLER CHANGES
- ~/padkeys                      the program
- ~/.local/share/padkeys         word list (downloaded from the FrequencyWords
                                 project on GitHub) and the words it learns
- /var/lib/padkeys + /etc/sudoers.d/zzzzzzzzzzzz-padkeys
                                 a root-owned helper that reads the controller,
                                 and a rule letting only that helper run as root
                                 without a password
- ~/.steam/steam/.cef-enable-remote-debugging
                                 lets Awesome Keyboard replace Steam's keyboard in Game Mode
                                 (Decky Loader turns on the same thing)
- Desktop autostart entry and a Game Mode user service

Only tested on one ROG Xbox Ally X. Other handhelds have different
controller hardware and will not work without changes.
```
