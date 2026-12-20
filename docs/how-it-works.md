# How Buff works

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
