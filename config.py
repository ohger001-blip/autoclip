"""Settings: defaults, overridden by settings.json and .env (ANTHROPIC_API_KEY)."""
import json
import os
import shutil
import threading
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
_save_lock = threading.Lock()

DEFAULTS = {
    # Speech-to-text (faster-whisper)
    "whisper_model": "large-v3",
    # Load the speech model while the program starts (it then holds about 3 GB of graphics memory all the time);
    # False = load it when the first analysis starts, as before
    "whisper_preload": True,
    # Claude model used to pick highlights + fix subtitle text
    "claude_model": "claude-sonnet-5-5",
    # Output
    "width": 1080,
    "height": 1920,
    "fps": 30,
    # Subtitles. Bundled fonts (fonts/): Kanit, Prompt, Mitr, Chakra Petch, Bai Jamjuree. Windows also has "Leelawadee UI".
    "font": "Kanit",
    "caption_size": 86,
    "caption_syllables": 6,      # max Thai syllables per subtitle line
    "caption_pos_pct": 25,       # subtitle height from the bottom, % of the frame
    "font_color": "#FFFFFF",
    "outline_color": "#000000",
    "outline_width": 7,
    "highlight_color": "#FFE500",  # keyword color
    "text_style": "outline",     # outline | box | glow | shadow
    "bg_opacity": 70,            # box / shadow opacity %
    "animation": "pop",          # none | pop | bounce | slide | fade | zoom | type
    "keyword_fx": "color_pop",   # none | color | color_big | color_pop
    "active_word": False,        # highlight the word being spoken
    "active_color": "#3DFF6E",
    "caption_timing": "word",    # word = follow the spoken words (Whisper timestamps) | even = by syllable count
    # Hook label (top, first seconds) and CTA label (end). Same options as the subtitles.
    # *_font "" = same font as the subtitles; *_style: outline | box | glow | shadow
    "hook_enabled": True, "hook_font": "", "hook_size": 74, "hook_anim": "fade", "hook_style": "box",
    "hook_text_color": "#000000", "hook_box_color": "#FFE500", "hook_highlight_color": "#E5262B",
    "hook_outline_width": 6, "hook_opacity": 100, "hook_keyword_fx": "none",
    "hook_pos_pct": 13, "hook_duration": 3.0,
    "cta_enabled": True, "cta_font": "", "cta_size": 70, "cta_anim": "pop", "cta_style": "box",
    "cta_text_color": "#FFFFFF", "cta_box_color": "#EE2A2A", "cta_highlight_color": "#FFE500",
    "cta_outline_width": 6, "cta_opacity": 100, "cta_keyword_fx": "none",
    "cta_pos_pct": 40, "cta_duration": 3.0,
    # Tab ①: how many clips an analysis asks for and how long a clip may be. Kept as set last, so the next start
    # shows them again - and a video that comes in through the watched folder is cut with them (see clip_plan)
    "clip_count": 1, "clip_min_s": 20, "clip_max_s": 45,
    # Tab ①, the tick box beside them: a video that shows several products gets a clip for every product, without
    # anybody asking for it in tab ② (and so does a video from the watched folder). None = not chosen yet, which
    # counts as yes - see split_wanted
    "clip_split": None,
    # Tab ①, the choice above the button: the cutting style - what kind of clip an analysis makes. "sell" = a clip
    # that sells a product (the strongest line first; what the program always did), "vlog" = the viewer comes along
    # (everything in the order it happened), "story" = one story told to its end (see highlight.py). A video from
    # the watched folder is cut in the same style (clip_mode)
    "clip_mode": "sell",
    # The number of clips and their length for the two other styles: every style keeps its own (clip_plan)
    "vlog_count": 1, "vlog_min_s": 30, "vlog_max_s": 60,
    "story_count": 1, "story_min_s": 40, "story_max_s": 90,
    # Hot folder (e.g. one synced with Google Drive): videos dropped there are cut and rendered on their own, the
    # way tab ① is set (clip_mode, clip_plan, split_wanted)
    "watch_folder": "", "watch_on": False, "watch_awake": True,
    # Inserts: product pictures / B-roll shown over the talking head on chosen subtitle rows (the voice goes on)
    "media_mode": "full",        # full = cut to the picture | card = floating card, the speaker stays visible
    "media_fit": "auto",         # full screen: auto | cover (crop to fill) | contain (whole picture on a blurred copy)
    "media_zoom": True,          # slow push-in on still pictures
    "media_card_pos": 38,        # card centre, % from the top
    "media_card_size": 80,       # card width, % of the frame
    # Sound effects per event: a built-in name (see sfx.LABELS), a file name in sfx/, "random" or "none"
    "sfx_level": 100, "sfx_open": "whoosh_fast", "sfx_cut": "whoosh_soft", "sfx_keyword": "pop",
    "sfx_price": "cash", "sfx_cta": "ding", "sfx_typing": "typing", "sfx_media": "camera",
    # Zoom (1.0 = none). Alternating zoom hides jump cuts; punch zoom marks keyword lines.
    "zoom_alt": 1.08,
    "zoom_punch": 1.16,
    # Audio
    "loudness_lufs": -14,
    "music_volume": 0.10,
    "sfx_volume": 0.55,
    # Self-update source (GitHub "owner/repo"). Private repo: put GITHUB_TOKEN=... in .env
    "update_repo": "ohger001-blip/autoclip",
    "update_branch": "main",
    "auto_update": True,
    # Show the program in a window of its own (Microsoft Edge in app mode) instead of a tab of the usual browser,
    # which gets closed by accident. False = a tab of the default browser, as before
    "own_window": True,
    # Filler words cut out of the sound even if Claude kept them. เออ / อ่า / อ้า are also real words: those are
    # cut only where the subtitle text no longer has them (see render.find_fillers).
    "fillers": ["เอ่อ", "อ่า", "อืม", "อึม", "เอิ่ม", "อ้า", "เออ"],
    # Cut every phrase from where the voice really starts: the smack of the lips, the breath or the dead air
    # before the first word is left out (measured from the sound, see timeline.ensure_onsets). False = as before
    "trim_mouth": True,
    # A product that is talked about for less than this many seconds is not cut into a highlight: its clip is the
    # whole talk, in the order it was spoken (see highlight.plain_short). The seconds are those of the speech,
    # i.e. the length the clip gets; the pauses between the sentences do not count. 0 = always pick a highlight
    "plain_under_s": 30,
    # Tab ②: words the speech-to-text gave a lower probability than this get a red background (0 = never)
    "unsure_below": 0.6,
    # The Excel stock list (stock.py). "" = outputs/รายการสินค้า.xlsx; else a folder (e.g. one that Google Drive
    # keeps in sync, to read the list on the phone) or a full .xlsx path. More lists (made in tab ②) live in the
    # same folder
    "stock_file": "",
    # The list the products were saved into last (a file name in that folder): what the next work is offered
    # first. Written by the program
    "stock_last": "",
}


