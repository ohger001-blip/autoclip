"""Turn one selected clip into a finished 9:16 MP4: cuts, zoom, subtitles, SFX, music, loudness."""
import difflib
import functools
import hashlib
import math
import os
import re
import shutil
import subprocess
import tempfile

from pythainlp.corpus import thai_words
from pythainlp.tokenize import syllable_tokenize, word_tokenize
from pythainlp.util import dict_trie

import timing

_ENCODER = None
_BOX4 = None


# ---------------------------------------------------------------- filler words
# Also real words, or what Whisper writes for something else ("อ่า ปากค้าง" for "อ้าปากค้าง"): these are only cut out
# when the subtitle text - corrected by Claude or by the user - no longer has them.
_MAYBE_FILLER = {"เออ", "อ่า", "อ้า"}


@functools.lru_cache(maxsize=4)
def _filler_tools(fillers):
    """(search pattern, dictionary for word_tokenize) for a tuple of filler words."""
    words = sorted({f.strip() for f in fillers if f and f.strip()}, key=len, reverse=True)
    if not words:
        return None, None
    # followed by a silent letter it is part of a loan word ("เออร์โก...")
    pattern = "|".join(re.escape(w) for w in words)
    return re.compile(f"(?:{pattern})(?![ก-ฮ][ิุ]?์)"), dict_trie(set(thai_words()) | set(words))


def _still_in_text(spoken, text, a, b):
    """Whether the letters spoken[a:b] are (mostly) there in the subtitle text too, at the same place."""
    left, word = [c for c in spoken[:a] if not c.isspace()], [c for c in spoken[a:b] if not c.isspace()]
    right = [c for c in spoken[b:] if not c.isspace()]
    shown = [c for c in text if not c.isspace() and c != "|"]
    sm = difflib.SequenceMatcher(None, left + word + right, shown, autojunk=False)
    lo, hi = len(left), len(left) + len(word)
    same = sum(max(0, min(m.a + m.size, hi) - max(m.a, lo)) for m in sm.get_matching_blocks())
    return same * 2 >= len(word)


def find_fillers(words, text, fillers):
    """Filler words among the Whisper words of one phrase: [[index, ...], ...], one list per filler word.

    For Thai, Whisper's "words" are fragments of a few letters, so fillers are looked for in the joined text, and
    only where they stand as words of their own (not the "อ่า" in "อ่าน")."""
    pattern, trie = _filler_tools(tuple(fillers))
    spoken = "".join(w["t"] for w in words)
    if pattern is None or not pattern.search(spoken):
        return []
    edges, pos = {0}, 0
    for tok in word_tokenize(spoken, engine="newmm", keep_whitespace=True, custom_dict=trie):
        pos += len(tok)
        edges.add(pos)
    spans, pos = [], 0  # where each piece's letters lie in the joined text, without the spaces around them
    for w in words:
        t = w["t"]
        spans.append((pos + len(t) - len(t.lstrip()), pos + len(t.rstrip())))
        pos += len(t)
    out = []
    for m in pattern.finditer(spoken):
        a, b = m.span()
        if a not in edges:
            continue
        if m.group() not in _MAYBE_FILLER:  # its last letter may be drawn out ("อืมมม", but not the "ม" of "อืมมาก")
            last, n = spoken[b - 1], len(spoken)
            while b < n and spoken[b] == last and (b not in edges or b + 1 in edges):
                b += 1
        elif _still_in_text(spoken, text, a, b):
            continue
        if b not in edges:
            continue
        hit = [i for i, (s, e) in enumerate(spans) if s < e and s >= a and e <= b]
        if hit:
            out.append(hit)
    return out


