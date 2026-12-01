"""TikTok: send a clip to the creator's inbox as a draft (Content Posting API, "upload" mode).

The creator then opens the TikTok app, taps the inbox notification, adds caption / product link and posts.
"""
import json
import os
import time
import urllib.parse

import accounts
import net
import oauth_local

AUTH = "https://www.tiktok.com/v2/auth/authorize/"
API = "https://open.tiktokapis.com/v2/"
SCOPES = "user.info.basic,video.upload"
PORT, CALLBACK = 8765, "/callback/"
REDIRECT = f"http://127.0.0.1:{PORT}{CALLBACK}"  # must be registered in the TikTok app (Login Kit, Desktop)
MB = 1024 * 1024

HINTS = {
    "spam_risk_too_many_pending_share": "มีแบบร่างค้างในกล่องข้อความ TikTok ครบ 5 คลิปใน 24 ชั่วโมงแล้ว "
                                        "เปิดแอปไปโพสต์หรือลบแบบร่างเดิมก่อน แล้วส่งใหม่",
    "spam_risk_too_many_posts": "วันนี้บัญชีนี้โพสต์ผ่าน API ครบจำนวนที่ TikTok กำหนดแล้ว ลองใหม่พรุ่งนี้",
    "spam_risk_user_banned_from_posting": "TikTok ระงับการโพสต์ของบัญชีนี้อยู่",
    "access_token_invalid": "การเชื่อมต่อ TikTok หมดอายุ → กด \"เชื่อมต่อ TikTok\" ใหม่",
    "scope_not_authorized": "แอป TikTok ยังไม่ได้สิทธิ์ video.upload → เพิ่ม Content Posting API และ scope video.upload "
                            "ในหน้าแอป แล้วเชื่อมต่อใหม่",
    "invalid_client": "Client key หรือ Client secret ไม่ถูกต้อง (ถ้าใช้ Sandbox ต้องใช้ค่าของ Sandbox)",
    "invalid_grant": "รหัสอนุญาตใช้ไม่ได้หรือหมดอายุ ลองกดเชื่อมต่อใหม่",
    "rate_limit_exceeded": "ส่งถี่เกินไป รอสัก 1 นาทีแล้วลองใหม่",
}


def _fail(what, status, code, message, raw=""):
    hint = HINTS.get(code)
    text = f"{hint} [{code}]" if hint else f"{what} ไม่สำเร็จ ({code or status}): {message}"
    return net.ApiError(text, status, code, raw)


def connected():
    return bool(accounts.get("tiktok").get("refresh_token"))


def status_text():
    a = accounts.get("tiktok")
    if a.get("refresh_token"):
        return f"✅ เชื่อมต่อแล้ว · บัญชี **{a.get('name') or 'ไม่ทราบชื่อ'}**"
    return "ยังไม่ได้เชื่อมต่อ"


def _oauth(form, what):
    r = net.request("POST", API + "oauth/token/", data=form, headers={"Cache-Control": "no-cache"})
    try:
        data = r.json()
    except ValueError:
        raise net.ApiError(f"{what} ไม่สำเร็จ (HTTP {r.status_code}): {r.text[:300]}", r.status_code)
    if r.status_code >= 400 or data.get("error") or not data.get("access_token"):
        raise _fail(what, r.status_code, str(data.get("error") or ""),
                    data.get("error_description") or r.text[:300], r.text)
    return data


def _store(tok, extra=None):
    now = time.time()
    vals = {"access_token": tok["access_token"], "expires": now + float(tok.get("expires_in", 86400)),
            "open_id": tok.get("open_id")}
    if tok.get("refresh_token"):
        vals.update(refresh_token=tok["refresh_token"],
                    refresh_expires=now + float(tok.get("refresh_expires_in", 365 * 86400)))
    vals.update(extra or {})
    return accounts.put("tiktok", vals)