def load_env():
    path = os.path.join(APP_DIR, ".env")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"'))


def _read_json(path):
    """A JSON file as it is on disk. Windows refuses to open a file for an instant while another part of the
    program swaps a new version in (a save from the screen while the folder watcher reads, say), and a save that
    had to fall back to copying can be met half-written: wait a moment and look again instead of failing."""
    for left in range(11, -1, -1):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (PermissionError, ValueError):
            if not left:
                raise
            time.sleep(0.03)


def plain_under(cfg):
    """The setting "plain_under_s" in seconds: a product that is talked about for less is not cut into a highlight.
    0 when the rule is switched off or the setting is no usable number."""
    import math

    try:
        v = float(cfg.get("plain_under_s") or 0)
    except (TypeError, ValueError):
        return 0.0
    return v if math.isfinite(v) and v > 0 else 0.0


# The sliders of tab ①: (lowest, highest) number of clips, shortest clip and longest clip in seconds
CLIP_COUNT = (1, 12)
CLIP_MIN_S = (10, 90)
CLIP_MAX_S = (15, 120)


# The cutting styles, in the order the screen offers them, and what the screen calls them
CLIP_MODES = ("sell", "vlog", "story")
MODE_NAMES = {"sell": "ขายของ", "vlog": "Vlog", "story": "Story Telling"}
# a few words about each: what the style does with a video - shown wherever the style is chosen (PC and phone)
MODE_WORDS = {"sell": "เปิดด้วยประโยคเด็ด ชวนกดตะกร้า", "vlog": "พาไปดูตามเหตุการณ์จริง",
              "story": "เล่าเป็นเรื่องให้อยากดูจนจบ"}
