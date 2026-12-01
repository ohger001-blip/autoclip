"""A project = one analyzed review: transcript, clips (with the user's edits), rendered files, posting log.

Saved as outputs/<name>/project.json so work survives closing the app, and can be reopened later.
"""
import copy
import json
import os
import re
import shutil
import time

from config import APP_DIR

OUT_ROOT = os.path.join(APP_DIR, "outputs")
FILE = "project.json"
HEADERS = ["คลิป", "ชนิด", "เวลาในคลิปต้นฉบับ", "ข้อความ (แก้ได้)", "ภาพ"]
COL_TIME, COL_TEXT, COL_MEDIA = 2, 3, 4


def mmss(x):
    return f"{int(x // 60)}:{x % 60:04.1f}"


def safe_name(name):
    return re.sub(r"[^\w\-]+", "_", name)[:40].strip("_") or "video"


_TIME_RE = re.compile(r"^\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*[–\-~]\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*$")


def parse_range(txt):
    """'1:45.0–1:49.5' or '105-109.5' -> (105.0, 109.5); None if it doesn't parse."""
    m = _TIME_RE.match(str(txt or ""))
    if not m:
        return None
    a = int(m.group(1) or 0) * 60 + float(m.group(2))
    b = int(m.group(3) or 0) * 60 + float(m.group(4))
    return a, b


# ---------------------------------------------------------------- storage
def _adopt_source(src, folder):
    """Keep the source video with the project: hard link when possible (instant, no extra disk), else copy."""
    dst = os.path.join(folder, "source" + (os.path.splitext(src)[1].lower() or ".mp4"))
    if os.path.abspath(src) == os.path.abspath(dst):
        return dst
    try:
        if os.path.exists(dst):
            os.remove(dst)
        os.link(src, dst)
        return dst
    except OSError:
        pass
    try:
        shutil.copy2(src, dst)
        return dst
    except OSError:
        return src  # e.g. disk full: keep using the uploaded file where it is


def new_project(src, context, phrases, clips, product=""):
    stem = os.path.splitext(os.path.basename(src))[0]
    name = f"{safe_name(stem)}_{time.strftime('%Y%m%d-%H%M%S')}"
    folder = os.path.join(OUT_ROOT, name)
    os.makedirs(folder, exist_ok=True)
    proj = {"v": 1, "name": name, "dir": folder, "src_name": os.path.basename(src), "context": context or "",
            "product": product or "", "created": time.time(), "phrases": phrases, "clips": [], "next_uid": 1,
            "media": [], "posts": {}}
    proj["src"] = _adopt_source(src, folder)
    for c in clips:
        add_clip(proj, c)
    save(proj)
    return proj


def add_clip(proj, clip, after=None):
    clip = copy.deepcopy(clip)
    clip["uid"] = proj["next_uid"]
    proj["next_uid"] += 1
    clip.pop("rendered", None)
    if after is None:
        proj["clips"].append(clip)
    else:
        proj["clips"].insert(after + 1, clip)
    return clip


