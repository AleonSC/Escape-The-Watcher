"""Synthesise every sound in the game with numpy.   python tools/make_sounds.py
Needs numpy and ffmpeg. Writes sounds/*.ogg, which build_scene.py packs into the .blend."""
import os
import subprocess
import sys
import wave

import numpy as np

SR = 44100
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sounds")
rng = np.random.default_rng(5)


def T(d):
    return np.arange(int(d * SR)) / SR


def noise(d):
    return rng.standard_normal(int(d * SR))


def band(x, lo, hi, soft=.25):
    """Zero-phase band-pass with soft log-frequency shoulders."""
    f = np.fft.rfftfreq(len(x), 1 / SR) + 1e-3
    g = 1 / (1 + (lo / f) ** (2 / soft)) / (1 + (f / hi) ** (2 / soft))
    return np.fft.irfft(np.fft.rfft(x) * g, len(x))


def conv(a, b):
    n = len(a) + len(b) - 1
    m = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(a, m) * np.fft.rfft(b, m), m)[:n]


def reverb(x, secs=2.5, wet=.4, lo=120, hi=4500, pre=.02):
    ir = noise(secs) * np.exp(-T(secs) * 6.9 / secs)
    n = len(ir)
    # pad first: the filter is circular and would echo the start of the tail at its end
    ir = band(np.concatenate([ir, np.zeros(SR)]), lo, hi)[:n] * np.linspace(1, 0, n) ** .5
    ir = np.concatenate([np.zeros(int(pre * SR)), ir])
    ir /= np.sqrt((ir ** 2).sum())
    x = np.array(x, float)
    k = len(x) // 8
    x[-k:] *= np.cos(np.linspace(0, np.pi / 2, k)) ** 2
    w = conv(x, ir)
    y = np.zeros(len(w))
    y[:len(x)] += x * (1 - wet * .5)
    return y + w * wet


def env(t, a, d):
    return np.clip(t / a, 0, 1) * np.exp(-np.maximum(t - a, 0) / d)


def phase(freq):
    return 2 * np.pi * np.cumsum(freq) / SR


def lfo(d, rate, lo=0., hi=1.):
    """Smooth random wobble that loops cleanly over d seconds."""
    n = max(2, int(d * rate))
    p = rng.random(n)
    k = np.linspace(0, n, int(d * SR), endpoint=False)
    i, f = k.astype(int), k % 1
    f = f * f * (3 - 2 * f)
    return lo + (hi - lo) * (p[i % n] * (1 - f) + p[(i + 1) % n] * f)


def looped(x, fade=2.0):
    n = int(fade * SR)
    r = np.sqrt(np.linspace(0, 1, n))
    y = x[:-n].copy()
    y[:n] = x[:n] * r + x[-n:] * r[::-1]
    return y


def place(total, items):
    y = np.zeros(int(total * SR))
    for at, s, g in items:
        i = int(at * SR)
        m = min(len(s), len(y) - i)
        if m > 0:
            y[i:i + m] += s[:m] * g
    return y


def save(name, x, peak=.9, fade=True, q=4):
    x = np.asarray(x, float)
    x = x - x.mean()
    if fade:
        n = min(len(x) // 4, int(.03 * SR))
        x[-n:] *= np.linspace(1, 0, n)
        k = min(64, len(x))
        x[:k] *= np.linspace(0, 1, k)
    x = np.tanh(x / np.abs(x).max() * 1.15) / np.tanh(1.15) * peak
    tmp = os.path.join(OUT, name + ".wav")
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp, "-c:a", "libvorbis", "-q:a", str(q),
                    "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact",
                    os.path.join(OUT, name + ".ogg")], check=True)
    os.remove(tmp)


# ------------------------------------------------------------------ beds
def wind():
    d = 24
    a = band(noise(d), 90, 420) * lfo(d, .35, .25, 1) ** 1.5
    b = band(noise(d), 480, 900, .12) * lfo(d, .5, 0, 1) ** 3 * .5      # whistle
    c = band(noise(d), 1500, 5000) * lfo(d, .4, 0, 1) ** 2 * .05
    return looped(a / a.std() + b / b.std() * .35 + c / c.std() * .08)


