"""Ask Claude to pick affiliate-ready short clips from a review transcript."""
import json
import re

import anthropic

TOOL = {
    "name": "submit_clips",
    "description": "Submit the short clips cut from the product review.",
    "input_schema": {
        "type": "object",
        "properties": {
            "product": {"type": "string", "description": "Product name as spoken in the review"},
            "products": {
                "type": "array",
                "description": "EVERY product the reviewer presents in the video, in the order they appear - also the ones that get no clip. One entry per product.",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Product name as spoken (brand / model if said), short"},
                        "price": {"type": "string", "description": "Selling price exactly as spoken, e.g. '12,500 บาท' or '2 ชิ้น 300 บาท'. Empty string when no price was said for this product. Never guess."},
                        "note": {"type": "string", "description": "One short Thai line: the main selling point or promotion that was spoken, max ~40 chars. Empty if none."},
                        "flaws": {"type": "string", "description": "One short Thai line: defects, damage or wear of this very item that the reviewer mentioned (scratches, dents, missing parts, repairs, how used it is), max ~60 chars. Empty string when none was mentioned. Never guess."},
                        "post": {"type": "string", "description": "Ready-to-post Thai social media text for this product alone, 2-4 short lines: what it is, the selling points that were spoken, and the price exactly as spoken (leave the price out when none was said). Friendly tone, 1-3 emoji allowed, no hashtags. Never invent facts."},
                        "hashtags": {"type": "array", "items": {"type": "string"}, "description": "3-5 hashtags for this product"},
                        "first_id": {"type": "integer", "description": "id of the first phrase where the reviewer talks about this product"},
                        "last_id": {"type": "integer", "description": "id of the last phrase about this product"},
                    },
                    "required": ["name", "price", "first_id", "last_id"],
                },
            },
            "clips": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Short internal name for the clip (Thai)"},
                        "product": {"type": "string", "description": "Name of the product this clip sells, written exactly as in the products list"},
                        "angle": {"type": "string", "description": "Selling angle, e.g. price, problem-solution, demo, comparison"},
                        "hook_text": {"type": "string", "description": "On-screen hook shown in the first 3 s, max ~30 Thai chars"},
                        "phrases": {
                            "type": "array",
                            "description": "Phrases in PLAY order. The first phrase must be a strong hook - except in the whole-talk clip of a short product, which keeps the spoken order.",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "integer"},
                                    "text": {"type": "string", "description": "Corrected subtitle text for this phrase: fix mis-heard words and product names, remove fillers. Keep the same meaning; do not add words that were not spoken. Separate subtitle lines with ' | ' as instructed."},
                                },
                                "required": ["id", "text"],
                            },
                        },
                        "keywords": {"type": "array", "items": {"type": "string"}, "description": "2-6 words to highlight in subtitles (price, discount, key benefit, product name)"},
                        "cta_text": {"type": "string", "description": "End-screen call to action, max ~25 Thai chars"},
                        "post_title": {"type": "string", "description": "Public title of the post (YouTube Shorts title) in Thai, max 60 characters: makes people want to watch and names the product; no hashtags"},
                        "caption": {"type": "string", "description": "Post caption in Thai, 1-3 sentences, with a soft CTA"},
                        "hashtags": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["title", "hook_text", "phrases", "keywords", "cta_text", "caption", "hashtags"],
                },
            },
        },
        "required": ["product", "clips"],
    },
}

