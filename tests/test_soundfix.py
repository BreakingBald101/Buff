"""A headset the sound system lost comes back by itself; Fix my sound does the rest."""
from types import SimpleNamespace

import pytest

from buff import audio, driver, micfilter, quickmenu, soundfix, status, tuning

BASE = "usb-Scuf_Gaming_Pad-00"
CARD, OUT, MIC = f"alsa_card.{BASE}", f"alsa_output.{BASE}.analog-stereo", f"alsa_input.{BASE}.mono-fallback"
BOTH, SOUND, OFF = "output:analog-stereo+input:mono-fallback", "output:analog-stereo", "off"
MODES = {OFF: (0, 0, 0), BOTH: (1, 1, 6501), SOUND: (1, 0, 6500), "pro-audio": (1, 1, 1)}


class Sound:
    """A sound system whose card can lose its output and mic, as the real one does: only
    switching the card off and on brings them back."""

    def __init__(self, mode=BOTH, lost=False, broken_for=0):
        self.mode, self.lost, self.broken_for = mode, lost, broken_for
        self.ran, self.defaults, self.streams = [], ("speakers", "desk_mic"), {"sink-inputs": [], "source-outputs": []}

    def names(self, kind):
        sinks, sources, _ = MODES[self.mode]
        if self.lost:
            sinks = sources = 0
        return {"sinks": ["speakers"] + [OUT] * sinks, "sources": ["desk_mic", "buff_mic"] + [MIC] * sources}[kind]

    def run(self, *args, **_kw):
        self.ran.append(args[1:])
        if args[1:] == ("list", "cards"):
            rows = "".join(f"\t\t{p}: A name (sinks: {a}, sources: {b}, priority: {c}, available: yes)\n"
                           for p, (a, b, c) in MODES.items())
            return (f"Card #1\n\tName: {CARD}\n\tProfiles:\n{rows}\tActive Profile: {self.mode}\n"
                    f"Card #2\n\tName: alsa_card.pci\n\tProfiles:\n\t\toff: Off (sinks: 0, sources: 0, "
                    f"priority: 0, available: yes)\n\tActive Profile: off\n")
        if args[1] == "set-card-profile":
            if args[3] != self.mode and args[3] != OFF:
                self.lost, self.broken_for = self.broken_for > 0, self.broken_for - 1
            self.mode = args[3]
        return ""

    def modes_set(self):
        return [a[2] for a in self.ran if a[0] == "set-card-profile"]


@pytest.fixture
def world(monkeypatch):
    def make(chosen=("speakers", "desk_mic"), **kw):
        s = Sound(**kw)
        monkeypatch.setattr(audio, "_run", s.run)
        monkeypatch.setattr(audio, "_names", s.names)
        monkeypatch.setattr(audio, "_list", lambda kind: s.streams.get(kind, []))
        monkeypatch.setattr(audio, "_chosen_before", lambda k: [chosen[k == "source"]])
        monkeypatch.setattr(audio, "set_defaults", lambda o, m: setattr(
            s, "defaults", (o or s.defaults[0], m or s.defaults[1])))
        s.said, s.time = [], 0.0
        s.repair = soundfix.Repair()
        s.check = lambda wants=True: s.repair.check(wants, s.said.append, lambda: s.time, lambda _t: None)
        return s
    return make


def test_a_lost_headset_comes_back_in_the_mode_it_was_in(world):
    s = world(chosen=(OUT, "buff_mic"), mode=SOUND, lost=True)
    assert s.check(wants=False)
    assert s.modes_set() == [OFF, SOUND] and s.defaults == (OUT, "buff_mic")
    assert len(s.said) == 1 and "brought it back" in s.said[0]


def test_an_output_picked_on_purpose_stays(world):
    s = world(lost=True)  # (the speakers were chosen)
    assert s.check() and s.defaults == ("speakers", "desk_mic")


@pytest.mark.parametrize("mode", [BOTH, OFF, "pro-audio"])
def test_a_working_or_switched_off_headset_is_left_alone(world, mode):
    s = world(mode=mode)
    assert not s.check() and not s.modes_set() and not s.said


def test_only_a_few_tries_and_one_message(world):
    s = world(lost=True, broken_for=99)
    for _ in range(40):
        s.check()
        s.time += 5
    assert s.modes_set() == [OFF, BOTH] * 3 and len(s.said) == 1 and "couldn't" in s.said[0]


def test_starting_up_is_not_a_failure(world):
    s = world(lost=True)
    s.repair.check(True, s.said.append, lambda: 0.0, lambda _t: setattr(s, "lost", False))
    assert not s.modes_set() and not s.said


def test_sound_without_a_mic_is_said_once_and_kept(world):
    s = world(mode=SOUND)
    s.check(), s.check()
    assert len(s.said) == 1 and "no mic" in s.said[0] and not s.modes_set()
    quiet = world(mode=SOUND)
    quiet.check(wants=False)
    assert not quiet.said


def _fix(s, monkeypatch, **state):
    monkeypatch.setattr(micfilter, "running", lambda: True)
    monkeypatch.setattr(micfilter, "connected", lambda mic: True)
    monkeypatch.setattr(audio, "volume", lambda kind, name: state.get("volume", 80))
    monkeypatch.setattr(audio, "muted", lambda kind, name: state.get("mic_muted", False))
    return soundfix.fix(lambda: None, lambda _t: None)


