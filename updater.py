"""Self-update from GitHub: check VERSION, download the repo zip, copy code over, reinstall packages if needed, restart.

Never touched: .env, settings.json, outputs/, cache/, .venv/, run.bat (it is running), and existing files in fonts/ and sfx/.
Restart works by exiting with code 42; run.bat relaunches the app when it sees that code.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile

from config import APP_DIR

RESTART_CODE = 42
SKIP_TOP = {".env", "settings.json", "outputs", "cache", ".venv", "run.bat", ".git"}
KEEP_EXISTING = {"fonts", "sfx"}  # add new files, never overwrite the user's


def local_version():
    try:
        with open(os.path.join(APP_DIR, "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "0"


def _vt(v):
    return tuple(int(x) if x.isdigit() else 0 for x in v.strip().lstrip("v").split("."))


def _get(url, raw=True):
    headers = {"User-Agent": "AutoClip-updater"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if raw:
        headers["Accept"] = "application/vnd.github.raw"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def _api(cfg, path):
    return f"https://api.github.com/repos/{cfg['update_repo']}/{path}"


def check(cfg):
    """Return (has_update, local, remote, changelog_text)."""
    ref = cfg.get("update_branch", "main")
    remote = _get(_api(cfg, f"contents/VERSION?ref={ref}")).decode("utf-8").strip()
    try:
        changelog = _get(_api(cfg, f"contents/CHANGELOG.md?ref={ref}")).decode("utf-8")
    except Exception:
        changelog = ""
    loc = local_version()
    return _vt(remote) > _vt(loc), loc, remote, changelog


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def apply(cfg, log=print):
    ref = cfg.get("update_branch", "main")
    log("กำลังดาวน์โหลดเวอร์ชันใหม่…")
    data = _get(_api(cfg, f"zipball/{ref}"), raw=False)
    old_req = _read(os.path.join(APP_DIR, "requirements.txt"))

    with tempfile.TemporaryDirectory() as tmp:
        zipfile.ZipFile(io.BytesIO(data)).extractall(tmp)
        roots = [d for d in os.listdir(tmp) if os.path.isdir(os.path.join(tmp, d))]
        if len(roots) != 1 or not os.path.exists(os.path.join(tmp, roots[0], "app.py")):
            raise RuntimeError("ไฟล์อัปเดตไม่ถูกต้อง")
        root = os.path.join(tmp, roots[0])
        changed = 0
        for dirpath, dirnames, filenames in os.walk(root):
            rel_dir = os.path.relpath(dirpath, root)
            top = rel_dir.split(os.sep)[0] if rel_dir != "." else None
            if top in SKIP_TOP:
                dirnames[:] = []
                continue
            for fn in filenames:
                rel = os.path.normpath(os.path.join(rel_dir, fn))
                if rel.split(os.sep)[0] in SKIP_TOP:
                    continue
                dst = os.path.join(APP_DIR, rel)
                if top in KEEP_EXISTING and os.path.exists(dst):
                    continue
                src = os.path.join(dirpath, fn)
                if _read(dst) == _read(src):
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
                changed += 1
        log(f"อัปเดตไฟล์ {changed} ไฟล์")

    if _read(os.path.join(APP_DIR, "requirements.txt")) != old_req:
        log("มีแพ็กเกจใหม่ → กำลังติดตั้ง (อาจใช้เวลาสักครู่)…")
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-r", os.path.join(APP_DIR, "requirements.txt")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise RuntimeError("ติดตั้งแพ็กเกจไม่สำเร็จ:\n" + r.stderr[-1500:])
        log("ติดตั้งแพ็กเกจเสร็จ")
    log(f"อัปเดตเป็นเวอร์ชัน {local_version()} แล้ว")


def restart_soon(delay=1.5):
    """Exit with RESTART_CODE so run.bat relaunches the app (the browser tab just needs a refresh)."""
    os.makedirs(os.path.join(APP_DIR, "cache"), exist_ok=True)
    with open(os.path.join(APP_DIR, "cache", ".restarting"), "w") as f:
        json.dump({"restart": True}, f)
    threading.Timer(delay, lambda: os._exit(RESTART_CODE)).start()


def consume_restart_flag():
    path = os.path.join(APP_DIR, "cache", ".restarting")
    if os.path.exists(path):
        os.remove(path)
        return True
    return False
