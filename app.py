"""AutoClip — local web UI: drop a product review, get affiliate-ready short clips.

Tabs: ① ใส่วิดีโอ (transcribe + Claude picks clips, or reopen saved work) → ② ตรวจและแก้ (products, subtitles)
→ ③ สไตล์ซับ → ④ ทำคลิป (render) → ⑤ โพสต์ (YouTube / Facebook / TikTok draft / send to phone).
Every tab says in one line what to do there and has a button to the next one: the screens are for people who
are not at home on a computer.
"""
import os

# Settings and the self-update come first, before the heavy imports: if a release ever breaks the app,
# the next start can still fetch the fixed version.
from config import APP_DIR, load_settings
import updater

CFG = load_settings()
RESTARTED = False
URL = "http://127.0.0.1:7860"
WINDOW_PROFILE = os.path.join(APP_DIR, "cache", "window")  # the browser profile of the program's own window
if __name__ == "__main__":
    import window

    if window.is_running(URL):  # started a second time: the program is running - bring its window back, no more
        print("[AutoClip] โปรแกรมเปิดอยู่แล้ว จึงเปิดหน้าต่างของโปรแกรมให้ใหม่ (ปิดหน้าต่างดำบานนี้ได้เลย)", flush=True)
        window.open_window(URL, WINDOW_PROFILE, CFG.get("own_window", True))
        raise SystemExit(0)
    RESTARTED = updater.consume_restart_flag()
    if CFG.get("auto_update", True) and not RESTARTED:
        updater.auto_update(CFG)  # installs a newer version and relaunches (via run.bat) if there is one

# uploads land next to the app (same drive as outputs/), so a project can keep its video without a second copy
os.environ.setdefault("GRADIO_TEMP_DIR", os.path.join(APP_DIR, "cache", "uploads"))

import math  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402

import gradio as gr  # noqa: E402

import html  # noqa: E402
import json  # noqa: E402

import glossary  # noqa: E402
import phone  # noqa: E402
import mobile_ui  # noqa: E402
import post_ui  # noqa: E402
import watch  # noqa: E402
import project  # noqa: E402
import timeline  # noqa: E402
import sfx as sfxlib  # noqa: E402
import shots  # noqa: E402
import stock  # noqa: E402
import view  # noqa: E402
from config import (CLIP_COUNT, CLIP_MAX_S, CLIP_MIN_S, CLIP_MODES, FONTS, LABEL_KEYS,  # noqa: E402
                    LABEL_TEMPLATES, MODE_NAMES, MODE_WORDS, PLAN_KEYS, STYLE_KEYS, TEMPLATES, clip_mode, clip_plan,
                    delete_profile, load_profiles, mode_of, plain_under, plan_words, save_profile, save_settings,
                    split_wanted, style_name)
from highlight import pick_shots, product_clips, propose_hooks, select_clips  # noqa: E402
import pipeline  # noqa: E402
from pipeline import sig as _sig  # noqa: E402
from render import preview_clip, render_clip, render_long, smart_split  # noqa: E402
from sfx import ensure_sfx  # noqa: E402
from transcribe import build_phrases, preload as preload_whisper, transcribe, unsure_in  # noqa: E402

NCOL = 5  # table columns: clip, kind, time, text, insert number
HEADERS = project.HEADERS[:NCOL]
SFX_DIR = os.path.join(APP_DIR, "sfx")
SFX_EVENTS = [("sfx_open", "ตอนเปิดคลิป", "open"), ("sfx_cut", "ตอนตัดข้ามท่อน", "transition"),
              ("sfx_keyword", "ท่อนที่มีคีย์เวิร์ด", "accent"), ("sfx_price", "ตอนพูดราคา (ดังตรงคำบอกราคา) / ท่อนโปร-ส่วนลด", "money"),
              ("sfx_cta", "ตอนป้าย CTA ขึ้น", "end"), ("sfx_typing", "เสียงพิมพ์ (เฉพาะเอฟเฟคพิมพ์ดีด)", "accent"),
              ("sfx_media", "ตอนภาพแทรกขึ้น", "transition")]
INT_KEYS = {"sfx_level", "caption_size", "caption_syllables", "caption_pos_pct", "outline_width", "bg_opacity",
            "hook_size", "hook_opacity", "hook_pos_pct", "hook_outline_width",
            "cta_size", "cta_opacity", "cta_pos_pct", "cta_outline_width", "media_card_pos", "media_card_size"}
FONT_SAME = "ตามฟอนต์ซับ"  # label font choice meaning "use the subtitle font" (stored as "")

ANIM_LABELS = {"ไม่มี": "none", "เด้ง (Pop)": "pop", "เด้งดึ๋ง (Bounce)": "bounce", "ลอยขึ้น (Slide up)": "slide",
               "ค่อย ๆ ปรากฏ (Fade)": "fade", "ซูมเข้า (Zoom)": "zoom", "พิมพ์ดีด (Typewriter)": "type"}
STYLE_LABELS = {"ขอบ": "outline", "กล่องพื้นหลัง": "box", "เรืองแสง": "glow", "เงานุ่ม": "shadow"}
KW_LABELS = {"ไม่ไฮไลท์": "none", "เปลี่ยนสี": "color", "เปลี่ยนสี + ใหญ่ขึ้น": "color_big",
             "เปลี่ยนสี + เด้ง": "color_pop"}
TIMING_LABELS = {"ตามเสียงพูดจริง (แนะนำ)": "word", "เฉลี่ยตามจำนวนพยางค์": "even"}
MEDIA_MODE_LABELS = {"เต็มจอ (ตัดภาพไปที่สินค้า)": "full", "การ์ดลอย (ยังเห็นคนพูด)": "card"}
MEDIA_FIT_LABELS = {"อัตโนมัติ": "auto", "ครอบเต็มจอ (ตัดขอบภาพ)": "cover", "เห็นทั้งภาพ + พื้นหลังเบลอ": "contain"}
NO_PROJECT = "ยังไม่มีงานที่เปิดอยู่ → ไปที่แท็บ ① ใส่วิดีโอแล้วกด “เริ่มวิเคราะห์วิดีโอ” หรือเปิดงานเดิมก่อน"


def _path(f):
    return None if not f else (f if isinstance(f, str) else f.name)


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
    d["caption_timing"] = TIMING_LABELS.get(d["caption_timing"], d["caption_timing"])
    d["media_mode"] = MEDIA_MODE_LABELS.get(d["media_mode"], d["media_mode"])
    d["media_fit"] = MEDIA_FIT_LABELS.get(d["media_fit"], d["media_fit"])
    d["media_zoom"] = bool(d["media_zoom"])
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
    if key == "caption_timing":
        return _label(TIMING_LABELS, value)
    if key == "media_mode":
        return _label(MEDIA_MODE_LABELS, value)
    if key == "media_fit":
        return _label(MEDIA_FIT_LABELS, value)
    if base == "font":
        return value or FONT_SAME
    return value


def apply_template(name):
    t = TEMPLATES.get(name)
    if not t:
        return [gr.update() for _ in STYLE_KEYS]
    return [gr.update(value=_ui_value(k, t[k])) if k in t else gr.update() for k in STYLE_KEYS]


def save_style(*vals):
    """Keep the look as it is set right now: the next start shows it, and jobs sent from a phone are rendered with it."""
    try:
        save_settings({k: v for k, v in _style(*vals).items() if v is not None})  # an emptied box keeps its saved value
    except Exception as e:
        print(f"[AutoClip] บันทึกสไตล์ไม่ได้: {str(e)[:200]}")


def load_style():
    """The look as last saved -> the style controls (a reloaded page must not show older values than the file holds)."""
    cfg = load_settings()
    return [gr.update() if cfg.get(k) is None else gr.update(value=_ui_value(k, cfg[k])) for k in STYLE_KEYS]


def apply_label_template(name, prefix):
    """Fill one label's controls (in LABEL_KEYS order) from a label template."""
    t = LABEL_TEMPLATES.get(name)
    if not t:
        return [gr.update() for _ in LABEL_KEYS]
    return [gr.update(value=_ui_value(f"{prefix}_{k}", t[k])) if k in t else gr.update() for k in LABEL_KEYS]


# ---------------------------------------------------------------- style profiles
def _free_profile_name(have):
    n = 1
    while f"โปรไฟล์ {n}" in have:
        n += 1
    return f"โปรไฟล์ {n}"


def profile_save(name, picked, *vals):
    """Keep the look as it is set right now under a name of its own (a look to come back to later).
    No name typed: the profile picked in the list is replaced; nothing picked either: it is given a name."""
    try:
        have = load_profiles()
        name = (" ".join((name or "").split())[:40] or (picked if picked in have else "")
                or _free_profile_name(have))
        save_profile(name, _style(*vals))
    except Exception as e:
        print(f"[AutoClip] บันทึกโปรไฟล์ไม่ได้:\n{traceback.format_exc()[-1200:]}")
        raise gr.Error(f"บันทึกโปรไฟล์ไม่ได้: {str(e)[:200]}")
    gr.Info(f"บันทึกโปรไฟล์ “{name}” แล้ว")
    return gr.update(choices=list(load_profiles()), value=name), ""


def profile_apply(name):
    """A saved profile -> every style control (in STYLE_KEYS order)."""
    p = load_profiles().get(name or "")
    if not p:
        return [gr.update() for _ in STYLE_KEYS]
    return [gr.update(value=_ui_value(k, p[k])) if p.get(k) is not None else gr.update() for k in STYLE_KEYS]


def profile_delete(name, confirmed):
    if not name or not confirmed:
        return gr.update()
    delete_profile(name)
    gr.Info(f"ลบโปรไฟล์ “{name}” แล้ว")
    return gr.update(choices=list(load_profiles()), value=None)


def profile_list():
    return gr.update(choices=list(load_profiles()))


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
        c["size"] = gr.Slider(30, 160, value=v("size"), step=2, label="ขนาดฟอนต์", elem_id=f"size-{p}")
        c["outline_width"] = gr.Slider(0, 16, value=v("outline_width"), step=1, label="ความหนาขอบ / ขอบกล่อง")
    with gr.Row():
        c["opacity"] = gr.Slider(0, 100, value=v("opacity"), step=5, label="ความทึบกล่อง/เงา (%)")
        c["keyword_fx"] = gr.Dropdown(list(KW_LABELS), value=v("keyword_fx"), label="ไฮไลท์คีย์เวิร์ด")
    with gr.Row():
        c["pos_pct"] = gr.Slider(2, 95, value=v("pos_pct"), step=1, label=pos_label, elem_id=f"pos-{p}")
        c["duration"] = gr.Slider(1, 8, value=v("duration"), step=0.5, label=dur_label)
    gr.Markdown("ข้อความของป้ายแก้ได้ในแท็บ ② · ใส่ `|` เพื่อขึ้นบรรทัดใหม่ · คำที่อยู่ในแถวคีย์เวิร์ดจะถูกไฮไลท์")
    return c, tmpl


# ---------------------------------------------------------------- project <-> UI
def _table_value(proj):
    """Table rows of the project; also remembers what each row is (proj["rows"])."""
    data, rows = project.table(proj)
    proj["rows"] = rows
    return [r[:NCOL] for r in data]


def _phrase_choices(proj):
    return [(f"{project.mmss(p['s'])}  {p['text'][:70]}", p["id"]) for p in proj["phrases"]]


def _describe(proj, row):
    rows = (proj or {}).get("rows") or []
    if row is None or not 0 <= row < len(rows):
        return "ยังไม่ได้เลือกแถว (คลิกแถวในตารางก่อนใช้ปุ่มด้านล่าง)"
    ci, kind, pi = rows[row]
    what = {"hook": "ฮุก", "keywords": "คีย์เวิร์ด", "cta": "CTA"}.get(kind) or f"ซับ {pi + 1}"
    return f"แถวที่เลือก: **คลิป {project.clip_label(proj['clips'][ci])} · {what}**"


def _media_view(proj):
    """(gallery items, number dropdown) of the project's inserts."""
    items = project.media_items(proj) if proj else []
    gal = [(project.media_thumb(proj, m), f"{n}" + (" · วิดีโอ" if m["kind"] == "video" else "")) for n, m, _ in items]
    choices = [(f"{n} · {str(m.get('name', ''))[:30]}" + (" (วิดีโอ)" if m["kind"] == "video" else ""), n)
               for n, m, _ in items]
    return gal, gr.update(choices=choices, value=choices[-1][1] if choices else None)


def _loaded(proj, msg):
    """Outputs after a project was created or opened (order = LOAD_OUTS)."""
    src = view.shown(proj)  # its small copy for watching, when the page cannot play the video itself
    return (msg, _table_value(proj), proj, gr.Tabs(selected="edit"), src,
            gr.update(choices=_phrase_choices(proj), value=None), None, _describe(proj, None),
            proj.get("context", ""), gr.update(choices=project.list_projects(), value=proj["dir"]),
            *_media_view(proj))


def _idle(msg, n):
    return (msg,) + tuple(gr.update() for _ in range(n - 1))


# ---------------------------------------------------------------- one clip at a time
ALL_CLIPS = 0  # value of "every clip" in the filter above the table


def filter_view(state):
    """The clip filter above the table, brought up to date after anything that changed the clips."""
    if not state:
        return gr.update(choices=[("ทุกคลิป", ALL_CLIPS)], value=ALL_CLIPS)
    choices = [(f"ทุกคลิป ({len(state['clips'])})", ALL_CLIPS)]
    for c in state["clips"]:
        choices.append((project.clip_label(c)[:60] + (f" · {str(c['product'])[:30]}" if c.get("product") else ""),
                        c["uid"]))
    return gr.update(choices=choices, value=state.get("only") or ALL_CLIPS)


def set_filter(state, table, uid):
    """Show one clip in the table (or all of them): long work is easier one clip at a time."""
    if not state:
        return state, gr.update(), None, _describe(None, None)
    project.commit(state, state.get("rows"), table, strict=False)  # the table as it is shown now, before it changes
    if uid:
        state["only"] = uid
    else:
        state.pop("only", None)
    return state, _table_value(state), None, _describe(state, None)


def _follow(state, ci):
    """With the table narrowed to one clip, a clip that was just made becomes the one shown."""
    if state.get("only"):
        state["only"] = state["clips"][ci]["uid"]


# ---------------------------------------------------------------- ① analyze / open
def show_upload(video, state):
    """A video that was just put in shows in tab ② at once - when the page can play it as it is. One that it
    cannot play (most phone videos) would be converted whole right now, taking the processor from the analysis:
    that one appears with its work, as the small copy made for watching."""
    if state:
        return gr.update()
    src = _path(video)
    return src if src and view.plays_as_is(src) else None


def analyze(video, context, n_clips, min_s, max_s, syl=6, split=None, mode=None, progress=gr.Progress()):
    """Tab ①: transcribe, let Claude cut the clips, save as a new work. `mode`: the cutting style (None = as
    saved). `split` (the tick box of tab ①; None = as saved): when the video shows several products, every product
    that got no clip gets one right away - in the selling style only, the other styles do not cut by product."""
    logs = []
    early = None
    mode = clip_mode(_cfg_now()) if mode is None else mode_of(mode)

    def log(msg):
        logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def idle():
        return _idle("\n".join(logs), 12)

    src = _path(video)
    if not src:
        log("ยังไม่ได้ใส่ไฟล์วิดีโอ")
        yield idle()
        return
    if not os.environ.get("ANTHROPIC_API_KEY"):
        log("ไม่พบ ANTHROPIC_API_KEY ในไฟล์ .env")
        yield idle()
        return
    if min_s > max_s:
        min_s, max_s = max_s, min_s
    try:
        g = glossary.load()
        early = view.Early(src)  # the copy for watching in tab ②: made meanwhile, so nothing waits for it later
        log("1/2 ถอดเสียงภาษาไทย…")
        yield idle()
        words = transcribe(src, os.path.join(APP_DIR, "cache"), CFG["whisper_model"],
                           glossary.whisper_prompt(context, g), log, lambda f, d="": progress(0.85 * f, desc=d))
        phrases = build_phrases(words)
        if not phrases:
            log("ไม่พบเสียงพูดในคลิปนี้")
            yield idle()
            return
        log(f"ได้ {len(words)} คำ / {len(phrases)} ท่อน")
        if mode == "sell":
            log("2/2 ให้ Claude เลือกท่อนไฮไลท์…")
            progress(0.88, desc="Claude กำลังอ่านบทและเลือกท่อนไฮไลท์ (ประมาณ 30–90 วินาที)")
        else:
            log(f"2/2 ให้ Claude ตัดคลิปแบบ {MODE_NAMES[mode]}…")
            progress(0.88, desc=f"Claude กำลังอ่านบทและตัดคลิปแบบ {MODE_NAMES[mode]} (ประมาณ 30–90 วินาที)")
        yield idle()
        sel = select_clips(phrases, int(n_clips), int(min_s), int(max_s), context, CFG["claude_model"], log,
                           syllables=int(syl), glossary_note=glossary.claude_note(g), plain_under_s=_plain_s(),
                           mode=mode)
        if not sel["clips"]:
            log("Claude ไม่ได้เลือกคลิปใดเลย ลองปรับความยาวหรือจำนวนคลิป")
            yield idle()
            return
        fixed = glossary.fix_clips(sel["clips"], g)
        if fixed:
            log(f"แก้คำตามพจนานุกรม {fixed} จุด")
        glossary.fix_products(sel.get("products"), g)
        progress(0.89, desc="บันทึกงาน…")  # the bar only moves forward: clips for the other products come next
        proj = project.new_project(src, context, phrases, sel["clips"], sel.get("product", ""),
                                   sel.get("products"), mode=mode)
        many = len(proj.get("products") or []) > 1
        if mode == "sell" and many and (split_wanted(_cfg_now()) if split is None else split):
            # a video with several products: nobody should have to ask for the other clips one by one in tab ②
            lacking = sum(1 for r in project.product_rows(proj)[0] if not r["clips"])
            if lacking:
                log(f"พบสินค้า {len(proj['products'])} รายการ → ให้ Claude ตัดคลิปให้ครบทุกสินค้า (อีก {lacking} รายการ)…")
                progress(0.9, desc=f"Claude กำลังตัดคลิปของสินค้าอีก {lacking} รายการ (ชุดละประมาณ 30–90 วินาที)")
                yield idle()
                try:
                    told = pipeline.split_rest(proj, min_s, max_s, {**CFG, "caption_syllables": int(syl)}, log,
                                               lambda f, d="": progress(0.9 + 0.07 * f, desc=d),
                                               how=pipeline.SPLIT_HOW_HERE)[1]
                except Exception as e:  # an extra: whatever goes wrong in it, the work is there with what it has
                    told = (f"ตัดเป็นสินค้าละคลิปไม่สำเร็จ ({(str(e) or type(e).__name__)[:200]}) → "
                            + pipeline.SPLIT_HOW_HERE)
                if told:
                    log(told)
        if timeline.ensure_onsets(proj):  # where the voice really starts in each phrase (cuts begin there)
            project.save(proj)
        if early.running():
            progress(0.98, desc="เตรียมวิดีโอสำหรับดูในแท็บ ②…")
        early.give(proj)
        early = None
        progress(1.0, desc="เสร็จ")
        if many and mode != "sell":  # a vlog or a story does not go by product: nothing is missing here
            log(f"พบสินค้า {len(proj['products'])} รายการ · {style_name(mode)} ไม่แยกเป็นสินค้าละคลิป "
                "(อยากได้คลิปขายของของชิ้นไหน กดปุ่ม ✂️ ใต้ตารางสินค้าในแท็บ ② ได้) · กำลังทำรูปสินค้าพร้อมข้อความโพสต์ให้")
        elif many:
            rows = project.product_rows(proj)[0]
            left = sum(1 for r in rows if not r["clips"])
            log(f"พบสินค้า {len(rows)} รายการ → "
                + (f"ยังไม่มีคลิป {left} รายการ: กดปุ่ม ✂️ ใต้ตารางสินค้าในแท็บ ② เพื่อตัดเพิ่มได้" if left
                   else f"ทุกสินค้ามีคลิปของตัวเองแล้ว (รวม {len(proj['clips'])} คลิป)")
                + " · กำลังทำรูปสินค้าพร้อมข้อความโพสต์ให้")
        log("เสร็จ → ตรวจสินค้าและซับในแท็บ ② แล้วกดปุ่ม “ถัดไป” ไปขั้นที่ ③ สไตล์ซับ และ ④ ทำคลิป (งานนี้ถูกบันทึกไว้ เปิดกลับมาทำต่อได้)")
        yield _loaded(proj, "\n".join(logs))
    except Exception as e:
        log(f"ผิดพลาด: {e}")
        log(traceback.format_exc()[-1500:])
        yield idle()
    finally:
        if early is not None:  # no work came of it
            early.drop()


