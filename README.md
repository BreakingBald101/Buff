# Buff

**A Linux driver for the SCUF Envision Pro V2 wireless controller.** It buffs out the scuffs.

On Linux, the Envision Pro V2's wireless receiver half-works. The kernel reads the
controller's message using its built-in description, and that description:

- numbers the buttons in an order games don't expect, so X, Y and the bumpers land on the wrong buttons;
- puts the right stick where games look for the triggers, and the triggers where they look for the right stick;
- leaves out the four back paddles and the two side buttons entirely.

So depending on the game you get wrong buttons, a dead right stick, two controllers,
or no paddles. Steam papers over some of it, but only in games it manages.

Buff reads the receiver's raw message itself and gives every game **one standard
Xbox 360 pad**, with every button in the right place. Then it lets you put the
paddles, side buttons and G-keys to use, tune the sticks and triggers, and it makes
the **rumble motors work** in games.

![The Test tab: a live picture of the controller](docs/test.png)

## What works

- Wireless through the USB receiver (`1b1c:3a08` / `3a09`), and wired over a USB cable (`1b1c:3a05`).
- Sticks, triggers (full 10-bit), d-pad and every face, shoulder and menu button, laid out as an Xbox 360 pad.
- Back paddles P1-P4, side buttons S1 and S2, G1-G5 and the Player button, each assignable to any
  pad button **or any keyboard key** (quick-save, map, push-to-talk...). Each can also do
  something else when **held**: tap to reload, hold to switch weapons.
- **Starter setups** for a kind of game (shooter, racing, action / Souls-like, platformer,
  keyboard and mouse), offered when you make a game profile. Plus one-click presets for
  the sticks (precise aiming, fast turning, competitive, worn stick), triggers (normal,
  short pull, hair trigger), rumble (subtle, normal, strong) and the back paddles (face
  buttons, stick clicks). Each one just fills in the settings, so you can see and change
  everything it did.
- **Per-game profiles** for any game: Steam games, and games from Heroic, Lutris or an
  emulator (start the game, then pick it under "Running now"). Buff spots the game you
  start and switches to its settings, and back when you quit.
- **Main buttons can be changed too**, with one-click layouts (Nintendo-style A/B and
  X/Y, swapped bumpers) and an option to swap the sticks.
- **Shift**: hold a chosen button (a paddle works well) for a second layout, so every
  button can do two things.
- **Sniper mode**: hold a button to slow the aiming stick down for precise shots.
- Stick dead zone, outer edge, response curve, separate left/right and up/down speed,
  and an **anti-dead zone** that skips the game's own dead zone so the slightest aim
  registers. Sliders and aim presets affect both sticks by default. Turn off **Link both sticks**
  to start with matching values and tune each independently. In the quick menu, use
  **Adjust** to choose a stick. Linking again uses the left stick settings for both.
  Trigger start and end points are adjustable too.
- **Keyboard and mouse mode** for games without controller support: the left stick
  presses W A S D, the right stick looks around with the mouse, the triggers click, and
  one click sets the buttons to common game keys.
- **Lights**: a colour and brightness for the G-key strip, or off, per game if you like.
  To save battery they can dim when idle and when the battery is low.
- **Battery** in the app's top bar, the tray and the Quick Menu Overlay: charging, full, draining
  (with time left) and charging problems, with a warning at 15% and 5%, a reminder to charge
  when a game closes on a low battery, and a note when it's fully charged.
- **Wireless signal bars** (from how quickly the controller answers, since it doesn't report
  its signal), a pop-up if it turns weak mid-game, and a tip if the connection keeps dropping.
- **Sleep timer**: choose when the controller switches itself off (1 minute to 1 hour, or
  never), instead of its fixed 10 minutes.
- **Toggle buttons**: press once to hold, again to let go (sprint, aim...).
- **Hair triggers**, **turbo** (chosen buttons repeat while held) and three **macros**
  (a series of presses, built step by step or recorded from the controller) for any
  extra button.
- **Shortcuts:** hold the Player button and press G1 to follow the running game's
  profile, G2 / G3 for the previous / next profile, G4 for **desktop mode** (the left
  stick moves the mouse, A clicks, the d-pad is the arrow keys; also in the Quick Menu
  Overlay, the tray menu and the app). Desktop mode stays on
  through a driver restart. Settings picked by hand during a game go back to following
  the game when it closes.
