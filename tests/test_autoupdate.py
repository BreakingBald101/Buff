from pathlib import Path
import io
import tarfile

import pytest

from buff import autoupdate


def _tarball(path, files):
    with tarfile.open(path, "w:gz") as t:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))


def _serve(monkeypatch, tmp_path, files):
    src = tmp_path / "release.tar.gz"
    _tarball(src, files)
    monkeypatch.setattr(autoupdate, "_asset_url",
                        lambda tag: "https://github.com/BreakingBald101/Buff/releases/x.tar.gz")

    def fake_open(req, timeout=0):
        return open(src, "rb")
    monkeypatch.setattr(autoupdate.urllib.request, "urlopen", fake_open)


def test_download_checks_it_is_the_right_buff(tmp_path, monkeypatch):
    _serve(monkeypatch, tmp_path, {"Buff-1.2.0/buff/__init__.py": '__version__ = "1.2.0"\n',
                                   "Buff-1.2.0/install.sh": "#!/bin/sh\n"})
    out = tmp_path / "out"
    out.mkdir()
    assert autoupdate.download("v1.2.0", out).name == "Buff-1.2.0"
    out2 = tmp_path / "out2"
    out2.mkdir()
    with pytest.raises(ValueError):  # GitHub said 1.3.0 but the file is 1.2.0
        autoupdate.download("v1.3.0", out2)


def test_download_refuses_files_outside_its_folder(tmp_path, monkeypatch):
    _serve(monkeypatch, tmp_path, {"../evil.sh": "rm -rf ~\n"})
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ValueError):
        autoupdate.download("v1.2.0", out)
    assert not (tmp_path / "evil.sh").exists()


def test_download_only_from_github(tmp_path, monkeypatch):
    monkeypatch.setattr(autoupdate, "_asset_url", lambda tag: "https://example.com/buff.tar.gz")
    with pytest.raises(ValueError):
        autoupdate.download("v1.2.0", tmp_path)


def test_off_by_default_and_not_for_git_copies(tmp_path, monkeypatch):
    monkeypatch.setattr(autoupdate, "ON", tmp_path / "auto-update")
    assert not autoupdate.enabled()
    assert autoupdate.run() == 0  # does nothing
    if (Path(__file__).resolve().parent.parent / ".git").exists():  # (not from a release archive)
        ok, why = autoupdate.can_update()
        assert not ok and "git" in why


def test_waits_while_someone_is_playing(monkeypatch):
    monkeypatch.setattr(autoupdate.status, "read", lambda: {"version": "1.0.0", "playing": True})
    import buff.profiles
    monkeypatch.setattr(buff.profiles, "running_appid", lambda: None)
    called = []
    monkeypatch.setattr(autoupdate.subprocess, "run", lambda *a, **k: called.append(a))
    assert autoupdate.switch_over("1.1.0") is False and not called


def _api(monkeypatch, assets):
    """GitHub's answer for a release, shaped like the real one."""
    import json

    def fake_open(req, timeout=0):
        body = {"tag_name": "v0.13.4", "assets": [
            {"name": n, "browser_download_url":
             f"https://github.com/BreakingBald101/Buff/releases/download/v0.13.4/{n}"}
            for n in assets]}
        return io.BytesIO(json.dumps(body).encode())
    monkeypatch.setattr(autoupdate.urllib.request, "urlopen", fake_open)


def test_finds_the_download_however_its_name_is_spelt(monkeypatch):
    # 0.13.4's file is "Buff-0.13.4.tar.gz"; earlier ones were "buff-0.13.3.tar.gz"
    for name in ("Buff-0.13.4.tar.gz", "buff-0.13.4.tar.gz"):
        _api(monkeypatch, ["notes.txt", name])
        assert autoupdate._asset_url("v0.13.4").endswith("/" + name)
    _api(monkeypatch, ["Buff-0.13.4.zip"])
    with pytest.raises(ValueError):
        autoupdate._asset_url("v0.13.4")


def test_stops_a_huge_download_early(tmp_path, monkeypatch):
    monkeypatch.setattr(autoupdate, "_asset_url",
                        lambda tag: "https://github.com/BreakingBald101/Buff/releases/x.tar.gz")
    read = [0]

    class Endless:
        def read(self, n=-1):
            read[0] += n
            return b"\0" * n
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(autoupdate.urllib.request, "urlopen", lambda req, timeout=0: Endless())
    with pytest.raises(ValueError, match="too big"):
        autoupdate.download("v1.2.0", tmp_path)
    assert read[0] <= autoupdate.MAX_DOWNLOAD + (1 << 16)


def test_switching_over_keeps_the_virtual_pad(monkeypatch, tmp_path):
    """A restart (systemd keeps the pad open), never a stop and start, so a game Buff
    can't spot keeps its controller."""
    monkeypatch.setattr(autoupdate.status, "read", lambda: {"version": "1.0.0", "playing": False})
    import buff.profiles
    monkeypatch.setattr(buff.profiles, "running_appid", lambda: None)
    monkeypatch.setattr(autoupdate, "notify", lambda text: None)
    monkeypatch.setattr(autoupdate.Path, "home", lambda: tmp_path)
    called = []
    def restart(args, **kwargs):
        called.append(args)
        if args[0] == "systemctl":
            assert kwargs["check"]
        monkeypatch.setattr(autoupdate.status, "read", lambda: {"version": "1.1.0"})
    monkeypatch.setattr(autoupdate.subprocess, "run", restart)
    assert autoupdate.switch_over("1.1.0") is True
    service = [a for a in called if a[0] == "systemctl"]
    assert service == [["systemctl", "--user", "restart", "buff.service"]]