def _numbers(*vals):
    """Are these all usable numbers (what a slider sends when it holds one)?"""
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in vals)


def analyze_ui(video, context, mode, n_sell, lo_sell, hi_sell, n_vlog, lo_vlog, hi_vlog, n_story, lo_story,
               hi_story, syl=6, split=None, progress=gr.Progress()):
    """The orange button of tab ①: the analysis in the cutting style that is chosen there, with the number and the
    length of clips of that style - every style has sliders of its own, and those of the two others are not used."""
    mode = mode_of(mode)
    plan = {"sell": (n_sell, lo_sell, hi_sell), "vlog": (n_vlog, lo_vlog, hi_vlog),
            "story": (n_story, lo_story, hi_story)}[mode]
    if not _numbers(*plan):  # sliders the page did not send a number for: as they are saved
        plan = clip_plan(_cfg_now(), mode)
    yield from analyze(video, context, *plan, syl, split, mode, progress)


def _mmss(t):
    return f"{int(t) // 60}:{int(t) % 60:02d}"


PROD_HEADERS = ["#", "สินค้า (แก้ได้)", "ราคาที่พูด (แก้ได้)", "จุดขาย (แก้ได้)", "ตำหนิ (แก้ได้)", "ช่วงในวิดีโอ",
                "มีคลิปหรือยัง"]
# the last column of the product table: a product with a clip, and one without - told apart at a glance
HAS_CLIP = "✅ มีแล้ว"
NO_CLIP = "⬜ ยังไม่มีคลิป"
# the box under the product table that cuts clips for the products that are ticked: open with these words while a
# product has no clip, folded away with the others when every product has one
SPLIT_TODO = "✂️ ตัดคลิปให้สินค้าที่ยังไม่มีคลิป"
SPLIT_MORE = "✂️ อยากได้คลิปของสินค้าไหนเพิ่มอีก (ไม่ต้องแตะก็ได้)"
SPLIT_BTN = "✂️ ตัดคลิปให้สินค้าที่ติ๊กไว้"
# ... and in a work that was cut as a vlog or as a story: such a work does not go by product, so a product without
# a clip of its own is how it should be there. The box stays folded and offers what it makes: clips that sell
SPLIT_SELL = "✂️ อยากได้คลิปขายของของสินค้าไหน (ไม่ต้องแตะก็ได้)"
NO_OWN_CLIP = "➖ ไม่มีคลิปของตัวเอง"
OTHER_WORK = {"vlog": "คลิปเล่าตามเหตุการณ์ในวิดีโอ", "story": "คลิปเล่าเป็นเรื่อง"}
POST_LABEL = "ข้อความโพสต์ของสินค้าที่เลือก (แก้ได้ · บันทึกเองเมื่อคลิกออกจากช่อง)"
SPLIT_BATCH = 5  # products per request when Claude cuts one clip for each
N_PD = 13        # how many outputs the product box has (PD_OUTS)


def _cfg_now():
    """The settings as saved right now (every style change is saved at once) - for work that gets no style inputs."""
    return {**CFG, **load_settings()}


def _plain_s():
    """A product that is talked about for less than this many seconds is not cut into a highlight (0 = the rule
    is off)."""
    return plain_under(CFG)


# the rule in words, under the sliders for the length of a clip in tab ① ({s} = the seconds)
PLAIN_NOTE = ("**สินค้าที่พูดถึงไม่ถึง {s} วินาที ไม่ตัดไฮไลท์** → คลิปของสินค้านั้นคือทุกประโยคที่พูดถึงมัน "
              "เรียงตามที่พูดจริง ไม่สลับประโยค · ความยาวข้างบนใช้กับสินค้าที่พูดถึง {s} วินาทีขึ้นไป")
# under the same sliders: what is set there stays, and it is not only for this page. It also says what the program
# itself starts with, because a value that is kept no longer comes back on its own
PLAN_NOTE = ("โปรแกรม**จำค่าชุดนี้ไว้ให้** เปิดครั้งต่อไปไม่ต้องตั้งใหม่ (ค่าตั้งต้นของโปรแกรมคือ {} คลิป ยาว {}–{} วินาที "
             "และติ๊กช่องสินค้าละคลิป) · วิดีโอที่ส่งเข้ามาทาง **Google Drive** (แท็บ ⑥) ก็ตัดด้วยค่าชุดนี้"
             ).format(*clip_plan({}))
# the tick box in that box: what a video with several products gets
SPLIT_AUTO_LABEL = "วิดีโอที่มีหลายสินค้า: ตัดเป็นสินค้าละคลิปให้เอง"
SPLIT_AUTO_INFO = ("ติ๊กไว้ = วิเคราะห์เสร็จแล้วทุกสินค้ามีคลิปของตัวเอง (ใช้ Claude เพิ่ม 1 ครั้งต่อสินค้า 5 ชิ้น) · "
                   "ไม่ติ๊ก = ได้ตามจำนวนคลิปด้านบน แล้วกดตัดเพิ่มเองได้ในแท็บ ②")

# The cutting style: the choice between the video and the orange button of tab ① - what kind of clip the analysis
# makes. Every choice says what it does, so the three can be compared without trying them one after the other (a
# pick is kept at once: looking must not need a pick)
VIDEO_BOX_H = 160  # px: the box the video is dropped into, while it is empty
MODE_LABEL = "สไตล์การตัดคลิป"
MODE_HEAD = MODE_LABEL + " — เลือก 1 แบบ (โปรแกรมจำที่เลือกไว้ให้)"
MODE_ICONS = {"sell": "🛒", "vlog": "🎒", "story": "📖"}
MODE_CHOICES = [(f"{MODE_ICONS[m]} {MODE_NAMES[m]} — {MODE_WORDS[m]}", m) for m in CLIP_MODES]
# the box under it asks what the video is about - in the words of the chosen style ("product details" is no
# question for a vlog)
CONTEXT_LABELS = {"sell": "ข้อมูลสินค้า — ไม่ใส่ก็ได้ (ช่วยให้ซับและการเลือกท่อนแม่นขึ้น)",
                  "vlog": "พาไปไหน ทำอะไร — ไม่ใส่ก็ได้ (ช่วยให้ซับและการเลือกท่อนแม่นขึ้น)",
                  "story": "เล่าเรื่องอะไร — ไม่ใส่ก็ได้ (ช่วยให้ซับและการเลือกท่อนแม่นขึ้น)"}
CONTEXT_HINTS = {"sell": "เช่น ไดร์เป่าผม Dyson Supersonic ราคา 12,900 ลด 20% ใน Shopee",
                 "vlog": "เช่น พาเดินตลาดนัดของมือสองคลองถม เช้าวันเสาร์ ได้ไฟ Cateye กับพัดลมโบราณ",
                 "story": "เช่น เล่าเรื่องโดนโกงกล้อง DJI ตอนเริ่มขายของมือสองใหม่ ๆ"}
# every style has its own number and length of clips (config.PLAN_KEYS). Under the sliders of the two newer styles:
PLAN_NOTES = {m: ("โปรแกรม**จำค่าชุดนี้ไว้ให้สไตล์ {name}** แยกจากสไตล์อื่น (ค่าตั้งต้นคือ {} คลิป ยาว {}–{} วินาที) · "
                  "วิดีโอที่ส่งเข้ามาทาง **Google Drive** (แท็บ ⑥) ก็ตัดด้วยสไตล์ที่เลือกไว้และค่าชุดนี้"
                  ).format(*clip_plan({}, m), name=MODE_NAMES[m]) for m in ("vlog", "story")}
COUNT_INFO = {"vlog": "วิดีโอยาวแบ่งได้หลายตอน เรียงตามเวลา เช่น 3 = ได้ตอนที่ 1 ถึง 3",
              "story": "ปกติวิดีโอหนึ่งเล่าเรื่องเดียว · ถ้าเล่าหลายเรื่องในวิดีโอเดียว เพิ่มจำนวนได้"}
# what the page says about a clip's "angle" in tab ④: every style puts something else into it
ANGLE_WORDS = {"sell": "มุมขาย", "vlog": "ตอน", "story": "แก่นเรื่อง"}


# in the browser, before the three values go to keep_plan: each inside the limits of its slider, an emptied box as
# its lowest value (which is what the slider itself shows once the box is left). A number that is being typed is
# outside the limits half of the time - "3" on the way to "30" - and a slider refuses such a value, and an empty
# one, with an error
PLAN_FIT_JS = ("(n, lo, hi) => { const fit = (v, a, b) => "
               "Math.min(Math.max(typeof v === 'number' && isFinite(v) ? v : a, a), b); "
               "return [fit(n, %d, %d), fit(lo, %d, %d), fit(hi, %d, %d)]; }" % (*CLIP_COUNT, *CLIP_MIN_S, *CLIP_MAX_S))


def plan_label(cfg=None):
    """The heading of the box with those sliders: it says what is set (as saved, or as in `cfg`), so nobody has to
    open the box to know."""
    return f"ตั้งค่าเพิ่มเติม · ตอนนี้: {plan_words(load_settings() if cfg is None else cfg, True)} (ไม่ต้องแตะก็ได้)"


def _keep(vals, what):
    """Save settings of that box; a failure must not stop the page. Returns the heading of the box as it is now."""
    try:
        if vals:
            save_settings(vals)
            CFG.update(vals)
    except Exception as e:
        print(f"[AutoClip] บันทึก{what}ไม่ได้: {str(e)[:200]}")
    return gr.update(label=plan_label())


def keep_plan(n, lo, hi, mode="sell"):
    """Tab ①: the number of clips and their length are kept as soon as they are set - every cutting style has its
    own (`mode`: whose sliders these are). The next start shows them again, and a video that comes in through the
    watched folder is cut with them. Returns the heading of the box."""
    return _keep({k: v for k, v in zip(PLAN_KEYS[mode_of(mode)], (n, lo, hi)) if _numbers(v)},  # what is no number
                 "จำนวนและความยาวคลิป")                                                            # stays as saved


def keep_plan_vlog(n, lo, hi):
    """The sliders of the vlog style."""
    return keep_plan(n, lo, hi, "vlog")


def keep_plan_story(n, lo, hi):
    """The sliders of the storytelling style."""
    return keep_plan(n, lo, hi, "story")


def keep_split(on):
    """Tab ①: the tick box "a clip for every product" is kept as soon as it is clicked. Returns the heading."""
    return _keep({"clip_split": bool(on)}, "ช่องสินค้าละคลิป")


def _mode_view(cfg):
    """What follows the cutting style on the page (order = MODE_OUTS): how the box under it asks what the video is
    about, the heading of the settings box, and the sliders of that style - those of the two other styles are
    hidden."""
    mode = clip_mode(cfg)
    return (gr.update(label=CONTEXT_LABELS[mode], placeholder=CONTEXT_HINTS[mode]),
            gr.update(label=plan_label(cfg)), *(gr.update(visible=m == mode) for m in CLIP_MODES))


def keep_mode(mode):
    """Tab ①: the cutting style is kept as soon as it is picked - the next start shows it again, and a video that
    comes in through the watched folder is cut in it. Returns what follows the style on the page (MODE_OUTS)."""
    mode = mode_of(mode)
    try:
        save_settings({"clip_mode": mode})
        CFG["clip_mode"] = mode
    except Exception as e:
        print(f"[AutoClip] บันทึกสไตล์การตัดคลิปไม่ได้: {str(e)[:200]}")
    return _mode_view({**load_settings(), "clip_mode": mode})  # the page follows the pick even if saving failed


def load_plan():
    """What tab ① is set to, as last saved -> its controls (a reloaded page must not show older values than the
    file holds): the number of clips and their length of the selling style, the heading of their box, the tick
    box - then the cutting style with what follows it (as _mode_view), and the numbers of the two other styles."""
    cfg = load_settings()
    n, lo, hi = clip_plan(cfg, "sell")
    ask, heading, *boxes = _mode_view(cfg)
    return (gr.update(value=n), gr.update(value=lo), gr.update(value=hi), heading,
            gr.update(value=split_wanted(cfg)), gr.update(value=clip_mode(cfg)), ask, *boxes,
            *(gr.update(value=v) for m in ("vlog", "story") for v in clip_plan(cfg, m)))


def _product(state, pid):
    return next((p for p in project.ensure_pids(state) if p["pid"] == pid), None) if state else None


def _post_view(state, pid):
    p = _product(state, pid)
    if p is None:
        return gr.update(value="", label=POST_LABEL)
    n = state["products"].index(p) + 1
    return gr.update(value=shots.post_text(p),
                     label=f"ข้อความโพสต์ของ {n}. {p.get('name', '')[:40]} (แก้ได้ · บันทึกเองเมื่อคลิกออกจากช่อง)")


def _shot_items(state):
    """[(picture, caption, pid)] of the products that have a picture, in the order of the list."""
    out = []
    for n, p in enumerate(project.ensure_pids(state) if state else [], 1):
        if shots.has_picture(state, p):
            cap = f"{n}. {p.get('name', '')}" + (f" · {p['price']}" if p.get("price") else "")
            if not p["shot"].get("visible", True):  # Claude saw the product in none of the frames
                cap += " · ⚠ อาจไม่เห็นสินค้า"
            out.append((shots.picture(state, p), cap, p["pid"]))
    return out


def products_view(state, pick=None):
    """Everything in the product box of tab ② (order = PD_OUTS): what is for sale in this video - name, price,
    where in the video, whether it has a clip - the box that cuts clips for products, pictures and post texts,
    whether the products are in the Excel stock list, and which list that is."""
    rows, rest = project.product_rows(state) if state else ([], [])
    if not rows:
        return (gr.update(visible=False), "", [], gr.update(choices=[], value=[]), [], "", [],
                gr.update(choices=[], value=None), gr.update(value="", label=POST_LABEL), "",
                gr.update(), gr.update(visible=False), gr.update())
    esc = html.escape
    priced = sum(1 for r in rows if r["price"])
    empty = [r for r in rows if not r["clips"]]
    mode = mode_of(state)  # the cutting style of the work
    # first of all, in one glance: does every product have a clip - and if not, which ones do not, and what to press
    if empty and mode != "sell":
        status = (f"<div class='pd-status pd-info' id='pd-status'>ℹ️ <b>งานนี้ตัดแบบ {MODE_NAMES[mode]}</b> — "
                  f"{OTHER_WORK[mode]} ไม่ได้แยกเป็นสินค้าละคลิป<br>→ อยากได้คลิปขายของของสินค้าชิ้นไหน เปิดกล่อง "
                  f"<b>{SPLIT_SELL}</b> ใต้ตาราง แล้วติ๊กชิ้นนั้น</div>")
    elif empty:
        names = " · ".join(esc(r["name"]) for r in empty[:8]) + (" …" if len(empty) > 8 else "")
        status = (f"<div class='pd-status pd-todo' id='pd-status'>⬜ <b>ยังไม่มีคลิป {len(empty)} จาก {len(rows)} "
                  f"รายการ</b>: {names}<br>→ กดปุ่มสีส้ม <b>{SPLIT_BTN}</b> ใต้ตารางได้เลย "
                  "(ติ๊กชิ้นที่ยังไม่มีคลิปไว้ให้แล้ว)</div>")
    elif len(rows) == 1:
        status = "<div class='pd-status pd-ok' id='pd-status'>✅ <b>สินค้านี้มีคลิปแล้ว</b></div>"
    else:
        status = (f"<div class='pd-status pd-ok' id='pd-status'>✅ <b>ครบแล้ว</b>: สินค้าทั้ง {len(rows)} รายการ"
                  "มีคลิปของตัวเอง</div>")
    head = f"พบสินค้า <b>{len(rows)}</b> รายการ · พูดราคา {priced} รายการ"
    loose = [c for c in rest if mode_of(c) == "sell"]  # a vlog or a story sells no product, and nobody expects it to
    if loose:
        head += " · คลิปที่ไม่ได้ผูกกับสินค้า: " + ", ".join(esc(project.clip_label(c)) for c in loose)
    head = (f"{status}<div class='pd-head'>{head}</div><div class='pd-foot'>Claude สรุปจากบทพูด ตรวจชื่อและราคากับของจริง "
            "ผิดตรงไหนแก้ในตารางได้เลย รูปและข้อความโพสต์จะเปลี่ยนตาม · ลบชื่อให้ว่าง = เอาสินค้านั้นออกจากรายการ</div>")
    # how long each product is talked about: one that gets less than the limit is not cut into a highlight
    under = _plain_s()
    talk = {p["pid"]: project.talk_seconds(p, state["phrases"]) for p in project.ensure_pids(state)}
    short = [r for r in rows if 0 < talk.get(r["pid"], 0) < under]
    if short:
        head += (f"<div class='pd-foot' id='plain-note'>⏱ พูดถึงไม่ถึง {under:g} วินาที <b>{len(short)}</b> รายการ "
                 "(ดูช่อง “ช่วงในวิดีโอ”) → เมื่อตัดคลิป สินค้ากลุ่มนี้<b>ไม่ตัดไฮไลท์</b>: "
                 "ได้ทั้งช่วงที่พูดถึง เรียงตามที่พูดจริง ไม่สลับประโยค</div>")
    data = [[str(r["n"]), r["name"], r["price"], r["note"], r["flaws"],
             (f"{_mmss(r['s'])}–{_mmss(r['e'])}" + (f" (พูด {int(talk[r['pid']])} วิ)" if talk.get(r["pid"]) else "")
              if r["s"] is not None else "-"),
             # "(คลิป 1)" stays together where the column is narrow: \u00a0 is a space that does not break the line
             (f"{HAS_CLIP} (คลิป\u00a0{', '.join(str(c.get('uid', '?')) for c in r['clips'])})" if r["clips"]
              else NO_CLIP if mode == "sell" else NO_OWN_CLIP)] for r in rows]
    choices = [(f"{r['n']}. {r['name']}"[:60], r["pid"]) for r in rows]
    # the same names where clips are asked for: one that has a clip says so, and only the others are ticked
    ticks = [(f"{r['n']}. {r['name']}"[:60] + (" (มีคลิปแล้ว)" if r["clips"] else ""), r["pid"]) for r in rows]
    pids = [r["pid"] for r in rows]
    items = _shot_items(state)
    if pick not in pids:
        pick = items[0][2] if items else pids[0]
    xl, files = _xl_pick(state)
    return (gr.update(visible=True, label=f"🛍️ สินค้าในวิดีโอนี้ ({len(rows)} รายการ)"), head, data,
            gr.update(choices=ticks, value=[r["pid"] for r in empty] if mode == "sell" else []),
            [(path, cap) for path, cap, _ in items], shots.all_post(state), shots.files(state),
            gr.update(choices=choices, value=pick), _post_view(state, pick), _stock_note(state, xl, files),
            gr.update(choices=_xl_choices(files), value=xl), gr.update(visible=xl == stock.NEW),
            gr.update(label=SPLIT_SELL, open=False) if empty and mode != "sell"
            else gr.update(label=SPLIT_TODO, open=True) if empty else gr.update(label=SPLIT_MORE, open=False))


XL_NEW_LABEL = "➕ สร้างไฟล์ใหม่…"
XL_NAME_ERRORS = {"empty": "พิมพ์ชื่อไฟล์ใหม่ในช่อง “ชื่อไฟล์ใหม่” ก่อน แล้วกดบันทึกอีกครั้ง",
                  "chars": "ชื่อไฟล์ใช้เครื่องหมาย \\ / : * ? \" < > | ไม่ได้ และห้ามขึ้นต้นด้วย ~ → ลองชื่ออื่น",
                  "long": "ชื่อไฟล์ยาวเกินไป (ไม่เกิน 80 ตัวอักษร)",
                  "taken": "มีไฟล์ Excel ชื่อนี้อยู่แล้ว และไม่ใช่ไฟล์รายการสินค้าของโปรแกรม → ใช้ชื่ออื่น"}
XL_GONE = "ไม่พบไฟล์ Excel ที่เลือกแล้ว (อาจถูกลบหรือเปลี่ยนชื่อ) → เลือกไฟล์อีกครั้ง"


def _xl_lists(state, cfg):
    """The Excel lists on offer for a work (full paths)."""
    return stock.lists(cfg, [cfg.get("stock_last"), *stock.records(state)])


