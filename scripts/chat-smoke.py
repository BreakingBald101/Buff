"""Does the voice changer reach voice chats? Run with dbus-run-session.

A private PipeWire graph, no real audio devices or calls: a tone goes into a pretend mic,
two pretend chat apps record Buff Mic, and the pitch they get is measured."""
import array
import math
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
import wave


RATE = 16000
TONE = 480
# what each voice does to the tone's pitch (None: it changes the sound, not simply the pitch)
PITCH = {"off": 1, "deep": .9, "high": 1.16, "chipmunk": 1.5, "monster": .6, "custom": .75,
         "robot": None, "radio": None, "alien": None}


def loudest(samples):
    """The strongest frequency, to 5 Hz."""
    def power(hz):
        c, a, b = 2 * math.cos(2 * math.pi * hz / RATE), 0.0, 0.0
        for x in samples:
            a, b = x + c * a - b, a
        return a * a + b * b - c * a * b
    return max(range(200, 900, 5), key=power)


def simulate(tmp):
    os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_RUNTIME_DIR=tmp, XDG_STATE_HOME=tmp,
                      PIPEWIRE_RUNTIME_DIR=tmp, PIPEWIRE_REMOTE="pipewire-0",
                      PULSE_SERVER="unix:" + tmp + "/pulse/native")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from buff import audio, micfilter as m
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
        for name in ("game_out", "test_input"):
            module("null-sink", "sink_name=" + name)
        module("remap-source", "master=test_input.monitor", "source_name=test_mic", "channel_map=mono")
        assert m.load_mixer() and m.mixer_ready()
        time.sleep(.3)
        # the mixer is no output anyone can pick, and Buff Mic has its whole name
        assert m.MIX not in audio._names("sinks")
        assert m.DESCRIPTION in [d.get("description") for d in audio._list("sources")]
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
        def clients():
            """Each chat app's recording, and the mic it's on."""
            mics = {d["index"]: d["name"] for d in audio._list("sources")}
            return {i["properties"]["application.name"]: mics.get(i["source"])
                    for i in audio._list("source-outputs")
                    if i.get("properties", {}).get("application.name") in ("Discord", "Steam")}

        def on_mic(name):
            """Both apps settle on this mic (the sound system takes a moment)."""
            began = time.monotonic()
            while clients() != {"Discord": name, "Steam": name}:
                assert time.monotonic() - began < 5, (name, clients(), audio.defaults())
                time.sleep(.05)
            if time.monotonic() - began > .5:
                print(f"moving to {name} took {time.monotonic() - began:.1f} s", flush=True)

        on_mic("test_mic")
        clip = Path(tmp) / "tone.wav"
        with wave.open(str(clip), "wb") as w:
            w.setparams((1, 2, 48000, 0, "NONE", ""))
            w.writeframes(array.array("h", [int(12000 * math.sin(2 * math.pi * TONE * n / 48000))
                                            for n in range(48000)]).tobytes())
        # the same steps as driver.apply_mic_filter, on and (below) off
        audio.switch_mic("test_mic", m.NODE)
        on_mic(m.NODE)
        assert m.voices_available(), "install the swh plugins to test the voices"
        assert set(PITCH) == set(m.VOICES)
        for voice, ratio in PITCH.items():
            conf = Path(tmp) / "filter.conf"
            conf.write_text(m.config("test_mic", False, voice, ratio if voice == "custom" else 1.0))
            chain = start("pipewire", "-c", str(conf))
            time.sleep(.5)
            assert chain.poll() is None
            offsets = [os.fstat(f.fileno()).st_size & ~1 for f in captures]
            sp.run(["pw-play", "--target=test_input", str(clip)], check=True, timeout=10)
            heard = []
            for f, at in zip(captures, offsets):
                # half a second from the middle of the tone
                data = array.array("h", os.pread(f.fileno(), RATE, at + RATE))
                assert len(data) == RATE // 2 and max(map(abs, data)) > 500, (voice, "silent")
                heard.append((loudest(data), data))
            print(f"{voice:9} chat apps hear {[hz for hz, _ in heard]} Hz (mic: {TONE} Hz)", flush=True)
            if ratio:
                assert all(abs(hz / (TONE * ratio) - 1) < .04 for hz, _ in heard), voice
            on_mic(m.NODE)  # still on Buff's mic
            chain.terminate()
            chain.wait(timeout=2)
        for _ in range(5):  # on and off again: no app may be left behind
            for old, new in ((m.NODE, "test_mic"), ("test_mic", m.NODE)):
                audio.switch_mic(old, new)
                assert set(clients().values()) == {new}, (new, clients())
        audio.switch_mic(m.NODE, "test_mic")
        on_mic("test_mic")
        print("default mic restored on both streams", flush=True)
    finally:
        for j in reversed(jobs):
            j.terminate()
            j.wait(timeout=3)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        simulate(tmp)
