"""AutoClip — local web UI: drop a product review, get affiliate-ready short clips.

Flow: 1) วิเคราะห์ (transcribe + Claude picks clips) → edit subtitles in the table → 2) เรนเดอร์.
"""
import json
import os
import re
import time
import traceback

import gradio as gr

from config import (APP_DIR, FONTS, LABEL_KEYS, LABEL_TEMPLATES, STYLE_KEYS, TEMPLATES, load_settings,
                    save_settings)
from highlight import select_clips
from render import preview_clip, render_clip
import shutil

import sfx as sfxlib
from sfx import ensure_sfx
from transcribe import build_phrases, transcribe
import updater

CFG = load_settings()
HEADERS = ["คลิป", "ชนิด", "เวลาในคลิปต้นฉบับ", "ข้อความ (แก้ได้)"]


def _safe(name):
    return re.sub(r"[^\w\-]+", "_", name)[:40] or "video"


def _path(f):
    return None if not f else (f if isinstance(f, str) else f.name)


def _mmss(x):
    return f"{int(x // 60)}:{x % 60:04.1f}"


SFX_DIR = os.path.join(APP_DIR, "sfx")
SFX_EVENTS = [("sfx_open", "ตอนเปิดคลิป", "open"), ("sfx_cut", "ตอนตัดข้ามท่อน", "transition"),
              ("sfx_keyword", "ท่อนที่มีคีย์เวิร์ด", "accent"), ("sfx_price", "ท่อนพูดถึงราคา / โปร / ตัวเลข", "money"),
              ("sfx_cta", "ตอนป้าย CTA ขึ้น", "end"), ("sfx_typing", "เสียงพิมพ์ (เฉพาะเอฟเฟคพิมพ์ดีด)", "accent")]
INT_KEYS = {"sfx_level", "caption_size", "caption_syllables", "caption_pos_pct", "outline_width", "bg_opacity",
            "hook_size", "hook_opacity", "hook_pos_pct", "hook_outline_width",
            "cta_size", "cta_opacity", "cta_pos_pct", "cta_outline_width"}
FONT_SAME = "ตามฟอนต์ซับ"  # label font choice meaning "use the subtitle font" (stored as "")

ANIM_LABELS = {"ไม่มี": "none", "เด้ง (Pop)": "pop", "เด้งดึ๋ง (Bounce)": "bounce", "ลอยขึ้น (Slide up)": "slide",
               "ค่อย ๆ ปรากฏ (Fade)": "fade", "ซูมเข้า (Zoom)": "zoom", "พิมพ์ดีด (Typewriter)": "type"}
STYLE_LABELS = {"ขอบ": "outline", "กล่องพื้นหลัง": "box", "เรืองแสง": "glow", "เงานุ่ม": "shadow"}
KW_LABELS = {"ไม่ไฮไลท์": "none", "เปลี่ยนสี": "color", "เปลี่ยนสี + ใหญ่ขึ้น": "color_big",
             "เปลี่ยนสี + เด้ง": "color_pop"}


def _label(mapping, value):
    return next((k for k, v in mapping.items() if v == value), next(iter(mapping)))


def _style(*vals):
    """UI values (in STYLE_KEYS order) -> cfg dict."""
    d = dict(zip(STYLE_KEYS, vals))
    for k in INT_KEYS:
        d[k] = int(d[k])
    d["animation"] = ANIM_LABELS.get(d["animation"], d["animation"])
    d["text_style"] = STYLE_LABELS.get(d["text_style"], d["text_style"])
    d["keyword_fx"] = KW_LABELS.get(d["keyword_fx"], d["keyword_fx"])
    d["active_word"] = bool(d["active_word"])
    for p in ("hook", "cta"):
        d[p + "_anim"] = ANIM_LABELS.get(d[p + "_anim"], d[p + "_anim"])
        d[p + "_style"] = STYLE_LABELS.get(d[p + "_style"], d[p + "_style"])
        d[p + "_keyword_fx"] = KW_LABELS.get(d[p + "_keyword_fx"], d[p + "_keyword_fx"])
        d[p + "_font"] = "" if d[p + "_font"] in (FONT_SAME, None) else str(d[p + "_font"]).strip()
        d[p + "_enabled"] = bool(d[p + "_enabled"])
        d[p + "_duration"] = float(d[p + "_duration"])
    return d


def _ui_value(key, value):
    """Stored setting -> what its control shows (Thai choice labels)."""
    base = key.split("_", 1)[1] if key.startswith(("hook_", "cta_")) else None  # label setting without prefix
    if key == "animation" or base == "anim":
        return _label(ANIM_LABELS, value)
    if key == "text_style" or base == "style":
        return _label(STYLE_LABELS, value)
    if key == "keyword_fx" or base == "keyword_fx":
        return _label(KW_LABELS, value)
    if base == "font":
        return value or FONT_SAME
    return value