SYSTEM = """You are a senior short-form video editor for Thai affiliate marketing (TikTok Shop, Shopee Video, Reels, Shorts).
You receive a talking-head product review transcript split into numbered phrases with source timestamps.
Cut it into separate short clips that make people buy.

Rules:
- Each clip stands alone: hook in the first 2-3 seconds, then benefit/proof, then a natural ending (price, verdict or recommendation).
- You MAY reorder phrases inside a clip (e.g. open with the strongest line), but each phrase must still make sense where you put it.
- When the reviewer repeated or restarted a sentence (retake), keep only the best, complete take.
- Skip greetings, channel intros, off-topic talk, and phrases that trail off unfinished.
- Give each clip a different selling angle; avoid reusing the same phrases across clips where possible.
- Respect the duration target using the given timestamps (sum of phrase durations).
- Never invent claims, prices or promotions that were not spoken. Subtitle text corrects spelling only.
- Subtitle line breaks: inside each phrase's text, put ' | ' between on-screen subtitle lines. Break at natural
  Thai phrase / breath boundaries, aiming for the requested syllables per line (shorter or longer is fine when the
  meaning needs it). Never split a word, a name, or a number from its unit (990 บาท); keep ending particles
  (ครับ ค่ะ นะ เลย ...) with the words before them; prefer starting a line with connectors (และ แต่ ที่ เพราะ ถ้า).
- Hashtags: 3-6, Thai or English, relevant to the product category; no '#fyp' spam lists.
- Products: list every product the reviewer presents, in order, with the price exactly as spoken (empty when
  no price was said). The same product shown twice is one entry. Do not list things that are only mentioned
  in passing (a competitor, an accessory that is not for sale). For each product also note the flaws the reviewer
  admits to (scratches, dents, missing parts, repairs, how used it is): sellers of second-hand goods keep their
  stock list from it. Leave it empty when no flaw was said.
- When the video presents several products, each clip sells ONE product. Spread the clips over the products:
  give every product one clip before any product gets a second one; if there are more products than clips,
  pick the products with the strongest material.
- Exception, short products: a product that the task calls too short to be cut into a highlight gets its whole
  talk as its clip, in the order it was spoken. The rules above about the opening phrase, reordering, retakes and
  the duration target do not apply to such a clip."""

PLAIN_UNDER_S = 30  # the setting "plain_under_s" when nothing else is given (config.py)


def _plain_rule(under_s):
    """The part of the task that keeps a short product whole (the program makes sure of it afterwards: plain_short)."""
    if not under_s or under_s <= 0:
        return ""
    return (
        "Short products are not cut into highlights. For every product add up the durations of the phrases in which "
        f"the reviewer talks about it (from its first_id to its last_id). When that is LESS than {under_s:g} seconds, the "
        "product gets at most ONE clip and that clip is its whole talk: every one of those phrases, in the order they "
        "were spoken - no phrase moved to the front, none left out, whatever the duration target says. Its hook is "
        "the on-screen hook_text. Choose, reorder and shorten only for products that are talked about for "
        f"{under_s:g} seconds or more. A short product never gets a second clip: rather make fewer clips than asked for.\n")


def select_clips(phrases, n_clips, min_s, max_s, context, model, log=print, syllables=6, glossary_note="",
                 plain_under_s=PLAIN_UNDER_S):
    lines = "\n".join(f"[{p['id']}] {p['s']:.1f}-{p['e']:.1f}s ({p['e'] - p['s']:.1f}s) {p['text']}" for p in phrases)
    user = (
        f"Product context from the seller (may be empty): {context or '-'}\n\n"
        f"Make {n_clips} clips, each {min_s}-{max_s} seconds long.\n"
        + _plain_rule(plain_under_s)
        + f"Subtitle lines: about {syllables} Thai syllables each.\n"
        + (glossary_note + "\n" if glossary_note else "")
        + f"\nTranscript phrases:\n{lines}"
    )
    log(f"ส่งบทพูด {len(phrases)} ท่อนให้ Claude เลือกไฮไลท์…")
    client = anthropic.Anthropic()
    data = _ask(client, model, user, log)

    by_id = {p["id"]: p for p in phrases}
    clips = _clean_clips(data, by_id, syllables)
    products = clean_products(data.get("products"), by_id)
    whole = plain_short(clips, products, phrases, plain_under_s, syllables)
    log(f"Claude เลือกได้ {len(clips)} คลิป: " + ", ".join(f"{c.get('title', '')} ({c['duration']}s)" for c in clips))
    if products:
        log(f"พบสินค้า {len(products)} รายการ: " + ", ".join(
            p["name"] + (f" ({p['price']})" if p["price"] else "") for p in products))
    if whole:
        log(plain_note(whole, plain_under_s))
    return {"product": data.get("product", ""), "clips": clips, "products": products}


def plain_note(whole, under_s):
    """One line for the user about the products that were kept whole: [(name, seconds of talk)]."""
    return (f"สินค้าที่พูดถึงไม่ถึง {under_s:g} วินาที ไม่ตัดไฮไลท์ ใช้ทั้งช่วงตามลำดับที่พูด: "
            + ", ".join(f"{name} ({int(sec)} วิ)" for name, sec in whole))


