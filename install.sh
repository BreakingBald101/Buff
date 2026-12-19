#!/usr/bin/env bash
# Buff installer. Run it as your normal user: it asks for your password once,
# only to add the permission rule in /etc/udev/rules.d.
#
#   ./install.sh          copy Buff into ~/.local/share/buff and set it up
#   ./install.sh --dev    run Buff straight from this folder (for working on it)
#   ./install.sh --update used by Buff's automatic updates: no password, no questions
set -euo pipefail
MODE="${1:-}"
UPDATE=false
[[ "$MODE" == "--update" ]] && UPDATE=true

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}"
DEST="$DATA/buff"
BIN="$HOME/.local/bin"
UNITS="$CONF/systemd/user"
RULES_DIR=/etc/udev/rules.d
RULES=(70-buff.rules 71-buff-hide.rules)

if [[ $EUID -eq 0 ]]; then
    echo "Run this as your normal user, not with sudo. It asks for sudo itself when needed."
    exit 1
fi

PY="$(command -v python3 || true)"
if [[ -z "$PY" ]] || ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    echo "Buff needs Python 3.10 or newer (python3)."
    exit 1
fi
if ! "$PY" -c 'import tomllib' 2>/dev/null && ! "$PY" -c 'import tomli' 2>/dev/null; then
    echo "On Python 3.10 Buff also needs tomli:  sudo apt install python3-tomli"
    exit 1
fi

if ! "$PY" -c 'import evdev' 2>/dev/null; then
    echo "Generic controllers need python3-evdev (Arch: python-evdev)."
    echo "Install it with your package manager to enable them. SCUF still works."
fi

if ! systemctl --user show-environment >/dev/null 2>&1; then
    echo "Buff's driver runs as a systemd user service, and 'systemctl --user' isn't working"
    echo "here. Run the installer from your desktop session (not over ssh or with sudo), on a"
    echo "system that uses systemd."
    exit 1
fi

STEAMOS=false
if grep -qs '^ID=steamos' /etc/os-release; then
    STEAMOS=true
fi

hint() {
    echo "  Fedora / Nobara:  sudo dnf install python3-pyside6"
    echo "  Debian 13+:       sudo apt install python3-pyside6.qtwidgets"
    echo "  Arch:             sudo pacman -S pyside6"
}
# The app needs PySide6. Some distros (Ubuntu, Mint, Pop!_OS) don't package it, so Buff
# can fetch it into a folder of its own, next to the system's Python, touching nothing else.
APP_PY="$PY"
APP_ENV="$DATA/buff-app-env"
if [[ -x "$APP_ENV/bin/python" ]] && "$APP_ENV/bin/python" -c 'import PySide6' 2>/dev/null; then
    APP_PY="$APP_ENV/bin/python"
elif ! "$PY" -c 'import PySide6' 2>/dev/null; then
    echo "The Buff app needs PySide6, which isn't installed. (The driver works without it.)"
    if ! $STEAMOS; then
        echo "If your distro packages it, install that instead and run this again:"
        hint
    fi
    echo
    yn=n
    $UPDATE || read -r -p "Or download PySide6 into Buff's own folder now (about 250 MB)? [y/N] " yn
    if [[ "$yn" =~ ^[Yy] ]]; then
        if ! "$PY" -m venv --system-site-packages "$APP_ENV"; then
            echo "Couldn't make the folder. On Debian/Ubuntu first run:  sudo apt install python3-venv"
            exit 1
        fi
        "$APP_ENV/bin/python" -m pip install --quiet --disable-pip-version-check PySide6
        APP_PY="$APP_ENV/bin/python"
    else
        echo "Skipping the app. The driver still installs; run this again any time to add it."
    fi
fi

echo "1/4  Permission rule (needs your password)"
rules_current() {
    local r
    for r in "${RULES[@]}"; do
        [[ -f "$RULES_DIR/$r" && "$(cat "$HERE/udev/$r")" == "$(cat "$RULES_DIR/$r")" ]] || return 1
    done
}
if rules_current; then
    echo "     already in place"
