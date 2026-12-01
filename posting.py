"""Posting: what goes where and when, and the per-project log of it (project["posts"])."""
import re
import time

import post_facebook
import post_tiktok
import post_youtube
import project

PLATFORMS = {"youtube": "YouTube Shorts", "facebook": "Facebook Reels", "tiktok": "TikTok (ส่งเป็นแบบร่าง)"}
SHORT = {"youtube": "YouTube", "facebook": "Facebook", "tiktok": "TikTok"}
MODULES = {"youtube": post_youtube, "facebook": post_facebook, "tiktok": post_tiktok}
PRIVACY_TH = {"public": "สาธารณะ", "unlisted": "ไม่เป็นสาธารณะ", "private": "ส่วนตัว"}


def connected(platform):
    try:
        return MODULES[platform].connected()
    except Exception:
        return False


# ---------------------------------------------------------------- texts
def title_of(clip):
    """Public title (YouTube): the user's own, else the on-screen hook, else the clip's working name."""
    t = clip.get("post_title") or clip.get("hook_text") or clip.get("title") or ""
    return re.sub(r"\s*\|\s*", " ", t).strip()


def tags_of(clip):
    return [h.lstrip("#").strip() for h in clip.get("hashtags", []) if h and h.strip("# ")]


def parse_hashtags(text):
    out = []
    for h in re.split(r"[\s,]+", str(text or "")):
        h = h.strip().lstrip("#")
        if h and "#" + h not in out:
            out.append("#" + h)
    return out


# ---------------------------------------------------------------- log
def records(proj, clip):
    return (proj.get("posts") or {}).get(str(clip["uid"]), [])


def last_ok(proj, clip, platform):
    """The latest successful post of this clip on a platform, or None."""
    return next((r for r in reversed(records(proj, clip)) if r.get("platform") == platform and r.get("ok")), None)


def marks(proj, clip):
    """Short 'where has this gone' text for the clip picker."""
    out = []
    for p, name in SHORT.items():
        r = last_ok(proj, clip, p)
        if r:
            stale = (clip.get("rendered") or {}).get("at", 0) > r.get("at", 0)
            out.append(f"{name} ✓" + (" (ก่อนเรนเดอร์ใหม่)" if stale else ""))
    return " · ".join(out)


def _add(proj, clip, rec):
    proj.setdefault("posts", {}).setdefault(str(clip["uid"]), []).append(rec)


# ---------------------------------------------------------------- schedule
def plan(n, start=None, gap_hours=0.0):
    """Publish time of each of n clips: all None (= now), or start, start+gap, start+2*gap ..."""
    if not start:
        return [None] * n
    return [float(start) + i * float(gap_hours or 0) * 3600 for i in range(n)]


def when_text(ts):
    return time.strftime("%d/%m %H:%M", time.localtime(ts))


# ---------------------------------------------------------------- post
def post(proj, clip, platform, publish_at=None, privacy="public", progress=None):
    """Post one rendered clip to one platform. Never raises: the returned record says how it went."""
    path = project.clip_file(proj, clip)
    dur = (clip.get("rendered") or {}).get("dur") or 0
    rec = {"platform": platform, "at": time.time(), "ok": False, "when": publish_at}
    try:
        if platform == "youtube":
            want = "private" if publish_at else privacy
            r = post_youtube.upload(path, title_of(clip), project.post_text(clip), tags_of(clip), privacy,
                                    publish_at, progress=progress)
            rec.update(ok=True, id=r["id"], url=r["url"], studio=r["studio"], privacy=r.get("privacy") or want)
            if r.get("privacy") and r["privacy"] != want:
                rec["note"] = (f"YouTube เก็บคลิปเป็น \"{PRIVACY_TH.get(r['privacy'], r['privacy'])}\" ไม่ตรงกับที่ขอ "
                               f"(โปรเจกต์ Google Cloud ที่ยังไม่ผ่านการตรวจอาจถูกจำกัด ดูหัวข้อ \"ควรรู้\" ในคู่มือ)")
        elif platform == "facebook":
            why = post_facebook.check(dur, publish_at)
            if why:
                raise ValueError(why)
            r = post_facebook.upload(path, project.post_text(clip), publish_at=publish_at, progress=progress)
            rec.update(ok=True, id=r["id"], url=r["url"], state=r["state"])
        elif platform == "tiktok":
            r = post_tiktok.upload_draft(path, progress=progress)
            rec.update(ok=True, id=r["id"], state=r["state"], when=None)
        else:
            raise ValueError(f"ไม่รู้จักแพลตฟอร์ม {platform}")
    except Exception as e:
        rec["error"] = (str(e) or type(e).__name__)[:700]
    _add(proj, clip, rec)
    return rec


