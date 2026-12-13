#!/bin/sh
# Shared by the Arch and Fedora packages: installs Buff into a package root.
#   install-files.sh <source folder> <package root>
set -eu
src=$1 root=$2
here=$(dirname "$0")
mkdir -p "$root/usr/share/buff"
cp -r "$src/buff" "$root/usr/share/buff/"
find "$root/usr/share/buff" -name __pycache__ -prune -exec rm -rf {} +
install -Dm755 "$here/buff" "$root/usr/bin/buff"
install -Dm755 "$here/buff-tray" "$root/usr/bin/buff-tray"
install -Dm644 "$here/buff.service" "$root/usr/lib/systemd/user/buff.service"
install -Dm644 "$src/udev/70-buff.rules" "$root/usr/lib/udev/rules.d/70-buff.rules"
install -Dm644 "$src/udev/71-buff-hide.rules" "$root/usr/lib/udev/rules.d/71-buff-hide.rules"
install -Dm644 "$src/buff/icon.svg" "$root/usr/share/icons/hicolor/scalable/apps/buff.svg"
install -Dm644 "$here/buff.desktop" "$root/usr/share/applications/buff.desktop"
install -Dm644 "$here/buff-tray.desktop" "$root/etc/xdg/autostart/buff-tray.desktop"
install -Dm644 "$src/LICENSE" "$root/usr/share/licenses/buff/LICENSE"