- **Headset and mic** (Settings → Headset and mic): headset volume, mic level and a live mic
  test. Playback goes up to 150% in the app, Quick Menu and Buff volume shortcuts.
  Above 100% uses software gain and may distort. Mute the mic from any button (a short buzz and a notification say which), or hold
  Player and press d-pad up/down for volume and d-pad left for the mic. Tap a Buff volume
  button for 1% or hold for continuous adjustment after 0.4 seconds. Hear your own
  voice (sidetone, from the controller or, for quiet mics, through Buff); a voice changer and a soundboard; push to talk; use the headset and its mic as the computer's default while the
  controller is on (and switch back to your speakers when the headset is unplugged); and full headset volume (Linux's 100% otherwise reaches about half).
- **Soundboard** in Settings → Sound includes 12 original clips. Click a tile for a
  local preview, choose a controller button and Tap or Hold, then Assign and Save.
  Replace changes only the selected action. On supported extra buttons, a short tap
  fires on release and a hold fires once after a quarter second. Shift and overlay
  buttons may already be in use. Clear sound restores the normal button action.
  You can also import your own clips. To share button sounds with a game or call,
  choose Buff clean mic as its input with a supported controller mic connected.
  Without the mic mixer, sounds play locally. Playback requires pw-play.
- **Mic sensitivity** in Settings → Headset and mic or Quick Menu → Sound adjusts the
  noise filter's speech detection. Start at 50%. Raise it if soft words get cut off or
  lower it if background sounds come through. Use Mic level for loudness. Select
  **Buff clean mic** in games or chat and **Monitor through → Buff effects** in the
  Quick Menu to hear the changed voice yourself.
- **Button History Overlay** (for practising combos: choose how many rows, how long they stay, where it sits or drag it, size, see-through, timing and the right stick, with a live preview), **the light as a signal** (mic muted, push to talk, recording)
- **Quick Menu Overlay** (Settings → Overlay → Quick Menu Overlay): Automatic opens with
  one tap of **G1**. Tap again to close. Button History has no button until you choose
  one (a paddle or a G key works well). Each overlay can use a tap,
  a half-second hold (short taps reach the game), or No button. A selected shortcut
  missing on a controller falls back to G1.
  The Quick Menu includes the settings in use, volume, mic,
  starter setups, and sections for sound, sticks and triggers (presets, sliders and
  sniper speed), and buttons, rumble and light. It can also make a profile for the game
  you're in. Arrange its rows in your own order, hide the ones you don't use, and choose
  where it sits (any corner, the middle of any side, the centre, or drag it to your own
  spot), its size, highlight colour, how see-through it is and when it closes. The menu
  shows on screen while you change how it looks, so you can see the result. The d-pad moves, A opens or uses, B goes back and
  closes; the game doesn't see the controller meanwhile, and the controller's light
  turns amber. On KDE, Sway and Hyprland it's a true overlay (layer shell) on the
  monitor you're playing on.
- **News over the game**: low battery, the settings switching with a game, and the
  controller connecting show briefly at the bottom of the screen, with a small battery
  mark in the corner at 15% or less. Volume and mic changes flash a small bar.
- **Per-game volume**: a profile can keep its own headset volume and mic level.
- **Finding your way**: settings are grouped with a search box, each setting explains
  itself in a (?) pop-up, a dot marks pages changed from the defaults (with Reset this
  page), and a welcome guide walks new users through the basics.
- **Back up and restore** (Tools): all settings, profiles, controller choices, macros, sounds and learned layouts in
  one file.
- **Restart and quit** from the app or the tray icon, for when something is stuck. Only
  one copy of each part of Buff runs; opening the app again brings its window forward.
- **Headset sound** (Settings → Equalizer and effects): a 10-band equalizer (31 Hz to 16 kHz) with
  presets (Flat, Bass boost, Footsteps, Voice and chat, Music, Movies, Treble boost) that
  changes live and is kept per game profile; **virtual surround**, which places a game's
  7.1 speakers around your head in the headphones; and **night mode**, which evens out
  loud and quiet sounds. All of it runs in PipeWire's own filter-chain. Night mode needs
  the swh LADSPA plugins (`ladspa-swh-plugins` on Fedora, `swh-plugins` on Arch).
- **Mic noise filter** (Settings → Headset and mic): takes fans, keyboards and hum off your
  voice with RNNoise, as a "Buff clean mic". Needs `ladspa-noise-suppression-for-voice`
  (Fedora) or `noise-suppression-for-voice` (Arch).
- **Find my controller** (Tools): it buzzes at full strength and flashes for 10 seconds.
- **Up to four controllers**, each with its own receiver or cable: each gets its own
  virtual Xbox pad (player 1-4, in the order they switch on) and its own rumble. The
  light strip can show the player number. A cable plugged in while the controller's
  switch is on wireless only charges it (it shows up as 1b1c:3a06, with no gamepad), so
  it stays one player.
- **Switch controllers mid-game** from the replacement controller’s Quick Menu.
  Highlight **Player slot**, choose P1–P4 with left/right, then confirm with A.
  An occupied slot swaps the controllers. An empty slot
  moves just yours. You can also select a controller in **Test → Assign player**.
  Swapping keeps both virtual pads connected. Games that only detect pads at launch
  may ignore a newly created slot. Player numbers in Buff can differ from a game's.
- **Stick check** that measures drift at rest and how far each stick reaches round its
  edge, then suggests a dead zone and a full-push point.
- **Live preview**: the Test tab shows what you do and, next to it, what the game gets
  after your dead zones, curves, trigger points and sniper mode.
- **Export and import** settings, to share a game's profile.
- Hides the receiver's own scrambled gamepad from games while it runs, so games see one controller.
- **Rumble**: games' rumble reaches both motors, with a strength boost (up to 500%), a separate strength for each motor (turn down the heavy thud, keep the light buzz), and a minimum length that makes short rumbles like gunshots easier to feel.
- Copes with the controller sleeping and waking, and keeps the same virtual pad when
  the driver restarts, so games and Steam never lose the controller.

Tested on Nobara (Fedora) with Far Cry 4 and Cyberpunk 2077 under Proton, with one
controller. Buff is new: if something doesn't work for you, please
[report it](#reporting-a-problem).

### Mapping and audio tools

- Click a button in **Test** to open its assignment in the selected Settings profile.
  **Review assignments** flags overlapping shortcuts. Extra buttons support tap, hold
  and double tap. Only a button with a double tap assigned waits 250 ms for another tap.
- Under **Tools → Settings for each controller**, choose a profile for a model or for one
  connected player. Buff uses a locally keyed identifier when the controller supplies a
  stable ID. The key and individual choices stay out of exported backups. Controllers
  without a stable ID share model preferences. Switching between the cable and the
  receiver may change the ID. During a driver session a reconnecting pad can reclaim its previous free player slot.
- **Keyboard and mouse games → Flick stick** turns the mouse in the direction of a right
  stick flick. Adjust the distance for a full turn to your game sensitivity.
- **Sound → Audio check and balance** reads device levels and playback streams on request.
  Start both apps, refresh, select two different PipeWire streams and apply the balance.
  Zero restores the levels captured at refresh. Refresh again after a stream restarts.
- **Sound → Soundboard → Record default mic** captures up to ten seconds using parec.
  Leaving the page discards unsaved audio. Save creates a local WAV. Saved clips are
  included in settings backups, so review them before sharing a backup.

### Steam, Discord and in-game voice chat

With a supported SCUF headset mic, open **Settings → Sound → Headset and mic**.
Enable **Keep Buff clean mic available between voice changes** and save. It keeps
the virtual mic connected when switching back to your natural voice. Leave your
chat input on **Default** to follow system mic changes, or explicitly select
**Buff clean mic** to use its effects. Headset auto-switching is a separate setting.
Preview plays locally. A controller-triggered sound can go to the chat mic too.

Open the chat app's mic test, then **Audio check and balance → Check audio**.
Check the app's current input or move that active stream to Buff clean mic. Stream
changes last for that stream only. An app may create a new one when joining a call.
If clips get cut off, check voice activation, push to talk and the app's noise
suppression in a mic test. The app controls what it sends to other people.

### No rumble? Eco mode

The controller has a battery-saving **eco mode that silences the rumble motors**, and a
hardware press of **G5 toggles it**. A controller can arrive with it switched on. Buff
checks when the controller connects and after every G5 press, and switches eco mode back
off (the "Keep eco mode off" setting). Turn that setting off if you'd rather keep eco
mode for battery life.

## Install

**Quickest:** one line, as your normal user. It fetches the latest release and runs its
installer, which explains each step and asks for your password once:

```sh
curl -fsSL https://raw.githubusercontent.com/BreakingBald101/Buff/main/get-buff.sh | sh
```

(Prefer to read it first? Download `get-buff.sh`, look it over, then `sh get-buff.sh`.)

**As a package:** `packaging/` holds an Arch `PKGBUILD` and a Fedora `buff.spec`, which
install Buff system-wide so it updates with the rest of your system. The driver then
starts by itself at every login; to start it straight away, run as your normal user:
`systemctl --user start buff`. The headset features use `pactl`, `amixer` and PipeWire's
`pw-` commands, which most desktops already have (the packages list them as optional).

**By hand:**

You need a Linux system with systemd (nearly all desktops) and Python 3.10 or newer.
The driver needs nothing else: it talks to Linux's input system in plain Python. The
app needs PySide6; if your system doesn't package it, the installer offers to download
it into Buff's own folder.

```sh
# Fedora / Nobara
sudo dnf install python3-pyside6
# Debian 13+
sudo apt install python3-pyside6.qtwidgets
# Ubuntu 24.04, Linux Mint 22, Pop!_OS 24.04 (no PySide6 package: the installer fetches it)
sudo apt install python3-venv
# Ubuntu 22.04, Linux Mint 21, Pop!_OS 22.04 (likewise, plus tomli for Python 3.10)
sudo apt install python3-venv python3-tomli
# Arch, CachyOS, EndeavourOS
sudo pacman -S pyside6
# Steam Deck (SteamOS), Bazzite and other read-only systems: nothing to install first
```

Used daily on Nobara. The installer, tests and app have also been checked on clean
Fedora 43, Debian 13, Ubuntu 22.04 and 24.04, and Arch systems (without a controller
attached), so reports from real machines on those are welcome.

**Steam Deck:** switch to Desktop Mode, open Konsole, and run the installer from there
(get Buff with `git clone` or the green Code → Download ZIP button on GitHub). The
installer asks you to set a password if you haven't, because adding the permission rule
needs one. Answer "y" when it offers to download PySide6 for the app. The driver then
runs in Game Mode too. Not yet tested on a real Deck: reports welcome.

Then, from this folder, as your normal user:

```sh
./install.sh
```

It asks for your password once, to add two small permission rules in
`/etc/udev/rules.d/`: one lets the logged-in user read the receiver, and the other keeps
the controller's own, wrongly decoded gamepad away from Steam and games.
That's the only change outside your home folder. The driver then runs as a user
service, `buff`, and starts at login.

Open **Buff** from your menu (or run `buff`). It has these tabs:

- **Test** lights up buttons as you press them. Compare raw stick and trigger readings
  with the active profile’s tuned output. Select **Check drift** to measure the chosen
  controller’s resting position and travel. Applying the suggestion is optional.
- **Settings:** sticks, triggers, rumble and what each extra button does, for all games
  or one game's profile. Changes apply within a second, even mid-game.
- **Appearance:** light or dark, an accent colour, your controller's colours in the
  picture, and bigger text.
- **Tools:** a guided button-layout check, a hidden-button recorder, a rumble test, a
  stick drift check and full headset volume.
- **Help and reports:** record a problem or copy a report for an issue, and the version.

The **Driver** menu contains start, stop, restart and quit. In Settings, open
**Manage** to import, export or delete a game profile.

![The Settings tab](docs/settings.png)

The settings live in `~/.config/buff/config.toml`, and each game's profile in
`~/.config/buff/profiles/<steam app id>.toml`: commented text files you can also edit
by hand.

**Profiles** come from Steam's own library files, so a game you install shows up in
"New game profile…" straight away. A game you added to Steam yourself ("Add a Non-Steam
Game") isn't in those files, but while it's running it's offered at the top of the list.

To remove everything: `./uninstall.sh` (add `--purge` to delete your settings too).

To update: run the one-line installer again, or `git pull` and `./install.sh`. Or tick
**Update Buff automatically** under Help and reports: it installs new releases by itself,
only while you aren't playing, and tells you when it has. Your settings
and profiles are kept.

## Other models and firmware

| Controller | Status |
|---|---|
| SCUF Envision Pro V2, wireless and wired | Supported and tested |
| SCUF Envision Pro (the first one) | Should work once taught (see below). Same commands as V2 (as [OpenLinkHub](https://github.com/jurkovic-nikola/OpenLinkHub) drives them), but not yet tried on real hardware |
| Other or future SCUF controllers | Found and left alone until taught |

Buff is for SCUF controllers only. Other makes of gamepad are left to Linux and Steam,
untouched.

Buff reads where each button and stick sits from the controller's own description of
its messages, so a firmware update that moves things around keeps working. It only
drives a controller whose layout it knows. If it finds a SCUF controller it doesn't know,
or a firmware that describes itself differently, it **leaves that controller exactly as
Linux sees it** and the app says so. To teach it:

1. Open Buff → **Tools** → **Check the button layout**, and press what it asks for.
2. When it says "Learned", Buff drives that controller from then on.

Then, please help everyone else: **Help and reports → Copy a report**, and paste it into a new
issue. It holds the controller's ids, firmware, its description of its buttons and a few
sample messages, nothing personal. With that, the model can be built in.

Back paddles and other buttons a controller doesn't declare to Linux (like the V2's
paddles and side buttons) can't be taught this way yet; a report lets them be added.

## Reporting a problem

Buff never sends anything about you on its own. When something goes wrong, it can
gather what's needed for a fix, for you to attach:

- **Help and reports → Record the problem:** press it, make the problem happen within 30
  seconds, and Buff saves one file (`~/buff-problem-….zip`) with what the controller
  sent, what Buff passed to games and what it decided, plus the report below, your Buff
  settings and recent logs. Your home folder and user name are taken out.
- **Help and reports → Copy a report:** a shorter text version to paste.

Then [open an issue](../../issues/new/choose) and drag the file in. The only thing Buff
fetches from the internet is a once-a-day look at whether a newer version is out; turn
that off under Help and reports.

## Troubleshooting

- **The app says the controller is off, but it's on.** Check the cable or receiver is
  plugged in, then run `./install.sh` again and log out and back in: the permission rule
  only applies to new logins on some systems.
- **No rumble.** See *No rumble? Eco mode* above. The driver's log
  (`journalctl --user -u buff`) shows a line each time a game starts rumble, which tells
  you whether the game is sending any.
- **Steam shows an extra controller or input stops after restarting Buff by hand.**
  Steam keeps its own copy of every pad. Quit Steam fully (Steam menu > Exit) and start it
  again. Buff's own restarts keep the same pad, so this only follows a stop and start.
- **Something else.** Open an issue with the output of
  `journalctl --user -u buff -n 50` and, from the app's Tools tab, a hidden-button
  recording.

## Commands

```sh
buff                              # open the app
buff status                       # controllers, battery, settings in use
buff profile next                 # next profile (also: prev, auto, default, or a name)
systemctl --user status buff      # is the driver running?
systemctl --user stop buff        # give the controller back to Linux as it is
journalctl --user -u buff -f      # the driver's log
```

## How it works

The receiver's gamepad message (report `0x06`, 16 bytes), from its own HID
description, with bit offsets after the report id:

| Bits | Contents |
|---|---|
| 0-63 | left X, left Y, right X, right Y: signed 16-bit |
| 64-73, 74-83 | left and right trigger, 0-1023 |
| 84-87 | d-pad as a hat (0 = up, clockwise; 8 = centred) |
| 88-106 | buttons 1-19: A B X Y LB RB View Menu LS RS SCUF G1 G2 G3 G4 G5 Player, 2 unknown |
| 107-119 | an undescribed vendor field: bits 0-3 back paddles P1-P4, bit 4 side button S1, bit 5 side button S2 |

**Rumble** is the controller's output report `0x09`, an Xbox-style rumble command:
`09 00 6a 09 00 03 00 00 <heavy> <light> 10 00 eb` (motors 0-255). Its built-in duration
is short, so Buff repeats it every 100 ms while a game's effect plays.

**Eco mode** is property `0x0b` on the controller's command channel (Corsair's protocol,
vendor page `0xff42`, report `0x02` out / `0x01` in). The controller refuses to change it
in its normal hardware mode, so Buff switches to software mode for a moment
(property `0x03` = 2), sets eco off, and switches straight back (`0x03` = 1). The
setting then sticks. Thanks to the [OpenLinkHub](https://github.com/jurkovic-nikola/OpenLinkHub)
and [ZeroCue](https://github.com/N7Steve/ZeroCue) projects, whose code showed the rumble
command and the session settings.

Depending on the profile stored in the controller, the side buttons and paddles may also
press a copy of another button (on the one Buff was built on: A, B and the d-pad). Buff
spots the copy arriving with the extra button and hides it, so the extra button can do
its own job.

G2, G3 and G4 also have the controller's own jobs: headset volume down, up and mute. Give
one of them another job and Buff takes over the controller's light so that job stops
(the controller does it by itself otherwise); its own lighting is then copied as a
fading rainbow. While Buff runs the light, the controller sends G1-G5, the paddles and
the side buttons on its command channel instead, and Buff reads them there.

The driver (`buff/driver.py`) reads the raw message from `/dev/hidraw*` and writes a virtual Xbox 360 pad
through `/dev/uinput`, laid out like the kernel's `xpad` driver, plus a virtual keyboard
for buttons set to keys. Both are handed to systemd's file-descriptor store, so a driver
restart picks the same devices back up instead of making new ones (a vanished and
reappeared pad leaves Steam holding a stuck "ghost" controller).

The kernel's own, wrongly decoded gamepad has to stay out of sight. `71-buff-hide.rules`
stops anyone at the screen opening it: without that, Steam can open it in the instant the
controller wakes up, read sticks and triggers mixed up, and keep a virtual pad stuck on
those values (looking at the floor, walking in circles). Where the rule isn't installed,
or the user is in the `input` group, the driver grabs the device instead, which hides it
from everything opened after that moment.

The running Steam game is found from Steam's launcher, whose command line carries
`SteamLaunch AppId=<id>` for native and Proton games alike. Any other game is found by
its program's file name (for Windows games under Wine, the `.exe`), once it has a profile;
only your own programs are looked at.

## System updates

Buff is built to ride through updates:

- **Kernel updates:** Buff only uses Linux interfaces that are promised never to break
  for programs (uinput, evdev and hidraw). If a future kernel attaches the controller
  differently, Buff still finds the gamepad to hide on the same USB device.
- **Python updates:** the driver uses only Python's own library. If a big update leaves
  the app's downloaded PySide6 behind, the app falls back to the system's PySide6, or
  says to run `./install.sh` again (settings are kept).
- **Your settings, profiles and the permission rule** live outside the system's own
  files, so updates leave them alone.
- **Buff's automatic tests** run every week against the newest Python and PySide6, so a
  change that breaks Buff shows up before you do.

One thing to watch for: if Steam ever starts supporting this controller itself, a game
might see both Steam's version and Buff's. Turning Steam Input off for the controller
fixes that.

## Other projects

Buff isn't the only Linux software for this controller. [OpenLinkHub](https://github.com/jurkovic-nikola/OpenLinkHub)
supports many Corsair devices, this one included, and [padctl](https://github.com/BANANASJIM/padctl)
is a general controller remapper with a config for it. Buff's focus is narrower: one
controller, a simple app, the hidden buttons, and rumble in games.

## Tests

For a longer simulated play session, run
`BUFF_STRESS_FRAMES=500000 BUFF_MENU_CHANGES=10000 BUFF_STRESS_CYCLES=100 python3 -m pytest tests/test_heavy_use.py`.
On PipeWire with WirePlumber's policy profile, run
`dbus-run-session -- python3 scripts/chat-smoke.py` to test two simulated
voice clients and game/chat balance on private virtual devices.

Run `python3 scripts/distro-smoke.py IMAGE ...` with cached Podman images to check
package staging offline. This does not exercise device access or a desktop session.

```sh
python3 -m pytest
```

## Security

What Buff can do on your computer, and how to report a security problem privately:
[SECURITY.md](SECURITY.md).

## Disclaimer

Buff is an independent project, not made, endorsed or supported by SCUF Gaming or
Corsair. "SCUF" and "Envision" are their trademarks, used here only to say which
controller this works with. It never touches the controller's firmware or stored
button profile. The one setting it changes is eco mode (off, so rumble works), and only
while "Keep eco mode off" is ticked.

## Credits

Virtual surround uses head-related impulse responses from the SADIE II database: this
product includes data developed at The Audio Lab, University of York, UK (Cal Armstrong,
Lewis Thresh, Gavin Kearney) as part of the SADIE Project, licensed under the Apache
License 2.0. See `buff/hrir/NOTICE`.
