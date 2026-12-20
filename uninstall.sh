#!/usr/bin/env bash
# Removes Buff. Your settings in ~/.config/buff stay unless you add --purge.
set -euo pipefail
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}"

systemctl --user disable --now buff.service buff-update.timer 2>/dev/null || true
rm -f "$CONF/systemd/user/buff.service" "$CONF/systemd/user/buff-update.service" \
      "$CONF/systemd/user/buff-update.timer"
systemctl --user daemon-reload
rm -rf "$DATA/buff" "$DATA/buff-app-env"
pkill -f "python.* -m buff.tray" 2>/dev/null || true
rm -f "$HOME/.local/bin/buff-setup" "$HOME/.local/bin/buff" "$HOME/.local/bin/buff-tray" \
      "$DATA/applications/buff.desktop" "$CONF/autostart/buff-tray.desktop" \
      "$DATA/icons/hicolor/scalable/apps/buff.svg"
if [[ -f /etc/udev/rules.d/70-buff.rules || -f /etc/udev/rules.d/71-buff-hide.rules || -f /etc/udev/rules.d/72-buff-pads.rules ]]; then
    echo "Removing the permission rules (needs your password)"
    sudo rm -f /etc/udev/rules.d/70-buff.rules /etc/udev/rules.d/71-buff-hide.rules /etc/udev/rules.d/72-buff-pads.rules
    sudo udevadm control --reload || true  # (then they go at the next restart)
    # Give the controller's own gamepad back to the person at the screen now, not at its
    # next reconnect: until then games would see no controller at all.
    sudo udevadm trigger --subsystem-match=input --subsystem-match=hidraw || true
fi
if [[ "${1:-}" == "--purge" ]]; then
    rm -rf "$CONF/buff" "${XDG_STATE_HOME:-$HOME/.local/state}/buff"
    rm -rf "$DATA/buff-source"  # the one-line installer's copy
fi
echo "Buff removed. The controller is back to how Linux sees it on its own (if a game"
echo "doesn't see it, switch it off and on, or replug the receiver)."