def drone():
    d = 26
    t = T(d)
    y = sum(np.sin(2 * np.pi * f * t + p) * g for f, p, g in
            ((36.7, 0, 1), (37.1, 1, .8), (55.0, 2, .5), (77.8, 0, .28), (78.3, 1, .28), (110.4, 2, .1)))
    y = y * (0.6 + .4 * lfo(d, .3))
    return looped(y + band(noise(d), 40, 160) * 5 * lfo(d, .25))


def dread():
    """Second bed, after the eye opens: a detuned, breathing choir."""
    d = 26
    t = T(d)
    y = np.zeros(len(t))
    for f in (73.4, 77.8, 110.0, 116.5, 146.8):
        for det in (-.6, 0, .7):
            ph = phase(f + det + 1.2 * lfo(d, .6, -1, 1))
            y += (np.sin(ph) + .5 * np.sin(2 * ph) + .3 * np.sin(3 * ph)) * lfo(d, .3) ** 2
    return looped(band(y, 60, 700))


def void_bed():
    d = 26
    t = T(d)
    y = np.zeros(len(t))
    for f, g in ((55, 1), (82.4, .7), (164.8, .4), (246.9, .3), (329.6, .22), (493.9, .12)):
        for det in (-.3, .4):
            y += np.sin(2 * np.pi * (f + det) * t + rng.random() * 6) * g * lfo(d, .25) ** 1.5
    return looped(y + band(noise(d), 300, 1500) * 1.2 * lfo(d, .3) ** 3)


# ------------------------------------------------------------------ player
def step():
    t = T(.32)
    thud = np.sin(phase(75 * np.exp(-t * 14) + 45)) * env(t, .004, .035)
    grit = np.zeros(len(t))
    for _ in range(26):
        i = rng.integers(0, int(.13 * SR))
        n = rng.integers(60, 420)
        grit[i:i + n] += rng.standard_normal(n) * np.exp(-np.arange(n) / n * 4) * rng.random()
    grit = band(grit, 700, 5200) * env(t, .012, .07)
    return thud * .7 + grit / np.abs(grit).max() * .8


def switch():
    t = T(.09)
    a = band(noise(.09), 1800, 7000) * np.exp(-t * 260)
    b = np.roll(band(noise(.09), 1200, 5000) * np.exp(-t * 200), int(.032 * SR)) * .7
    b[:int(.03 * SR)] = 0
    return a / np.abs(a).max() + b / np.abs(b).max() * .7


def dead_switch():
    s = switch()
    t = T(.35)
    buzz = np.sign(np.sin(2 * np.pi * 60 * t)) * np.exp(-t * 14) * (rng.random(len(t)) > .3)
    return place(.4, [(0, s, .7), (.05, band(buzz, 200, 3000), .4)])


def heart():
    def th(f, d):
        t = T(.3)
        return np.sin(phase(f * np.exp(-t * 9) + 32)) * env(t, .008, d)
    return place(.62, [(0, th(60, .075), 1), (.21, th(48, .085), .75)])


def breath():
    parts = []
    for k in range(3):
        d = .55
        e = np.sin(np.linspace(0, np.pi, int(d * SR))) ** 1.5
        parts.append((k * .95, band(noise(d), 500, 2600) * e, 1.0 - k * .25))
        parts.append((k * .95 + .48, band(noise(d), 300, 1500) * e, .8 - k * .2))
    return place(3.2, parts)


# ------------------------------------------------------------------ lamps and door
def ignite():
    t = T(2.4)
    whoosh = band(noise(2.4), 180, 1600) * (env(t, .12, .28) + .15 * env(t, .4, .7))
    tink = sum(np.sin(2 * np.pi * f * t) * np.exp(-t * k) for f, k in ((2310, 9), (3790, 13), (5120, 18)))
    hum = (np.sin(2 * np.pi * 120 * t) + .5 * np.sin(2 * np.pi * 240 * t)) * env(t, .5, .8)
    return reverb(whoosh / whoosh.std() * .3 + tink * .12 + hum * .3, 1.4, .25)


