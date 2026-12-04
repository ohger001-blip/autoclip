"""Phone page: a small web page on the home network that connects a phone to this computer.

From the phone you can send a video to this computer (it is cut and rendered here, with the settings saved
in the app), and pull the finished clips back with their captions - the last step for Shopee Video and for
TikTok posts with a product basket happens in the phone apps anyway.
The page listens on the local network only, and its address carries a private key.
"""
import base64
import html
import http.server
import io
import ipaddress
import json
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse

import accounts
import net
import project
from config import APP_DIR, load_settings, mode_of

PORT = 8787
# Inside Gradio's upload folder, so the PC screen can open these files without making another copy.
UPLOAD_DIR = os.path.join(APP_DIR, "cache", "uploads", "phone")
MAX_BYTES = 20 * 1024 ** 3   # largest video accepted from a phone
MAX_CHUNK = 40 * 1024 ** 2   # largest piece accepted in one request (the page sends 8 MB pieces)
LENGTHS = {"short": (15, 30), "mid": (20, 45), "midlong": (30, 60), "long": (40, 90)}
_state = {"server": None, "key": None, "port": None}
_lock = threading.Lock()
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')  # nothing that could step out of the outputs folder
_ID_RE = re.compile(r"[a-z0-9]{8,32}")
_uploads = {}             # upload id -> {"part", "name", "size", "file", "lock"}
_jobs = []                # oldest first
_queue = queue.Queue()
_worker = {"thread": None}


# ---------------------------------------------------------------- start / stop
def lan_ip():
    """This computer's address on the home network (no data is sent; the socket is only used to ask the OS)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        s.close()


def tailscale_ip():
    """This computer's Tailscale address (100.64.0.0/10) if Tailscale is installed and connected, else None."""
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ipaddress.ip_address(ip) in ipaddress.ip_network("100.64.0.0/10"):
                return ip
    except (OSError, ValueError):
        pass
    return None


def running():
    return _state["server"] is not None


def url(ip=None):
    return f"http://{ip or lan_ip()}:{_state['port']}/{_state['key']}/" if running() else ""


def away_url():
    """Address that also works away from home, when both devices are on the same Tailscale network."""
    ip = tailscale_ip() if running() else None
    return url(ip) if ip else ""


def start(remember=True):
    """Start the page (if it is not running yet) and return its address."""
    with _lock:
        if not running():
            saved = accounts.get("phone")
            key = saved.get("key") or secrets.token_urlsafe(9)
            first = int(saved.get("port") or PORT)
            server, last = None, None
            for port in range(first, first + 6):
                try:
                    server = net.LocalServer(("0.0.0.0", port), Handler)
                    break
                except OSError as e:
                    last = e
            if server is None:
                raise RuntimeError(f"เปิดหน้ามือถือไม่ได้: พอร์ต {first} ถูกใช้อยู่ ({last})")
            _state.update(server=server, key=key, port=server.server_address[1])
            threading.Thread(target=server.serve_forever, daemon=True).start()
            if remember:
                accounts.put("phone", {"key": key, "port": _state["port"], "enabled": True})
    return url()


def stop():
    with _lock:
        server = _state["server"]
        if server:
            _state["server"] = None
            server.shutdown()
            server.server_close()
        accounts.put("phone", {"enabled": False})


def new_key():
    """Replace the private key: every link and bookmark made so far stops working."""
    key = secrets.token_urlsafe(9)
    _state["key"] = key
    accounts.put("phone", {"key": key})
    return url()


def autostart():
    """At launch: reopen the page if the user had it on, so a phone bookmark keeps working."""
    try:
        if accounts.get("phone").get("enabled"):
            start(remember=False)
    except Exception as e:
        print(f"[AutoClip] เปิดหน้ามือถือไม่ได้: {e}")


def qr_data_uri(text):
    """PNG QR code as a data: URI, or None when the QR package is unavailable."""
    try:
        import segno
    except ImportError:
        try:  # an update whose package install failed: fetch the one small package now
            subprocess.run([sys.executable, "-m", "pip", "install", "segno"], capture_output=True, timeout=120)
            import segno
        except Exception:
            return None
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="png", scale=7, border=3)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


# ---------------------------------------------------------------- videos sent from the phone
class Refused(Exception):
    """The phone asked for something that cannot be done; `.status` is the HTTP code to answer with."""

    def __init__(self, message, status=400, **extra):
        super().__init__(message)
        self.status, self.extra = status, extra


def _safe_file_name(name):
    name = os.path.basename(str(name or "").replace("\\", "/"))
    stem, ext = os.path.splitext(name)
    ext = ext.lower()
    return project.safe_name(stem), (ext if re.fullmatch(r"\.[a-z0-9]{1,5}", ext) else "")


