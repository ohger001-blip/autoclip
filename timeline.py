"""Data for the timeline in tab ②: where each phrase of a clip sits after cutting, and the shape of the sound.

The drawing and the mouse handling live in timeline.js; this module only prepares what it shows.
"""
import base64
import os
import subprocess

import project
from render import plan_clip

STEP = 0.02     # seconds of sound per waveform value
RATE = 8000     # sample rate the sound is read at - plenty for a picture of loudness
WAVE_FILE = "wave.u8"

HTML = """
<div class="tl-bar">
  <button id="tl-play" class="pri" title="เล่นคลิปตามลำดับที่ตัดไว้ โดยไม่ต้องเรนเดอร์">▶ เล่นตามที่ตัด</button>
  <button id="tl-split" title="ตัดท่อนที่เส้นแดงอยู่ออกเป็นสองท่อน">✂ ตัดแบ่งตรงเส้น</button>
  <button id="tl-left" title="ย้ายท่อนที่เลือกไปก่อนหน้า">◀ ย้าย</button>
  <button id="tl-right" title="ย้ายท่อนที่เลือกไปข้างหลัง">ย้าย ▶</button>
  <button id="tl-del" title="ลบท่อนที่เลือกออกจากคลิป">✕ ลบท่อน</button>
  <button id="tl-undo" title="ย้อนการแก้ไขล่าสุดที่ทำบนไทม์ไลน์">↶ ย้อนกลับ</button>
  <span class="tl-gap"></span>
  <button id="tl-zo" title="ซูมออก">－</button>
  <button id="tl-fit" title="ให้ทั้งคลิปพอดีความกว้าง">พอดีจอ</button>
  <button id="tl-zi" title="ซูมเข้าเพื่อขยับจุดตัดละเอียดขึ้น">＋</button>
</div>
<div id="tl-scroll"><canvas id="tl-canvas" height="140"></canvas></div>
<div id="tl-info"></div>
"""


def source_duration(proj):
    """Length of the project's source video in seconds (probed once, then remembered)."""
    if not proj.get("src_dur"):
        info = project._probe(proj.get("src") or "") if os.path.isfile(proj.get("src") or "") else None
        end = max([p["e"] for p in proj.get("phrases", [])] + [0.0])
        proj["src_dur"] = round(max((info or {}).get("dur") or 0.0, end), 2)
    return proj["src_dur"]


def peaks(proj):
    """Loudness of the source sound, one byte per STEP seconds (cached next to the project)."""
    src = proj.get("src") or ""
    path = os.path.join(proj["dir"], WAVE_FILE)
    if not os.path.isfile(src):
        return b""
    if os.path.isfile(path) and os.path.getmtime(path) >= os.path.getmtime(src) and os.path.getsize(path) > 0:
        with open(path, "rb") as f:
            return f.read()
    try:
        import numpy as np
    except ImportError:
        return b""
    per = int(RATE * STEP)
    block = per * 2 * 4000  # bytes of 16-bit sound read at a time (80 s)
    amps, rest = [], b""
    proc = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", src, "-vn", "-ac", "1",
                             "-ar", str(RATE), "-f", "s16le", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while True:
            data = proc.stdout.read(block)
            if not data:
                break
            data = rest + data
            usable = len(data) - len(data) % (per * 2)
            rest = data[usable:]
            if usable:
                pcm = np.frombuffer(data[:usable], dtype=np.int16).astype(np.int32)
                amps.append(np.abs(pcm).reshape(-1, per).max(axis=1))
    finally:
        proc.stdout.close()
        proc.wait()
    if not amps:
        return b""
    amp = np.concatenate(amps).astype(np.float32)
    top = max(float(np.percentile(amp, 99.5)), 1.0)
    out = (np.clip(amp / top, 0.0, 1.0) ** 0.6 * 255).astype(np.uint8).tobytes()  # quiet speech stays visible
    try:
        with open(path, "wb") as f:
            f.write(out)
    except OSError:
        pass
    return out