def apply_template(name):
    t = TEMPLATES.get(name)
    if not t:
        return [gr.update() for _ in STYLE_KEYS]
    return [gr.update(value=_ui_value(k, t[k])) if k in t else gr.update() for k in STYLE_KEYS]


def apply_label_template(name, prefix):
    """Fill one label's controls (in LABEL_KEYS order) from a label template."""
    t = LABEL_TEMPLATES.get(name)
    if not t:
        return [gr.update() for _ in LABEL_KEYS]
    return [gr.update(value=_ui_value(f"{prefix}_{k}", t[k])) if k in t else gr.update() for k in LABEL_KEYS]


def _label_tab(p, name, pos_label, dur_label):
    """Controls of one label (hook / CTA) - the same set as the subtitle tab. Returns ({key: control}, template)."""
    def v(k):
        return _ui_value(f"{p}_{k}", CFG[f"{p}_{k}"])

    c = {}
    with gr.Row(equal_height=True):
        c["enabled"] = gr.Checkbox(value=v("enabled"), label=f"แสดงป้าย{name}", scale=1, min_width=150)
        tmpl = gr.Dropdown(list(LABEL_TEMPLATES), value=None, label="เทมเพลตป้าย (เลือกแล้วปรับต่อได้)", scale=3)
    with gr.Row():
        c["font"] = gr.Dropdown([FONT_SAME] + FONTS, value=v("font"), label="ฟอนต์", allow_custom_value=True)
        c["anim"] = gr.Dropdown(list(ANIM_LABELS), value=v("anim"), label="เอฟเฟคตอนขึ้น")
    c["style"] = gr.Radio(list(STYLE_LABELS), value=v("style"), label="สไตล์ตัวอักษร")
    with gr.Row():
        c["text_color"] = gr.ColorPicker(value=v("text_color"), label="ตัวอักษร")
        c["box_color"] = gr.ColorPicker(value=v("box_color"), label="ขอบ/กล่อง/แสง/เงา")
        c["highlight_color"] = gr.ColorPicker(value=v("highlight_color"), label="คีย์เวิร์ด")
    with gr.Row():
        c["size"] = gr.Slider(30, 160, value=v("size"), step=2, label="ขนาดฟอนต์")
        c["outline_width"] = gr.Slider(0, 16, value=v("outline_width"), step=1, label="ความหนาขอบ / ขอบกล่อง")
    with gr.Row():
        c["opacity"] = gr.Slider(0, 100, value=v("opacity"), step=5, label="ความทึบกล่อง/เงา (%)")
        c["keyword_fx"] = gr.Dropdown(list(KW_LABELS), value=v("keyword_fx"), label="ไฮไลท์คีย์เวิร์ด")
    with gr.Row():
        c["pos_pct"] = gr.Slider(2, 95, value=v("pos_pct"), step=1, label=pos_label)
        c["duration"] = gr.Slider(1, 8, value=v("duration"), step=0.5, label=dur_label)
    gr.Markdown("ข้อความของป้ายแก้ได้ในแท็บ ② · ใส่ `|` เพื่อขึ้นบรรทัดใหม่ · คำที่อยู่ในแถวคีย์เวิร์ดจะถูกไฮไลท์")
    return c, tmpl


def _table(sel, by_id):
    """Flatten clips into editable rows; `rows` remembers what each row maps back to."""
    data, rows = [], []
    for ci, c in enumerate(sel["clips"]):
        label = f"{ci + 1}. {c['title']}"
        data.append([label, "ฮุก (ป้ายบน)", "", c.get("hook_text", "")])
        rows.append((ci, "hook", None))
        data.append([label, "คีย์เวิร์ด (คั่นด้วย ,)", "", ", ".join(c.get("keywords", []))])
        rows.append((ci, "keywords", None))
        for pi, ph in enumerate(c["phrases"]):
            p = by_id[ph["id"]]
            data.append([label, f"ซับ {pi + 1}", f"{_mmss(p['s'])}–{_mmss(p['e'])}", ph["text"]])
            rows.append((ci, "sub", pi))
        data.append([label, "CTA (ป้ายท้าย)", "", c.get("cta_text", "")])
        rows.append((ci, "cta", None))
    return data, rows


_TIME_RE = re.compile(r"^\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*[–\-~]\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*$")


def _parse_range(txt):
    """'1:45.0–1:49.5' or '105-109.5' -> (105.0, 109.5); None if it doesn't parse."""
    m = _TIME_RE.match(str(txt or ""))
    if not m:
        return None
    a = int(m.group(1) or 0) * 60 + float(m.group(2))
    b = int(m.group(3) or 0) * 60 + float(m.group(4))
    return a, b


