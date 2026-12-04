"""The whole job without the screen: video in -> project with rendered clips out.

The app's tabs run these steps one at a time with the user checking in between; a video sent from a phone
runs straight through with the settings saved on this computer (pipeline.run).
"""
import hashlib
import json
import os
import time

import glossary
import project
from config import APP_DIR, MODE_NAMES, STYLE_KEYS, mode_of, plain_under


def sig(clip, style):
    """Fingerprint of what a clip would render to - tells whether its rendered file is still current."""
    core = {k: clip.get(k) for k in ("hook_text", "keywords", "cta_text", "phrases")}
    uses_media = any(ph.get("media") for ph in clip.get("phrases", []))
    look = {k: style.get(k) for k in STYLE_KEYS
            if not k.startswith("sfx_") and (uses_media or not k.startswith("media_"))}
    raw = json.dumps([core, look], ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def analyze(src, context, n_clips, min_s, max_s, cfg, log=print, progress=None, mode="sell"):
    """Transcribe, let Claude cut the clips in the cutting style `mode` (config.CLIP_MODES), save as a new project.
    Raises RuntimeError with a Thai message."""
    import highlight
    import transcribe as tr

    progress = progress or (lambda frac, desc="": None)
    mode = mode_of(mode)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError("ไม่พบ ANTHROPIC_API_KEY ในไฟล์ .env บนคอม")
    if min_s > max_s:
        min_s, max_s = max_s, min_s
    g = glossary.load()
    progress(0.01, "กำลังถอดเสียง…")
    words = tr.transcribe(src, os.path.join(APP_DIR, "cache"), cfg["whisper_model"],
                          glossary.whisper_prompt(context, g), log,
                          lambda f, d="": progress(0.85 * f, d or "กำลังถอดเสียง…"))
    phrases = tr.build_phrases(words)
    if not phrases:
        raise RuntimeError("ไม่พบเสียงพูดในวิดีโอนี้")
    progress(0.88, "Claude กำลังเลือกท่อนไฮไลท์…" if mode == "sell" else f"Claude กำลังตัดคลิปแบบ {MODE_NAMES[mode]}…")
    sel = highlight.select_clips(phrases, int(n_clips), int(min_s), int(max_s), context, cfg["claude_model"], log,
                                 syllables=int(cfg.get("caption_syllables", 6)), glossary_note=glossary.claude_note(g),
                                 plain_under_s=plain_under(cfg), mode=mode)
    if not sel["clips"]:
        raise RuntimeError("Claude ไม่ได้เลือกคลิปใดเลย ลองเปลี่ยนความยาวหรือจำนวนคลิป")
    glossary.fix_clips(sel["clips"], g)
    glossary.fix_products(sel.get("products"), g)
    proj = project.new_project(src, context, phrases, sel["clips"], sel.get("product", ""), sel.get("products"),
                               mode=mode)
    import timeline

    if timeline.ensure_onsets(proj):  # where the voice really starts in each phrase
        project.save(proj)
    import view

    view.ensure(proj)  # the small copy for watching: opening this work on the computer shows its video at once
    progress(1.0, "วิเคราะห์เสร็จ")
    return proj


def render_all(proj, cfg, log=print, progress=None):
    """Render every clip of a project with the settings in cfg. Returns how many succeeded."""
    from render import render_clip
    from sfx import ensure_sfx

    import timeline

    if timeline.ensure_onsets(proj):  # work from before v1.21: measured now
        project.save(proj)
    style = {k: cfg.get(k) for k in STYLE_KEYS}
    ids, media = project.by_id(proj), project.media_for_render(proj)
    sfx = ensure_sfx(os.path.join(APP_DIR, "sfx"), log)
    total, done = len(proj["clips"]), 0
    for i, clip in enumerate(proj["clips"]):
        if progress:
            progress(i, total)
        out = project.new_clip_file(proj, clip)  # a name of its own: earlier renders stay
        try:
            dur = render_clip(proj["src"], clip, ids, out, os.path.join(proj["dir"], f"_work{int(clip['uid']):02d}"),
                              cfg, sfx, log=log, media=media)
        except Exception as e:
            log(f"คลิป {clip.get('uid')} เรนเดอร์ไม่สำเร็จ: {str(e)[:300]}")
            project.discard(out)
            continue
        with open(out[:-4] + ".txt", "w", encoding="utf-8") as f:
            f.write(project.post_text(clip) + "\n")
        clip["rendered"] = {"dur": round(dur, 2), "at": time.time(), "sig": sig(clip, style),
                            "file": os.path.basename(out)}
        project.save(proj)
        done += 1
    if progress:
        progress(total, total)
    if not done:
        raise RuntimeError("เรนเดอร์ไม่สำเร็จสักคลิป (ดูรายละเอียดในหน้าต่างดำของโปรแกรมบนคอม)")
    return done


SPLIT_BATCH = 5  # products per request when Claude cuts one clip for each (as in tab ②)
# how to get the missing clips by hand - for work that ran without the screen, and for the analysis in tab ①
SPLIT_HOW = "เปิดงานนี้บนคอมที่แท็บ ① → เปิดงานเดิม แล้วกดปุ่ม ✂️ ตัดคลิปให้สินค้าที่ติ๊กไว้ ใต้ตารางสินค้าในแท็บ ② ได้"
SPLIT_HOW_HERE = "กดปุ่ม ✂️ ตัดคลิปให้สินค้าที่ติ๊กไว้ ใต้ตารางสินค้าในแท็บ ② เพื่อลองอีกครั้งได้"


def split_rest(proj, min_s, max_s, cfg, log=print, progress=None, how=SPLIT_HOW):
    """A clip for every product: when the video shows several products, each one that has no clip yet gets one
    (Claude cuts them, a few products per request, as the button under the product table of tab ② does) and the
    clips join the work. Runs after the analysis - in tab ① and for work that comes in without the screen.

    Returns (the clips that were added, a sentence for the user when a product is still without a clip - else "";
    `how` is the end of that sentence: the way to get the clip by hand).
    What was cut before a request failed stays in the work."""
    import highlight

    progress = progress or (lambda frac, desc="": None)
    rows = project.product_rows(proj)[0]
    if len(rows) < 2:
        return [], ""
    lacking = {r["pid"] for r in rows if not r["clips"]}
    todo = [p for p in project.ensure_pids(proj) if p["pid"] in lacking]
    if not todo:
        return [], ""
    if min_s > max_s:
        min_s, max_s = max_s, min_s
    g = glossary.load()
    added, problem = [], ""
    for i in range(0, len(todo), SPLIT_BATCH):
        part = todo[i:i + SPLIT_BATCH]
        progress(i / len(todo), f"Claude กำลังตัดคลิปของสินค้า {i + 1}–{i + len(part)} จาก {len(todo)}")
        try:
            clips = highlight.product_clips(proj["phrases"], part, int(min_s), int(max_s), proj.get("context", ""),
                                            cfg["claude_model"], log, int(cfg.get("caption_syllables", 6)),
                                            glossary.claude_note(g), plain_under_s=plain_under(cfg),
                                            every=project.ensure_pids(proj))
        except Exception as e:
            problem = (str(e) or type(e).__name__)[:200]
            log(f"ตัดเป็นสินค้าละคลิปไม่สำเร็จ: {problem}")
            break
        glossary.fix_clips(clips, g)
        added += [project.add_clip(proj, c) for c in clips]
    if added:
        project.save(proj)
        log(f"ตัดเป็นสินค้าละคลิป: เพิ่ม {len(added)} คลิป")
    left = [r["name"] for r in project.product_rows(proj)[0] if not r["clips"]]
    if not left:
        return added, ""
    why = f"ตัดไม่สำเร็จ: {problem}" if problem else "Claude ไม่ได้ส่งคลิปของสินค้านี้กลับมา"
    return added, f"สินค้าที่ยังไม่ได้คลิปของตัวเอง: {', '.join(left)} ({why}) → {how}"


def run(src, context, n_clips, min_s, max_s, cfg, log=print, progress=None, split=False, note=None, mode="sell"):
    """analyze + render_all, in the cutting style `mode`; with `split`, a video that shows several products gets a
    clip for each product that has none (split_rest) before the rendering - in the selling style only: the other
    styles do not cut by product. progress(fraction 0..1, text); note(text) is told what the user should know about
    the outcome. Returns (project, clips rendered)."""
    progress = progress or (lambda frac, desc="": None)
    mode = mode_of(mode)
    split = bool(split) and mode == "sell"
    cut = 0.47 if split else 0.55  # how much of the bar the analysis gets
    proj = analyze(src, context, n_clips, min_s, max_s, cfg, log, lambda f, d="": progress(cut * f, d), mode=mode)
    if split:
        try:
            told = split_rest(proj, min_s, max_s, cfg, log, lambda f, d="": progress(cut + (0.55 - cut) * f, d))[1]
        except Exception as e:  # an extra: whatever goes wrong in it, the clips the analysis found are still made
            told = f"ตัดเป็นสินค้าละคลิปไม่สำเร็จ ({(str(e) or type(e).__name__)[:200]}) → {SPLIT_HOW}"
            log(told)
        if told and note:
            note(told)
    done = render_all(proj, cfg, log,
                      lambda i, total: progress(0.55 + 0.45 * i / max(total, 1),
                                                f"กำลังเรนเดอร์คลิป {min(i + 1, total)}/{total}"))
    return proj, done
