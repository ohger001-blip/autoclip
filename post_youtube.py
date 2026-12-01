"""YouTube: connect a channel (OAuth for desktop apps) and upload Shorts with the resumable upload protocol."""
import json
import os
import time
import urllib.parse

import accounts
import net
import oauth_local

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
CHUNK = 8 * 1024 * 1024  # resumable chunks must be multiples of 256 KB
PORTS = range(8731, 8741)

HINTS = {
    "invalid_grant": "การเชื่อมต่อ YouTube หมดอายุหรือถูกยกเลิก → กด \"เชื่อมต่อ YouTube\" ใหม่ "
                     "(ถ้าแอปใน Google Cloud ยังเป็นโหมด Testing จะหมดอายุทุก 7 วัน ให้กด Publish app ตามคู่มือ)",
    "invalid_client": "Client ID หรือ Client secret ไม่ถูกต้อง ตรวจว่าคัดลอกมาครบและเป็นชนิด Desktop app",
    "quotaExceeded": "โควตาอัปโหลดผ่าน API ของวันนี้หมดแล้ว (รีเซ็ตประมาณ 14:00–15:00 น. ตามเวลาไทย)",
    "uploadLimitExceeded": "ช่องนี้อัปโหลดครบจำนวนที่ YouTube อนุญาตในช่วงนี้แล้ว ลองใหม่ภายหลัง",
    "youtubeSignupRequired": "บัญชี Google นี้ยังไม่มีช่อง YouTube สร้างช่องก่อนแล้วเชื่อมต่อใหม่",
    "accessNotConfigured": "ยังไม่ได้เปิดใช้ YouTube Data API v3 ในโปรเจกต์ Google Cloud (ขั้นที่ 2 ของคู่มือ)",
    "insufficientPermissions": "สิทธิ์ที่อนุญาตไว้ไม่พอ กด \"เชื่อมต่อ YouTube\" ใหม่และติ๊กอนุญาตทุกข้อ",
    "invalidPublishAt": "เวลาที่ตั้งไว้ใช้ไม่ได้ (ต้องเป็นเวลาในอนาคต)",
}


def _hinted(e):
    hint = HINTS.get(e.code)
    return net.ApiError(f"{hint} [{e.code}]", e.status, e.code, e.body) if hint else e


def connected():
    return bool(accounts.get("youtube").get("refresh_token"))


def status_text():
    a = accounts.get("youtube")
    if a.get("refresh_token"):
        return f"✅ เชื่อมต่อแล้ว · ช่อง **{a.get('channel') or 'ไม่ทราบชื่อ'}**"
    if a.get("client_id"):
        return "บันทึก Client ID ไว้แล้ว แต่ยังไม่ได้กดเชื่อมต่อ"
    return "ยังไม่ได้เชื่อมต่อ"


def connect(client_id="", client_secret="", open_browser=True, timeout=240):
    """Sign in with Google in the browser and keep a refresh token. Empty arguments reuse the saved values."""
    a = accounts.get("youtube")
    cid = (client_id or "").strip() or a.get("client_id")
    sec = (client_secret or "").strip() or a.get("client_secret")
    if not cid or not sec:
        raise ValueError("ใส่ Client ID และ Client secret ก่อน (ดูวิธีตั้งค่าด้านล่าง)")
    state = oauth_local.new_state()
    verifier, challenge = oauth_local.pkce()

    def auth_url(redirect):
        return AUTH + "?" + urllib.parse.urlencode({
            "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
            "access_type": "offline", "prompt": "consent", "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256"})

    got, redirect = oauth_local.wait_for_redirect(auth_url, PORTS, "/", state, timeout, open_browser)
    try:
        tok = net.call("POST", TOKEN, "ขอสิทธิ์จาก Google", data={
            "code": got["code"], "client_id": cid, "client_secret": sec, "redirect_uri": redirect,
            "grant_type": "authorization_code", "code_verifier": verifier})
    except net.ApiError as e:
        raise _hinted(e)
    if not tok.get("refresh_token"):
        raise net.ApiError("Google ไม่ได้ส่งสิทธิ์แบบใช้ต่อเนื่องมาให้ ลองกดเชื่อมต่ออีกครั้ง")
    if "youtube.upload" not in (tok.get("scope") or "youtube.upload"):
        raise net.ApiError("ยังไม่ได้ติ๊กอนุญาตให้อัปโหลดวิดีโอ กดเชื่อมต่อใหม่แล้วติ๊กอนุญาตทุกข้อ")
    accounts.put("youtube", {"client_id": cid, "client_secret": sec, "refresh_token": tok["refresh_token"],
                             "access_token": tok.get("access_token"),
                             "expires": time.time() + float(tok.get("expires_in", 0)), "channel": None,
                             "channel_id": None})
    try:
        ch = channel()
    except Exception:
        ch = None  # only for display; uploading does not need it
    if ch:
        accounts.put("youtube", {"channel": ch["title"], "channel_id": ch["id"]})
    return status_text()


def disconnect():
    a = accounts.get("youtube")
    accounts.clear("youtube")
    if a.get("client_id"):  # keep the app credentials so reconnecting is one click
        accounts.put("youtube", {"client_id": a["client_id"], "client_secret": a.get("client_secret")})