def receive(upload_id, name, size, offset, read, length):
    """Append one piece of an upload. `read(n)` yields the request body. Returns the bytes stored so far.

    Pieces must arrive in order; a piece at the wrong position is refused with the position to continue from,
    which is how the page resumes after a dropped connection.
    """
    if not _ID_RE.fullmatch(upload_id or ""):
        raise Refused("รหัสการส่งไม่ถูกต้อง")
    stem, ext = _safe_file_name(name)
    if ext not in project.VIDEO_EXT:
        raise Refused(f"ส่งได้เฉพาะไฟล์วิดีโอ ({' '.join(project.VIDEO_EXT)})", 415)
    if not 0 < size <= MAX_BYTES:
        raise Refused(f"ไฟล์ใหญ่เกิน {MAX_BYTES // 1024 ** 3} GB หรือเป็นไฟล์ว่าง", 413)
    if not 0 < length <= MAX_CHUNK:
        raise Refused("ขนาดชิ้นข้อมูลไม่ถูกต้อง", 413)
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    with _lock:
        up = _uploads.get(upload_id)
        if up is None:
            if shutil.disk_usage(UPLOAD_DIR).free < size + 2 * 1024 ** 3:
                raise Refused("พื้นที่ดิสก์ของคอมเหลือไม่พอสำหรับไฟล์นี้", 507)
            up = _uploads[upload_id] = {"part": os.path.join(UPLOAD_DIR, f"{upload_id}.part"), "name": stem + ext,
                                        "size": size, "file": None, "lock": threading.Lock()}
            open(up["part"], "wb").close()
    with up["lock"]:
        if up["file"]:
            return size
        have = os.path.getsize(up["part"])
        if size != up["size"] or offset != have or have + length > size:
            raise Refused("ตำแหน่งข้อมูลไม่ตรง", 409, offset=have)
        with open(up["part"], "ab") as f:
            left = length
            while left > 0:
                data = read(min(256 * 1024, left))
                if not data:
                    break  # the phone went away mid-piece; what arrived stays, the page asks where to resume
                f.write(data)
                left -= len(data)
        have = os.path.getsize(up["part"])
        if have == size:
            # each video gets a folder of its own, so the file keeps its real name (projects are named after it)
            stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
            folder = os.path.join(UPLOAD_DIR, stamp)
            while os.path.exists(folder):  # two files finishing within the same second
                n += 1
                folder = os.path.join(UPLOAD_DIR, f"{stamp}-{n}")
            os.makedirs(folder)
            final = os.path.join(folder, stem + ext)
            os.replace(up["part"], final)
            up["file"] = final
        return have


def received(upload_id):
    up = _uploads.get(upload_id)
    if not up:
        return 0
    try:
        return up["size"] if up["file"] else os.path.getsize(up["part"])
    except OSError:
        return 0


def add_job(upload_id, context="", clips=4, length="mid", auto=True, mode="sell"):
    """Queue a finished upload for cutting (auto) in the cutting style `mode`, or leave it for the PC screen.
    Returns the job."""
    up = _uploads.get(upload_id)
    if not up or not up["file"]:
        raise Refused("ไฟล์ยังส่งไม่ครบ", 409)
    job = enqueue(up["name"], up["file"], context, min(int(clips or 4), 8), length, auto,  # the page offers up to 8
                  mode=mode)
    _uploads.pop(upload_id, None)
    return job


def enqueue(name, path, context="", clips=4, length="mid", auto=True, fetch=None, on_start=None, on_done=None,
            origin="phone", span=None, split=False, mode="sell"):
    """Add a video to the work queue (one is cut at a time). Returns the job.

    fetch:    a file to copy to `path` first (a video waiting in a synced folder);
    on_start: called as on_start(job) when its turn comes;
    on_done:  called as on_done(job, project or None, error or None) when the job has ended;
    origin:   where it came from - "phone" (the phone page) or "drive" (the watched folder);
    span:     (shortest, longest) clip in seconds, instead of one of the LENGTHS;
    split:    a video that shows several products - each product that has no clip yet gets one (pipeline.run);
    mode:     the cutting style (config.CLIP_MODES; what is no style counts as selling).
    job["notes"] collects what the user should know about the outcome.
    """
    lo, hi = span or LENGTHS.get(length, LENGTHS["mid"])
    job = {"id": secrets.token_hex(4), "name": name, "path": path, "context": str(context or "")[:600],
           "n": min(max(int(clips or 4), 1), 12), "min": lo, "max": hi, "auto": bool(auto), "at": time.time(),
           "state": "queued" if auto else "saved", "status": "", "progress": 0.0, "project": None, "clips": 0,
           "fetch": fetch, "on_start": on_start, "on_done": on_done, "origin": origin, "split": bool(split),
           "mode": mode_of(mode), "notes": []}
    _jobs.append(job)
    del _jobs[:-20]
    if auto:
        _queue.put(job)
        with _lock:
            if not (_worker["thread"] and _worker["thread"].is_alive()):
                _worker["thread"] = threading.Thread(target=_work, daemon=True)
                _worker["thread"].start()
    return job


