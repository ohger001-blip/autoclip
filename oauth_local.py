"""Sign-in in the user's browser with the answer coming back to this computer (OAuth loopback redirect)."""
import base64
import hashlib
import http.server
import secrets
import threading
import time
import urllib.parse
import webbrowser

import net

PAGE = """<!doctype html><html lang="th"><meta charset="utf-8"><title>AutoClip</title>
<body style="font-family:sans-serif;text-align:center;padding-top:15vh;background:#111;color:#eee">
<h2>{title}</h2><p>{text}</p></body></html>"""


def new_state():
    return secrets.token_urlsafe(16)


def pkce(hex_challenge=False):
    """(verifier, challenge). Standard S256 = base64url of the SHA-256; TikTok desktop wants the hex digest."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii"))
    if hex_challenge:
        return verifier, digest.hexdigest()
    return verifier, base64.urlsafe_b64encode(digest.digest()).rstrip(b"=").decode("ascii")


def wait_for_redirect(make_auth_url, ports, path="/", state=None, timeout=240, open_browser=True, host="127.0.0.1"):
    """Open the sign-in page and wait for the provider to redirect back to http://<host>:<port><path>.

    make_auth_url(redirect_uri) -> the URL to open. `ports`: candidates to listen on (first free one wins).
    `state`: if given, the answer must carry the same value.
    Returns (query parameters as dict, redirect_uri). Raises RuntimeError on refusal, timeout or no free port.
    """
    got = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 30  # a browser's idle spare connection must not hold a thread forever

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            if u.path.rstrip("/") != path.rstrip("/") or not ({"code", "error"} & set(q)):
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            ok = "code" in q and (state is None or q.get("state") == state)
            if "code" in q and not ok:
                q = {"error": "state_mismatch", "error_description": "คำตอบไม่ตรงกับคำขอ ลองกดเชื่อมต่อใหม่"}
            body = PAGE.format(title="เชื่อมต่อสำเร็จ" if ok else "เชื่อมต่อไม่สำเร็จ",
                               text="ปิดหน้านี้ แล้วกลับไปที่ AutoClip ได้เลย" if ok
                               else (q.get("error_description") or q.get("error") or "")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            got.update(q)

        def log_message(self, *a):
            pass

    server = None
    ports = list(ports)
    for port in ports:
        try:
            server = net.LocalServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if server is None:
        raise RuntimeError(f"พอร์ต {ports[0]} ถูกโปรแกรมอื่นใช้อยู่ ปิดโปรแกรมนั้นแล้วลองใหม่")
    redirect_uri = f"http://{host}:{server.server_address[1]}{path}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = make_auth_url(redirect_uri)
        if open_browser:
            webbrowser.open(url)
        end = time.time() + timeout
        while time.time() < end and not got:
            time.sleep(0.2)
    finally:
        server.shutdown()
        server.server_close()
    if not got:
        raise RuntimeError("รอการอนุญาตในเบราว์เซอร์นานเกินไป ลองกดเชื่อมต่ออีกครั้ง")
    if "code" not in got:
        raise RuntimeError("ไม่ได้รับอนุญาต: " + (got.get("error_description") or got.get("error") or "ไม่ทราบสาเหตุ"))
    return got, redirect_uri
