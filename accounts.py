"""Connected posting accounts: API credentials and tokens, kept in accounts.json next to the app.

The file stays on this computer (it is not part of updates or of the GitHub repository). Anyone who can read
it can post to the connected accounts, so it should be treated like a password file.
"""
import json
import os

from config import APP_DIR

PATH = os.path.join(APP_DIR, "accounts.json")


def load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def get(section):
    return load().get(section) or {}


def put(section, values):
    """Merge `values` into one section (None removes a key); returns the section."""
    data = load()
    sec = dict(data.get(section) or {})
    for k, v in values.items():
        if v is None:
            sec.pop(k, None)
        else:
            sec[k] = v
    data[section] = sec
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, PATH)
    return sec


def clear(section):
    data = load()
    data.pop(section, None)
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
