"""Stone and Sea, 16 bars of original stereo electronic music and location foley.
Every sound is synthesized locally. No playback, recorded speech or third-party sample bank.
"""

import math
import wave
from math import pi, sqrt

import numpy as np
from base import WORK
from scipy.ndimage import maximum_filter1d
from scipy.signal import butter, fftconvolve, sosfilt

F = 48000
DUR = 32.0
N = int(DUR * F)
rng = np.random.default_rng(7182)


def sec(d):
    return np.arange(round(F * d), dtype=np.float64) / F


def sin(t):
    return np.sin(2 * pi * t)


def note(n):
    return 440 * 2 ** ((n - 69) / 12)


def window(t, a=0.004, r=0.015):
    return np.minimum(1.0, t / a) * np.minimum(1.0, (t[-1] - t) / r)


def filt(x, f, typ="low", order=2):
    return sosfilt(butter(order, f, btype=typ, fs=F, output="sos"), x, axis=0)


def noise(t, f1, f2):
    x = filt(rng.standard_normal(len(t)), (f1, f2), "bandpass")
    return x / (x.std() + 1e-8)


def bus():
    return np.zeros((N, 2), "f")


drums, bass, keys, air, room, ambience, effects = [bus() for i in range(7)]


def send(channel, at, x, level=1.0, pan=0):
    j = round(at * F)
    if j >= N:
        return
    x = x[max(-j, 0) : min(N - j, len(x))]
    if not len(x):
        return
    j = max(0, j)
    if x.ndim == 1:
        x = x[:, None]
    if np.isscalar(pan):
        g = np.array([sqrt(1 - pan), sqrt(1 + pan)])
    else:
        g = np.sqrt(np.column_stack([1 - pan[: len(x)], 1 + pan[: len(x)]]))
    channel[j : j + len(x)] += level * x * g


def kick(at, strength=1):
    t = sec(0.49)
    ph = 45.3 * t + 1.4 * (1 - np.exp(-44 * t)) + 0.29 * (1 - np.exp(-478 * t))
    body = sin(ph) * np.exp(-t * 9.1)
    w = np.tanh(body * 1.83) + 0.23 * body + 0.17 * sin(ph * 2.01) * np.exp(-t * 35.0)
    w += noise(t, 1600, 6100) * np.exp(-t * 325) * 0.21
    send(drums, at, w * window(t, 0.00034, 0.075), 0.67 * strength)


def clap(at, strength=1):
    t = sec(0.31)
    strength *= 0.805 if at < 6 else 0.83
    x = noise(t, 730, 7270)
    a = 0.36 * np.exp(-t * 21.0)
    for j, mag in enumerate([0.94, 0.66, 0.88, 1.02]):
        d = t - [0, 0.008, 0.013, 0.021][j]
        a += np.where(d >= 0, mag * np.exp(-d * 121), 0)
    signal = a * (x * 0.46 + 0.22 * noise(t, 1600, 2200) + 0.24 * sin(t * 220) * np.exp(-28 * t))
    signal += 0.22 * sin(329 * t + 0.16 * (1 - np.exp(-t * 190))) * np.exp(-t * 37)
    w = np.tanh(signal) * window(t, 0.0006, 0.034)
    send(drums, at, w, 0.59 * strength, 0.08)
    send(room, at, w, 0.32 * strength, -0.18)
    send(drums, at + 0.014, np.roll(w, 38), 0.16 * strength, -0.58)


def shh(at, strength, pan, decay=0.028):
    t = sec(0.34)
    x = noise(t, 6900, 16700) + 0.42 * sin(8056 * t + 0.43 * sin(3413 * t)) + 0.18 * noise(t, 2400, 9200)
    x *= np.exp(-t / decay) * window(t, 0.0017, 0.037)
    send(drums, at, x, strength * 0.103, pan)