def describe(rec):
    """One log line for a record."""
    name = SHORT.get(rec.get("platform"), rec.get("platform"))
    if not rec.get("ok"):
        return f"  ✗ {name}: {rec.get('error', 'ไม่สำเร็จ')}"
    p = rec["platform"]
    if p == "youtube":
        if rec.get("when"):
            msg = f"อัปโหลดแล้ว YouTube จะเผยแพร่เอง {when_text(rec['when'])}"
        else:
            msg = f"อัปโหลดแล้ว ({PRIVACY_TH.get(rec.get('privacy'), rec.get('privacy'))})"
        msg += f" · {rec['url']} · แก้ไข/ติดสินค้า: {rec['studio']}"
    elif p == "facebook":
        msg = {"scheduled": f"ตั้งเวลาเผยแพร่ {when_text(rec['when'])}" if rec.get("when") else "ตั้งเวลาแล้ว",
               "published": "เผยแพร่แล้ว",
               "processing": "ส่งแล้ว Facebook กำลังประมวลผล (จะขึ้นเองเมื่อเสร็จ)"}.get(rec.get("state"), "ส่งแล้ว")
        msg += f" · {rec['url']}"
    else:
        msg = ("ส่งเข้าแอปแล้ว → เปิดแอป TikTok > กล่องข้อความ > แตะแจ้งเตือนของคลิป เพื่อใส่แคปชัน/ตะกร้าแล้วโพสต์"
               if rec.get("state") == "inbox" else
               "อัปโหลดแล้ว TikTok กำลังประมวลผล อีกสักครู่จะมีแจ้งเตือนในกล่องข้อความของแอป")
    out = f"  ✓ {name}: {msg}"
    if rec.get("note"):
        out += f"\n    ⚠ {rec['note']}"
    return out


def history_md(proj, limit=40):
    """Markdown table of what was posted from this project, newest first."""
    rows = []
    for clip in proj.get("clips", []):
        for r in records(proj, clip):
            rows.append((r.get("at", 0), clip, r))
    if not rows:
        return "ยังไม่มีประวัติการโพสต์ของงานนี้"
    rows.sort(key=lambda x: -x[0])
    out = ["| เวลา | คลิป | ไปที่ | ผล |", "|---|---|---|---|"]
    for at, clip, r in rows[:limit]:
        name = SHORT.get(r.get("platform"), r.get("platform"))
        if r.get("ok"):
            if r.get("platform") == "tiktok":
                res = "ส่งแบบร่างเข้าแอปแล้ว"
            elif r.get("when"):
                res = f"ตั้งเวลา {when_text(r['when'])}"
            else:
                res = "โพสต์แล้ว"
            if r.get("url"):
                res += f" · [เปิดดู]({r['url']})"
            if r.get("studio"):
                res += f" · [Studio]({r['studio']})"
            if r.get("note"):
                res += " · ⚠ " + str(r["note"]).replace("|", "/")
        else:
            res = "✗ " + str(r.get("error", ""))[:120].replace("|", "/").replace("\n", " ")
        label = project.clip_label(clip).replace("|", "/")
        out.append(f"| {when_text(at)} | {label} | {name} | {res} |")
    return "\n".join(out)
