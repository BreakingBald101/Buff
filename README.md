# Buff

**Makes the SCUF Envision Pro V2 controller work properly on Linux.**

Without it, games get the wrong buttons, a dead right stick or two controllers, and the back
paddles do nothing. Buff gives every game one standard Xbox controller with everything in
the right place, working paddles and rumble, and an app to set it all up.

![The Test tab: a live picture of the controller](docs/test.png)

## Does it work with mine?

| Controller | Status |
|---|---|
| SCUF Envision Pro **V2**, wireless or cable | **Yes**, tested |
| SCUF Envision Pro (the first one) | **Untested.** It may work after a guided setup: [how](#other-models-and-firmware) |
| Other SCUF controllers | Not yet. Buff leaves them alone; [a report](#other-models-and-firmware) helps add them |
| Other makes | No |

You need a Linux desktop with systemd and Python 3.10 or newer. Buff is used daily on Nobara
(Fedora) with KDE. The installer has been checked on clean Fedora, Debian, Ubuntu and Arch
systems, but without a controller, and it hasn't been tried on a real Steam Deck yet. Buff is
new, so [reports](#reporting-a-problem) are very welcome.

## What you get

- **The right buttons, sticks and triggers** in every game, in and out of Steam.
- **Back paddles, side buttons and G-keys** that can be any button, key or macro.
- **Rumble**, with adjustable strength.
- **Settings for each game**, switched for you when it starts.
- **Stick and trigger tuning**: dead zones, aim curves, hair triggers, a drift check.
- **Battery, signal and sleep timer** in the app and the panel.
- **Headset extras**, if you use the controller's jack: volume, mic level, equalizer and more.
- **A Quick Menu over the game**: press G1 to change any of this without leaving it.

<img src="docs/quick-menu.png" width="380" alt="The Quick Menu">

[Everything Buff does](docs/features.md)

## Install

One line, as your normal user. It fetches the latest release and runs its installer, which
explains each step and asks for your password once, to add two permission rules:

```sh
curl -fsSL https://raw.githubusercontent.com/BreakingBald101/Buff/main/get-buff.sh | sh
```

Prefer to read it first? Download `get-buff.sh`, look it over, then `sh get-buff.sh`. What
Buff can do on your computer is in [SECURITY.md](SECURITY.md).

Then switch the controller on and open **Buff** from your menu. A short guide walks you
through the rest, and the **Test** tab shows every button as you press it.

### Other ways to install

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

### Updating and removing

To remove Buff: `./uninstall.sh`, or `~/.local/share/buff-source/uninstall.sh` if you used the
one-line install (add `--purge` to delete your settings too).

To update: run the one-line installer again, or `git pull` and `./install.sh`. Or tick
**Update Buff automatically** under Help and reports: it installs new releases by itself,
only while you aren't playing, and tells you when it has. Your settings
and profiles are kept.

## The app

![The Settings tab](docs/settings.png)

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

The settings live in `~/.config/buff/config.toml`, and each game's profile in
`~/.config/buff/profiles/<steam app id>.toml`: commented text files you can also edit
by hand.

**Profiles** come from Steam's own library files, so a game you install shows up in
"New game profile…" straight away. A game you added to Steam yourself ("Add a Non-Steam
Game") isn't in those files, but while it's running it's offered at the top of the list.

## Troubleshooting

- **Games see no controller at all.** Buff hides the controller's own, scrambled gamepad, so
  while its driver isn't running there is nothing for games to see. Start it again with
  `systemctl --user restart buff`. To use the controller without Buff, uninstall it: that
  gives the controller back the way Linux sees it, and keeps your settings.
- **The app says the controller is off, but it's on.** Check the cable or receiver is
  plugged in, then run `./install.sh` again and log out and back in: the permission rule
  only applies to new logins on some systems.
- **No rumble.** The controller's eco mode silences the motors. Check that **Keep eco mode off**
  is ticked under Settings → Rumble, lights and sleep ([more](docs/features.md#no-rumble-eco-mode)). The driver's log
  (`journalctl --user -u buff`) shows a line each time a game starts rumble, which tells
  you whether the game is sending any.
- **No sound in the headset, or friends can't hear you.** Quick Menu → Sound → **Fix my sound**
  resets the headset and puts the game, the voice chat and the mic back on it. In the chat app,
  the mic to choose is **Buff Mic** (if it's listed) or the default one.
- **Steam shows an extra controller or input stops after restarting Buff by hand.**
  Steam keeps its own copy of every pad. Quit Steam fully (Steam menu > Exit) and start it
  again. Buff's own restarts keep the same pad, so this only follows a stop and start.
- **Something else.** Open an issue with the output of
  `journalctl --user -u buff -n 50` and, from the app's Tools tab, a hidden-button
  recording.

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

## Other models and firmware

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

## Commands

```sh
buff                              # open the app
buff status                       # controllers, battery, settings in use
buff profile next                 # next profile (also: prev, auto, default, or a name)
systemctl --user status buff      # is the driver running?
systemctl --user restart buff     # if something is stuck
systemctl --user stop buff        # stop it: games then see NO controller (see Troubleshooting)
journalctl --user -u buff -f      # the driver's log
```

## Other projects

Buff isn't the only Linux software for this controller. [OpenLinkHub](https://github.com/jurkovic-nikola/OpenLinkHub)
supports many Corsair devices, this one included, and [padctl](https://github.com/BANANASJIM/padctl)
is a general controller remapper with a config for it. Buff's focus is narrower: one
controller, a simple app, the hidden buttons, and rumble in games.

## More

- [How Buff works](docs/how-it-works.md): the controller's messages, and what Buff does with them
- [Running the tests](docs/testing.md)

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
