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
# The release's own file (GitHub counts its downloads), spelt buff-... or Buff-...;
# else the tag's source archive.
asset=$(printf '%s\n' "$release" | sed -n 's/.*"browser_download_url": *"\([^"]*\/[Bb]uff-[^"/]*\.tar\.gz\)".*/\1/p' | head -1)
if [ -z "$tag" ]; then
    # GitHub's API allows 60 questions an hour per address (shared networks run out):
    # the website's "latest release" page names the tag too, without that limit.
    latest=$(curl -fsSLI -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest" 2>/dev/null || true)
    case "$latest" in
        */releases/tag/*) tag=${latest##*/} ;;
    esac
fi
if [ -n "$asset" ]; then
    url="$asset"
elif [ -n "$tag" ]; then
    url="https://github.com/$REPO/archive/refs/tags/$tag.tar.gz"
else
    echo "Couldn't find Buff's latest release on GitHub (no connection, or GitHub is busy)."
    echo "Try again in a few minutes, or download it from https://github.com/$REPO/releases"
    exit 1
fi
echo "Getting Buff $tag"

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
