# Before a release

What the automatic tests can't check: the real controller, the real desktop, a real game.
About 15 minutes. Run Buff from the code being released (**Restart Buff** in the app, with no
game running), and note anything odd in the release's issue or notes.

## Automatic (run these first)

- `scripts/release.sh X.Y.Z notes.md --dry-run`: the tests, pyflakes, the app smoke test,
  shell syntax and the version bump, without publishing anything.
- `scripts/upgrade-test.sh`: the latest release's own updater updates to this code, in a
  clean container (needs podman).

## With the controller

1. **Wired / Wireless**: the badge at the top of the app says how it's connected; it
   changes within a few seconds when the cable goes in or out, and disappears when the
   controller is off.
2. **Charging**: wireless and on battery, plug the cable in: **Charging** shows within
   about 5 seconds; unplug it and the level shows again as quickly.
3. **Switch off**: wireless, press **Switch off** in the app and put the controller down:
   it goes off within about 5 seconds. Switch it back on: Settings still shows your own
   sleep timer.
4. **After sleep**: with a light colour set, suspend the computer and wake it: the
   controller shows Buff's colour within a couple of seconds.
5. **Sound**: mute and unmute the mic from the controller (and push to talk, if used).
   With no headset in the controller, connecting it doesn't move the sound; plug a headset
   in and the sound moves to it, pull it out and it comes back.

## In a game

6. **Quick Menu**: opens and works. With it open, `pkill -f buff.overlay` in a terminal:
   the game has the controller back within a second, and the menu opens again after
   about 5 seconds.
7. **Unplugged mid-game**: hold a trigger and a stick and pull the cable (or switch the
   controller off): the game sees them let go, and everything works after reconnecting.

## Afterwards

8. **Problem report**: Help and reports makes one without trouble.
9. **The log**: `journalctl --user -u buff | grep -i "unexpected problem"` shows nothing
   new.