def _apply_table(state, table):
    texts = [str(x) if x is not None else "" for x in table.iloc[:, 3].tolist()]
    times = [str(x) if x is not None else "" for x in table.iloc[:, 2].tolist()]
    if len(texts) != len(state["rows"]):
        raise ValueError("จำนวนแถวในตารางไม่ตรงกับตอนวิเคราะห์ (อย่าเพิ่มหรือลบแถว) กดวิเคราะห์ใหม่อีกครั้ง")
    clips = json.loads(json.dumps(state["sel"]["clips"]))
    by_id = {p["id"]: p for p in state["phrases"]}
    for row, ((ci, kind, pi), text, tm) in enumerate(zip(state["rows"], texts, times), 1):
        if kind == "sub":
            ph = clips[ci]["phrases"][pi]
            orig = by_id[ph["id"]]
            if tm.strip() != f"{_mmss(orig['s'])}–{_mmss(orig['e'])}":
                rng = _parse_range(tm)
                if not rng or rng[1] - rng[0] < 0.2 or rng[1] - rng[0] > 60:
                    raise ValueError(f"แถว {row}: เวลา '{tm}' ไม่ถูกต้อง ใช้รูปแบบ นาที:วินาที–นาที:วินาที "
                                     f"เช่น 1:45.0–1:49.5 (ยาว 0.2–60 วินาที)")
                ph["s"], ph["e"] = rng
    for (ci, kind, pi), text in zip(state["rows"], texts):
        text = text.strip()
        if kind == "hook":
            clips[ci]["hook_text"] = text
        elif kind == "cta":
            clips[ci]["cta_text"] = text
        elif kind == "keywords":
            clips[ci]["keywords"] = [k.strip() for k in text.split(",") if k.strip()]
        elif kind == "sub":
            clips[ci]["phrases"][pi]["text"] = text
    return clips


def resplit(state, table, syl):
    """Re-break every subtitle row automatically (overwrites manual '|' edits)."""
    if not state or table is None:
        raise gr.Error("กดวิเคราะห์ก่อน")
    from render import smart_split

    df = table.copy()
    n = 0
    for row, (ci, kind, pi) in enumerate(state["rows"]):
        if kind == "sub" and row < len(df):
            df.iat[row, 3] = " | ".join(smart_split(str(df.iat[row, 3] or ""), int(syl)))
            n += 1
    gr.Info(f"แบ่งวรรคใหม่ {n} แถว (ประมาณ {int(syl)} พยางค์ต่อบรรทัด)")
    return df


# ---------------------------------------------------------------- step 1
def analyze(video, context, n_clips, min_s, max_s, syl=6, progress=gr.Progress()):
    logs = []

    def log(msg):
        logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def out(table=None, state=None, tab=None, video=None):
        return ("\n".join(logs), (table if table is not None else gr.update()), state, (tab or gr.update()),
                (video if video is not None else gr.update()))

    src = _path(video)
    if not src:
        log("ยังไม่ได้ใส่ไฟล์วิดีโอ")
        yield out()
        return
    if not os.environ.get("ANTHROPIC_API_KEY"):
        log("ไม่พบ ANTHROPIC_API_KEY ในไฟล์ .env")
        yield out()
        return
    if min_s > max_s:
        min_s, max_s = max_s, min_s
    try:
        log("1/2 ถอดเสียงภาษาไทย…")
        yield out()
        words = transcribe(src, os.path.join(APP_DIR, "cache"), CFG["whisper_model"], context, log,
                           lambda f, d="": progress(0.85 * f, desc=d))
        phrases = build_phrases(words)
        if not phrases:
            log("ไม่พบเสียงพูดในคลิปนี้")
            yield out()
            return
        log(f"ได้ {len(words)} คำ / {len(phrases)} ท่อน")
        log("2/2 ให้ Claude เลือกท่อนไฮไลท์…")
        progress(0.88, desc="Claude กำลังอ่านบทและเลือกท่อนไฮไลท์ (ประมาณ 30–90 วินาที)")
        yield out()
        sel = select_clips(phrases, int(n_clips), int(min_s), int(max_s), context, CFG["claude_model"], log,
                           syllables=int(syl))
        if not sel["clips"]:
            log("Claude ไม่ได้เลือกคลิปใดเลย ลองปรับความยาวหรือจำนวนคลิป")
            yield out()
            return
        name = _safe(os.path.splitext(os.path.basename(src))[0])
        out_dir = os.path.join(APP_DIR, "outputs", f"{name}_{time.strftime('%Y%m%d-%H%M%S')}")
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "selection.json"), "w", encoding="utf-8") as f:
            json.dump(sel, f, ensure_ascii=False, indent=2)
        by_id = {p["id"]: p for p in phrases}
        data, rows = _table(sel, by_id)
        state = {"src": src, "out_dir": out_dir, "phrases": phrases, "sel": sel, "rows": rows}
        progress(1.0, desc="เสร็จ")
        log("เสร็จ → ไปแท็บ ② ตรวจ/แก้ซับ แล้ว ③ ปรับสไตล์ และ ④ เรนเดอร์")
        yield out(data, state, gr.Tabs(selected="edit"), src)
    except Exception as e:
        log(f"ผิดพลาด: {e}")
        log(traceback.format_exc()[-1500:])
        yield out()