def _token():
    a = accounts.get("youtube")
    if not a.get("refresh_token"):
        raise net.ApiError("ยังไม่ได้เชื่อมต่อ YouTube (แท็บ ⑤ → บัญชีที่เชื่อมต่อ)")
    if a.get("access_token") and a.get("expires", 0) > time.time() + 120:
        return a["access_token"]
    try:
        tok = net.call("POST", TOKEN, "ต่ออายุสิทธิ์ YouTube", data={
            "client_id": a["client_id"], "client_secret": a["client_secret"],
            "refresh_token": a["refresh_token"], "grant_type": "refresh_token"})
    except net.ApiError as e:
        raise _hinted(e)
    accounts.put("youtube", {"access_token": tok["access_token"],
                             "expires": time.time() + float(tok.get("expires_in", 0))})
    return tok["access_token"]


def channel():
    """{'id', 'title'} of the connected channel, or None when the account has no channel."""
    data = net.call("GET", API + "/channels", "อ่านข้อมูลช่อง", params={"part": "snippet", "mine": "true"},
                    headers={"Authorization": f"Bearer {_token()}"})
    items = data.get("items") or []
    return {"id": items[0]["id"], "title": items[0]["snippet"]["title"]} if items else None


# ---------------------------------------------------------------- metadata limits
def clean_title(text, limit=100):
    t = " ".join(str(text or "").replace("<", "").replace(">", "").split())
    return (t[:limit - 1].rstrip() + "…") if len(t) > limit else (t or "คลิปรีวิว")


def clean_description(text, max_bytes=4900):
    t = str(text or "").replace("<", "").replace(">", "")
    while len(t.encode("utf-8")) > max_bytes:  # the limit is in bytes; a Thai character takes three
        t = t[:-20]
    return t


def fit_tags(tags, limit=450):
    out, used = [], 0
    for t in tags or []:
        t = str(t).lstrip("#").replace("<", "").replace(">", "").replace(",", " ").strip()
        cost = len(t) + (2 if " " in t else 0) + 1
        if t and t not in out and used + cost <= limit:
            out.append(t)
            used += cost
    return out


def rfc3339(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ts))


# ---------------------------------------------------------------- upload
def upload(path, title, description, tags=(), privacy="public", publish_at=None, category="22", progress=None):
    """Upload one video. `publish_at` (epoch seconds) uploads it private and lets YouTube publish it then.

    Returns {'id', 'url', 'studio', 'privacy', 'publish_at'} - `privacy` is what YouTube says it stored.
    """
    progress = progress or (lambda f: None)
    size = os.path.getsize(path)
    status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}
    if publish_at:
        status.update(privacyStatus="private", publishAt=rfc3339(publish_at))
    body = {"snippet": {"title": clean_title(title), "description": clean_description(description),
                        "tags": fit_tags(tags), "categoryId": str(category),
                        "defaultLanguage": "th", "defaultAudioLanguage": "th"},
            "status": status}
    try:
        r = net.request("POST", UPLOAD, params={"uploadType": "resumable", "part": "snippet,status"},
                        headers={"Authorization": f"Bearer {_token()}",
                                 "Content-Type": "application/json; charset=UTF-8",
                                 "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"},
                        content=json.dumps(body, ensure_ascii=False).encode("utf-8"))
        session = r.headers.get("location")
        if r.status_code != 200 or not session:
            net.parse(r, "เริ่มอัปโหลด YouTube")
            raise net.ApiError("YouTube ไม่ได้ให้ที่อยู่สำหรับอัปโหลดกลับมา")
        video = _send(session, path, size, progress)
    except net.ApiError as e:
        raise _hinted(e)
    st = video.get("status") or {}
    vid = video["id"]
    return {"id": vid, "url": f"https://youtube.com/shorts/{vid}", "studio": f"https://studio.youtube.com/video/{vid}/edit",
            "privacy": st.get("privacyStatus"), "publish_at": st.get("publishAt")}


def _send(session, path, size, progress):
    sent, failures = 0, 0
    while True:
        data = net.read_slice(path, sent, CHUNK)
        try:
            r = net.request("PUT", session, timeout=300, content=data, headers={
                "Content-Length": str(len(data)), "Content-Range": f"bytes {sent}-{sent + len(data) - 1}/{size}"})
        except net.ApiError:
            r = None
        if r is not None and r.status_code in (200, 201):
            progress(1.0)
            return r.json()
        if r is not None and r.status_code == 308:
            sent = _next_byte(r)
            failures = 0
            progress(sent / size)
            continue
        if r is not None and r.status_code not in (500, 502, 503, 504):
            net.parse(r, "อัปโหลด YouTube")
            raise net.ApiError(f"อัปโหลด YouTube ไม่สำเร็จ (HTTP {r.status_code})")
        failures += 1
        if failures > 5:
            if r is not None:
                net.parse(r, "อัปโหลด YouTube")
            raise net.ApiError("อัปโหลด YouTube ไม่สำเร็จ: การเชื่อมต่อหลุดหลายครั้ง ลองใหม่อีกครั้ง")
        time.sleep(min(2 ** failures, 20))
        try:  # ask how much arrived, then carry on from there
            q = net.request("PUT", session, headers={"Content-Length": "0", "Content-Range": f"bytes */{size}"})
        except net.ApiError:
            continue
        if q.status_code in (200, 201):  # the last chunk had arrived after all
            progress(1.0)
            return q.json()
        if q.status_code == 308:
            sent = _next_byte(q)


def _next_byte(r):
    rng = r.headers.get("range")  # "bytes=0-8388607"; absent when nothing is stored yet
    return int(rng.rsplit("-", 1)[1]) + 1 if rng else 0
