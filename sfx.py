"""Sound-effect library.

Built-in sounds are synthesized on first run into sfx/ (no licensing issues). Any audio file you drop into
sfx/ (or upload in the app) also becomes selectable; a file with the same name as a built-in replaces it.
"""
import glob
import math
import os
import random
import wave

import numpy as np

SR = 48000
AUDIO_EXT = (".wav", ".mp3", ".ogg", ".m4a", ".aac", ".flac")

# name -> Thai label shown in the app
LABELS = {
    "whoosh_soft": "วูบ (นุ่ม)",
    "whoosh_fast": "วูบ (เร็ว)",
    "riser": "ไต่ขึ้น (Riser)",
    "swoosh_down": "วูบลง",
    "glitch": "กลิตช์",
    "pop": "ป๊อป",
    "bubble": "ฟองอากาศ",
    "click": "คลิก",
    "tick": "ติ๊ก",
    "boing": "ดึ๋ง",
    "sparkle": "วิบวับ",
    "ding": "ติ๊ง",
    "notify": "แจ้งเตือน",
    "cash": "เงินเข้า (ka-ching)",
    "boom": "บูม (เบส)",
    "camera": "ชัตเตอร์กล้อง",
    "typing": "พิมพ์ดีด",
}

# groups used by the "random" choice of each event
GROUPS = {
    "transition": ["whoosh_soft", "whoosh_fast", "swoosh_down", "glitch"],
    "accent": ["pop", "bubble", "click", "boing", "sparkle"],
    "money": ["cash", "ding", "sparkle"],
    "end": ["ding", "notify", "cash", "sparkle"],
    "open": ["whoosh_fast", "riser", "boom", "glitch"],
}
RANDOM = "random"
NONE = "none"


# ---------------------------------------------------------------- synthesis helpers
def _t(sec):
    return np.arange(int(SR * sec)) / SR


def _env(n, attack, decay_rate):
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    return a * np.exp(-decay_rate * t)


def _noise(sec, seed=1):
    return np.random.default_rng(seed).standard_normal(int(SR * sec))


def _lowpass(x, cutoff_hz):
    """One-pole low-pass; cutoff may be a scalar or a per-sample array."""
    cut = np.broadcast_to(np.asarray(cutoff_hz, dtype=float), x.shape)
    alpha = 1 - np.exp(-2 * math.pi * cut / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):
        acc += alpha[i] * (x[i] - acc)
        y[i] = acc
    return y


def _highpass(x, cutoff_hz):
    return x - _lowpass(x, cutoff_hz)


def _sweep(f0, f1, sec, curve="exp"):
    t = _t(sec)
    if curve == "exp":
        f = f0 * (f1 / f0) ** (t / sec)
    else:
        f = f0 + (f1 - f0) * t / sec
    return np.sin(2 * math.pi * np.cumsum(f) / SR)


def _bell(freq, sec, decay=4.0, partials=((1, 1), (2.76, .35), (5.4, .15))):
    t = _t(sec)
    return sum(a * np.sin(2 * math.pi * freq * m * t) * np.exp(-decay * m ** .5 * t) for m, a in partials)


def _pad(x, sec):
    out = np.zeros(int(SR * sec))
    out[:len(x)] += x[:len(out)]
    return out


def _mix_at(base, x, at):
    i = int(at * SR)
    end = min(len(base), i + len(x))
    base[i:end] += x[:end - i]
    return base


# ---------------------------------------------------------------- sounds
def _whoosh(sec, lo, hi, seed):
    n = _noise(sec, seed)
    t = _t(sec)
    shape = np.sin(math.pi * t / sec) ** 2  # swell in and out
    cut = lo + (hi - lo) * shape
    return _highpass(_lowpass(n, cut), 150) * shape


def s_whoosh_soft():
    return _whoosh(0.55, 300, 2500, 3) * 1.4


