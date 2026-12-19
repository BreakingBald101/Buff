"""Stage the current source in cached Linux images, offline and without devices."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

IMAGES = ["localhost/buff-test-fedora:latest", "registry.fedoraproject.org/fedora:44",
          "docker.io/library/ubuntu:22.04", "docker.io/library/ubuntu:24.04",
          "docker.io/library/debian:13", "docker.io/library/archlinux:latest"]
CHECK = """
set -eu
cd /src
. /etc/os-release
echo "$PRETTY_NAME"
bash -n install.sh
bash -n uninstall.sh
sh packaging/files/install-files.sh . /tmp/pkg
test -x /tmp/pkg/usr/bin/buff
cd /tmp/pkg/usr/share/buff
test -s buff/driver.py
set -- buff/sounds/*.wav
test "$#" -ge 12
echo "package staged"
if command -v python3 >/dev/null; then
    python3 -c 'from buff import tuning; assert not tuning.Config().flick'
    echo "config imported"
fi
"""
if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as folder:
        for part in ("buff", "packaging/files", "udev"):
            shutil.copytree(root / part, Path(folder) / part,
                            ignore=shutil.ignore_patterns("__pycache__", ".*"))
        for part in ("install.sh", "uninstall.sh", "LICENSE"):
            shutil.copy(root / part, folder)
        failed = []
        for image in sys.argv[1:] or IMAGES:
            if subprocess.run(["podman", "run", "--rm", "--pull=never", "--network=none",
                               "-v", folder + ":/src:ro,Z", "--entrypoint", "/bin/bash",
                               image, "-ec", CHECK]).returncode:
                failed.append(image)
        if failed:
            sys.exit("Failed: " + ", ".join(failed))