# ---------------------------------------------------------------- preview
def preview(state, video, table, *style_vals):
    """Live preview: a short looping clip, re-rendered whenever a style control changes."""
    cfg = {**CFG, **_style(*style_vals)}
    sample = {"text": "ตัวอย่างซับ ราคาแค่ 990 บาท คุ้มมาก", "keywords": ["990", "ตะกร้า"],
              "hook_text": "ตัวอย่างป้ายฮุก | ลดเหลือ 990 บาท", "cta_text": "กดตะกร้าเลย"}
    at = 1.0
    src = state["src"] if state else _path(video)
    if state:
        try:
            clips = _apply_table(state, table)
            ph = clips[0]["phrases"][0]
            by_id = {p["id"]: p for p in state["phrases"]}
            sample = {"text": ph["text"], "keywords": clips[0].get("keywords", []),
                      "hook_text": clips[0].get("hook_text", ""),
                      "cta_text": (clips[0].get("cta_text") or "กดตะกร้าเลย")}
            at = by_id[ph["id"]]["s"] + 0.3
        except Exception:
            pass
    work = os.path.join(APP_DIR, "cache", "_preview")
    os.makedirs(work, exist_ok=True)
    for fn in os.listdir(work):  # keep the folder small
        if fn.startswith("preview_"):
            try:
                os.remove(os.path.join(work, fn))
            except OSError:
                pass
    try:
        return preview_clip(src, at, sample, cfg, os.path.join(work, f"preview_{time.time_ns()}.mp4"), work)
    except Exception as e:
        gr.Warning(f"สร้างตัวอย่างไม่สำเร็จ: {str(e)[:200]}")
        return None


# ---------------------------------------------------------------- step 2
def render_all(state, table, cta_all, music, subtitles, use_sfx, zoom, *style_vals, progress=gr.Progress()):
    logs = []

    def log(msg):
        logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def out(gallery=None, files=None, notes=""):
        return "\n".join(logs), gallery or [], files or [], notes

    if not state:
        log("กด '1. วิเคราะห์' ก่อน")
        yield out()
        return
    style = _style(*style_vals)
    save_settings(style)
    cfg = {**CFG, **style}
    try:
        clips = _apply_table(state, table)
    except Exception as e:
        log(str(e))
        yield out()
        return

    src, out_dir = state["src"], state["out_dir"]
    by_id = {p["id"]: p for p in state["phrases"]}
    with open(os.path.join(out_dir, "selection_edited.json"), "w", encoding="utf-8") as f:
        json.dump(clips, f, ensure_ascii=False, indent=2)
    sfx = ensure_sfx(SFX_DIR, log)
    gallery, files, notes = [], [], []
    try:
        for i, clip in enumerate(clips, 1):
            if cta_all.strip():
                clip["cta_text"] = cta_all.strip()
            out_path = os.path.join(out_dir, f"clip{i:02d}.mp4")
            log(f"เรนเดอร์คลิป {i}/{len(clips)}: {clip['title']}")
            progress((i - 1) / len(clips), desc=f"เรนเดอร์คลิป {i}/{len(clips)}")
            yield out(gallery, files, "\n\n---\n\n".join(notes))
            try:
                dur = render_clip(src, clip, by_id, out_path, os.path.join(out_dir, f"_work{i:02d}"), cfg, sfx,
                                  _path(music), subtitles, use_sfx, zoom, log)
            except Exception as e:
                log(f"  คลิป {i} เรนเดอร์ไม่สำเร็จ: {e}")
                continue
            tags = " ".join(h if h.startswith("#") else "#" + h for h in clip.get("hashtags", []))
            post = f"{clip.get('caption', '')}\n\n{tags}".strip()
            with open(out_path.replace(".mp4", ".txt"), "w", encoding="utf-8") as f:
                f.write(post + "\n")
            gallery.append((out_path, f"{i}. {clip['title']} ({dur:.0f}s)"))
            files += [out_path, out_path.replace(".mp4", ".txt")]
            notes.append(f"**คลิป {i} — {clip['title']}** · {dur:.0f} วิ · มุมขาย: {clip.get('angle', '-')}\n\n{post}")
            log(f"  ✓ เสร็จ ({dur:.0f} วิ)")
            yield out(gallery, files, "\n\n---\n\n".join(notes))
        log(f"เสร็จทั้งหมด · ไฟล์อยู่ที่ {out_dir}")
        log("แก้ซับเพิ่มได้ในตาราง แล้วกดเรนเดอร์ซ้ำ (ไม่ต้องวิเคราะห์ใหม่)")
        yield out(gallery, files, "\n\n---\n\n".join(notes))
    except Exception as e:
        log(f"ผิดพลาด: {e}")
        log(traceback.format_exc()[-1500:])
        yield out(gallery, files, "\n\n---\n\n".join(notes))


# ---------------------------------------------------------------- sound effects
def play_sfx(choice, group):
    lib = ensure_sfx(SFX_DIR)
    return sfxlib.pick(choice, group, lib)