def plain_short(clips, products, phrases, under_s=PLAIN_UNDER_S, syllables=6, every=None):
    """A product that is talked about for less than `under_s` seconds is not cut into a highlight: its clip becomes
    the whole talk in the order it was spoken - nothing left out, nothing moved to the front - and it gets that
    one clip only. Clips of products that are talked about for longer stay as Claude cut them.

    A clip belongs to the product it names, else to the one most of its phrases lie in (as in the product list of
    tab ②). What Claude put into the clip stays in it; added are the phrases of the product's own range that it
    left out - but not one that lies in another product's range as well (`every`: all the products of the video,
    when `products` are only some of them).

    Changes `clips` in place. Returns [(product name, seconds of its talk)] of the products this was done for.
    """
    from project import seconds_of, talk_of

    if not under_s or under_s <= 0:
        return []
    by_id = {p["id"]: p for p in phrases}
    talks = [talk_of(p, phrases) for p in products]
    claims = {}
    for p in (every if every is not None else products):
        for ph in talk_of(p, phrases):
            claims[ph["id"]] = claims.get(ph["id"], 0) + 1
    owner = {}  # index of the clip -> index of its product
    for ci, c in enumerate(clips):
        hit = next((pi for pi, p in enumerate(products) if _flat(p.get("name")) and _flat(p["name"]) == _flat(c.get("product"))), None)
        if hit is None:
            best = 0
            for pi, part in enumerate(talks):
                inside = {ph["id"] for ph in part}
                k = sum(1 for ph in c["phrases"] if ph["id"] in inside)
                if k > best:
                    best, hit = k, pi
            if hit is not None and best * 2 < len(c["phrases"]):
                hit = None
        if hit is not None:
            owner[ci] = hit
    done, drop = [], []
    for pi, p in enumerate(products):
        sec = seconds_of(talks[pi])
        mine = [ci for ci in sorted(owner) if owner[ci] == pi]
        if not mine or not 0 < sec < under_s:
            continue
        clip = clips[mine[0]]
        have = {}
        for ph in clip["phrases"]:
            have.setdefault(ph["id"], ph)
        ids = set(have) | {ph["id"] for ph in talks[pi] if claims.get(ph["id"], 0) <= 1}
        clip["phrases"] = [have[i] if i in have else {"id": i, "text": _fix_breaks(by_id[i]["text"].strip(), syllables)}
                           for i in sorted(ids, key=lambda i: (by_id[i]["s"], by_id[i]["e"]))]
        clip["duration"] = round(sum(by_id[ph["id"]]["e"] - by_id[ph["id"]]["s"] for ph in clip["phrases"]), 1)
        drop += mine[1:]  # the whole talk once is all there is to show of it
        done.append((p["name"], sec))
    for ci in sorted(drop, reverse=True):
        del clips[ci]
    return done


def clean_products(raw, by_id):
    """Claude's product list, checked: [{"name", "price", "note", "flaws", "first_id", "last_id"}] (ids may be
    None)."""
    out = []
    for p in raw if isinstance(raw, list) else []:
        if not isinstance(p, dict) or not str(p.get("name") or "").strip():
            continue
        a, b = p.get("first_id"), p.get("last_id")
        a = a if isinstance(a, int) and a in by_id else None
        b = b if isinstance(b, int) and b in by_id else None
        a, b = (a if a is not None else b), (b if b is not None else a)
        if a is not None and by_id[a]["s"] > by_id[b]["s"]:
            a, b = b, a
        tags = p.get("hashtags") if isinstance(p.get("hashtags"), list) else []
        out.append({"name": str(p["name"]).strip()[:80], "price": str(p.get("price") or "").strip()[:60],
                    "note": str(p.get("note") or "").strip()[:80], "flaws": str(p.get("flaws") or "").strip()[:120],
                    "first_id": a, "last_id": b,
                    "post": str(p.get("post") or "").strip()[:700],
                    "hashtags": [str(h).strip()[:40] for h in tags if str(h).strip()][:8]})
    return out


def _clean_clips(data, by_id, syllables):
    """Claude's clips, checked: only phrases that exist, each once, with line breaks; clips left empty are dropped."""
    clips = []
    for c in data.get("clips") or []:
        if not isinstance(c, dict):
            continue
        seen, kept = set(), []
        for ph in c.get("phrases") or []:
            pid = ph.get("id") if isinstance(ph, dict) else None
            if pid in by_id and pid not in seen:
                seen.add(pid)
                kept.append({"id": pid, "text": _fix_breaks((ph.get("text") or by_id[pid]["text"]).strip(), syllables)})
        if kept:
            c["phrases"] = kept
            c["duration"] = round(sum(by_id[p["id"]]["e"] - by_id[p["id"]]["s"] for p in kept), 1)
            clips.append(c)
    return clips