def _xl_pick(state, cfg=None):
    """(the Excel list the work on screen goes into, the lists on offer). What the seller chose in this sitting
    stands (state["xl"], not saved with the work); else it is the list the work was saved into last, else the one
    that was used last. stock.NEW = the seller is about to name a new file."""
    cfg = cfg or _cfg_now()
    files = _xl_lists(state, cfg)
    chosen = ((state or {}).get("xl") or {}).get("pick")
    if chosen == stock.NEW:
        return stock.NEW, files
    if chosen:
        hit = [f for f in files if stock._key(f) == stock._key(chosen)]
        if hit:
            return hit[0], files
    return stock.pick(state, cfg, files), files


def _xl_choices(files):
    """The lists as the choices of the file dropdown: a name each, and at the end "a new file"."""
    return [(stock.label(f) + ("" if os.path.isfile(f) else " (ยังไม่มีไฟล์ · สร้างให้ตอนบันทึก)"), f)
            for f in files] + [(XL_NEW_LABEL, stock.NEW)]


def _stock_note(state, pick=None, files=None):
    """The line beside the Excel buttons: whether the products of this work are in the list that is chosen."""
    if not state or not state.get("products"):
        return ""
    if pick is None:
        pick, files = _xl_pick(state)
    if pick == stock.NEW:
        return ("พิมพ์ชื่อไฟล์ใหม่ในช่อง <b>ชื่อไฟล์ใหม่</b> แล้วกด <b>บันทึกสินค้าชุดนี้ลง Excel</b> → "
                "โปรแกรมจะสร้างไฟล์นั้นและใส่สินค้าชุดนี้ให้")
    name = f"<b>{html.escape(stock.label(pick))}</b>"
    last = stock.record(state, pick)
    if not last.get("rows"):
        note = f"ยังไม่ได้บันทึกสินค้าชุดนี้ลงไฟล์ {name}"
        other = sorted((r for k, r in stock.records(state).items() if k != stock._key(pick) and r.get("rows")),
                       key=lambda r: r.get("at") or 0)
        if other:  # in another list already: saving here as well puts the products into both
            note += (" · <span class='pd-warn'>งานนี้บันทึกไว้ในไฟล์ "
                     f"<b>{html.escape(stock.label(other[-1].get('file') or ''))}</b> แล้ว</span> "
                     "(ถ้าบันทึกลงไฟล์นี้ด้วย สินค้าจะอยู่ทั้งสองไฟล์)")
        elif not any(os.path.isfile(f) for f in files or []):
            note += " · ไฟล์เดียวรวมสินค้าจากทุกวิดีโอ: วันที่ ชื่อ รายละเอียด/ตำหนิ ราคา และสถานะขายแล้ว/ยังไม่ขาย"
        return note
    when = time.strftime("%d/%m %H:%M", time.localtime(last.get("at") or 0))
    todo = stock.pending(state, pick)[1]
    if todo:
        return (f"บันทึกลงไฟล์ {name} ล่าสุด {when} · <span class='pd-warn'>มี {todo} รายการที่เพิ่มหรือแก้หลังจากนั้น"
                "</span> → กดบันทึกอีกครั้งเพื่อส่งไปที่ไฟล์")
    return f"✓ สินค้าชุดนี้อยู่ในไฟล์ {name} แล้ว (บันทึกล่าสุด {when})"


def copied(text):
    """A copy button was pressed. The copying is done in the page, and the button itself says how it went; here
    only the case that there was nothing to copy."""
    if not str(text or "").strip():
        gr.Warning("ยังไม่มีข้อความให้คัดลอก")


def pick_stock(state, pick):
    """Another Excel list was chosen in the dropdown: it is the one for this work from now on (for this sitting).
    Outputs: state, the line beside the buttons, the box for the name of a new file."""
    if state:
        state["xl"] = {"pick": pick}
    return state, _stock_note(state, pick, None if pick == stock.NEW else _xl_lists(state, _cfg_now())), gr.update(
        visible=pick == stock.NEW)


def save_stock(state, pick=None, new_name=""):
    """The products of this work go into an Excel stock list: the one chosen in the dropdown (`pick`; None = the
    one the work goes into by itself), or a new file of the name typed. Outputs: state, the line beside the
    buttons, the file dropdown, the box for the name of a new file."""
    def fail(msg):
        gr.Warning(msg)
        return state, f"<span class='pd-warn'>⚠ {html.escape(msg)}</span>", gr.update(), gr.update()

    if not state:
        return fail(NO_PROJECT)
    if not project.ensure_pids(state):
        return fail("งานนี้ไม่มีรายการสินค้า")
    cfg = _cfg_now()
    files = _xl_lists(state, cfg)
    if pick == stock.NEW:
        try:
            target = stock.new_path(cfg, new_name)
        except stock.BadName as e:
            return fail(XL_NAME_ERRORS.get(str(e), "ใช้ชื่อไฟล์นี้ไม่ได้ → ลองชื่ออื่น"))
    elif pick:
        hit = [f for f in files if stock._key(f) == stock._key(pick)]
        if not hit:  # deleted or renamed since the page showed it: the dropdown shows what there is now
            state.pop("xl", None)
            gr.Warning(XL_GONE)
            return (state, f"<span class='pd-warn'>⚠ {html.escape(XL_GONE)}</span>",
                    gr.update(choices=_xl_choices(files), value=stock.pick(state, cfg, files)), gr.update(visible=False))
        target = hit[0]
    else:
        target = _xl_pick(state, cfg)[0]
        if target == stock.NEW:
            return fail(XL_NAME_ERRORS["empty"])
    shown, made = stock.label(target), not os.path.isfile(target)
    try:
        try:
            res = stock.save(state, cfg, target=target)
        except stock.NoExcel:  # an installation whose update could not fetch the package
            gr.Info("กำลังติดตั้งส่วนเสริมสำหรับเขียนไฟล์ Excel (ครั้งเดียว ใช้อินเทอร์เน็ต)…")
            if not stock.install():
                return fail("ติดตั้งส่วนเสริมสำหรับเขียนไฟล์ Excel ไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้วกดอีกครั้ง")
            res = stock.save(state, cfg, target=target)
    except stock.Locked:
        return fail(f"ไฟล์ {shown} เปิดอยู่ใน Excel จึงบันทึกไม่ได้ → ปิดไฟล์ใน Excel ก่อน แล้วกดบันทึกอีกครั้ง")
    except stock.Broken:
        return fail(f"อ่านไฟล์ {shown} ไม่ได้ (ไฟล์อาจเสีย) โปรแกรมจึงไม่แตะไฟล์นั้น → ย้ายหรือเปลี่ยนชื่อไฟล์เดิม "
                    "แล้วกดบันทึกอีกครั้งเพื่อเริ่มไฟล์ใหม่ หรือเลือกไฟล์อื่น")
    except stock.Foreign:
        return fail(f"ไฟล์ {shown} ไม่ใช่ไฟล์รายการสินค้าของโปรแกรม จึงไม่แตะไฟล์นั้น → เลือกไฟล์อื่นหรือสร้างไฟล์ใหม่")
    except OSError as e:
        return fail(f"บันทึกไฟล์ Excel ไม่ได้: {str(e)[:160]}")
    state["xl"] = {"pick": target}
    project.save(state)
    try:
        save_settings({"stock_last": os.path.basename(target)})  # the next work is offered this list first
    except OSError:
        pass
    parts = [f"เพิ่ม {res['added']} รายการ"] if res["added"] else []
    if res["updated"]:
        parts.append(f"อัปเดต {res['updated']} รายการ")
    if res["same"]:
        parts.append(f"อยู่ในไฟล์แล้ว {res['same']} รายการ")
    if res["gone"]:
        parts.append(f"ข้าม {res['gone']} รายการที่ถูกลบออกจากไฟล์ไปแล้ว")
    done = " · ".join(parts)
    gr.Info(("สร้างไฟล์ใหม่ " if made else "บันทึกลงไฟล์ ") + f"{shown} แล้ว: " + done)
    if pick == stock.NEW and not made:
        gr.Info(f"มีไฟล์ชื่อ {shown} อยู่แล้ว จึงบันทึกต่อในไฟล์นั้น")
    if res["other"]:
        gr.Warning(f"ในไฟล์มีอีก {res['other']} แถวจากวิดีโอเดียวกันนี้ ที่บันทึกจากการวิเคราะห์รอบก่อนด้วยชื่ออื่น "
                   "ตรวจว่าไม่ใช่ของชิ้นเดียวกัน (ถ้าซ้ำ ลบแถวนั้นใน Excel ได้เลย)")
    files = _xl_lists(state, cfg)
    return (state, (f"✓ บันทึกแล้ว: {done} → ไฟล์ <b>{html.escape(shown)}</b> "
                    "(กด <b>เปิดไฟล์ Excel</b> เพื่อดู หรือเปลี่ยนสถานะเป็นขายแล้ว)"),
            gr.update(choices=_xl_choices(files), value=target), gr.update(value="", visible=False))


def open_stock(state=None, pick=None):
    """Open the Excel stock list that is chosen with whatever opens .xlsx files on this computer."""
    cfg = _cfg_now()
    files = _xl_lists(state, cfg)
    if pick == stock.NEW:
        path = None
    elif pick:
        path = next((f for f in files if stock._key(f) == stock._key(pick)), None)
        if path is None:  # deleted or renamed since the page showed it - never some other file instead
            gr.Warning(XL_GONE)
            return
    else:
        path = stock.pick(state, cfg, files)
    if not path or not os.path.isfile(path):
        gr.Warning("ยังไม่มีไฟล์นี้ → กด “บันทึกสินค้าชุดนี้ลง Excel” ก่อน")
        return
    try:
        os.startfile(path)  # Windows only
    except AttributeError:
        gr.Info(f"ไฟล์อยู่ที่ {path}")
    except OSError as e:
        gr.Warning(f"เปิดไฟล์ไม่ได้ ({str(e)[:120]}) · ไฟล์อยู่ที่ {path}")


def split_products(state, table, picks, min_s, max_s, syl, progress=gr.Progress()):
    """One clip for each ticked product: Claude cuts them out of the transcript and they join the work."""
    if not state:
        raise gr.Error(NO_PROJECT)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise gr.Error("ไม่พบ ANTHROPIC_API_KEY ในไฟล์ .env")
    project.commit(state, state.get("rows"), table, strict=False)
    picks = set(picks or [])
    todo = [p for p in project.ensure_pids(state) if p["pid"] in picks]
    if not todo:
        raise gr.Error("ติ๊กสินค้าที่อยากได้คลิปก่อน")
    if min_s > max_s:
        min_s, max_s = max_s, min_s
    g = glossary.load()
    under = _plain_s()
    short = {p["name"] for p in todo if 0 < project.talk_seconds(p, state["phrases"]) < under}
    added = []
    for i in range(0, len(todo), SPLIT_BATCH):
        part = todo[i:i + SPLIT_BATCH]
        progress(i / len(todo), desc=f"Claude กำลังตัดคลิปของสินค้า {i + 1}–{i + len(part)} จาก {len(todo)} "
                                     "(ชุดละประมาณ 30–90 วินาที)")
        try:
            clips = product_clips(state["phrases"], part, int(min_s), int(max_s), state.get("context", ""),
                                  CFG["claude_model"], lambda m: None, int(syl), glossary.claude_note(g),
                                  plain_under_s=under, every=project.ensure_pids(state))
        except Exception as e:
            if not added:
                raise gr.Error(f"ตัดคลิปไม่สำเร็จ: {str(e)[:300]}")
            gr.Warning(f"ตัดได้บางส่วน แล้วติดปัญหา: {str(e)[:200]}")
            break
        glossary.fix_clips(clips, g)
        added += [project.add_clip(state, c) for c in clips]
    if not added:
        raise gr.Error("Claude ไม่ได้ส่งคลิปกลับมา ลองกดอีกครั้ง")
    state.pop("only", None)
    whole = sum(1 for c in added if c.get("product") in short)
    gr.Info(f"เพิ่ม {len(added)} คลิป: " + ", ".join(project.clip_label(c) for c in added)[:300]
            + (f" · {whole} คลิปเป็นของสินค้าที่พูดถึงไม่ถึง {under:g} วินาที จึงใช้ทั้งช่วงตามลำดับที่พูด ไม่ตัดไฮไลท์"
               if whole else ""))
    return _end_edit(state, None)


def products_edit(state, df, ticks, pick):
    """Names, prices, selling points and flaws typed into the product table: saved, and the pictures and texts
    follow. Outputs: state, summary, product table, ticks, gallery, post of all, files, selected product, its post,
    the line about the Excel list."""
    same = tuple(gr.update() for _ in range(9))
    if not state:
        return (state, *same)
    ps = project.ensure_pids(state)
    vals = df.values.tolist() if df is not None else []
    if len(vals) != len(ps):  # rows were added or removed by hand: show the real list again
        v = products_view(state, pick)
        return (state, v[1], v[2], gr.update(), v[4], v[5], v[6], v[7], v[8], v[9])
    if project.wiped([p.get("name") for p in ps], [(list(r) + [""] * 2)[1] for r in vals]) >= 2:
        gr.Warning(WIPED)  # an emptied name takes a product off the list: several at once is a slip of the hand
        v = products_view(state, pick)
        return (state, v[1], v[2], gr.update(), v[4], v[5], v[6], v[7], v[8], v[9])
    keep, redraw, check, flawed = [], [], [], False
    for p, r in zip(ps, vals):
        name, price, note, flaws = (("" if x is None else str(x)).strip() for x in (list(r) + [""] * 5)[1:5])
        if not name:  # an emptied name takes the product off the list
            shots.remove_files(state, p)
            continue
        if flaws != p.get("flaws", ""):  # stands on no picture and in no post: kept for the Excel list
            p["flaws"] = flaws
            flawed = True
        old_name, old_price = p.get("name", ""), p.get("price", "")
        if (name, price, note) != (old_name, old_price, p.get("note", "")):
            if name != old_name:
                for c in state["clips"]:
                    if project._same_name(c.get("product"), old_name):
                        c["product"] = name
                shots.replace_in_posts(p, old_name, name)
            if price != old_price:
                if old_price:
                    shots.replace_in_posts(p, old_price, price)
                else:  # a price the video did not say: the post gets it as a line of its own
                    for key in ("post", "post_text"):
                        if p.get(key) and price not in p[key]:
                            p[key] = p[key].rstrip() + f"\nราคา {price}"
            p.update(name=name, price=price, note=note)
            redraw.append(p)
            text = shots.post_text(p)  # a price worded differently in the post could not be changed with it
            if price != old_price and ((price and price not in text) or (not price and old_price in text)):
                check.append(name)
        keep.append(p)
    if len(keep) == len(ps) and not redraw and not flawed:
        return (state, *same)
    removed = len(keep) != len(ps)
    state["products"] = keep
    cfg = _cfg_now()
    for p in redraw:
        if p.get("shot"):
            shots.draw(state, p, cfg)
    shots.write_texts(state)
    project.save(state)
    if check:
        gr.Warning("ราคาในข้อความโพสต์ไม่ได้เปลี่ยนตามเอง ตรวจและแก้ข้อความโพสต์ของ: " + ", ".join(check)[:200])
    v = products_view(state, pick)
    valid = {p["pid"] for p in keep}
    ticks = gr.update(choices=v[3]["choices"], value=[t for t in (ticks or []) if t in valid])
    return (state, v[1], v[2] if removed else gr.update(), ticks, v[4], v[5], v[6], v[7], v[8], v[9])


def _redraw_products(state, word):
    """After a word was replaced everywhere: the product pictures that carry it are drawn again."""
    ps = [p for p in (state.get("products") or []) if word in f"{p.get('name', '')} {p.get('price', '')}"]
    if not ps:
        return
    project.ensure_pids(state)
    cfg = _cfg_now()
    for p in ps:
        if p.get("shot"):
            shots.draw(state, p, cfg)
    shots.write_texts(state)


def make_shots(state, pick, only_missing=False, progress=gr.Progress()):
    """Pictures of the products - for each the frame of the video that shows it best, with name and price on it -
    and the texts to post with them. Outputs: state + PD_OUTS."""
    if not state:
        raise gr.Error(NO_PROJECT)
    ps = project.ensure_pids(state)
    if not ps:
        raise gr.Error("งานนี้ไม่มีรายการสินค้า (มีในงานที่วิเคราะห์ด้วยเวอร์ชัน 1.19 ขึ้นไป)")
    if not os.path.isfile(state.get("src") or ""):
        raise gr.Error("ไม่พบไฟล์วิดีโอต้นฉบับของงานนี้ จึงทำรูปสินค้าไม่ได้")
    todo = [p for p in ps if not (only_missing and shots.has_picture(state, p))]
    ask = None
    if os.environ.get("ANTHROPIC_API_KEY"):
        def ask(groups):
            return pick_shots(groups, CFG["claude_model"], lambda m: None)
    notes = []
    n = shots.choose(state, _cfg_now(), todo, notes.append, lambda f, d="": progress(f, desc=d), ask)
    shots.write_texts(state)
    project.save(state)
    for m in notes[:3]:
        gr.Warning(m)
    if todo and not n:
        raise gr.Error("ทำรูปสินค้าไม่สำเร็จ")
    unsure = [p.get("name", "") for p in todo if p.get("shot") and not p["shot"].get("visible", True)]
    gr.Info(f"ทำรูปสินค้า {n} รูป พร้อมข้อความโพสต์แล้ว"
            + (f" · Claude ไม่แน่ใจว่าเห็นสินค้าชัดใน: {', '.join(unsure)[:160]}" if unsure else ""))
    return (state, *products_view(state, pick))


def auto_shots(state, pick, progress=gr.Progress()):
    """Right after an analysis that found several products, their pictures and post texts are made unasked."""
    same = (state, *[gr.update() for _ in range(N_PD)])
    ps = (state or {}).get("products") or []
    if (len(ps) < 2 or time.time() - float(state.get("created") or 0) > 900 or any(p.get("shot") for p in ps)
            or not os.path.isfile(state.get("src") or "")):
        return same
    try:
        return make_shots(state, pick, True, progress)
    except gr.Error as e:
        gr.Warning(f"ยังทำรูปสินค้าไม่ได้: {getattr(e, 'message', e)}")
        return same


def shot_pick(state, evt: gr.SelectData):
    """Clicking a product picture selects that product."""
    items = _shot_items(state)
    i = evt.index if isinstance(evt.index, int) else (evt.index or [0])[0]
    return items[i][2] if 0 <= i < len(items) else gr.update()


def show_post(state, pid):
    return _post_view(state, pid)


def save_post(state, pid, text):
    """The post text of a product as the user rewrote it (an emptied box brings the made-up text back)."""
    p = _product(state, pid)
    text = (text or "").strip()
    if p is None or text == shots.post_text(p):
        return state, gr.update()
    if text:
        p["post_text"] = text
    else:
        p.pop("post_text", None)
    shots.write_texts(state)
    project.save(state)
    return state, shots.files(state)


def shot_from_video(state, pid, t):
    """The picture of the selected product becomes the frame the source video is standing on."""
    p = _product(state, pid)
    if p is None:
        raise gr.Error("เลือกสินค้าในช่อง “สินค้าที่เลือก” ก่อน")
    try:
        t = float(t)
    except (TypeError, ValueError):
        t = -1.0
    if t < 0:
        raise gr.Error("อ่านตำแหน่งของวิดีโอต้นฉบับไม่ได้ เลื่อนวิดีโอทางซ้ายไปจุดที่เห็นสินค้าชัด แล้วกดอีกครั้ง")
    old = p.get("shot")
    p["shot"] = {"t": round(t, 2), "by": "user", "visible": True}
    if not shots.draw(state, p, _cfg_now(), fresh=True):
        if old:
            p["shot"] = old
        else:
            p.pop("shot", None)
        raise gr.Error("ดึงภาพจากวิดีโอไม่สำเร็จ")
    shots.write_texts(state)
    project.save(state)
    gr.Info(f"เปลี่ยนรูปของ “{p.get('name', '')}” เป็นภาพที่ {_mmss(t)} แล้ว")
    return (state, *products_view(state, pid))


def open_project(folder, progress=gr.Progress()):
    if not folder:
        raise gr.Error("เลือกงานในรายการก่อน")
    try:
        proj = project.load(folder)
    except Exception as e:
        raise gr.Error(f"เปิดงานไม่ได้: {str(e)[:200]}")
    try:
        if timeline.ensure_onsets(proj):  # work from before v1.21: measured now, used when it is rendered again
            project.save(proj)
    except Exception as e:
        print(f"[AutoClip] วัดจุดเริ่มเสียงพูดไม่ได้: {str(e)[:200]}")
    msg = f"เปิดงาน {proj.get('src_name', proj['name'])} แล้ว ({len(proj['clips'])} คลิป)"
    if not os.path.isfile(proj.get("src") or ""):
        msg += "\n⚠ ไม่พบไฟล์วิดีโอต้นฉบับของงานนี้ จึงแก้ซับได้แต่เรนเดอร์ไม่ได้"
    elif view.needed(proj):  # a phone video the page cannot play, analysed before v1.23: its copy is made now, once
        progress(0.5, desc="เตรียมวิดีโอสำหรับดู (เฉพาะครั้งแรกที่เปิดงานนี้)…")
        view.ensure(proj)
    return _loaded(proj, msg)


