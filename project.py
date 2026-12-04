"""A project = one analyzed review: transcript, clips (with the user's edits), rendered files, posting log.

Saved as outputs/<name>/project.json so work survives closing the app, and can be reopened later.
"""
import copy
import json
import os
import re
import shutil
import subprocess
import time
import unicodedata

from config import APP_DIR, MODE_NAMES, mode_of

OUT_ROOT = os.path.join(APP_DIR, "outputs")
FILE = "project.json"
HEADERS = ["คลิป", "ชนิด", "เวลาในคลิปต้นฉบับ", "ข้อความ (แก้ได้)", "ภาพ"]
COL_TIME, COL_TEXT, COL_MEDIA = 2, 3, 4
MEDIA_DIR = "media"
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".heic", ".heif")
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi")
MAX_SIDE = 2160  # stored pictures are shrunk to this; plenty for a 1080x1920 frame with zoom


def mmss(x):
    return f"{int(x // 60)}:{x % 60:04.1f}"


def safe_name(name):
    """File-system friendly version of a name: letters, digits, '-' and '_' stay - and so do combining marks,
    without which Thai words fall apart (the vowels and tone marks above and below the consonants)."""
    kept = "".join(ch if (ch.isalnum() or ch in "-_" or unicodedata.category(ch).startswith("M")) else "_"
                   for ch in unicodedata.normalize("NFC", str(name)))
    return re.sub(r"_+", "_", kept)[:40].strip("_") or "video"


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


