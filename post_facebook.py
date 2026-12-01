"""Facebook: publish Reels to a Page with the Graph API (start -> upload -> finish)."""
import os
import time

import accounts
import net

GRAPH = "https://graph.facebook.com"
VERSION = "v25.0"  # override with "api_version" in the facebook section of accounts.json
MIN_S, MAX_S = 3, 90  # Reels length accepted by the API
SCHEDULE_MIN, SCHEDULE_MAX = 10 * 60, 29 * 86400  # scheduled time: more than 10 minutes, within 29 days

HINTS = {
    "190": "โทเคน Facebook ใช้ไม่ได้หรือหมดอายุ → สร้าง Access Token ใหม่ใน Graph API Explorer แล้วกดเชื่อมต่ออีกครั้ง",
    "200": "แอปยังไม่ได้รับสิทธิ์จัดการโพสต์ของเพจนี้ → ตอนสร้าง Access Token ให้เพิ่มสิทธิ์ pages_manage_posts, "
           "pages_read_engagement, pages_show_list และเลือกเพจให้ครบ",
    "10": "แอปยังไม่ได้รับสิทธิ์ที่ต้องใช้ → ตรวจสิทธิ์ pages_manage_posts ตามคู่มือ",
    "100": "Facebook ไม่รับค่าที่ส่งไป (เช่น เวลาตั้งโพสต์ต้องห่างจากตอนนี้เกิน 10 นาที และไม่เกิน 29 วัน)",
}


def _hinted(e):
    hint = HINTS.get(e.code.split("/")[0])
    return net.ApiError(f"{hint}\n[{e}]", e.status, e.code, e.body) if hint else e


def _url(path):
    return f"{GRAPH}/{accounts.get('facebook').get('api_version') or VERSION}/{path}"


def connected():
    return _page() is not None


def _page():
    a = accounts.get("facebook")
    return next((p for p in a.get("pages") or [] if p["id"] == a.get("page_id")), None)


def pages():
    """[(name, id)] of the Pages found at the last connect."""
    return [(p["name"], p["id"]) for p in accounts.get("facebook").get("pages") or []]


def status_text():
    p = _page()
    if p:
        return f"✅ เชื่อมต่อแล้ว · เพจ **{p['name']}**"
    return "ยังไม่ได้เชื่อมต่อ"


def connect(app_id="", app_secret="", user_token=""):
    """Turn a short-lived user token (from Graph API Explorer) into Page tokens that do not expire."""
    a = accounts.get("facebook")
    app_id = (app_id or "").strip() or a.get("app_id")
    app_secret = (app_secret or "").strip() or a.get("app_secret")
    user_token = (user_token or "").strip()
    if not (app_id and app_secret and user_token):
        raise ValueError("ใส่ App ID, App Secret และ Access Token ให้ครบ (ดูวิธีตั้งค่าด้านล่าง)")
    try:
        long_user = net.call("GET", _url("oauth/access_token"), "แลกโทเคน Facebook", params={
            "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": app_secret,
            "fb_exchange_token": user_token})["access_token"]
        data = net.call("GET", _url("me/accounts"), "อ่านรายชื่อเพจ", params={
            "fields": "id,name,access_token", "limit": "100", "access_token": long_user})
    except net.ApiError as e:
        raise _hinted(e)
    found = [{"id": p["id"], "name": p.get("name") or p["id"], "token": p["access_token"]}
             for p in data.get("data") or [] if p.get("access_token")]
    if not found:
        raise net.ApiError("ไม่พบเพจที่โทเคนนี้จัดการได้ → ตอนกด Generate Access Token ต้องเลือกเพจที่จะโพสต์ "
                           "และเพิ่มสิทธิ์ pages_show_list, pages_read_engagement, pages_manage_posts")
    keep = a.get("page_id") if any(p["id"] == a.get("page_id") for p in found) else found[0]["id"]
    accounts.put("facebook", {"app_id": app_id, "app_secret": app_secret, "pages": found, "page_id": keep})
    return status_text()