# ---------------------------------------------------------------- planning
def plan_clip(clip, by_id, cfg):
    """Cut list of one clip.

    Returns (pieces, spans, total):
      pieces: [{src_s, src_e, zoom, out_s, out_e, pi}] - the source segments in play order;
      spans:  one per phrase - where it sits on the clip timeline, its text, and what the subtitle timing
              needs: "segs" [(src_s, src_e, out_s)], "words" (Whisper words in range) and "src" (source range).
    A phrase normally points at a transcript phrase ("id"); with "s"/"e" it uses that exact source range
    instead (the user moved the cut points), and with no usable id it is a free range typed by the user.
    """
    keywords = [k for k in clip.get("keywords", []) if k]
    pieces, spans = [], []
    t = 0.0
    prev_src_end, prev_id = None, None
    alt = False
    for pi, ph in enumerate(clip["phrases"]):
        p = by_id.get(ph.get("id")) if ph.get("id") is not None else None
        custom = "s" in ph and "e" in ph
        if p is None and not custom:
            continue
        if custom:  # time range edited by the user: use it exactly
            start, end = max(0.0, float(ph["s"])), float(ph["e"])
        else:
            start, end = max(0.0, p["s"] - 0.05), p["e"] + 0.10
            if cfg.get("trim_mouth", True) and start < p.get("on", 0.0) < end:
                start = p["on"]  # the voice starts later than Whisper says: no smack, breath or dead air before it
        words = p["words"] if p else []
        # "contiguous" = the speech simply goes on: the next transcript phrase, or the second half of a row that
        # was split on the timeline. No change of framing and no cut sound there.
        contiguous = p is not None and prev_id is not None and (
            ph["id"] == prev_id + 1
            or (ph["id"] == prev_id and prev_src_end is not None and abs(start - prev_src_end) < 0.06))
        if contiguous and prev_src_end is not None:
            start = max(start, prev_src_end)
        # cut out filler words
        holes, cut_out = [], set()
        for hit in find_fillers(words, ph["text"], cfg["fillers"]):
            hs, he = words[hit[0]]["s"], words[hit[-1]]["e"]
            if he - hs >= 0.12 and hs >= start and he <= end:
                holes.append((hs, he))
                cut_out.update(hit)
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
        mapping = []
        for s, e in segs:
            pieces.append({"src_s": s, "src_e": e, "zoom": zoom, "out_s": t, "out_e": t + (e - s), "pi": pi})
            mapping.append((s, e, t))
            t += e - s
        spans.append({"pi": pi, "out_s": span_s, "out_e": t, "text": ph["text"], "kw": has_kw, "jump": not contiguous,
                      "segs": mapping, "src": (segs[0][0], segs[-1][1]), "media": ph.get("media"),
                      "on": p.get("on") if p else None, "hush": p.get("hush") if p else None,
                      "words": [w for i, w in enumerate(words) if w["e"] > segs[0][0] and w["s"] < segs[-1][1]
                                and i not in cut_out]})
        prev_src_end, prev_id = segs[-1][1], (ph["id"] if p is not None else None)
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


# Thai line-breaking hints
_NO_LINE_START = {"ครับ", "ค่ะ", "คะ", "นะ", "นะคะ", "นะครับ", "จ้า", "จ้ะ", "น่ะ", "เลย", "ว่า", "มาก", "กัน",
                  "ไป", "มา", "ได้", "แล้ว", "อยู่", "ไหม", "มั้ย", "หรอ", "เนอะ", "สุด", "จริง", "ขึ้น", "ลง", "ออก"}
_UNITS = {"บาท", "%", "เปอร์เซ็นต์", "ชิ้น", "วัน", "เดือน", "ปี", "นาที", "วินาที", "ชั่วโมง", "ครั้ง", "คน", "ตัว",
          "อัน", "ขวด", "กล่อง", "ซอง", "แพ็ค", "ml", "มล.", "กรัม", "กก.", "กิโล", "ลิตร", "เซน", "นิ้ว", "เท่า"}
_GOOD_LINE_START = {"และ", "แต่", "หรือ", "ที่", "ซึ่ง", "เพราะ", "ถ้า", "ก็", "จะ", "ด้วย", "เพื่อ", "โดย", "ทำให้", "แล้วก็",
                    "ส่วน", "สำหรับ", "ตอนนี้", "วันนี้", "แถม", "พอ", "เวลา", "ถึง", "จน", "อย่าง", "ใคร", "ใช้"}


_NO_LINE_END = {"ของ", "ที่", "และ", "กับ", "ใน", "จาก", "ให้", "จะ", "แต่", "หรือ", "ซึ่ง", "เพื่อ", "โดย", "การ",
                "ความ", "ด้วย", "แค่", "ราคา", "ได้", "เป็น", "คือ", "มี"}


def _words(text):
    """Merge newmm tokens into words with syllable counts and a flag for a space before them."""
    words, space = [], False
    for tok in word_tokenize(text, engine="newmm", keep_whitespace=True):
        if tok.isspace():
            space = True
            continue
        if words and re.fullmatch(r"[ๆฯ.,!?…)\]\"']+", tok):
            words[-1]["t"] += tok
            continue
        words.append({"t": tok, "syl": _syllables(tok), "space": space})
        space = False
    return words


def smart_split(text, target):
    """Split a sentence into subtitle lines of about `target` syllables at natural Thai boundaries.

    Dynamic programming over break positions: a line costs its squared distance from the target, and a break
    is cheaper at a space or before a conjunction, and expensive before an ending particle or between a
    number and its unit.
    """
    words = _words(text.replace("|", " "))
    n = len(words)
    if n == 0:
        return []
    target = max(1, int(target))

    def brk(i):  # cost of starting a new line at word i (i > 0)
        w, prev = words[i]["t"], words[i - 1]["t"]
        c = 0.0
        if words[i]["space"]:
            c -= 3
        if w in _GOOD_LINE_START:
            c -= 2
        if w in _NO_LINE_START or w.startswith("ๆ"):
            c += 6
        if prev in _NO_LINE_END:
            c += 5
        if w in _UNITS and re.search(r"\d", prev):
            c += 25
        if re.fullmatch(r"[\d,\.]+", w) and prev in {"ราคา", "แค่", "เพียง", "ลด", "เหลือ"}:
            c += 4
        return c

    def line(a, b):  # words[a:b] as one line
        syl = sum(w["syl"] for w in words[a:b])
        c = (syl - target) ** 2 / target
        if syl > target * 1.6:
            c += 30
        if b - a == 1 and syl <= 1 and n > 1:
            c += 4
        return c

    best = [0.0] + [math.inf] * n
    back = [0] * (n + 1)
    for b in range(1, n + 1):
        for a in range(max(0, b - 40), b):
            if best[a] == math.inf:
                continue
            c = best[a] + line(a, b) + (brk(a) if a > 0 else 0)
            if c < best[b]:
                best[b], back[b] = c, a
    cuts, b = [], n
    while b > 0:
        cuts.append((back[b], b))
        b = back[b]
    out = []
    for a, b in reversed(cuts):
        txt = ""
        for k, w in enumerate(words[a:b]):
            txt += (" " if w["space"] and k else "") + w["t"]
        out.append(txt)
    return out