def tick(at, hz, level, pan):
    t = sec(0.16)
    w = (0.56 * sin(hz * t) + 0.19 * sin(hz * 2.35 * t) + 0.36 * noise(t, 1700, 7900)) * np.exp(-t * 91)
    w += 0.36 * sin(hz * 0.5 * t) * np.exp(-t * 46)
    w *= window(t, 0.0006, 0.01)
    send(effects, at, w, level * 0.37, pan)
    send(room, at, w, level * 0.14, -pan)


def plonk(at, n, length, strength=1, glide=0):
    t = sec(length)
    base = note(n)
    p = (
        base * t
        + 0.109 * (1 - np.exp(-t * 86))
        + 0.046 * (note(n + glide) - base) * (1 - np.exp(-t / 0.046))
    )
    wave = sin(p) + 0.32 * sin(2 * p + 0.22) + 0.145 * sin(p * 3 + 0.16)
    wave += np.exp(-t * 14) * (
        0.27 * sin(4 * p + 0.3) + 0.12 * sin(7 * p + 0.19) + 0.09 * sin(8 * p + 0.17)
    )
    wave = (
        np.tanh(wave * 1.83)
        * (0.71 + 0.29 * np.exp(-t * 13))
        * window(t, 0.0035, min(0.085, 0.4 * length))
    )
    send(bass, at, wave, 0.55 * strength)


def marine(at, n, gain=1, pan=0.0, decay=0.52, echo=0.19):
    t = sec(2.6)
    f = note(n)
    p = f * t + 0.007 * sin(5.9 * t) + 0.002 * sin(1.4 * t)
    w = sin(p + 0.135 * np.exp(-t * 13) * sin(p * 2.001))
    w += 0.36 * sin(p * 1.0026) + 0.29 * sin(p * 2.003 + 0.05) * np.exp(-t * 6.2)
    w += 0.27 * sin(3.998 * p + 0.09) * np.exp(-t * 10) + 0.106 * sin(p * 7.994) * np.exp(-t * 18)
    w += noise(t, 1750, 8000) * np.exp(-t * 247) * 0.144
    w *= np.exp(-t / decay) * window(t, 0.0028, 0.29)
    send(keys, at, w, 0.185 * gain, pan)
    send(room, at, w, 0.131 * gain, pan)
    for i in range(1, 4):
        send(keys, at + i * 0.375, w, 0.18 * gain * echo**i, (-1) ** i * 0.57)


def punch(at, n, g=0.8, pan=0.1, d=0.26):
    t = sec(d)
    f = note(n)
    w = 0.0
    for partial in range(1, 10):
        w += (
            sin(partial * (t * f + 0.016 * (1 - np.exp(-52 * t))) + 0.31 / partial)
            * np.exp(-t * (3.5 + partial * 3.35))
            / partial**0.73
        )
    w += 0.36 * sin(f * t * 2.007) * np.exp(-t * 6)
    w = np.tanh(0.86 * w) * window(t, 0.002, 0.074)
    send(keys, at, w, 0.23 * g, pan)
    send(room, at, w, 0.081 * g, -pan)


def pad(at, chord, amp, d):
    t = sec(d + 0.5)
    for j, n in enumerate(chord):
        f = note(n)
        for p in (-1, 1):
            ph = t * f * (1 + 0.00286 * p) + 0.024 * sin(0.55 * t + j * 0.12) + rng.random()
            wave = 0.0
            for a, b in [(1, 1), (2, 0.31), (3, 0.19), (4, 0.102), (6, 0.057), (7, 0.043)]:
                wave += b * sin(a * ph + 0.012 * a * sin(t * 0.6 + p * 0.13)) / (1 + a * t * 0.18)
            wave *= window(t, 0.103, 0.51) * amp
            send(air, at + j * 0.01, wave, 0.039, p * 0.71)
            send(room, at + j * 0.01, wave, 0.026, p * 0.49)


