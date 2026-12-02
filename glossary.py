"""Custom dictionary: names that must be spelled exactly, and words the speech-to-text keeps getting wrong.

Stored in glossary.json next to the app (not part of updates). Used in three places: as a hint for Whisper,
as an instruction for Claude, and as a find-and-replace on the subtitle text.
"""
import json
import os

from config import APP_DIR

PATH = os.path.join(APP_DIR, "glossary.json")


def load():
    try:
        with open(PATH, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    terms = [str(t).strip() for t in d.get("terms", []) if str(t).strip()]
    pairs = [[str(a).strip(), str(b).strip()] for a, b in d.get("replace", []) if str(a).strip() and str(b).strip()]
    return {"terms": terms, "replace": pairs}


def save(terms, pairs):
    """terms: comma/newline separated text or list; pairs: rows of [wrong, right]."""
    if isinstance(terms, str):
        terms = [t.strip() for t in terms.replace("\n", ",").split(",")]
    clean, seen = [], set()
    for a, b in pairs or []:
        a, b = ("" if a is None else str(a).strip()), ("" if b is None else str(b).strip())
        if a and b and a != b and a not in seen and a.lower() not in ("nan", "none"):
            seen.add(a)
            clean.append([a, b])
    g = {"terms": list(dict.fromkeys(t for t in terms if t)), "replace": clean}
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(g, f, ensure_ascii=False, indent=2)
    os.replace(tmp, PATH)
    return g


def fix(text, g):
    """Apply the wrong -> right replacements (longest first, so longer entries win over their substrings)."""
    if not text:
        return text
    for a, b in sorted(g.get("replace", []), key=lambda p: -len(p[0])):
        text = _swap(text, a, b)
    return text


def _thai(ch):
    return "฀" <= ch <= "๿"


def _swap(text, a, b):
    """text.replace(a, b), with a space put between Thai letters and an English word or number that comes in."""
    out, pos = [], 0
    while True:
        i = text.find(a, pos)
        if i < 0:
            return "".join(out) + text[pos:]
        before, after = text[i - 1:i], text[i + len(a):i + len(a) + 1]
        left = " " if _thai(before) and b[0].isascii() and b[0].isalnum() else ""
        right = " " if _thai(after) and b[-1].isascii() and b[-1].isalnum() else ""
        out.append(text[pos:i] + left + b + right)
        pos = i + len(a)


def fix_clips(clips, g):
    """Fix every text of the clips in place. Returns how many texts changed."""
    if not g.get("replace"):
        return 0
    n = 0

    def f(s):
        nonlocal n
        t = fix(s, g)
        n += t != s
        return t

    for c in clips:
        for key in ("hook_text", "cta_text", "caption", "title", "post_title", "product"):
            if c.get(key):
                c[key] = f(c[key])
        c["keywords"] = [f(k) for k in c.get("keywords", [])]
        for ph in c.get("phrases", []):
            ph["text"] = f(ph.get("text", ""))
    return n


def fix_products(products, g):
    """The same fixes for the product list of a video (names, prices, notes, flaws, post texts), in place."""
    for p in products or []:
        for key in ("name", "price", "note", "flaws", "post", "post_text"):
            if p.get(key):
                p[key] = fix(p[key], g)


def count_all(clips, products, word):
    """Where `word` stands in the work, by kind of text - everything that replacing it changes:
    {"subs": subtitles, "labels": hook / keywords / CTA, "posts": clip titles and captions, "products": the
    product list with its post texts}."""
    n = {"subs": 0, "labels": 0, "posts": 0, "products": 0}
    for c in clips or []:
        n["subs"] += sum(str(ph.get("text") or "").count(word) for ph in c.get("phrases", []))
        n["labels"] += sum(str(t or "").count(word) for t in [c.get("hook_text"), c.get("cta_text"), *c.get("keywords", [])])
        n["posts"] += sum(str(c.get(k) or "").count(word) for k in ("caption", "title", "post_title"))
    for p in products or []:
        n["products"] += sum(str(p.get(k) or "").count(word)
                             for k in ("name", "price", "note", "flaws", "post", "post_text"))
    return n


def count(clips, word):
    """How many times `word` stands in the texts that fix_clips changes."""
    n = 0
    for c in clips:
        texts = [c.get(k) or "" for k in ("hook_text", "cta_text", "caption", "title", "post_title")]
        texts += c.get("keywords", []) + [ph.get("text", "") for ph in c.get("phrases", [])]
        n += sum(t.count(word) for t in texts)
    return n


def whisper_prompt(context, g, limit=40):
    """Short hint for the speech-to-text: product context plus the exact spellings."""
    return " ".join(x for x in [(context or "").strip(), ", ".join(g.get("terms", [])[:limit])] if x)


def claude_note(g, limit=80):
    lines = []
    if g.get("terms"):
        lines.append("Spell these names/terms exactly as written: " + ", ".join(g["terms"][:limit]))
    if g.get("replace"):
        lines.append("Known speech-to-text mistakes (heard -> correct): "
                     + "; ".join(f"{a} -> {b}" for a, b in g["replace"][:limit]))
    return "\n".join(lines)
