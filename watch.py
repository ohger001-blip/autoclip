"""Watched folder: videos put into one folder are cut and rendered on their own, and the clips are put back in it.

Made for a folder that a sync app keeps in step with the cloud (Google Drive for desktop, OneDrive, Dropbox):
away from home, upload a video from the phone into that folder; this computer picks it up, and the finished
clips travel back through the same folder. Nothing here talks to Google - the sync app does the travelling.

    <folder>/                        put videos here
    <folder>/คลิปที่เสร็จแล้ว/<name>/    the clips with their captions (or a note saying what went wrong)
    <folder>/ต้นฉบับที่ทำแล้ว/           the videos, moved here once they have been dealt with

What is still in the top of the folder is still to do; a video is dealt with once. Moving one back makes it go again.

How a video is cut is set in tab ①: the cutting style chosen there (config.clip_mode), the number of clips and their
length kept for that style (config.clip_plan), and whether a video that shows several products gets a clip for every
product (config.splits) - read when the video is taken in.
"""
import collections
import json
import os
import re
import secrets
import shutil
import string
import threading
import time
import traceback

import phone
import project
from config import APP_DIR, clip_mode, clip_plan, load_settings, save_settings, splits, style_name

DONE_DIR = "คลิปที่เสร็จแล้ว"
ORIG_DIR = "ต้นฉบับที่ทำแล้ว"
WORKING = "กำลังทำ.txt"
FAILED = "ไม่สำเร็จ.txt"
NOTE = "หมายเหตุ.txt"   # the clips are there, and there is something to know about them
SUBFOLDER = "AutoClip"
MY_DRIVE = ("My Drive", "ไดรฟ์ของฉัน")  # Drive for desktop names this folder in the language of Windows
SCAN_EVERY = 20.0   # seconds between looks at the folder
SETTLE = 20.0       # a file must stay unchanged this long before it is taken (it may still be arriving)
MAX_TRIES = 3       # starts per video: a job cut short by closing the app is started again, but not for ever
MAX_ACTIVE = 3      # videos taken at a time (one is cut, the others wait); the rest stay in the folder
STATE_FILE = os.path.join(APP_DIR, "cache", "watch.json")

_state = {"thread": None, "stop": None, "folder": "", "scanned": 0.0, "problem": "", "arriving": [], "later": []}
_lock = threading.RLock()
_seen = {}      # path -> (size, mtime, unchanged since)
_active = {}    # key -> job: taken in this session and not finished
_pending = []   # outcomes that could not be put into the folder yet: (path, result folder, project, error, notes)
_unready = {}   # key -> times the file turned out to be still changing while it was read
_book = {}      # key -> {"size", "mtime", "tries", "state", "res"}: this computer's notes, kept in STATE_FILE
_events = collections.deque(maxlen=6)
_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_GENERIC = re.compile(r"(?i)\b(img|vid|pxl|mvi|dsc|dscn|gopr|mov|video|movie|clip|trim|fullsizerender|rpreplay|final"
                      r"|screen|recording|record|capture|inshot|capcut|copy|edited|wa|line|received|untitled)\b")


def _log(msg):
    print(f"[AutoClip · โฟลเดอร์ที่เฝ้า] {msg}", flush=True)


def _event(text):
    _events.appendleft((time.time(), text))
    _log(text)


def _key(path):
    return os.path.normcase(os.path.abspath(path))


# ---------------------------------------------------------------- this computer's notes
def _load_book():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _save_book():
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_book, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE_FILE)
    except OSError:
        pass  # only bookkeeping: without it a job cut short may be started once more than MAX_TRIES


# ---------------------------------------------------------------- names
def _clean(name, limit=80):
    """A name every file system and sync app takes: no reserved characters, no dot or space at the end."""
    out = _BAD.sub("_", str(name)).strip()[:limit].rstrip(". ")
    return out or "video"


