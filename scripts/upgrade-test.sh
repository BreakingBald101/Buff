#!/bin/bash
# Does an update reach people? In a clean Fedora container (podman), install a released
# Buff, then let ITS OWN updater update to this working copy, the way everyone gets a
# new version. Only GitHub's answers are faked; nothing on this computer changes.
#
#   scripts/upgrade-test.sh            from the latest release on GitHub
#   scripts/upgrade-test.sh v0.13.5    from a given release tag
set -euo pipefail
cd "$(dirname "$0")/.."
FROM="${1:-$(git describe --tags --abbrev=0)}"
NEXT="9.9.9"  # the version the working copy pretends to be, so it's always newer
IMAGE="${IMAGE:-registry.fedoraproject.org/fedora:44}"
command -v podman >/dev/null || { echo "needs podman"; exit 1; }
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT
git archive --prefix="Buff-${FROM#v}/" -o "$W/from.tar.gz" "$FROM"
mkdir "$W/next"
git ls-files -z | tar --null -T - -cf - | tar -x -C "$W/next"  # the working copy (tracked files, with any uncommitted changes)
mv "$W/next" "$W/Buff-$NEXT"
sed -i "s/^__version__ = .*/__version__ = \"$NEXT\"/" "$W/Buff-$NEXT/buff/__init__.py"
tar -C "$W" -czf "$W/next.tar.gz" "Buff-$NEXT"
rm -rf "${W:?}/Buff-$NEXT"
cat > "$W/inside.sh" <<'EOF'
set -e
mkdir -p ~/fake
printf '#!/bin/sh\necho "$@" >> "$HOME/systemctl.log"\nexit 0\n' > ~/fake/systemctl
printf '#!/bin/sh\nexit 0\n' > ~/fake/pkill
chmod +x ~/fake/*
export PATH="$HOME/fake:$PATH"
cd ~ && tar xzf /w/from.tar.gz && cd Buff-*
yes | bash install.sh > ~/install.log 2>&1 || { tail -30 ~/install.log; exit 1; }
cd ~ && rm -rf Buff-*
unit=~/.config/systemd/user/buff.service
PY=$(sed -n 's/^ExecStart="\{0,1\}\([^" ]*\)"\{0,1\} -m buff.driver.*/\1/p' $unit)
PP=$(sed -n 's/^Environment="\{0,1\}PYTHONPATH=\([^"]*\)"\{0,1\}$/\1/p' $unit)
echo "installed: $(readlink ~/.local/share/buff/versions/current)"
PYTHONPATH="$PP" "$PY" - "$NEXT" <<'PY'
import sys, urllib.request
from buff import autoupdate, updates, status, __version__
nxt = sys.argv[1]
print("its updater:", __version__)
status.write({"version": __version__})
autoupdate.set_enabled(True)
updates.latest = lambda *a, **k: "v" + nxt
autoupdate._asset_url = lambda tag: f"https://github.com/x/releases/download/{tag}/buff-{nxt}.tar.gz"
urllib.request.urlopen = lambda req, timeout=None: open("/w/next.tar.gz", "rb")
autoupdate.idle = lambda: True
autoupdate.run()
PY
now=$(readlink ~/.local/share/buff/versions/current)
echo "now: $now"
[ "$now" = "$NEXT" ] || { echo "FAIL: not updated"; exit 1; }
grep -q "versions/$NEXT" $unit || { echo "FAIL: the service still points at the old version"; exit 1; }
grep -q "restart buff.service" ~/systemctl.log || { echo "FAIL: the driver wasn't restarted"; exit 1; }
PP=$(sed -n 's/^Environment="\{0,1\}PYTHONPATH=\([^"]*\)"\{0,1\}$/\1/p' $unit)
cd / && PYTHONPATH="$PP" "$PY" -c "import buff.driver, buff.autoupdate, buff.tray; print('new code loads')"
echo "PASS: $(ls ~/.local/share/buff/versions | tr '\n' ' ')"
EOF
chmod -R a+rX "$W"  # the container's test user reads it
podman run --rm -v "$W:/w:ro,Z" -e NEXT="$NEXT" "$IMAGE" bash -c '
dnf -q -y install python3-pyside6 sudo systemd-udev systemd tar gzip procps-ng util-linux >/dev/null 2>&1
useradd -m tester && echo "tester ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/t
printf "auth sufficient pam_permit.so\naccount sufficient pam_permit.so\nsession optional pam_permit.so\n" > /etc/pam.d/sudo
mkdir -p /run/user/1000 && chown tester /run/user/1000
runuser -l tester -c "XDG_RUNTIME_DIR=/run/user/1000 NEXT=$NEXT bash /w/inside.sh"'