def test_fix_my_sound(world, monkeypatch):
    s = world(mode=SOUND, lost=True, broken_for=1)  # fails once more, then comes back
    def stream(i, name, **kw):
        return {"index": i, "volume": {"mono": {"value_percent": "50%"}}, "properties": {"application.name": name}} | kw
    s.streams = {"sink-inputs": [stream(1, "A Game"), stream(2, "WEBRTC VoiceEngine", mute=True), stream(3, "Spotify"), stream(6, "A Game", sink=7)],
                 "sinks": [{"name": OUT, "index": 7}],  # (6 is there already)
                 "source-outputs": [stream(4, "WEBRTC VoiceEngine"), stream(5, "OBS")]}
    worked, message = _fix(s, monkeypatch, volume=0)
    assert worked and "game, chat and mic" in message
    assert s.mode == BOTH and s.defaults == (OUT, "buff_mic")
    moved = [a for a in s.ran if a[0].startswith("move-")]
    assert moved == [("move-sink-input", "1", OUT), ("move-sink-input", "2", OUT), ("move-source-output", "4", "buff_mic")]
    assert ("set-sink-input-mute", "2", "0") in s.ran and ("set-sink-volume", OUT, "40%") in s.ran


def test_fix_my_sound_never_unmutes_the_mic(world, monkeypatch):
    s = world()
    worked, message = _fix(s, monkeypatch, mic_muted=True)
    assert worked and "mic is muted" in message and not [a for a in s.ran if a[0] == "set-source-mute"]


def test_fix_my_sound_says_when_it_cant(world, monkeypatch):
    worked, message = _fix(world(broken_for=99, lost=True), monkeypatch)
    assert not worked and "off and on" in message


def _session(**kw):
    job = object()
    return SimpleNamespace(monitor_job=job, sound_lead=lambda: True, headset_there=lambda: kw.get("plugged", True),
                           cfg=tuning.Config(chat_mic=True, sidetone=0)), job


def test_buff_mic_that_lost_its_mic_is_connected_again(monkeypatch):
    session, job = _session()
    linked, calls = [False], []
    monkeypatch.setattr(micfilter, "running", lambda: True)
    monkeypatch.setattr(micfilter, "mixer_ready", lambda: True)
    monkeypatch.setattr(micfilter, "connected", lambda mic: linked[0])
    monkeypatch.setattr(audio, "source", lambda *a: MIC)
    monkeypatch.setattr(audio, "_names", lambda kind: ["buff_mic"])
    monkeypatch.setattr(driver.time, "sleep", lambda s: None)
    monkeypatch.setattr(driver, "apply_mic_filter", lambda cfg, repair: calls.append(repair))
    driver.recover_mic(session, job)
    assert calls == [True]
    linked[0] = True
    driver.recover_mic(session, job)
    assert calls == [True]


def test_connected_means_listening_to_that_mic(monkeypatch):
    streams = [{"source": 9, "properties": {"node.name": "buff_mic_in"}}]
    monkeypatch.setattr(audio, "_list", lambda kind: [{"name": MIC, "index": 9}, {"name": "x", "index": 3}]
                        if kind == "sources" else streams)
    assert micfilter.connected(MIC) and not micfilter.connected("x") and not micfilter.connected(None)
    streams.clear()
    assert not micfilter.connected(MIC)


def test_no_repair_without_a_headset_plugged_in(monkeypatch):
    session, job = _session(plugged=False)
    monkeypatch.setattr(driver.REPAIR, "check", lambda *a: pytest.fail("looked"))
    monkeypatch.setattr(driver, "recover_mic", lambda s, j: None)
    driver.recover_sound(session, job)
    said = []
    monkeypatch.setattr(driver, "tell", said.append)
    monkeypatch.setattr(soundfix, "fix", lambda *a: pytest.fail("fixed"))
    driver.fix_sound(session), driver.fix_sound(None)
    assert "Plug your headset" in said[0] and "Turn the controller on" in said[1]


def test_what_wakes_the_repair():
    for line in ("Event 'remove' on source #5", "Event 'new' on sink #5", "Event 'change' on card #5"):
        assert audio.wakes_repair(line)
    for line in ("Event 'change' on sink #5", "Event 'new' on sink-input #5", "Event 'new' on source-output #5"):
        assert not audio.wakes_repair(line)


def test_the_menu_asks_the_driver(tmp_path, monkeypatch):
    monkeypatch.setattr(status, "FIX_SOUND_PATH", tmp_path / "fix")
    m = quickmenu.Menu(tmp_path / "page")
    m.go("sound")
    m.row = m.ROWS.index("fix_sound")
    m.press("right")
    assert not status.FIX_SOUND_PATH.exists()
    m.press("a")
    assert status.FIX_SOUND_PATH.exists() and "Fixing" in m.message


def test_the_driver_takes_the_menus_request(monkeypatch, tmp_path):
    from test_driver import run_players
    path, asked, looked = tmp_path / "fix", [], []
    path.touch()  # left from before the driver started: not done now
    monkeypatch.setattr(status, "FIX_SOUND_PATH", path)
    monkeypatch.setattr(audio, "serial", lambda fn, wait=0: fn())
    monkeypatch.setattr(driver, "fix_sound", lambda s: asked.append(s))
    monkeypatch.setattr(driver, "recover_sound", lambda s, job: (looked.append(s), path.touch()))
    _seen, made, *_ = run_players(monkeypatch, {}, look_at=99, stop_at=25)
    session = made["/dev/hidrawA"]
    assert looked and asked == [session] * len(looked) and not path.exists()