# ---------------------------------------------------------------- where the voice really starts
# Whisper times a phrase from well before its first sound (often 0.2-0.8 s). What is in that stretch is what a
# cut should leave out: the smack of the lips, a breath, or nothing at all. Measured once per work from the
# loudness curve above (so it costs nothing extra), kept in each transcript phrase as "on".
ONSETS = 2        # version of the measuring; a work remembers which one its phrases were measured with
_RUN, _NEED = 4, 3  # the voice has started where two values in a row are loud enough, and 3 of 4 (80 ms)
_BACK = 6         # at most this many values (120 ms) of sound that leads straight into the voice are kept
_PAUSE = 8        # values (160 ms): a shorter dip is a consonant being formed, not a pause


def _db(wave):
    """Loudness in dB (0 = the loud parts of the speech) from the bytes peaks() returns: its display curve undone."""
    import numpy as np

    v = np.frombuffer(wave, dtype=np.uint8).astype(np.float32) / 255.0
    return 20.0 * np.log10(np.maximum(v ** (1.0 / 0.6), 1e-5))


def _sustained(hot, a):
    """First place at or after index `a` where the sound stays up (two values in a row, 3 of 4), or None.
    A click is one value long (two at most) with quiet after it, so it does not count."""
    for k in range(max(a, 0), len(hot) - _RUN + 1):
        if hot[k] and hot[k + 1] and int(hot[k:k + _RUN].sum()) >= _NEED:
            return k
    return None


def voice_start(db, floor, s, e, anchor=None):
    """Where a cut before the phrase in [s, e] should begin (seconds), or None when that cannot be told.

    The voice has started at the first place where the sound stays up (a click is over in 20-40 ms). Sound that
    runs straight into the voice - the hiss or puff a word begins with - is kept; a click or a breath with a
    quiet gap after it is not. `floor` is the loudness of the room when nobody speaks.

    anchor: when Whisper says the first sound of the phrase is spoken (the end of its first letter piece). A
    rustle or a long breath also "stays up"; it is passed over only when everything agrees that it is not the
    first word: it begins well before the anchor (0.3 s or more), it is much quieter than the phrase, a quiet gap
    follows it, and the sound stays up again right around the anchor.
    """
    import numpy as np

    i0, i1 = max(0, int(s / STEP)), min(len(db), int(e / STEP) + 1)
    if i1 - i0 < 2 * _RUN:
        return None
    seg = db[i0:i1]
    ref = float(np.percentile(seg, 80))                # how loud this phrase is spoken
    thr = max(floor + 10.0, ref - 24.0)
    quiet = thr - 8.0
    hot = seg >= thr

    def lead(k):
        """(index the cut begins at, whether a quiet value comes right before the sound that leads into k).
        The cut begins one quiet value before that sound - two when the one before is quiet as well, so the voice
        does not set in too abruptly, but never so early that a click just before it comes back in."""
        j = k
        while j > 0 and k - j < _BACK and seg[j - 1] >= quiet:
            j -= 1
        begin = max(j - 1, 0)
        if begin > 0 and seg[begin] < quiet and seg[begin - 1] < quiet:
            begin -= 1
        return begin, j > 0 and bool(seg[j - 1] < quiet)

    k = _sustained(hot, 0)
    if k is None:
        return None
    if anchor is not None:
        lo, hi = anchor - 0.30, anchor + 0.15
        cand = k
        for _ in range(4):  # a rustle, a breath, ...: a few things at most come before the first word
            if (i0 + cand) * STEP >= lo:
                break
            # where this sound ends (two quiet values in a row), and where the sound stays up again after it
            g = next((i for i in range(cand + 1, len(seg) - 1) if seg[i] < quiet and seg[i + 1] < quiet), None)
            nxt = _sustained(hot, g) if g is not None else None
            if nxt is None or (i0 + nxt) * STEP > hi:
                cand = None
                break
            cand = nxt
        if cand is not None and cand != k and (i0 + cand) * STEP >= lo:
            begin, gap = lead(cand)
            if gap and float(seg[k:begin + 1].max()) < ref - 10.0:
                k = cand
    return (i0 + lead(k)[0]) * STEP