def new_project(src, context, phrases, clips, product="", products=None, mode="sell"):
    """A new work of the video `src`, saved. `mode`: the cutting style its analysis was asked for (config.mode_of
    reads it back; a work that was cut to sell says nothing, like every work from before v1.28)."""
    stem = os.path.splitext(os.path.basename(src))[0]
    name = f"{safe_name(stem)}_{time.strftime('%Y%m%d-%H%M%S')}"
    folder = os.path.join(OUT_ROOT, name)
    os.makedirs(folder, exist_ok=True)
    proj = {"v": 2, "name": name, "dir": folder, "src_name": os.path.basename(src), "context": context or "",
            "product": product or "", "created": time.time(), "phrases": phrases, "clips": [], "next_uid": 1,
            "media": [], "posts": {}, "products": products or []}
    if mode_of(mode) != "sell":
        proj["mode"] = mode_of(mode)
    proj["src"] = _adopt_source(src, folder)
    for c in clips:
        add_clip(proj, c)
    ensure_pids(proj)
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
    # "xl": the Excel list chosen on screen for this sitting - not part of the work
    data = {k: v for k, v in proj.items() if k not in ("dir", "rows", "undo", "only", "xl")}
    src = proj.get("src") or ""
    if src and os.path.dirname(os.path.abspath(src)) == os.path.abspath(proj["dir"]):
        data["src"] = os.path.basename(src)  # relative, so the outputs folder can be moved
    data["updated"] = time.time()
    path = os.path.join(proj["dir"], FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    for _ in range(8):  # swapped in whole, so the work on disk is never half a file
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: a virus scanner or the search index is looking at the file this instant
            time.sleep(0.05)
    shutil.copyfile(tmp, path)
    os.remove(tmp)


def load(folder):
    with open(os.path.join(folder, FILE), encoding="utf-8") as f:
        proj = json.load(f)
    proj["dir"] = folder
    src = proj.get("src") or ""
    if src and not os.path.isabs(src):
        proj["src"] = os.path.join(folder, src)
    proj.setdefault("media", [])
    proj.setdefault("posts", {})
    proj.setdefault("products", [])
    ensure_pids(proj)
    if proj.get("v", 1) < 2:  # saved before v1.22: a keyword like "5,000 บาท" may have been cut at its comma
        for c in proj.get("clips", []):
            if c.get("keywords"):
                c["keywords"] = mend_keywords(c["keywords"])
        proj["v"] = 2
    proj.setdefault("next_uid", max([c.get("uid", 0) for c in proj.get("clips", [])] + [0]) + 1)
    return proj


def list_projects(limit=60):
    """[(label, folder)] newest first. A work that was cut as a vlog or a story says so in its label."""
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
            kind = "" if mode_of(d) == "sell" else MODE_NAMES[mode_of(d)] + " · "
        except Exception:
            continue
        when = time.strftime("%d/%m %H:%M", time.localtime(mt))
        res.append((f"{title} · {kind}{n} คลิป (เรนเดอร์แล้ว {done}) · แก้ล่าสุด {when}", folder))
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


def ensure_pids(proj):
    """The products of the work, each with a number of its own (pid). The number stays when other products are
    taken off the list, so pictures and texts are named by it."""
    ps = proj.get("products") or []
    nxt = max([int(p.get("pid") or 0) for p in ps] + [0]) + 1
    for p in ps:
        if not p.get("pid"):
            p["pid"] = nxt
            nxt += 1
    return ps


def only_index(proj):
    """Index of the clip the table is narrowed to (proj["only"] holds its uid); None when every clip shows."""
    uid = proj.get("only")
    if uid:
        for i, c in enumerate(proj["clips"]):
            if c.get("uid") == uid:
                return i
        proj.pop("only", None)  # that clip is gone
    return None


def _same_name(a, b):
    a, b = ("".join(str(x or "").lower().split()) for x in (a, b))
    return bool(a) and a == b


def talk_of(product, phrases):
    """The transcript phrases in which a product is talked about - from the first one about it to the last - in the
    order they were spoken. Empty when the product has no place in the transcript."""
    ids = {p["id"]: p for p in phrases}
    a, b = ids.get(product.get("first_id")), ids.get(product.get("last_id"))
    if a is None or b is None:
        return []
    lo, hi = sorted((a["s"], b["s"]))
    return sorted((p for p in phrases if lo <= p["s"] <= hi), key=lambda p: (p["s"], p["e"]))


def seconds_of(part):
    """The seconds of speech in some transcript phrases, to the hundredth (so that 30 seconds are 30 and not
    29.999999999999996)."""
    return round(sum(p["e"] - p["s"] for p in part), 2)


def talk_seconds(product, phrases):
    """How long a product is talked about: the speech itself, without the pauses between the sentences - which is
    the length a clip made of the whole talk has."""
    return seconds_of(talk_of(product, phrases))


def plain_long(proj, jobs, under_s):
    """The long video does not cut a short product into a highlight. `jobs` are copies of the clips that go into it:
    those of a product that is talked about for less than `under_s` seconds get their phrases in the order they were
    spoken (nothing is added and nothing is brought back: what the user took out of a clip stays out). A clip
    whose order the user made by hand ("own_order": a phrase moved, another opening asked for) keeps that order,
    and so does a clip that was not cut to sell: a vlog clip is in spoken order anyway, and a story keeps its
    opening. The clips of the work are left as they are. Returns the jobs whose order this changed."""
    if not under_s or under_s <= 0:
        return []
    ids = by_id(proj)
    products = {p["pid"]: p for p in ensure_pids(proj)}
    short = set()
    for r in product_rows(proj)[0]:
        if 0 < talk_seconds(products[r["pid"]], proj["phrases"]) < under_s:
            short.update(c.get("uid") for c in r["clips"])
    changed = []
    for job in jobs:
        if job.get("uid") in short and not job.get("own_order") and mode_of(job) == "sell":
            spoken = sorted(job["phrases"], key=lambda ph: phrase_range(ph, ids)[0])
            if any(x is not y for x, y in zip(spoken, job["phrases"])):
                job["phrases"] = spoken
                changed.append(job)
    return changed


def product_rows(proj):
    """The products of the video with where they are and which clips sell them:
    [{"n", "name", "price", "note", "flaws", "s", "e" (seconds or None), "clips": [clip, ...]}], and the clips that
    belong to no product. A clip goes to the product it names, else - a clip that was cut to sell - to the one most
    of its phrases lie in. A vlog or a story is a product's clip only when it names it: a part of the day that
    happens to pass a product does not sell it."""
    ids = by_id(proj)
    rows = []
    for n, p in enumerate(ensure_pids(proj), 1):
        a, b = ids.get(p.get("first_id")), ids.get(p.get("last_id"))
        rows.append({"n": n, "pid": p["pid"], "name": p.get("name", ""), "price": p.get("price", ""),
                     "note": p.get("note", ""), "flaws": p.get("flaws", ""), "s": a["s"] if a else None,
                     "e": b["e"] if b else None, "clips": []})
    rest = []
    for c in proj.get("clips", []):
        hit = next((r for r in rows if _same_name(r["name"], c.get("product"))), None)
        if hit is None and mode_of(c) == "sell":
            best = 0
            for r in rows:
                if r["s"] is None:
                    continue
                k = sum(1 for ph in c.get("phrases", [])
                        if ph.get("id") in ids and r["s"] <= ids[ph["id"]]["s"] < r["e"])
                if k > best:
                    best, hit = k, r
            if hit is not None and best * 2 < len(c.get("phrases", [])):
                hit = None
        (hit["clips"] if hit else rest).append(c)
    return rows, rest


def table(proj):
    """Flatten clips into editable rows; `rows[i]` = (clip index, kind, phrase index) of table row i.
    With proj["only"] set (a clip's uid) only that clip's rows are made - long work is edited one clip at a time."""
    ids = by_id(proj)
    data, rows = [], []
    only = only_index(proj)
    for ci, c in enumerate(proj["clips"]):
        if only is not None and ci != only:
            continue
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


_KW_SEP = re.compile(r"(?<!\d),|,(?!\d{3}(?!\d))")  # a comma, but not the one inside "5,000"


def split_keywords(text):
    """The keyword cell of the table -> keywords. They are separated by commas; the comma of a number
    ("5,000 บาท") belongs to the number."""
    return [k.strip() for k in _KW_SEP.split(str(text or "")) if k.strip()]


def mend_keywords(keywords):
    """Keywords that an earlier version cut at the comma of a number ("5", "000 บาท") are put together again."""
    out = []
    for k in keywords or []:
        k = str(k)
        if out and re.fullmatch(r"\d{1,3}(?:,\d{3})*", out[-1]) and re.match(r"\d{3}(?!\d)", k):
            out[-1] += "," + k
        else:
            out.append(k)
    return out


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
    usable = {n for n, _, _ in media_items(proj)}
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
            c["keywords"] = split_keywords(text)
        elif kind == "sub" and pi < len(c["phrases"]):
            ph = c["phrases"][pi]
            ph["text"] = text
            cur = phrase_range(ph, ids)
            tm = times[row - 1].strip()
            if tm and tm != f"{mmss(cur[0])}–{mmss(cur[1])}":  # an emptied time cell leaves the time as it is
                rng = parse_range(tm)
                if not rng or rng[1] - rng[0] < 0.2 or rng[1] - rng[0] > 60:
                    if strict:
                        raise ValueError(f"แถว {row}: เวลา '{tm}' ไม่ถูกต้อง ใช้รูปแบบ นาที:วินาที–นาที:วินาที "
                                         f"เช่น 1:45.0–1:49.5 (ยาว 0.2–60 วินาที)")
                else:
                    ph["s"], ph["e"] = rng
            if media is not None:
                found = re.search(r"\d+", media[row - 1])  # the first number in the cell ("2", "2.0", "ภาพ 2")
                m = found.group(0) if found else ""
                if m and int(m) in usable:
                    ph["media"] = int(m)
                elif m and strict:
                    have = ", ".join(str(n) for n in sorted(usable)) or "ยังไม่มี"
                    raise ValueError(f"แถว {row}: ไม่มีภาพแทรกหมายเลข {m} (หมายเลขที่ใช้ได้: {have})")
                else:
                    ph.pop("media", None)
    return clips


def wiped(old, new):
    """How many texts that were there are empty now. Editing empties one cell at a time; several at once is a slip
    of the hand (a whole row or column selected, then Delete), and callers do not save that."""
    return sum(1 for o, n in zip(old, new) if str(o or "").strip() and not str("" if n is None else n).strip())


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
    proj["clips"][ci]["own_order"] = True  # the user's own order: the long video keeps it (plain_long)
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


# ---------------------------------------------------------------- timeline edits (with undo)
def _remember(proj, ci, entry, limit=30):
    """Note how to take back the edit that is about to be made to clip `ci`."""
    entry["uid"] = proj["clips"][ci].get("uid")
    stack = proj.setdefault("undo", [])
    stack.append(entry)
    del stack[:-limit]


def forget_undo(proj):
    """After an edit made elsewhere the remembered steps may no longer fit: drop them."""
    proj.pop("undo", None)


def undo(proj):
    """Take back the latest timeline edit. Returns the table row to select; ValueError if there is none."""
    stack = proj.get("undo") or []
    while stack:
        u = stack.pop()
        ci = next((i for i, c in enumerate(proj["clips"]) if c.get("uid") == u["uid"]), None)
        if ci is None:
            continue  # that clip is gone
        phs = proj["clips"][ci]["phrases"]
        if u["kind"] == "range":
            if u["pi"] >= len(phs):
                continue
            ph = phs[u["pi"]]
            if u["s"] is None or u["e"] is None:
                ph.pop("s", None)
                ph.pop("e", None)
            else:
                ph["s"], ph["e"] = u["s"], u["e"]
            return _row_of(proj, ci, "sub", u["pi"])
        proj["clips"][ci]["phrases"] = u["phrases"]
        if "own_order" in u:  # a move taken back: the order is whose it was before
            if u["own_order"]:
                proj["clips"][ci]["own_order"] = True
            else:
                proj["clips"][ci].pop("own_order", None)
        return _row_of(proj, ci, "sub", min(u.get("pi", 0), len(u["phrases"]) - 1))
    raise ValueError("ไม่มีการแก้ไขบนไทม์ไลน์ให้ย้อนกลับ")


def set_range(proj, ci, pi, s, e, src_dur=None):
    """Move the cut points of one subtitle row (source seconds). Returns its table row."""
    ph = proj["clips"][ci]["phrases"][pi]
    s, e = max(0.0, round(float(s), 2)), round(float(e), 2)
    if src_dur:
        e = min(e, round(float(src_dur), 2))
    if e - s < 0.2:
        raise ValueError("ท่อนสั้นเกินไป (ต้องยาวอย่างน้อย 0.2 วินาที)")
    if e - s > 60:
        raise ValueError("ท่อนยาวเกิน 60 วินาที")
    _remember(proj, ci, {"kind": "range", "pi": pi, "s": ph.get("s"), "e": ph.get("e")})
    ph["s"], ph["e"] = s, e
    return _row_of(proj, ci, "sub", pi)


def split_text(text, words, s, e, t, syllables=6):
    """Divide a subtitle text at the moment `t` (source seconds): what is spoken before it, and the rest.

    The text is matched against the Whisper words of the range [s, e]; without usable word timing it is
    divided in proportion to the time. Both halves keep at least one word when the text has two or more.
    """
    import timing
    from render import _tokens, smart_split

    flat = " ".join(part.strip() for part in str(text or "").split("|") if part.strip())
    toks = [tk for tk in _tokens(flat) if not tk["space"]]
    if len(toks) < 2:
        return (flat, "") if t - s >= (e - s) / 2 else ("", flat)

    def visible(upto):  # how many visible characters come before position `upto`
        return sum(1 for ch in flat[:upto] if timing._keep(ch))

    times, ratio = timing.char_times(words or [], flat, s, e)
    if times and ratio >= 0.4:
        starts = [times[min(visible(tk["a"]), len(times) - 1)] for tk in toks]
    else:
        n = max(visible(len(flat)), 1)
        starts = [s + (e - s) * visible(tk["a"]) / n for tk in toks]
    k = next((i for i, st in enumerate(starts) if st >= t - 0.03), len(toks))
    cut = toks[min(max(k, 1), len(toks) - 1)]["a"]

    def lines(x):
        x = x.strip()
        return " | ".join(smart_split(x, syllables)) or x

    return lines(flat[:cut]), lines(flat[cut:])


def split_phrase(proj, ci, pi, t, s, e, syllables=6):
    """Cut one subtitle row in two at source time `t`; [s, e] is the row's range as it plays now.
    Returns the table row of the second half."""
    phs = proj["clips"][ci]["phrases"]
    ph = phs[pi]
    s, e, t = round(float(s), 2), round(float(e), 2), round(float(t), 2)
    if not s + 0.25 <= t <= e - 0.25:
        raise ValueError("เส้นแดงอยู่ใกล้ขอบท่อนเกินไป เลื่อนเข้ามาในท่อนอีกหน่อยแล้วตัดใหม่")
    words = (by_id(proj).get(ph.get("id")) or {}).get("words") or []
    a, b = split_text(ph.get("text", ""), words, s, e, t, syllables)
    _remember(proj, ci, {"kind": "phrases", "pi": pi, "phrases": copy.deepcopy(phs)})
    phs[pi:pi + 1] = [dict(ph, text=a, s=s, e=t), dict(ph, text=b, s=t, e=e)]
    return _row_of(proj, ci, "sub", pi + 1)


def timeline_move(proj, ci, pi, delta):
    phs = proj["clips"][ci]["phrases"]
    if not 0 <= pi + delta < len(phs):
        return _row_of(proj, ci, "sub", pi)
    _remember(proj, ci, {"kind": "phrases", "pi": pi, "phrases": copy.deepcopy(phs),
                         "own_order": bool(proj["clips"][ci].get("own_order"))})
    return move_phrase(proj, ci, pi, delta)


def timeline_delete(proj, ci, pi):
    phs = proj["clips"][ci]["phrases"]
    if len(phs) <= 1:
        raise ValueError("คลิปต้องมีอย่างน้อย 1 ท่อน (ถ้าไม่เอาคลิปนี้ ให้กดลบคลิป)")
    _remember(proj, ci, {"kind": "phrases", "pi": pi, "phrases": copy.deepcopy(phs)})
    return delete_phrase(proj, ci, pi)


def duplicate_clip(proj, ci, title_suffix=" (สำเนา)"):
    c = copy.deepcopy(proj["clips"][ci])
    c["title"] = (c.get("title") or "") + title_suffix
    new = add_clip(proj, c, after=ci)
    return proj["clips"].index(new)


def add_hook_variants(proj, ci, variants):
    """Copies of clip `ci` that open differently (for A/B tests), placed right after it.

    Each variant: {"style", "hook_text", "opening": [{"id", "text"}], "post_title"}. An opening phrase that is
    already in the clip is moved to the front as it is (the user's text, cut points and insert stay); a new one
    is added with the given text. Returns the indexes of the new clips.

    A storytelling clip has one opening only: the phrases that were its opening go back to where they belong in
    the story, which runs in the order it was told after the new opening (unless the user made its order by
    hand - "own_order" - then it stays as they made it).
    """
    src = proj["clips"][ci]
    retell = mode_of(src) == "story" and not src.get("own_order")
    ids_all = by_id(proj)
    base = re.sub(r"\s*·\s*ฮุก.*$", "", src.get("title") or "").strip()
    new = []
    for k, v in enumerate(variants):
        c = copy.deepcopy(src)
        have = {}
        for ph in c["phrases"]:
            have.setdefault(ph.get("id"), ph)
        ids = [o["id"] for o in v["opening"]]
        head = [have[o["id"]] if o["id"] in have else {"id": o["id"], "text": o["text"]} for o in v["opening"]]
        rest = [ph for ph in c["phrases"] if ph.get("id") not in ids]
        if retell:
            rest.sort(key=lambda ph: phrase_range(ph, ids_all)[0])
        c["phrases"] = head + rest
        c["own_order"] = True  # an opening the user asked for: the long video keeps it (plain_long)
        c["hook_text"] = v["hook_text"]
        if v.get("post_title"):
            c["post_title"] = v["post_title"]
        else:
            c.pop("post_title", None)  # the copied title belongs to the other opening
        c["title"] = f"{base} · ฮุก {v.get('style') or chr(ord('B') + k)}".strip()
        new.append(proj["clips"].index(add_clip(proj, c, after=ci + k)))
    return new


def delete_clip(proj, ci):
    if len(proj["clips"]) <= 1:
        raise ValueError("ต้องเหลืออย่างน้อย 1 คลิป")
    proj["clips"].pop(ci)


_RENDER = re.compile(r"^(?:clip(\d+)|long)(?:_v(\d+))?\.mp4$")  # clip03.mp4, clip03_v2.mp4, long.mp4, long_v2.mp4


def clip_file(proj, clip):
    """Absolute path of a clip's rendered MP4: its latest render (whether or not the file exists yet)."""
    name = os.path.basename(str((clip.get("rendered") or {}).get("file") or ""))
    return os.path.join(proj["dir"], name if _RENDER.match(name) else f"clip{int(clip['uid']):02d}.mp4")


def long_file(proj):
    """Absolute path of the long video made of several clips: the latest one (whether or not it exists yet)."""
    name = os.path.basename(str((proj.get("long") or {}).get("file") or ""))
    return os.path.join(proj["dir"], name if _RENDER.match(name) else "long.mp4")


def _next_free(folder, base):
    path, n = os.path.join(folder, base + ".mp4"), 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(folder, f"{base}_v{n}.mp4")
    return path


def new_clip_file(proj, clip):
    """Where the next render of a clip goes. A render never replaces an earlier one: the first is clip01.mp4,
    the next clip01_v2.mp4, clip01_v3.mp4 ... - in the folder they sort from old to new."""
    return _next_free(proj["dir"], f"clip{int(clip['uid']):02d}")


def new_long_file(proj):
    return _next_free(proj["dir"], "long")


def discard(path):
    """Remove what a failed render left behind, so the next render does not skip a version number for it."""
    for p in (path, path[:-4] + ".txt"):
        try:
            os.remove(p)
        except OSError:
            pass


def versions(proj):
    """Every render kept in the work folder, in the order they were made (oldest first):
    [{"path", "uid" (None = a long video), "v", "at", "current"}]; "current" marks the render the work uses now."""
    cur = {os.path.basename(clip_file(proj, c)) for c in proj["clips"] if c.get("rendered")}
    if proj.get("long"):
        cur.add(os.path.basename(long_file(proj)))
    out = []
    try:
        names = os.listdir(proj["dir"])
    except OSError:
        names = []
    for fn in names:
        m = _RENDER.match(fn)
        if m:
            path = os.path.join(proj["dir"], fn)
            out.append({"path": path, "uid": int(m.group(1)) if m.group(1) else None, "v": int(m.group(2) or 1),
                        "at": os.path.getmtime(path), "current": fn in cur})
    out.sort(key=lambda r: (r["at"], r["path"]))
    return out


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


# ---------------------------------------------------------------- inserts (product pictures / B-roll)
def media_items(proj):
    """[(number, entry, absolute path)] of the usable inserts. Numbers never change when one is removed."""
    out = []
    for n, m in enumerate(proj.get("media") or [], 1):
        if m and not m.get("deleted"):
            path = os.path.join(proj["dir"], m["file"])
            if os.path.isfile(path):
                out.append((n, m, path))
    return out


def media_for_render(proj):
    return {n: {"path": path, "kind": m["kind"], "w": m.get("w"), "h": m.get("h")} for n, m, path in media_items(proj)}


def media_thumb(proj, entry):
    """Picture to show for an insert in the UI (videos have a still frame)."""
    return os.path.join(proj["dir"], entry.get("thumb") or entry["file"])


def _store_image(src, dst):
    """Save `src` as an upright RGB JPEG no larger than MAX_SIDE. Returns (width, height)."""
    try:
        from PIL import Image, ImageOps

        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)  # phone photos are often stored sideways with a rotation note
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                flat = Image.new("RGB", im.size, (255, 255, 255))  # transparent product cut-outs go on white
                flat.paste(im, mask=im.split()[-1])
                im = flat
            else:
                im = im.convert("RGB")
            if max(im.size) > MAX_SIDE:
                im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
            im.save(dst, "JPEG", quality=92)
            return im.size
    except Exception:  # a format Pillow cannot read here (e.g. HEIC): let ffmpeg try
        r = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-frames:v", "1",
                            "-vf", f"scale='min({MAX_SIDE},iw)':-2", "-q:v", "2", dst], capture_output=True)
        size = _probe(dst) if r.returncode == 0 and os.path.isfile(dst) else None
        if not size:
            raise ValueError("เปิดไฟล์ภาพนี้ไม่ได้ ลองแปลงเป็น JPG หรือ PNG ก่อน")
        return size["w"], size["h"]


