"""Staying awake while the headset is in use: a call, a video, music."""

import io
import struct

from buff import audio, awake, tuning
from tests.test_driver import TimerCommands, _session_with


class Recording:
    """A fake parec: the chunks it gives, then the end."""

    def __init__(self, *peaks):
        data = b"".join(struct.pack("<h", int(p * 32767)) * (awake.CHUNK // 2) for p in peaks)
        self.stdout = io.BytesIO(data)
        self.stopped = False

    def poll(self):
        return 0 if self.stopped else None

    def terminate(self):
        self.stopped = True

    def wait(self, timeout=None):
        return 0


def _watch(playing, recording=None, clock=None):
    t = clock or [100.0]
    made = []

    def recorder(headset):
        made.append(headset)
        return recording

    w = awake.HeadsetWatch(clock=lambda: t[0], use=lambda headset: playing[0],
                           recorder=recorder, find=lambda node: "headset",
                           start=lambda fn, *a: fn(*a))  # threads run at once in tests
    return w, t, made


def test_a_call_counts_even_when_nobody_talks():
    w, t, made = _watch([(True, False)])
    w.tick(t[0], "hidraw5")
    assert w.in_use(t[0]) and made == []  # nothing to listen to: a call is enough


def test_other_sound_counts_only_when_something_is_heard():
    w, t, made = _watch([(False, True)], Recording(0.0, 0.0))  # a game in a silent menu
    w.tick(t[0], "hidraw5")
    assert made == ["headset"] and not w.in_use(t[0])
    w2, t2, _ = _watch([(False, True)], Recording(0.0, 0.3))  # a video playing
    w2.tick(t2[0], "hidraw5")
    assert w2.in_use(t2[0])
    t2[0] += awake.SOUND_COUNTS + 1
    assert not w2.in_use(t2[0]) and w2.unused_for(t2[0]) > awake.SOUND_COUNTS


def test_listening_stops_when_nothing_plays():
    rec = Recording()
    playing = [(False, True)]
    w, t, made = _watch(playing, rec)
    w.tick(t[0], "hidraw5")
    assert w.proc is rec
    playing[0] = (False, False)
    t[0] += awake.CHECK_EVERY
    w.tick(t[0], "hidraw5")
    assert rec.stopped and w.proc is None
    assert w.unused_for(t[0]) == float("inf")


def test_looks_at_most_every_few_seconds():
    looks = []
    w = awake.HeadsetWatch(clock=lambda: 0.0, use=lambda h: looks.append(h) or (False, False),
                           find=lambda node: "headset", start=lambda fn, *a: fn(*a))
    for now in (0.0, 1.0, 4.9, 5.0):
        w.tick(now, "x")
    assert len(looks) == 2


def test_headset_use_tells_calls_from_other_sound_and_skips_buffs_own(monkeypatch):
    sinks = [{"index": 1, "name": "headset"}, {"index": 2, "name": "speakers"},
             {"index": 3, "name": "buff_eq"}]

    def stream(sink, name, corked=False, **props):
        return {"index": 9, "sink": sink, "corked": corked,
                "properties": {"application.name": name, **props}}

    streams = []
    monkeypatch.setattr(audio, "_list", lambda kind: sinks if kind == "sinks" else streams)
    streams[:] = [stream(1, None, **{"node.name": "output.loopback-1", "media.name": "buff-sidetone"})]
    assert audio.headset_use("headset") == (False, False)  # Buff's own sidetone
    streams[:] = [stream(1, "Brave", corked=True)]
    assert audio.headset_use("headset") == (False, False)  # a paused video
    streams[:] = [stream(2, "Firefox")]
    assert audio.headset_use("headset") == (False, False)  # on the speakers
    streams[:] = [stream(1, "Brave")]
    assert audio.headset_use("headset") == (False, True)
    streams[:] = [stream(3, "WEBRTC VoiceEngine")]  # a call, through Buff's equalizer
    assert audio.headset_use("headset") == (True, False)


class AwakeCommands(TimerCommands):
    def set_sleep(self, minutes, soft=False):
        self.set_sleep_ms(minutes is not None, (minutes or 0) * 60000, soft)


class FakeWatch:
    def __init__(self):
        self.used_at, self.stopped = None, False

    def tick(self, now, node):
        pass

    def stop(self):
        self.stopped = True

    def in_use(self, now):
        return self.used_at is not None and now - self.used_at < awake.SOUND_COUNTS

    def unused_for(self, now):
        return float("inf") if self.used_at is None else now - self.used_at


def _session(**cfg):
    s = _session_with(tuning.Config(sleep=15, **cfg))
    s.kind, s.commands = "wireless", AwakeCommands(on=True, ms=15 * 60000)
    s.last_input = -100.0  # put down
    s.headset_watch = FakeWatch()
    return s


def test_in_a_call_it_stays_awake_and_sleeps_again_after_the_call():
    s = _session()
    s.keep_awake(10.0)
    assert s.commands.timer == (True, 15 * 60000)  # nothing playing: the usual timer
    s.headset_watch.used_at = 20.0
    s.keep_awake(20.0)
    assert s.commands.timer[0] is False and s.awake_hold  # never sleeps meanwhile
    s.keep_awake(20.0 + 14 * 60)  # 14 min after the call ended: still held
    assert s.awake_hold
    s.keep_awake(20.0 + 15 * 60)  # 15 min unused: the usual timer is back
    assert s.commands.timer == (True, 15 * 60000) and not s.awake_hold


def test_the_timer_is_never_changed_mid_play():
    """Each change is a few questions to the controller: each stalls the sticks."""
    s = _session()
    s.headset_watch.used_at = 50.0
    s.last_input = 49.5  # sticks moving
    s.keep_awake(50.0)
    assert s.commands.log == [] and not getattr(s, "awake_hold", False)
    s.keep_awake(52.0)  # put down 2.5 s ago: now
    assert s.awake_hold


def test_applying_the_settings_keeps_it_awake_while_held():
    s = _session()
    s.headset_watch.used_at = 20.0
    s.keep_awake(20.0)
    s.apply_sleep()  # (the settings reloaded, or the controller reconnected)
    assert s.commands.timer[0] is False


def test_switched_off_or_not_its_job_it_lets_go_and_puts_the_timer_back():
    s = _session()
    s.headset_watch.used_at = 20.0
    s.keep_awake(20.0)
    watch = s.headset_watch
    s.cfg = tuning.Config(sleep=15, awake_with_sound=False)
    s.keep_awake(21.0)
    assert watch.stopped and s.headset_watch is None
    assert s.commands.timer == (True, 15 * 60000) and not s.awake_hold


def test_it_does_nothing_without_a_sleep_timer_or_on_the_cable():
    for s in (_session_with(tuning.Config(sleep=-1)), _session_with(tuning.Config(sleep=0))):
        s.kind, s.commands, s.last_input = "wireless", AwakeCommands(), -100.0
        s.keep_awake(10.0)
        assert getattr(s, "headset_watch", None) is None and s.commands.log == []
    s = _session()
    s.kind = "wired"
    s.headset_watch.used_at = 10.0
    s.keep_awake(10.0)
    assert s.commands.log == []


def test_the_setting_is_read_written_and_checked(tmp_path):
    assert tuning.Config().awake_with_sound is True
    assert "\nawake_with_sound = true" in tuning.DEFAULT_TEXT
    path = tmp_path / "config.toml"
    path.write_text("[power]\nsleep = 15\nawake_with_sound = false\n")
    c = tuning.load(path)
    assert c.awake_with_sound is False and c.sleep == 15
    assert "awake_with_sound = false" in tuning.render(c)
    path.write_text("[power]\nsleep = 15\n")  # an older file, without it
    assert tuning.load(path).awake_with_sound is True
    path.write_text('[power]\nawake_with_sound = "yes"\n')
    c = tuning.load(path)
    assert c.awake_with_sound is True and any("awake_with_sound" in p for p in c.problems)