def s_whoosh_fast():
    return _whoosh(0.28, 600, 6000, 5) * 1.2


def s_riser():
    sec = 0.9
    t = _t(sec)
    amp = (t / sec) ** 2
    tone = _sweep(180, 1400, sec) * 0.35
    air = _lowpass(_noise(sec, 7), 400 + 6000 * (t / sec)) * 1.2
    x = (tone + air) * amp
    x[-int(SR * 0.02):] *= np.linspace(1, 0, int(SR * 0.02))
    return x


def s_swoosh_down():
    sec = 0.45
    t = _t(sec)
    shape = np.sin(math.pi * t / sec) ** 2
    return (_lowpass(_noise(sec, 9), 6000 - 5200 * t / sec) * 1.3 + _sweep(900, 150, sec) * .2) * shape


def s_glitch():
    rng = np.random.default_rng(11)
    out = []
    for _ in range(9):
        seg = int(SR * rng.uniform(0.02, 0.045))
        if rng.random() < 0.5:
            f = rng.choice([220, 440, 880, 1760])
            out.append(np.sign(np.sin(2 * math.pi * f * np.arange(seg) / SR)) * 0.35)
        else:
            out.append(rng.standard_normal(seg) * 0.4)
        out.append(np.zeros(int(SR * rng.uniform(0, 0.02))))
    return np.concatenate(out)


def s_pop():
    sec = 0.16
    return _sweep(1400, 260, sec) * _env(int(SR * sec), 0.002, 28) * 0.9


def s_bubble():
    sec = 0.14
    return _sweep(280, 1100, sec) * _env(int(SR * sec), 0.003, 22) * 0.8


def s_click():
    sec = 0.04
    n = _highpass(_noise(sec, 13), 1500) * _env(int(SR * sec), 0.0005, 160) * 0.6
    tone = np.sin(2 * math.pi * 2200 * _t(sec)) * _env(int(SR * sec), 0.0005, 120) * 0.4
    return n + tone


def s_tick():
    sec = 0.03
    return np.sin(2 * math.pi * 4200 * _t(sec)) * _env(int(SR * sec), 0.0003, 200) * 0.7


def s_boing():
    sec = 0.6
    t = _t(sec)
    f = 260 + 90 * np.sin(2 * math.pi * 11 * t) * np.exp(-5 * t) + 120 * t
    return np.sin(2 * math.pi * np.cumsum(f) / SR) * _env(len(t), 0.004, 6) * 0.8


def s_sparkle():
    rng = np.random.default_rng(17)
    base = np.zeros(int(SR * 0.9))
    for k in range(14):
        f = rng.uniform(2600, 6200)
        x = np.sin(2 * math.pi * f * _t(0.18)) * _env(int(SR * 0.18), 0.001, 30) * rng.uniform(.15, .35)
        _mix_at(base, x, k * 0.045 + rng.uniform(0, 0.02))
    return base


def s_ding():
    return _bell(1568, 1.3, 3.5) * 0.6


def s_notify():
    base = np.zeros(int(SR * 0.9))
    _mix_at(base, _bell(1319, 0.7, 6) * .5, 0)
    _mix_at(base, _bell(1760, 0.75, 5) * .5, 0.13)
    return base


def s_cash():
    base = np.zeros(int(SR * 1.1))
    drawer = _lowpass(_noise(0.07, 19), 3000) * _env(int(SR * 0.07), 0.001, 40) * 0.6
    _mix_at(base, drawer, 0)
    _mix_at(base, s_click() * 0.8, 0.05)
    t = _t(1.0)
    trem = 1 + 0.25 * np.sin(2 * math.pi * 18 * t)
    chord = sum(_bell(f, 1.0, 4.5, ((1, 1), (2.0, .3))) for f in (2093, 2637, 3136)) * trem * 0.22
    _mix_at(base, chord, 0.1)
    return base