def upload_sfx(files):
    added = []
    for f in files or []:
        path = _path(f)
        name = os.path.basename(path)
        if os.path.splitext(name)[1].lower() in sfxlib.AUDIO_EXT:
            shutil.copy2(path, os.path.join(SFX_DIR, name))
            added.append(os.path.splitext(name)[0])
    ch = sfxlib.choices(ensure_sfx(SFX_DIR))
    msg = f"เพิ่มเสียงแล้ว: {', '.join(added)} (เลือกได้ในรายการ หัวข้อ 📁)" if added else "ไม่มีไฟล์เสียงที่ใช้ได้"
    return [gr.update(choices=ch) for _ in SFX_EVENTS] + [msg, None]


# ---------------------------------------------------------------- self-update
def check_update():
    try:
        has, loc, rem, changelog = updater.check(CFG)
    except Exception as e:
        return f"เช็กอัปเดตไม่ได้: {str(e)[:200]}", gr.update(visible=False)
    if not has:
        return f"ใช้เวอร์ชันล่าสุดอยู่แล้ว (v{loc})", gr.update(visible=False)
    return (f"**มีเวอร์ชันใหม่ v{rem}** (ตอนนี้ v{loc})\n\n{_format_changelog(changelog)}", gr.update(visible=True))


def _format_changelog(text, show=2):
    """Latest `show` versions in full; older ones folded into a collapsible section."""
    parts = [p.strip() for p in re.split(r"(?m)^## ", text) if p.strip()]

    def fmt(p):
        head, _, body = p.partition("\n")
        return f"**{head.strip()}**\n\n{body.strip()}"

    out = "\n\n".join(fmt(p) for p in parts[:show])
    if len(parts) > show:
        older = "\n\n".join(fmt(p) for p in parts[show:])
        out += f"\n\n<details><summary>เวอร์ชันก่อนหน้า ({len(parts) - show})</summary>\n\n{older}\n\n</details>"
    return out


def auto_check():
    msg, btn = check_update()
    return msg, btn, gr.update(open=msg.startswith("**มีเวอร์ชันใหม่"))


def do_update(progress=gr.Progress()):
    logs = []
    try:
        updater.apply(CFG, logs.append, lambda f, d="": progress(f, desc=d))
    except Exception as e:
        raise gr.Error(f"อัปเดตไม่สำเร็จ: {str(e)[:500]}", duration=None)
    progress(1.0, desc="รีสตาร์ท…")
    updater.restart_soon()
    logs.append("กำลังรีสตาร์ทโปรแกรม… หน้านี้จะรีเฟรชเองเมื่อพร้อม")
    return "\n\n".join(logs), gr.update(visible=False)


# Runs in the browser after a successful update: shows a moving bar, waits for the
# old server to exit, polls until the new one answers, then reloads the page.
RELOAD_JS = """
async () => {
  const box = document.createElement('div');
  box.style.cssText = 'position:fixed;inset:0;z-index:99999;background:rgba(0,0,0,.75);display:flex;' +
    'flex-direction:column;align-items:center;justify-content:center;color:#fff;font:600 18px sans-serif;gap:16px';
  box.innerHTML = '<div id="ac-msg">กำลังรีสตาร์ทโปรแกรม…</div>' +
    '<div style="width:360px;height:10px;background:#444;border-radius:5px;overflow:hidden">' +
    '<div id="ac-bar" style="height:100%;width:0;background:#f59e0b;transition:width .4s"></div></div>';
  document.body.appendChild(box);
  const bar = box.querySelector('#ac-bar'), msg = box.querySelector('#ac-msg');
  let pct = 0;
  const tick = setInterval(() => { pct = Math.min(pct + (95 - pct) * 0.08, 95); bar.style.width = pct + '%'; }, 400);
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  await sleep(4000);
  for (let i = 0; i < 180; i++) {
    try {
      const r = await fetch(window.location.pathname + '?t=' + Date.now(), {cache: 'no-store'});
      if (r.ok) { clearInterval(tick); bar.style.width = '100%'; msg.textContent = 'พร้อมแล้ว กำลังโหลดหน้าใหม่…';
                  await sleep(600); window.location.reload(); return; }
    } catch (e) {}
    await sleep(1000);
  }
  clearInterval(tick);
  msg.textContent = 'โปรแกรมยังไม่กลับมา ลองเปิด run.bat ใหม่ แล้วกด F5';
}
"""


