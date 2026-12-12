#!/usr/bin/env bash
# Buff installer. Run it as your normal user: it asks for your password once,
# only to add the permission rule in /etc/udev/rules.d.
#
#   ./install.sh          copy Buff into ~/.local/share/buff and set it up
#   ./install.sh --dev    run Buff straight from this folder (for working on it)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}"
DEST="$DATA/buff"
BIN="$HOME/.local/bin"
UNITS="$CONF/systemd/user"
RULE=/etc/udev/rules.d/70-buff.rules

if [[ $EUID -eq 0 ]]; then
    echo "Run this as your normal user, not with sudo. It asks for sudo itself when needed."
    exit 1
fi

PY="$(command -v python3 || true)"
if [[ -z "$PY" ]] || ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo "Buff needs Python 3.11 or newer (python3)."
    exit 1
fi

hint() {
    echo "  Fedora / Nobara:  sudo dnf install python3-evdev python3-pyside6"
    echo "  Debian / Ubuntu:  sudo apt install python3-evdev python3-pyside6.qtwidgets"
    echo "  Arch:             sudo pacman -S python-evdev pyside6"
}
if ! "$PY" -c 'import evdev' 2>/dev/null; then
    echo "Buff needs python-evdev, which isn't installed. For example:"
    hint
    exit 1
fi
if ! "$PY" -c 'import PySide6' 2>/dev/null; then
    echo "Note: PySide6 isn't installed, so the Buff app won't open (the driver still works):"
    hint
fi

echo "1/4  Permission rule (needs your password)"
sudo install -m 644 "$HERE/udev/70-buff.rules" "$RULE"
# An earlier hand-made rule from Buff's first tests, if present.
if [[ -f /etc/udev/rules.d/70-scuf-envision.rules ]] && grep -q 1b1c /etc/udev/rules.d/70-scuf-envision.rules; then
    sudo rm -f /etc/udev/rules.d/70-scuf-envision.rules
fi
sudo udevadm control --reload
sudo udevadm trigger --subsystem-match=hidraw --subsystem-match=misc

echo "2/4  Program files"
if [[ "${1:-}" == "--dev" ]]; then
    PYPATH="$HERE"
else
    rm -rf "$DEST"
    mkdir -p "$DEST"
    cp -r "$HERE/buff" "$DEST/"
    find "$DEST" -name __pycache__ -prune -exec rm -rf {} +
    PYPATH="$DEST"
fi

echo "3/4  App launcher"
mkdir -p "$BIN" "$DATA/applications"
cat > "$BIN/buff-setup" <<LAUNCH
#!/bin/sh
PYTHONPATH="$PYPATH" exec "$PY" -m buff.ui "\$@"
LAUNCH
chmod +x "$BIN/buff-setup"
ln -sf buff-setup "$BIN/buff"
cat > "$DATA/applications/buff.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Buff
Comment=SCUF Envision Pro V2 controller: test, settings and driver
Exec=$BIN/buff-setup
Icon=input-gaming
Categories=Game;Settings;
DESKTOP

echo "4/4  Driver service (starts now and at every login)"
mkdir -p "$UNITS"
cat > "$UNITS/buff.service" <<UNIT
[Unit]
Description=Buff: driver for the SCUF Envision Pro V2 controller

[Service]
Type=notify
NotifyAccess=main
# Holds the virtual pad open across driver restarts, so games never lose it.
FileDescriptorStoreMax=4
Environment=PYTHONPATH=$PYPATH
ExecStart=$PY -m buff.driver
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable buff.service >/dev/null 2>&1
systemctl --user restart buff.service

echo
echo "Done. Buff's driver is running. Open the app with:  buff  (or 'Buff' in your menu)"
echo "Switch the controller on (wireless or cable) and it is picked up automatically."
