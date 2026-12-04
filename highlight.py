"""Ask Claude to cut short clips out of a transcript, in one of three cutting styles (config.CLIP_MODES):

"sell"  - clips that make people buy: the strongest line first, one product per clip (SYSTEM; what the program
          always did, and what a clip cut for one product always is);
"vlog"  - the viewer comes along: a stretch of the video in the order it happened (VLOG_SYSTEM);
"story" - one story told to its end: an opening that raises a question, then the story as it was told
          (STORY_SYSTEM).

What a style promises about the order of the phrases the program makes sure of itself once Claude has answered
(in_order, as plain_short does for the selling style's 30-second rule).
"""
import copy
import json
import re

import anthropic

from config import MODE_NAMES, mode_of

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

# how the subtitle lines of a phrase are marked: the same rule in every cutting style
_BREAKS = """- Subtitle line breaks: inside each phrase's text, put ' | ' between on-screen subtitle lines. Break at natural
  Thai phrase / breath boundaries, aiming for the requested syllables per line (shorter or longer is fine when the
  meaning needs it). Never split a word, a name, or a number from its unit (990 บาท); keep ending particles
  (ครับ ค่ะ นะ เลย ...) with the words before them; prefer starting a line with connectors (และ แต่ ที่ เพราะ ถ้า).
"""

# ---------------------------------------------------------------- the selling style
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
""" + _BREAKS + """- Hashtags: 3-6, Thai or English, relevant to the product category; no '#fyp' spam lists.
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

# ---------------------------------------------------------------- the two other styles: vlog and storytelling
_EDITOR = """You are a senior short-form video editor for Thai creators (TikTok, Reels, Shorts).
You receive the transcript of a talking video split into numbered phrases with source timestamps.
"""
# rules both of them share (the selling style has its own wording of them above)
_COMMON = """- When the speaker repeated or restarted a sentence (retake), keep only the best, complete take.
- Respect the duration target using the given timestamps (sum of phrase durations). When the material is shorter
  than the minimum, use what there is: never pad a clip.
- Never invent anything that was not said. Subtitle text corrects spelling only.
""" + _BREAKS
_PRODUCTS = """- Products: list the things the speaker offers for sale or tells the viewer to buy, in the order they appear,
  with the price exactly as spoken (empty when no price was said) and the flaws the speaker admits to. The price is
  what the viewer would pay - never what the speaker paid for the thing. The same product shown twice is one entry.
  Things that are only seen, used or mentioned in passing are not products. When nothing is for sale, leave the
  list empty.
- A product's first_id and last_id mark the one stretch where it is shown and talked about. A recap later in the
  video does not stretch it, though the price may be taken from there.
- A clip's "product" names a product of that list only when the whole clip is about that one product."""

VLOG_SYSTEM = _EDITOR + """Cut it into short VLOG clips: the viewer comes along and sees what happened, the way it happened.

Rules:
- A vlog clip is a stretch of real life with a beginning, a middle and an end: where we are and what we are about
  to do, what is seen, tried or found on the way and how it feels, and a closing thought. Each clip stands alone.
- Keep the phrases in the order they were spoken. Never move a phrase forward or back: a vlog follows time. You
  choose WHICH phrases stay in; their order is given.
- Open where the moment begins: a line that says where we are or what is about to happen, and that makes sense
  without the phrase before it. The pull comes from starting at a lively spot and from hook_text - the on-screen
  title of this part (the place, the activity, the day) - not from a line taken out of its place.
- Keep what makes it feel real: reactions, small surprises, opinions, the atmosphere, a joke. Cut dead air,
  fiddling with the camera, words to somebody else that add nothing (asking for a bag, taking a call), repetitions
  and phrases that trail off unfinished.
- End on a phrase that closes the moment - a feeling, a verdict, a look ahead - not in the middle of a thought
  and not on a line said to somebody else.
- When several clips are asked for, each clip is a different part of the video, in the order things happened
  (part 1, part 2 ...), and a phrase belongs to one clip only.
""" + _COMMON + """- cta_text invites the viewer to follow for more. Only when the clip shows something that is for sale may it say
  where to get it instead.
- Hashtags: 3-6, Thai or English, about the place, the activity or the topic; no '#fyp' spam lists.
""" + _PRODUCTS