# ---------------------------------------------------------------- UI
# Edit tab: highlight the subtitle rows whose source time range contains the video's current time,
# and seek the video when a time cell is clicked.
SYNC_JS = """
<script>
(() => {
  const RE = /(\\d+):(\\d+(?:\\.\\d+)?)\\s*[–-]\\s*(\\d+):(\\d+(?:\\.\\d+)?)/;
  const range = (txt) => { const m = RE.exec(txt || ""); return m ? [(+m[1]) * 60 + (+m[2]), (+m[3]) * 60 + (+m[4])] : null; };
  const vid = () => document.querySelector("#src-video video");
  let lastKey = "";
  setInterval(() => {
    const v = vid(), tbl = document.querySelector("#sub-table");
    if (!v || !tbl) return;
    const t = v.currentTime;
    let first = null, key = "";
    tbl.querySelectorAll('[role="row"].virtual-row, tbody tr').forEach((tr, i) => {
      const td = tr.querySelector('[role="gridcell"][data-col="2"]') || tr.querySelectorAll("td")[2];
      const r = range(td && td.innerText);
      const on = !!r && t >= r[0] - 0.05 && t <= r[1] + 0.15;
      tr.classList.toggle("ac-playing", on);
      if (on) { key += i + ","; if (!first) first = tr; }
    });
    if (first && key !== lastKey && !v.paused) first.scrollIntoView({block: "nearest", behavior: "smooth"});
    lastKey = key;
  }, 250);
  document.addEventListener("click", (e) => {
    if (!e.target.closest || e.target.closest("input, textarea")) return;
    const td = e.target.closest('#sub-table [role="gridcell"][data-col="2"]');
    if (!td) return;
    const r = range(td.innerText), v = vid();
    if (r && v) { v.currentTime = r[0]; v.play(); }
  }, true);
})();
</script>
"""

CSS = """
#pv-col { position: sticky; top: 8px; align-self: flex-start; }
#pv-col video { max-height: 78vh; }
#src-col { position: sticky; top: 8px; align-self: flex-start; }
#src-col video { max-height: 70vh; }
#sub-table .ac-playing [role="gridcell"], #sub-table tr.ac-playing td { background: rgba(245, 158, 11, .30) !important; }
#sub-table [role="gridcell"][data-col="2"] { cursor: pointer; }
.compact .form { gap: 6px; }
"""