def whoosh(at, pan=1, d=0.5, amp=1):
    amp *= 0.88
    for side in (-1.0, 1.0):
        t = sec(d + 0.45)
        q = np.minimum(t / d, 1)
        wind = noise(t, 140, 1400) * 0.47 + noise(t, 1290, 7000) * 0.16 * q**2
        tone = sin(np.cumsum(135 + 378 * q**2) / F) + 0.31 * sin(np.cumsum(262 + 841 * q**2) / F)
        w = (wind + 0.21 * tone) * q**3.2 * np.exp(-np.maximum(t - d, 0) * 12.2) * window(t, 0.021, 0.08)
        send(effects, at - d + 0.017 * side, w, 0.19 * amp, 0.59 * pan * (q * 2 - 1) + side * 0.19)
    t = sec(0.46)
    send(
        room,
        at - 0.025,
        noise(t, 1800, 5400) * np.exp(-t * 9) * window(t, 0.018, 0.051),
        0.047 * amp,
        0.24 * pan,
    )


def hit(at, amp):
    t = sec(1.43)
    w = (
        sin(t * 34.6 + 1.12 * (1 - np.exp(-t * 27)))
        + 0.33 * sin(69.2 * t + 0.31)
        + 0.31 * noise(t, 27, 152)
    )
    w *= np.exp(-4.84 * t) * window(t, 0.005, 0.15)
    send(effects, at, w, 0.462 * amp)
    for s in (-0.88, 0.88):
        w = noise(t, 4700, 15300) * np.exp(-t * 3.8) * window(t, 0.014, 0.18)
        send(effects, at, w, 0.035 * amp, s)


def foot(at, amp, side):
    t = sec(0.36)
    w = (noise(t, 135, 340) * 0.58 + 0.37 * noise(t, 650, 2300) + 0.35 * noise(t, 3300, 5700)) * np.exp(
        -39 * t
    )
    w += 0.35 * sin(98 * t + 0.65 * (1 - np.exp(-12 * t))) * np.exp(-20 * t)
    w += 0.25 * noise(t, 430, 2070) * np.exp(-20 * abs(t - 0.071))
    w *= window(t, 0.003, 0.055)
    send(ambience, at, w, 0.143 * amp, side * 0.26)
    send(room, at + 0.013, w, 0.078 * amp, -side * 0.17)


def chirp(at, hz, d, end, pan, amp):
    t = sec(d)
    s = t / d
    p = np.cumsum(hz + end * (s**0.73) + 109 * sin(2.0 * s) * s) / F
    w = (sin(p + 0.11 * sin(p * 2.01)) + 0.105 * sin(1.99 * p)) * np.sin(pi * s) ** 1.57
    send(ambience, at, w, 0.017 * amp, pan)
    send(room, at + 0.04, w, 0.023 * amp, -pan)