def lamp_hum():
    d = 6
    t = T(d)
    y = np.sin(2 * np.pi * 120 * t) + .5 * np.sin(2 * np.pi * 240 * t) + .25 * np.sin(2 * np.pi * 360 * t)
    hiss = band(noise(d), 900, 3000)
    return looped(y * lfo(d, 3, .8, 1) + hiss / hiss.std() * .25 * lfo(d, 5, .4, 1), 1)


def ember():
    d = 6
    y = band(noise(d), 350, 1400) * lfo(d, 2, .3, 1)
    y = y / y.std() * .3
    for _ in range(26):
        i = rng.integers(0, len(y) - 900)
        y[i:i + 700] += rng.standard_normal(700) * np.exp(-np.arange(700) / 90) * rng.uniform(.4, 1.6)
    return looped(y, 1)


def bell(f, d=6.0):
    t = T(d)
    y = np.zeros(len(t))
    for r, g, k in ((.5, .55, .35), (1, 1, .55), (1.19, .6, .8), (1.5, .35, .9), (2, .55, 1.0),
                    (2.52, .28, 1.6), (3.01, .2, 2.1), (4.17, .14, 3.2), (5.43, .09, 4.4)):
        y += np.sin(2 * np.pi * f * r * t * (1 + .0006 * np.sin(5 * t)) + rng.random()) * g * np.exp(-t * k)
    strike = band(noise(d), 1500, 6000) * np.exp(-t * 60)
    return reverb(y + strike / np.abs(strike).max() * .4, 4.5, .45)


def door_open():
    t = T(5)
    f = 62 + 26 * np.sin(t * 1.3) + 14 * lfo(5, 5, -1, 1)
    saw = 2 * ((np.cumsum(f) / SR) % 1) - 1
    creak = band(saw * (rng.random(len(t)) * .4 + .6), 220, 2400) * np.clip(np.sin(t / 5 * np.pi), 0, 1) ** .6
    boom = np.sin(phase(70 * np.exp(-t * 3) + 28)) * env(t, .01, .8)
    ch = np.zeros(len(t))
    for q in (146.8, 220, 293.7, 440, 587.3):
        ch += np.sin(phase(q + .8 * lfo(5, 2, -1, 1))) * np.clip(t / 2.5, 0, 1) * np.exp(-np.maximum(t - 3, 0) * 1.2)
    return reverb(place(7, [(0, boom, 1.2), (.25, creak / np.abs(creak).max(), .55), (.8, ch, .13)]), 4, .45)


def lamp_out():
    t = T(1.6)
    y = np.sin(phase(420 * np.exp(-t * 2.4) + 40)) * env(t, .01, .5)
    return reverb(y * .5 + band(noise(1.6), 200, 1400) * env(t, .02, .2), 2.5, .4)


# ------------------------------------------------------------------ the Scours
def pop(f, q):
    t = T(.03)
    return np.sin(2 * np.pi * f * t) * np.exp(-t * q) + .5 * np.sin(2 * np.pi * f * 2.31 * t) * np.exp(-t * q * 1.4)


def click(seed):
    """A throat rattle: dry pops that slow down, or speed up, or stutter."""
    r = np.random.default_rng(seed)
    items, at = [], .02
    n = int(r.integers(9, 20))
    gap = r.uniform(.022, .04) if seed % 2 else r.uniform(.09, .13)
    ratio = r.uniform(1.09, 1.16) if seed % 2 else r.uniform(.84, .91)
    base = r.uniform(900, 1700)
    for k in range(n):
        items.append((at, pop(base * r.uniform(.85, 1.2), r.uniform(230, 420)), r.uniform(.5, 1)))
        at += max(.016, gap) * r.uniform(.85, 1.15)
        gap *= ratio
        if r.random() < .08:
            at += .16
    y = place(at + .2, items)
    n = band(noise(len(y) / SR), 400, 1600)[:len(y)]
    k = np.convolve(np.abs(y), np.ones(900) / 900, "same")
    return reverb(y + n / n.std() * k * .8, 2.2, .38, 300, 3500, .05)


