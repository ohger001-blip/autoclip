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
from config import APP_DIR, STYLE_KEYS, plain_under


def sig(clip, style):
    """Fingerprint of what a clip would render to - tells whether its rendered file is still current."""
    core = {k: clip.get(k) for k in ("hook_text", "keywords", "cta_text", "phrases")}
    uses_media = any(ph.get("media") for ph in clip.get("phrases", []))
    look = {k: style.get(k) for k in STYLE_KEYS
            if not k.startswith("sfx_") and (uses_media or not k.startswith("media_"))}
    raw = json.dumps([core, look], ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def analyze(src, context, n_clips, min_s, max_s, cfg, log=print, progress=None):
    """Transcribe, let Claude pick the clips, save as a new project. Raises RuntimeError with a Thai message."""
    import highlight
    import transcribe as tr

    progress = progress or (lambda frac, desc="": None)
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
    progress(0.88, "Claude กำลังเลือกท่อนไฮไลท์…")
    sel = highlight.select_clips(phrases, int(n_clips), int(min_s), int(max_s), context, cfg["claude_model"], log,
                                 syllables=int(cfg.get("caption_syllables", 6)), glossary_note=glossary.claude_note(g),
                                 plain_under_s=plain_under(cfg))
    if not sel["clips"]:
        raise RuntimeError("Claude ไม่ได้เลือกคลิปใดเลย ลองเปลี่ยนความยาวหรือจำนวนคลิป")
    glossary.fix_clips(sel["clips"], g)
    glossary.fix_products(sel.get("products"), g)
    proj = project.new_project(src, context, phrases, sel["clips"], sel.get("product", ""), sel.get("products"))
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


def run(src, context, n_clips, min_s, max_s, cfg, log=print, progress=None):
    """analyze + render_all. progress(fraction 0..1, text). Returns (project, clips rendered)."""
    progress = progress or (lambda frac, desc="": None)
    proj = analyze(src, context, n_clips, min_s, max_s, cfg, log, lambda f, d="": progress(0.55 * f, d))
    done = render_all(proj, cfg, log,
                      lambda i, total: progress(0.55 + 0.45 * i / max(total, 1),
                                                f"กำลังเรนเดอร์คลิป {min(i + 1, total)}/{total}"))
    return proj, done