# A five-note figure opens the garden, with a variation on every fourth bar.
# F minor ninth / Db major seventh / Ab add nine / Eb suspended fourth.
voicings = [[53, 60, 63, 68, 79], [49, 56, 60, 65, 75], [44, 55, 60, 63, 70], [51, 58, 63, 67, 77]]
notes = [[65, 68, 72, 75, 79], [61, 65, 68, 72, 75], [63, 68, 70, 72, 75], [63, 67, 70, 75, 77]]
root = [29, 37, 32, 39]
pattern = [0, 1, 2, 0, 1, 2, 3, 1, 0, 1, 2, 3, 1, 3, 2, 2]
for bar, c in enumerate(pattern):
    at = bar * 2
    pad(at, voicings[c], (0.33 if bar == 15 else 0.82 if bar in [0, 1, 2, 6, 7] else 1), 2.0)
    if bar == 15:
        continue
    if bar in (0, 1, 2, 7, 13, 14):
        if bar == 0:
            kick(at, 0.94)
            plonk(at, root[c], 0.38, 0.7)
            plonk(at + 0.742, root[c] + 12, 0.31, 0.73)
            kick(at + 1, 0.87)
            clap(at + 1.5, 0.86)
        if bar == 1:
            plonk(at, root[c], 0.42, 0.59)
            tick(at + 0.02, 971, 0.63, -0.12)
        if bar == 2:
            kick(at, 0.8)
            plonk(at, root[c], 0.52, 0.78)
            clap(at + 0.5, 0.74)
            tick(at + 1.25, 538, 0.8, 0.37)
            tick(at + 1.4, 1149, 0.49, -0.31)
        if bar == 7:
            plonk(at, root[c], 0.58, 0.78)
            kick(at + 1, 0.64)
            tick(at + 1.38, 920, 0.51, 0.2)
            tick(at + 1.54, 1182, 0.57, -0.09)
        if bar == 13:
            kick(at)
            plonk(at, root[c], 0.57, 0.76)
            clap(at + 0.51, 0.75)
        if bar == 14:
            plonk(at, root[c], 1.28, 0.78)
        continue
    for d, n, v, g in [
        (0, 0, 0.288, 0.92),
        (0.38, 12, 0.128, 0.57),
        (0.755, 0, 0.24, 0.96),
        (1.13, 7, 0.133, 0.56),
        (1.375, 0, 0.30, 0.88),
        (1.751, 12, 0.145, 0.61),
    ]:
        if (bar in (6, 11) and d >= 1) or (bar in (4, 9, 12) and 1 < d < 1.37):
            continue
        if bar in (3, 8, 10) and d == 1.751:
            n = 10
        plonk(at + d, root[c] + n, v, g, -5 if d == 1.375 else 0)
    for j in range(4):
        if bar in (6, 11) and j >= 2:
            break
        if j != 2 or bar % 4 != 0:
            kick(at + j / 2, 1.0 if j == 0 else 0.86)
        else:
            kick(at + j / 2 + 0.126, 0.72)
        if j % 2:
            clap(at + j / 2 + 0.005, 0.92)
    for j in range(16):
        if j % 4 == 0 or (bar in (6, 11) and j >= 8):
            continue
        if bar == 3 and j % 2:
            continue
        shh(
            at + 0.125 * j + (0.013 if j % 2 else 0),
            0.78 if j % 2 == 0 else rng.uniform(0.18, 0.37),
            0.55 * sin(j * 0.57),
            0.037 if j % 4 == 2 else 0.021,
        )
    for j, v in enumerate([3, 1, 2, 4, 3, 2, 1, 2]):
        if j in [0, 4] or (bar in (6, 11) and j > 3):
            continue
        if j in (3, 6):
            punch(at + j * 0.25, notes[c][v] - 12, 0.81, -0.34 if j == 3 else 0.34)
        else:
            marine(at + j * 0.25, notes[c][v], 0.173, (-1) ** j * 0.58, 0.19, 0.05)
    tick(at + 0.368, 1331, 0.54, -0.51)
    tick(at + 0.994, 732, 0.46, 0.44)
    if bar % 2:
        tick(at + 1.756, 1722, 0.37, -0.58)