with gr.Blocks(title="AutoClip — ตัดคลิปรีวิว") as demo:
    state = gr.State(None)
    with gr.Row(equal_height=True):
        gr.Markdown(f"## AutoClip · v{updater.local_version()}")
        with gr.Accordion("อัปเดตโปรแกรม", open=False) as upd_box:
            upd_msg = gr.Markdown("")
            with gr.Row():
                upd_check = gr.Button("เช็กอัปเดต", size="sm")
                upd_go = gr.Button("อัปเดตเลย", variant="primary", size="sm", visible=False)
            auto_upd = gr.Checkbox(value=CFG.get("auto_update", True),
                                   label="อัปเดตอัตโนมัติทุกครั้งที่เปิดโปรแกรม")

    with gr.Tabs() as tabs:
        # ---------------- ① analyze
        with gr.Tab("① วิเคราะห์", id="analyze"):
            with gr.Row():
                with gr.Column(scale=2):
                    video = gr.File(label="ไฟล์รีวิว (mp4/mov)", file_types=["video"])
                    context = gr.Textbox(label="ข้อมูลสินค้า (ช่วยให้ซับและการเลือกท่อนแม่นขึ้น)", lines=2,
                                         placeholder="เช่น ไดร์เป่าผม Dyson Supersonic ราคา 12,900 ลด 20% ใน Shopee")
                    n_clips = gr.Slider(1, 8, value=4, step=1, label="จำนวนคลิป")
                    with gr.Row():
                        min_s = gr.Slider(10, 90, value=20, step=5, label="ยาวอย่างน้อย (วิ)")
                        max_s = gr.Slider(15, 120, value=45, step=5, label="ยาวไม่เกิน (วิ)")
                    analyze_btn = gr.Button("วิเคราะห์", variant="primary", size="lg")
                with gr.Column(scale=3):
                    logbox = gr.Textbox(label="สถานะ", lines=16, max_lines=24, autoscroll=True)

        # ---------------- ② edit subtitles
        with gr.Tab("② แก้ซับ", id="edit"):
            with gr.Row(equal_height=False):
                with gr.Column(scale=2, elem_id="src-col"):
                    src_video = gr.Video(label="คลิปต้นฉบับ", elem_id="src-video", interactive=False, height=620,
                                         buttons=[])
                    gr.Markdown("แถวที่กำลังพูดจะไฮไลท์สีส้ม · คลิกช่อง **เวลา** ครั้งเดียวเพื่อกระโดดไปท่อนนั้น")
                with gr.Column(scale=3):
                    gr.Markdown("ดับเบิลคลิกช่อง **ข้อความ** เพื่อแก้คำผิด ฮุก คีย์เวิร์ด หรือ CTA · ดับเบิลคลิกช่อง "
                                "**เวลา** เพื่อขยับจุดตัดเข้า–ออก (เช่น `1:45.0–1:49.5`) · ห้ามเพิ่ม/ลบแถว\n\n"
                                "**แบ่งวรรคซับ:** เครื่องหมาย `|` คือจุดขึ้นบรรทัดใหม่บนจอ ย้าย เพิ่ม หรือลบ `|` "
                                "ได้เองตามจังหวะพูด เช่น `ปวดหลังบ่อย | ทรงตัวไม่ดี` (ใช้กับแถวฮุกและ CTA ได้ด้วย)")
                    with gr.Row(equal_height=True):
                        syl = gr.Slider(1, 15, value=CFG["caption_syllables"], step=1, scale=3,
                                        label="พยางค์ต่อบรรทัด (ประมาณ — ใช้ตอนแบ่งวรรคอัตโนมัติ)")
                        resplit_btn = gr.Button("แบ่งวรรคใหม่ทั้งหมด", scale=1)
                    table = gr.Dataframe(headers=HEADERS, datatype=["str", "str", "str", "str"], interactive=True,
                                         wrap=True, static_columns=[0, 1], elem_id="sub-table",
                                         column_widths=["18%", "14%", "14%", "54%"], show_label=False,
                                         max_height=680)

        # ---------------- ③ style
        with gr.Tab("③ สไตล์ซับ", id="style"):
            with gr.Row(equal_height=False):
                with gr.Column(scale=3, elem_classes="compact"):
                  with gr.Tabs():
                   with gr.Tab("ซับ"):
                    with gr.Row():
                        template = gr.Dropdown(list(TEMPLATES), value=None, label="เทมเพลต (เลือกแล้วปรับต่อได้)")
                        font = gr.Dropdown(FONTS, value=CFG["font"], label="ฟอนต์", allow_custom_value=True)
                    with gr.Row():
                        animation = gr.Dropdown(list(ANIM_LABELS), value=_label(ANIM_LABELS, CFG["animation"]),
                                                label="เอฟเฟคตอนขึ้น")
                        size = gr.Slider(40, 150, value=CFG["caption_size"], step=2, label="ขนาดฟอนต์")
                    text_style = gr.Radio(list(STYLE_LABELS), value=_label(STYLE_LABELS, CFG["text_style"]),
                                          label="สไตล์ตัวอักษร")
                    with gr.Row():
                        color = gr.ColorPicker(value=CFG["font_color"], label="ตัวอักษร")
                        outline = gr.ColorPicker(value=CFG["outline_color"], label="ขอบ/กล่อง/แสง/เงา")
                        hl = gr.ColorPicker(value=CFG["highlight_color"], label="คีย์เวิร์ด")
                        active_color = gr.ColorPicker(value=CFG["active_color"], label="คำที่กำลังพูด")
                    with gr.Row():
                        width = gr.Slider(0, 16, value=CFG["outline_width"], step=1, label="ความหนาขอบ")
                        bg_opacity = gr.Slider(0, 100, value=CFG["bg_opacity"], step=5, label="ความทึบกล่อง/เงา (%)")
                    with gr.Row():
                        keyword_fx = gr.Dropdown(list(KW_LABELS), value=_label(KW_LABELS, CFG["keyword_fx"]),
                                                 label="ไฮไลท์คีย์เวิร์ด")
                        active_word = gr.Checkbox(value=CFG["active_word"], label="ไฮไลท์คำที่กำลังพูด (ทีละคำ)")
                    pos = gr.Slider(3, 95, value=CFG["caption_pos_pct"], step=1,
                                    label="ตำแหน่ง (% จากล่าง: 5 ล่าง · 50 กลาง · 90 บน)")

                   with gr.Tab("ป้ายฮุก"):
                    hook_c, hook_tmpl = _label_tab("hook", "ฮุก", "ตำแหน่ง (% จากขอบบน)", "แสดงกี่วินาทีตอนต้นคลิป")

                   with gr.Tab("ป้าย CTA"):
                    cta_c, cta_tmpl = _label_tab("cta", " CTA", "ตำแหน่ง (% จากขอบล่าง)", "แสดงกี่วินาทีท้ายคลิป")

                   with gr.Tab("เสียงเอฟเฟค"):
                    sfx_level = gr.Slider(0, 150, value=CFG["sfx_level"], step=5, label="ความดังเสียงเอฟเฟครวม (%)")
                    gr.Markdown("เลือกเสียงของแต่ละจังหวะ กด ▶ เพื่อฟัง · \"สุ่ม\" จะสุ่มเสียงในกลุ่มที่เข้ากันทุกครั้งที่เรนเดอร์")
                    sfx_dd, sfx_btn = {}, {}
                    _sfx_choices = sfxlib.choices(ensure_sfx(SFX_DIR))
                    for _i in range(0, len(SFX_EVENTS), 2):
                        with gr.Row(equal_height=False):
                            for _key, _lab, _grp in SFX_EVENTS[_i:_i + 2]:
                                with gr.Column(min_width=200):
                                    sfx_dd[_key] = gr.Dropdown(_sfx_choices, value=CFG[_key], label=_lab,
                                                               allow_custom_value=True)
                                    sfx_btn[_key] = gr.Button("▶ ฟัง", size="sm")
                    sfx_player = gr.Audio(label="ฟังเสียง", autoplay=True, interactive=False, buttons=[])
                    sfx_upload = gr.File(label="เพิ่มเสียงของคุณ (.wav .mp3 ...) — ใช้เสียงที่มีสิทธิ์ใช้",
                                         file_count="multiple", file_types=["audio"])
                    sfx_msg = gr.Markdown("")
                with gr.Column(scale=2, elem_id="pv-col"):
                    preview_vid = gr.Video(label="ตัวอย่าง (อัปเดตเองเมื่อปรับค่า)", height=640, autoplay=True,
                                           loop=True, interactive=False, buttons=[])

        # ---------------- ④ render
        with gr.Tab("④ เรนเดอร์", id="render"):
            with gr.Row(equal_height=False):
                with gr.Column(scale=2):
                    cta_all = gr.Textbox(label="ใช้ CTA นี้กับทุกคลิป (เว้นว่าง = ใช้ตามตาราง)",
                                         placeholder="กดตะกร้าเลย ลดอยู่ตอนนี้")
                    music = gr.File(label="เพลงประกอบ (ไม่ใส่ก็ได้ ใช้เพลงที่มีสิทธิ์ใช้)", file_types=["audio"])
                    with gr.Row():
                        subtitles = gr.Checkbox(value=True, label="ซับ")
                        use_sfx = gr.Checkbox(value=True, label="เสียงเอฟเฟค")
                        zoom = gr.Checkbox(value=True, label="ซูม")
                    render_btn = gr.Button("เรนเดอร์", variant="primary", size="lg")
                    render_log = gr.Textbox(label="สถานะ", lines=8, max_lines=16, autoscroll=True)
                with gr.Column(scale=3):
                    gallery = gr.Gallery(label="คลิปที่ได้", columns=3, height=620, object_fit="contain")
                    files = gr.Files(label="ดาวน์โหลด (mp4 + แคปชัน .txt)")
                    notes = gr.Markdown()

    upd_check.click(check_update, None, [upd_msg, upd_go])
    auto_upd.input(lambda v: save_settings({"auto_update": bool(v)}), auto_upd, None)
    upd_go.click(do_update, None, [upd_msg, upd_go]).success(None, None, None, js=RELOAD_JS)
    demo.load(auto_check, None, [upd_msg, upd_go, upd_box])

    controls = {"font": font, "caption_size": size, "caption_syllables": syl, "caption_pos_pct": pos,
                "font_color": color, "outline_color": outline, "outline_width": width, "highlight_color": hl,
                "text_style": text_style, "bg_opacity": bg_opacity, "animation": animation, "keyword_fx": keyword_fx,
                "active_word": active_word, "active_color": active_color}
    for _p, _c in (("hook", hook_c), ("cta", cta_c)):
        controls.update({f"{_p}_{_k}": _w for _k, _w in _c.items()})
    controls["sfx_level"] = sfx_level
    controls.update(sfx_dd)
    style_inputs = [controls[k] for k in STYLE_KEYS]
    pv_inputs = [state, video, table, *style_inputs]
    pv = dict(fn=preview, inputs=pv_inputs, outputs=preview_vid, show_progress="hidden")
    resplit_btn.click(resplit, [state, table, syl], table).then(**pv)
    analyze_btn.click(analyze, [video, context, n_clips, min_s, max_s, syl], [logbox, table, state, tabs, src_video],
                      show_progress_on=logbox).then(**pv)
    template.input(apply_template, template, style_inputs).then(**pv)
    for _p, _c, _t in (("hook", hook_c, hook_tmpl), ("cta", cta_c, cta_tmpl)):
        _t.input((lambda p: (lambda name: apply_label_template(name, p)))(_p), _t,
                 [_c[_k] for _k in LABEL_KEYS]).then(**pv)
    for k, c in zip(STYLE_KEYS, style_inputs):
        if not k.startswith("sfx_"):
            (c.release if isinstance(c, gr.Slider) else c.input)(**pv)
    for _key, _lab, _grp in SFX_EVENTS:
        _play = (lambda g: (lambda choice: play_sfx(choice, g)))(_grp)
        sfx_btn[_key].click(_play, sfx_dd[_key], sfx_player, show_progress="hidden")
        sfx_dd[_key].input(_play, sfx_dd[_key], sfx_player, show_progress="hidden")
    sfx_upload.upload(upload_sfx, sfx_upload, [sfx_dd[k] for k, _, _ in SFX_EVENTS] + [sfx_msg, sfx_upload])
    video.change(**pv)
    video.change(lambda v: _path(v), video, src_video, show_progress="hidden")
    demo.load(**pv)
    render_btn.click(render_all, [state, table, cta_all, music, subtitles, use_sfx, zoom, *style_inputs],
                     [render_log, gallery, files, notes], show_progress_on=render_log)

if __name__ == "__main__":
    restarted = updater.consume_restart_flag()
    if CFG.get("auto_update", True) and not restarted:
        updater.auto_update(CFG)  # installs a newer version and relaunches (via run.bat) if there is one
    demo.queue().launch(inbrowser=not restarted, server_port=7860, css=CSS, head=SYNC_JS, allowed_paths=[os.path.join(APP_DIR, "outputs"), os.path.join(APP_DIR, "cache"), SFX_DIR])
