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
    ok, why = autoupdate.can_update()  # this test runs from a git folder
    assert not ok and "git" in why


def test_waits_while_someone_is_playing(monkeypatch):
    monkeypatch.setattr(autoupdate.status, "read", lambda: {"version": "1.0.0", "playing": True})
    import buff.profiles
    monkeypatch.setattr(buff.profiles, "running_appid", lambda: None)
    called = []
    monkeypatch.setattr(autoupdate.subprocess, "run", lambda *a, **k: called.append(a))
    assert autoupdate.switch_over("1.1.0") is False and not called