STORY_SYSTEM = _EDITOR + """Cut it into short STORYTELLING clips: each clip tells one complete story that people watch to the end.

Rules:
- A story has an opening that makes the viewer need to know what happens; the setup (who, where, what was
  wanted); the trouble or the turning point; how it came out; and what it means (a lesson, a punchline, a
  feeling). Every clip has all of these, however short. A talk that is no story yet - a product review, say - is
  told as one: the problem, the discovery, the try, the result.
- The opening is 1-2 phrases, played first. They may be taken from later in the talk - a striking line, the moment
  just before the turn, a question - but never the outcome itself: the clip must still END on how it came out and
  what it means. When the talk already begins with such a line, simply start there.
- After the opening, keep the phrases in the order they were told. Do not shuffle the story.
- Keep what the story needs, and the details that make it vivid: names, numbers, what was said, how it felt. Cut
  side remarks that lead nowhere, greetings, repetitions and phrases that trail off unfinished.
- hook_text is the on-screen line of the first seconds: the question the story answers, or its most striking fact.
  It must not give the ending away.
- When several clips are asked for, each clip is a different complete story (or a chapter that stands on its own);
  avoid reusing phrases across clips. Rather make fewer clips than cut one story in half.
""" + _COMMON + """- cta_text asks for a reaction: a comment, a follow for the next story. Only when the story is about something
  that is for sale may it say where to get it instead.
- Hashtags: 3-6, Thai or English, about what the story is about; no '#fyp' spam lists.
""" + _PRODUCTS

SYSTEMS = {"sell": SYSTEM, "vlog": VLOG_SYSTEM, "story": STORY_SYSTEM}

# The task itself (the user turn) of those two; {n} clips of {lo}-{hi} seconds
_TASKS = {
    "vlog": ("Make {n} vlog clip(s), each {lo}-{hi} seconds long. Every clip keeps its phrases in the order they "
             "were spoken. If the video does not hold that many parts worth watching, make fewer clips.\n"),
    "story": ("Make {n} storytelling clip(s), each {lo}-{hi} seconds long. Every clip: an opening of 1-2 phrases, "
              "then the story in the order it was told, ending on how it came out. If the talk does not hold that "
              "many complete stories, make fewer clips.\n"),
}

# What the fields of the answer mean in those two (the selling style reads them as TOOL says)
_SUBJECT = "What the video is about, in a few Thai words (the product's name when the video presents one product)"
_FOR_SALE = ("The things the speaker offers for sale or tells the viewer to buy, in the order they appear - one entry "
             "per product. An empty list when nothing is for sale.")
_CLIP_PRODUCT = ("Only when this whole clip is about ONE product of the products list: its name exactly as written "
                 "there. Otherwise an empty string.")
_KEYWORDS = "2-6 words to highlight in subtitles (names, places, numbers, the words that carry the feeling)"
_POST_TITLE = ("Public title of the post (YouTube Shorts title) in Thai, max 60 characters: makes people want to "
               "watch; no hashtags")
_PRICE = ("The price the viewer would pay, exactly as spoken, e.g. '590 บาท'. Never what the speaker paid for it. "
          "Empty string when no selling price was said. Never guess.")
_FIRST_ID = "id of the first phrase of the stretch where this product is shown and talked about"
_LAST_ID = "id of the last phrase of that stretch (a recap later in the video does not count)"
_TOOL_WORDS = {
    "vlog": {
        "tool": "Submit the short vlog clips cut from the video.",
        "angle": "Which part of the video this clip is, in a few Thai words, e.g. เดินตลาดเช้า, ลองชิมร้านดัง",
        "hook_text": "On-screen title shown in the first 3 s: where we are / what this part is, max ~30 Thai chars",
        "phrases": "Phrases in PLAY order, which is the order they were spoken.",
        "cta_text": "End-screen line, max ~25 Thai chars: an invitation to follow for more",
        "caption": "Post caption in Thai, 1-3 sentences, in the speaker's own casual voice",
    },
    "story": {
        "tool": "Submit the short storytelling clips cut from the video.",
        "angle": "What the story is about, in a few Thai words, e.g. บทเรียนจากการโดนโกง",
        "hook_text": ("On-screen line shown in the first 3 s: the question the story answers or its most striking "
                      "fact, max ~30 Thai chars. Never the ending."),
        "phrases": "Phrases in PLAY order: the opening (1-2 phrases) first, then the story in the order it was told.",
        "cta_text": "End-screen line, max ~25 Thai chars: asks for a comment or a follow",
        "caption": "Post caption in Thai, 1-3 sentences that make people curious without giving the ending away",
    },
}