def connect(client_key="", client_secret="", open_browser=True, timeout=240):
    a = accounts.get("tiktok")
    key = (client_key or "").strip() or a.get("client_key")
    sec = (client_secret or "").strip() or a.get("client_secret")
    if not key or not sec:
        raise ValueError("ใส่ Client key และ Client secret ก่อน (ดูวิธีตั้งค่าด้านล่าง)")
    state = oauth_local.new_state()
    verifier, challenge = oauth_local.pkce(hex_challenge=True)  # TikTok desktop: hex SHA-256, not base64url

    def auth_url(redirect):
        return AUTH + "?" + urllib.parse.urlencode({
            "client_key": key, "scope": SCOPES, "response_type": "code", "redirect_uri": redirect,
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})

    got, redirect = oauth_local.wait_for_redirect(auth_url, [PORT], CALLBACK, state, timeout, open_browser)
    tok = _oauth({"client_key": key, "client_secret": sec, "code": got["code"],
                  "grant_type": "authorization_code", "redirect_uri": redirect, "code_verifier": verifier},
                 "ขอสิทธิ์จาก TikTok")
    if "video.upload" not in (tok.get("scope") or "video.upload"):
        raise net.ApiError("ยังไม่ได้อนุญาตให้อัปโหลดวิดีโอ (video.upload) ตรวจ scope ของแอป แล้วเชื่อมต่อใหม่")
    _store(tok, {"client_key": key, "client_secret": sec, "name": None})
    try:
        info = _api("GET", "user/info/", "อ่านข้อมูลบัญชี", params={"fields": "open_id,display_name"})
        accounts.put("tiktok", {"name": ((info.get("data") or {}).get("user") or {}).get("display_name")})
    except Exception:
        pass  # only for display
    return status_text()


def disconnect():
    a = accounts.get("tiktok")
    accounts.clear("tiktok")
    if a.get("client_key"):
        accounts.put("tiktok", {"client_key": a["client_key"], "client_secret": a.get("client_secret")})


def _token():
    a = accounts.get("tiktok")
    if not a.get("refresh_token"):
        raise net.ApiError("ยังไม่ได้เชื่อมต่อ TikTok (แท็บ ⑤ → บัญชีที่เชื่อมต่อ)")
    if a.get("access_token") and a.get("expires", 0) > time.time() + 300:
        return a["access_token"]
    tok = _oauth({"client_key": a["client_key"], "client_secret": a["client_secret"],
                  "grant_type": "refresh_token", "refresh_token": a["refresh_token"]}, "ต่ออายุสิทธิ์ TikTok")
    _store(tok)
    return tok["access_token"]


def _api(method, path, what, body=None, params=None):
    headers = {"Authorization": f"Bearer {_token()}"}
    kw = {"params": params} if params else {}
    if body is not None:
        headers["Content-Type"] = "application/json; charset=UTF-8"
        kw["content"] = json.dumps(body).encode("utf-8")
    r = net.request(method, API + path, headers=headers, **kw)
    try:
        data = r.json()
    except ValueError:
        raise net.ApiError(f"{what} ไม่สำเร็จ (HTTP {r.status_code}): {r.text[:300]}", r.status_code)
    err = data.get("error") or {}
    if r.status_code >= 400 or err.get("code") not in (None, "", "ok"):
        raise _fail(what, r.status_code, str(err.get("code") or ""), err.get("message") or r.text[:300], r.text)
    return data


def plan_chunks(size):
    """(chunk_size, total_chunk_count) by TikTok's rules: chunks of 5-64 MB, the last one takes the remainder
    (up to 128 MB), and a file that fits in one chunk goes whole."""
    if size <= 64 * MB:
        return size, 1
    chunk = 16 * MB
    return chunk, size // chunk


def upload_draft(path, progress=None, wait=45):
    """Send the file to the creator's TikTok inbox. Returns {'id', 'state'}; state: inbox | processing."""
    progress = progress or (lambda f: None)
    size = os.path.getsize(path)
    chunk, count = plan_chunks(size)
    init = _api("POST", "post/publish/inbox/video/init/", "เริ่มส่งแบบร่าง TikTok", {
        "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk,
                        "total_chunk_count": count}})["data"]
    publish_id, url = init["publish_id"], init["upload_url"]
    for i in range(count):
        first = i * chunk
        last = size - 1 if i == count - 1 else first + chunk - 1
        data = net.read_slice(path, first, last - first + 1)
        r = net.request("PUT", url, timeout=600, content=data, headers={
            "Content-Type": "video/mp4", "Content-Length": str(len(data)),
            "Content-Range": f"bytes {first}-{last}/{size}"})
        if r.status_code not in (200, 201, 206):
            raise net.ApiError(f"อัปโหลดไฟล์ไป TikTok ไม่สำเร็จ (HTTP {r.status_code}): {r.text[:300]}", r.status_code)
        progress((last + 1) / size)
    end = time.time() + wait
    while time.time() < end:
        try:
            st = _api("POST", "post/publish/status/fetch/", "ตรวจสถานะ TikTok", {"publish_id": publish_id})["data"]
        except net.ApiError:
            break  # the file is uploaded; only the status check failed
        if st.get("status") in ("SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"):
            return {"id": publish_id, "state": "inbox"}
        if st.get("status") == "FAILED":
            reason = st.get("fail_reason") or "ไม่ระบุสาเหตุ"
            raise net.ApiError(f"TikTok ไม่รับคลิปนี้: {reason}", 0, reason)
        time.sleep(3)
    return {"id": publish_id, "state": "processing"}
