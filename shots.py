"""Product pictures and post texts.

For every product of a video: the frame that shows it best (Claude looks at a few frames of the product's part
of the video; without an answer the sharpest one is taken), with the name and the price written on it in the look
of the hook and CTA labels - and the text to post with it. Files live in outputs/<work>/products/.
"""
import os
import shutil
import subprocess
import unicodedata

import project
from render import _copy_fonts, _label_event, _label_spec, _tokens

DIR = "products"
ALL_TXT = "all_products.txt"
N_FRAMES = 6        # frames of each product shown to Claude
ASK_BATCH = 6       # products per request (N_FRAMES pictures each)


# ---------------------------------------------------------------- files
def folder(proj):
    return os.path.join(proj["dir"], DIR)


def picture(proj, p):
    """The finished picture of a product (whether or not it exists yet)."""
    return os.path.join(folder(proj), f"product{int(p['pid']):02d}.jpg")


def _raw(proj, p):
    return os.path.join(folder(proj), "_raw", f"product{int(p['pid']):02d}.jpg")


def text_file(proj, p):
    return picture(proj, p)[:-4] + ".txt"


def has_picture(proj, p):
    return bool(p.get("shot")) and os.path.isfile(picture(proj, p))


def remove_files(proj, p):
    for path in (picture(proj, p), _raw(proj, p), text_file(proj, p)):
        try:
            os.remove(path)
        except OSError:
            pass


# ---------------------------------------------------------------- frames
def grab(src, t, out, w, h):
    """One frame of the video at `t` seconds, framed like the clips (scaled and centre-cropped to w x h)."""
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, float(t)):.2f}",
           "-i", os.path.abspath(src), "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
           "-frames:v", "1", "-q:v", "2", os.path.abspath(out)]
    return subprocess.run(cmd, capture_output=True).returncode == 0 and os.path.isfile(out)


def frame_times(s, e, n=N_FRAMES):
    """Moments to look at inside [s, e]: spread evenly, away from the very edges."""
    d = max(0.0, float(e) - float(s))
    n = max(1, min(n, int(d / 0.7) or 1))
    return [round(s + d * (k + 0.5) / n, 2) for k in range(n)]


def sharpness(path):
    """How crisp a picture is (higher = sharper); frames blurred by movement score low."""
    from PIL import Image, ImageFilter, ImageStat

    try:
        with Image.open(path) as im:
            g = im.convert("L")
            g.thumbnail((320, 320))
            return float(ImageStat.Stat(g.filter(ImageFilter.FIND_EDGES)).var[0])
    except Exception:
        return 0.0


def span(proj, p):
    """(start, end) seconds of the product's part of the video, or None when it is not known."""
    ids = project.by_id(proj)
    a, b = ids.get(p.get("first_id")), ids.get(p.get("last_id"))
    return (a["s"], b["e"]) if a and b and b["e"] > a["s"] else None


def _candidates(proj, p, cfg, work):
    """Small frames of one product's part of the video: [(seconds, path, sharpness)]."""
    rng = span(proj, p)
    if not rng:
        return []
    w = 384
    h = int(round(w * int(cfg["height"]) / int(cfg["width"]) / 2)) * 2
    out = []
    for k, t in enumerate(frame_times(*rng)):
        path = os.path.join(work, f"c{int(p['pid']):02d}_{k}.jpg")
        if grab(proj["src"], t, path, w, h):
            out.append((t, path, sharpness(path)))
    return out