def _work():
    while True:
        _run(_queue.get())


class NotReady(RuntimeError):
    """The file to fetch was still changing: it has not arrived whole yet."""


def _fetch(job):
    """Bring a video that waits in a synced folder onto this disk (reading it makes the sync app download it)."""
    src, dst = job["fetch"], job["path"]

    def discard():  # half a video must not wait in the inbox as if it were whole
        for clean in (lambda: os.remove(dst), lambda: os.rmdir(os.path.dirname(dst))):
            try:
                clean()
            except OSError:
                pass

    try:
        before = os.stat(src)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        total, done = max(before.st_size, 1), 0
        with open(src, "rb") as fi, open(dst, "wb") as fo:
            while True:
                buf = fi.read(4 * 1024 * 1024)
                if not buf:
                    break
                fo.write(buf)
                done += len(buf)
                job["status"] = f"กำลังดึงไฟล์จากโฟลเดอร์ที่ซิงก์… {min(done * 100 // total, 100)}%"
        after = os.stat(src)
    except OSError as e:
        discard()
        raise RuntimeError(f"ดึงไฟล์จากโฟลเดอร์ที่ซิงก์ไม่สำเร็จ ({e.strerror or e})") from e
    if (before.st_size, before.st_mtime) != (after.st_size, after.st_mtime) or done != after.st_size:
        discard()
        raise NotReady("ไฟล์ยังเปลี่ยนอยู่ระหว่างที่ดึงมา (ยังมาไม่ครบ)")
    if not project._probe(dst):
        discard()
        raise RuntimeError("เปิดไฟล์วิดีโอนี้ไม่ได้ (ไฟล์อาจเสีย หรือยังซิงก์มาไม่ครบ)")


def _run(job):
    """Cut and render one video sent from a phone, start to finish, with the settings saved in the app."""
    import pipeline

    def log(msg):
        print(f"[AutoClip · งานจากมือถือ] {msg}", flush=True)

    def progress(frac, text=""):
        job["progress"] = round(min(max(float(frac), 0.0), 1.0), 3)
        if text:
            job["status"] = text

    proj, error = None, None
    try:
        job.update(state="working", status="เริ่มงาน…")
        log(f"เริ่ม {job['name']}")
        if job.get("on_start"):
            job["on_start"](job)
        if job.get("fetch"):
            _fetch(job)
        proj, done = pipeline.run(job["path"], job["context"], job["n"], job["min"], job["max"],
                                  load_settings(), log, progress, split=job.get("split", False),
                                  note=job["notes"].append, mode=job.get("mode", "sell"))
        job.update(state="done", progress=1.0, clips=done, project=proj["name"], status="")
        log(f"เสร็จ {done} คลิป → {proj['dir']}")
        if os.path.abspath(proj["src"]) != os.path.abspath(job["path"]):
            try:
                os.remove(job["path"])  # the project keeps its own link/copy of the video
                os.rmdir(os.path.dirname(job["path"]))
            except OSError:
                pass
    except Exception as e:
        error = e
        job.update(state="error", status=(str(e) or type(e).__name__)[:300])
        # our own messages (RuntimeError) explain themselves; anything else gets its trace for troubleshooting
        log("ไม่สำเร็จ: " + (str(e) if type(e) in (RuntimeError, NotReady) else traceback.format_exc()[-1500:]))
    if job.get("on_done"):
        try:
            job["on_done"](job, proj if error is None else None, error)
        except Exception:
            log("ส่งผลกลับไม่สำเร็จ: " + traceback.format_exc()[-800:])


def recent_jobs(hours=24):
    """The videos sent in during the last day, newest first (the job dicts themselves: read, do not change)."""
    now = time.time()
    return [j for j in reversed(_jobs) if now - j["at"] <= hours * 3600]


def jobs_view():
    """What the phone page shows about the videos sent in the last day."""
    out = []
    for j in recent_jobs():
        text = {"queued": "รอคิว (คอมกำลังทำงานก่อนหน้า)",
                "saved": "ถึงคอมแล้ว · เปิดแท็บ ① บนคอม แล้วเลือกไฟล์นี้ที่ \"วิดีโอที่ส่งมาจากมือถือ\"",
                "working": f"{j['status'] or 'กำลังทำ…'} · {j['progress'] * 100:.0f}%",
                "done": f"เสร็จ {j['clips']} คลิป · เลื่อนลงไปดาวน์โหลดได้เลย",
                "error": "ไม่สำเร็จ: " + j["status"]}[j["state"]]
        out.append({"id": j["id"], "name": j["name"], "state": j["state"], "text": text, "progress": j["progress"]})
    return out[:8]


