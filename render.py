"""Turn one selected clip into a finished 9:16 MP4: cuts, zoom, subtitles, SFX, music, loudness."""
import hashlib
import os
import re
import shutil
import subprocess

from pythainlp.tokenize import syllable_tokenize, word_tokenize

_ENCODER = None


# ---------------------------------------------------------------- planning
def plan_clip(clip, by_id, cfg):
    """Return pieces [{src_s, src_e, zoom, out_s, out_e, pi}] and per-phrase output spans."""
    fillers = set(cfg["fillers"])
    keywords = [k for k in clip.get("keywords", []) if k]
    pieces, spans = [], []
    t = 0.0
    prev_src_end, prev_id = None, None
    alt = False
    for pi, ph in enumerate(clip["phrases"]):
        p = by_id[ph["id"]]
        start, end = max(0.0, p["s"] - 0.05), p["e"] + 0.10
        contiguous = prev_id is not None and ph["id"] == prev_id + 1
        if contiguous and prev_src_end is not None:
            start = max(start, prev_src_end)
        # cut out filler words
        holes = [(w["s"], w["e"]) for w in p["words"]
                 if w["t"].strip() in fillers and w["e"] - w["s"] >= 0.12]
        segs, cur = [], start
        for hs, he in holes:
            if hs - cur > 0.15:
                segs.append((cur, hs))
            cur = max(cur, he)
        if end - cur > 0.15:
            segs.append((cur, end))
        if not segs:
            continue

        has_kw = any(k in ph["text"] for k in keywords)
        if has_kw:
            zoom = cfg["zoom_punch"]
        else:
            if not contiguous:
                alt = not alt  # change framing on every jump to hide the cut
            zoom = cfg["zoom_alt"] if alt else 1.0

        span_s = t
        for s, e in segs:
            pieces.append({"src_s": s, "src_e": e, "zoom": zoom, "out_s": t, "out_e": t + (e - s), "pi": pi})
            t += e - s
        spans.append({"pi": pi, "out_s": span_s, "out_e": t, "text": ph["text"], "kw": has_kw, "jump": not contiguous})
        prev_src_end, prev_id = segs[-1][1], ph["id"]
    return pieces, spans, t