def choose(proj, cfg, todo, log=print, progress=None, ask=None):
    """Pick and draw the picture of each product in `todo` (products of this project).

    ask(groups) -> {pid: (index of the best frame, product really visible)} is Claude looking at the frames
    (highlight.pick_shots); for a product without an answer the sharpest frame is used.
    Returns how many pictures were made.
    """
    progress = progress or (lambda frac, desc="": None)
    if not todo:
        return 0
    work = os.path.join(folder(proj), "_work")
    os.makedirs(work, exist_ok=True)
    try:
        cands = {}
        for i, p in enumerate(todo):
            progress(0.5 * i / len(todo), f"ดูภาพในวิดีโอของสินค้า {i + 1}/{len(todo)}")
            cands[p["pid"]] = _candidates(proj, p, cfg, work)
        picks = {}
        groups = []
        for p in todo:
            if len(cands[p["pid"]]) > 1:
                frames = []
                for _, path, _ in cands[p["pid"]]:
                    with open(path, "rb") as f:
                        frames.append(f.read())
                groups.append({"n": p["pid"], "name": p.get("name", ""), "frames": frames})
        if ask and groups:
            for i in range(0, len(groups), ASK_BATCH):
                progress(0.5 + 0.2 * i / len(groups), "Claude กำลังเลือกภาพที่เห็นสินค้าชัดที่สุด…")
                try:
                    picks.update(ask(groups[i:i + ASK_BATCH]))
                except Exception as e:
                    log(f"Claude เลือกรูปไม่สำเร็จ ({str(e)[:160]}) จึงใช้ภาพที่คมที่สุดแทน")
        done = 0
        for i, p in enumerate(todo):
            cs = cands[p["pid"]]
            if not cs:
                log(f"ยังทำรูปของ “{p.get('name', '')}” ไม่ได้ เพราะไม่รู้ว่าอยู่ช่วงไหนของวิดีโอ")
                continue
            if p["pid"] in picks and 0 <= picks[p["pid"]][0] < len(cs):
                k, visible = picks[p["pid"]]
                by = "claude"
            else:
                k, visible, by = max(range(len(cs)), key=lambda j: cs[j][2]), True, "sharp"
            p["shot"] = {"t": cs[k][0], "by": by, "visible": bool(visible)}
            progress(0.7 + 0.3 * i / len(todo), f"ทำรูปสินค้า {i + 1}/{len(todo)}")
            if draw(proj, p, cfg, fresh=True):
                done += 1
            else:
                p.pop("shot", None)
        return done
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- name and price on the picture
def _width(text, size):
    """Rough width of a line in pixels (marks above and below the Thai consonants take no room)."""
    n = 0.0
    for ch in text:
        if unicodedata.category(ch).startswith("M"):
            continue
        n += 0.3 if ch == " " else 0.62
    return n * size


def wrap(text, size, max_w):
    """Break a name or a price into lines that fit `max_w` pixels; words stay whole. Lines joined by ' | '."""
    lines, cur = [], ""
    for tk in _tokens(" ".join(str(text or "").replace("|", " ").split())):
        piece = tk["t"]
        if cur.strip() and _width((cur + piece).strip(), size) > max_w:
            lines.append(cur.strip())
            cur = "" if tk["space"] else piece
        else:
            cur += piece
    if cur.strip():
        lines.append(cur.strip())
    return " | ".join(lines)


