# Security

If you find a security problem in Buff, please report it privately rather than in a
public issue: on GitHub, open the **Security** tab of this repository and choose
**Report a vulnerability**. You'll get a reply as soon as possible.

## What Buff can do on your computer

So you can judge it for yourself:

- **The installer asks for your password once**, to add two permission rules in
  `/etc/udev/rules.d/`. `70-buff.rules` lets the person logged in at the screen read SCUF
  controllers' raw messages, and create virtual input devices (`/dev/uinput`). Many
  systems already allow the second through Steam's own rules. `71-buff-hide.rules` only
  takes access away: it stops programs at the screen opening the Envision Pro V2's own,
  wrongly decoded gamepad, so Steam and games can't get stuck on it. While Buff's
  driver isn't running, games therefore see no controller at all; uninstalling Buff
  removes both rules and gives the gamepad back.
- **Creating virtual input devices** is how Buff presents an Xbox pad, and the keyboard
  and mouse it uses for keyboard keys, macros and desktop mode. The same permission would
  let any program running as you create such devices, so on systems that didn't already
  allow it, the rule widens what your own programs can do. Everything else in Buff runs as
  you, never as root.
- **The driver** reads the controller and Buff's settings, writes to its virtual
  devices, and sends the controller commands for rumble, lights, eco mode and battery
  readings. It never writes the controller's firmware or stored profiles.
- **Network:** the app asks GitHub once a day whether a newer version exists, and whether
  the project accepts sponsorship. Turn it off under Help and reports.
- **Automatic updates are off unless you turn them on** (Help and reports). When on, Buff
  downloads new releases only from this repository's GitHub releases, over HTTPS, checks
  the download is the Buff version GitHub named and contains nothing outside its own
  folder, installs it as you (never as root), and switches over only while you aren't
  playing. An update that needs a new permission rule waits for you to run the installer,
  because that needs your password. Automatic updates mean trusting this repository's
  releases as they appear, so leave them off if you'd rather read each one first.
- **Reports** you choose to make (Help and reports) stay on your computer until you
  attach them somewhere; your user name and home folder are taken out.
- **Shared settings files** can make buttons press keyboard keys. Buff lists those keys
  and asks before importing one.