# the settings that hold (clips, shortest clip, longest clip) of each style
PLAN_KEYS = {"sell": ("clip_count", "clip_min_s", "clip_max_s"),
             "vlog": ("vlog_count", "vlog_min_s", "vlog_max_s"),
             "story": ("story_count", "story_min_s", "story_max_s")}


def mode_of(thing):
    """The cutting style of a work or of a clip (its "mode"), or the style a name stands for. What has none -
    every work from before v1.28, and every clip that was cut for one product - was cut to sell."""
    m = thing.get("mode") if isinstance(thing, dict) else thing
    return m if isinstance(m, str) and m in CLIP_MODES else "sell"


def clip_mode(cfg):
    """The cutting style chosen in tab ① (the setting "clip_mode"); what is no style counts as selling."""
    return mode_of(cfg.get("clip_mode"))


def style_name(mode):
    """A cutting style as it is named inside a sentence: "สไตล์ขายของ", "สไตล์ Vlog", "สไตล์ Story Telling"."""
    name = MODE_NAMES[mode_of(mode)]
    return "สไตล์" + ("" if name[:1] > "z" else " ") + name


def clip_plan(cfg, mode=None):
    """(clips, shortest, longest): how many clips an analysis asks for and how long they may be, as set in tab ①
    for the cutting style `mode` (None = the style that is chosen there). Whole numbers inside the limits of the
    sliders, the shorter length first; a setting that is no usable number counts as its default."""
    import math

    def num(key, lo, hi):
        try:
            v = float(cfg.get(key))
            if not math.isfinite(v):
                raise ValueError
        except (TypeError, ValueError):
            v = DEFAULTS[key]
        return int(min(max(round(v), lo), hi))

    count, shortest, longest = PLAN_KEYS[clip_mode(cfg) if mode is None else mode_of(mode)]
    lo, hi = sorted((num(shortest, *CLIP_MIN_S), num(longest, *CLIP_MAX_S)))
    return num(count, *CLIP_COUNT), lo, hi


def split_wanted(cfg):
    """Does a video that shows several products get a clip for every product by itself? The tick box of tab ①
    ("clip_split"); a video from the watched folder follows it too. Where it was never set, what v1.26.0's tick box
    for the folder alone said ("watch_split") stands - and without that, yes. (It is asked for clips that sell:
    the other cutting styles do not cut by product - see splits.)"""
    v = cfg.get("clip_split")
    if v is None:
        v = cfg.get("watch_split", True)
    return bool(v)


def splits(cfg, mode=None):
    """Will an analysis in the cutting style `mode` (None = the one chosen in tab ①) cut a clip for every product
    by itself? Only the selling style does, and only while its tick box says so: a vlog follows the day and a
    story follows its plot, whatever products come up on the way."""
    return (clip_mode(cfg) if mode is None else mode_of(mode)) == "sell" and split_wanted(cfg)


def plan_words(cfg, short=False, mode=None):
    """How many clips a video is cut into and how long they are, in a few words for the screen (for the cutting
    style `mode`; None = the one chosen in tab ①): part of the line in tab ⑥ and - `short`, the seconds
    abbreviated, so that it stays on one line in a column of a 1366px window - the heading of the box in tab ①."""
    mode = clip_mode(cfg) if mode is None else mode_of(mode)
    n, lo, hi = clip_plan(cfg, mode)
    span = f"ยาว {lo}–{hi} {'วิ' if short else 'วินาที'}"
    if not splits(cfg, mode):
        return f"{n} คลิป {span}"
    # a clip for every product: the number of clips then counts for a video that shows one product only - and
    # with 1 it says nothing new (one product, one clip)
    one = f" (วิดีโอสินค้าเดียว {n} คลิป)" if n > 1 else ""
    return f"สินค้าละคลิป{one} {span}"


