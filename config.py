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
    # Subtitles. Windows ships "Leelawadee UI"; drop any .ttf (e.g. Kanit-Bold) into fonts/ and put its name here.
    "font": "Leelawadee UI",
    "caption_size": 86,
    "caption_syllables": 6,      # max Thai syllables per subtitle line
    "caption_pos_pct": 25,       # subtitle height from the bottom, % of the frame
    "font_color": "#FFFFFF",
    "outline_color": "#000000",
    "outline_width": 7,
    "highlight_color": "#FFE500",  # keyword color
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


STYLE_KEYS = ["caption_size", "caption_syllables", "caption_pos_pct", "font_color",
              "outline_color", "outline_width", "highlight_color"]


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