def _unique(path, folder=False):
    """`path`, or `path (2)`, `path (3)`... - the first one that does not exist yet."""
    if not os.path.exists(path):
        return path
    stem, ext = (path, "") if folder else os.path.splitext(path)
    n = 2
    while os.path.exists(f"{stem} ({n}){ext}"):
        n += 1
    return f"{stem} ({n}){ext}"


def _context(path):
    """What the video is about: the text file of the same name if there is one, else a file name that says something."""
    stem = os.path.splitext(path)[0]
    try:
        with open(stem + ".txt", encoding="utf-8-sig", errors="replace") as f:
            text = f.read(2000).strip()
        if text:
            return text[:600]
    except OSError:
        pass
    base = os.path.basename(stem)
    left = _GENERIC.sub(" ", re.sub(r"[\d_\-.()]+", " ", base))  # "IMG_1234", "VID-20261201-WA0007" say nothing
    if sum(ch.isalpha() for ch in left) < 4:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"\(\d+\)\s*$", "", base).replace("_", " ")).strip()


# ---------------------------------------------------------------- the folder
def check(folder):
    """The folder as an absolute path, or ValueError saying (in Thai) why it cannot be watched."""
    raw = str(folder or "").strip().strip('"').strip()
    if not raw:
        raise ValueError("ยังไม่ได้ใส่โฟลเดอร์ที่จะเฝ้า")
    path = os.path.abspath(os.path.expanduser(raw))
    parent = os.path.dirname(path)
    if parent == path:
        raise ValueError(f"ใช้ทั้งไดรฟ์ไม่ได้ ให้เลือกโฟลเดอร์ย่อย เช่น {os.path.join(path, MY_DRIVE[0], SUBFOLDER)}")
    app = _key(APP_DIR)
    if _key(path) == app or _key(path).startswith(app + os.sep):
        raise ValueError("ใช้โฟลเดอร์ของโปรแกรมเองไม่ได้ ให้เลือกโฟลเดอร์ใน Google Drive (หรือที่อื่น)")
    if os.path.basename(path) in (DONE_DIR, ORIG_DIR) or os.path.basename(parent) == DONE_DIR:
        raise ValueError("โฟลเดอร์นี้เป็นที่เก็บผลลัพธ์ ให้เลือกโฟลเดอร์ชั้นบนที่ใช้วางวิดีโอ")
    if os.path.isfile(path):
        raise ValueError("ที่อยู่นี้เป็นไฟล์ ไม่ใช่โฟลเดอร์")
    if not os.path.isdir(path) and not os.path.isdir(parent):
        raise ValueError(f"ไม่พบ {parent} — ถ้าเป็น Google Drive ให้ติดตั้งและเปิด Google Drive for desktop ก่อน "
                         "แล้วคัดลอกที่อยู่โฟลเดอร์จาก File Explorer มาวาง")
    return path


def videos(folder):
    """[(path, size, modified)] of the videos in the top of the folder, oldest first."""
    out = []
    with os.scandir(folder) as it:
        for entry in it:
            if entry.name[:1] in ".~" or not entry.name.lower().endswith(project.VIDEO_EXT):
                continue
            try:
                if not entry.is_file():
                    continue
                st = os.stat(entry.path)  # asked afresh: on Windows the listing itself can lag behind a file being written
            except OSError:
                continue
            if st.st_size > 0:
                out.append((entry.path, st.st_size, st.st_mtime))
    return sorted(out, key=lambda v: (v[2], v[0]))


def count(folder):
    """How many videos wait in the folder right now (0 if it cannot be read)."""
    try:
        return len(videos(folder))
    except OSError:
        return 0


def _drives():
    """Windows: the roots of the disks, local ones first (a network drive that is away can take long to answer)."""
    if os.name != "nt":
        return []
    import ctypes
    k = ctypes.windll.kernel32
    mask = k.GetLogicalDrives()
    kinds = {f"{c}:\\": k.GetDriveTypeW(f"{c}:\\") for i, c in enumerate(string.ascii_uppercase) if mask >> i & 1}
    return sorted((r for r, kind in kinds.items() if kind in (2, 3, 4, 6)), key=lambda r: (kinds[r] == 4, r))