def cut_words(cfg, short=False):
    """The cutting style that is chosen and its numbers in one line, e.g. "สไตล์ Vlog · 1 คลิป ยาว 30–60 วินาที":
    how a video that comes in without the screen is cut."""
    return f"{style_name(clip_mode(cfg))} · {plan_words(cfg, short)}"


def load_settings():
    cfg = dict(DEFAULTS)
    path = os.path.join(APP_DIR, "settings.json")
    if os.path.exists(path):
        cfg.update(_read_json(path))
    load_env()
    return cfg


# Settings of one label, without the hook_/cta_ prefix (also the order of the label template updates)
LABEL_KEYS = ["enabled", "font", "size", "anim", "style", "text_color", "box_color", "highlight_color",
              "outline_width", "opacity", "keyword_fx", "pos_pct", "duration"]

STYLE_KEYS = (["font", "caption_size", "caption_syllables", "caption_pos_pct", "font_color", "outline_color",
               "outline_width", "highlight_color", "text_style", "bg_opacity", "animation", "keyword_fx",
               "active_word", "active_color", "caption_timing"]
              + [f"{p}_{k}" for p in ("hook", "cta") for k in LABEL_KEYS]
              + ["media_mode", "media_fit", "media_zoom", "media_card_pos", "media_card_size"]
              + ["sfx_level", "sfx_open", "sfx_cut", "sfx_keyword", "sfx_price", "sfx_cta", "sfx_typing", "sfx_media"])

FONTS = ["Kanit", "Prompt", "Mitr", "Chakra Petch", "Bai Jamjuree", "Leelawadee UI"]

# Ready-made looks (like CapCut presets). Picking one fills the style controls; everything stays adjustable.
TEMPLATES = {
    "ป๊อปคลาสสิก": dict(font="Kanit", caption_size=86, font_color="#FFFFFF", outline_color="#000000", outline_width=7,
                         text_style="outline", bg_opacity=70, animation="pop", keyword_fx="color_pop",
                         highlight_color="#FFE500", active_word=False, active_color="#FFE500"),
    "ไฮไลท์ทีละคำ": dict(font="Kanit", caption_size=92, font_color="#FFFFFF", outline_color="#000000", outline_width=9,
                         text_style="outline", bg_opacity=70, animation="bounce", keyword_fx="color_big",
                         highlight_color="#FFE500", active_word=True, active_color="#3DFF6E"),
    "กล่องดำมินิมอล": dict(font="Prompt", caption_size=72, font_color="#FFFFFF", outline_color="#000000", outline_width=0,
                          text_style="box", bg_opacity=65, animation="slide", keyword_fx="color",
                          highlight_color="#FFD43B", active_word=False, active_color="#FFD43B"),
    "กล่องเหลืองจัดจ้าน": dict(font="Kanit", caption_size=84, font_color="#111111", outline_color="#FFE500",
                              outline_width=0, text_style="box", bg_opacity=100, animation="bounce",
                              keyword_fx="color", highlight_color="#E5262B", active_word=True,
                              active_color="#E5262B"),
    "นีออน": dict(font="Chakra Petch", caption_size=88, font_color="#FFFFFF", outline_color="#00E5FF", outline_width=6,
                  text_style="glow", bg_opacity=70, animation="zoom", keyword_fx="color_big",
                  highlight_color="#FF3DF2", active_word=True, active_color="#FF3DF2"),
    "พิมพ์ดีด": dict(font="Mitr", caption_size=80, font_color="#FFFFFF", outline_color="#000000", outline_width=6,
                     text_style="outline", bg_opacity=70, animation="type", keyword_fx="color",
                     highlight_color="#FFE500", active_word=False, active_color="#FFE500"),
    "เงานุ่ม": dict(font="Bai Jamjuree", caption_size=84, font_color="#FFFFFF", outline_color="#000000", outline_width=0,
                    text_style="shadow", bg_opacity=60, animation="fade", keyword_fx="color_big",
                    highlight_color="#7CFFCB", active_word=False, active_color="#7CFFCB"),
}