for at, n, g in [
    (0, 72, 1.14),
    (0.375, 79, 0.82),
    (0.751, 77, 0.94),
    (1.5, 68, 0.86),
    (2.0, 72, 0.69),
    (2.375, 75, 0.47),
    (3.0, 80, 1.17),
    (4.0, 75, 0.8),
    (4.755, 70, 0.66),
    (5.36, 72, 0.56),
    (6.0, 77, 1.1),
    (6.375, 79, 0.51),
    (6.75, 80, 0.63),
    (7.5, 75, 0.71),
    (8.25, 72, 0.62),
    (8.624, 68, 0.6),
    (9.0, 65, 0.74),
    (9.75, 72, 0.43),
    (10.0, 75, 0.9),
    (10.75, 72, 0.69),
    (11.5, 70, 0.72),
    (11.75, 68, 0.39),
    (12.0, 67, 0.8),
    (12.75, 70, 0.54),
    (13.5, 75, 0.65),
    (14.0, 68, 0.70),
    (14.75, 72, 0.52),
    (15.0, 77, 0.78),
    (15.5, 79, 0.51),
    (16.0, 80, 0.93),
    (16.375, 79, 0.72),
    (16.75, 77, 0.67),
    (17.5, 72, 0.79),
    (18.25, 72, 0.63),
    (18.624, 75, 0.64),
    (19.0, 77, 0.69),
    (19.75, 80, 0.61),
    (20.0, 79, 0.75),
    (20.75, 75, 0.65),
    (21.369, 72, 0.63),
    (21.75, 70, 0.48),
    (22.0, 70, 0.75),
    (22.375, 75, 0.57),
    (23.0, 79, 0.8),
    (24.0, 80, 1.09),
    (24.375, 77, 0.75),
    (24.75, 75, 0.7),
    (25.5, 72, 0.77),
    (26.0, 70, 0.7),
    (26.75, 67, 0.41),
    (28.0, 68, 1.11),
    (28.375, 75, 0.82),
    (28.75, 82, 0.49),
    (29.5, 80, 0.94),
]:
    marine(at, n, g, 0.17 * math.cos(3.35 * at), 0.90 if at >= 28 else 0.57, 0.24)
for at, d, a, s in [
    (0, 0.38, 0.6, 1),
    (2.74, 0.61, 0.97, -1),
    (3.12, 0.44, 0.71, 1),
    (4.0, 0.19, 0.46, 1),
    (6.0, 0.59, 1.0, -1),
    (10.0, 0.49, 0.85, 1),
    (13.5, 0.57, 0.83, 1),
    (14.56, 0.59, 0.9, -1),
    (15.89, 0.52, 0.69, -1),
    (16.66, 0.54, 0.48, 1),
    (18.47, 0.35, 0.4, 1),
    (20.36, 0.69, 0.69, -1),
    (22.53, 0.76, 0.79, 1),
    (23.91, 0.71, 0.87, -1),
    (27.91, 1.36, 1.12, 1),
]:
    whoosh(at, s, d, a)
for at, g in [
    (0, 1),
    (3, 0.82),
    (4, 0.76),
    (6, 0.78),
    (10, 0.73),
    (13.51, 0.68),
    (15.0, 0.56),
    (16.01, 0.78),
    (20.4, 0.67),
    (22.52, 0.7),
    (24.0, 1.17),
    (28.0, 1.31),
]:
    hit(at, g)
for at, n, g in [
    (0.047, 767, 0.84),
    (0.421, 1472, 0.49),
    (2.298, 844, 0.46),
    (3.19, 1094, 0.69),
    (5.54, 977, 0.64),
    (6.083, 1102, 0.93),
    (10.14, 981, 0.86),
    (10.241, 1427, 0.56),
    (14.03, 1720, 0.81),
    (14.98, 770, 0.77),
    (15.87, 1188, 0.78),
    (17.6, 761, 0.66),
    (18.57, 987, 0.52),
    (20.03, 847, 0.79),
    (20.182, 1652, 0.5),
    (23.74, 1341, 1.03),
    (24.163, 681, 0.87),
    (28.05, 758, 0.83),
]:
    tick(at, n, g, 0.24)
for j in range(35):
    at = 3.12 + j * 0.588
    foot(at, 0.88 if 3.12 <= at <= 5.9 or 13 <= at <= 15.6 else 0.26, (-1) ** j)
for offset in (3.0, 13.35, 28.0):
    chirp(offset + 0.27, 2226, 0.132, 641, -0.53, 0.84)
    chirp(offset + 0.44, 2779, 0.096, -829, -0.48, 1)
    chirp(offset + 0.97, 1808, 0.132, 493, 0.6, 0.88)
    chirp(offset + 1.18, 2150, 0.167, -683, 0.59, 0.89)


