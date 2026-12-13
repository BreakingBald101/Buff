#!/bin/sh
# Buff's one-line installer: downloads the latest release and runs its install.sh.
#   curl -fsSL https://raw.githubusercontent.com/BreakingBald101/Buff/main/get-buff.sh | sh
# Prefer to look first? Download this file, read it, then run:  sh get-buff.sh
set -eu

REPO="BreakingBald101/Buff"
SRC="${XDG_DATA_HOME:-$HOME/.local/share}/buff-source"

if [ "$(id -u)" -eq 0 ]; then
    echo "Run this as your normal user, not with sudo. It asks for your password when needed."
    exit 1
fi
for tool in curl tar; do
    command -v "$tool" >/dev/null || { echo "Buff's installer needs $tool."; exit 1; }
done

release=$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null || true)
tag=$(printf '%s\n' "$release" | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -1)
# The release's own file (GitHub counts its downloads); else the tag's source archive.
asset=$(printf '%s\n' "$release" | sed -n 's/.*"browser_download_url": *"\([^"]*buff-[^"]*\.tar\.gz\)".*/\1/p' | head -1)
if [ -n "$asset" ]; then
    url="$asset"
    echo "Getting Buff $tag"
elif [ -n "$tag" ]; then
    url="https://github.com/$REPO/archive/refs/tags/$tag.tar.gz"
    echo "Getting Buff $tag"
else
    url="https://github.com/$REPO/archive/refs/heads/main.tar.gz"
    echo "Getting Buff (latest code; no release found)"
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
curl -fsSL "$url" | tar -xz -C "$tmp"
rm -rf "$SRC"
mkdir -p "$(dirname "$SRC")"
mv "$tmp"/Buff-* "$SRC"
echo "Saved in $SRC (run its install.sh again any time to repair; uninstall.sh removes Buff)"
echo
# install.sh asks questions: read them from the keyboard even when this script is piped.
if (exec </dev/tty) 2>/dev/null; then
    exec "$SRC/install.sh" </dev/tty
else
    exec "$SRC/install.sh"
fi