def inbox():
    """[(label, path)] of videos sent from a phone that wait to be opened on the PC screen, newest first."""
    busy = {j["path"] for j in _jobs if j["state"] in ("queued", "working")}
    out = []
    try:
        folders = [os.path.join(UPLOAD_DIR, d) for d in os.listdir(UPLOAD_DIR)]
    except OSError:
        return out
    for folder in folders:
        if not os.path.isdir(folder):
            continue  # a piece of an upload still on its way
        for fn in os.listdir(folder):
            path = os.path.join(folder, fn)
            if path in busy or not os.path.isfile(path):
                continue
            st = os.stat(path)
            size = (f"{st.st_size / 1024 ** 3:.2f} GB" if st.st_size >= 1024 ** 3
                    else f"{max(st.st_size / 1024 ** 2, 0.1):.1f} MB")
            when = time.strftime("%d/%m %H:%M", time.localtime(st.st_mtime))
            out.append((st.st_mtime, f"{fn} · {size} · ส่งมา {when}", path))
    return [(label, path) for _, label, path in sorted(out, reverse=True)]


# ---------------------------------------------------------------- content
def _projects(limit=8):
    out = []
    for _, folder in project.list_projects(limit=limit * 3):
        try:
            proj = project.load(folder)
        except Exception:
            continue
        clips = project.rendered(proj)
        if clips:
            out.append((proj, clips))
        if len(out) >= limit:
            break
    return out


def _clip_path(name, uid):
    """Rendered file of clip `uid` in project `name`: its latest render - only ever a clipNN.mp4 or
    clipNN_vK.mp4 inside an AutoClip project."""
    name = name or ""
    if (not name or name in (".", "..") or _BAD_NAME.search(name) or not str(uid).isdigit()
            or len(str(uid)) > 6):
        return None
    folder = os.path.join(project.OUT_ROOT, name)
    if os.path.dirname(os.path.abspath(folder)) != os.path.abspath(project.OUT_ROOT):
        return None  # whatever the name looked like, it must be a folder directly inside outputs/
    if not os.path.isfile(os.path.join(folder, project.FILE)):
        return None
    best, top = None, 0
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    for fn in names:  # every render is kept (clip07.mp4, clip07_v2.mp4, ...): the phone gets the newest
        m = re.fullmatch(rf"clip{int(uid):02d}(?:_v(\d+))?\.mp4", fn)
        if m and int(m.group(1) or 1) > top:
            best, top = fn, int(m.group(1) or 1)
    return os.path.join(folder, best) if best else None


def _thumb(mp4):
    jpg = mp4[:-4] + ".thumb.jpg"
    try:
        if not os.path.isfile(jpg) or os.path.getmtime(jpg) < os.path.getmtime(mp4):
            subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", "0.6", "-i", mp4,
                            "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "5", jpg],
                           capture_output=True, timeout=40)
    except Exception:
        pass
    return jpg if os.path.isfile(jpg) else None