def clip_tool(mode):
    """The submit_clips tool with its fields described for the cutting style `mode`."""
    mode = mode_of(mode)
    if mode == "sell":
        return TOOL
    words = _TOOL_WORDS[mode]
    tool = copy.deepcopy(TOOL)
    tool["description"] = words["tool"]
    top = tool["input_schema"]["properties"]
    top["product"]["description"] = _SUBJECT
    top["products"]["description"] = _FOR_SALE
    item = top["products"]["items"]["properties"]
    item["price"]["description"] = _PRICE
    item["first_id"]["description"] = _FIRST_ID
    item["last_id"]["description"] = _LAST_ID
    clip = top["clips"]["items"]["properties"]
    clip["product"]["description"] = _CLIP_PRODUCT
    clip["keywords"]["description"] = _KEYWORDS
    clip["post_title"]["description"] = _POST_TITLE
    for field in ("angle", "hook_text", "phrases", "cta_text", "caption"):
        clip[field]["description"] = words[field]
    return tool


def in_order(clips, by_id, mode):
    """What a cutting style promises about the order of a clip's phrases, made sure of whatever Claude sent:

    "vlog"  - every clip plays in the order it was spoken, and the clips come in the order of the video;
    "story" - the opening, at most two phrases, may come from later in the talk; after it the story runs in the
              order it was told. (An opening is a start that lies later than what follows it; a clip that
              simply begins at the beginning has none and plays in the order it was told from its first phrase.)
    The selling style promises nothing of the kind: its clips stay as they are.

    Changes `clips` in place. Returns how many clips got another order."""
    mode = mode_of(mode)
    if mode == "sell":
        return 0

    def when(ph):
        return by_id[ph["id"]]["s"], by_id[ph["id"]]["e"]

    moved = 0
    for c in clips:
        was = c["phrases"]
        now = sorted(was, key=when)
        if mode == "story":
            for k in (2, 1):
                head, rest = was[:k], sorted(was[k:], key=when)
                if rest and head == sorted(head, key=when) and when(head[0]) > when(rest[0]):
                    now = head + rest
                    break
        if any(a is not b for a, b in zip(now, was)):
            c["phrases"] = now
            moved += 1
    if mode == "vlog":
        clips.sort(key=lambda c: when(c["phrases"][0]))
    return moved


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
                 plain_under_s=PLAIN_UNDER_S, mode="sell"):
    """Let Claude cut the clips of a video in the cutting style `mode` (see the top of this file).
    Returns {"product", "clips", "products"}; a clip that was not cut to sell says so in its "mode"."""
    mode = mode_of(mode)
    lines = "\n".join(f"[{p['id']}] {p['s']:.1f}-{p['e']:.1f}s ({p['e'] - p['s']:.1f}s) {p['text']}" for p in phrases)
    if mode != "sell":
        return _select_other(mode, phrases, lines, n_clips, min_s, max_s, context, model, log, syllables,
                             glossary_note)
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


# what the program put right itself in a clip's order, in words for the user ({n} = how many clips)
ORDER_NOTES = {"vlog": "จัดลำดับประโยคใหม่ {n} คลิป ให้เรียงตามเวลาจริงในวิดีโอ (สไตล์ Vlog ไม่สลับประโยค)",
               "story": "จัดลำดับประโยคใหม่ {n} คลิป ให้เรื่องเดินตามลำดับที่เล่า ต่อจากประโยคเปิด "
                        "(สไตล์ Story Telling สลับได้เฉพาะประโยคเปิด)"}


def other_task(mode, n_clips, min_s, max_s, context, syllables=6, glossary_note="", lines=""):
    """The user turn that asks for vlog or storytelling clips (the selling style's is in select_clips)."""
    return (
        f"Context from the creator (may be empty): {context or '-'}\n\n"
        + _TASKS[mode].format(n=n_clips, lo=min_s, hi=max_s)
        + f"Subtitle lines: about {syllables} Thai syllables each.\n"
        + (glossary_note + "\n" if glossary_note else "")
        + f"\nTranscript phrases:\n{lines}"
    )


def _select_other(mode, phrases, lines, n_clips, min_s, max_s, context, model, log, syllables, glossary_note):
    """select_clips for the vlog and the storytelling style. No clip per product here and no 30-second rule: those
    belong to selling. The clips come back in the order their style promises (in_order) and say which style cut
    them."""
    name = MODE_NAMES[mode]
    log(f"ส่งบทพูด {len(phrases)} ท่อนให้ Claude ตัดแบบ {name}…")
    data = _ask(anthropic.Anthropic(), model,
                other_task(mode, n_clips, min_s, max_s, context, syllables, glossary_note, lines), log,
                system=SYSTEMS[mode], tool=clip_tool(mode))
    by_id = {p["id"]: p for p in phrases}
    clips = _clean_clips(data, by_id, syllables)
    products = clean_products(data.get("products"), by_id)
    moved = in_order(clips, by_id, mode)
    for c in clips:
        c["mode"] = mode
    log(f"Claude ตัดได้ {len(clips)} คลิปแบบ {name}: "
        + ", ".join(f"{c.get('title', '')} ({c['duration']}s)" for c in clips))
    if moved:
        log(ORDER_NOTES[mode].format(n=moved))
    if products:
        log(f"พบสินค้า {len(products)} รายการ: " + ", ".join(
            p["name"] + (f" ({p['price']})" if p["price"] else "") for p in products))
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