def delete_project_ui(folder, confirmed, state):
    if not folder or not confirmed:
        return gr.update(), state, gr.update(), gr.update()
    try:
        project.delete_project(folder)
    except Exception as e:
        raise gr.Error(f"ลบไม่ได้: {str(e)[:200]}")
    dd = gr.update(choices=project.list_projects(), value=None)
    if state and os.path.abspath(state["dir"]) == os.path.abspath(folder):
        return dd, None, [], "ลบงานแล้ว"
    return dd, state, gr.update(), "ลบงานแล้ว"


def refresh_projects():
    return gr.update(choices=project.list_projects())


def use_inbox(path):
    """Put a video that was sent from a phone into the upload box of tab ①."""
    if not path:
        raise gr.Error("เลือกไฟล์ในรายการก่อน")
    if path not in [p for _, p in phone.inbox()]:
        raise gr.Error("ไม่พบไฟล์นี้แล้ว กดรีเฟรชรายการ")
    return path


# ---------------------------------------------------------------- ② edit
WIPED = "ข้อความหลายช่องถูกล้างพร้อมกัน จึงไม่บันทึกและคืนข้อความเดิมให้แล้ว (ถ้าตั้งใจลบ ให้ลบทีละช่อง)"


def autosave(state, table):
    """Every table edit goes to project.json, so nothing is lost if the app is closed. Outputs: state, table.
    Several texts emptied in one go (a row or column selected, then Delete) are not saved: the table gets its
    texts back."""
    if state:
        try:
            shown = project.table(state)[0]
            new = table.iloc[:, project.COL_TEXT].tolist() if table is not None else []
            if len(new) == len(shown) and project.wiped([r[project.COL_TEXT] for r in shown], new) >= 2:
                gr.Warning(WIPED)
                return state, _table_value(state)
            project.commit(state, state.get("rows"), table, strict=False)
            project.save(state)
        except Exception:
            pass
    return state, gr.update()


def on_select(state, evt: gr.SelectData):
    row = evt.index[0] if isinstance(evt.index, (list, tuple)) else evt.index
    return row, _describe(state, row)


def _begin_edit(state, table, sel_row, need_row=True):
    """Common start of an editing action: apply pending table edits, resolve the selected row."""
    if not state:
        raise gr.Error(NO_PROJECT)
    project.commit(state, state.get("rows"), table, strict=False)
    rows = state.get("rows") or []
    if sel_row is None or not 0 <= sel_row < len(rows):
        if need_row:
            raise gr.Error("คลิกแถวในตารางก่อน")
        return None, None, None
    return rows[sel_row]


def _end_edit(state, row, keep_undo=False):
    if not keep_undo:
        project.forget_undo(state)
    project.save(state)
    value = _table_value(state)
    return state, value, row, _describe(state, row)


# ---------------------------------------------------------------- timeline
def timeline_view(state, table, sel_row, sent):
    """What the timeline shows: the clip of the selected table row (the first clip when none is selected).
    `sent` = the project whose waveform the browser already has, so the sound's shape travels only once."""
    if not state or not state.get("clips"):
        return json.dumps({"empty": NO_PROJECT}, ensure_ascii=False), ""
    try:
        project.commit(state, state.get("rows"), table, strict=False)
    except Exception:
        pass
    rows = state.get("rows") or project.table(state)[1]
    ci, kind, pi = (rows[sel_row] if sel_row is not None and 0 <= sel_row < len(rows)
                    else (project.only_index(state) or 0, None, None))
    try:
        timeline.ensure_onsets(state)
        data = timeline.view(state, min(ci, len(state["clips"]) - 1), CFG, pi if kind == "sub" else None,
                             with_wave=sent != state["name"])
    except Exception as e:
        return json.dumps({"empty": f"แสดงไทม์ไลน์ไม่ได้: {str(e)[:160]}"}, ensure_ascii=False), sent
    return json.dumps(data, ensure_ascii=False), state["name"]


def timeline_op(state, table, sel_row, cmds, syl):
    """Edits made on the timeline; timeline.js hands them over as a JSON list of small commands."""
    if not state:
        raise gr.Error(NO_PROJECT)
    try:
        todo = json.loads(cmds or "[]")
    except ValueError:
        todo = []
    if not isinstance(todo, list) or not todo:
        return state, gr.update(), sel_row, gr.update()
    project.commit(state, state.get("rows"), table, strict=False)
    row, changed = sel_row, False
    try:
        for c in todo:
            op = c.get("op")
            if op == "undo":
                row, changed = project.undo(state), True
                continue
            ci, pi = int(c["ci"]), int(c["pi"])
            if not (0 <= ci < len(state["clips"]) and 0 <= pi < len(state["clips"][ci]["phrases"])):
                raise ValueError("ไทม์ไลน์ไม่ตรงกับตารางแล้ว คลิกแถวในตารางอีกครั้ง")
            if op == "select":
                row = project._row_of(state, ci, "sub", pi)
            elif op == "trim":
                row = project.set_range(state, ci, pi, c["s"], c["e"], timeline.source_duration(state))
                changed = True
            elif op == "split":
                row = project.split_phrase(state, ci, pi, c["t"], c["s"], c["e"], int(syl))
                changed = True
            elif op == "move":
                row = project.timeline_move(state, ci, pi, int(c.get("delta", 0)))
                changed = True
            elif op == "delete":
                row = project.timeline_delete(state, ci, pi)
                changed = True
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        gr.Warning(str(e) or "คำสั่งจากไทม์ไลน์ไม่ถูกต้อง")
    if not changed:
        return state, gr.update(), row, _describe(state, row)
    return _end_edit(state, row, keep_undo=True)


def op_move(state, table, sel_row, delta):
    ci, kind, pi = _begin_edit(state, table, sel_row)
    if kind != "sub":
        raise gr.Error("เลือกแถวซับ (ไม่ใช่ฮุก คีย์เวิร์ด หรือ CTA)")
    return _end_edit(state, project.move_phrase(state, ci, pi, delta))


def op_delete(state, table, sel_row):
    ci, kind, pi = _begin_edit(state, table, sel_row)
    if kind != "sub":
        raise gr.Error("เลือกแถวซับที่จะลบ")
    try:
        row = project.delete_phrase(state, ci, pi)
    except ValueError as e:
        raise gr.Error(str(e))
    return _end_edit(state, row)


def op_insert(state, table, sel_row, phrase_id, syl):
    ci, kind, pi = _begin_edit(state, table, sel_row)
    if phrase_id is None:
        raise gr.Error("เลือกท่อนจากบทพูดในรายการก่อน")
    n = len(state["clips"][ci]["phrases"])
    after = {"hook": -1, "keywords": -1, "cta": n - 1}.get(kind, pi)
    try:
        row = project.insert_phrase(state, ci, after, phrase_id, int(syl))
    except ValueError as e:
        raise gr.Error(str(e))
    return _end_edit(state, row)


def op_dup_clip(state, table, sel_row):
    ci, kind, pi = _begin_edit(state, table, sel_row)
    new_ci = project.duplicate_clip(state, ci)
    _follow(state, new_ci)
    gr.Info(f"สร้างสำเนาเป็นคลิป {project.clip_label(state['clips'][new_ci])}")
    return _end_edit(state, project._row_of(state, new_ci, "hook"))


def op_del_clip(state, table, sel_row, confirmed):
    if not confirmed:
        return state, gr.update(), sel_row, gr.update()
    ci, kind, pi = _begin_edit(state, table, sel_row)
    try:
        project.delete_clip(state, ci)
    except ValueError as e:
        raise gr.Error(str(e))
    return _end_edit(state, None)


def op_hooks(state, table, sel_row, n, syl, progress=gr.Progress()):
    """Ask Claude for other openings of the selected clip and add each as a new clip (for A/B tests)."""
    ci, kind, pi = _begin_edit(state, table, sel_row)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise gr.Error("ไม่พบ ANTHROPIC_API_KEY ในไฟล์ .env")
    clip = state["clips"][ci]
    progress(0.3, desc="Claude กำลังคิดฮุกแบบอื่น (ประมาณ 10–40 วินาที)")
    g = glossary.load()
    try:
        variants = propose_hooks(state["phrases"], clip, int(n), state.get("context", ""), CFG["claude_model"],
                                 lambda m: None, int(syl), glossary.claude_note(g))
    except Exception as e:
        raise gr.Error(f"สร้างฮุกไม่สำเร็จ: {str(e)[:300]}")
    if not variants:
        raise gr.Error("Claude ไม่ได้เสนอฮุกที่ต่างจากเดิม ลองกดอีกครั้ง")
    new = project.add_hook_variants(state, ci, variants)
    glossary.fix_clips([state["clips"][i] for i in new], g)
    _follow(state, new[0])
    gr.Info(f"เพิ่ม {len(new)} เวอร์ชัน: " + ", ".join(project.clip_label(state["clips"][i]) for i in new))
    return _end_edit(state, project._row_of(state, new[0], "hook"))


def resplit(state, table, syl):
    """Re-break every subtitle row automatically (overwrites manual '|' edits)."""
    if not state:
        raise gr.Error(NO_PROJECT)
    project.commit(state, state.get("rows"), table, strict=False)
    n = 0
    for c in state["clips"]:
        for ph in c["phrases"]:
            ph["text"] = " | ".join(smart_split(ph.get("text", ""), int(syl)))
            n += 1
    project.save(state)
    gr.Info(f"แบ่งวรรคใหม่ {n} แถว (ประมาณ {int(syl)} พยางค์ต่อบรรทัด)")
    return state, _table_value(state)


# ---------------------------------------------------------------- inserts (product pictures / B-roll)
def media_upload(state, table, files):
    if not state:
        raise gr.Error(NO_PROJECT)
    project.commit(state, state.get("rows"), table, strict=False)
    added, bad = [], []
    for f in files or []:
        path = _path(f)
        try:
            added.append(project.add_media(state, path, os.path.basename(path)))
        except ValueError as e:
            bad.append(str(e))
        except Exception as e:  # e.g. disk full, unreadable file
            bad.append(f"{os.path.basename(path)}: {str(e)[:120]}")
    project.save(state)
    if bad:
        gr.Warning(" · ".join(bad)[:400])
    if added:
        gr.Info(f"เพิ่มภาพแทรกหมายเลข {', '.join(map(str, added))} แล้ว")
    return (state, *_media_view(state), None)


def media_assign(state, table, sel_row, number):
    ci, kind, pi = _begin_edit(state, table, sel_row)
    if kind != "sub":
        raise gr.Error("เลือกแถวซับก่อน (ภาพแทรกใช้กับแถวซับ)")
    if number is None:
        raise gr.Error("ยังไม่มีภาพแทรก อัปโหลดภาพหรือวิดีโอสินค้าก่อน")
    try:
        row = project.set_media(state, ci, pi, int(number))
    except ValueError as e:
        raise gr.Error(str(e))
    return _end_edit(state, row)


def media_clear(state, table, sel_row):
    ci, kind, pi = _begin_edit(state, table, sel_row)
    if kind != "sub":
        raise gr.Error("เลือกแถวซับที่จะเอาภาพออก")
    return _end_edit(state, project.set_media(state, ci, pi, None))


def media_delete(state, table, number, confirmed):
    if not confirmed or number is None or not state:
        return state, gr.update(), gr.update(), gr.update()
    project.commit(state, state.get("rows"), table, strict=False)
    try:
        used = project.remove_media(state, int(number))
    except ValueError as e:
        raise gr.Error(str(e))
    project.save(state)
    gr.Info(f"ลบภาพแทรกหมายเลข {number} แล้ว" + (f" และเอาออกจาก {used} แถวที่ใช้อยู่" if used else ""))
    return (state, _table_value(state), *_media_view(state))


def media_pick(state, evt: gr.SelectData):
    """Clicking a picture in the gallery selects its number."""
    items = project.media_items(state) if state else []
    i = evt.index if isinstance(evt.index, int) else (evt.index or [0])[0]
    return items[i][0] if 0 <= i < len(items) else gr.update()


# ---------------------------------------------------------------- glossary
def gloss_show():
    g = glossary.load()
    rows = g["replace"] + [["", ""]] * max(1, 4 - len(g["replace"]))
    return ", ".join(g["terms"]), rows


def _gloss_rows(df):
    return [] if df is None else [[r[0], r[1]] for r in df.values.tolist() if len(r) >= 2]


def gloss_save(terms, pairs):
    g = glossary.save(terms or "", _gloss_rows(pairs))
    return f"บันทึกแล้ว: คำเฉพาะ {len(g['terms'])} คำ · คู่คำผิด→ถูก {len(g['replace'])} คู่ (ใช้กับการวิเคราะห์ครั้งถัดไปทุกครั้ง)"


def gloss_apply(state, table, terms, pairs):
    g = glossary.save(terms or "", _gloss_rows(pairs))
    if not state:
        return state, gr.update(), "บันทึกแล้ว (ยังไม่มีงานที่เปิดอยู่ให้แก้)"
    project.commit(state, state.get("rows"), table, strict=False)
    n = glossary.fix_clips(state["clips"], g)
    project.save(state)
    return state, _table_value(state), f"บันทึกแล้ว และแก้คำในงานนี้ {n} จุด"


UNSURE_KEY = ('<span class="ac-unsure-key">คำพื้นแดง</span> = คำที่ระบบฟังไม่ชัดหรือไม่แน่ใจ ควรฟังซ้ำ '
              '(แก้แล้วสีจะหายไป · มีในงานที่วิเคราะห์ด้วยเวอร์ชัน 1.18 ขึ้นไป)')


def replace_all(state, table, old, new, remember):
    """One click: every `old` in the open work becomes `new` (subtitles, hook, keywords, CTA, caption)."""
    old, new = (old or "").strip(), (new or "").strip()
    if not old or not new or old == new:
        return (state, gr.update(), "<b>ใส่คำที่จะแทน และคำที่ถูก ให้ครบทั้งสองช่องก่อน</b><br>" + UNSURE_KEY,
                gr.update(), gr.update())
    note, terms, pairs = "", gr.update(), gr.update()
    if remember:
        g = glossary.load()
        glossary.save(g["terms"] + [new], [[old, new]] + g["replace"])
        note = " · จำไว้ในพจนานุกรมแล้ว งานต่อไปจะแก้ให้เอง"
        terms, pairs = gloss_show()
    if not state:
        return state, gr.update(), "ยังไม่มีงานที่เปิดอยู่" + note + "<br>" + UNSURE_KEY, terms, pairs
    project.commit(state, state.get("rows"), table, strict=False)
    counts = glossary.count_all(state["clips"], state.get("products"), old)
    n = sum(counts.values())
    glossary.fix_clips(state["clips"], {"replace": [[old, new]]})
    glossary.fix_products(state.get("products"), {"replace": [[old, new]]})
    _redraw_products(state, new)
    project.save(state)
    a, b = html.escape(old), html.escape(new)
    if n:  # said twice: a pop-up that cannot be missed, and the line that stays under the boxes
        where = " · ".join(f"{label} {counts[k]}" for k, label in (
            ("subs", "ซับ"), ("labels", "ฮุก/คีย์เวิร์ด/CTA"), ("posts", "ชื่อคลิปและแคปชัน"),
            ("products", "รายการสินค้า")) if counts[k])
        msg = f"<span class='fix-ok'>✅ แทน <b>{a}</b> → <b>{b}</b> สำเร็จ <b>{n} จุด</b> ({where})</span>"
        gr.Info(f"แทน “{old}” เป็น “{new}” สำเร็จ {n} จุด")
    else:
        msg = f"<span class='fix-none'>ไม่พบคำว่า <b>{a}</b> ในงานนี้ จึงไม่มีอะไรถูกแทน</span>"
        gr.Warning(f"ไม่พบคำว่า “{old}” ในงานนี้")
    return state, _table_value(state), msg + note + "<br>" + UNSURE_KEY, terms, pairs


def marks_view(state, table):
    """For the browser: where each subtitle row has a word the speech-to-text was not sure about."""
    if not state:
        return "{}"
    try:
        clips = project.clips_from_table(state, state.get("rows"), table, strict=False)
    except Exception:
        clips = state["clips"]
    ids, out = project.by_id(state), {}
    below = float(CFG.get("unsure_below", 0.6))
    for c in clips:
        for ph in c["phrases"]:
            p = ids.get(ph.get("id"))
            text = ph.get("text", "")
            if not p or not text or below <= 0:
                continue
            s, e = project.phrase_range(ph, ids)
            key = f"{project.mmss(s)}–{project.mmss(e)}\n{text}"
            if key not in out:
                spans = unsure_in([w for w in p["words"] if w["e"] > s and w["s"] < e], text, below)
                if spans:
                    out[key] = spans
    return json.dumps(out, ensure_ascii=False)


# ---------------------------------------------------------------- ③ preview
def preview(state, video, table, *style_vals, with_media=False):
    """Live preview: a short looping clip, re-rendered whenever a style control changes.
    with_media: also show the project's first insert, so the insert settings can be judged."""
    cfg = {**CFG, **_style(*style_vals)}
    sample = {"text": "ตัวอย่างซับ ราคาแค่ 990 บาท คุ้มมาก", "keywords": ["990", "ตะกร้า"],
              "hook_text": "ตัวอย่างป้ายฮุก | ลดเหลือ 990 บาท", "cta_text": "กดตะกร้าเลย"}
    at = 1.0
    src = (state["src"] if state else _path(video)) or None
    if src and not os.path.isfile(src):
        src = None
    if state:
        try:
            clips = project.clips_from_table(state, state.get("rows"), table, strict=False)
            c0 = clips[project.only_index(state) or 0]  # the clip the table shows, else the first
            ph = c0["phrases"][0]
            sample = {"text": ph["text"], "keywords": c0.get("keywords", []),
                      "hook_text": c0.get("hook_text", ""),
                      "cta_text": (c0.get("cta_text") or "กดตะกร้าเลย")}
            at = project.phrase_range(ph, project.by_id(state))[0] + 0.3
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
    item = None
    if with_media:
        ready = project.media_for_render(state) if state else {}
        if ready:
            item = ready[min(ready)]
        else:
            gr.Info("ยังไม่มีภาพแทรกในงานนี้ อัปโหลดที่แท็บ ② เพื่อดูตัวอย่าง")
    try:
        return preview_clip(src, at, sample, cfg, os.path.join(work, f"preview_{time.time_ns()}.mp4"), work,
                            media_item=item)
    except Exception as e:
        gr.Warning(f"สร้างตัวอย่างไม่สำเร็จ: {str(e)[:200]}")
        return None


# ---------------------------------------------------------------- ④ render
def _clip_duration(proj, clip):
    ids = project.by_id(proj)
    return sum(max(0.0, e - s) for s, e in (project.phrase_range(ph, ids) for ph in clip["phrases"]))


def _render_views(proj):
    """(gallery, files, notes) of everything rendered so far in this work. Every render is kept under a name of
    its own (clip01.mp4, clip01_v2.mp4, ...): the gallery and the files show them all, oldest first. The notes
    are about the latest render of each clip - the one that gets posted."""
    clips = {int(c["uid"]): c for c in proj["clips"]}
    vers = project.versions(proj)
    many = {}
    for r in vers:
        many[r["uid"]] = many.get(r["uid"], 0) + 1
    lg = proj.get("long") or {}
    gallery, files = [], []
    for r in vers:
        c = clips.get(r["uid"]) if r["uid"] is not None else None
        if r["uid"] is None:
            label = (f"คลิปยาว รวม {len(lg.get('uids') or [])} คลิป ({_mmss(lg.get('dur', 0))})" if r["current"]
                     else "คลิปยาว")
        elif c is None:
            label = f"คลิป {r['uid']} (คลิปนี้ถูกลบจากงานแล้ว)"
        else:
            label = project.clip_label(c) + (f" ({c['rendered'].get('dur', 0):.0f}s)" if r["current"] else "")
        if many[r["uid"]] > 1 or not r["current"]:  # more than one render of it: say which round, and when
            label += (f" · รอบ {r['v']} {'ล่าสุด' if r['current'] else 'เก่า'} · "
                      + time.strftime("%H:%M", time.localtime(r["at"])))
        gallery.append((r["path"], label))
        files.append(r["path"])
        if os.path.isfile(r["path"][:-4] + ".txt"):
            files.append(r["path"][:-4] + ".txt")
    notes = []
    for clip, path in project.rendered(proj):
        dur = clip["rendered"].get("dur", 0)
        mode = mode_of(clip)  # a vlog clip and a story say so, and what Claude noted about them is called otherwise
        notes.append(f"**คลิป {project.clip_label(clip)}** · {dur:.0f} วิ · "
                     + ("" if mode == "sell" else f"{style_name(mode)} · ")
                     + f"{ANGLE_WORDS[mode]}: {clip.get('angle', '-')} · "
                     f"ไฟล์ `{os.path.basename(path)}`\n\n{project.post_text(clip)}")
    path = project.long_file(proj)
    if lg and os.path.isfile(path):
        n, dur, text = len(lg.get("uids") or []), lg.get("dur", 0), ""
        if os.path.isfile(path[:-4] + ".txt"):
            with open(path[:-4] + ".txt", encoding="utf-8") as f:
                text = f.read().strip()
        notes.append(f"**คลิปยาว รวม {n} คลิป** · ยาว {_mmss(dur)} · ไฟล์ `{os.path.basename(path)}`\n\n{text}")
    return gallery, files, "\n\n---\n\n".join(notes)