# ---------------------------------------------------------------- subtitles
def _ass_time(x):
    x = max(0.0, x)
    h, rem = divmod(x, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _esc(text):
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def hex_to_ass(color, default="&H00FFFFFF"):
    """'#rrggbb' or 'rgb(a)(r,g,b,..)' -> ASS '&H00BBGGRR'. ASS strings pass through."""
    if not color:
        return default
    c = str(color).strip()
    if c.startswith("&H"):
        return c
    m = re.match(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)", c)
    if m:
        r, g, b = (int(float(x)) for x in m.groups())
    else:
        c = c.lstrip("#")
        if len(c) == 3:
            c = "".join(ch * 2 for ch in c)
        if len(c) < 6:
            return default
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    return f"&H00{b:02X}{g:02X}{r:02X}"


def _syllables(word):
    if not re.search(r"[\u0E00-\u0E7F]", word):
        return 1  # numbers / latin words count as one
    return max(1, len([s for s in syllable_tokenize(word, engine="dict") if s.strip()]))


def _chunks(text, max_syl):
    """Split subtitle text into lines of at most `max_syl` Thai syllables, breaking at word boundaries."""
    tokens = word_tokenize(text, engine="newmm", keep_whitespace=True)
    out, cur, n = [], "", 0
    for tok in tokens:
        if tok.isspace():
            cur += " " if cur else ""
            continue
        if re.fullmatch(r"[ๆฯ.,!?…)\]\"']+", tok):  # never start a line with ๆ or punctuation
            cur = cur.rstrip() + tok
            continue
        k = _syllables(tok)
        if cur.strip() and n + k > max_syl:
            out.append(cur.strip())
            cur, n = "", 0
        cur += tok
        n += k
    if cur.strip():
        out.append(cur.strip())
    return out


def build_ass(clip, spans, total, cfg, subtitles=True):
    W, H, font = cfg["width"], cfg["height"], cfg["font"]
    hl = hex_to_ass(cfg["highlight_color"], "&H0000E5FF")
    fc = hex_to_ass(cfg.get("font_color"), "&H00FFFFFF")
    oc = hex_to_ass(cfg.get("outline_color"), "&H00000000")
    ow = cfg.get("outline_width", 7)
    cap_mv = int(H * cfg.get("caption_pos_pct", 25) / 100)
    cta_mv = cap_mv + 300 if cap_mv < H * 0.45 else max(200, cap_mv - 300)
    keywords = [k for k in clip.get("keywords", []) if k]
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{cfg['caption_size']},{fc},{fc},{oc},&H80000000,-1,0,0,0,100,100,0,0,1,{ow},{3 if ow else 0},2,70,70,{cap_mv},1
Style: Hook,{font},74,&H00000000,&H00000000,&H0000E5FF,&H00000000,-1,0,0,0,100,100,0,0,3,20,0,8,90,90,250,1
Style: Cta,{font},70,&H00FFFFFF,&H00FFFFFF,&H002A2AEE,&H00000000,-1,0,0,0,100,100,0,0,3,20,0,2,90,90,{cta_mv},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    pop = r"{\fscx78\fscy78\t(0,90,\fscx106\fscy106)\t(90,160,\fscx100\fscy100)}"
    if subtitles:
        for sp in spans:
            parts = _chunks(sp["text"], int(cfg.get("caption_syllables", 6)))
            if not parts:
                continue
            dur = sp["out_e"] - sp["out_s"]
            n = sum(sum(_syllables(w) for w in word_tokenize(c, engine="newmm") if w.strip()) or 1 for c in parts)
            t = sp["out_s"]
            for c in parts:
                d = dur * (sum(_syllables(w) for w in word_tokenize(c, engine="newmm") if w.strip()) or 1) / n
                color = r"{\c" + hl + "}" if any(k in c or c in k for k in keywords if len(c) > 1) else ""
                ev.append(f"Dialogue: 1,{_ass_time(t)},{_ass_time(t + d)},Cap,,0,0,0,,{pop}{color}{_esc(c)}")
                t += d
    hook = (clip.get("hook_text") or "").strip()
    if hook:
        ev.append(f"Dialogue: 2,{_ass_time(0)},{_ass_time(min(3.0, total))},Hook,,0,0,0,,{{\\fad(150,200)}}{_esc(hook)}")
    cta = (clip.get("cta_text") or "").strip()
    if cta and total > 6:
        ev.append(f"Dialogue: 2,{_ass_time(total - 3.0)},{_ass_time(total)},Cta,,0,0,0,,{{\\fad(200,0)}}{pop}{_esc(cta)}")
    return head + "\n".join(ev) + "\n"


# ---------------------------------------------------------------- ffmpeg
def _copy_fonts(work_dir):
    fonts_src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
    fonts_dst = os.path.join(work_dir, "fonts")
    os.makedirs(fonts_dst, exist_ok=True)
    if os.path.isdir(fonts_src):
        for fn in os.listdir(fonts_src):
            if fn.lower().endswith((".ttf", ".otf")):
                shutil.copy2(os.path.join(fonts_src, fn), fonts_dst)


def _even(x):
    return int(round(x / 2.0)) * 2


def _encoder():
    global _ENCODER
    if _ENCODER is None:
        test = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=s=256x256:d=0.2",
                "-c:v", "h264_nvenc", "-f", "null", "-"]
        ok = subprocess.run(test, capture_output=True).returncode == 0
        _ENCODER = (["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "0"] if ok
                    else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"])
    return _ENCODER


def _ffmpeg_major():
    out = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout
    m = re.search(r"ffmpeg version n?(\d+)", out)
    return int(m.group(1)) if m else 6


def sfx_events(spans, total, sfx, use_sfx):
    if not use_sfx:
        return []
    ev = []
    if "whoosh" in sfx:
        ev.append((sfx["whoosh"], 0.0, 0.6))
    for sp in spans:
        if sp["kw"] and "pop" in sfx and sp["out_s"] > 0.5:
            ev.append((sfx["pop"], sp["out_s"], 0.7))
        elif sp["jump"] and sp["pi"] > 0 and "whoosh" in sfx:
            ev.append((sfx["whoosh"], max(0.0, sp["out_s"] - 0.25), 0.25))
    if "ding" in sfx and total > 6:
        ev.append((sfx["ding"], total - 3.0, 0.8))
    return ev


def render_clip(src, clip, by_id, out_path, work_dir, cfg, sfx, music=None,
                subtitles=True, use_sfx=True, zoom=True, log=print):
    os.makedirs(work_dir, exist_ok=True)
    if not zoom:
        cfg = {**cfg, "zoom_alt": 1.0, "zoom_punch": 1.0}
    pieces, spans, total = plan_clip(clip, by_id, cfg)
    if not pieces:
        raise RuntimeError("clip has no usable pieces")

    with open(os.path.join(work_dir, "subs.ass"), "w", encoding="utf-8") as f:
        f.write(build_ass(clip, spans, total, cfg, subtitles))
    _copy_fonts(work_dir)

    W, H, fps = cfg["width"], cfg["height"], cfg["fps"]
    args, fl = [], []
    for i, pc in enumerate(pieces):
        d = pc["src_e"] - pc["src_s"]
        args += ["-ss", f"{pc['src_s']:.3f}", "-t", f"{d:.3f}", "-i", os.path.abspath(src)]
        sw, sh = _even(W * pc["zoom"]), _even(H * pc["zoom"])
        fl.append(f"[{i}:v]scale={sw}:{sh}:force_original_aspect_ratio=increase:force_divisible_by=2,"
                  f"crop={W}:{H},setsar=1,fps={fps},format=yuv420p[v{i}]")
        fade = min(0.012, d / 4)
        fl.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,"
                  f"afade=t=in:d={fade:.3f},afade=t=out:st={d - fade:.3f}:d={fade:.3f}[a{i}]")
    n = len(pieces)
    fl.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vc][ac]")
    fl.append("[vc]subtitles=filename=subs.ass:fontsdir=fonts[vout]")

    idx = n
    mix = ["[voice]"]
    events = sfx_events(spans, total, sfx, use_sfx)
    if music:
        fl.append("[ac]asplit=2[voice][sc]")
    else:
        fl.append("[ac]anull[voice]")
    for path, at, vol in events:
        args += ["-i", os.path.abspath(path)]
        ms = int(at * 1000)
        fl.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,"
                  f"volume={vol * cfg['sfx_volume'] / 0.55:.3f},adelay={ms}|{ms}[s{idx}]")
        mix.append(f"[s{idx}]")
        idx += 1
    if music:
        args += ["-stream_loop", "-1", "-i", os.path.abspath(music)]
        fl.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={cfg['music_volume']},"
                  f"atrim=0:{total:.3f}[mus]")
        fl.append("[mus][sc]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[mduck]")
        mix.append("[mduck]")
        idx += 1
    fl.append("".join(mix) + f"amix=inputs={len(mix)}:normalize=0:duration=first,"
              f"loudnorm=I={cfg['loudness_lufs']}:TP=-1.5:LRA=11,aresample=48000[aout]")

    graph = ";".join(fl)
    with open(os.path.join(work_dir, "filter.txt"), "w", encoding="utf-8") as f:
        f.write(graph)
    if len(graph) + sum(len(a) + 3 for a in args) < 28000:  # fits the Windows command-line limit
        fc = ["-filter_complex", graph]
    else:
        fc = ["-/filter_complex", "filter.txt"] if _ffmpeg_major() >= 7 else ["-filter_complex_script", "filter.txt"]

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args, *fc,
           "-map", "[vout]", "-map", "[aout]", *_encoder(), "-r", str(fps),
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", os.path.abspath(out_path)]
    r = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("ffmpeg error:\n" + r.stderr[-2000:])
    return total