def _flat(name):
    return "".join(str(name or "").lower().split())


def product_clips(phrases, products, min_s, max_s, context, model, log=print, syllables=6, glossary_note="",
                  plain_under_s=PLAIN_UNDER_S, every=None):
    """One clip for each of the given products of a video that presents several.

    products: [{"name", "price", "first_id", "last_id"}]. Returns the usable clips; each names its "product"
    exactly as in the list. A product that is talked about for less than `plain_under_s` seconds gets its whole
    talk in the order it was spoken (plain_short); `every`: all the products of the video, so that a phrase which
    another product claims as well is not pulled into the clip.
    """
    from project import seconds_of, talk_of

    by_id = {p["id"]: p for p in phrases}
    lines = "\n".join(f"[{p['id']}] {p['s']:.1f}-{p['e']:.1f}s ({p['e'] - p['s']:.1f}s) {p['text']}" for p in phrases)
    want, short = [], 0
    for n, p in enumerate(products, 1):
        part = talk_of(p, phrases)
        where = f"phrases [{p['first_id']}] to [{p['last_id']}]" if part else "find it in the transcript"
        line = f"{n}. {p['name']} - {where}" + (f", price as spoken: {p['price']}" if p.get("price") else "")
        sec = seconds_of(part)
        if plain_under_s and 0 < sec < plain_under_s:
            short += 1
            line += f" - SHORT ({sec:.1f}s of talk): the clip is ALL of these phrases, in spoken order"
        want.append(line)
    user = (
        f"Product context from the seller (may be empty): {context or '-'}\n\n"
        f"This video presents several products. Make exactly {len(products)} clip(s): ONE clip for EACH product "
        f"listed here, in this order, each {min_s}-{max_s} seconds long.\n" + "\n".join(want) + "\n"
        "Build every clip from the phrases where the reviewer talks about that product (normally inside the range "
        "given); do not mix other products in. If a product has less material than the minimum length, make its "
        "clip as long as its own material allows instead of padding it.\n"
        + ("A product marked SHORT is not cut into a highlight: its clip is every phrase of its range in the order "
           "they were spoken - no phrase moved to the front, none left out, whatever the duration target says. Its "
           "hook is the on-screen hook_text. Choose, reorder and shorten only for the products that are not marked.\n"
           if short else "")
        + "Set each clip's \"product\" to the product name exactly as written above. Leave \"products\" an empty list.\n"
        f"Subtitle lines: about {syllables} Thai syllables each.\n"
        + (glossary_note + "\n" if glossary_note else "")
        + f"\nTranscript phrases:\n{lines}"
    )
    log(f"ให้ Claude ตัดคลิปของสินค้า {len(products)} รายการ…")
    data = _ask(anthropic.Anthropic(), model, user, log)
    clips = _clean_clips(data, by_id, syllables)
    names = [p["name"] for p in products]
    for i, c in enumerate(clips):
        hit = next((n for n in names if _flat(n) == _flat(c.get("product"))), None)
        if hit is None and len(clips) == len(names):
            hit = names[i]  # same count, same order: the clip belongs to the product in that place
        if hit is not None:
            c["product"] = hit
    whole = plain_short(clips, products, phrases, plain_under_s, syllables, every)
    if whole:
        log(plain_note(whole, plain_under_s))
    return clips


SHOT_TOOL = {
    "name": "submit_shots",
    "description": "Submit the best frame of each product.",
    "input_schema": {
        "type": "object",
        "properties": {
            "shots": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "product": {"type": "integer", "description": "Product number as given"},
                        "frame": {"type": "integer", "description": "Number of the chosen frame of that product, as given (1 = the first)"},
                        "visible": {"type": "boolean", "description": "false when none of the frames really shows the product"},
                    },
                    "required": ["product", "frame"],
                },
            },
        },
        "required": ["shots"],
    },
}