# Other openings for a vlog clip and for a storytelling clip: what stops the scroll there is not a price
_HOOK_HEAD = """You are a senior short-form video editor for Thai creators (TikTok, Reels, Shorts).
You receive the transcript of a talking video split into numbered phrases with timestamps, and ONE finished %s
cut from it. Write alternative OPENINGS for A/B testing. Everything after the opening stays as it is.

Rules:
"""
_HOOK_TAIL = """- The opening must be a complete thought on its own and lead naturally into the rest of the clip.
- The versions must differ from the current opening and from each other in hook TYPE, not just in wording.
- Prefer short opening phrases (under about 4 seconds each).
- hook_text is the on-screen label of the first seconds: punchy, max ~30 Thai characters.
- Never invent anything that was not said. Subtitle text corrects spelling only.
- Subtitle line breaks: put ' | ' between on-screen lines, at natural Thai phrase boundaries."""
HOOK_SYSTEMS = {
    "sell": HOOK_SYSTEM,
    "vlog": _HOOK_HEAD % "vlog clip (its phrases play in the order they were spoken)" + """\
- Each version opens with 1-2 phrases played first as a teaser, before the clip runs in its real order: the best
  reaction, the most surprising sight, a question, a number. Take them from this clip or from the same part of
  the transcript, so that the viewer wants to see how we got there.
""" + _HOOK_TAIL,
    "story": _HOOK_HEAD % "storytelling clip (an opening, then the story in the order it was told)" + """\
- Each version opens with 1-2 phrases that make the viewer need to know what happens: a striking line, the moment
  just before the turning point, a question, a surprising fact. Take them from the story, inside or outside the
  clip.
- Never open with the outcome: the last phrase of the clip - how it came out, what it means - stays at the end.
""" + _HOOK_TAIL,
}
# the kinds of opening that are named as examples to each style
_HOOK_KINDS = {"vlog": "Hook type in 1-3 Thai words, e.g. รีแอคชัน, คำถาม, ภาพเด็ด, ตัวเลข",
               "story": "Hook type in 1-3 Thai words, e.g. คำถาม, จุดพลิก, ประโยคเด็ด, ข้อเท็จจริง"}


def hook_tool(mode):
    """The submit_hooks tool with the kinds of opening that suit the cutting style `mode` as its examples."""
    mode = mode_of(mode)
    if mode == "sell":
        return HOOK_TOOL
    tool = copy.deepcopy(HOOK_TOOL)
    tool["input_schema"]["properties"]["variants"]["items"]["properties"]["style"]["description"] = _HOOK_KINDS[mode]
    return tool


def propose_hooks(phrases, clip, n, context, model, log=print, syllables=6, glossary_note="", mode=None):
    """Ask Claude for `n` different openings of one clip, of the kind its cutting style opens with (`mode`; None =
    the style the clip was cut in). Returns the usable ones:
    [{"style", "hook_text", "opening": [{"id", "text"}], "post_title"}]. An opening that gives a story's ending
    away - the last phrase of a storytelling clip, played first - is not usable."""
    mode = mode_of(clip if mode is None else mode)
    by_id = {p["id"]: p for p in phrases}
    lines = "\n".join(f"[{p['id']}] {p['s']:.1f}-{p['e']:.1f}s ({p['e'] - p['s']:.1f}s) {p['text']}" for p in phrases)
    now = "\n".join(f"  [{ph.get('id', '-')}] {ph.get('text', '')}" for ph in clip.get("phrases", []))
    whose = "Product context from the seller" if mode == "sell" else "Context from the creator"
    user = (
        f"{whose} (may be empty): {context or '-'}\n\n"
        f"Transcript phrases:\n{lines}\n\n"
        f"The clip as it is now (phrases in play order):\n{now}\n"
        f"Its on-screen hook now: {clip.get('hook_text') or '-'}\n\n"
        f"Write {n} alternative opening(s). Subtitle lines: about {syllables} Thai syllables each.\n"
        + (glossary_note + "\n" if glossary_note else "")
    )
    data = _ask(anthropic.Anthropic(), model, user, log, system=HOOK_SYSTEMS[mode], tool=hook_tool(mode),
                key="variants")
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
        if mode == "story" and len(current) > 1 and current[-1] in ids:
            continue  # the ending played first: the story would have nothing left to wait for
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