PAGE = """<!doctype html><html lang="th"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="icon" href="data:,">
<title>AutoClip</title>
<style>
body{margin:0;font-family:-apple-system,"Noto Sans Thai","Sarabun",sans-serif;background:#111318;color:#eee}
header{padding:12px 16px;background:#111318;border-bottom:1px solid #2a2e37}
h1{font-size:18px;margin:0 0 4px}
.tip,summary{font-size:13px;color:#aab2c0;line-height:1.5}
details p{font-size:13px;color:#aab2c0;line-height:1.6;margin:6px 0}
h2{font-size:14px;margin:18px 16px 8px;color:#f59e0b;word-break:break-all}
.card{background:#1b1e26;border-radius:14px;margin:12px 12px 14px;padding:12px}
video{width:100%;max-height:52vh;border-radius:10px;background:#000;display:block}
.name{font-weight:600;margin:10px 0 6px}
.card>.name:first-child{margin-top:0}
.cap{white-space:pre-wrap;font-size:14px;line-height:1.5;color:#d6d9e0;background:#12141a;border-radius:8px;
padding:10px;margin-bottom:10px;-webkit-user-select:text;user-select:text}
.row{display:flex;gap:8px}
.btn{flex:1;display:block;width:100%;box-sizing:border-box;text-align:center;font-family:inherit;font-size:15px;
font-weight:600;padding:13px 6px;border-radius:10px;border:0;text-decoration:none;color:#111;background:#f59e0b}
.btn.alt{background:#2e3440;color:#fff}
.btn[disabled]{opacity:.45}
.posted{font-size:12px;color:#8fd19e;margin-top:8px}
.empty{padding:40px 20px;text-align:center;color:#aab2c0;line-height:1.7}
input[type=file],textarea,select{width:100%;box-sizing:border-box;font-family:inherit;font-size:16px;color:#eee;
background:#12141a;border:1px solid #2e3440;border-radius:8px;padding:10px;margin:0 0 8px}
#mtip{margin:-4px 2px 8px}
label.chk{display:flex;gap:8px;align-items:center;font-size:15px;margin:2px 0 4px}
label.chk input{width:20px;height:20px}
.bar{height:8px;background:#2e3440;border-radius:4px;overflow:hidden;margin:8px 0 4px}
.bar i{display:block;height:100%;width:0;background:#f59e0b;transition:width .3s}
.job{font-size:14px;line-height:1.5;padding:10px 0;border-top:1px solid #2a2e37}
.job:first-child{border-top:0;padding-top:0}
.job b{word-break:break-all}
.ok{color:#8fd19e}.bad{color:#ff8a8a}
#msg{font-size:14px;margin-top:8px;line-height:1.5}
</style></head><body>
<header><h1>AutoClip</h1>
<div class="tip">ส่งวิดีโอให้คอมตัดคลิป แล้วกลับมาดาวน์โหลดคลิปที่เสร็จ พร้อมแคปชันไปวางในแอป</div></header>

<div class="card" id="send"><div class="name">ส่งวิดีโอให้คอมตัดคลิป</div>
<input type="file" id="f" accept="video/*" multiple>
<textarea id="ctx" rows="2" placeholder="ข้อมูลสินค้า เช่น ชื่อ ราคา โปร (ไม่ใส่ก็ได้ แต่ช่วยให้ซับแม่นขึ้น)"></textarea>
<select id="mode"><option value="sell" selected>🛒 สไตล์ขายของ</option>
<option value="vlog">🎒 สไตล์ Vlog</option>
<option value="story">📖 สไตล์ Story Telling</option></select>
<div class="tip" id="mtip"></div>
<div class="row"><select id="n"><option value="1">1 คลิป</option><option value="2">2 คลิป</option>
<option value="3">3 คลิป</option><option value="4" selected>4 คลิป</option><option value="6">6 คลิป</option>
<option value="8">8 คลิป</option></select>
<select id="len"><option value="short">คลิปละ 15–30 วิ</option><option value="mid" selected>คลิปละ 20–45 วิ</option>
<option value="midlong">คลิปละ 30–60 วิ</option><option value="long">คลิปละ 40–90 วิ</option></select></div>
<label class="chk"><input type="checkbox" id="auto" checked> ตัดและเรนเดอร์ให้เสร็จเอง</label>
<div class="tip">ใช้สไตล์ซับล่าสุดที่ตั้งไว้บนคอม · ถ้าไม่ติ๊ก ไฟล์จะไปรอที่แท็บ ① บนคอม ให้คุณตรวจซับเองก่อน</div>
<div style="height:10px"></div>
<button class="btn" id="go" onclick="sendFiles()">ส่งไปที่คอม</button>
<div id="prog" style="display:none"><div class="bar"><i id="bar"></i></div><div class="tip" id="ptxt"></div>
<div class="tip">เปิดหน้านี้ค้างไว้และอย่าล็อกจอจนกว่าจะส่งครบ</div></div>
<div id="msg"></div></div>

<div class="card" id="jobsbox" style="display:none"><div class="name">วิดีโอที่ส่งไป</div><div id="jobs"></div></div>

<details style="margin:0 16px"><summary>วิธีเก็บคลิปลงอัลบั้ม และเคล็ดลับความคมชัด</summary>
<p><b>Android:</b> กดดาวน์โหลดแล้วคลิปจะอยู่ในแกลเลอรี (โฟลเดอร์ Download)</p>
<p><b>iPhone:</b> กดดาวน์โหลด → เปิดแอป "ไฟล์" → ดาวน์โหลด → กดค้างที่คลิป → แชร์ → "บันทึกวิดีโอ"</p>
<p><b>ส่งวิดีโอจาก iPhone:</b> ถ้าเลือกจาก "คลังรูปภาพ" แล้วเครื่องขึ้นว่ากำลังบีบอัด ให้เลือกผ่าน "เลือกไฟล์" แทน
เพื่อส่งไฟล์ต้นฉบับ</p>
<p><b>TikTok:</b> ในหน้าก่อนโพสต์ เปิดตัวเลือกอัปโหลดคุณภาพสูง (ถ้าแอปของคุณมี) คลิปจะคมกว่า</p>
</details>
<div id="clips">__BODY__</div>
<script>
var busy = false, CH = 8 * 1024 * 1024, seen = null;
function $(id){ return document.getElementById(id); }
function sleep(ms){ return new Promise(function(r){ setTimeout(r, ms); }); }
function esc(s){ var d = document.createElement('div'); d.textContent = s; return d.innerHTML; }
function mb(n){ return n >= 1073741824 ? (n / 1073741824).toFixed(2) + ' GB' : (n / 1048576).toFixed(0) + ' MB'; }
function rid(){ var c = 'abcdefghijklmnopqrstuvwxyz0123456789', s = '';
  for (var i = 0; i < 16; i++) s += c.charAt(Math.floor(Math.random() * c.length)); return s; }
function post(url, body, onprog){ return new Promise(function(res, rej){
  var x = new XMLHttpRequest(); x.open('POST', url);
  if (onprog) x.upload.onprogress = onprog;
  x.onload = function(){ res(x); }; x.onerror = x.onabort = function(){ rej(new Error('net')); };
  x.send(body); }); }
function answer(x){ try { return JSON.parse(x.responseText); } catch (e) { return {}; } }
function getJSON(url){ return fetch(url, {cache: 'no-store'}).then(function(r){ return r.json(); }); }
// Every cutting style keeps its own number and length of clips on this phone; what each starts with:
var START = {sell: {n: '4', len: 'mid'}, vlog: {n: '1', len: 'midlong'}, story: {n: '1', len: 'long'}};
function slot(k, m){ return 'ac_' + k + (m == 'sell' ? '' : '_' + m); }  // selling keeps the names it always had
// ... the line under the style says what it does (config.MODE_WORDS), and the box above asks what the video is
// about in the words of the style
var WORDS = {sell: 'เปิดด้วยประโยคเด็ด ชวนกดตะกร้า', vlog: 'พาไปดูตามเหตุการณ์จริง',
             story: 'เล่าเป็นเรื่องให้อยากดูจนจบ'};
var ASK = {sell: 'ข้อมูลสินค้า เช่น ชื่อ ราคา โปร (ไม่ใส่ก็ได้ แต่ช่วยให้ซับแม่นขึ้น)',
           vlog: 'พาไปไหน ทำอะไร เช่น เดินตลาดนัดคลองถม (ไม่ใส่ก็ได้ แต่ช่วยให้ซับแม่นขึ้น)',
           story: 'เล่าเรื่องอะไร เช่น โดนโกงตอนเริ่มขายของ (ไม่ใส่ก็ได้ แต่ช่วยให้ซับแม่นขึ้น)'};
function recall(m){ $('ctx').placeholder = ASK[m]; $('mtip').textContent = WORDS[m];
  ['n', 'len'].forEach(function(k){
  var v = null; try { v = localStorage.getItem(slot(k, m)); } catch (e) {}
  $(k).value = v || START[m][k]; if ($(k).selectedIndex < 0) $(k).value = START[m][k]; }); }
function keep(){ var m = $('mode').value;
  try { localStorage.setItem('ac_mode', m); localStorage.setItem(slot('n', m), $('n').value);
        localStorage.setItem(slot('len', m), $('len').value); } catch (e) {} }
try { var m0 = localStorage.getItem('ac_mode'); if (m0 && START[m0]) $('mode').value = m0;
  if (localStorage.getItem('ac_auto') === '0') $('auto').checked = false; } catch (e) {}
recall($('mode').value);
$('mode').onchange = function(){ recall(this.value); keep(); };
$('n').onchange = $('len').onchange = keep;

async function sendOne(file, opts, show){
  var id = rid(), off = 0, fails = 0, jumps = 0;
  var q = 'up?id=' + id + '&name=' + encodeURIComponent(file.name) + '&size=' + file.size;
  while (off < file.size) {
    var x = null, start = off;
    try { x = await post(q + '&offset=' + off, file.slice(off, Math.min(off + CH, file.size)),
                         function(e){ show(start + e.loaded, file.size); }); } catch (e) {}
    if (x && x.status == 200) { off = answer(x).offset; fails = 0; show(off, file.size); continue; }
    if (x && x.status == 409 && answer(x).offset != null && ++jumps <= 20) { off = answer(x).offset; continue; }
    if (x) throw new Error(answer(x).error || ('คอมตอบกลับ ' + x.status));
    if (++fails > 10) throw new Error('การเชื่อมต่อกับคอมหลุด ตรวจ Wi-Fi แล้วกดส่งใหม่');
    await sleep(1200 * fails);
    try { off = (await getJSON('up?id=' + id)).offset; } catch (e) {}
  }
  var r = await fetch('job', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id: id, context: opts.ctx, clips: opts.n, length: opts.len, auto: opts.auto,
                          mode: opts.mode})});
  var d = {}; try { d = await r.json(); } catch (e) {}
  if (!r.ok) throw new Error(d.error || 'คอมรับไฟล์แล้วแต่เริ่มงานไม่ได้');
}

async function sendFiles(){
  var files = Array.prototype.slice.call($('f').files || []);
  if (busy) return;
  if (!files.length) { $('msg').innerHTML = '<span class="bad">เลือกวิดีโอก่อน</span>'; return; }
  var opts = {ctx: $('ctx').value, n: +$('n').value, len: $('len').value, auto: $('auto').checked,
              mode: $('mode').value};
  keep();
  try { localStorage.setItem('ac_auto', opts.auto ? '1' : '0'); } catch (e) {}
  busy = true; $('go').disabled = true; $('prog').style.display = ''; $('msg').textContent = '';
  try {
    for (var i = 0; i < files.length; i++) {
      var label = files.length > 1 ? ' (ไฟล์ ' + (i + 1) + '/' + files.length + ')' : '';
      await sendOne(files[i], opts, function(done, total){
        $('bar').style.width = (100 * done / total).toFixed(1) + '%';
        $('ptxt').textContent = 'กำลังส่ง ' + (100 * done / total).toFixed(0) + '% · ' + mb(done) + ' / ' + mb(total) + label; });
    }
    $('msg').innerHTML = '<span class="ok">ส่งครบแล้ว' + (opts.auto ? ' คอมกำลังตัดคลิปให้ ดูความคืบหน้าด้านล่าง' : ' ไฟล์รออยู่ที่คอม') + '</span>';
    $('f').value = '';
  } catch (e) {
    $('msg').innerHTML = '<span class="bad">' + esc(e.message || 'ส่งไม่สำเร็จ') + '</span>';
  }
  busy = false; $('go').disabled = false; $('prog').style.display = 'none'; $('bar').style.width = '0';
  poll();
}

function poll(){
  getJSON('jobs').then(function(d){
    var list = d.jobs || [], h = '', state = {};
    list.forEach(function(j){
      state[j.id] = j.state;
      var cls = j.state == 'done' ? 'ok' : (j.state == 'error' ? 'bad' : '');
      h += '<div class="job"><b>' + esc(j.name) + '</b><br><span class="' + cls + '">' + esc(j.text) + '</span>';
      if (j.state == 'working') h += '<div class="bar"><i style="width:' + (100 * j.progress).toFixed(0) + '%"></i></div>';
      h += '</div>';
    });
    $('jobs').innerHTML = h; $('jobsbox').style.display = list.length ? '' : 'none';
    var fresh = seen && list.some(function(j){ return j.state == 'done' && seen[j.id] != 'done'; });
    seen = state;
    if (fresh) fetch('clips', {cache: 'no-store'}).then(function(r){ return r.ok ? r.text() : null; })
      .then(function(t){ if (t != null) { $('clips').innerHTML = t; if (!busy) $('msg').textContent = ''; } });  // a video just finished: show its clips
  }).catch(function(){});
}
setInterval(poll, 3000); poll();

function copyCap(btn){
  var t = btn.closest('.card').querySelector('.cap').innerText, old = btn.textContent;
  function done(ok){ btn.textContent = ok ? 'คัดลอกแล้ว ✓' : 'กดค้างที่ข้อความเพื่อคัดลอก';
    setTimeout(function(){ btn.textContent = old; }, 1800); }
  function fallback(){
    var ta = document.createElement('textarea'); ta.value = t; ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0;font-size:16px';
    document.body.appendChild(ta); ta.focus(); ta.select(); ta.setSelectionRange(0, t.length);
    var ok = false; try { ok = document.execCommand('copy'); } catch (e) {}
    document.body.removeChild(ta); done(ok);
  }
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(t).then(function(){ done(true); }, fallback);
  else fallback();
}
</script></body></html>"""