def _preview_bg(src, at, cfg, work_dir):
    """Full-size background PNG for the preview: a frame of the video (cached) or a plain placeholder."""
    W, H = cfg["width"], cfg["height"]
    if src:
        st = os.stat(src)
        key = hashlib.sha1(f"{src}|{st.st_size}|{int(st.st_mtime)}|{at:.2f}|{W}x{H}".encode()).hexdigest()[:12]
        bg = os.path.join(work_dir, f"bg_{key}.png")
        if not os.path.exists(bg):
            cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", os.path.abspath(src),
                   "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}", "-frames:v", "1", bg]
            if subprocess.run(cmd, capture_output=True).returncode == 0:
                return bg
        else:
            return bg
    bg = os.path.join(work_dir, f"bg_placeholder_{W}x{H}.png")
    if not os.path.exists(bg):
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=0x4a5160:s={W}x{H}",
               "-vf", f"drawbox=x=0:y={H // 2}:w={W}:h={H // 2}:color=0x343a46:t=fill", "-frames:v", "1", bg]
        subprocess.run(cmd, check=True, capture_output=True)
    return bg


def preview_frame(src, at, sample_clip, cfg, out_png, work_dir):
    """Still image of the current subtitle style (size, colors, position, line length) plus the hook label."""
    os.makedirs(work_dir, exist_ok=True)
    bg = _preview_bg(src, at, cfg, work_dir)
    spans = [{"pi": 0, "out_s": 0.0, "out_e": 30.0, "text": sample_clip["text"], "kw": False, "jump": False}]
    clip = {"keywords": sample_clip.get("keywords", []), "hook_text": sample_clip.get("hook_text", ""), "cta_text": ""}
    ass = build_ass(clip, spans, 30.0, cfg).replace(r"\fscx78\fscy78", r"\fscx100\fscy100")
    ass = ass.replace(r"{\fad(150,200)}", "")
    with open(os.path.join(work_dir, "preview.ass"), "w", encoding="utf-8") as f:
        f.write(ass)
    _copy_fonts(work_dir)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-loop", "1", "-i", bg,
           "-vf", "subtitles=filename=preview.ass:fontsdir=fonts,scale=540:-2",
           "-ss", "0.5", "-frames:v", "1", os.path.abspath(out_png)]
    r = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-1000:])
    return out_png