SHOT_SYSTEM = """You choose product pictures for a Thai online seller. For each product you get several frames taken
from the seller's own video; a line 'Product N (name), frame K:' comes before every frame. For every product pick the
ONE frame that works best as its product picture: the product itself is large and fully in view, sharp (not blurred
by movement), well lit, and not covered by a hand or anything else. A frame that only shows the presenter talking is
a poor choice. If no frame shows the product, still pick the least bad one and set visible to false.
Answer with one entry per product."""


def pick_shots(groups, model, log=print):
    """Let Claude look at the frames of each product and say which one shows it best.

    groups: [{"n": product number, "name": str, "frames": [JPEG bytes, ...]}].
    Returns {n: (index of the best frame from 0, whether the product is really visible)}.
    """
    import base64

    content = [{"type": "text", "text": "Pick the best picture of each product."}]
    for g in groups:
        for k, jpg in enumerate(g["frames"], 1):
            content.append({"type": "text", "text": f"Product {g['n']} ({g['name']}), frame {k}:"})
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                         "data": base64.standard_b64encode(jpg).decode("ascii")}})
    data = _ask(anthropic.Anthropic(), model, content, log, system=SHOT_SYSTEM, tool=SHOT_TOOL, key="shots")
    sizes = {g["n"]: len(g["frames"]) for g in groups}
    out = {}
    for s in data.get("shots") or []:
        try:
            n, k = int(s.get("product")), int(s.get("frame"))
        except (TypeError, ValueError, AttributeError):
            continue
        if n in sizes and 1 <= k <= sizes[n] and n not in out:
            out[n] = (k - 1, s.get("visible") is not False)
    return out


HOOK_TOOL = {
    "name": "submit_hooks",
    "description": "Submit alternative openings for one short clip.",
    "input_schema": {
        "type": "object",
        "properties": {
            "variants": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "style": {"type": "string", "description": "Hook type in 1-3 Thai words, e.g. คำถาม, ราคา, ปัญหา, ผลลัพธ์ก่อน, เปรียบเทียบ"},
                        "hook_text": {"type": "string", "description": "On-screen hook for the first 3 s, max ~30 Thai chars; ' | ' = line break"},
                        "opening": {
                            "type": "array",
                            "description": "1-2 transcript phrases to play FIRST, in play order",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "integer"},
                                    "text": {"type": "string", "description": "Corrected subtitle text for the phrase, lines separated with ' | '"},
                                },
                                "required": ["id", "text"],
                            },
                        },
                        "post_title": {"type": "string", "description": "Public post title in Thai for this version, max 60 characters, no hashtags"},
                    },
                    "required": ["style", "hook_text", "opening"],
                },
            },
        },
        "required": ["variants"],
    },
}

HOOK_SYSTEM = """You are a senior short-form video editor for Thai affiliate marketing (TikTok Shop, Shopee Video, Reels, Shorts).
You receive a product-review transcript split into numbered phrases with timestamps, and ONE finished short clip
cut from it. Write alternative OPENINGS for A/B testing. Everything after the opening stays as it is.

Rules:
- Each version opens with 1-2 phrases taken from the transcript (inside or outside the clip) that stop the scroll
  when heard first: a bold claim, the price, a problem the viewer has, a surprising result, a question.
  The opening must be a complete thought on its own and lead naturally into the rest of the clip.
- The versions must differ from the current opening and from each other in hook TYPE, not just in wording.
- Prefer short opening phrases (under about 4 seconds each).
- hook_text is the on-screen label of the first seconds: punchy, max ~30 Thai characters.
- Never invent claims, prices or promotions that were not spoken. Subtitle text corrects spelling only.
- Subtitle line breaks: put ' | ' between on-screen lines, at natural Thai phrase boundaries."""