CARD = """<div class="card"><video controls playsinline preload="none" poster="{thumb}" src="{src}"></video>
<div class="name">{label} · {dur} วิ</div><div class="cap">{cap}</div>
<div class="row"><a class="btn" href="{src}&amp;dl=1" download="{fname}">ดาวน์โหลดคลิป</a>
<button class="btn alt" onclick="copyCap(this)">คัดลอกแคปชัน</button></div>{posted}</div>"""

_NAMES = {"youtube": "YouTube", "facebook": "Facebook", "tiktok": "TikTok (แบบร่าง)"}


def clips_html():
    """The list of finished clips (the part of the page that changes when a job is done)."""
    parts = []
    for proj, clips in _projects():
        parts.append(f"<h2>{html.escape(proj.get('src_name') or proj['name'])}</h2>")
        name = urllib.parse.quote(proj["name"])
        stamp = proj["name"].rsplit("_", 1)[-1]
        for clip, path in clips:
            uid = int(clip["uid"])
            ver = int(clip["rendered"].get("at", 0))
            done = sorted({_NAMES.get(r.get("platform"), r.get("platform"))
                           for r in (proj.get("posts") or {}).get(str(uid), []) if r.get("ok")})
            parts.append(CARD.format(
                thumb=f"t/{name}/{uid}.jpg?v={ver}", src=f"v/{name}/{uid}.mp4?v={ver}",
                label=html.escape(project.clip_label(clip)), dur=f"{clip['rendered'].get('dur', 0):.0f}",
                cap=html.escape(project.post_text(clip)), fname=f"clip{uid:02d}_{html.escape(stamp)}.mp4",
                posted=f'<div class="posted">ส่งจากคอมแล้ว: {html.escape(", ".join(done))}</div>' if done else ""))
    if not parts:
        parts.append('<div class="empty">ยังไม่มีคลิปที่เรนเดอร์แล้ว<br>ส่งวิดีโอจากด้านบน หรือเรนเดอร์ในแท็บ ④ บนคอม</div>')
    return "\n".join(parts)