elif $UPDATE; then
    echo "NEEDS-RULE: the permission rule changed; it needs the installer run by hand"
else
    if $STEAMOS && ! sudo -n true 2>/dev/null; then
        echo "(Steam Deck: if you've never set a password, press Ctrl+C, run  passwd  to set"
        echo " one, then run this installer again.)"
    fi
    for r in "${RULES[@]}"; do
        sudo install -m 644 "$HERE/udev/$r" "$RULES_DIR/$r"
    done
    # An earlier hand-made rule from Buff's first tests, if present.
    if [[ -f /etc/udev/rules.d/70-scuf-envision.rules ]] && grep -q 1b1c /etc/udev/rules.d/70-scuf-envision.rules; then
        sudo rm -f /etc/udev/rules.d/70-scuf-envision.rules
    fi
    if ! { sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=hidraw \
            --subsystem-match=misc --subsystem-match=input; } 2>/dev/null; then
        echo "     (couldn't reload the device rules now: unplug and replug the receiver, or"
        echo "      restart, and they apply)"
    fi
    # Access already given to the controller's own gamepad lasts until it reconnects;
    # take it back now so Steam and games can't open it.
    if command -v setfacl >/dev/null; then
        for n in /sys/class/input/event* /sys/class/input/js*; do
            if grep -qs "1b1c" "$n/device/id/vendor" && grep -qsE "3a0[589]" "$n/device/id/product" \
                    && [[ -e "$n/device/capabilities/abs" && -n "$(ls -d "$n"/device/js* 2>/dev/null)" ]]; then
                sudo setfacl -b "/dev/input/$(basename "$n")" 2>/dev/null || true
            fi
        done
    fi
fi

