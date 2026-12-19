"""Volume holds use driver ticks even when a stationary pad sends no more packets."""
import pytest

from buff import driver, report, tuning
from test_driver import _session_with, FakeUI, VirtualPad


def session(monkeypatch, steps):
    s = _session_with(tuning.Config(buttons={"PADDLE_L1": "audio:up", "PADDLE_R1": "audio:down"}))
    s.pad, s.kbd, s.soft = VirtualPad(FakeUI()), None, True
    monkeypatch.setattr(s, "menu_button", lambda: "G1")
    monkeypatch.setattr(driver, "_global", lambda *_: "none")
    monkeypatch.setattr(driver.audio, "nudge_volume", steps.append)
    monkeypatch.setattr(driver.audio, "volume_jobs", lambda fn: fn())
    return s


def press(s, keys, t):
    s.state = report.State(pressed=set(keys))
    s.own_jobs(s.state)
    s.player_shortcuts(s.state)
    s.render(t)


@pytest.mark.parametrize("keys,step", [
    (["G2"], -1), (["G3"], 1), (["PROFILE", "DDOWN"], -1), (["PROFILE", "DUP"], 1),
    (["PADDLE_L1"], 1), (["PADDLE_R1"], -1)])
def test_tap_hold_release(monkeypatch, keys, step):
    steps = []
    s = session(monkeypatch, steps)
    press(s, keys, 0)
    press(s, [], .08)
    s.render(.9)
    assert steps == [step]
    press(s, keys, 1)
    assert s.busy()
    for i in range(1, 40):
        press(s, keys, 1 + i / 100)
    assert steps == [step] * 2
    for t in (1.41, 1.42, 1.52, 1.63):
        s.render(t)
    assert steps == [step] * 5
    press(s, [], 1.8)
    s.render(10)
    assert steps == [step] * 5 and not s.busy()


def test_slow_audio_drops_queued_repeat_on_release(monkeypatch):
    steps, queued = [], []
    s = session(monkeypatch, steps)
    monkeypatch.setattr(driver.audio, "volume_jobs", queued.append)
    press(s, ["G3"], 0)
    queued.pop()()
    for i in range(1, 300):
        s.render(i * .1)
    assert len(queued) == 1
    press(s, [], 30)
    queued.pop()()
    assert steps == [1]


def test_mute_does_not_repeat(monkeypatch):
    calls = []
    s = session(monkeypatch, calls)
    s.audio_action = calls.append
    press(s, ["G4"], 0)
    s.render(1)
    press(s, ["G4"], 2)
    assert calls == ["audio:mute"]