def page_html():
    return PAGE.replace("__BODY__", clips_html())


# ---------------------------------------------------------------- server
class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AutoClip"
    sys_version = ""

    def log_message(self, *a):
        pass

    def do_GET(self):
        self._serve(True)

    def do_HEAD(self):
        self._serve(False)

    def _route(self):
        """(path parts after the key, query, parsed url) - or None when the request does not carry the right key."""
        u = urllib.parse.urlparse(self.path)
        parts = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
        key = _state["key"] or ""
        if not parts or not key or not secrets.compare_digest(parts[0].encode(), key.encode()):
            return None
        return parts[1:], {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}, u

    def _serve(self, body):
        try:
            route = self._route()
            if route is None:
                return self._bytes(404, b"not found", "text/plain", body)
            rest, q, u = route
            if not rest:
                if not u.path.endswith("/"):  # relative links on the page need the trailing slash
                    self.send_response(301)
                    self.send_header("Location", u.path + "/")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                return self._bytes(200, page_html().encode("utf-8"), "text/html; charset=utf-8", body)
            if rest == ["jobs"]:
                return self._json(200, {"jobs": jobs_view()}, body)
            if rest == ["clips"]:
                return self._bytes(200, clips_html().encode("utf-8"), "text/html; charset=utf-8", body)
            if rest == ["up"]:
                return self._json(200, {"offset": received(q.get("id", ""))}, body)
            if len(rest) == 3 and rest[0] in ("v", "t"):
                uid, _, ext = rest[2].partition(".")
                mp4 = _clip_path(rest[1], uid)
                if mp4 and rest[0] == "v" and ext == "mp4":
                    stamp = rest[1].rsplit("_", 1)[-1]
                    return self._file(mp4, "video/mp4", f"clip{int(uid):02d}_{stamp}.mp4" if q.get("dl") else None, body)
                if mp4 and rest[0] == "t" and ext == "jpg":
                    jpg = _thumb(mp4)
                    if jpg:
                        return self._file(jpg, "image/jpeg", None, body)
            return self._bytes(404, b"not found", "text/plain", body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_POST(self):
        self.close_connection = True  # one request per connection keeps refused requests simple
        length, taken = 0, [0]

        def read(n):
            data = self.rfile.read(n)
            taken[0] += len(data)
            return data

        def refuse(status, obj):
            # Take in what the phone is still sending first; answering while it is mid-send would reach it
            # as a broken connection instead of as this explanation.
            left = length - taken[0]
            if 0 < left <= MAX_CHUNK:
                self.connection.settimeout(30)
                while left > 0:
                    data = self.rfile.read(min(256 * 1024, left))
                    if not data:
                        break
                    left -= len(data)
            self._json(status, obj)

        try:
            route = self._route()
            if route is None:
                return self._bytes(404, b"not found", "text/plain")
            rest, q, _ = route
            length = int(self.headers.get("Content-Length") or 0)
            if rest == ["up"]:
                have = receive(q.get("id", ""), q.get("name", ""), int(q.get("size") or 0), int(q.get("offset") or 0),
                               read, length)
                return self._json(200, {"offset": have})
            if rest == ["job"]:
                if not 0 < length <= 20000:
                    raise Refused("คำขอไม่ถูกต้อง")
                d = json.loads(read(length).decode("utf-8"))
                job = add_job(str(d.get("id", "")), d.get("context", ""), d.get("clips", 4), d.get("length", "mid"),
                              d.get("auto", True), d.get("mode", "sell"))
                return self._json(200, {"job": job["id"]})
            return self._bytes(404, b"not found", "text/plain")
        except Refused as e:
            refuse(e.status, {"error": str(e), **e.extra})
        except (ValueError, TypeError, AttributeError):
            refuse(400, {"error": "คำขอไม่ถูกต้อง"})
        except OSError:  # the phone went away
            pass

    def _json(self, status, obj, body=True):
        self._bytes(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", body)

    def _bytes(self, status, data, ctype, body=True):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(data)

    def _file(self, path, ctype, download_name, body=True):
        size = os.path.getsize(path)
        start, end, status = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
        if m and (m.group(1) or m.group(2)):  # phones (iOS above all) only play video served in ranges
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:
                start = max(size - int(m.group(2)), 0)
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            status = 206
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download_name:
            safe = re.sub(r"[^\w.\-]", "_", download_name, flags=re.ASCII)
            self.send_header("Content-Disposition", f'attachment; filename="{safe}"')
        self.send_header("Cache-Control", "private, max-age=86400")
        self.end_headers()
        if not body:
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                data = f.read(min(256 * 1024, left))
                if not data:
                    break
                self.wfile.write(data)
                left -= len(data)