def warp():
    t = T(.7)
    up = np.exp((t - .3) * 14) * (t < .3)
    y = band(noise(.7), 500, 6000) * up
    y = y / np.abs(y).max() * .7
    thump = np.sin(phase(150 * np.exp(-np.maximum(t - .3, 0) * 20) + 35)) * env(np.maximum(t - .3, 0), .003, .07) * (t >= .3)
    return reverb(y + thump, .9, .3)


def burn():
    d = 3
    y = band(noise(d), 1800, 7000) * lfo(d, 18, .3, 1)
    f = 700 + 500 * lfo(d, 9)
    s = band(2 * ((np.cumsum(f) / SR) % 1) - 1, 500, 4000)
    return looped(y / y.std() * .5 + s / s.std() * .45 * lfo(d, 14, .2, 1), .5)


def shriek(d, f0, f1, rough=60):
    t = T(d)
    f = f1 + (f0 - f1) * np.exp(-t * 2.6) + 70 * lfo(d, 24, -1, 1)
    y = np.zeros(len(t))
    for det in (1, 1.013, 1.49, .53):
        y += 2 * ((np.cumsum(f * det) / SR) % 1) - 1
    y *= .65 + .35 * np.sign(np.sin(2 * np.pi * rough * t + 3 * lfo(d, 9)))
    n = band(noise(d), 1200, 6500)
    return band(y, 500, 5500) + n / n.std() * .7


def banish():
    t = T(1.5)
    return reverb(shriek(1.5, 2300, 260) * env(t, .02, .38), 2.6, .5)


def scare():
    t = T(1.7)
    s = shriek(1.7, 1500, 720, 38)
    hit = np.sin(phase(120 * np.exp(-t * 6) + 30)) * env(t, .002, .4)
    return reverb(s / np.abs(s).max() * np.clip(t / .015, 0, 1) * np.exp(-np.maximum(t - .9, 0) * 5) + hit * .9, 2.2, .25)


# ------------------------------------------------------------------ the sky
def eye_open():
    d = 8
    t = T(d)
    swell = np.clip(t / 3.2, 0, 1) ** 2 * np.exp(-np.maximum(t - 4.2, 0) * .8)
    y = np.zeros(len(t))
    for f in (29.1, 43.7, 58.3, 61.7, 87.3, 92.5):
        ph = phase(f * (1 + .06 * t / d) + .8 * lfo(d, 3, -1, 1))
        y += (2 * ((ph / 2 / np.pi) % 1) - 1)
    y = band(y, 25, 620) * swell
    wet = band(noise(d), 150, 900) * lfo(d, 16) ** 3 * np.clip((t - .4) / 1.5, 0, 1) * np.exp(-np.maximum(t - 2.6, 0) * 1.6)
    return reverb(y / np.abs(y).max() + wet / np.abs(wet).max() * .55, 4, .4, 40, 2500)


def metal(d, base, k):
    t = T(d)
    return sum(np.sin(2 * np.pi * base * r * t + rng.random() * 6) * np.exp(-t * k * (1 + .5 * i)) / (1 + .25 * i)
               for i, r in enumerate((1, 1.47, 2.09, 2.76, 3.41, 4.62, 5.9, 7.13)))


def chain_strain():
    d = 3
    t = T(d)
    f = 48 + 40 * t / d + 16 * lfo(d, 7, -1, 1)
    saw = 2 * ((np.cumsum(f) / SR) % 1) - 1
    y = band(saw, 180, 2600) * np.clip(t / 1.2, 0, 1)
    items = [(0, y / np.abs(y).max(), .6)]
    for _ in range(12):
        items.append((rng.uniform(.2, 2.7), metal(.8, rng.uniform(150, 420), 7), .13))
    return reverb(place(3.1, items), 3.5, .45)