# Looks for the hook / CTA labels (keys as in LABEL_KEYS). On/off, position and duration are left as they are.
LABEL_TEMPLATES = {
    "กล่องเหลือง": dict(style="box", font="Kanit", size=74, text_color="#000000", box_color="#FFE500", opacity=100,
                         outline_width=6, anim="fade", keyword_fx="color", highlight_color="#E5262B"),
    "กล่องแดง": dict(style="box", font="Kanit", size=70, text_color="#FFFFFF", box_color="#EE2A2A", opacity=100,
                      outline_width=6, anim="pop", keyword_fx="color", highlight_color="#FFE500"),
    "กล่องดำโปร่ง": dict(style="box", font="Prompt", size=66, text_color="#FFFFFF", box_color="#000000", opacity=60,
                         outline_width=6, anim="slide", keyword_fx="color", highlight_color="#FFD43B"),
    "กล่องขาว": dict(style="box", font="Prompt", size=66, text_color="#111111", box_color="#FFFFFF", opacity=100,
                      outline_width=6, anim="fade", keyword_fx="color", highlight_color="#E5262B"),
    "ตัวหนาขอบดำ": dict(style="outline", font="Kanit", size=92, text_color="#FFFFFF", box_color="#000000",
                         opacity=100, outline_width=9, anim="bounce", keyword_fx="color_big",
                         highlight_color="#FFE500"),
    "นีออน": dict(style="glow", font="Chakra Petch", size=86, text_color="#FFFFFF", box_color="#FF3DF2", opacity=100,
                  outline_width=6, anim="zoom", keyword_fx="color", highlight_color="#00E5FF"),
    "เงานุ่ม": dict(style="shadow", font="Bai Jamjuree", size=84, text_color="#FFFFFF", box_color="#000000",
                    opacity=60, outline_width=0, anim="fade", keyword_fx="color_big", highlight_color="#7CFFCB"),
    "พิมพ์ดีด": dict(style="outline", font="Mitr", size=80, text_color="#FFFFFF", box_color="#000000", opacity=100,
                     outline_width=7, anim="type", keyword_fx="color", highlight_color="#FFE500"),
}


def save_settings(updates):
    """Persist UI style choices to settings.json so they load next time."""
    path = os.path.join(APP_DIR, "settings.json")
    with _save_lock:
        data = _read_json(path) if os.path.exists(path) else {}
        data.update(updates)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        for _ in range(20):  # swapped in whole, so a reader never meets half a file
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # Windows: another part of the program is reading the file this instant
                time.sleep(0.05)
        shutil.copyfile(tmp, path)  # the last resort; a reader that meets it half-written looks again (_read_json)
        os.remove(tmp)


# ---------------------------------------------------------------- style profiles
PROFILES = os.path.join(APP_DIR, "profiles.json")  # the user's own file, like settings.json


def load_profiles():
    """Looks saved under a name: {name: {style key: value}}."""
    try:
        with open(PROFILES, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _write_profiles(data):
    tmp = PROFILES + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    for _ in range(8):
        try:
            os.replace(tmp, PROFILES)
            return
        except PermissionError:  # Windows: something else is reading the file this instant
            time.sleep(0.05)
    shutil.copyfile(tmp, PROFILES)
    os.remove(tmp)


def save_profile(name, style):
    """Keep a look (the style settings, keys as in STYLE_KEYS) under `name`; an existing one is replaced."""
    with _save_lock:
        data = load_profiles()
        data[str(name)] = {k: style[k] for k in STYLE_KEYS if style.get(k) is not None}
        _write_profiles(data)


def delete_profile(name):
    with _save_lock:
        data = load_profiles()
        if data.pop(str(name), None) is not None:
            _write_profiles(data)