def save(proj):
    data = {k: v for k, v in proj.items() if k not in ("dir", "rows")}
    src = proj.get("src") or ""
    if src and os.path.dirname(os.path.abspath(src)) == os.path.abspath(proj["dir"]):
        data["src"] = os.path.basename(src)  # relative, so the outputs folder can be moved
    data["updated"] = time.time()
    path = os.path.join(proj["dir"], FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def load(folder):
    with open(os.path.join(folder, FILE), encoding="utf-8") as f:
        proj = json.load(f)
    proj["dir"] = folder
    src = proj.get("src") or ""
    if src and not os.path.isabs(src):
        proj["src"] = os.path.join(folder, src)
    proj.setdefault("media", [])
    proj.setdefault("posts", {})
    proj.setdefault("next_uid", max([c.get("uid", 0) for c in proj.get("clips", [])] + [0]) + 1)
    return proj


def list_projects(limit=60):
    """[(label, folder)] newest first."""
    out = []
    if not os.path.isdir(OUT_ROOT):
        return out
    for name in os.listdir(OUT_ROOT):
        path = os.path.join(OUT_ROOT, name, FILE)
        if os.path.isfile(path):
            out.append((os.path.getmtime(path), name))
    out.sort(reverse=True)
    res = []
    for mt, name in out[:limit]:
        folder = os.path.join(OUT_ROOT, name)
        try:
            with open(os.path.join(folder, FILE), encoding="utf-8") as f:
                d = json.load(f)
            n, done = len(d.get("clips", [])), sum(1 for c in d.get("clips", []) if c.get("rendered"))
            title = d.get("src_name") or name
        except Exception:
            continue
        when = time.strftime("%d/%m %H:%M", time.localtime(mt))
        res.append((f"{title} · {n} คลิป (เรนเดอร์แล้ว {done}) · แก้ล่าสุด {when}", folder))
    return res


def delete_project(folder):
    folder = os.path.abspath(folder)
    if os.path.dirname(folder) != os.path.abspath(OUT_ROOT) or not os.path.isfile(os.path.join(folder, FILE)):
        raise ValueError("ไม่ใช่โฟลเดอร์งานของ AutoClip")
    shutil.rmtree(folder)


# ---------------------------------------------------------------- clips <-> table
def by_id(proj):
    return {p["id"]: p for p in proj["phrases"]}


def phrase_range(ph, phrases_by_id):
    """Source time range of a clip phrase: the user's override if any, else the transcript phrase."""
    if "s" in ph and "e" in ph:
        return float(ph["s"]), float(ph["e"])
    p = phrases_by_id.get(ph.get("id"))
    return (p["s"], p["e"]) if p else (0.0, 0.0)


def clip_label(clip):
    return f"{clip.get('uid', '?')}. {clip.get('title', '')}"


def table(proj):
    """Flatten clips into editable rows; `rows[i]` = (clip index, kind, phrase index) of table row i."""
    ids = by_id(proj)
    data, rows = [], []
    for ci, c in enumerate(proj["clips"]):
        label = clip_label(c)
        data.append([label, "ฮุก (ป้ายบน)", "", c.get("hook_text", ""), ""])
        rows.append((ci, "hook", None))
        data.append([label, "คีย์เวิร์ด (คั่นด้วย ,)", "", ", ".join(c.get("keywords", [])), ""])
        rows.append((ci, "keywords", None))
        for pi, ph in enumerate(c["phrases"]):
            s, e = phrase_range(ph, ids)
            data.append([label, f"ซับ {pi + 1}", f"{mmss(s)}–{mmss(e)}", ph.get("text", ""),
                         str(ph["media"]) if ph.get("media") else ""])
            rows.append((ci, "sub", pi))
        data.append([label, "CTA (ป้ายท้าย)", "", c.get("cta_text", ""), ""])
        rows.append((ci, "cta", None))
    return data, rows


def clips_from_table(proj, rows, df, strict=True):
    """Clips with the table's edits applied (a copy; the project is not changed).

    strict=True raises ValueError for an invalid time cell; strict=False keeps the previous time instead.
    """
    clips = copy.deepcopy(proj["clips"])
    if df is None or rows is None:
        return clips
    ncol = df.shape[1]
    texts = ["" if x is None else str(x) for x in df.iloc[:, COL_TEXT].tolist()]
    times = ["" if x is None else str(x) for x in df.iloc[:, COL_TIME].tolist()]
    media = ["" if x is None else str(x) for x in df.iloc[:, COL_MEDIA].tolist()] if ncol > COL_MEDIA else None
    if len(texts) != len(rows):
        if strict:
            raise ValueError("ตารางไม่ตรงกับงานที่เปิดอยู่ (อย่าเพิ่มหรือลบแถวในตารางโดยตรง ใช้ปุ่มด้านบนแทน)")
        return clips
    ids = by_id(proj)
    n_media = len(proj.get("media", []))
    for row, ((ci, kind, pi), text) in enumerate(zip(rows, texts), 1):
        if ci >= len(clips):
            continue
        text = text.strip()
        c = clips[ci]
        if kind == "hook":
            c["hook_text"] = text
        elif kind == "cta":
            c["cta_text"] = text
        elif kind == "keywords":
            c["keywords"] = [k.strip() for k in text.split(",") if k.strip()]
        elif kind == "sub" and pi < len(c["phrases"]):
            ph = c["phrases"][pi]
            ph["text"] = text
            cur = phrase_range(ph, ids)
            tm = times[row - 1].strip()
            if tm != f"{mmss(cur[0])}–{mmss(cur[1])}":
                rng = parse_range(tm)
                if not rng or rng[1] - rng[0] < 0.2 or rng[1] - rng[0] > 60:
                    if strict:
                        raise ValueError(f"แถว {row}: เวลา '{tm}' ไม่ถูกต้อง ใช้รูปแบบ นาที:วินาที–นาที:วินาที "
                                         f"เช่น 1:45.0–1:49.5 (ยาว 0.2–60 วินาที)")
                else:
                    ph["s"], ph["e"] = rng
            if media is not None:
                m = re.sub(r"[^\d]", "", media[row - 1])
                if m and 1 <= int(m) <= n_media:
                    ph["media"] = int(m)
                elif m and strict:
                    raise ValueError(f"แถว {row}: ไม่มีภาพหมายเลข {m} (ตอนนี้มี {n_media} ภาพ)")
                else:
                    ph.pop("media", None)
    return clips


def commit(proj, rows, df, strict=False):
    """Write the table's edits into the project (in memory)."""
    proj["clips"] = clips_from_table(proj, rows, df, strict)
    return proj


# ---------------------------------------------------------------- editing operations
def _row_of(proj, ci, kind, pi=None):
    for i, r in enumerate(table(proj)[1]):
        if r == (ci, kind, pi):
            return i
    return 0


def move_phrase(proj, ci, pi, delta):
    ph = proj["clips"][ci]["phrases"]
    j = pi + delta
    if not 0 <= j < len(ph):
        return _row_of(proj, ci, "sub", pi)
    ph[pi], ph[j] = ph[j], ph[pi]
    proj["clips"][ci].pop("rendered", None)
    return _row_of(proj, ci, "sub", j)


def delete_phrase(proj, ci, pi):
    ph = proj["clips"][ci]["phrases"]
    if len(ph) <= 1:
        raise ValueError("คลิปต้องมีอย่างน้อย 1 ท่อน (ถ้าไม่เอาคลิปนี้ ให้กดลบคลิป)")
    ph.pop(pi)
    return _row_of(proj, ci, "sub", min(pi, len(ph) - 1))


def insert_phrase(proj, ci, after_pi, phrase_id, syllables=6):
    """Insert a transcript phrase into a clip after phrase index `after_pi` (-1 = at the start)."""
    p = by_id(proj).get(phrase_id)
    if p is None:
        raise ValueError("ไม่พบท่อนนี้ในบทพูด")
    from render import smart_split  # line breaks like the rest of the subtitles

    text = " | ".join(smart_split(p["text"], syllables)) or p["text"]
    proj["clips"][ci]["phrases"].insert(after_pi + 1, {"id": phrase_id, "text": text})
    return _row_of(proj, ci, "sub", after_pi + 1)


def duplicate_clip(proj, ci, title_suffix=" (สำเนา)"):
    c = copy.deepcopy(proj["clips"][ci])
    c["title"] = (c.get("title") or "") + title_suffix
    new = add_clip(proj, c, after=ci)
    return proj["clips"].index(new)


def delete_clip(proj, ci):
    if len(proj["clips"]) <= 1:
        raise ValueError("ต้องเหลืออย่างน้อย 1 คลิป")
    proj["clips"].pop(ci)


def clip_file(proj, clip):
    """Absolute path of a clip's rendered MP4 (whether or not it exists yet)."""
    return os.path.join(proj["dir"], f"clip{int(clip['uid']):02d}.mp4")


def rendered(proj):
    """[(clip, path)] for clips whose rendered file exists."""
    out = []
    for c in proj["clips"]:
        path = clip_file(proj, c)
        if c.get("rendered") and os.path.isfile(path):
            out.append((c, path))
    return out


def post_text(clip, link=""):
    """Caption + hashtags (+ affiliate link) as posted."""
    tags = " ".join(h if h.startswith("#") else "#" + h for h in clip.get("hashtags", []) if h)
    parts = [clip.get("caption", "").strip()]
    if link:
        parts.append(link.strip())
    if tags:
        parts.append(tags)
    return "\n\n".join(p for p in parts if p)