def _chunks(text, max_syl):
    """Subtitle lines for one phrase. '|' in the text marks manual line breaks; otherwise split automatically."""
    if "|" in text:
        return [p.strip() for p in text.split("|") if p.strip()]
    return smart_split(text, max_syl)


ANIMATIONS = ["none", "pop", "bounce", "slide", "fade", "zoom", "type"]
TEXT_STYLES = ["outline", "box", "glow", "shadow"]
KEYWORD_FX = ["none", "color", "color_big", "color_pop"]


def _aa(opacity_pct):
    return f"{int(round(255 * (1 - max(0, min(100, opacity_pct)) / 100))):02X}"


def _with_alpha(ass_color, aa):
    return "&H" + aa + ass_color[4:]


def _anim(kind, x, y):
    return {
        "pop": r"\fscx78\fscy78\t(0,90,\fscx106\fscy106)\t(90,160,\fscx100\fscy100)",
        "bounce": r"\fscx55\fscy55\t(0,120,\fscx118\fscy118)\t(120,210,\fscx94\fscy94)\t(210,290,\fscx100\fscy100)",
        "slide": rf"\move({x},{y + 70},{x},{y},0,200)\fad(160,0)",
        "fade": r"\fad(220,120)",
        "zoom": r"\fscx165\fscy165\t(0,190,\fscx100\fscy100)\fad(120,0)",
    }.get(kind, "")


def _tokens(chunk):
    """Words of a subtitle line with their char offsets; ๆ / punctuation stay glued to the word before."""
    out, pos = [], 0
    for tok in word_tokenize(chunk, engine="newmm", keep_whitespace=True):
        start = chunk.find(tok, pos)
        start = pos if start < 0 else start
        pos = start + len(tok)
        if tok.isspace():
            out.append({"t": " ", "space": True, "a": start, "b": pos, "syl": 0})
        elif out and not out[-1]["space"] and re.fullmatch(r"[ๆฯ.,!?…)\]\"']+", tok):
            out[-1]["t"] += tok
            out[-1]["b"] = pos
        else:
            out.append({"t": tok, "space": False, "a": start, "b": pos, "syl": _syllables(tok)})
    return out


def _kw_ranges(chunk, keywords):
    rng = []
    for k in keywords:
        k = k.strip()
        if len(k) < 2:
            continue
        i = chunk.find(k)
        while i >= 0:
            rng.append((i, i + len(k)))
            i = chunk.find(k, i + 1)
    return rng


def _line(tokens, kw, cfg, c, active=None, first=True, reveal_cs=None):
    """Build the override-tagged text of one subtitle line."""
    size = cfg["caption_size"]
    fx = cfg.get("keyword_fx", "color_pop")
    parts = []
    for i, tk in enumerate(tokens):
        if tk["space"]:
            parts.append(" ")
            continue
        is_kw = fx != "none" and any(tk["a"] < b and tk["b"] > a for a, b in kw)
        tags = ""
        if active == i:
            tags = rf"\c{c['active']}\fs{int(size * 1.12)}"
        elif is_kw:
            tags = rf"\c{c['hl']}"
            if fx == "color_big":
                tags += rf"\fs{int(size * 1.15)}"
            elif fx == "color_pop":
                tags += (rf"\fs{int(size * 0.8)}\t(60,180,\fs{int(size * 1.22)})\t(180,280,\fs{int(size * 1.15)})"
                         if first else rf"\fs{int(size * 1.15)}")
        k = rf"\ko{reveal_cs[i]}" if reveal_cs else ""
        if tags or k:
            parts.append("{" + k + tags + "}" + _esc(tk["t"]) + ("{" + rf"\c{c['fc']}\fs{size}" + "}" if tags else ""))
        else:
            parts.append(_esc(tk["t"]))
    return "".join(parts)