# Keep the last note of the motif in the air until the camera settles
# inside the lettering. Low A-flat and E-flat answer in the middle register.
def signature():
    t = sec(0.565)
    for side in [-1, 1]:
        wind = noise(t, 205, 1460) * 0.62 + noise(t, 2050, 5250) * 0.125
        rise = (t / t[-1]) ** 2.7 * window(t, 0.08, 0.087)
        send(effects, 29.47, wind * rise, 0.052, side * (1.0 - 0.79 * t / t[-1]))
    t = sec(1.94)
    sub = sin(note(32) * t + 0.22 * (1.0 - np.exp(-t * 29))) + 0.32 * sin(note(44) * t)
    send(effects, 30.0, sub * np.exp(-3.5 * t) * window(t, 0.009, 0.36), 0.218)
    for j, (n, g) in enumerate([(56, 0.123), (63, 0.067), (72, 0.049), (82, 0.024)]):
        f = note(n)
        z = sin(f * t + 0.001 * sin(3.8 * t)) + 0.2 * sin(2.003 * f * t) * np.exp(-2.7 * t)
        z *= np.exp(-(2.7 + j * 0.19) * t) * window(t, 0.006 + j * 0.011, 0.41)
        send(keys, 30.0 + j * 0.016, z, g, (-1) ** j * 0.23)
        send(room, 30.0 + j * 0.016, z, g * 0.78, (-1) ** j * 0.37)


signature()


def reverb():
    for j in range(2):
        t = sec(2.27)
        impulse = noise(t, 244, 8910) * np.exp(-t * 3.98) * window(t, 0.046, 0.25)
        impulse /= np.linalg.norm(impulse)
        air[:, j] += fftconvolve(room[:, j], impulse)[:N] * 0.78
        for lag, amp in [(1640, 0.19), (2844, 0.15), (5602, 0.11)]:
            lag += j * 87
            air[lag:, j] += room[:-lag, j] * amp


def master():
    reverb()
    t = sec(32.0)
    fade = np.minimum(1, (DUR - t) / 1.34) ** 1.44

    def gust(st, en):
        return np.clip((t - st) / 0.48, 0, 1) * np.clip((en - t) / 0.7, 0, 1)

    airlevel = 0.028 * gust(2.66, 6.4) + 0.032 * gust(12.94, 15.87) + 0.021 * gust(27.51, 32)
    for j in range(2):
        ambience[:, j] += (
            (0.57 * noise(t, 60, 440) + 0.34 * noise(t, 820, 3430) + 0.08 * noise(t, 4500, 11000))
            * airlevel
            * (0.8 + 0.18 * sin(0.82 * t + 0.267 * j))
        )
    duck = 1.0 - 0.68 * np.exp(-(t % 0.5) * 13) * ((t > 5.93) & (t < 27.01))
    harmonics = (filt(keys, 114, "high") + 0.91 * filt(air, 101, "high")) * duck[:, None]
    x = harmonics + drums + 0.935 * bass + effects + ambience
    x = filt(x, 31, "high") * fade[:, None]
    x = np.tanh(1.13 * x)
    peak = maximum_filter1d(abs(x).max(axis=1), size=720)
    rms = np.sqrt(np.mean(x * x))
    print("Mix peak and RMS", peak.max(), rms)
    vol = np.minimum(1.0, 0.78 / (peak + 0.00001))
    vol = fftconvolve(vol, np.hanning(417) / np.hanning(417).sum(), "same")
    x = x * vol[:, None]
    x *= np.minimum(1.0, t[:, None] / 0.002)
    with wave.open(str(WORK / "stone-and-sea.wav"), "wb") as f:
        f.setparams((2, 2, F, 0, "NONE", "NONE"))
        f.writeframes(np.round(x * 32767).astype("<i2").tobytes())


if __name__ == "__main__":
    master()