def _probe(path):
    """{'w', 'h', 'dur'} of the first video stream as it is displayed (rotation applied); None if unreadable."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height,duration:stream_tags=rotate:stream_side_data=rotation:format=duration",
                        "-of", "json", path], capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        d = json.loads(r.stdout or "{}")
        st = d["streams"][0]
        w, h = int(st["width"]), int(st["height"])
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    rot = (st.get("tags") or {}).get("rotate")
    for sd in st.get("side_data_list") or []:
        rot = sd.get("rotation", rot)
    try:
        if abs(int(float(rot or 0))) % 180 == 90:
            w, h = h, w
    except ValueError:
        pass
    try:
        dur = float(st.get("duration") or (d.get("format") or {}).get("duration") or 0)
    except ValueError:
        dur = 0.0
    return {"w": w, "h": h, "dur": round(dur, 2)}


def add_media(proj, src, name=None):
    """Copy a picture or a video into the project as an insert. Returns its number."""
    name = name or os.path.basename(src)
    ext = os.path.splitext(name)[1].lower()
    folder = os.path.join(proj["dir"], MEDIA_DIR)
    os.makedirs(folder, exist_ok=True)
    n = len(proj.setdefault("media", [])) + 1
    if ext in VIDEO_EXT:
        rel = f"{MEDIA_DIR}/{n:02d}{ext}"
        dst = os.path.join(proj["dir"], rel)
        shutil.copy2(src, dst)
        info = _probe(dst)
        if not info:
            os.remove(dst)
            raise ValueError(f"เปิดไฟล์วิดีโอ {name} ไม่ได้")
        entry = {"file": rel, "kind": "video", "name": name, **info}
        thumb = f"{MEDIA_DIR}/{n:02d}.thumb.jpg"
        r = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{min(0.5, info['dur'] / 2):.2f}",
                            "-i", dst, "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4",
                            os.path.join(proj["dir"], thumb)], capture_output=True)
        if r.returncode == 0:
            entry["thumb"] = thumb
    elif ext in IMAGE_EXT:
        rel = f"{MEDIA_DIR}/{n:02d}.jpg"
        w, h = _store_image(src, os.path.join(proj["dir"], rel))
        entry = {"file": rel, "kind": "image", "name": name, "w": w, "h": h}
    else:
        raise ValueError(f"{name}: ใช้ได้เฉพาะไฟล์ภาพ (jpg, png, webp) หรือวิดีโอ (mp4, mov)")
    proj["media"].append(entry)
    return n


def remove_media(proj, number):
    """Delete an insert and take it off every row that used it. The other numbers stay as they are."""
    items = proj.get("media") or []
    if not 1 <= number <= len(items) or not items[number - 1] or items[number - 1].get("deleted"):
        raise ValueError("ไม่พบภาพแทรกหมายเลขนี้")
    m = items[number - 1]
    for rel in (m.get("file"), m.get("thumb")):
        try:
            if rel:
                os.remove(os.path.join(proj["dir"], rel))
        except OSError:
            pass
    items[number - 1] = {"deleted": True, "name": m.get("name", "")}
    used = 0
    for c in proj["clips"]:
        for ph in c["phrases"]:
            if ph.get("media") == number:
                ph.pop("media")
                used += 1
    return used


def set_media(proj, ci, pi, number):
    """Put insert `number` on one subtitle row (None takes it off)."""
    ph = proj["clips"][ci]["phrases"][pi]
    if number is None:
        ph.pop("media", None)
    elif number in {n for n, _, _ in media_items(proj)}:
        ph["media"] = int(number)
    else:
        raise ValueError("ไม่พบภาพแทรกหมายเลขนี้")
    return _row_of(proj, ci, "sub", pi)