def pauses(db, floor, s, e):
    """The pauses inside the phrase in [s, e]: [(begin, end)] in seconds - at `end` the voice sets in again.
    The silence before its first sound is one of them; quiet that lasts to the end of the phrase is not.

    Whisper lets a word that follows a pause begin where the pause begins, so a sound meant for that word
    (render.amount_times) would come in the silence before it; with this it comes with the word.
    """
    import numpy as np

    i0, i1 = max(0, int(s / STEP)), min(len(db), int(e / STEP) + 1)
    if i1 - i0 < 2 * _RUN:
        return []
    seg = db[i0:i1]
    ref = float(np.percentile(seg, 80))                # how loud this phrase is spoken
    hot = seg >= max(floor + 10.0, ref - 24.0)
    out, k = [], 0
    while k < len(seg):
        if hot[k]:
            k += 1
            continue
        nxt = _sustained(hot, k)                       # a click in the pause is passed over
        if nxt is None:
            break
        if nxt - k >= _PAUSE:
            out.append((round((i0 + k) * STEP, 2), round((i0 + nxt) * STEP, 2)))
        k = max(nxt, k + 1)
    return out


def _anchor(p):
    """When the first sound of a transcript phrase is spoken according to Whisper, or None when its first piece
    says too little: Whisper lets the first letter piece of a phrase begin early and end where the voice sets in.
    Only a piece of one or two Thai letters is trusted - a number or a foreign word is several syllables long."""
    words = p.get("words") or []
    t = str(words[0].get("t", "")).strip() if words else ""
    if 1 <= len(t) <= 2 and all("\u0e00" <= ch <= "\u0e7f" for ch in t):
        return float(words[0]["e"])
    return None


def ensure_onsets(proj):
    """Measure, once per work, where the voice starts in every transcript phrase: phrase["on"] is set where a cut
    can begin later than Whisper's phrase start (render.plan_clip uses it), phrase["hush"] lists its pauses (see
    pauses). Needs the source video; without it nothing is marked and the next call tries again. Returns True
    when the phrases were measured now."""
    if proj.get("onsets") == ONSETS or not proj.get("phrases"):
        return False
    wave = peaks(proj)
    if not wave:
        return False
    import numpy as np

    db = _db(wave)
    floor = float(np.percentile(db, 10))
    for p in proj["phrases"]:
        p.pop("on", None)
        p.pop("hush", None)
        start, end = max(0.0, p["s"] - 0.05), p["e"] + 0.10
        t = voice_start(db, floor, start, end, _anchor(p))
        if t is not None and t - start >= 0.08 and t < end - 0.3:
            p["on"] = round(t, 2)
        hush = pauses(db, floor, start, end)
        if hush:
            p["hush"] = [list(x) for x in hush]
    proj["onsets"] = ONSETS
    return True


def view(proj, ci, cfg, sel_pi=None, with_wave=False):
    """Everything the timeline shows for clip `ci` (a JSON-ready dict)."""
    clip = proj["clips"][ci]
    _, spans, total = plan_clip(clip, project.by_id(proj), cfg)
    blocks = []
    for sp in spans:
        blocks.append({"pi": sp["pi"], "text": " ".join(part.strip() for part in sp["text"].split("|")),
                       "s": round(sp["src"][0], 3), "e": round(sp["src"][1], 3), "o": round(sp["out_s"], 3),
                       "len": round(sp["out_e"] - sp["out_s"], 3),
                       "segs": [[round(a, 3), round(b, 3), round(o, 3)] for a, b, o in sp["segs"]],
                       "media": int(sp.get("media") or 0)})
    hook = float(cfg.get("hook_duration", 3)) if cfg.get("hook_enabled", True) and clip.get("hook_text") else 0.0
    cta = float(cfg.get("cta_duration", 3)) if cfg.get("cta_enabled", True) and clip.get("cta_text") else 0.0
    data = {"proj": proj["name"], "ci": ci, "uid": clip.get("uid"), "label": project.clip_label(clip),
            "total": round(total, 3), "dur": source_duration(proj), "blocks": blocks, "sel": sel_pi,
            "hook": round(min(hook, total), 2), "cta": round(min(cta, total), 2),
            "undo": len(proj.get("undo") or [])}
    if with_wave:
        data["step"] = STEP
        data["wave"] = base64.b64encode(peaks(proj)).decode("ascii")
    return data