def chain_snap():
    crack = band(noise(.4), 300, 8000) * np.exp(-T(.4) * 22)
    items = [(0, crack / np.abs(crack).max(), 1.2), (0, metal(3, 131, 1.6), .5), (.02, metal(2, 205, 2.4), .4)]
    for k in range(18):
        items.append((.15 + k * .1 * rng.uniform(.7, 1.3), metal(.7, rng.uniform(180, 520), 8), .22 * .94 ** k))
    return reverb(place(3.5, items), 4.5, .45)


def giant_land():
    d = 5
    t = T(d)
    y = np.sin(phase(58 * np.exp(-t * 2.2) + 22)) * env(t, .006, 1.1) * 1.4
    r = band(noise(d), 25, 260) * env(t, .02, 1.3)
    deb = band(noise(d), 300, 2500) * env(t, .1, .7)
    return reverb(y + r / np.abs(r).max() * 1.2 + deb / np.abs(deb).max() * .25, 5, .4, 30, 1500)


def giant_step():
    d = 2.6
    t = T(d)
    y = np.sin(phase(46 * np.exp(-t * 3.5) + 24)) * env(t, .01, .5)
    r = band(noise(d), 25, 190) * env(t, .02, .45)
    return reverb(y + r / np.abs(r).max() * .7, 4, .4, 30, 900)


def whisper():
    d = 4
    t = T(d)
    y = sum(band(noise(d), f, f * 1.35, .12) * lfo(d, 7) ** 3 for f in (700, 1150, 2300))
    return reverb(y * np.sin(t / d * np.pi) ** 2, 4, .55)


def ending():
    d = 9
    t = T(d)
    y = np.zeros(len(t))
    for f, at in ((73.4, 0), (110, .5), (146.8, 1), (174.6, 1.6), (220, 2.2), (293.7, 3)):
        y += np.sin(phase(f + .4 * lfo(d, 2, -1, 1))) * np.clip((t - at) / 2, 0, 1) * np.exp(-np.maximum(t - 5, 0) * .8)
    return reverb(y + bell(73.4, 6)[:len(t)] * .5 if len(t) <= len(bell(73.4, 6)) else y, 5, .5)


def main():
    os.makedirs(OUT, exist_ok=True)
    only = set(sys.argv[1:])
    # ten chimes climbing an uneasy scale (D, Eb, F, G, Ab, Bb, B, D, Eb, F#)
    notes = (146.8, 155.6, 174.6, 196.0, 207.7, 233.1, 246.9, 293.7, 311.1, 370.0)
    jobs = {
        "wind": (wind, .6, False), "drone": (drone, .7, False), "dread": (dread, .7, False),
        "void": (void_bed, .7, False), "lamp_hum": (lamp_hum, .6, False), "ember": (ember, .6, False),
        "burn": (burn, .8, False),
        "switch": (switch, .7), "switch_dead": (dead_switch, .7), "heart": (heart,), "breath": (breath, .6),
        "ignite": (ignite,), "lamp_out": (lamp_out,), "door_open": (door_open,), "warp": (warp,),
        "banish": (banish,), "scare": (scare, .98), "eye_open": (eye_open,), "chain_strain": (chain_strain,),
        "chain_snap": (chain_snap, .98), "giant_land": (giant_land, .98), "giant_step": (giant_step,),
        "whisper": (whisper, .7), "ending": (ending,),
    }
    for i in range(4):
        jobs[f"step{i}"] = (step, .7)
    for i in range(6):
        jobs[f"click{i}"] = (lambda i=i: click(i + 1), .9)
    for i, f in enumerate(notes):
        jobs[f"chime{i + 1:02d}"] = (lambda f=f: bell(f), .85)
    for name, job in jobs.items():
        if only and name not in only:
            continue
        save(name, job[0](), job[1] if len(job) > 1 else .9, job[2] if len(job) > 2 else True)
    print(len(jobs), "sounds")


if __name__ == "__main__":
    main()