def refresh_render(state, table, *style_vals):
    """Entering tab ④: list the clips with their status and tick the ones that need rendering."""
    if not state:
        return state, gr.update(choices=[], value=[]), [], [], ""
    project.commit(state, state.get("rows"), table, strict=False)
    style = _style(*style_vals)
    choices, todo = [], []
    for c in state["clips"]:
        r = c.get("rendered")
        if r and os.path.isfile(project.clip_file(state, c)):
            mark = "✓ เรนเดอร์แล้ว" if r.get("sig") == _sig(c, style) else "● แก้ไขหลังเรนเดอร์"
        else:
            mark = "○ ยังไม่เรนเดอร์"
        if not mark.startswith("✓"):
            todo.append(c["uid"])
        choices.append((f"{project.clip_label(c)} · ~{_clip_duration(state, c):.0f} วิ · {mark}", c["uid"]))
    gallery, files, notes = _render_views(state)
    return state, gr.update(choices=choices, value=todo), gallery, files, notes


def render_sel(state, table, picks, cta_all, music, subtitles, use_sfx, zoom, *style_vals, progress=gr.Progress()):
    logs = []

    def log(msg):
        logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def out(pick=None):
        g, f, n = _render_views(state) if state else ([], [], "")
        return "\n".join(logs), state, (pick if pick is not None else gr.update()), g, f, n

    if not state:
        log(NO_PROJECT)
        yield out()
        return
    style = _style(*style_vals)
    save_settings(style)
    cfg = {**CFG, **style}
    try:
        project.commit(state, state.get("rows"), table, strict=True)
    except ValueError as e:
        log(str(e))
        yield out()
        return
    timeline.ensure_onsets(state)
    project.save(state)
    todo = [c for c in state["clips"] if c["uid"] in set(picks or [])]
    if not todo:
        log("ยังไม่ได้เลือกคลิป ติ๊กคลิปที่ต้องการในรายการด้านบนก่อน")
        yield out()
        return
    if not os.path.isfile(state.get("src") or ""):
        log("ไม่พบไฟล์วิดีโอต้นฉบับของงานนี้ จึงเรนเดอร์ไม่ได้")
        yield out()
        return

    ids = project.by_id(state)
    media = project.media_for_render(state)
    sfx = ensure_sfx(SFX_DIR, log)
    try:
        for i, clip in enumerate(todo, 1):
            job = dict(clip)
            if (cta_all or "").strip():
                job["cta_text"] = cta_all.strip()
            out_path = project.new_clip_file(state, clip)  # a name of its own: earlier renders stay
            log(f"เรนเดอร์ {i}/{len(todo)}: คลิป {project.clip_label(clip)}")
            progress((i - 1) / len(todo), desc=f"เรนเดอร์ {i}/{len(todo)}")
            yield out()
            try:
                dur = render_clip(state["src"], job, ids, out_path,
                                  os.path.join(state["dir"], f"_work{int(clip['uid']):02d}"), cfg, sfx,
                                  _path(music), subtitles, use_sfx, zoom, log, media=media)
            except Exception as e:
                log(f"  คลิป {clip['uid']} เรนเดอร์ไม่สำเร็จ: {e}")
                project.discard(out_path)
                continue
            with open(out_path[:-4] + ".txt", "w", encoding="utf-8") as f:
                f.write(project.post_text(clip) + "\n")
            clip["rendered"] = {"dur": round(dur, 2), "at": time.time(), "sig": _sig(clip, style),
                                "file": os.path.basename(out_path)}
            project.save(state)
            log(f"  ✓ เสร็จ ({dur:.0f} วิ) → {os.path.basename(out_path)}")
            yield out()
        log(f"เสร็จ · ไฟล์อยู่ที่ {state['dir']} (เรนเดอร์ซ้ำได้ไฟล์ชื่อใหม่ ไฟล์รอบก่อนไม่ถูกทับ)")
        log("แก้ซับหรือสไตล์เพิ่มได้ แล้วกลับมาเรนเดอร์เฉพาะคลิปที่แก้ (ไม่ต้องวิเคราะห์ใหม่)")
    except Exception as e:
        log(f"ผิดพลาด: {e}")
        log(traceback.format_exc()[-1500:])
    _, pick, *_ = refresh_render(state, None, *style_vals)
    yield out(pick)


def _long_text(state, clips):
    """What to post with the long video: the list of all products when the work has one, else the clips' titles."""
    if state.get("products"):
        return shots.all_post(state)
    tags = []
    for c in clips:
        for h in c.get("hashtags") or []:
            h = h if str(h).startswith("#") else f"#{h}"
            if h not in tags:
                tags.append(h)
    lines = [str(c.get("post_title") or c.get("title") or "").strip() for c in clips]
    return "\n".join(x for x in lines if x) + ("\n\n" + " ".join(tags[:8]) if tags else "")


def render_long_ui(state, table, picks, cta_all, music, subtitles, use_sfx, zoom, *style_vals,
                   progress=gr.Progress()):
    """Tab ④: the ticked clips (every clip when fewer than two are ticked) as ONE long video, in the order they
    come in the source video. The short clips and their files are left as they are."""
    logs = []

    def log(msg):
        logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def out():
        g, f, n = _render_views(state) if state else ([], [], "")
        return "\n".join(logs), state, gr.update(), g, f, n

    if not state:
        log(NO_PROJECT)
        yield out()
        return
    style = _style(*style_vals)
    save_settings(style)
    cfg = {**CFG, **style}
    try:
        project.commit(state, state.get("rows"), table, strict=True)
    except ValueError as e:
        log(str(e))
        yield out()
        return
    timeline.ensure_onsets(state)
    project.save(state)
    picks = set(picks or [])
    chosen = [c for c in state["clips"] if c["uid"] in picks]
    if len(chosen) < 2:
        chosen = list(state["clips"])
    if len(chosen) < 2:
        log("งานนี้มีคลิปเดียว จึงไม่มีอะไรให้รวม")
        yield out()
        return
    if not os.path.isfile(state.get("src") or ""):
        log("ไม่พบไฟล์วิดีโอต้นฉบับของงานนี้ จึงเรนเดอร์ไม่ได้")
        yield out()
        return
    ids = project.by_id(state)
    chosen.sort(key=lambda c: min((project.phrase_range(ph, ids)[0] for ph in c["phrases"]), default=0.0))
    jobs = [dict(c) for c in chosen]
    if (cta_all or "").strip():
        jobs[-1]["cta_text"] = cta_all.strip()
    log(f"รวม {len(jobs)} คลิปเป็นคลิปยาว เรียงตามลำดับในวิดีโอต้นฉบับ: "
        + " → ".join(project.clip_label(c) for c in chosen))
    spoken = project.plain_long(state, jobs, _plain_s())  # a short product is not cut into a highlight
    if spoken:
        log(f"สินค้าที่พูดถึงไม่ถึง {_plain_s():g} วินาที เล่นตามลำดับที่พูดจริง ไม่สลับประโยค: "
            + ", ".join(project.clip_label(c) for c in spoken) + " (คลิปสั้นของสินค้านั้นไม่ถูกแก้)")
    yield out()

    def step(i, n):
        progress(i / (n + 1), desc=f"คลิปยาว: เรนเดอร์ส่วนที่ {i + 1}/{n}" if i < n else "คลิปยาว: ต่อทุกส่วนเข้าด้วยกัน…")

    path = project.new_long_file(state)  # a name of its own: earlier long videos stay
    try:
        dur = render_long(state["src"], jobs, ids, path, os.path.join(state["dir"], "_long"), cfg,
                          ensure_sfx(SFX_DIR, log), _path(music), subtitles, use_sfx, zoom, log,
                          project.media_for_render(state), step)
    except Exception as e:
        log(f"ทำคลิปยาวไม่สำเร็จ: {str(e)[:600]}")
        project.discard(path)
        yield out()
        return
    with open(path[:-4] + ".txt", "w", encoding="utf-8") as f:
        f.write(_long_text(state, chosen) + "\n")
    state["long"] = {"uids": [c["uid"] for c in chosen], "dur": round(dur, 2), "at": time.time(),
                     "file": os.path.basename(path)}
    project.save(state)
    log(f"✓ คลิปยาวเสร็จ (ยาว {_mmss(dur)}) → {os.path.basename(path)} · คลิปสั้นเดิมไม่ถูกแตะ")
    yield out()


def set_pos(cmd, _=None):
    """Tab ③: the subtitle or a label was dragged on the preview; its position slider follows.
    cmd = '{"name": "caption" | "hook" | "cta", "pos": percent}'. Outputs: the three position sliders."""
    try:
        d = json.loads(cmd or "{}")
        name, p = d.get("name"), int(round(float(d.get("pos"))))
    except (ValueError, TypeError, AttributeError):
        name, p = None, 0
    if name not in ("caption", "hook", "cta"):
        return gr.update(), gr.update(), gr.update()
    p = max(3 if name == "caption" else 2, min(95, p))
    return tuple(gr.update(value=p) if name == n else gr.update() for n in ("caption", "hook", "cta"))


def set_mouth(on):
    """Tab ④: cut every phrase from where the voice really starts (no smack, breath or dead air before the first
    word) - or as Whisper timed it. Kept as a setting, so the timeline and jobs from the phone follow it too."""
    CFG["trim_mouth"] = bool(on)
    save_settings({"trim_mouth": bool(on)})


def open_folder(state):
    if not state:
        raise gr.Error(NO_PROJECT)
    try:
        os.startfile(state["dir"])  # Windows only
    except AttributeError:
        gr.Info(f"โฟลเดอร์งาน: {state['dir']}")
    except OSError as e:
        raise gr.Error(str(e))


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
    marks(tbl);
  }, 250);
  // Words the speech-to-text was not sure about get a red background (ranges come from the server, see marks_view).
  window.acMarks = {};
  const marks = (tbl) => {
    if (!window.CSS || !CSS.highlights || !window.Highlight) return;
    const hl = new Highlight();
    tbl.querySelectorAll('[role="row"].virtual-row, tbody tr').forEach((tr) => {
      const time = tr.querySelector('[role="gridcell"][data-col="2"]') || tr.querySelectorAll("td")[2];
      const cell = tr.querySelector('[role="gridcell"][data-col="3"]') || tr.querySelectorAll("td")[3];
      if (!time || !cell || cell.querySelector("input, textarea")) return;
      const nodes = [], walk = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
      let full = "";
      for (let n = walk.nextNode(); n; n = walk.nextNode()) { nodes.push([n, full.length]); full += n.data; }
      const spans = window.acMarks[(time.innerText || "").trim() + "\\n" + full.trim()];
      if (!spans) return;
      const lead = full.length - full.trimStart().length;
      const at = (pos) => {
        for (let i = nodes.length - 1; i >= 0; i--)
          if (pos >= nodes[i][1]) return [nodes[i][0], Math.min(pos - nodes[i][1], nodes[i][0].data.length)];
      };
      spans.forEach(([a, b]) => {
        const p = at(a + lead), q = at(b + lead);
        if (!p || !q) return;
        const r = new Range(); r.setStart(p[0], p[1]); r.setEnd(q[0], q[1]); hl.add(r);
      });
    });
    CSS.highlights.set("ac-unsure", hl);
  };
  // Style tab: while a position or size slider is being dragged, a guide on the preview follows it at once
  // (the real preview takes a second to render, and comes when the slider is let go).
  const GUIDES = {caption: ["ซับ", "bottom", "#3DFF6E"], hook: ["ป้ายฮุก", "top", "#FFE500"],
                  cta: ["ป้าย CTA", "bottom", "#FF6B6B"]};
  let guide = null, guideTimer = 0;
  const dropGuide = () => { if (guide) guide.remove(); guide = null; };
  const val = (id) => {
    const el = document.querySelector("#" + id + " input[type=range]") || document.querySelector("#" + id + " input");
    return el ? +el.value : NaN;
  };
  const frameOf = (v) => {  // where the picture itself sits inside the player (it is letterboxed)
    const r = v.getBoundingClientRect(), k = Math.min(r.width / v.videoWidth, r.height / v.videoHeight);
    const w = v.videoWidth * k, h = v.videoHeight * k;
    return {left: r.left + (r.width - w) / 2, top: r.top + (r.height - h) / 2, w: w, h: h};
  };
  const showGuide = (name, pos, size, f, note) => {
    const g = GUIDES[name];
    if (!guide) { guide = document.createElement("div"); document.body.appendChild(guide); }
    const fs = Math.max(8, size / 1920 * f.h * 0.82), box_h = fs * 1.35;
    const y = g[1] === "top" ? f.top + f.h * pos / 100 : f.top + f.h * (1 - pos / 100) - box_h;
    guide.style.cssText = "position:fixed;z-index:9999;pointer-events:none;box-sizing:border-box;text-align:center;" +
      "white-space:nowrap;overflow:hidden;left:" + (f.left + f.w * 0.06) + "px;width:" + (f.w * 0.88) + "px;top:" + y + "px;" +
      "height:" + box_h + "px;font:700 " + fs + "px/" + (box_h - 4) + "px sans-serif;color:#fff;" +
      "text-shadow:0 0 4px #000,0 0 4px #000;border:2px dashed " + g[2] + ";border-radius:6px;background:rgba(0,0,0,.35)";
    guide.textContent = g[0] + " อยู่ตรงนี้" + (note || "");
    clearTimeout(guideTimer);
    guideTimer = setTimeout(dropGuide, 6000);
  };
  document.addEventListener("input", (e) => {
    const box = e.target.closest && e.target.closest('[id^="pos-"], [id^="size-"]');
    if (!box) return;
    const name = box.id.split("-")[1], v = document.querySelector("#pv-col video");
    if (!GUIDES[name] || !v || !v.videoWidth) return;
    const pos = val("pos-" + name), size = val("size-" + name);
    if (isNaN(pos) || isNaN(size)) return;
    showGuide(name, pos, size, frameOf(v), "");
  }, true);
  // The subtitle and the labels can be grabbed on the preview and dragged up or down. The server says where they
  // are (window.acPos, with every new preview); letting go hands the new position over (hidden #pos-go button),
  // the position slider follows and the preview is made again.
  window.acPos = null;
  window.acDrag = "";
  const LIMIT = {caption: [3, 95], hook: [2, 95], cta: [2, 95]};
  const grabbable = (v, fy) => {  // what is under the pointer; fy = 0 at the top of the picture, 1 at the bottom
    const P = window.acPos;
    if (!P) return null;
    const t = v.currentTime || 0;
    let best = null, bestD = 9;
    ["caption", "hook", "cta"].forEach((name) => {
      const p = P[name];
      if (!p || !p.on) return;
      if (name === "hook" && t > Math.min(p.dur || 3, 2.6) + 0.1) return;  // labels can be grabbed while they show
      if (name === "cta" && t < 2.9) return;
      const bh = Math.max(0.05, (p.size || 80) / 1920 * 1.35 * 2);          // room for two lines
      const c = GUIDES[name][1] === "top" ? p.pos / 100 + bh / 2 : 1 - p.pos / 100 - bh / 2;
      const d = Math.abs(fy - c);
      if (d <= bh / 2 + 0.03 && d < bestD) { best = name; bestD = d; }
    });
    return best;
  };
  let drag = null, dragEnd = 0;
  document.addEventListener("pointerdown", (e) => {
    const v = document.querySelector("#pv-col video");
    if (!v || !v.videoWidth || e.button !== 0 || !e.target.closest || !e.target.closest("#pv-col")) return;
    const f = frameOf(v), fx = (e.clientX - f.left) / f.w, fy = (e.clientY - f.top) / f.h;
    if (fx < 0 || fx > 1 || fy < 0 || fy > 1) return;
    const name = grabbable(v, fy);
    if (!name) return;
    drag = {name: name, y0: e.clientY, pos0: window.acPos[name].pos, pos: window.acPos[name].pos, f: f, moved: false};
    v.pause();
    e.preventDefault();
    e.stopPropagation();
  }, true);
  document.addEventListener("pointermove", (e) => {
    const v = document.querySelector("#pv-col video");
    if (!v) return;
    if (!drag) {  // the pointer shows what can be grabbed
      if (v.videoWidth && e.target.closest && e.target.closest("#pv-col")) {
        const f = frameOf(v), fx = (e.clientX - f.left) / f.w, fy = (e.clientY - f.top) / f.h;
        v.style.cursor = (fx >= 0 && fx <= 1 && fy >= 0 && fy <= 1 && grabbable(v, fy)) ? "ns-resize" : "";
      }
      return;
    }
    const d = (e.clientY - drag.y0) / drag.f.h * 100, lim = LIMIT[drag.name];
    drag.pos = Math.round(Math.max(lim[0], Math.min(lim[1], drag.pos0 + (GUIDES[drag.name][1] === "top" ? d : -d))));
    if (Math.abs(e.clientY - drag.y0) > 3) drag.moved = true;
    if (drag.moved) showGuide(drag.name, drag.pos, window.acPos[drag.name].size, drag.f, " · ปล่อยเมาส์เพื่อวาง");
    e.preventDefault();
  }, true);
  const drop = () => {
    if (!drag) return;
    const d = drag, v = document.querySelector("#pv-col video");
    drag = null;
    dragEnd = Date.now();
    if (d.moved && d.pos !== d.pos0) {
      window.acPos[d.name].pos = d.pos;
      window.acDrag = JSON.stringify({name: d.name, pos: d.pos});
      const go = document.querySelector("#pos-go");
      if (go) go.click();
    } else {
      dropGuide();
    }
    if (v) { const p = v.play(); if (p && p.catch) p.catch(() => {}); }
  };
  document.addEventListener("pointerup", drop, true);
  document.addEventListener("pointercancel", drop, true);
  document.addEventListener("click", (e) => {  // the click that ends a drag must not reach the player
    if (Date.now() - dragEnd < 400 && e.isTrusted && e.target.closest && e.target.closest("#pv-col")) { e.preventDefault(); e.stopPropagation(); }
  }, true);
  document.addEventListener("loadeddata", (e) => { if (e.target.closest && e.target.closest("#pv-col")) dropGuide(); }, true);
  window.addEventListener("scroll", dropGuide, true);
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

# The copy buttons: the text goes to the clipboard in the page, and the button itself says that it did.
COPY_HEAD = """
<script>
window.acCopy = (text, id) => {
  text = text || "";
  if (!text.trim()) return;
  const b = id && document.getElementById(id);
  const say = (ok) => {  // the button tells how it went, for a moment
    if (!b) return;
    if (!b.dataset.label) b.dataset.label = b.textContent;
    b.textContent = ok ? "✓ คัดลอกแล้ว → ไปกดวาง (Ctrl+V) ได้เลย" : "คัดลอกไม่ได้ → ลากคลุมข้อความ แล้วกด Ctrl+C";
    b.classList.toggle("copied", ok);
    b.classList.toggle("copy-failed", !ok);
    clearTimeout(b._acT);
    b._acT = setTimeout(() => { b.textContent = b.dataset.label; b.classList.remove("copied", "copy-failed"); },
                        ok ? 3000 : 7000);
  };
  const old = () => {  // a page opened by another address than this computer's own has no clipboard API
    const ta = document.createElement("textarea");
    let ok = false;
    ta.value = text;
    ta.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0";
    document.body.appendChild(ta);
    ta.select();
    try { ok = document.execCommand("copy"); } catch (e) {}
    ta.remove();
    return ok;
  };
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(() => say(true), () => say(old()));
  } else {
    say(old());
  }
};
</script>
"""
COPY_JS = "(t) => { if (window.acCopy) window.acCopy(t, '%s'); return [t]; }"

