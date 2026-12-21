"""Original chill background music for Hush videos, made in code.

Every track is synthesised here from scratch (soft electric-piano chords, a round bass,
brushed lo-fi drums and a little vinyl hiss), so there is nothing to license and no
Content ID claim. The day's seed picks the chord progression, key and tempo, so each
Short gets its own track while keeping the same calm feel.

    python social/music.py out.wav --seconds 22 --seed 2026-12-21
"""
from __future__ import annotations

import argparse
import hashlib
import random
import sys
import wave
from pathlib import Path

import numpy as np

SR = 44100

# Chord progressions as semitone offsets from the key root (root position, 4-5 notes).
PROGRESSIONS = [
    # Imaj7 - vi7 - ii7 - V9sus
    [[0, 4, 7, 11, 14], [-3, 0, 4, 7, 11], [2, 5, 9, 12, 16], [-5, 0, 2, 5, 9]],
    # IVmaj7 - iii7 - ii7 - Imaj7  (the classic lo-fi walk down)
    [[5, 9, 12, 16, 19], [4, 7, 11, 14, 19], [2, 5, 9, 12, 16], [0, 4, 7, 11, 14]],
    # ii9 - V13 - Imaj9 - vi9
    [[2, 5, 9, 12, 16], [-5, -1, 4, 5, 9], [0, 4, 7, 11, 14], [-3, 0, 4, 7, 11]],
    # Imaj9 - IVmaj9 (slow, floaty)
    [[0, 4, 7, 11, 14], [0, 4, 7, 11, 14], [5, 9, 12, 16, 19], [5, 9, 12, 16, 19]],
]
KEYS = [57, 58, 60, 62, 63, 65]  # MIDI roots for the chords: A3 .. F4 (warm middle register)


def _hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def _env(n: int, attack: float, decay: float) -> np.ndarray:
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    return a * np.exp(-t / decay)


def _keys_note(freq: float, n: int, rng: random.Random) -> np.ndarray:
    """Electric-piano-ish tone: sine + soft harmonics, bell attack, slow decay."""
    t = np.arange(n) / SR
    det = 1 + rng.uniform(-0.0015, 0.0015)
    tone = (np.sin(2 * np.pi * freq * det * t)
            + 0.30 * np.sin(2 * np.pi * 2 * freq * t) * np.exp(-t / 0.6)
            + 0.08 * np.sin(2 * np.pi * 3 * freq * t) * np.exp(-t / 0.25))
    return tone * _env(n, 0.012, 2.4)


def _kick(n: int) -> np.ndarray:
    t = np.arange(n) / SR
    f = 52 + 70 * np.exp(-t / 0.035)
    phase = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(phase) * np.exp(-t / 0.16)


def _noise_hit(n: int, rng: np.random.Generator, decay: float, cutoff: float | None) -> np.ndarray:
    x = rng.standard_normal(n) * np.exp(-np.arange(n) / SR / decay)
    if cutoff:
        # cheap band shaping: difference of two smoothings
        k = max(1, int(SR / cutoff))
        x = x - np.convolve(x, np.ones(k) / k, mode="same")
    return x


def make_track(seconds: float, seed: str = "hush") -> np.ndarray:
    """Return a stereo float32 array (n, 2) in -1..1, with fades, `seconds` long."""
    h = int(hashlib.sha256(seed.encode()).hexdigest(), 16)
    rng = random.Random(h)
    nrng = np.random.default_rng(h % (2**32))
    prog = PROGRESSIONS[rng.randrange(len(PROGRESSIONS))]
    key = KEYS[rng.randrange(len(KEYS))] - 12  # chords sit around A2..F3 roots, notes go up
    bpm = rng.choice([72, 76, 80, 84])
    beat = 60 / bpm
    bar = 4 * beat
    n = int(seconds * SR)
    L = np.zeros(n)
    R = np.zeros(n)

    def add(sig, start_s, gain, pan=0.0):
        i = int(start_s * SR)
        if i >= n:
            return
        sig = sig[: n - i] * gain
        ang = (pan + 1) * np.pi / 4  # equal-power pan, -1 left .. +1 right
        L[i:i + len(sig)] += sig * np.cos(ang)
        R[i:i + len(sig)] += sig * np.sin(ang)

    bars = int(np.ceil(seconds / bar)) + 1
    for b in range(bars):
        chord = prog[b % len(prog)]
        t0 = b * bar
        # chord: lightly strummed, hit on 1 and a softer push on the "and" of 3
        for hit, g in ((0.0, 1.0), (2.5 * beat, 0.45)):
            for j, semi in enumerate(chord):
                note = _keys_note(_hz(key + 12 + semi), int(bar * SR * 1.2), rng)
                add(note, t0 + hit + j * 0.018 + rng.uniform(0, 0.01), 0.075 * g,
                    pan=(j - 2) * 0.12)
        # bass: chord root, beat 1 and a pickup on beat 3.5
        root = _hz(key - 12 + (chord[0] % 12))
        for hit, dur in ((0.0, 2.2 * beat), (2.5 * beat, 1.3 * beat)):
            m = int(dur * SR)
            tt = np.arange(m) / SR
            bass = np.sin(2 * np.pi * root * tt) * _env(m, 0.01, dur * 0.8)
            add(bass, t0 + hit, 0.20)
        # drums come in after the first bar, so the video opens quietly
        if b >= 1:
            for k in (0, 2.5):
                add(_kick(int(0.4 * SR)), t0 + k * beat, 0.32)
            for k in (1, 3):
                add(_noise_hit(int(0.25 * SR), nrng, 0.06, 2500), t0 + k * beat + 0.012, 0.09)
            for k in range(8):
                swing = 0.06 * beat if k % 2 else 0.0
                add(_noise_hit(int(0.06 * SR), nrng, 0.012, 7000), t0 + k * beat / 2 + swing,
                    0.035 if k % 2 else 0.05, pan=0.25)

    mix = np.stack([L, R], axis=1)
    # vinyl hiss + a few crackles
    hiss = nrng.standard_normal((n, 2)) * 0.004
    crackle = (nrng.random((n, 2)) > 0.99985) * nrng.uniform(-0.12, 0.12, (n, 2))
    mix += hiss + crackle
    # warm it: gentle low-pass via FFT (fast, no python loop)
    spec = np.fft.rfft(mix, axis=0)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    spec *= (1 / np.sqrt(1 + (freqs / 4200) ** 4))[:, None]
    mix = np.fft.irfft(spec, n=n, axis=0)
    # soft clip, normalise to -3 dBFS, fade in 1.2 s and out 1.8 s
    mix = np.tanh(mix * 1.4)
    peak = np.max(np.abs(mix)) or 1.0
    mix = mix / peak * 0.70
    fi, fo = int(1.2 * SR), int(1.8 * SR)
    ramp = np.ones(n)
    ramp[:fi] = np.linspace(0, 1, fi) ** 2
    ramp[-fo:] = np.linspace(1, 0, fo) ** 1.5
    return (mix * ramp[:, None]).astype(np.float32)


def write_wav(path, track: np.ndarray) -> Path:
    path = Path(path)
    pcm = (np.clip(track, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("out")
    ap.add_argument("--seconds", type=float, default=22)
    ap.add_argument("--seed", default="hush")
    a = ap.parse_args(argv)
    write_wav(a.out, make_track(a.seconds, a.seed))
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