def _ass(p, cfg, W, H):
    font = cfg["font"]
    top, bottom = int(H * 0.05), int(H * 0.06)
    name_size = int(cfg.get("hook_size") or 74)
    price_size = int(int(cfg.get("cta_size") or 70) * 1.5)
    name_style, name_spec = _label_spec({**cfg, "hook_anim": "none", "hook_keyword_fx": "none"}, "hook", font, top)
    price_style, price_spec = _label_spec({**cfg, "cta_anim": "none", "cta_keyword_fx": "none",
                                           "cta_size": price_size}, "cta", font, bottom)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{name_style}
{price_style}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = [_label_event(wrap(p.get("name", ""), name_size, W - 180 - name_size), [], name_spec, 0, 10, W // 2, top)]
    if (p.get("price") or "").strip():
        ev.append(_label_event(wrap(p["price"], price_size, W - 180 - price_size), [], price_spec, 0, 10,
                               W // 2, H - bottom))
    return head + "\n".join(e for e in ev if e) + "\n"


def draw(proj, p, cfg, fresh=False):
    """Make the product's picture: its frame of the video with the name on top and the price at the bottom.
    fresh=True takes the frame from the video again (needed after the moment changed). Returns the path or None."""
    shot = p.get("shot")
    if not shot:
        return None
    W, H = int(cfg["width"]), int(cfg["height"])
    base, out = _raw(proj, p), picture(proj, p)
    if fresh or not os.path.isfile(base):
        src = proj.get("src") or ""
        if not os.path.isfile(src) or not grab(src, shot["t"], base, W, H):
            return None
    work = os.path.join(folder(proj), "_draw")
    os.makedirs(work, exist_ok=True)
    try:
        with open(os.path.join(work, "p.ass"), "w", encoding="utf-8") as f:
            f.write(_ass(p, cfg, W, H))
        _copy_fonts(work)
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", os.path.abspath(base),
               "-vf", "subtitles=filename=p.ass:fontsdir=fonts", "-frames:v", "1", "-q:v", "2", os.path.abspath(out)]
        ok = subprocess.run(cmd, cwd=work, capture_output=True).returncode == 0
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return out if ok and os.path.isfile(out) else None


# ---------------------------------------------------------------- post texts
def _tags(p):
    return " ".join(h if h.startswith("#") else "#" + h for h in (str(x).strip() for x in p.get("hashtags") or []) if h)


def post_text(p):
    """What to post with one product's picture: the user's own version if they edited it, else Claude's text
    (or, when there is none, the name, price and selling point) followed by the hashtags."""
    if (p.get("post_text") or "").strip():
        return p["post_text"].strip()
    body = (p.get("post") or "").strip()
    if not body:
        body = "\n".join(x for x in (p.get("name", ""), f"ราคา {p['price']}" if p.get("price") else "",
                                     p.get("note", "")) if x)
    return "\n\n".join(x for x in (body, _tags(p)) if x)


def all_post(proj):
    """One post that lists every product of the video with its price."""
    ps = proj.get("products") or []
    if not ps:
        return ""
    lines = [f"🛍️ รวม {len(ps)} รายการ", ""] if len(ps) > 1 else []
    for n, p in enumerate(ps, 1):
        lines.append((f"{n}. " if len(ps) > 1 else "") + p.get("name", "") + (f" — {p['price']}" if p.get("price") else ""))
        if p.get("note"):
            lines.append(("   " if len(ps) > 1 else "") + p["note"])
    tags = []
    for p in ps:
        for h in _tags(p).split():
            if h not in tags:
                tags.append(h)
    if tags:
        lines += ["", " ".join(tags[:8])]
    return "\n".join(lines)


def replace_in_posts(p, old, new):
    """A name or price that changed is changed in the product's post texts too."""
    if old and new and old != new:
        for key in ("post", "post_text"):
            if p.get(key):
                p[key] = p[key].replace(old, new)


def write_texts(proj):
    """Save the post texts next to the pictures (productNN.txt, and all_products.txt for the list of all)."""
    ps = proj.get("products") or []
    if not ps:
        return
    os.makedirs(folder(proj), exist_ok=True)
    for p in ps:
        if p.get("pid"):
            with open(text_file(proj, p), "w", encoding="utf-8") as f:
                f.write(post_text(p) + "\n")
    with open(os.path.join(folder(proj), ALL_TXT), "w", encoding="utf-8") as f:
        f.write(all_post(proj) + "\n")


def files(proj):
    """Everything to download: the pictures with their texts, and the list of all products."""
    out = []
    for p in proj.get("products") or []:
        if p.get("pid") and has_picture(proj, p):
            out.append(picture(proj, p))
            if os.path.isfile(text_file(proj, p)):
                out.append(text_file(proj, p))
    path = os.path.join(folder(proj), ALL_TXT)
    if out and os.path.isfile(path):
        out.append(path)
    return out