# Optional system pieces: night mode and the mic noise filter (sound plugins), and the
# quick menu as a true overlay on Wayland. Buff works without them; they're offered here
# so a new user gets everything in one go.
have_ladspa() {
    local d
    for d in /usr/lib64/ladspa /usr/lib/ladspa /usr/lib/x86_64-linux-gnu/ladspa /usr/lib/aarch64-linux-gnu/ladspa; do
        [[ -e "$d/$1" ]] && return 0
    done
    return 1
}
# GNOME (and other desktops built on its Mutter) can't show layer-shell windows: there the
# overlay uses ordinary windows, and layer-shell-qt would be no use.
layer_shell_desktop() {
    case ":${XDG_CURRENT_DESKTOP:-}:" in
        *:GNOME:*|*:Pantheon:*|*:Unity:*) return 1 ;;
    esac
    return 0
}
have_layer_shell() {
    ldconfig -p 2>/dev/null | grep -q libLayerShellQtInterface.so.6 \
        || ls /usr/lib*/libLayerShellQtInterface.so.6 /usr/lib/*/libLayerShellQtInterface.so.6 >/dev/null 2>&1
}
EXTRAS=() INSTALL=()
if command -v dnf >/dev/null; then
    INSTALL=(sudo dnf install -y)
    have_ladspa sc4_1882.so || EXTRAS+=(ladspa-swh-plugins)
    have_ladspa librnnoise_ladspa.so || EXTRAS+=(ladspa-noise-suppression-for-voice)
    layer_shell_desktop && ! have_layer_shell && EXTRAS+=(layer-shell-qt)
    PM=dnf
elif command -v pacman >/dev/null && ! $STEAMOS; then
    INSTALL=(sudo pacman -S --needed --noconfirm)
    have_ladspa sc4_1882.so || EXTRAS+=(swh-plugins)
    have_ladspa librnnoise_ladspa.so || EXTRAS+=(noise-suppression-for-voice)
    layer_shell_desktop && ! have_layer_shell && EXTRAS+=(layer-shell-qt)
    PM=pacman
elif command -v apt-get >/dev/null; then
    INSTALL=(sudo apt-get install -y)
    have_ladspa sc4_1882.so || EXTRAS+=(swh-plugins)
    PM=apt
fi
# The sound commands Buff runs (volume, mic, equalizer, soundboard): most desktops have
# them; a minimal system may not, and then those features would quietly do nothing.
MISSING_TOOLS=$("$PY" -c 'import sys; sys.path.insert(0, sys.argv[1]); from buff import audio
pm = sys.argv[2]
names = sorted({audio.TOOL_PACKAGES.get(pm, {}).get(t, "") for t in audio.missing_tools()} - {""})
print(" ".join(names) if pm in audio.TOOL_PACKAGES else " ".join(sorted(audio.missing_tools())))' "$HERE" "${PM:-}")
if [[ -n "$MISSING_TOOLS" ]]; then
    if [[ -n "${PM:-}" ]] && ! $STEAMOS; then
        for pkg in $MISSING_TOOLS; do EXTRAS+=("$pkg"); done
    else
        echo "     Missing sound commands: $MISSING_TOOLS (headset volume, mic and equalizer"
        echo "     need them; install them with your package manager)"
    fi
fi
if (( ${#EXTRAS[@]} )) && ! $UPDATE; then
    echo "     Optional: ${EXTRAS[*]}"
    echo "     (sound commands for the headset, night mode, the mic noise filter, and the"
    echo "      quick menu over fullscreen games)"
    read -r -p "     Install them now? [Y/n] " yn
    if [[ ! "$yn" =~ ^[Nn] ]]; then
        # one at a time: a system without one of them still gets the others
        for pkg in "${EXTRAS[@]}"; do
            "${INSTALL[@]}" "$pkg" >/dev/null 2>&1 && echo "     installed $pkg" \
                || echo "     $pkg isn't available here; Buff works without it"
        done
    fi
fi

echo "2/4  Program files"
if [[ "$MODE" == "--dev" ]]; then
    PYPATH="$HERE"
else
    # Each version gets its own folder, so a running driver keeps the files it started
    # with until it restarts; "current" points at the newest.
    VERSION=$("$PY" -c 'import sys; sys.path.insert(0, sys.argv[1]); import buff; print(buff.__version__)' "$HERE")
    VERSIONS="$DEST/versions"
    "$PY" "$HERE/buff/stage_install.py" "$HERE/buff" "$VERSIONS" "$VERSION"
    rm -rf "$DEST/buff"  # retire the pre-version layout only after publication
    # keep this version and the newest other one (to go back to). Never the one just
    # installed, even when it's older than what was there (going back after a bad update).
    for old in $(ls -1 "$VERSIONS" | grep -vxF -e current -e "$VERSION" | sort -V | head -n -1); do
        rm -rf "${VERSIONS:?}/${old:?}"
    done
    PYPATH="$VERSIONS/$VERSION"
fi

echo "3/4  App launcher"
mkdir -p "$BIN" "$DATA/applications"
install -Dm644 "$HERE/buff/icon.svg" "$DATA/icons/hicolor/scalable/apps/buff.svg"
# The launchers check the app's Python still works: a big system update can replace
# Python and leave a downloaded PySide6 behind. Then they fall back to the system's
# Python if it has PySide6, or say how to repair it.
launcher() {  # launcher <file> <module>
    cat > "$BIN/$1" <<LAUNCH
#!/bin/sh
for py in "$APP_PY" python3; do
    if "\$py" -c 'import PySide6.QtWidgets' 2>/dev/null; then
        PYTHONPATH="$PYPATH" exec "\$py" -m $2 "\$@"
    fi
done
msg="Buff's app can't start: PySide6 is missing, probably after a system update. Run Buff's install.sh again to repair it (your settings are kept)."
echo "\$msg" >&2
command -v notify-send >/dev/null && notify-send "Buff" "\$msg"
exit 1
LAUNCH
    chmod +x "$BIN/$1"
}
launcher buff-setup buff.ui
rm -f "$BIN/buff"  # was a link to buff-setup
cat > "$BIN/buff" <<CLI
#!/bin/sh
# buff: open the app; buff status / buff profile ... work without the app's PySide6.
if [ \$# -gt 0 ]; then
    PYTHONPATH="$PYPATH" exec python3 -m buff.cli "\$@"
fi
exec "$BIN/buff-setup"
CLI
chmod +x "$BIN/buff"
cat > "$DATA/applications/buff.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Buff
Comment=SCUF Envision Pro V2 controller: test, settings and driver
Exec="$BIN/buff-setup"
Icon=buff
Categories=Game;Settings;
DESKTOP
# The tray icon (battery, quick profile switch), started at every login.
launcher buff-tray buff.tray
if "$APP_PY" -c 'import PySide6' 2>/dev/null; then
    mkdir -p "$CONF/autostart"
    cat > "$CONF/autostart/buff-tray.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Buff tray icon
Comment=SCUF controller battery and quick profile switch
Exec="$BIN/buff-tray"
Icon=buff
X-GNOME-Autostart-enabled=true
NoDisplay=true
DESKTOP
    if ! $UPDATE; then  # an update restarts it when it switches the driver over
        pkill -f "python.* -m buff.tray" 2>/dev/null || true
        (setsid "$BIN/buff-tray" >/dev/null 2>&1 &)
    fi
fi

echo "4/4  Driver service (starts now and at every login)"
mkdir -p "$UNITS"
cat > "$UNITS/buff.service" <<UNIT
[Unit]
Description=Buff: driver for the SCUF Envision Pro V2 controller

[Service]
Type=notify
NotifyAccess=main
# Holds the virtual pad open across driver restarts, so games never lose it.
FileDescriptorStoreMax=8
Environment="PYTHONPATH=$PYPATH"
ExecStart="$PY" -m buff.driver
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
UNIT
# Automatic updates: the timer runs often but does nothing unless the person turned them
# on in the app (Help and reports), and asks GitHub at most once a day.
cat > "$UNITS/buff-update.service" <<UNIT
[Unit]
Description=Buff: automatic update (only if switched on in the app)

[Service]
Type=oneshot
Environment="PYTHONPATH=$PYPATH"
ExecStart="$PY" -m buff.autoupdate
UNIT
cat > "$UNITS/buff-update.timer" <<UNIT
[Unit]
Description=Buff: look for an update now and then (only if switched on in the app)

[Timer]
OnStartupSec=10min
OnUnitActiveSec=1h
RandomizedDelaySec=10min

[Install]
WantedBy=timers.target
UNIT
systemctl --user daemon-reload
systemctl --user enable buff.service >/dev/null 2>&1
systemctl --user enable --now buff-update.timer >/dev/null 2>&1 || true
if $UPDATE; then
    echo "Installed Buff ${VERSION:-} beside the running one."
    exit 0
fi
# Stop then start (not restart): a restart deliberately keeps the old virtual pad, and
# after an update the pad should be made fresh. Games running now lose it for a moment.
systemctl --user stop buff.service 2>/dev/null || true
systemctl --user start buff.service
sleep 1
if ! systemctl --user is-active --quiet buff.service; then
    echo
    echo "The driver didn't start. Its log says:"
    journalctl --user -u buff.service -n 8 --no-pager -o cat || true
    exit 1
fi

echo
echo "Done. Buff's driver is running. Open the app with:  buff  (or 'Buff' in your menu)"
case ":$PATH:" in
    *":$BIN:"*) ;;
    *) echo "(The 'buff' command is in $BIN, which isn't on your PATH yet: use the menu"
       echo " entry, or log out and back in. Most systems add that folder at login.)" ;;
esac
echo "Switch the controller on (wireless or cable) and it is picked up automatically."
