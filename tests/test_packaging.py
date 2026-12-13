"""The Arch and Fedora packages and install.sh must install the same Buff."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

import buff

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "packaging"


def _srcinfo(key: str) -> list[str]:
    return re.findall(rf"^\t{key} = (.*)$", (PKG / "arch/.SRCINFO").read_text(), re.M)


def test_every_version_number_agrees():
    pyproject = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M)[1]
    pkgbuild = (PKG / "arch/PKGBUILD").read_text()
    spec = (PKG / "fedora/buff.spec").read_text()
    versions = {"buff/__init__.py": buff.__version__, "pyproject.toml": pyproject,
                "PKGBUILD": re.search(r"^pkgver=(\S+)", pkgbuild, re.M)[1],
                ".SRCINFO": _srcinfo("pkgver")[0],
                "buff.spec": re.search(r"^Version:\s+(\S+)", spec, re.M)[1]}
    assert len(set(versions.values())) == 1, versions


def test_srcinfo_matches_pkgbuild():
    """The AUR shows .SRCINFO; makepkg uses PKGBUILD: they mustn't disagree."""
    pkgbuild = (PKG / "arch/PKGBUILD").read_text()
    # (SKIP between tagging a release and filling in its checksum, before the AUR upload)
    assert _srcinfo("sha256sums") == re.findall(r"sha256sums=\('([0-9a-f]+|SKIP)'\)", pkgbuild)
    out = subprocess.run(["bash", "-c", 'source "$1"; printf "%s\\n" "${optdepends[@]}"', "_",
                          str(PKG / "arch/PKGBUILD")], capture_output=True, text=True, check=True)
    assert _srcinfo("optdepends") == out.stdout.splitlines()


MACROS = {"%{_bindir}": "/usr/bin", "%{_userunitdir}": "/usr/lib/systemd/user",
          "%{_udevrulesdir}": "/usr/lib/udev/rules.d", "%{_datadir}": "/usr/share",
          "%{_sysconfdir}": "/etc", "%{_userpresetdir}": "/usr/lib/systemd/user-preset"}


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs sh")
def test_fedora_file_list_matches_what_is_installed(tmp_path):
    subprocess.run(["sh", str(PKG / "files/install-files.sh"), str(ROOT), str(tmp_path)],
                   check=True)
    installed = {"/" + str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if p.is_file()}
    installed.discard("/usr/share/licenses/buff/LICENSE")  # the spec's %license puts it there
    spec = (PKG / "fedora/buff.spec").read_text()
    files = spec.split("%files", 1)[1].split("%changelog", 1)[0]
    listed = []
    for line in files.splitlines():
        line = re.sub(r"^%(config\(noreplace\)|doc|license)\s+", "", line.strip())
        if not line.startswith(("/", "%{")):
            continue
        for macro, path in MACROS.items():
            line = line.replace(macro, path)
        listed.append(line)
    made_by_spec = {"/usr/lib/systemd/user-preset/80-buff.preset"}  # written in %install
    uncovered = {f for f in installed if not any(f == p or f.startswith(p + "/") for p in listed)}
    assert not uncovered, f"installed but not in %files: {sorted(uncovered)}"
    missing = [p for p in listed if p not in made_by_spec
               and not any(f == p or f.startswith(p + "/") for f in installed)]
    assert not missing, f"in %files but not installed: {missing}"


def _unit_settings(text: str) -> dict[str, str]:
    keep = ("Type", "NotifyAccess", "FileDescriptorStoreMax", "Restart", "RestartSec", "WantedBy")
    return dict(m for m in re.findall(r"^(\w+)=(.*)$", text, re.M) if m[0] in keep)


def test_packaged_service_matches_the_installers():
    install = (ROOT / "install.sh").read_text()
    made = install.split('cat > "$UNITS/buff.service" <<UNIT', 1)[1].split("\nUNIT\n", 1)[0]
    packaged = (PKG / "files/buff.service").read_text()
    assert _unit_settings(made) == _unit_settings(packaged)
    assert len(_unit_settings(made)) == 6
