"""Run with dbus-run-session. Private PipeWire graph, no real audio devices or calls."""
import array
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time


def simulate(tmp):
    os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_RUNTIME_DIR=tmp, XDG_STATE_HOME=tmp,
                      PIPEWIRE_RUNTIME_DIR=tmp, PIPEWIRE_REMOTE="pipewire-0",
                      PULSE_SERVER="unix:" + tmp + "/pulse/native")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from buff import audio, audio_tools as tools, micfilter as m
    jobs = []

    def start(*args, **kwargs):
        jobs.append(sp.Popen(args, stderr=sp.DEVNULL, **kwargs))
        return jobs[-1]

    def module(kind, *args):
        sp.check_output(["pactl", "load-module", "module-" + kind, *args])

    try:
        for args in (["pipewire"], ["wireplumber", "-p", "policy"], ["pipewire-pulse"]):
            start(*args)
            time.sleep(.4)
        assert set(audio._names("sinks")) <= {"auto_null"}
        assert all(n.endswith(".monitor") for n in audio._names("sources"))
        for name in ("game_out", "test_input", m.MIX):
            module("null-sink", "sink_name=" + name)
        for name, master in (("test_mic", "test_input"), (m.NODE, m.MIX)):
            module("remap-source", "master=" + master + ".monitor", "source_name=" + name,
                   "channel_map=mono")
        time.sleep(.3)
        audio.set_defaults("game_out", "test_mic")
        captures = []
        for app in ("Discord", "Steam"):
            f = tempfile.TemporaryFile()
            captures.append(f)
            start("parec", "--client-name=" + app, "--latency-msec=20", "--raw", "--rate=16000",
                  "--channels=1", "--format=s16le", stdout=f)
        for app in ("Game", "Discord"):
            start("pacat", "--client-name=" + app, "--playback", "--raw", "-d", "game_out",
                  stdin=open("/dev/zero", "rb"))
        time.sleep(.4)
        levels = tools.streams()
        clients, available = tools.inputs()
        print("playback", len(levels), "capture", len(clients), "Buff mic", available, flush=True)
        assert available and len(clients) == 2 and len(levels) == 2
        game = next(k for k in levels if k[2] == "Game")
        chat = next(k for k in levels if k[2] == "Discord")
        for amount in (.5, -.5, 0):
            assert tools.balance(levels, game, chat, amount)
            time.sleep(.1)
            current = tools.streams()
            for key, scale in ((game, 1 - max(0, amount)), (chat, 1 + min(0, amount))):
                assert abs(current[key][0] - levels[key][0] * scale) < 3
        print("balance and restore OK", flush=True)
        for key in clients:
            assert tools.route_input(key)
        time.sleep(.25)
        assert list(tools.inputs()[0].values()) == [m.DESCRIPTION] * 2
        assert m.play("Buff - Ready.wav", None, to_mic=True)
        time.sleep(.2)
        def peaks(offsets):
            return [max(map(abs, array.array("h", os.pread(f.fileno(), 500000, at))), default=0)
                    for f, at in zip(captures, offsets)]

        assert min(peaks([0, 0])) > 100
        print("both simulated voice clients received soundboard", flush=True)
        assert audio.move_streams(m.NODE, "test_mic", "source") == 2
        audio.set_defaults(None, m.NODE)
        time.sleep(.3)
        assert list(tools.inputs()[0].values()).count(m.DESCRIPTION) == 2
        for voice in (["off", "deep", "high", "off"] if m.voices_available() else ["off"]):
            conf = Path(tmp) / "filter.conf"
            conf.write_text(m.config("test_mic", False, voice))
            chain = start("pipewire", "-c", str(conf))
            time.sleep(.4)
            assert chain.poll() is None
            offsets = [os.fstat(f.fileno()).st_size for f in captures]
            assert m.play("Buff - Ready.wav", "test_input", to_mic=False)
            time.sleep(.3)
            levels = peaks(offsets)
            print("synthetic mic", voice, levels, flush=True)
            assert min(levels) > 100
            chain.terminate()
            chain.wait(timeout=2)
        audio.set_defaults(None, "test_mic")
        time.sleep(.35)
        after, _ = tools.inputs()
        assert clients.keys() == after.keys() and all(v != m.DESCRIPTION for v in after.values())
        print("default mic restored on both streams", flush=True)
    finally:
        for j in reversed(jobs):
            j.terminate()
            j.wait(timeout=3)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        simulate(tmp)