def choose_page(page_id):
    if not any(p[1] == page_id for p in pages()):
        raise ValueError("ไม่พบเพจนี้ กดเชื่อมต่อ Facebook ใหม่")
    accounts.put("facebook", {"page_id": page_id})
    return status_text()


def disconnect():
    a = accounts.get("facebook")
    accounts.clear("facebook")
    if a.get("app_id"):
        accounts.put("facebook", {"app_id": a["app_id"], "app_secret": a.get("app_secret")})


def check(duration, publish_at=None, now=None):
    """Why this clip cannot be posted as a Reel (None when it can)."""
    if duration and not MIN_S <= duration <= MAX_S + 0.5:
        return f"Reels ผ่าน API รับคลิปยาว {MIN_S}–{MAX_S} วินาที (คลิปนี้ {duration:.0f} วินาที)"
    if publish_at:
        ahead = publish_at - (now or time.time())
        if ahead < SCHEDULE_MIN + 120:
            return "Facebook ตั้งเวลาได้เมื่อห่างจากตอนนี้เกิน 10 นาที (เผื่อเวลาอัปโหลดด้วย)"
        if ahead > SCHEDULE_MAX:
            return "Facebook ตั้งเวลาล่วงหน้าได้ไม่เกิน 29 วัน"
    return None


def upload(path, description, title="", publish_at=None, progress=None, wait=75):
    """Publish (or schedule) one Reel. Returns {'id', 'url', 'state'}; state: published | scheduled | processing."""
    page = _page()
    if not page:
        raise net.ApiError("ยังไม่ได้เชื่อมต่อเพจ Facebook (แท็บ ⑤ → บัญชีที่เชื่อมต่อ)")
    progress = progress or (lambda f: None)
    token, pid, size = page["token"], page["id"], os.path.getsize(path)
    try:
        start = net.call("POST", _url(f"{pid}/video_reels"), "เริ่มอัปโหลด Facebook",
                         data={"upload_phase": "start", "access_token": token})
        vid = str(start["video_id"])
        r = net.request("POST", start["upload_url"], timeout=300, content=net.file_chunks(path, progress=progress),
                        headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size),
                                 "Content-Type": "application/octet-stream", "Content-Length": str(size)})
        net.parse(r, "อัปโหลดไฟล์ไป Facebook")
        fin = {"access_token": token, "video_id": vid, "upload_phase": "finish",
               "video_state": "PUBLISHED", "description": description or ""}
        if title:
            fin["title"] = title
        if publish_at:
            fin.update(video_state="SCHEDULED", scheduled_publish_time=str(int(publish_at)))
        net.call("POST", _url(f"{pid}/video_reels"), "เผยแพร่ Reels", data=fin)
        state = _wait(vid, token, wait, "scheduled" if publish_at else "published")
    except net.ApiError as e:
        raise _hinted(e)
    return {"id": vid, "url": f"https://www.facebook.com/reel/{vid}", "state": state}


def _wait(vid, token, seconds, done):
    """Follow Facebook's processing for a while; an error there is raised, slowness is not."""
    end = time.time() + seconds
    while time.time() < end:
        try:
            st = net.call("GET", _url(vid), "ตรวจสถานะ Reels",
                          params={"fields": "status", "access_token": token}).get("status") or {}
        except net.ApiError:
            return "processing"  # published fine; only the status check failed
        for phase in ("uploading_phase", "processing_phase", "publishing_phase"):
            ph = st.get(phase) or {}
            if ph.get("status") == "error":
                errs = ph.get("errors") or ph.get("error") or []
                msg = "; ".join(str(e.get("message", e)) for e in errs) if isinstance(errs, list) else str(errs)
                raise net.ApiError(f"Facebook ประมวลผลคลิปไม่ผ่าน ({phase}): {msg or 'ไม่ระบุสาเหตุ'}")
        if st.get("video_status") in ("error", "upload_failed", "expired"):
            raise net.ApiError(f"Facebook ประมวลผลคลิปไม่ผ่าน ({st.get('video_status')})")
        if (st.get("publishing_phase") or {}).get("status") == "complete" or st.get("video_status") == "ready":
            return done
        time.sleep(4)
    return "processing"
