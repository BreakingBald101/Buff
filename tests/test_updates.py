from buff import updates


def test_version_comparison():
    assert updates.newer("v1.0.0", "0.9.0")
    assert updates.newer("0.9.1", "0.9.0")
    assert not updates.newer("v0.9.0", "0.9.0")
    assert not updates.newer("0.8.5", "0.9.0")
    assert updates.newer("v0.10.0", "0.9.0")  # numbers, not text


def test_checks_at_most_daily_and_can_be_off(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "CACHE", tmp_path / "update.json")
    monkeypatch.setattr(updates, "OFF", tmp_path / "off")
    calls = []

    def fetch():
        calls.append(1)
        return "v9.0.0"
    assert updates.latest(fetch, now=1000) == "v9.0.0"
    assert updates.latest(fetch, now=2000) == "v9.0.0" and len(calls) == 1  # cached
    assert updates.latest(fetch, now=1000 + updates.DAY + 1) and len(calls) == 2
    updates.set_enabled(False)
    assert updates.latest(fetch, now=10**9) is None and len(calls) == 2
    updates.set_enabled(True)

    def offline():
        raise OSError("no network")
    monkeypatch.setattr(updates, "CACHE", tmp_path / "other.json")
    assert updates.latest(offline, now=5) is None  # quietly


def test_sponsor_link_appears_only_once_set_up(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "SPONSOR_CACHE", tmp_path / "s.json")
    monkeypatch.setattr(updates, "OFF", tmp_path / "off")

    def missing():
        raise OSError("404")
    assert updates.sponsor_page(missing, now=1) is None
    monkeypatch.setattr(updates, "SPONSOR_CACHE", tmp_path / "s2.json")
    text = "# How to support Buff\ngithub: [BreakingBald101]  # GitHub Sponsors\n"
    assert updates.sponsor_page(lambda: text, now=1) == "https://github.com/sponsors/BreakingBald101"