try:
    with open(os.path.join(APP_DIR, "timeline.js"), encoding="utf-8") as _f:
        HEAD = SYNC_JS + "<script>\n" + _f.read() + "\n</script>"
except OSError:  # an update that did not finish: everything else still works, the next start repairs it
    HEAD = SYNC_JS
HEAD += COPY_HEAD

CSS = """
/* Gradio hides overflow on its outer box, which stops "sticky" panels from following the window. */
.gradio-container { overflow-x: clip !important; overflow-y: visible !important; }
#pv-col { position: sticky; top: 8px; align-self: flex-start; }
#pv-col video { max-height: 78vh; }
#src-col { position: sticky; top: 8px; align-self: flex-start; }
#src-video { height: max(280px, calc(100vh - 370px)) !important; }   /* video + docked timeline fit the window */
#sub-table .virtual-table-viewport { max-height: max(200px, calc(100vh - 560px)) !important; }
#sub-table .ac-playing [role="gridcell"], #sub-table tr.ac-playing td { background: rgba(245, 158, 11, .30) !important; }
#sub-table [role="gridcell"][data-col="2"] { cursor: pointer; }
.compact .form { gap: 6px; }
.toolbar button { min-width: 0 !important; }
#tl-dock { position: sticky; bottom: 0; z-index: 45; background: var(--body-background-fill, #fff);  /* over Gradio's field labels (40), under its menus (50) */
  padding: 8px 0 4px; box-shadow: 0 -8px 14px -10px rgba(0, 0, 0, .45); }
#ac-tl { padding: 0 !important; border: 0 !important; }
#ac-tl .tl-bar { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; margin: 2px 0 6px; }
#ac-tl .tl-bar button { padding: 5px 11px; border-radius: 6px; border: 1px solid var(--border-color-primary, #d1d5db);
  background: var(--button-secondary-background-fill, #f3f4f6); color: var(--button-secondary-text-color, #111);
  font-size: 13px; line-height: 1.3; cursor: pointer; }
#ac-tl .tl-bar button:hover { filter: brightness(.95); }
#ac-tl .tl-bar button.pri { background: #f59e0b; border-color: #f59e0b; color: #111; font-weight: 600; }
#ac-tl .tl-bar button:disabled { opacity: .4; cursor: default; }
#ac-tl .tl-gap { flex: 1; }
#tl-scroll { overflow-x: auto; overflow-y: hidden; border-radius: 8px; background: #15171c; }
#tl-canvas { display: block; }
#tl-info { font-size: 13px; opacity: .85; margin-top: 4px; min-height: 18px; }
.ac-hidden { display: none !important; }
::highlight(ac-unsure) { background-color: rgba(239, 68, 68, .55); color: #fff; }
.ac-unsure-key { background: rgba(239, 68, 68, .55); color: #fff; padding: 0 5px; border-radius: 4px; }
#fix-row { align-items: end; }
.fix-ok, .fix-none { display: inline-block; padding: 5px 12px; border-radius: 8px; font-size: 1.08em; margin: 2px 0 4px; }
.fix-ok { background: rgba(34, 197, 94, .16); border: 1px solid rgba(34, 197, 94, .55); }
.fix-none { background: rgba(245, 158, 11, .16); border: 1px solid rgba(245, 158, 11, .55); }
/* the tables' own buttons - select a whole row or column, the menu that adds and deletes rows - are hidden: touched
   by accident they empty texts or leave the table out of step with the work */
#sub-table .selection-button, #sub-table .cell-menu-button, #sub-table .cell-menu,
#prod-table .selection-button, #prod-table .cell-menu-button, #prod-table .cell-menu,
#post-table .selection-button, #post-table .cell-menu-button, #post-table .cell-menu { display: none !important; }
.pd-head { margin: 2px 0 4px; }
.pd-foot { opacity: .8; font-size: .92em; margin-bottom: 4px; }
.pd-warn { color: #e8590c; font-weight: 600; }
/* the first thing in the product box: every product has a clip (green), or which ones have none (amber) */
.pd-status { padding: 10px 14px; border-radius: 10px; font-size: 1.1em; line-height: 1.65; margin: 2px 0 10px; }
.pd-ok { background: rgba(34, 197, 94, .16); border: 1px solid rgba(34, 197, 94, .55); }
.pd-todo { background: rgba(245, 158, 11, .16); border: 1px solid rgba(245, 158, 11, .6); }
.pd-info { background: rgba(59, 130, 246, .13); border: 1px solid rgba(59, 130, 246, .5); }
/* tab 1, the cutting style: the three choices one under the other, each a full row that says what it does, the
   chosen one in the colour of the main button (":not([data-testid])": the block's hidden status layer is a
   ".wrap" too) */
#clip-style > .wrap:not([data-testid]) { flex-direction: column; flex-wrap: nowrap; gap: 6px; }
#clip-style > .wrap:not([data-testid]) label { width: 100%; padding: 6px 12px; border-radius: 10px;
  font-weight: 600; white-space: normal; }
#clip-style > .wrap:not([data-testid]) label.selected { border-color: #f59e0b; background: rgba(245, 158, 11, .2); }
/* the box that cuts those clips, right under the table */
#split-box { margin: 4px 0 12px; }
/* the heading of a box that folds, when it needs two lines (a long one, or a narrow window): the second line starts
   at the left like the first, and the little arrow keeps the height of one line - Gradio stretches it to the height
   of the heading, and turned on its side (box closed) it then reaches past the edge of the box, which puts a scroll
   bar under the heading */
.gr-accordion > button.label-wrap { align-items: center; gap: 10px; text-align: left; }
.gr-accordion > button.label-wrap > .icon { flex: none; }
/* its button keeps the height of a button, in the middle of the row: the ticks beside it take two or three lines
   when there are many products, and a button stretched to that height is a wall of orange */
#split-btn { font-size: var(--text-lg) !important; font-weight: 600 !important; white-space: nowrap;
  align-self: center; min-height: 64px; }
#stock-box { padding: 10px 12px 4px !important; margin: 6px 0 12px; border-radius: 10px !important;
  border: 1px solid rgba(31, 122, 67, .6) !important; }
#stock-box .box-title { font-size: 1.1em; margin-bottom: 6px; }
#stock-row button { white-space: nowrap; }
#stock-box .pd-foot { margin: 6px 0 2px; opacity: .85; font-size: .95em; }
#stock-save { background: #1f7a43 !important; border-color: #1f7a43 !important; color: #fff !important;
  font-size: var(--text-lg) !important; font-weight: 600 !important; }
#stock-save:hover { filter: brightness(1.12); }
/* copying a text: a button that says what it does, and says that it did */
.copy-btn { font-size: var(--text-lg) !important; font-weight: 600 !important; border: 2px solid #f59e0b !important;
  margin: -2px 0 12px !important; }
.copy-btn.copied { background: #1f7a43 !important; border-color: #1f7a43 !important; color: #fff !important; }
.copy-btn.copy-failed { background: #b45309 !important; border-color: #b45309 !important; color: #fff !important; }
#profile-row { align-items: end; }
/* The steps ① - ⑥, and the sub-pages of the style tab (ซับ / ป้ายฮุก / ...), as large buttons - the one that is
   open in orange. Gradio's tab bar is 32px high and cuts off what is taller (the text then sits at the top edge
   of its button): here the bar grows with its buttons, and in a narrow window they go on to a second row. */
#main-tabs > .tab-wrapper, #style-tabs > .tab-wrapper { height: auto !important; align-items: flex-start;
  padding-bottom: 4px; }
#main-tabs > .tab-wrapper > .tab-container:not(.visually-hidden),
#style-tabs > .tab-wrapper > .tab-container:not(.visually-hidden) { height: auto !important;
  overflow: visible !important; flex-wrap: wrap; gap: 10px; padding: 3px 2px 6px; }
#main-tabs > .tab-wrapper > .tab-container::after, #style-tabs > .tab-wrapper > .tab-container::after { display: none; }
/* Gradio moves the tabs that do not fit on one row into a "..." menu, and finds out which on a hidden copy of
   them. No step is to be tucked away where it is not seen: the copy gets no width, so all of them always "fit". */
#main-tabs > .tab-wrapper > .tab-container.visually-hidden > button,
#style-tabs > .tab-wrapper > .tab-container.visually-hidden > button { width: 0 !important;
  min-width: 0 !important; padding: 0 !important; border: 0 !important; }
#main-tabs > .tab-wrapper > .tab-container > button[role="tab"] { font-size: 18px; padding: 11px 22px;
  min-height: 52px; }
#style-tabs > .tab-wrapper > .tab-container > button[role="tab"] { font-size: 16px; padding: 9px 18px;
  min-height: 46px; }
#main-tabs > .tab-wrapper > .tab-container > button[role="tab"],
#style-tabs > .tab-wrapper > .tab-container > button[role="tab"] { font-weight: 600; line-height: 1.5;
  height: auto; margin: 0; border-radius: 12px; white-space: nowrap;
  border: 1px solid var(--border-color-primary, #d1d5db); box-shadow: 0 1px 2px rgba(0, 0, 0, .2);
  background: var(--button-secondary-background-fill, #f3f4f6); color: var(--body-text-color, #111);
  transition: background-color .12s, border-color .12s, box-shadow .12s; }
#main-tabs > .tab-wrapper > .tab-container > button[role="tab"]:hover,
#style-tabs > .tab-wrapper > .tab-container > button[role="tab"]:hover { border-color: #f59e0b;
  background: var(--button-secondary-background-fill-hover, #e5e7eb); }
#main-tabs > .tab-wrapper > .tab-container > button[role="tab"]:focus-visible,
#style-tabs > .tab-wrapper > .tab-container > button[role="tab"]:focus-visible {
  outline: 3px solid rgba(245, 158, 11, .6); outline-offset: 2px; }
#main-tabs > .tab-wrapper > .tab-container > button[role="tab"].selected,
#style-tabs > .tab-wrapper > .tab-container > button[role="tab"].selected { background: #f59e0b;
  border-color: #f59e0b; color: #111; box-shadow: 0 2px 8px rgba(245, 158, 11, .35); }
#main-tabs > .tab-wrapper > .tab-container > button[role="tab"]::after,
#style-tabs > .tab-wrapper > .tab-container > button[role="tab"]::after { display: none; }
.sec-head { margin: 10px 0 -4px !important; }
.sec-head h4 { margin: 0; padding: 2px 10px; border-left: 4px solid #f59e0b; font-size: 15px; }
/* ---- for people who are not at home on a computer: large, plain, one thing to do at a time */
footer { display: none !important; }   /* "Use via API", "Built with Gradio": nothing a seller needs */
/* (the steps ① - ⑥ as large buttons: see the tab bars above) */
/* what to do on this page, in one line - and the way on to the next step */
.step-row { align-items: stretch; margin-bottom: 4px; }
/* Gradio puts a component's class on its outer box and on its text: the look belongs to the text alone (a note
   that is dimmed twice is too faint to read) */
.block.step-tip, .block.box-title, .block.pd-foot { padding: 0 !important; margin: 0 !important; border: 0 !important;
  background: none !important; opacity: 1 !important; font-size: 1em !important; }
.step-tip .html-container, .box-title .html-container { padding: 0 !important; }
.prose.step-tip { padding: 10px 14px; border-radius: 10px; border-left: 6px solid #f59e0b;
  background: rgba(245, 158, 11, .13); font-size: 1.06em; line-height: 1.6; }
/* the boxes that take a file say in Thai what to do */
[data-testid="upload-text"] { font-size: 0 !important; }
[data-testid="upload-text"] .or { display: none !important; }
[data-testid="upload-text"]::after { content: "คลิกที่นี่เพื่อเลือกไฟล์ \\A หรือลากไฟล์มาวางในกรอบนี้"; white-space: pre-line;
  font-size: var(--text-lg); line-height: 1.6; text-align: center; }
[data-testid="upload-text"] .icon-wrap { width: 32px; margin-bottom: 4px; }
.step-tip .step { background: #f59e0b; color: #111; font-weight: 700; padding: 2px 11px; border-radius: 999px;
  margin-right: 8px; white-space: nowrap; }
.next-btn { font-size: var(--text-lg) !important; font-weight: 600 !important; height: 100%; white-space: nowrap; }
/* step 4: the buttons that make the clips, one under the other, and the folder button beside them - each on one line */
#render-row button { white-space: nowrap; }
/* the timeline stays at the bottom of the window only while the subtitles are on screen, not over the products */
#edit-zone { gap: var(--layout-gap, 16px); }
"""

THEME = gr.themes.Default(text_size=gr.themes.sizes.text_lg)  # every text one size up

STEP_TIPS = {
    1: "<span class='step'>ขั้นที่ 1</span>ใส่ไฟล์วิดีโอ เลือกสไตล์การตัดคลิป แล้วกดปุ่มสีส้ม <b>เริ่มวิเคราะห์วิดีโอ</b> · "
       "โปรแกรมจะถอดเสียง เลือกช่วงที่น่าทำคลิป และทำซับให้เอง แล้วพาไปขั้นที่ 2",
    2: "<span class='step'>ขั้นที่ 2</span>ตรวจรายการสินค้าและซับ ผิดตรงไหนแก้ได้เลย (บันทึกให้เอง) · "
       "ไม่มีอะไรต้องแก้ก็ไปขั้นต่อไปได้ทันที",
    3: "<span class='step'>ขั้นที่ 3 (ข้ามได้)</span>เลือกหน้าตาตัวหนังสือบนคลิป ดูตัวอย่างทางขวา · "
       "ปรับแล้วบันทึกให้เอง ครั้งต่อไปใช้แบบเดิมได้เลย",
    4: "<span class='step'>ขั้นที่ 4</span>ติ๊กคลิปที่ต้องการ แล้วกดปุ่มสีส้ม <b>ทำคลิปที่เลือก</b> · "
       "เสร็จแล้วคลิปจะขึ้นทางขวา กดดูและดาวน์โหลดได้",
}

