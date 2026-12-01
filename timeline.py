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
