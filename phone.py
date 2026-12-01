"""Phone page: a small read-only web page on the home network for pulling finished clips onto a phone.

Shopee Video has no posting API and a TikTok post with a product basket is finished in the app, so the
last step happens on the phone: this page lists the rendered clips with a download button and a
copy-caption button. It listens on the local network only, and the address carries a private key.
"""
import base64
import html
import http.server
import io
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import urllib.parse

import accounts
import net
import project

PORT = 8787
_state = {"server": None, "key": None, "port": None}
_lock = threading.Lock()
_NAME_RE = re.compile(r"[\w\-]+")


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


def running():
    return _state["server"] is not None


def url():
    return f"http://{lan_ip()}:{_state['port']}/{_state['key']}/" if running() else ""


def start(remember=True):
    """Start the page (if it is not running yet) and return its address."""
    with _lock:
        if not running():
            saved = accounts.get("phone")
            key = saved.get("key") or secrets.token_urlsafe(9)
            server, last = None, None
            for port in range(int(saved.get("port") or PORT), int(saved.get("port") or PORT) + 6):
                try:
                    server = net.LocalServer(("0.0.0.0", port), Handler)
                    break
                except OSError as e:
                    last = e
            if server is None:
                raise RuntimeError(f"เปิดหน้ามือถือไม่ได้: พอร์ต {PORT} ถูกใช้อยู่ ({last})")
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
    """Rendered file of clip `uid` in project `name` - only ever a clipNN.mp4 inside an AutoClip project."""
    if not _NAME_RE.fullmatch(name or "") or not str(uid).isdigit():
        return None
    folder = os.path.join(project.OUT_ROOT, name)
    path = os.path.join(folder, f"clip{int(uid):02d}.mp4")
    return path if os.path.isfile(path) and os.path.isfile(os.path.join(folder, project.FILE)) else None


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
<title>AutoClip · คลิปพร้อมโพสต์</title>
<style>
body{margin:0;font-family:-apple-system,"Noto Sans Thai","Sarabun",sans-serif;background:#111318;color:#eee}
header{padding:12px 16px;background:#111318;border-bottom:1px solid #2a2e37}
h1{font-size:18px;margin:0 0 4px}
.tip,summary{font-size:13px;color:#aab2c0;line-height:1.5}
details p{font-size:13px;color:#aab2c0;line-height:1.6;margin:6px 0}
h2{font-size:14px;margin:18px 16px 8px;color:#f59e0b;word-break:break-all}
.card{background:#1b1e26;border-radius:14px;margin:0 12px 14px;padding:12px}
video{width:100%;max-height:52vh;border-radius:10px;background:#000;display:block}
.name{font-weight:600;margin:10px 0 6px}
.cap{white-space:pre-wrap;font-size:14px;line-height:1.5;color:#d6d9e0;background:#12141a;border-radius:8px;
padding:10px;margin-bottom:10px;-webkit-user-select:text;user-select:text}
.row{display:flex;gap:8px}
.btn{flex:1;text-align:center;font:600 15px inherit;padding:13px 6px;border-radius:10px;border:0;
text-decoration:none;color:#111;background:#f59e0b}
.btn.alt{background:#2e3440;color:#fff}
.posted{font-size:12px;color:#8fd19e;margin-top:8px}
.empty{padding:40px 20px;text-align:center;color:#aab2c0;line-height:1.7}
</style></head><body>
<header><h1>AutoClip · คลิปพร้อมโพสต์</h1>
<div class="tip">ดาวน์โหลดคลิปลงเครื่อง แล้วคัดลอกแคปชันไปวางในแอป Shopee / TikTok · ดึงจอลงเพื่อรีเฟรช</div>
<details><summary>วิธีเก็บคลิปลงอัลบั้ม และเคล็ดลับความคมชัด</summary>
<p><b>Android:</b> กดดาวน์โหลดแล้วคลิปจะอยู่ในแกลเลอรี (โฟลเดอร์ Download)</p>
<p><b>iPhone:</b> กดดาวน์โหลด → เปิดแอป "ไฟล์" → ดาวน์โหลด → กดค้างที่คลิป → แชร์ → "บันทึกวิดีโอ"</p>
<p><b>TikTok:</b> ในหน้าก่อนโพสต์ เปิดตัวเลือกอัปโหลดคุณภาพสูง (ถ้าแอปของคุณมี) คลิปจะคมกว่า</p>
</details></header>
__BODY__
<script>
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


def page_html():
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
        parts.append('<div class="empty">ยังไม่มีคลิปที่เรนเดอร์แล้ว<br>เรนเดอร์คลิปในแท็บ ④ บนคอม แล้วกลับมารีเฟรชหน้านี้</div>')
    return PAGE.replace("__BODY__", "\n".join(parts))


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

    def _serve(self, body):
        try:
            u = urllib.parse.urlparse(self.path)
            parts = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
            key = _state["key"] or ""
            if not parts or not key or not secrets.compare_digest(parts[0].encode(), key.encode()):
                return self._bytes(404, b"not found", "text/plain", body)
            rest = parts[1:]
            if not rest:
                if not u.path.endswith("/"):  # relative links on the page need the trailing slash
                    self.send_response(301)
                    self.send_header("Location", u.path + "/")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                return self._bytes(200, page_html().encode("utf-8"), "text/html; charset=utf-8", body)
            if len(rest) == 3 and rest[0] in ("v", "t"):
                uid, _, ext = rest[2].partition(".")
                mp4 = _clip_path(rest[1], uid)
                if mp4 and rest[0] == "v" and ext == "mp4":
                    dl = "dl=1" in (u.query or "")
                    stamp = rest[1].rsplit("_", 1)[-1]
                    return self._file(mp4, "video/mp4", f"clip{int(uid):02d}_{stamp}.mp4" if dl else None, body)
                if mp4 and rest[0] == "t" and ext == "jpg":
                    jpg = _thumb(mp4)
                    if jpg:
                        return self._file(jpg, "image/jpeg", None, body)
            return self._bytes(404, b"not found", "text/plain", body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _bytes(self, status, data, ctype, body=True):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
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