with gr.Blocks(title="AutoClip — ตัดคลิปรีวิว") as demo:
    state = gr.State(None)
    sel_row = gr.State(None)
    with gr.Row(equal_height=True):
        gr.Markdown(f"## AutoClip · v{updater.local_version()}")
        with gr.Accordion("อัปเดตโปรแกรม", open=False) as upd_box:
            upd_msg = gr.Markdown("")
            with gr.Row():
                upd_check = gr.Button("เช็กอัปเดต", size="sm")
                upd_go = gr.Button("อัปเดตเลย", variant="primary", size="sm", visible=False)
            auto_upd = gr.Checkbox(value=CFG.get("auto_update", True),
                                   label="อัปเดตอัตโนมัติทุกครั้งที่เปิดโปรแกรม")

    with gr.Tabs(elem_id="main-tabs") as tabs:
        # ---------------- ① analyze
        with gr.Tab("① ใส่วิดีโอ", id="analyze"):
            gr.HTML(STEP_TIPS[1], elem_classes="step-tip")
            with gr.Row():
                with gr.Column(scale=2):
                    # (the empty box a little lower than Gradio makes it: with the cutting style under it, the
                    # orange button must still be on the screen without scrolling)
                    video = gr.File(label="วิดีโอที่จะตัด (ไฟล์ mp4 หรือ mov)", file_types=["video"], elem_id="video-in",
                                    height=VIDEO_BOX_H)
                    # the cutting style: chosen here, kept as chosen (keep_mode), and a video from the watched
                    # folder is cut in it too
                    _mode0 = clip_mode(CFG)
                    clip_style = gr.Radio(MODE_CHOICES, value=_mode0, label=MODE_HEAD, elem_id="clip-style")
                    context = gr.Textbox(label=CONTEXT_LABELS[_mode0], lines=2, placeholder=CONTEXT_HINTS[_mode0],
                                         elem_id="context-in")
                    analyze_btn = gr.Button("▶ เริ่มวิเคราะห์วิดีโอ", variant="primary", size="lg",
                                            elem_id="analyze-btn")
                    # the number of clips and their length, as set last (keep_plan): every style has its own, and
                    # the box shows those of the style that is chosen
                    with gr.Accordion(plan_label(CFG), open=False, elem_id="plan-box") as plan_box:
                        with gr.Column(visible=_mode0 == "sell", elem_id="plan-sell") as sell_box:
                            _n0, _lo0, _hi0 = clip_plan(CFG, "sell")
                            n_clips = gr.Slider(*CLIP_COUNT, value=_n0, step=1, label="จำนวนคลิป",
                                                info="ใช้กับวิดีโอที่พูดถึงสินค้าเดียว · วิดีโอที่มีหลายสินค้า "
                                                     "ดูช่องติ๊กด้านล่างนี้")
                            split_auto = gr.Checkbox(split_wanted(CFG), label=SPLIT_AUTO_LABEL, info=SPLIT_AUTO_INFO,
                                                     elem_id="plan-split")
                            with gr.Row():
                                min_s = gr.Slider(*CLIP_MIN_S, value=_lo0, step=5, label="ยาวอย่างน้อย (วิ)")
                                max_s = gr.Slider(*CLIP_MAX_S, value=_hi0, step=5, label="ยาวไม่เกิน (วิ)")
                            gr.Markdown(PLAN_NOTE, elem_classes="pd-foot", elem_id="plan-note")
                            if _plain_s():
                                gr.Markdown(PLAIN_NOTE.format(s=f"{_plain_s():g}"), elem_classes="pd-foot",
                                            elem_id="plain-rule")
                        other_plan = {}  # style -> its three sliders (clips, shortest, longest)
                        for _m in ("vlog", "story"):
                            with gr.Column(visible=_mode0 == _m, elem_id=f"plan-{_m}") as _box:
                                _n0, _lo0, _hi0 = clip_plan(CFG, _m)
                                _n = gr.Slider(*CLIP_COUNT, value=_n0, step=1, label="จำนวนคลิป",
                                               info=COUNT_INFO[_m])
                                with gr.Row():
                                    _lo = gr.Slider(*CLIP_MIN_S, value=_lo0, step=5, label="ยาวอย่างน้อย (วิ)")
                                    _hi = gr.Slider(*CLIP_MAX_S, value=_hi0, step=5, label="ยาวไม่เกิน (วิ)")
                                gr.Markdown(PLAN_NOTES[_m], elem_classes="pd-foot", elem_id=f"plan-note-{_m}")
                            other_plan[_m] = (_box, [_n, _lo, _hi])
                        (vlog_box, vlog_plan), (story_box, story_plan) = other_plan["vlog"], other_plan["story"]
                    with gr.Group():
                        proj_dd = gr.Dropdown(project.list_projects(), value=None,
                                              label="หรือเปิดงานเดิม (ทุกงานถูกบันทึกอัตโนมัติ)")
                        with gr.Row(equal_height=True):
                            open_btn = gr.Button("📂 เปิดงานนี้", scale=4)
                            del_btn = gr.Button("ลบงานนี้", size="sm", variant="stop", scale=1, min_width=90)
                    del_ok = gr.Checkbox(visible=False)
                    with gr.Accordion("วิดีโอที่ส่งมาจากมือถือ", open=False):
                        gr.Markdown("ไฟล์ที่ส่งจากหน้ามือถือแบบ **ไม่ติ๊ก** \"ตัดและเรนเดอร์ให้เสร็จเอง\" จะมารออยู่ที่นี่ 36 ชั่วโมง "
                                    "(งานที่ให้ทำเองจนเสร็จ จะไปอยู่ใน \"เปิดงานเดิม\" ด้านบนเลย) · เปิดหน้ามือถือได้ที่แท็บ ⑥")
                        inbox_dd = gr.Dropdown(phone.inbox(), value=None, label="ไฟล์ที่รออยู่")
                        with gr.Row():
                            inbox_use = gr.Button("ใช้ไฟล์นี้", size="sm", variant="primary")
                            inbox_refresh = gr.Button("รีเฟรชรายการ", size="sm")
                with gr.Column(scale=3):
                    logbox = gr.Textbox(label="สถานะ", lines=16, max_lines=24, autoscroll=True)

        # ---------------- ② edit subtitles
        with gr.Tab("② ตรวจและแก้", id="edit") as edit_tab:
            with gr.Row(equal_height=True, elem_classes="step-row"):
                with gr.Column(scale=5):
                    gr.HTML(STEP_TIPS[2], elem_classes="step-tip")
                with gr.Column(scale=1, min_width=330):
                    next_style = gr.Button("ถัดไป: ขั้นที่ 3 สไตล์ซับ →", variant="primary", elem_classes="next-btn")
            with gr.Accordion("🛍️ สินค้าในวิดีโอนี้", open=True, visible=False) as prod_acc:
                prod_html = gr.HTML()
                prod_table = gr.Dataframe(headers=PROD_HEADERS, datatype=["str"] * len(PROD_HEADERS), interactive=True,
                                          wrap=True, static_columns=[0, 5, 6], elem_id="prod-table", show_label=False,
                                          # "ช่วงในวิดีโอ" holds "0:12–0:31 (พูด 14 วิ)": two lines of 9 letters
                                          # each need 12% in a window 1024 wide (9% broke them into four)
                                          column_widths=["4%", "20%", "13%", "19%", "17%", "12%", "15%"],
                                          # six products with two lines each are seen at once: which of them has a
                                          # clip is read without scrolling inside the table (300 showed three)
                                          max_height=460)
                # right under the table that says which product has no clip: the way to get those clips. Open while
                # one is missing, folded away when every product has its clip (products_view sets both)
                with gr.Accordion(SPLIT_TODO, open=False, elem_id="split-box") as split_box:
                    with gr.Row(equal_height=True):
                        split_pick = gr.CheckboxGroup([], value=[], scale=5, show_select_all=True,
                                                      label="ติ๊กสินค้าที่อยากได้คลิป (ได้เป็นคลิปขายของ · "
                                                            "ความยาวใช้ค่าของสไตล์ขายของในแท็บ ①)")
                        split_btn = gr.Button(SPLIT_BTN, variant="primary", scale=1, min_width=290,
                                              elem_id="split-btn")
                with gr.Group(elem_id="stock-box"):
                    gr.HTML("<b>📗 เก็บรายการสินค้าชุดนี้ลงไฟล์ Excel</b>", elem_classes="box-title")
                    with gr.Row(equal_height=True, elem_id="stock-row"):
                        stock_pick = gr.Dropdown([], value=None, label="ไฟล์ Excel ที่จะบันทึกลง", scale=4,
                                                 min_width=260, filterable=False)
                        stock_new = gr.Textbox(label="ชื่อไฟล์ใหม่", placeholder="เช่น สินค้าเดือนธันวาคม",
                                               visible=False, scale=4, min_width=230, lines=1, max_lines=1)
                        stock_btn = gr.Button("📗 บันทึกสินค้าชุดนี้ลง Excel", scale=4, min_width=280,
                                              elem_id="stock-save")
                        stock_open_btn = gr.Button("📂 เปิดไฟล์ Excel", scale=2, min_width=170)
                    stock_msg = gr.HTML(elem_classes="pd-foot")
                with gr.Row(equal_height=False):
                    with gr.Column(scale=3):
                        prod_gal = gr.Gallery(label="รูปสินค้าพร้อมราคา (คลิกรูปเพื่อเลือกสินค้า)", columns=5,
                                              height=330, object_fit="contain", interactive=False,
                                              elem_id="prod-gal")
                        with gr.Row(equal_height=True, elem_classes="toolbar"):
                            prod_dd = gr.Dropdown([], value=None, label="สินค้าที่เลือก", scale=4, min_width=230)
                            frame_btn = gr.Button("ใช้ภาพที่วิดีโอต้นฉบับหยุดอยู่ เป็นรูปของสินค้านี้", scale=4)
                            shots_btn = gr.Button("📸 ทำรูปสินค้าทุกชิ้น (ทำใหม่ทั้งหมด)", scale=4)
                    with gr.Column(scale=2):
                        all_post = gr.Textbox(label="โพสต์รวมทุกสินค้า (ทำจากตารางด้านบน)", lines=7, max_lines=12,
                                              interactive=False, buttons=[])
                        copy_all_btn = gr.Button("📋 คัดลอกโพสต์รวม", elem_id="copy-all", elem_classes="copy-btn")
                        prod_post = gr.Textbox(label=POST_LABEL, lines=5, max_lines=10, interactive=True,
                                               buttons=[])
                        copy_post_btn = gr.Button("📋 คัดลอกข้อความโพสต์ของสินค้านี้", elem_id="copy-post",
                                                  elem_classes="copy-btn")
                        prod_files = gr.Files(label="ดาวน์โหลด (รูป .jpg + ข้อความ .txt)", height=120)
                shot_t = gr.Number(value=-1, visible=False)
            with gr.Column(elem_id="edit-zone"):
                with gr.Row(equal_height=False):
                    with gr.Column(scale=2, elem_id="src-col", min_width=260):
                        src_video = gr.Video(label="คลิปต้นฉบับ", elem_id="src-video", interactive=False, height=430,
                                             buttons=[])
                    with gr.Column(scale=5):
                        gr.Markdown("ดับเบิลคลิกช่อง **ข้อความ** เพื่อแก้คำผิด ฮุก คีย์เวิร์ด หรือ CTA · `|` คือจุดขึ้นบรรทัดใหม่บนจอ · "
                                    "คลิกช่อง **เวลา** เพื่อกระโดดไปท่อนนั้น (แถวที่กำลังพูดเป็นสีส้ม) · บันทึกอัตโนมัติ")
                        with gr.Row(equal_height=True, elem_id="fix-row"):
                            fix_old = gr.Textbox(show_label=False, container=False, scale=3, lines=1, max_lines=1,
                                                 placeholder="แทนคำนี้ทุกที่ในงาน เช่น คูก้า")
                            fix_new = gr.Textbox(show_label=False, container=False, scale=3, lines=1, max_lines=1,
                                                 placeholder="ด้วยคำนี้ เช่น Kooka")
                            fix_keep = gr.Checkbox(value=True, label="จำไว้ใช้กับงานต่อไป", container=False, scale=2,
                                                   min_width=170)
                            fix_btn = gr.Button("แทนทั้งหมด", variant="primary", size="sm", scale=2, min_width=110)
                        fix_msg = gr.HTML(UNSURE_KEY)
                        with gr.Row(equal_height=True):
                            clip_dd = gr.Dropdown([("ทุกคลิป", ALL_CLIPS)], value=ALL_CLIPS, scale=2, min_width=260,
                                                  label="ตารางแสดง (เลือกคลิปเดียวเพื่อแก้ทีละคลิป)")
                            edit_info = gr.Markdown(_describe(None, None))
                        with gr.Row(elem_classes="toolbar"):
                            up_btn = gr.Button("⬆ เลื่อนท่อนขึ้น", size="sm")
                            down_btn = gr.Button("⬇ เลื่อนท่อนลง", size="sm")
                            delrow_btn = gr.Button("✕ ลบท่อน", size="sm")
                            dup_btn = gr.Button("⧉ ทำสำเนาคลิป", size="sm")
                            delclip_btn = gr.Button("✕ ลบคลิป", size="sm", variant="stop")
                        table = gr.Dataframe(headers=HEADERS, datatype=["str"] * NCOL, interactive=True,
                                             wrap=True, static_columns=[0, 1], elem_id="sub-table",
                                             column_widths=["16%", "12%", "14%", "50%", "8%"], show_label=False,
                                             max_height=360)
                with gr.Column(elem_id="tl-dock"):  # stays at the bottom of the window, like an editor's timeline
                    gr.HTML(timeline.HTML, elem_id="ac-tl")
            tl_data = gr.Textbox(visible=False)
            mk_data = gr.Textbox(visible=False)
            tl_cmd = gr.Textbox(visible=False)
            tl_sent = gr.State("")
            tl_go = gr.Button("timeline", elem_id="tl-go", elem_classes="ac-hidden")
            gr.Markdown("**ไทม์ไลน์:** ลากขอบแท่งเพื่อขยับจุดตัด (ภาพต้นฉบับจะเลื่อนตามให้เห็นจุดตัด) · คลิกเพื่อย้ายเส้นแดง · "
                        "กด ＋ เพื่อซูมเข้าแล้วขยับได้ละเอียดขึ้น · เส้นประในแท่งคือจุดที่คำอุทาน (เอ่อ อ่า) ถูกตัดออกให้แล้ว · "
                        "ไทม์ไลน์แก้เฉพาะเวลาและลำดับ ถ้าคำพูดในท่อนเปลี่ยน ให้แก้ข้อความในตารางให้ตรง")
            with gr.Accordion("เพิ่มท่อนจากบทพูดเข้าคลิป", open=False):
                with gr.Row(equal_height=True):
                    phrase_dd = gr.Dropdown([], value=None, scale=4, filterable=True,
                                            label="เลือกท่อน (พิมพ์ค้นหาได้) — จะแทรกต่อจากแถวที่เลือกในตาราง")
                    insert_btn = gr.Button("＋ แทรกท่อน", scale=1)
            with gr.Accordion("แบ่งวรรคซับอัตโนมัติ", open=False):
                with gr.Row(equal_height=True):
                    syl = gr.Slider(1, 15, value=CFG["caption_syllables"], step=1, scale=3,
                                    label="พยางค์ต่อบรรทัด (ประมาณ — ใช้ตอนแบ่งวรรคอัตโนมัติ)")
                    resplit_btn = gr.Button("แบ่งวรรคใหม่ทั้งหมด (เขียนทับ | ที่แก้เอง)", scale=1)
            with gr.Accordion("ภาพ / วิดีโอสินค้าแทรกในคลิป (B-roll)", open=False):
                gr.Markdown("อัปโหลดภาพหรือวิดีโอสินค้า แต่ละไฟล์จะได้หมายเลข → คลิกแถวซับในตาราง แล้วกด "
                            "**ใส่ภาพนี้ที่แถวที่เลือก** (หรือพิมพ์หมายเลขในช่อง **ภาพ** ของแถวนั้นเอง) · "
                            "แถวติดกันที่ใช้หมายเลขเดียวกันจะแสดงภาพต่อเนื่องกัน · เสียงพูดและซับยังอยู่ครบ · "
                            "รูปแบบการแสดง (เต็มจอ / การ์ดลอย) ปรับที่แท็บ ③ → ภาพแทรก")
                media_up = gr.File(label="เพิ่มภาพ / วิดีโอ (เลือกได้หลายไฟล์)", file_count="multiple",
                                   file_types=["image", "video", ".heic", ".heif"], height=110)
                media_gal = gr.Gallery(label="ภาพแทรกของงานนี้ (ตัวเลข = หมายเลขที่ใช้ในตาราง)", columns=6,
                                       height=210, object_fit="contain", allow_preview=False,
                                       fit_columns=False, interactive=False, elem_id="media-gal")
                with gr.Row(equal_height=True, elem_classes="toolbar"):
                    media_dd = gr.Dropdown([], value=None, label="ภาพหมายเลข", scale=3)
                    media_set_btn = gr.Button("ใส่ภาพนี้ที่แถวที่เลือก", scale=3, variant="primary")
                    media_clr_btn = gr.Button("เอาภาพออกจากแถว", scale=2)
                    media_del_btn = gr.Button("ลบภาพนี้", scale=2, variant="stop")
            with gr.Accordion("ฮุกหลายเวอร์ชัน (ทดสอบว่าเปิดคลิปแบบไหนคนดูต่อมากกว่า)", open=False):
                gr.Markdown("คลิกแถวใดก็ได้ของคลิปที่ต้องการ แล้วกดปุ่ม → Claude จะเลือกประโยคเปิดแบบอื่นจากบทพูด "
                            "พร้อมป้ายฮุกใหม่ และเพิ่มเป็น **คลิปใหม่** ต่อจากคลิปเดิม (เนื้อหาส่วนที่เหลือเหมือนเดิม) "
                            "จากนั้นเรนเดอร์แล้วโพสต์คนละเวลา/คนละแพลตฟอร์มเพื่อเทียบผล")
                with gr.Row(equal_height=True):
                    hook_n = gr.Slider(1, 3, value=2, step=1, label="จำนวนเวอร์ชันที่จะสร้าง", scale=2)
                    hook_btn = gr.Button("✨ สร้างฮุกเวอร์ชันอื่นของคลิปที่เลือก", scale=3, variant="primary")
            with gr.Accordion("พจนานุกรมคำเฉพาะ (คำที่ AI ฟังผิดบ่อย / ชื่อที่ต้องสะกดให้ถูก)", open=False):
                gloss_terms = gr.Textbox(label="ชื่อหรือคำเฉพาะที่ต้องสะกดให้ถูก (คั่นด้วย ,)", lines=2,
                                         placeholder="เช่น Dyson Supersonic, คอร์มัสเซิล, ธาราบำบัด")
                gloss_pairs = gr.Dataframe(headers=["AI เขียนผิดเป็น", "คำที่ถูก"], datatype=["str", "str"],
                                           row_count=4, column_count=2,
                                           interactive=True, show_label=False)
                with gr.Row():
                    gloss_save_btn = gr.Button("บันทึกพจนานุกรม", size="sm")
                    gloss_apply_btn = gr.Button("บันทึก และแก้คำในงานนี้เลย", size="sm", variant="primary")
                gloss_msg = gr.Markdown("พจนานุกรมใช้กับทุกงาน: ช่วยตอนถอดเสียง สั่ง Claude ให้สะกดตาม "
                                        "และแทนคำผิดในซับให้อัตโนมัติ")

        # ---------------- ③ style
        with gr.Tab("③ สไตล์ซับ", id="style"):
            with gr.Row(equal_height=True, elem_classes="step-row"):
                with gr.Column(scale=5):
                    gr.HTML(STEP_TIPS[3], elem_classes="step-tip")
                with gr.Column(scale=1, min_width=330):
                    next_render = gr.Button("ถัดไป: ขั้นที่ 4 ทำคลิป →", variant="primary", elem_classes="next-btn")
            with gr.Row(equal_height=False):
                with gr.Column(scale=3, elem_classes="compact"):
                  with gr.Row(equal_height=True, elem_id="profile-row"):
                      profile_dd = gr.Dropdown(list(load_profiles()), value=None, scale=4,
                                               label="โปรไฟล์สไตล์ที่บันทึกไว้")
                      profile_name = gr.Textbox(label="ชื่อโปรไฟล์ใหม่ (ไม่ใส่ก็ได้)", scale=4, lines=1, max_lines=1,
                                                placeholder="ไม่ใส่ = ทับโปรไฟล์ที่เลือก หรือระบบตั้งชื่อให้")
                      profile_save_btn = gr.Button("💾 บันทึกสไตล์ตอนนี้", variant="primary", scale=2, min_width=150)
                      profile_del_btn = gr.Button("ลบ", variant="stop", scale=1, min_width=60)
                  gr.Markdown("ปรับแล้วบันทึกให้เองทันที · งานที่ส่งมาจากมือถือ (แท็บ ⑥) ก็เรนเดอร์ด้วยสไตล์ชุดนี้ · "
                              "ตอนลากตำแหน่งหรือขนาด กรอบเส้นประบนตัวอย่างจะขยับตามทันที",
                              elem_id="style-note")
                  with gr.Tabs(elem_id="style-tabs"):
                   with gr.Tab("💬 ซับ"):
                    gr.HTML("<h4>ตัวอักษร</h4>", elem_classes="sec-head")
                    with gr.Row():
                        template = gr.Dropdown(list(TEMPLATES), value=None, label="เทมเพลต (เลือกแล้วปรับต่อได้)")
                        font = gr.Dropdown(FONTS, value=CFG["font"], label="ฟอนต์", allow_custom_value=True)
                    with gr.Row():
                        animation = gr.Dropdown(list(ANIM_LABELS), value=_label(ANIM_LABELS, CFG["animation"]),
                                                label="เอฟเฟคตอนขึ้น")
                        size = gr.Slider(40, 150, value=CFG["caption_size"], step=2, label="ขนาดฟอนต์",
                                         elem_id="size-caption")
                    text_style = gr.Radio(list(STYLE_LABELS), value=_label(STYLE_LABELS, CFG["text_style"]),
                                          label="สไตล์ตัวอักษร")
                    gr.HTML("<h4>สี</h4>", elem_classes="sec-head")
                    with gr.Row():
                        color = gr.ColorPicker(value=CFG["font_color"], label="ตัวอักษร")
                        outline = gr.ColorPicker(value=CFG["outline_color"], label="ขอบ/กล่อง/แสง/เงา")
                        hl = gr.ColorPicker(value=CFG["highlight_color"], label="คีย์เวิร์ด")
                        active_color = gr.ColorPicker(value=CFG["active_color"], label="คำที่กำลังพูด")
                    with gr.Row():
                        width = gr.Slider(0, 16, value=CFG["outline_width"], step=1, label="ความหนาขอบ")
                        bg_opacity = gr.Slider(0, 100, value=CFG["bg_opacity"], step=5, label="ความทึบกล่อง/เงา (%)")
                    gr.HTML("<h4>ไฮไลท์คำ</h4>", elem_classes="sec-head")
                    with gr.Row():
                        keyword_fx = gr.Dropdown(list(KW_LABELS), value=_label(KW_LABELS, CFG["keyword_fx"]),
                                                 label="ไฮไลท์คีย์เวิร์ด")
                        active_word = gr.Checkbox(value=CFG["active_word"], label="ไฮไลท์คำที่กำลังพูด (ทีละคำ)")
                    gr.HTML("<h4>ตำแหน่งและจังหวะ</h4>", elem_classes="sec-head")
                    with gr.Row():
                        pos = gr.Slider(3, 95, value=CFG["caption_pos_pct"], step=1, elem_id="pos-caption",
                                        label="ตำแหน่ง (% จากล่าง: 5 ล่าง · 50 กลาง · 90 บน)")
                        caption_timing = gr.Radio(list(TIMING_LABELS),
                                                  value=_label(TIMING_LABELS, CFG["caption_timing"]),
                                                  label="จังหวะขึ้นซับ")

                   with gr.Tab("🏷️ ป้ายฮุก"):
                    hook_c, hook_tmpl = _label_tab("hook", "ฮุก", "ตำแหน่ง (% จากขอบบน)", "แสดงกี่วินาทีตอนต้นคลิป")

                   with gr.Tab("🛒 ป้าย CTA"):
                    cta_c, cta_tmpl = _label_tab("cta", " CTA", "ตำแหน่ง (% จากขอบล่าง)", "แสดงกี่วินาทีท้ายคลิป")

                   with gr.Tab("🖼️ ภาพแทรก"):
                    gr.Markdown("ใช้กับแถวซับที่ใส่หมายเลขภาพไว้ในแท็บ ② · ปรับแล้วตัวอย่างทางขวาจะแสดงภาพแทรกภาพแรกของงาน")
                    media_mode = gr.Radio(list(MEDIA_MODE_LABELS), value=_label(MEDIA_MODE_LABELS, CFG["media_mode"]),
                                          label="รูปแบบ")
                    media_fit = gr.Radio(list(MEDIA_FIT_LABELS), value=_label(MEDIA_FIT_LABELS, CFG["media_fit"]),
                                         label="แบบเต็มจอ: การวางภาพ (อัตโนมัติ = ภาพแนวตั้งครอบเต็มจอ ภาพอื่นเห็นทั้งภาพ)")
                    media_zoom = gr.Checkbox(value=CFG["media_zoom"], label="ค่อย ๆ ซูมเข้าหาภาพนิ่ง (แบบเต็มจอ)")
                    with gr.Row():
                        media_card_size = gr.Slider(40, 100, value=CFG["media_card_size"], step=2,
                                                    label="แบบการ์ด: ความกว้าง (% ของจอ)")
                        media_card_pos = gr.Slider(15, 85, value=CFG["media_card_pos"], step=1,
                                                   label="แบบการ์ด: ตำแหน่งกึ่งกลาง (% จากขอบบน)")

                   with gr.Tab("🔊 เสียงเอฟเฟค"):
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
                    gr.Markdown("**ลากซับบนภาพตัวอย่างขึ้นลงได้เลย** · ป้ายฮุกและป้าย CTA ก็ลากได้ ตอนที่ป้ายนั้นขึ้นอยู่",
                                elem_classes="pd-foot")
                    pos_cmd = gr.Textbox(visible=False)
                    pos_go = gr.Button("pos", elem_id="pos-go", elem_classes="ac-hidden")

        # ---------------- ④ render
        with gr.Tab("④ ทำคลิป", id="render") as render_tab:
            with gr.Row(equal_height=True, elem_classes="step-row"):
                with gr.Column(scale=5):
                    gr.HTML(STEP_TIPS[4], elem_classes="step-tip")
                with gr.Column(scale=1, min_width=330):
                    next_post = gr.Button("ถัดไป: ขั้นที่ 5 โพสต์ →", variant="primary", elem_classes="next-btn")
            with gr.Row(equal_height=False):
                with gr.Column(scale=2):
                    render_pick = gr.CheckboxGroup([], value=[], label="คลิปที่จะทำ (ติ๊กคลิปที่ต้องการ)", show_select_all=True)
                    # the two buttons that make clips, one under the other: the short clips, and all of them as one.
                    # The least widths are what the words need on one line at this size of text (282px and 215px
                    # with the padding) and a little more: where the two do not fit side by side, the folder
                    # button goes below, at full width.
                    with gr.Row(elem_id="render-row"):
                        with gr.Column(scale=3, min_width=300):
                            render_btn = gr.Button("▶ ทำคลิปที่เลือก (เรนเดอร์)", variant="primary", size="lg",
                                                   elem_id="render-btn")
                            long_btn = gr.Button("🎞️ เรนเดอร์รวมเป็นคลิปยาว", size="lg", elem_id="long-btn")
                        folder_btn = gr.Button("📂 เปิดโฟลเดอร์งาน", scale=1, min_width=230, elem_id="folder-btn")
                    gr.Markdown("**คลิปยาว** = คลิปที่ติ๊กไว้ต่อกันเป็นไฟล์เดียว (ติ๊กไม่ถึง 2 คลิป = รวมทุกคลิป) · "
                                "คลิปสั้นไม่ถูกแตะ", elem_classes="pd-foot", elem_id="long-note")
                    render_log = gr.Textbox(label="สถานะ", lines=8, max_lines=16, autoscroll=True)
                    with gr.Accordion("ตัวเลือกเพิ่มเติม: เพลงประกอบ · ข้อความ CTA (ไม่ต้องแตะก็ได้)", open=False):
                        cta_all = gr.Textbox(label="ใช้ CTA นี้กับทุกคลิป (เว้นว่าง = ใช้ตามตาราง)",
                                             placeholder="กดตะกร้าเลย ลดอยู่ตอนนี้")
                        music = gr.File(label="เพลงประกอบ (ไม่ใส่ก็ได้ ใช้เพลงที่มีสิทธิ์ใช้)", file_types=["audio"])
                        with gr.Row():
                            subtitles = gr.Checkbox(value=True, label="ซับ")
                            use_sfx = gr.Checkbox(value=True, label="เสียงเอฟเฟค")
                            zoom = gr.Checkbox(value=True, label="ซูม")
                            mouth = gr.Checkbox(value=bool(CFG.get("trim_mouth", True)), label="ตัดเสียงปาก")
                        gr.Markdown("**ในคลิปยาว** (ปุ่ม 🎞️ ใต้ปุ่มสีส้ม) ป้ายฮุกขึ้นตอนเริ่มแต่ละคลิป ป้าย CTA ขึ้นครั้งเดียว"
                                    "ตอนท้าย เพลงประกอบเล่นต่อเนื่องทั้งคลิป · ได้ไฟล์ `long.mp4`"
                                    + (f" · สินค้าที่พูดถึงไม่ถึง {_plain_s():g} วินาที เล่นตามลำดับที่พูดจริง "
                                       "(คลิปที่คุณย้ายประโยคเองจะคงลำดับของคุณ)" if _plain_s() else "") + "\n\n"
                                    "**เรนเดอร์ซ้ำไม่ทับของเก่า** = ทุกรอบได้ไฟล์ชื่อใหม่ "
                                    "(`clip01.mp4` → `clip01_v2.mp4` → ...) ไฟล์รอบก่อนยังอยู่ครบ เรียงจากเก่าไปใหม่\n\n"
                                    "**ตัดเสียงปาก** = เริ่มแต่ละท่อนตรงที่เสียงพูดเริ่มจริง "
                                    "เสียงจ๊อบแจ๊บ ลมหายใจ และช่วงเงียบก่อนคำแรกจึงหายไป (คลิปสั้นลงเล็กน้อย · "
                                    "ฟังผลได้ที่ปุ่ม ▶ เล่นตามที่ตัด ในแท็บ ②)", elem_classes="pd-foot")
                with gr.Column(scale=3):
                    gallery = gr.Gallery(label="คลิปที่ได้", columns=3, height=620, object_fit="contain")
                    files = gr.Files(label="ดาวน์โหลด (mp4 + แคปชัน .txt)")
                    notes = gr.Markdown()

        # ---------------- ⑤ post, ⑥ phone
        post = post_ui.build(state, tabs)
        mobile = mobile_ui.build(tabs)

    # ---- update
    upd_check.click(check_update, None, [upd_msg, upd_go])
    auto_upd.input(lambda v: save_settings({"auto_update": bool(v)}), auto_upd, None)
    upd_go.click(do_update, None, [upd_msg, upd_go]).success(None, None, None, js=RELOAD_JS)
    demo.load(auto_check, None, [upd_msg, upd_go, upd_box])

    # ---- style controls
    controls = {"font": font, "caption_size": size, "caption_syllables": syl, "caption_pos_pct": pos,
                "font_color": color, "outline_color": outline, "outline_width": width, "highlight_color": hl,
                "text_style": text_style, "bg_opacity": bg_opacity, "animation": animation, "keyword_fx": keyword_fx,
                "active_word": active_word, "active_color": active_color, "caption_timing": caption_timing,
                "media_mode": media_mode, "media_fit": media_fit, "media_zoom": media_zoom,
                "media_card_pos": media_card_pos, "media_card_size": media_card_size}
    for _p, _c in (("hook", hook_c), ("cta", cta_c)):
        controls.update({f"{_p}_{_k}": _w for _k, _w in _c.items()})
    controls["sfx_level"] = sfx_level
    controls.update(sfx_dd)
    style_inputs = [controls[k] for k in STYLE_KEYS]
    pv = dict(fn=preview, inputs=[state, video, table, *style_inputs], outputs=preview_vid, show_progress="hidden")
    pv_media = dict(pv, fn=lambda *a: preview(*a, with_media=True))

    # ---- ① analyze / open
    LOAD_OUTS = [logbox, table, state, tabs, src_video, phrase_dd, sel_row, edit_info, context, proj_dd,
                 media_gal, media_dd]
    tl_sync = dict(fn=timeline_view, inputs=[state, table, sel_row, tl_sent], outputs=[tl_data, tl_sent],
                   show_progress="hidden")
    tl_push = dict(fn=None, inputs=[tl_data], outputs=None, js="(d) => { if (window.acTL) window.acTL.load(d); }")
    mk_sync = dict(fn=marks_view, inputs=[state, table], outputs=mk_data, show_progress="hidden")
    mk_push = dict(fn=None, inputs=[mk_data], outputs=None,
                   js="(d) => { try { window.acMarks = JSON.parse(d || '{}'); } catch (e) { window.acMarks = {}; } }")
    PD_OUTS = [prod_acc, prod_html, prod_table, split_pick, prod_gal, all_post, prod_files, prod_dd, prod_post,
               stock_msg, stock_pick, stock_new, split_box]
    pd_sync = dict(fn=products_view, inputs=[state, prod_dd], outputs=PD_OUTS, show_progress="hidden")
    analyze_btn.click(analyze_ui, [video, context, clip_style, n_clips, min_s, max_s, *vlog_plan, *story_plan,
                                   syl, split_auto], LOAD_OUTS,
                      show_progress_on=logbox).then(**pd_sync).then(**pv).then(**tl_sync).then(**tl_push).then(
        auto_shots, [state, prod_dd], [state, *PD_OUTS], show_progress_on=prod_gal)
    open_btn.click(open_project, proj_dd, LOAD_OUTS, show_progress_on=logbox).then(**pd_sync).then(**pv).then(
        **tl_sync).then(**tl_push)
    del_btn.click(delete_project_ui, [proj_dd, del_ok, state], [proj_dd, state, table, logbox],
                  js="(d, c, s) => [d, !!d && confirm('ลบงานนี้ถาวร รวมวิดีโอและคลิปที่เรนเดอร์ไว้ในงานนี้?'), s]"
                  ).then(**pd_sync)
    # the number of clips and their length: kept as soon as one of them is set, and shown as saved on a (re)load.
    # "change" and not "input": the ↺ arrow of a slider, and the slider pulling a typed number back inside its limits
    # when the box is left, change the value without an "input" - and what the page shows must be what is kept
    # Every cutting style has sliders of its own, each tied to the settings of that style and to nothing else: no
    # value can end up under another style, however fast the choice above them is changed
    for _keep_fn, _three in ((keep_plan, [n_clips, min_s, max_s]), (keep_plan_vlog, vlog_plan),
                             (keep_plan_story, story_plan)):
        for _c in _three:
            _c.change(_keep_fn, _three, plan_box, js=PLAN_FIT_JS, show_progress="hidden",
                      trigger_mode="always_last")
    # the tick box beside them: a click is all that changes it, so "input" is enough here
    split_auto.input(keep_split, split_auto, plan_box, show_progress="hidden")
    # ... and so it is with the cutting style: picked, kept, and the page shows what belongs to it
    MODE_OUTS = [context, plan_box, sell_box, vlog_box, story_box]
    clip_style.input(keep_mode, clip_style, MODE_OUTS, show_progress="hidden")
    demo.load(load_plan, None, [n_clips, min_s, max_s, plan_box, split_auto, clip_style, *MODE_OUTS[:1],
                                *MODE_OUTS[2:], *vlog_plan, *story_plan], show_progress="hidden")
    demo.load(refresh_projects, None, proj_dd)
    proj_dd.focus(refresh_projects, None, proj_dd, show_progress="hidden")  # picks up work sent in from a phone
    inbox_list = dict(fn=lambda: gr.update(choices=phone.inbox()), inputs=None, outputs=inbox_dd,
                      show_progress="hidden")
    demo.load(**inbox_list)
    inbox_refresh.click(**inbox_list)
    inbox_dd.focus(**inbox_list)
    inbox_use.click(use_inbox, inbox_dd, video)
    video.change(show_upload, [video, state], src_video, show_progress="hidden")
    video.change(**pv)

    # ---- ② edit
    EDIT_IO = dict(inputs=[state, table, sel_row], outputs=[state, table, sel_row, edit_info])
    table.select(on_select, state, [sel_row, edit_info], show_progress="hidden").then(**tl_sync).then(**tl_push)
    table.input(autosave, [state, table], [state, table], show_progress="hidden")
    table.change(**tl_sync).then(**tl_push)            # any edit redraws the timeline
    table.change(**mk_sync).then(**mk_push)            # ... and the marks on unsure words
    edit_tab.select(**mk_sync).then(**mk_push)
    FIX_IO = dict(fn=replace_all, inputs=[state, table, fix_old, fix_new, fix_keep],
                  outputs=[state, table, fix_msg, gloss_terms, gloss_pairs])
    fix_btn.click(**FIX_IO).then(**pd_sync).then(**pv)
    fix_new.submit(**FIX_IO).then(**pd_sync).then(**pv)
    edit_tab.select(**pd_sync)
    # one clip at a time; the filter's list follows whatever changes the clips
    clip_dd.input(set_filter, [state, table, clip_dd], [state, table, sel_row, edit_info], show_progress="hidden")
    table.change(filter_view, state, clip_dd, show_progress="hidden")
    # the product box
    split_btn.click(split_products, [state, table, split_pick, min_s, max_s, syl],
                    [state, table, sel_row, edit_info], show_progress_on=prod_html).then(**pd_sync)
    prod_table.input(products_edit, [state, prod_table, split_pick, prod_dd],
                     [state, prod_html, prod_table, split_pick, prod_gal, all_post, prod_files, prod_dd, prod_post,
                      stock_msg], show_progress="hidden")
    XL_IO = dict(fn=save_stock, inputs=[state, stock_pick, stock_new],
                 outputs=[state, stock_msg, stock_pick, stock_new], show_progress="minimal")
    stock_btn.click(**XL_IO)
    stock_new.submit(**XL_IO)  # Enter in the box for the name of a new file saves as well
    stock_pick.input(pick_stock, [state, stock_pick], [state, stock_msg, stock_new], show_progress="hidden")
    stock_open_btn.click(open_stock, [state, stock_pick], None, show_progress="hidden")
    copy_all_btn.click(copied, all_post, None, js=COPY_JS % "copy-all", show_progress="hidden")
    copy_post_btn.click(copied, prod_post, None, js=COPY_JS % "copy-post", show_progress="hidden")
    shots_btn.click(make_shots, [state, prod_dd], [state, *PD_OUTS], show_progress_on=prod_gal)
    prod_gal.select(shot_pick, state, prod_dd, show_progress="hidden").then(
        show_post, [state, prod_dd], prod_post, show_progress="hidden")
    prod_dd.input(show_post, [state, prod_dd], prod_post, show_progress="hidden")
    prod_post.blur(save_post, [state, prod_dd, prod_post], [state, prod_files], show_progress="hidden")
    frame_btn.click(shot_from_video, [state, prod_dd, shot_t], [state, *PD_OUTS], show_progress_on=prod_gal,
                    js="(s, p, t) => [s, p, (document.querySelector('#src-video video') || {currentTime: -1}).currentTime]")
    edit_tab.select(**tl_sync).then(**tl_push)
    tl_go.click(timeline_op, [state, table, sel_row, tl_cmd, syl], [state, table, sel_row, edit_info],
                js="(s, t, r, c, y) => [s, t, r, window.acTL ? window.acTL.takeCmd() : '[]', y]",
                trigger_mode="multiple", show_progress="hidden")
    up_btn.click(lambda s, t, r: op_move(s, t, r, -1), **EDIT_IO)
    down_btn.click(lambda s, t, r: op_move(s, t, r, 1), **EDIT_IO)
    delrow_btn.click(op_delete, **EDIT_IO)
    dup_btn.click(op_dup_clip, **EDIT_IO).then(**pd_sync)
    delclip_btn.click(op_del_clip, [state, table, sel_row, del_ok], [state, table, sel_row, edit_info],
                      js="(s, t, r, c) => [s, t, r, confirm('ลบคลิปนี้ออกจากงาน?')]").then(**pd_sync)
    insert_btn.click(op_insert, [state, table, sel_row, phrase_dd, syl], [state, table, sel_row, edit_info])
    resplit_btn.click(resplit, [state, table, syl], [state, table]).then(**pv)
    hook_btn.click(op_hooks, [state, table, sel_row, hook_n, syl], [state, table, sel_row, edit_info],
                   show_progress_on=edit_info).then(**pd_sync)
    media_up.upload(media_upload, [state, table, media_up], [state, media_gal, media_dd, media_up])
    media_gal.select(media_pick, state, media_dd, show_progress="hidden")
    media_set_btn.click(media_assign, [state, table, sel_row, media_dd], [state, table, sel_row, edit_info])
    media_clr_btn.click(media_clear, **EDIT_IO)
    media_del_btn.click(media_delete, [state, table, media_dd, del_ok], [state, table, media_gal, media_dd],
                        js="(s, t, n, c) => [s, t, n, n != null && confirm('ลบภาพแทรกนี้ออกจากงาน? แถวที่ใช้ภาพนี้จะกลับเป็นภาพคนพูด')]")
    demo.load(gloss_show, None, [gloss_terms, gloss_pairs])
    gloss_save_btn.click(gloss_save, [gloss_terms, gloss_pairs], gloss_msg)
    gloss_apply_btn.click(gloss_apply, [state, table, gloss_terms, gloss_pairs], [state, table, gloss_msg])

    # ---- ③ style
    keep = dict(fn=save_style, inputs=style_inputs, outputs=None, show_progress="hidden")  # saved as soon as set
    template.input(apply_template, template, style_inputs).then(**pv).then(**keep)
    # profiles: the whole look under a name; picking one fills every control, then it is the look in use
    profile_dd.input(profile_apply, profile_dd, style_inputs).then(**pv).then(**keep)
    profile_save_btn.click(profile_save, [profile_name, profile_dd, *style_inputs], [profile_dd, profile_name])
    profile_name.submit(profile_save, [profile_name, profile_dd, *style_inputs], [profile_dd, profile_name])
    profile_del_btn.click(profile_delete, [profile_dd, del_ok], profile_dd,
                          js="(n, c) => [n, !!n && confirm('ลบโปรไฟล์ \"' + n + '\" ?')]")
    profile_dd.focus(profile_list, None, profile_dd, show_progress="hidden")
    for _p, _c, _t in (("hook", hook_c, hook_tmpl), ("cta", cta_c, cta_tmpl)):
        _t.input((lambda p: (lambda name: apply_label_template(name, p)))(_p), _t,
                 [_c[_k] for _k in LABEL_KEYS]).then(**pv).then(**keep)
    for k, c in zip(STYLE_KEYS, style_inputs):
        _changed = c.release if isinstance(c, gr.Slider) else c.input
        if not k.startswith("sfx_") and k != "caption_timing":
            _changed(**(pv_media if k.startswith("media_") else pv))
        _changed(**keep)
    for _key, _lab, _grp in SFX_EVENTS:
        _play = (lambda g: (lambda choice: play_sfx(choice, g)))(_grp)
        sfx_btn[_key].click(_play, sfx_dd[_key], sfx_player, show_progress="hidden")
        sfx_dd[_key].input(_play, sfx_dd[_key], sfx_player, show_progress="hidden")
    sfx_upload.upload(upload_sfx, sfx_upload, [sfx_dd[k] for k, _, _ in SFX_EVENTS] + [sfx_msg, sfx_upload])
    demo.load(load_style, None, style_inputs, show_progress="hidden").then(**pv)
    # dragging on the preview: the page hands over what was dragged where, its position slider follows, and from
    # there everything goes as if the slider had been moved; the page is told where things are with every preview
    pos_go.click(set_pos, [pos_cmd, del_ok], [pos, hook_c["pos_pct"], cta_c["pos_pct"]],
                 js="(c, k) => [window.acDrag || '', k]", show_progress="hidden").then(**pv).then(**keep)
    preview_vid.change(fn=None, inputs=[pos, size, hook_c["pos_pct"], hook_c["size"], hook_c["enabled"],
                                        hook_c["duration"], cta_c["pos_pct"], cta_c["size"], cta_c["enabled"]],
                       outputs=None, show_progress="hidden",
                       js="(a, b, c, d, e, f, g, h, i) => { window.acPos = {caption: {pos: a, size: b, on: true}, "
                          "hook: {pos: c, size: d, on: e, dur: f}, cta: {pos: g, size: h, on: i}}; }")

    # ---- ④ render
    render_tab.select(refresh_render, [state, table, *style_inputs], [state, render_pick, gallery, files, notes],
                      show_progress="hidden")
    render_btn.click(render_sel, [state, table, render_pick, cta_all, music, subtitles, use_sfx, zoom, *style_inputs],
                     [render_log, state, render_pick, gallery, files, notes], show_progress_on=render_log)
    mouth.input(set_mouth, mouth, None, show_progress="hidden").then(**tl_sync).then(**tl_push)
    long_btn.click(render_long_ui,
                   [state, table, render_pick, cta_all, music, subtitles, use_sfx, zoom, *style_inputs],
                   [render_log, state, render_pick, gallery, files, notes], show_progress_on=render_log)
    folder_btn.click(open_folder, state, None)

    # ---- the way on to the next step: the button at the top of a step opens the next one
    for _btn, _to in ((next_style, "style"), (next_render, "render"), (next_post, "post")):
        _btn.click(lambda to=_to: gr.Tabs(selected=to), None, tabs, show_progress="hidden")

    # ---- ⑤ post, ⑥ phone
    demo.load(post.on_load, None, post.load_outs, show_progress="hidden")
    demo.load(mobile.on_load, None, mobile.load_outs, show_progress="hidden")