def s_boom():
    sec = 1.4
    t = _t(sec)
    body = _sweep(90, 32, sec) * np.exp(-3.2 * t)
    hit = _lowpass(_noise(0.08, 23), 900) * _env(int(SR * 0.08), 0.001, 50) * 0.8
    return (_pad(hit, sec) + body) * 0.95


def s_camera():
    base = np.zeros(int(SR * 0.25))
    for at, seed in ((0, 29), (0.09, 31)):
        burst = _highpass(_noise(0.035, seed), 1200) * _env(int(SR * 0.035), 0.0005, 90) * 0.7
        _mix_at(base, burst, at)
    return base


def s_typing():
    rng = np.random.default_rng(37)
    base = np.zeros(int(SR * 1.0))
    at = 0.0
    for _ in range(9):
        key = _highpass(_noise(0.03, int(rng.integers(1000))), rng.uniform(1500, 3000))
        key = key * _env(len(key), 0.0003, 180) * rng.uniform(.35, .6)
        _mix_at(base, key, at)
        at += rng.uniform(0.07, 0.12)
    return base


SYNTH = {name: globals()["s_" + name] for name in LABELS}


def _write_wav(path, x):
    x = np.asarray(x, dtype=float)
    peak = np.max(np.abs(x)) or 1.0
    x = x / peak * 0.89  # ~ -1 dBFS
    fade = min(len(x), int(SR * 0.005))
    x[-fade:] *= np.linspace(1, 0, fade)
    pcm = (x * 32767).astype("<i2")
    stereo = np.repeat(pcm[:, None], 2, axis=1).tobytes()
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(stereo)


# ---------------------------------------------------------------- library
# Sounds generated by AutoClip <= v1.7 (exact file sizes). They are replaced by the new built-ins;
# a file of any other size is the user's own and is left alone.
_LEGACY = {"pop.wav": 34560, "ding.wav": 172800, "whoosh.wav": 96000}  # PCM data bytes; header adds < 200


def _drop_legacy(sfx_dir):
    for fn, size in _LEGACY.items():
        path = os.path.join(sfx_dir, fn)
        try:
            if 0 < os.path.getsize(path) - size < 200:
                os.remove(path)
        except OSError:
            pass


def ensure_sfx(sfx_dir, log=print):
    """Create missing built-in sounds; return {name: path} for every sound in sfx/."""
    os.makedirs(sfx_dir, exist_ok=True)
    _drop_legacy(sfx_dir)
    for name, fn in SYNTH.items():
        if not glob.glob(os.path.join(sfx_dir, name + ".*")):
            try:
                _write_wav(os.path.join(sfx_dir, name + ".wav"), fn())
            except Exception as e:
                log(f"สร้างเสียง {name} ไม่สำเร็จ: {e}")
    return library(sfx_dir)


def library(sfx_dir):
    out = {}
    for path in sorted(glob.glob(os.path.join(sfx_dir, "*"))):
        stem, ext = os.path.splitext(os.path.basename(path))
        if ext.lower() in AUDIO_EXT and stem not in out:
            out[stem] = path
    return out


def label(name):
    return LABELS.get(name, name)


def choices(lib):
    """Dropdown choices: (label, value) pairs — none, random, built-ins, then the user's own files."""
    built = [(LABELS[n], n) for n in LABELS if n in lib]
    own = sorted((n, n) for n in lib if n not in LABELS)
    return [("ไม่มีเสียง", NONE), ("สุ่ม (เปลี่ยนทุกครั้ง)", RANDOM)] + built + [(f"📁 {a}", b) for a, b in own]


def pick(choice, group, lib, rng=random):
    """Resolve a dropdown value to a file path (or None)."""
    if not choice or choice == NONE:
        return None
    if choice == RANDOM:
        pool = [n for n in GROUPS.get(group, []) if n in lib] or list(lib)
        return lib[rng.choice(pool)] if pool else None
    return lib.get(choice)
