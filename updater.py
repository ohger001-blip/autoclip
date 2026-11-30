"""Self-update from GitHub: check VERSION, download the repo zip, copy code over, reinstall packages if needed, restart.

Never touched: .env, settings.json, outputs/, cache/, .venv/, run.bat (it is running), and existing files in fonts/ and sfx/.
Restart works by exiting with code 42; run.bat relaunches the app when it sees that code.
"""
import io
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.error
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


def _contexts():
    """SSL contexts to try, best first: Windows certificate store (truststore), then certifi, then Python default.
    The Windows store also trusts antivirus/company HTTPS inspection and fetches missing intermediate certs."""
    out = []
    try:
        import truststore
        out.append(truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    except Exception:
        pass
    try:
        import certifi
        out.append(ssl.create_default_context(cafile=certifi.where()))
    except Exception:
        pass
    out.append(ssl.create_default_context())
    return out


def _open(req):
    last = None
    for ctx in _contexts():
        try:
            return urllib.request.urlopen(req, timeout=60, context=ctx)
        except urllib.error.URLError as e:
            if not isinstance(getattr(e, "reason", None), ssl.SSLError):
                raise
            last = e
    raise last


def _get(url, raw=True, on_chunk=None):
    headers = {"User-Agent": "AutoClip-updater"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if raw:
        headers["Accept"] = "application/vnd.github.raw"
    req = urllib.request.Request(url, headers=headers)
    with _open(req) as r:
        if not on_chunk:
            return r.read()
        total = int(r.headers.get("Content-Length") or 0)
        buf = bytearray()
        while True:
            chunk = r.read(64 * 1024)
            if not chunk:
                break
            buf += chunk
            on_chunk(len(buf), total)
        return bytes(buf)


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


def apply(cfg, log=print, progress=None):
    progress = progress or (lambda frac, desc="": None)
    ref = cfg.get("update_branch", "main")
    log("กำลังดาวน์โหลดเวอร์ชันใหม่…")
    progress(0.02, "ดาวน์โหลดเวอร์ชันใหม่…")

    def on_chunk(done, total):
        frac = done / total if total else min(done / 500_000, 0.95)
        progress(0.05 + 0.35 * frac, f"ดาวน์โหลด {done / 1024:.0f} KB")

    data = _get(_api(cfg, f"zipball/{ref}"), raw=False, on_chunk=on_chunk)
    progress(0.45, "คัดลอกไฟล์ใหม่…")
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
        progress(0.6, "คัดลอกไฟล์เสร็จ")

    if _read(os.path.join(APP_DIR, "requirements.txt")) != old_req:
        log("มีแพ็กเกจใหม่ → กำลังติดตั้ง (อาจใช้เวลาสักครู่)…")
        progress(0.65, "ติดตั้งแพ็กเกจใหม่ (อาจใช้เวลาหลายนาที)…")
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-r", os.path.join(APP_DIR, "requirements.txt")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise RuntimeError("ติดตั้งแพ็กเกจไม่สำเร็จ:\n" + r.stderr[-1500:])
        log("ติดตั้งแพ็กเกจเสร็จ")
    progress(0.95, "เตรียมรีสตาร์ท…")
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


def auto_update(cfg):
    """Called at startup: if a newer version exists, install it and exit with RESTART_CODE so run.bat relaunches.
    Any failure just prints a note and lets the current version start."""
    try:
        has, loc, rem, _ = check(cfg)
    except Exception as e:
        print(f"[AutoClip] เช็กอัปเดตไม่ได้ ({str(e)[:120]}) — เปิดเวอร์ชันเดิม")
        return
    if not has:
        return
    print(f"[AutoClip] พบเวอร์ชันใหม่ v{rem} (ตอนนี้ v{loc}) — กำลังอัปเดตอัตโนมัติ…")
    try:
        apply(cfg, lambda m: print("[AutoClip] " + m))
    except Exception as e:
        print(f"[AutoClip] อัปเดตไม่สำเร็จ: {str(e)[:300]} — เปิดเวอร์ชันเดิม")
        return
    if _vt(local_version()) < _vt(rem):
        print("[AutoClip] ไฟล์เวอร์ชันใหม่ไม่ครบ — เปิดเวอร์ชันเดิม")
        return
    print("[AutoClip] อัปเดตเสร็จ กำลังเปิดโปรแกรมใหม่…")
    sys.stdout.flush()
    os._exit(RESTART_CODE)
