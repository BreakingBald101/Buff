"""The controller's headphone jack: full volume, with the system's slider in charge.

Out of the box Linux lets the system's volume slider drive the controller's own volume
controls, and its 100% only reaches about half of what the headset can do (the sink's
"base volume" shows as 185%). The fix, as OpenLinkHub documents it: tell WirePlumber to
handle this controller's volume in software, and set the controller's own volume to its
maximum. Both are undone by switching it off.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

CONF = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
RULE_PATH = CONF / "wireplumber" / "wireplumber.conf.d" / "90-buff-scuf-headset.conf"
RULE = """\
# Written by Buff (Tools → Headset volume). Delete this file to undo.
# The SCUF controller's headset: volume handled in software, so the system's 100% is
# the headset's full volume.
monitor.alsa.rules = [
  {
    matches = [
      { device.name = "~alsa_card.usb-Scuf_Gaming_.*" }
    ]
    actions = {
      update-props = {
        api.alsa.use-acp = false
      }
    }
  }
]
"""
CONTROLS = ("Headset Playback Volume",)


def enabled() -> bool:
    return RULE_PATH.exists()


def _restart_audio() -> None:
    subprocess.run(["systemctl", "--user", "try-restart", "wireplumber"],
                   capture_output=True, timeout=15)


def enable() -> None:
    RULE_PATH.parent.mkdir(parents=True, exist_ok=True)
    RULE_PATH.write_text(RULE)
    set_full()
    _restart_audio()


def disable() -> None:
    RULE_PATH.unlink(missing_ok=True)
    _restart_audio()


def cards(text: str | None = None) -> list[int]:
    """The ALSA card numbers of SCUF controllers' headsets."""
    if text is None:
        try:
            text = Path("/proc/asound/cards").read_text()
        except OSError:
            return []
    return [int(m.group(1)) for m in re.finditer(r"^\s*(\d+)\s+\[.*\]:.*SCUF", text, re.M)]


def set_full() -> list[str]:
    """Set each SCUF headset's own volume controls to their maximum. Returns problems."""
    problems = []
    for card in cards():
        for name in CONTROLS:
            for index in (1,):  # index 0 is the sidetone (buff/audio.py): leave it alone
                try:
                    r = subprocess.run(["amixer", "-q", "-c", str(card), "cset",
                                        f"name={name},index={index}", "100%"],
                                       capture_output=True, text=True, timeout=5)
                except (OSError, subprocess.SubprocessError) as e:
                    return [f"amixer isn't available ({e})"]
                if r.returncode and "Cannot find" not in r.stderr:
                    problems.append(r.stderr.strip())
    return problems