def _label(root):
    import ctypes
    buf = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0)
    return buf.value if ok else ""


def _look_for_drive(out):
    try:
        drives = _drives()
    except Exception:
        drives = []
    home = os.path.expanduser("~")
    for root in drives + [home, os.path.join(home, "Google Drive")]:
        try:
            hit = [os.path.join(root, n) for n in MY_DRIVE if os.path.isdir(os.path.join(root, n))]
            if not hit and root in drives and "google drive" in _label(root).lower():
                # the folder carries a name in another language: it is the one that is not hidden
                subs = [e.path for e in os.scandir(root) if e.is_dir() and e.name[:1] not in ".$"]
                hit = subs if len(subs) == 1 else []
            out.extend(os.path.join(h, SUBFOLDER) for h in hit[:1])
        except Exception:
            continue


def detect(timeout=6.0):
    """Suggested watch folders: `AutoClip` inside every Google Drive "My Drive" found on this computer.

    The looking is given `timeout` seconds; a disk that does not answer in time is simply left out."""
    out = []
    t = threading.Thread(target=_look_for_drive, args=(out,), daemon=True)
    t.start()
    t.join(timeout)
    return list(out)


# ---------------------------------------------------------------- notes left in the folder
def _write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.rstrip() + "\n")


def _drop(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _result_folder(folder, name, entry):
    base = os.path.join(folder, DONE_DIR)
    if entry and entry.get("res") and os.path.basename(str(entry["res"])) == entry["res"]:
        old = os.path.join(base, entry["res"])
        try:  # the same video, started again: carry on in its folder (as long as that holds no clips)
            if not any(f.lower().endswith(project.VIDEO_EXT) for f in os.listdir(old)):
                return old
        except OSError:
            pass
    return _unique(os.path.join(base, _clean(os.path.splitext(name)[0])), folder=True)


def _reason(err):
    if type(err) is RuntimeError:  # our own messages explain themselves
        return str(err)
    return f"เกิดข้อผิดพลาดในโปรแกรม ({type(err).__name__}: {str(err)[:200]})"


def _deliver(res, proj, stem):
    """Copy the rendered clips and their captions into the result folder. Returns how many."""
    short, n = _clean(stem, 40), 0
    for clip, mp4 in project.rendered(proj):
        base = os.path.join(res, f"{short}-{int(clip['uid']):02d}")
        shutil.copyfile(mp4, base + ".mp4")
        _write(base + ".txt", project.post_text(clip))
        n += 1
    return n


def _put_away(path):
    """Move a video that has been dealt with (and its text file) out of the way. False if it is still there."""
    if not os.path.exists(path):
        return True
    dest = os.path.join(os.path.dirname(path), ORIG_DIR)
    try:
        os.makedirs(dest, exist_ok=True)
        os.replace(path, _unique(os.path.join(dest, os.path.basename(path))))
    except OSError:
        return False
    side = os.path.splitext(path)[0] + ".txt"
    if os.path.isfile(side):
        try:
            os.replace(side, _unique(os.path.join(dest, os.path.basename(side))))
        except OSError:
            pass
    return True


def _finish(path, res, proj, err, notes=()):
    """Put the outcome of one video into its result folder, then move the video out of the way. `notes`: what the
    user should know about clips that did get made (it goes into a text file beside them).

    Raises OSError while the folder is out of reach (nothing is lost: it is tried again at the next look)."""
    name = os.path.basename(path)
    os.makedirs(res, exist_ok=True)
    if err is None:
        n = _deliver(res, proj, os.path.splitext(name)[0])
        _drop(os.path.join(res, FAILED))
        text = f"✅ {name} → {n} คลิป"
        if notes:
            _write(os.path.join(res, NOTE),
                   f"AutoClip ทำวิดีโอ \"{name}\" ได้ {n} คลิป ({time.strftime('%d/%m/%Y %H:%M')}) "
                   "แต่มีเรื่องที่ควรรู้\n\n" + "\n".join(f"- {t}" for t in notes))
            text += f" · มีหมายเหตุ (ไฟล์ {NOTE})"
        else:
            _drop(os.path.join(res, NOTE))
    else:
        reason = _reason(err)
        _write(os.path.join(res, FAILED),
               f"AutoClip ทำวิดีโอ \"{name}\" ไม่สำเร็จ ({time.strftime('%d/%m/%Y %H:%M')})\n\n"
               f"เหตุผล: {reason}\n\n"
               f"อยากให้ลองใหม่: ย้ายไฟล์วิดีโอจากโฟลเดอร์ \"{ORIG_DIR}\" กลับไปไว้ที่โฟลเดอร์ชั้นบน\n"
               "(รายละเอียดเพิ่มเติมอยู่ในหน้าต่างดำของโปรแกรมบนคอม)")
        text = f"❌ {name}: {reason[:120]}"
    _drop(os.path.join(res, WORKING))
    moved = _put_away(path)
    with _lock:
        key = _key(path)
        if moved:
            _book.pop(key, None)
        else:  # still in the way (in use?): remember it, so it is not cut again as long as it stays the same
            try:
                st = os.stat(path)
                _book[key] = {"size": st.st_size, "mtime": st.st_mtime, "state": "held", "tries": 0}
            except OSError:
                _book.pop(key, None)
        _save_book()
        _active.pop(key, None)
        _seen.pop(path, None)
        _unready.pop(key, None)
    _event(text)


def _started(key):
    with _lock:
        entry = _book.get(key)
        if entry is not None:
            entry.update(state="working", tries=int(entry.get("tries", 0)) + 1)
            _save_book()


def _ended(path, res, proj, err, notes=()):
    if isinstance(err, phone.NotReady):  # it was still arriving after all: leave it where it is, look again later
        key = _key(path)
        with _lock:
            _unready[key] = _unready.get(key, 0) + 1
            again = _unready[key] < MAX_TRIES
            if again:
                _active.pop(key, None)
                _seen.pop(path, None)
        if again:
            _log(f"{os.path.basename(path)} ยังมาไม่ครบ จะดูใหม่อีกครั้ง")
            return
        err = RuntimeError("ไฟล์นี้เปลี่ยนอยู่ตลอดจนอ่านให้ครบไม่ได้ (แอปซิงก์ยังส่งไม่เสร็จ หรือมีโปรแกรมอื่นกำลังเขียนไฟล์)")
    notes = tuple(notes or ())
    try:
        _finish(path, res, proj, err, notes)
    except OSError as e:
        with _lock:
            _pending.append((path, res, proj, err, notes))
        _event(f"ยังส่งผลของ {os.path.basename(path)} กลับเข้าโฟลเดอร์ไม่ได้ ({e.strerror or e}) จะลองใหม่เอง")
    except Exception as e:  # a fault of ours while putting the result back: say so in the folder, do not hang
        _log(traceback.format_exc()[-1500:])
        try:
            _finish(path, res, None, e)
        except Exception:
            with _lock:
                _active.pop(_key(path), None)


def _retry_pending():
    with _lock:
        waiting, _pending[:] = list(_pending), []
    for item in waiting:
        try:
            _finish(*item)
        except OSError:
            with _lock:
                _pending.append(item)


# ---------------------------------------------------------------- looking at the folder
def _settled(path, size, mtime, now):
    """True once the file has stopped changing for SETTLE seconds and can be opened."""
    seen = _seen.get(path)
    if not seen or seen[:2] != (size, mtime):
        _seen[path] = (size, mtime, now)
        return False
    if now - seen[2] < SETTLE:
        return False
    try:
        with open(path, "rb") as f:
            f.read(1)
    except OSError:
        return False
    return True


def _take(folder, path, size, mtime, entry, cfg):
    """Queue one video. Called with _lock held."""
    key, name = _key(path), os.path.basename(path)
    same = bool(entry) and (entry.get("size"), entry.get("mtime")) == (size, mtime)
    tries = int(entry.get("tries", 0)) if same else 0
    res = _result_folder(folder, name, entry)
    os.makedirs(res, exist_ok=True)
    _book[key] = {"size": size, "mtime": mtime, "tries": tries, "state": "queued", "res": os.path.basename(res)}
    _save_book()
    if tries >= MAX_TRIES:
        _active[key] = None
        _ended(path, res, None, RuntimeError(f"เริ่มทำไปแล้ว {tries} ครั้งแต่ไม่จบ (โปรแกรมถูกปิดหรือค้างกลางคัน)"))
        return
    _write(os.path.join(res, WORKING),
           f"AutoClip รับวิดีโอ \"{name}\" แล้ว ({time.strftime('%d/%m/%Y %H:%M')}) กำลังตัดและเรนเดอร์ให้\n"
           "พอเสร็จ ไฟล์นี้จะหายไป แล้วมีคลิปกับแคปชันขึ้นมาในโฟลเดอร์นี้แทน")
    local = os.path.join(phone.UPLOAD_DIR, f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}", name)
    mode = clip_mode(cfg)  # as set in tab ① at this moment: the cutting style, and its number and length
    n, lo, hi = clip_plan(cfg, mode)
    split = splits(cfg, mode)
    _active[key] = phone.enqueue(
        name, local, _context(path), n, auto=True, fetch=path, origin="drive", span=(lo, hi), split=split, mode=mode,
        on_start=lambda job, k=key: _started(k),
        on_done=lambda job, proj, err, p=path, r=res: _ended(p, r, proj, err, job.get("notes")))
    _log(f"รับ {name} เข้าคิว ({'' if mode == 'sell' else style_name(mode) + ' · '}{n} คลิป ยาว {lo}–{hi} วินาที"
         + (" · หลายสินค้า = สินค้าละคลิป)" if split else ")"))


def scan(folder):
    """One look at the folder: queue the videos that have arrived whole, put back outcomes that were held up."""
    _state["scanned"] = time.time()
    if not os.path.isdir(folder):
        _state.update(problem="ไม่พบโฟลเดอร์นี้ในตอนนี้ — แอปซิงก์ (เช่น Google Drive for desktop) เปิดอยู่หรือเปล่า",
                      arriving=[], later=[])
        return
    _retry_pending()
    try:
        found = videos(folder)
    except OSError as e:
        _state.update(problem=f"อ่านโฟลเดอร์ไม่ได้: {e.strerror or e}", arriving=[], later=[])
        return
    now, cfg, here, arriving, later = time.time(), load_settings(), set(), [], []
    with _lock:
        for path, size, mtime in found:
            key, name = _key(path), os.path.basename(path)
            here.add(key)
            if key in _active:
                continue
            entry = _book.get(key)
            if entry and entry.get("state") == "held" and (entry.get("size"), entry.get("mtime")) == (size, mtime):
                continue
            if not _settled(path, size, mtime, now):
                arriving.append(name)
            elif len(_active) >= MAX_ACTIVE:
                later.append(name)
            else:
                try:
                    _take(folder, path, size, mtime, entry, cfg)
                except OSError as e:
                    _state["problem"] = f"เขียนลงโฟลเดอร์ไม่ได้: {e.strerror or e}"
                    return
        root = _key(folder)
        gone = [k for k in _book if k not in here and k not in _active and os.path.dirname(k) == root]
        for k in gone:
            del _book[k]
        if gone:
            _save_book()
        for p in [p for p in _seen if _key(p) not in here]:
            del _seen[p]
    _state.update(problem="", arriving=arriving, later=later)


def _keep_awake(on):
    """Windows: while watching, the computer must not fall asleep on its own (the screen may still turn off)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000000 | (0x00000001 if on else 0)))
    except Exception:
        pass


def _loop(folder, stop):
    awake, last = None, ""
    try:
        while True:
            try:
                want = bool(load_settings().get("watch_awake", True))
                if want != awake:
                    awake = want
                    _keep_awake(awake)
                scan(folder)
            except Exception:
                _state["problem"] = "เกิดข้อผิดพลาดระหว่างดูโฟลเดอร์ (รายละเอียดอยู่ในหน้าต่างดำของโปรแกรม)"
                trace = traceback.format_exc()[-1500:]
                if trace != last:  # the same fault every 20 seconds is said once
                    last = trace
                    _log(trace)
            if stop.wait(SCAN_EVERY):
                break
    finally:
        _keep_awake(False)


# ---------------------------------------------------------------- start / stop
def running():
    t = _state["thread"]
    return bool(t and t.is_alive())


def _launch(folder):
    _halt()
    with _lock:
        _book.clear()
        _book.update(_load_book())
        _seen.clear()
    stop = threading.Event()
    t = threading.Thread(target=_loop, args=(folder, stop), daemon=True)
    _state.update(thread=t, stop=stop, folder=folder, problem="", arriving=[], later=[], scanned=0.0)
    t.start()


def _halt():
    t, stop = _state["thread"], _state["stop"]
    if stop:
        stop.set()
    if t and t.is_alive() and t is not threading.current_thread():
        t.join(timeout=5)
    _state.update(thread=None, stop=None)


def start(folder, remember=True):
    """Start watching `folder` (made if only its last part is missing). Raises ValueError with a Thai message."""
    folder = check(folder)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as e:
        raise ValueError(f"สร้างโฟลเดอร์ไม่ได้: {e.strerror or e}") from e
    _launch(folder)
    if remember:
        save_settings({"watch_folder": folder, "watch_on": True})
    return folder


def stop(remember=True):
    """Stop looking at the folder. Videos already taken are still finished and put back."""
    _halt()
    if remember:
        save_settings({"watch_on": False})


def autostart():
    """At program start: carry on watching if it was on. The folder may show up later (the sync app starts slower)."""
    try:
        cfg = load_settings()
        if cfg.get("watch_on") and cfg.get("watch_folder"):
            _launch(cfg["watch_folder"])
            _log(f"เฝ้าโฟลเดอร์ {cfg['watch_folder']}")
    except Exception:
        _log(traceback.format_exc()[-800:])


# ---------------------------------------------------------------- for the screen
def status_md():
    """What the panel on the PC shows (Markdown)."""
    if not running():
        return "⚪ ยังไม่ได้เฝ้าโฟลเดอร์"
    seen = time.strftime("%H:%M:%S", time.localtime(_state["scanned"])) if _state["scanned"] else "กำลังเริ่ม…"
    lines = [f"🟢 **กำลังเฝ้า** `{_state['folder']}` · ดูล่าสุด {seen}"]
    if _state["problem"]:
        lines.append(f"- ⚠️ {_state['problem']}")
    with _lock:
        jobs = [j for j in _active.values() if j]
        held = len(_pending)
    for j in jobs:
        if j["state"] == "working":
            lines.append(f"- ⏳ กำลังทำ **{j['name']}** — {j['status'] or 'เริ่มงาน…'} · {j['progress'] * 100:.0f}%")
    queued = [j["name"] for j in jobs if j["state"] == "queued"] + list(_state["later"])
    if queued:
        lines.append("- รอคิว: " + ", ".join(queued[:6]) + (" …" if len(queued) > 6 else ""))
    if _state["arriving"]:
        lines.append("- เพิ่งมาถึง (รอให้ไฟล์มาครบ): " + ", ".join(_state["arriving"][:6]))
    if held:
        lines.append(f"- ⚠️ มีผลลัพธ์ {held} งานที่ยังส่งกลับเข้าโฟลเดอร์ไม่ได้ (จะลองใหม่เอง)")
    if len(lines) == 1:
        lines.append("- ยังไม่มีวิดีโอรออยู่ในโฟลเดอร์")
    for at, text in list(_events)[:4]:
        lines.append(f"- {time.strftime('%H:%M', time.localtime(at))} {text}")
    return "\n".join(lines)