_PROBE_ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 180
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: P,Kanit,40,&H00000000,&H00000000,&H00000000,&H00FFFFFF,-1,0,0,0,100,100,0,0,4,0,40,5,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:05.00,P,,0,0,0,,AutoClip
"""


def _box4():
    """True if this ffmpeg's libass draws BorderStyle=4: one background box behind the whole subtitle event.

    The classic BorderStyle=3 draws a box per text run and per line; in a see-through box the overlaps show as
    dark bands wherever a keyword changes colour or size. Probed once by rendering a tiny frame.
    """
    global _BOX4
    if _BOX4 is None:
        _BOX4 = False
        try:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                with open(os.path.join(tmp, "probe.ass"), "w", encoding="utf-8") as f:
                    f.write(_PROBE_ASS)
                _copy_fonts(tmp)
                cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=320x180:d=1",
                       "-vf", "subtitles=filename=probe.ass:fontsdir=fonts", "-frames:v", "1",
                       "-f", "rawvideo", "-pix_fmt", "gray", "-"]
                r = subprocess.run(cmd, cwd=tmp, capture_output=True, timeout=60)
                px = r.stdout
                # supported: a white box covers ~half of the frame; unsupported: only a thin text shadow
                _BOX4 = r.returncode == 0 and len(px) >= 320 * 180 and sum(1 for b in px if b > 128) > 0.2 * len(px)
        except Exception:
            _BOX4 = False
    return _BOX4


def _border(style, oc, ow, aa, pad=12):
    """Text style -> (BorderStyle, Outline, Shadow, OutlineColour, BackColour, extra override tags)."""
    if style == "box":
        if _box4():  # one clean box per event: Shadow is the padding, BackColour the box colour
            return 4, 0, ow + pad, "&H00000000", _with_alpha(oc, aa), ""
        return 3, ow + pad, 0, _with_alpha(oc, aa), "&H00000000", ""
    if style == "glow":
        return 1, max(ow, 4), 0, oc, "&H00000000", r"\blur7"
    if style == "shadow":
        return 1, 0, 6, oc, _with_alpha(oc, aa), r"\blur2"
    return 1, ow, 3 if ow else 0, oc, "&H80000000", ""


# Labels: prefix -> (ASS style name, alignment, fallback text colour, fallback box colour)
_LABELS = {"hook": ("Hook", 8, "#000000", "#FFE500"), "cta": ("Cta", 2, "#FFFFFF", "#EE2A2A")}


def _label_spec(cfg, prefix, caption_font, margin_v):
    """ASS style line + event settings of the hook / CTA label. Labels take the same options as subtitles."""
    name, align, d_text, d_box = _LABELS[prefix]

    def g(key, default):
        v = cfg.get(f"{prefix}_{key}")
        return default if v is None or v == "" else v

    size = int(g("size", 72))
    colors = {"fc": hex_to_ass(g("text_color", d_text)), "hl": hex_to_ass(g("highlight_color", "#FFE500"))}
    colors["active"] = colors["hl"]
    bs, bw, sh, occ, bcc, extra = _border(g("style", "box"), hex_to_ass(g("box_color", d_box)),
                                          int(g("outline_width", 6)), _aa(g("opacity", 100)),
                                          pad=max(2, size // 4 - 6))  # box padding grows with the font size
    style = (f"Style: {name},{g('font', caption_font)},{size},{colors['fc']},{colors['fc']},{occ},{bcc},"
             f"-1,0,0,0,100,100,0,0,{bs},{bw},{sh},{align},90,90,{margin_v},1")
    return style, {"name": name, "size": size, "colors": colors, "extra": extra, "bs": bs,
                   "fx": g("keyword_fx", "none"), "anim": g("anim", "fade")}


def _label_event(text, keywords, spec, start, end, x, y, fade_out=False):
    """Dialogue line of a label. '|' in the text is a line break; keywords are highlighted like in subtitles."""
    lines = [ln.strip() for ln in text.split("|") if ln.strip()]
    if not lines:
        return None
    toks = [_tokens(ln) for ln in lines]
    lcfg = {"caption_size": spec["size"], "keyword_fx": spec["fx"]}
    anim = spec["anim"]
    if anim == "type":  # typewriter: reveal word by word, then stay
        n = sum(t["syl"] for tk in toks for t in tk) or 1
        reveal = min((end - start) * 0.5, 0.07 * n)
        tags = spec["extra"] + r"\2a&HFF&" + ("" if spec["bs"] == 4 else r"\shad0")
        body = [_line(tk, _kw_ranges(ln, keywords), lcfg, spec["colors"],
                      reveal_cs={i: max(1, int(round(reveal * 100 * w["syl"] / n)))
                                 for i, w in enumerate(tk) if not w["space"]})
                for ln, tk in zip(lines, toks)]
    else:
        tags = spec["extra"] + _anim(anim, x, y)
        body = [_line(tk, _kw_ranges(ln, keywords), lcfg, spec["colors"]) for ln, tk in zip(lines, toks)]
    if fade_out and anim != "none" and r"\fad" not in tags:
        tags += r"\fad(0,200)"
    lead = "{" + tags + "}" if tags else ""
    return f"Dialogue: 2,{_ass_time(start)},{_ass_time(end)},{spec['name']},,0,0,0,,{lead}" + r"\N".join(body)


def build_ass(clip, spans, total, cfg, subtitles=True):
    W, H = cfg["width"], cfg["height"]
    font = cfg["font"]
    size = int(cfg["caption_size"])
    c = {
        "fc": hex_to_ass(cfg.get("font_color"), "&H00FFFFFF"),
        "hl": hex_to_ass(cfg.get("highlight_color"), "&H0000E5FF"),
        "active": hex_to_ass(cfg.get("active_color"), "&H0000E5FF"),
    }
    oc = hex_to_ass(cfg.get("outline_color"), "&H00000000")
    ow = int(cfg.get("outline_width", 7))
    style = cfg.get("text_style", "outline")
    aa = _aa(cfg.get("bg_opacity", 70))
    anim = cfg.get("animation", "pop")
    cap_mv = int(H * cfg.get("caption_pos_pct", 25) / 100)
    # hook (top label) and CTA (end label)
    hook_mv = int(H * cfg.get("hook_pos_pct", 13) / 100)
    cta_mv = int(H * cfg.get("cta_pos_pct", 40) / 100)
    hook_style, hook_spec = _label_spec(cfg, "hook", font, hook_mv)
    cta_style, cta_spec = _label_spec(cfg, "cta", font, cta_mv)
    keywords = [k for k in clip.get("keywords", []) if k]
    bs, bw, sh, occ, bcc, extra = _border(style, oc, ow, aa)

    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{size},{c['fc']},{c['fc']},{occ},{bcc},-1,0,0,0,100,100,0,0,{bs},{bw},{sh},2,70,70,{cap_mv},1
{hook_style}
{cta_style}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    x, y = W // 2, H - cap_mv
    active_on = bool(cfg.get("active_word")) and anim != "type"
    word_timing = cfg.get("caption_timing", "word") == "word"
    if subtitles:
        for sp in spans:
            parts = _chunks(sp["text"], int(cfg.get("caption_syllables", 6)))
            if not parts:
                continue
            toks = [_tokens(p) for p in parts]
            syl = [sum(t["syl"] for t in tk) or 1 for tk in toks]
            dur = sp["out_e"] - sp["out_s"]
            sched = timing.schedule(parts, toks, sp) if word_timing else None
            if sched:  # follow the speech
                starts, tok_starts = sched
            else:      # even timing by syllable count
                starts, acc = [], sp["out_s"]
                for n in syl:
                    starts.append(acc)
                    acc += dur * n / sum(syl)
                tok_starts = None
            for li, (chunk, tk, n) in enumerate(zip(parts, toks, syl)):
                t = starts[li]
                d = (starts[li + 1] if li + 1 < len(parts) else sp["out_e"]) - t
                if d <= 0.02:
                    continue
                kw = _kw_ranges(chunk, keywords)
                lead = extra + _anim(anim, x, y)
                words = [i for i, w in enumerate(tk) if not w["space"]]
                if tok_starts:  # when each word starts, relative to the line
                    rel = [max(0.0, tok_starts[li][i] - t) for i in words]
                else:
                    rel, acc = [], 0.0
                    for i in words:
                        rel.append(acc)
                        acc += d * tk[i]["syl"] / n
                if anim == "type":
                    if tok_starts:  # reveal each word as it is spoken
                        cs = {i: max(1, int(round(((rel[k + 1] if k + 1 < len(rel) else min(d, rel[k] + 0.3)) - rel[k]) * 100)))
                              for k, i in enumerate(words)}
                    else:
                        reveal = min(d * 0.75, 0.09 * n)
                        cs = {i: max(1, int(round(reveal * 100 * tk[i]["syl"] / n))) for i in words}
                    hide = r"\2a&HFF&" + ("" if bs == 4 else r"\shad0")  # with a BorderStyle-4 box, \shad is its padding
                    text = "{" + extra + hide + "}" + _line(tk, kw, cfg, c, reveal_cs=cs)
                    ev.append(f"Dialogue: 1,{_ass_time(t)},{_ass_time(t + d)},Cap,,0,0,0,,{text}")
                elif active_on:
                    for k, i in enumerate(words):
                        ws = t + rel[k]
                        we = t + (rel[k + 1] if k + 1 < len(words) else d)
                        if we - ws < 0.02 and k + 1 < len(words):
                            continue
                        tags = "{" + (lead if k == 0 else extra) + "}"
                        ev.append(f"Dialogue: 1,{_ass_time(ws)},{_ass_time(we)},Cap,,0,0,0,,"
                                  f"{tags}{_line(tk, kw, cfg, c, active=i, first=(k == 0))}")
                else:
                    ev.append(f"Dialogue: 1,{_ass_time(t)},{_ass_time(t + d)},Cap,,0,0,0,,"
                              f"{{{lead}}}{_line(tk, kw, cfg, c)}")
    hook = (clip.get("hook_text") or "").strip()
    if hook and cfg.get("hook_enabled", True):
        hd = min(float(cfg.get("hook_duration", 3)), total)
        ev.append(_label_event(hook, keywords, hook_spec, 0, hd, W // 2, hook_mv, fade_out=True))
    cta = (clip.get("cta_text") or "").strip()
    cd = float(cfg.get("cta_duration", 3))
    if cta and cfg.get("cta_enabled", True) and total > cd + 0.5:
        ev.append(_label_event(cta, keywords, cta_spec, total - cd, total, W // 2, H - cta_mv))
    return head + "\n".join(e for e in ev if e) + "\n"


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


# The money sound. An amount that is spoken ("5,000 บาท", "ห้าร้อยบาท", "ราคา 990") gets it at the very moment it
# is said. A phrase that is about price or promotion without naming an amount gets it at its start, as before.
_NUM_TH = "ศูนย์|หนึ่ง|เอ็ด|สอง|ยี่|สาม|สี่|ห้า|หก|เจ็ด|แปด|เก้า|สิบ|ร้อย|พัน|หมื่น|แสน|ล้าน"
AMOUNT_RE = re.compile(rf"(?P<a>\d[\d,.]*|(?:{_NUM_TH})+)\s*(?:บาท|฿)|฿\s*(?P<b>\d[\d,.]*)|ราคา\s*(?P<c>\d[\d,.]*)")
PRICE_RE = re.compile(r"ราคา|ส่วนลด|ลดราคา|โปรโมชั่น|โปรโมชัน|บาท|฿|%|เปอร์เซ็นต์")
_MONEY_GAP = 1.0  # seconds: two amounts said closer together than this share one sound


def amount_times(sp):
    """When (clip seconds) each amount of money in a phrase is spoken: [(time, the amount as written)].

    sp: a span from plan_clip. The subtitle text is laid over the spoken words letter by letter (as for the
    subtitle timing); where it no longer follows them, the place in the text decides. Whisper lets a word after
    a pause begin where the pause begins: a time that falls into a pause (measured from the sound itself, see
    timeline.pauses) is moved to where the voice sets in again.
    """
    flat = " ".join(part.strip() for part in str(sp.get("text") or "").split("|") if part.strip())
    hits = list(AMOUNT_RE.finditer(flat))
    if not hits:
        return []
    t0, t1 = sp.get("src") or (0.0, 0.0)
    times, ratio = timing.char_times(sp.get("words") or [], flat, t0, t1) if sp.get("words") else ([], 0.0)
    total = sum(1 for ch in flat if timing._keep(ch)) or 1
    out = []
    for m in hits:
        start = next(m.start(g) for g in ("a", "b", "c") if m.group(g) is not None)  # where the number begins
        k = sum(1 for ch in flat[:start] if timing._keep(ch))
        if times and ratio >= 0.4:
            src_t = times[min(k, len(times) - 1)]
            if sp.get("on") and src_t < sp["on"]:      # before the first sound of the phrase
                src_t = sp["on"]
            for a, b in sp.get("hush") or ():
                if a - 0.10 <= src_t < b:              # (0.1 s: no number is spoken in less)
                    src_t = b
                    break
            at = timing.src_to_out(src_t, sp.get("segs") or [], sp["out_e"])
        else:
            at = sp["out_s"] + (sp["out_e"] - sp["out_s"]) * k / total
        out.append((min(max(at, sp["out_s"]), sp["out_e"]), m.group(0)))
    return out


def sfx_events(spans, total, lib, cfg, use_sfx, media_at=()):
    """(path, time, volume) for every sound effect, following the per-event choices in cfg."""
    if not use_sfx or not lib:
        return []
    import random

    from sfx import pick

    rng = random.Random()
    level = cfg.get("sfx_level", 100) / 100.0
    ev = []

    def add(key, group, at, vol):
        path = pick(cfg.get(key), group, lib, rng)
        if path:
            ev.append((path, max(0.0, at), vol * level))

    add("sfx_open", "open", 0.0, 0.6)
    last_money = -9.0
    for sp in spans:
        if sp["pi"] > 0 and sp["jump"]:
            add("sfx_cut", "transition", sp["out_s"] - 0.2, 0.35)
        money = [t for t, _ in amount_times(sp) if t >= 0.3]  # (right at the start the opening sound is enough)
        if money:  # an amount is spoken here: the sound comes with the amount, wherever in the phrase it is
            for t in money:
                if t - last_money >= _MONEY_GAP:
                    add("sfx_price", "money", t, 0.75)
                    last_money = t
        elif sp["kw"] and sp["out_s"] > 0.5:
            if PRICE_RE.search(sp["text"]):
                add("sfx_price", "money", sp["out_s"], 0.75)
            else:
                add("sfx_keyword", "accent", sp["out_s"], 0.7)
        if cfg.get("animation") == "type":
            add("sfx_typing", "accent", sp["out_s"], 0.25)
    for at in media_at:
        if at > 0.3:  # at the very start the opening sound is enough
            add("sfx_media", "transition", at, 0.5)
    cd = float(cfg.get("cta_duration", 3))
    if cfg.get("cta_enabled", True) and total > cd + 0.5:
        add("sfx_cta", "end", total - cd, 0.8)
    return ev


# ---------------------------------------------------------------- inserts (product pictures / B-roll)
def media_intervals(spans, media):
    """[(item, out_s, out_e)]: where each insert shows on the clip timeline.

    `media` maps the number written on a subtitle row to {"path", "kind", "w", "h"}. Neighbouring rows with
    the same number become one stretch, so a picture stays up (and a video keeps playing) across them.
    """
    out = []
    for sp in spans:
        item = (media or {}).get(sp.get("media"))
        if not item or not os.path.isfile(item["path"]):
            continue
        if out and out[-1][0] is item and abs(out[-1][2] - sp["out_s"]) < 0.02:
            out[-1] = (item, out[-1][1], sp["out_e"])
        else:
            out.append((item, sp["out_s"], sp["out_e"]))
    return out


def _media_filters(j, idx, item, s, e, cfg, W, H, fps):
    """Filter chains that turn input `idx` into [m{j}] (timed to start at `s`), plus where to overlay it (x, y)."""
    d = max(e - s, 0.1)
    grow = 0.06 if (item["kind"] == "image" and cfg.get("media_zoom", True)) else 0.0
    push = (f",scale=w='2*trunc(iw*(1+{grow}*t/{d:.3f})/2)':h='2*trunc(ih*(1+{grow}*t/{d:.3f})/2)':eval=frame"
            if grow else "")  # slow push-in: the scaled size changes every frame, the overlay keeps it centred
    src = f"[{idx}:v]fps={fps},format=yuv420p,setsar=1"
    shift = f"setpts=PTS-STARTPTS+{s:.3f}/TB"
    if cfg.get("media_mode") == "card":
        b = max(2, _even(W / 108))  # white frame around the card: 10 px on a 1080-wide clip
        cw = _even(W * min(max(int(cfg.get("media_card_size", 80)), 30), 100) / 100) - 2 * b
        ch = _even(H * 0.46)
        pop = ("scale=w='2*trunc(iw*min(1,0.86+0.14*t/0.16)/2)':h='2*trunc(ih*min(1,0.86+0.14*t/0.16)/2)':eval=frame")
        f_out = max(d - 0.14, 0.0)
        # the size-changing pop comes last: only the overlay has to cope with frames of varying size
        chain = (f"{src},scale={cw}:{ch}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                 f"pad=iw+{2 * b}:ih+{2 * b}:{b}:{b}:color=white,format=yuva420p,"
                 f"fade=t=in:st=0:d=0.14:alpha=1,fade=t=out:st={f_out:.3f}:d=0.14:alpha=1,{pop},{shift}[m{j}]")
        cy = H * min(max(int(cfg.get("media_card_pos", 38)), 5), 95) / 100
        return [chain], "(W-w)/2", f"{cy:.0f}-h/2"
    fit = cfg.get("media_fit", "auto")
    if fit == "auto":  # a picture already close to 9:16 fills the frame; anything else is shown whole
        ar = (item.get("w") or 0) / max(item.get("h") or 1, 1)
        fit = "cover" if 0.45 <= ar <= 0.70 else "contain"
    if fit == "cover":
        chain = f"{src},scale={W}:{H}:force_original_aspect_ratio=increase:force_divisible_by=2{push},{shift}[m{j}]"
        return [chain], "(W-w)/2", "(H-h)/2"
    bw, bh = _even(W / 4), _even(H / 4)  # the blurred backdrop is made small, then enlarged: fast and soft
    return [f"{src},split=2[mb{j}][mf{j}]",
            f"[mb{j}]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},boxblur=10:2,"
            f"scale={W}:{H},eq=brightness=-0.10[mbg{j}]",
            f"[mf{j}]scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2{push}[mfg{j}]",
            f"[mbg{j}][mfg{j}]overlay=x='(W-w)/2':y='(H-h)/2',{shift}[m{j}]"], "0", "0"


def render_clip(src, clip, by_id, out_path, work_dir, cfg, sfx, music=None,
                subtitles=True, use_sfx=True, zoom=True, log=print, media=None):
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

    # inserts go over the cut video and under the subtitles; the voice track is untouched
    idx, cur = n, "vc"
    stretches = media_intervals(spans, media)
    for j, (item, s, e) in enumerate(stretches):
        take = ["-loop", "1", "-framerate", str(fps)] if item["kind"] == "image" else ["-stream_loop", "-1"]
        args += [*take, "-t", f"{e - s + 0.2:.3f}", "-i", os.path.abspath(item["path"])]
        chains, x, y = _media_filters(j, idx, item, s, e, cfg, W, H, fps)
        fl += chains
        fl.append(f"[{cur}][m{j}]overlay=x='{x}':y='{y}':enable='between(t,{s:.3f},{e:.3f})':eof_action=pass[vm{j}]")
        cur = f"vm{j}"
        idx += 1
    fl.append(f"[{cur}]subtitles=filename=subs.ass:fontsdir=fonts[vout]")

    mix = ["[voice]"]
    events = sfx_events(spans, total, sfx, cfg, use_sfx, [s for _, s, _ in stretches])
    if music:
        fl.append("[ac]asplit=2[voice][sc]")
    else:
        fl.append("[ac]anull[voice]")
    for path, at, vol in events:
        args += ["-i", os.path.abspath(path)]
        ms = int(at * 1000)
        fl.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,"
                  f"volume={vol:.3f},adelay={ms}|{ms}[s{idx}]")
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
           "-map", "[vout]", "-map", "[aout]", *_encoder(), "-r", str(fps), "-g", str(int(fps) * 2),
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", os.path.abspath(out_path)]
    r = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("ffmpeg error:\n" + r.stderr[-2000:])
    return total


def render_long(src, clips, by_id, out_path, work_dir, cfg, sfx, music=None, subtitles=True, use_sfx=True,
                zoom=True, log=print, media=None, progress=None):
    """Several clips as ONE long video, in the order given.

    Every clip is rendered as a part of its own - so its hook label opens it and tells which product comes now -
    and the parts are joined. The CTA label and its sound come once, at the very end; music, if any, runs through
    the whole video (lowered while somebody speaks). progress(i, n) is called before part i and once with (n, n)
    when the joining starts. Returns the length in seconds.
    """
    progress = progress or (lambda i, n: None)
    shutil.rmtree(work_dir, ignore_errors=True)
    os.makedirs(work_dir, exist_ok=True)
    n = len(clips)
    parts, total = [], 0.0
    try:
        for i, clip in enumerate(clips):
            progress(i, n)
            part_cfg = cfg if i == n - 1 else {**cfg, "cta_enabled": False}
            part = os.path.join(work_dir, f"part{i:02d}.mp4")
            total += render_clip(src, clip, by_id, part, os.path.join(work_dir, f"p{i:02d}"), part_cfg, sfx, None,
                                 subtitles, use_sfx, zoom, log, media)
            parts.append(part)
        progress(n, n)
        fps = cfg["fps"]
        args = []
        for part in parts:
            args += ["-i", os.path.abspath(part)]
        fl = ["".join(f"[{i}:v][{i}:a]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vout][ac]"]
        if music:
            args += ["-stream_loop", "-1", "-i", os.path.abspath(music)]
            fl += ["[ac]asplit=2[voice][sc]",
                   f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,volume={cfg['music_volume']},"
                   f"atrim=0:{total:.3f}[mus]",
                   "[mus][sc]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[mduck]",
                   "[voice][mduck]amix=inputs=2:normalize=0:duration=first,"
                   f"loudnorm=I={cfg['loudness_lufs']}:TP=-1.5:LRA=11,aresample=48000[aout]"]
        else:
            fl.append("[ac]aresample=48000[aout]")
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args, "-filter_complex", ";".join(fl),
               "-map", "[vout]", "-map", "[aout]", *_encoder(), "-r", str(fps), "-g", str(int(fps) * 2),
               "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", os.path.abspath(out_path)]
        r = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise RuntimeError("ffmpeg error:\n" + r.stderr[-2000:])
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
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


def preview_clip(src, at, sample_clip, cfg, out_mp4, work_dir, seconds=5.0, media_item=None):
    """Short looping MP4 that shows the current subtitle style and animation (and, if given, an insert)."""
    os.makedirs(work_dir, exist_ok=True)
    bg = _preview_bg(src, at, cfg, work_dir)
    spans = [{"pi": 0, "out_s": 0.0, "out_e": seconds, "text": sample_clip["text"], "kw": False, "jump": False}]
    clip = {"keywords": sample_clip.get("keywords", []), "hook_text": sample_clip.get("hook_text", ""),
            "cta_text": sample_clip.get("cta_text", "")}
    pcfg = {**cfg, "hook_duration": min(float(cfg.get("hook_duration", 3)), 2.6), "cta_duration": 2.0}
    ass = build_ass(clip, spans, seconds, pcfg)
    with open(os.path.join(work_dir, "preview.ass"), "w", encoding="utf-8") as f:
        f.write(ass)
    _copy_fonts(work_dir)
    subs = "subtitles=filename=preview.ass:fontsdir=fonts:original_size=1080x1920"
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-loop", "1", "-framerate", "30", "-t", f"{seconds}",
           "-i", bg]
    if media_item and os.path.isfile(media_item["path"]):
        s, e = 0.6, seconds - 0.8  # the insert comes and goes, so its entrance is visible on every loop
        take = ["-loop", "1", "-framerate", "30"] if media_item["kind"] == "image" else ["-stream_loop", "-1"]
        cmd += [*take, "-t", f"{e - s + 0.2:.3f}", "-i", os.path.abspath(media_item["path"])]
        chains, x, y = _media_filters(0, 1, media_item, s, e, cfg, 540, 960, 30)
        graph = ";".join(["[0:v]scale=540:960[pb]", *chains,
                          f"[pb][m0]overlay=x='{x}':y='{y}':enable='between(t,{s:.3f},{e:.3f})':eof_action=pass,"
                          f"{subs}[pv]"])
        cmd += ["-filter_complex", graph, "-map", "[pv]"]
    else:
        cmd += ["-vf", "scale=540:960," + subs]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-pix_fmt", "yuv420p", "-an",
            os.path.abspath(out_mp4)]
    r = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-1000:])
    return out_mp4
