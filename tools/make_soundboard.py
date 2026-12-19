"""Regenerate Buff's original soundboard clips. NumPy is only needed to rebuild them."""
import wave
from pathlib import Path

import numpy as np

RATE = 48000
OUT = Path(__file__).resolve().parents[1] / "buff" / "sounds"


def generate():
    OUT.mkdir(exist_ok=True)
    rng = np.random.default_rng(914)
    mix = np.zeros(RATE * 4)
    end = 0

    def note(at, duration, freq, gain=1, *, to=None, decay=2, attack=.006, harmonics=(1,),
             vibrato=0, noise=0, mod=0):
        nonlocal end
        start = round(at * RATE)
        n = round(duration * RATE)
        t = np.arange(n) / RATE
        x = t / duration
        hz = freq + ((freq if to is None else to) - freq) * x
        phase = 2 * np.pi * np.cumsum(hz * (1 + vibrato * np.sin(32*t))) / RATE
        phase += mod * np.exp(-5*x) * np.sin(2.71 * phase)
        sig = sum(h * np.sin(i * phase) for i, h in enumerate(harmonics, 1))
        if noise:
            white = rng.normal(size=n)
            sig += noise * (white - .75 * np.roll(white, 1))
        env = np.minimum(1, t/attack) * np.minimum(1, (duration-t)/.025) * np.exp(-decay*x)
        mix[start:start+n] += gain * sig * env
        end = max(end, start+n)

    def save(name):
        nonlocal end
        y = mix[:end].copy()
        y -= y.mean()
        y *= min(.48 / np.max(np.abs(y)), .107 / np.sqrt(np.mean(y*y)))
        with wave.open(str(OUT / f"Buff - {name}.wav"), "wb") as f:
            f.setparams((1, 2, RATE, 0, "NONE", ""))
            f.writeframes((y * 32767).astype("<i2").tobytes())
        mix.fill(0)
        end = 0

    brass = (1, .72, .52, .32, .25, .18, .11, .08)
    for at, length in [(0, .14), (.19, .14), (.38, .65)]:
        for f in (358, 448, 532):
            note(at, length, f, harmonics=brass, to=f*.98, vibrato=.005, decay=.45)
    save("Air Horn")
    for i, f in enumerate((349, 330, 311, 294)):
        note(i*.33, .29 if i < 3 else .83, f, to=f-13 if i < 3 else 202,
             harmonics=brass, vibrato=.02 if i == 3 else .005, decay=.7, attack=.028)
    save("Sad Trombone")
    for i, f in enumerate((392, 523, 659, 784, 1047)):
        note(i*.11, .56, f, harmonics=(1, .36, .18), decay=4)
    for f in (523, 659, 784):
        note(.44, .71, f, .41, decay=3)
    save("Victory")
    for i, f in enumerate((784, 988, 1175, 1568)):
        note(i*.075, .42, f, decay=5, mod=.5)
    save("Level Up")
    for i, f in enumerate((294, 247, 196, 147)):
        note(i*.155, .23, f, to=f*.83, harmonics=(1, .33, .28), decay=1.5)
    save("Game Over")
    for at in (0, .28, .54):
        note(at, .24, 116, to=53, attack=.002, decay=5)
        for j in range(6):
            note(at+j*.006, .08, 0, .23, attack=.001, noise=1, decay=6)
    save("Stadium Clap")
    for at, f in [(0, 216), (.14, 154)]:
        note(at, .24, f, to=f*.64, noise=.15, attack=.001, decay=5)
    note(.39, .22, 285, noise=.3, decay=7, attack=.001)
    note(.39, .85, 0, noise=.22, decay=5, attack=.002)
    save("Rimshot")
    for at in (0, .53, 1.05):
        for j in range(4):
            note(at+.052*j, .043, 3440, to=3100, decay=1, gain=.32)
    save("Crickets")
    for at, gain in [(0, 1), (.14, .35), (.28, .13)]:
        note(at, .29, 1240, to=90, decay=3, mod=1.1, gain=gain)
    save("Laser")
    for i, f in enumerate((660, 880)):
        note(i*.115, .52, f, mod=.9, decay=5)
    save("Ready")
    for at in (0, .21):
        note(at, .15, 145, to=138, harmonics=brass, decay=.3)
    save("Wrong Answer")
    for i, f in enumerate((103, 154, 206)):
        note(i*.008, 1.13, f, to=f*.42, gain=1/(i+1), mod=2, decay=4)
    note(0, .5, 0, noise=.12, decay=7)
    save("Impact")


if __name__ == "__main__":
    generate()