def propose_hooks(phrases, clip, n, context, model, log=print, syllables=6, glossary_note=""):
    """Ask Claude for `n` different openings of one clip. Returns the usable ones:
    [{"style", "hook_text", "opening": [{"id", "text"}], "post_title"}]."""
    by_id = {p["id"]: p for p in phrases}
    lines = "\n".join(f"[{p['id']}] {p['s']:.1f}-{p['e']:.1f}s ({p['e'] - p['s']:.1f}s) {p['text']}" for p in phrases)
    now = "\n".join(f"  [{ph.get('id', '-')}] {ph.get('text', '')}" for ph in clip.get("phrases", []))
    user = (
        f"Product context from the seller (may be empty): {context or '-'}\n\n"
        f"Transcript phrases:\n{lines}\n\n"
        f"The clip as it is now (phrases in play order):\n{now}\n"
        f"Its on-screen hook now: {clip.get('hook_text') or '-'}\n\n"
        f"Write {n} alternative opening(s). Subtitle lines: about {syllables} Thai syllables each.\n"
        + (glossary_note + "\n" if glossary_note else "")
    )
    data = _ask(anthropic.Anthropic(), model, user, log, system=HOOK_SYSTEM, tool=HOOK_TOOL, key="variants")
    current = [ph.get("id") for ph in clip.get("phrases", [])]
    out, seen = [], set()
    for v in data.get("variants", []):
        opening, ids = [], []
        for o in v.get("opening") or []:
            pid = o.get("id")
            if pid in by_id and pid not in ids:
                ids.append(pid)
                opening.append({"id": pid, "text": _fix_breaks((o.get("text") or by_id[pid]["text"]).strip(), syllables)})
        opening, ids = opening[:2], ids[:2]
        if not opening or current[:len(ids)] == ids or tuple(ids) in seen or not (v.get("hook_text") or "").strip():
            continue  # nothing usable, the same opening as now, or a repeat of another version
        seen.add(tuple(ids))
        out.append({"style": (v.get("style") or "").strip()[:24], "hook_text": v["hook_text"].strip(),
                    "opening": opening, "post_title": (v.get("post_title") or "").strip()})
    return out[:n]


def _plus(user, note):
    """The user turn with one more instruction (the turn is a text, or a list of text and picture blocks)."""
    return user + note if isinstance(user, str) else list(user) + [{"type": "text", "text": note.strip()}]


def _extract(resp, tool=None, key="clips"):
    tool = tool or TOOL
    for b in resp.content:
        if b.type == "tool_use" and b.name == tool["name"]:
            return b.input
    text = "".join(getattr(b, "text", "") for b in resp.content if b.type == "text")
    m = re.search(r"\{.*\}", text, re.S)  # last resort: JSON written as plain text
    if m:
        try:
            d = json.loads(m.group(0))
            if isinstance(d, dict) and key in d:
                return d
        except ValueError:
            pass
    return None


_NO_FORCED_TOOL = set()  # models that rejected a forced tool_choice this session


def _ask(client, model, user, log, system=None, tool=None, key="clips"):
    """Get the answer as a tool call (by default the clip plan via submit_clips).

    Some models reject a forced tool_choice; then fall back to 'auto' with an explicit instruction,
    and nudge once more if the model answered without calling the tool.
    """
    tool = tool or TOOL
    base = dict(model=model, max_tokens=16000, system=system or SYSTEM, tools=[tool])
    messages = [{"role": "user", "content": user}]
    try:
        if model in _NO_FORCED_TOOL:
            raise LookupError
        resp = client.messages.create(**base, tool_choice={"type": "tool", "name": tool["name"]}, messages=messages)
    except (anthropic.BadRequestError, LookupError) as e:
        if isinstance(e, anthropic.BadRequestError) and "tool_choice" not in str(e):
            raise
        _NO_FORCED_TOOL.add(model)
        messages = [{"role": "user", "content": _plus(user, f"\n\nSubmit your answer by calling the {tool['name']} tool.")}]
        resp = client.messages.create(**base, tool_choice={"type": "auto"}, messages=messages)
    data = _extract(resp, tool, key)
    if data is None:
        log("Claude ยังไม่ส่งผลในรูปแบบที่ต้องการ → ขออีกครั้ง…")
        messages = messages + [{"role": "assistant", "content": resp.content},
                               {"role": "user", "content": f"Please call the {tool['name']} tool now with your final answer."}]
        resp = client.messages.create(**base, tool_choice={"type": "auto"}, messages=messages)
        data = _extract(resp, tool, key)
    if data is None:
        raise RuntimeError("Claude ไม่ได้ส่งผลกลับมาในรูปแบบที่ใช้ได้ ลองกดอีกครั้ง")
    return data


def _fix_breaks(text, syllables):
    """Make sure every phrase has line breaks: keep Claude's, split any line that is far too long, or add them."""
    from render import _words, smart_split

    parts = [p.strip() for p in text.split("|") if p.strip()] if "|" in text else smart_split(text, syllables)
    out = []
    for p in parts:
        n = sum(w["syl"] for w in _words(p))
        out += smart_split(p, syllables) if n > syllables * 2 else [p]
    return " | ".join(out)