def _clean_uploads(max_age_h=36):
    """Old uploads are safe to drop: every project keeps its own link/copy of its video."""
    root = os.environ.get("GRADIO_TEMP_DIR") or ""
    if not root.startswith(os.path.join(APP_DIR, "cache")) or not os.path.isdir(root):
        return
    limit = time.time() - max_age_h * 3600
    for dirpath, _, filenames in os.walk(root, topdown=False):
        for fn in filenames:
            path = os.path.join(dirpath, fn)
            try:
                if os.path.getmtime(path) < limit:
                    os.remove(path)
            except OSError:
                pass
        try:
            if dirpath != root and not os.listdir(dirpath):
                os.rmdir(dirpath)
        except OSError:
            pass


if __name__ == "__main__":
    _clean_uploads()
    view.sweep()
    phone.autostart()
    watch.autostart()
    if CFG.get("whisper_preload", True):  # the speech model loads while the page opens, not when an analysis starts
        preload_whisper(CFG["whisper_model"], lambda m: print(f"[AutoClip] {m}", flush=True))
    if not RESTARTED:  # after an update the page that is open reloads itself: no second window
        window.open_when_ready(URL, WINDOW_PROFILE, CFG.get("own_window", True))
    demo.queue().launch(inbrowser=False, server_port=7860, css=CSS, head=HEAD, theme=THEME,
                        allowed_paths=[os.path.join(APP_DIR, "outputs"), os.path.join(APP_DIR, "cache"), SFX_DIR])
