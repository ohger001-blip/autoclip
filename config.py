"""Settings: defaults, overridden by settings.json and .env (ANTHROPIC_API_KEY)."""
import json
import os

APP_DIR = os.path.dirname(os.path.abspath(__file__))

DEFAULTS = {
    # Speech-to-text (faster-whisper)
    "whisper_model": "large-v3",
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
    # Hook label (top, first seconds) and CTA label (end)
    "hook_enabled": True, "hook_style": "box", "hook_size": 74, "hook_text_color": "#000000",
    "hook_box_color": "#FFE500", "hook_opacity": 100, "hook_pos_pct": 13, "hook_duration": 3.0, "hook_anim": "fade",
    # Sound effects per event: a built-in name (see sfx.LABELS), a file name in sfx/, "random" or "none"
    "sfx_level": 100, "sfx_open": "whoosh_fast", "sfx_cut": "whoosh_soft", "sfx_keyword": "pop",
    "sfx_price": "cash", "sfx_cta": "ding", "sfx_typing": "typing",
    "cta_enabled": True, "cta_style": "box", "cta_size": 70, "cta_text_color": "#FFFFFF",
    "cta_box_color": "#EE2A2A", "cta_opacity": 100, "cta_pos_pct": 40, "cta_duration": 3.0, "cta_anim": "pop",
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
    # Filler words removed even if Claude kept them
    "fillers": ["เอ่อ", "อ่า", "อืม", "อึม", "เอิ่ม", "อ้า", "เออ"],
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


def load_settings():
    cfg = dict(DEFAULTS)
    path = os.path.join(APP_DIR, "settings.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    load_env()
    return cfg


STYLE_KEYS = ["font", "caption_size", "caption_syllables", "caption_pos_pct", "font_color", "outline_color",
              "outline_width", "highlight_color", "text_style", "bg_opacity", "animation", "keyword_fx",
              "active_word", "active_color",
              "hook_enabled", "hook_style", "hook_size", "hook_text_color", "hook_box_color", "hook_opacity",
              "hook_pos_pct", "hook_duration", "hook_anim",
              "cta_enabled", "cta_style", "cta_size", "cta_text_color", "cta_box_color", "cta_opacity",
              "cta_pos_pct", "cta_duration", "cta_anim",
              "sfx_level", "sfx_open", "sfx_cut", "sfx_keyword", "sfx_price", "sfx_cta", "sfx_typing"]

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


def save_settings(updates):
    """Persist UI style choices to settings.json so they load next time."""
    path = os.path.join(APP_DIR, "settings.json")
    data = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    data.update(updates)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
