"""Tab ⑤ โพสต์: send rendered clips to YouTube / Facebook / TikTok, or over Wi-Fi to a phone.

Also the two ways in from a phone: the phone page (home network) and the watched folder (Google Drive, anywhere)."""
import html
import re
import time
import types

import gradio as gr

import accounts
import phone
import post_facebook
import post_guides
import post_tiktok
import post_youtube
import posting
import project
import watch
from config import load_settings, save_settings

NOW, LATER = "โพสต์ทันที", "ตั้งเวลา"
PRIVACY = {"สาธารณะ": "public", "ไม่เป็นสาธารณะ (เฉพาะคนมีลิงก์)": "unlisted", "ส่วนตัว": "private"}
TEXT_HEADERS = ["คลิป", "หัวข้อ (ใช้กับ YouTube)", "แคปชัน", "แฮชแท็ก"]
NO_PROJECT = "ยังไม่มีงานที่เปิดอยู่ → วิเคราะห์หรือเปิดงานเดิมในแท็บ ① ก่อน"
NO_CLIPS = "งานนี้ยังไม่มีคลิปที่เรนเดอร์แล้ว → เรนเดอร์ในแท็บ ④ ก่อน แล้วกลับมาที่นี่"
READY = ("แก้หัวข้อ แคปชัน และแฮชแท็กในตารางได้ (ดับเบิลคลิกที่ช่อง บันทึกอัตโนมัติ) · "
         "TikTok แบบร่างและ Shopee ใส่แคปชันในแอปเอง กดคัดลอกได้จากหน้ามือถือ")


def _err(e):
    return gr.Error(str(e)[:900] or type(e).__name__, duration=None)


# ---------------------------------------------------------------- views
def _rows(proj):
    return [[project.clip_label(c), posting.title_of(c), c.get("caption", ""),
             " ".join(posting.parse_hashtags(" ".join(c.get("hashtags", []))))]
            for c, _ in project.rendered(proj)]


def _pick(proj, keep=None):
    choices, fresh = [], []
    for c, _ in project.rendered(proj):
        m = posting.marks(proj, c)
        choices.append((f"{project.clip_label(c)} · {c['rendered'].get('dur', 0):.0f} วิ" + (f" · {m}" if m else ""),
                        c["uid"]))
        if not m:
            fresh.append(c["uid"])
    uids = {u for _, u in choices}
    return gr.update(choices=choices, value=fresh if keep is None else [u for u in keep if u in uids])


def _default_start():
    """Next 19:00 that is at least an hour away."""
    now = time.time()
    lt = time.localtime(now)
    t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 19, 0, 0, 0, 0, -1))
    return t if t - now > 3600 else t + 86400


def refresh(state, targets, start):
    """Entering tab ⑤: rendered clips, their texts, what was already posted, current account status."""
    tg = gr.update() if targets else gr.update(value=[p for p in posting.PLATFORMS if posting.connected(p)])
    st = gr.update() if (start and float(start) > time.time() + 600) else _default_start()
    acc = (post_youtube.status_text(), post_facebook.status_text(), post_tiktok.status_text())
    if not state:
        return (state, gr.update(choices=[], value=[]), [], "", tg, NO_PROJECT, st, *acc)
    if not project.rendered(state):
        return (state, gr.update(choices=[], value=[]), [], posting.history_md(state), tg, NO_CLIPS, st, *acc)
    return (state, _pick(state), _rows(state), posting.history_md(state), tg, READY, st, *acc)


def _apply_texts(state, df):
    """Table edits -> clips. Rows are matched by the clip number in the first column."""
    if not state or df is None:
        return
    by_uid = {int(c["uid"]): c for c in state["clips"]}
    for row in df.values.tolist():
        m = re.match(r"\s*(\d+)\.", str(row[0] if row else ""))
        clip = by_uid.get(int(m.group(1))) if m else None
        if clip is None or len(row) < 4:
            continue
        title, cap, tags = ("" if x is None else str(x).strip() for x in row[1:4])
        if title != posting.title_of(clip):
            clip["post_title"] = title
        clip["caption"] = cap
        clip["hashtags"] = posting.parse_hashtags(tags)
    project.save(state)
    for clip, path in project.rendered(state):  # the caption file next to each clip follows the edits
        try:
            with open(path[:-4] + ".txt", "w", encoding="utf-8") as f:
                f.write(project.post_text(clip) + "\n")
        except OSError:
            pass


def save_texts(state, df):
    try:
        _apply_texts(state, df)
    except Exception:
        pass
    return state


def _picked(state, picks):
    chosen = set(picks or [])
    return [c for c, _ in project.rendered(state) if c["uid"] in chosen] if state else []


def plan_text(state, picks, targets, when, start, gap):
    """What will happen when the button is pressed - shown before posting."""
    clips = _picked(state, picks)
    if not clips or not targets:
        return ""
    names = " + ".join(posting.SHORT[p] for p in posting.PLATFORMS if p in targets)
    if when != LATER:
        return f"จะโพสต์ {len(clips)} คลิป ไปที่ {names} ทันที (ทีละคลิป)"
    if not start:
        return "เลือกวันและเวลาของคลิปแรกก่อน"
    times = posting.plan(len(clips), start, gap)
    lines = [f"- คลิป {project.clip_label(c)} → **{posting.when_text(t)}**" for c, t in zip(clips, times)]
    note = "\n\nTikTok ตั้งเวลาไม่ได้: แบบร่างจะถูกส่งเข้าแอปทันที แล้วคุณเลือกเวลาโพสต์เองในแอป" if "tiktok" in targets else ""
    return f"กำหนดเผยแพร่ ({names}):\n" + "\n".join(lines) + note


# ---------------------------------------------------------------- post
def run(state, df, picks, targets, when, start, gap, privacy, again, progress=gr.Progress()):
    logs = []

    def log(msg):
        logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def out(final=False):
        if not state:
            return "\n".join(logs), state, gr.update(), ""
        return ("\n".join(logs), state, _pick(state, None if final else picks), posting.history_md(state))

    def stop(msg):
        log(msg)
        return out()

    if not state:
        yield stop(NO_PROJECT)
        return
    _apply_texts(state, df)
    clips = _picked(state, picks)
    targets = [p for p in posting.PLATFORMS if p in (targets or [])]
    if not clips:
        yield stop("ยังไม่ได้เลือกคลิป ติ๊กคลิปที่จะโพสต์ก่อน")
        return
    if not targets:
        yield stop("ยังไม่ได้เลือกว่าจะโพสต์ไปที่ไหน")
        return
    missing = [posting.SHORT[p] for p in targets if not posting.connected(p)]
    if missing:
        yield stop(f"ยังไม่ได้เชื่อมต่อบัญชี: {', '.join(missing)} → ดูหัวข้อ \"บัญชีที่เชื่อมต่อ\" ทางขวา")
        return
    start = float(start) if (when == LATER and start) else None
    if when == LATER and not start:
        yield stop("เลือกวันและเวลาของคลิปแรกก่อน")
        return
    if start and start < time.time() + 5 * 60:
        yield stop("เวลาที่ตั้งไว้ต้องอยู่ในอนาคตอย่างน้อย 5 นาที")
        return
    times = posting.plan(len(clips), start, gap)
    if "tiktok" in targets and len(clips) > 5:
        log("หมายเหตุ: TikTok รับแบบร่างค้างได้ 5 คลิปต่อ 24 ชม. คลิปที่เกินจะส่งไม่ผ่าน")
    if "tiktok" in targets and start:
        log("หมายเหตุ: TikTok ตั้งเวลาไม่ได้ แบบร่างจะถูกส่งเข้าแอปทันที")

    jobs = [(c, t, p) for c, t in zip(clips, times) for p in targets]
    ok = bad = skipped = 0
    for n, (clip, when_ts, p) in enumerate(jobs):
        name, label = posting.SHORT[p], project.clip_label(clip)
        if not again and posting.last_ok(state, clip, p):
            log(f"ข้าม คลิป {label} → {name}: เคยโพสต์แล้ว (ติ๊ก \"โพสต์ซ้ำได้\" ถ้าต้องการส่งอีกครั้ง)")
            skipped += 1
            continue
        log(f"คลิป {label} → {name}: กำลังอัปโหลด…")
        progress(n / len(jobs), desc=f"{name} · คลิป {clip['uid']} ({n + 1}/{len(jobs)})")
        yield out()

        def step(f, n=n, name=name, uid=clip["uid"]):
            progress((n + min(max(f, 0.0), 1.0) * 0.95) / len(jobs), desc=f"{name} · คลิป {uid} · {f * 100:.0f}%")

        rec = posting.post(state, clip, p, when_ts, PRIVACY.get(privacy, "public"), step)
        project.save(state)
        ok, bad = ok + bool(rec.get("ok")), bad + (not rec.get("ok"))
        log(posting.describe(rec))
        yield out()
    progress(1.0, desc="เสร็จ")
    log(f"เสร็จ · สำเร็จ {ok} · ไม่สำเร็จ {bad} · ข้าม {skipped}")
    yield out(final=True)


# ---------------------------------------------------------------- accounts
def _with(targets, platform):
    return gr.update(value=[p for p in posting.PLATFORMS if p in set(targets or []) | {platform}])


def _without(targets, platform):
    return gr.update(value=[p for p in (targets or []) if p != platform])


def yt_connect(cid, sec, targets):
    gr.Info("เปิดหน้าขออนุญาตของ Google ในเบราว์เซอร์แล้ว ทำตามขั้นตอนในหน้านั้นให้จบ (รอได้ 4 นาที)")
    try:
        msg = post_youtube.connect(cid, sec)
    except Exception as e:
        raise _err(e)
    return msg, "", _with(targets, "youtube")


def yt_disconnect(targets):
    post_youtube.disconnect()
    return post_youtube.status_text(), _without(targets, "youtube")


def _fb_pages():
    pages = post_facebook.pages()
    return gr.update(choices=pages, value=accounts.get("facebook").get("page_id"), visible=bool(pages))


def fb_connect(app_id, secret, token, targets):
    try:
        msg = post_facebook.connect(app_id, secret, token)
    except Exception as e:
        raise _err(e)
    return msg, "", "", _fb_pages(), _with(targets, "facebook")


def fb_choose(page_id):
    if not page_id:
        return gr.update()
    try:
        return post_facebook.choose_page(page_id)
    except Exception as e:
        raise _err(e)


def fb_disconnect(targets):
    post_facebook.disconnect()
    return post_facebook.status_text(), _fb_pages(), _without(targets, "facebook")


def tt_connect(key, sec, targets):
    gr.Info("เปิดหน้าขออนุญาตของ TikTok ในเบราว์เซอร์แล้ว ทำตามขั้นตอนในหน้านั้นให้จบ (รอได้ 4 นาที)")
    try:
        msg = post_tiktok.connect(key, sec)
    except Exception as e:
        raise _err(e)
    return msg, "", _with(targets, "tiktok")


def tt_disconnect(targets):
    post_tiktok.disconnect()
    return post_tiktok.status_text(), _without(targets, "tiktok")


# ---------------------------------------------------------------- phone
def phone_view():
    """(panel html, show 'on' button, show 'off' button, show 'new link' button)"""
    if not phone.running():
        return ('<div style="opacity:.75">ยังไม่ได้เปิด — กดปุ่มด้านล่าง แล้วสแกน QR ด้วยมือถือ</div>',
                gr.update(visible=True), gr.update(visible=False), gr.update(visible=False))
    u = html.escape(phone.url())
    qr = phone.qr_data_uri(phone.url())
    img = (f'<img src="{qr}" alt="QR" style="width:190px;height:190px;border-radius:8px;background:#fff">' if qr
           else '<div style="max-width:190px;opacity:.75">สร้าง QR ไม่ได้ ให้พิมพ์ที่อยู่ทางขวาในเบราว์เซอร์ของมือถือแทน</div>')
    away = html.escape(phone.away_url())
    extra = (f'<div style="margin-top:10px">นอกบ้าน (มือถือเปิด Tailscale อยู่):<br>'
             f'<a href="{away}" target="_blank" style="word-break:break-all;font-weight:600">{away}</a></div>'
             if away else "")
    return (f'<div style="display:flex;gap:16px;align-items:center;flex-wrap:wrap">{img}'
            f'<div style="flex:1;min-width:180px">เปิดอยู่ · สแกน QR หรือเปิดที่อยู่นี้บนมือถือ (Wi-Fi เดียวกับคอม)<br>'
            f'<a href="{u}" target="_blank" style="word-break:break-all;font-weight:600">{u}</a>{extra}</div></div>',
            gr.update(visible=False), gr.update(visible=True), gr.update(visible=True))


def phone_on():
    try:
        phone.start()
    except Exception as e:
        raise _err(e)
    return phone_view()


def phone_off():
    phone.stop()
    return phone_view()


def phone_new_link(confirmed):
    if confirmed and phone.running():
        phone.new_key()
        gr.Info("เปลี่ยนลิงก์แล้ว ลิงก์และบุ๊กมาร์กเดิมใช้ไม่ได้อีก ให้สแกน QR ใหม่")
    return phone_view()


# ---------------------------------------------------------------- watched folder
WATCH_CLIPS = (2, 3, 4, 6, 8)
WATCH_LENGTHS = [("คลิปละ 15–30 วิ", "short"), ("คลิปละ 20–45 วิ", "mid"), ("คลิปละ 40–90 วิ", "long")]


def _watch_options():
    """(folder, clips, length, keep awake) as saved, made safe for the controls."""
    cfg = load_settings()
    clips = cfg.get("watch_clips", 4)
    length = cfg.get("watch_length", "mid")
    return (cfg.get("watch_folder", ""), clips if clips in WATCH_CLIPS else 4,
            length if length in phone.LENGTHS else "mid", bool(cfg.get("watch_awake", True)))


def watch_view():
    """(status, show 'start' button, show 'stop' button)"""
    on = watch.running()
    return watch.status_md(), gr.update(visible=not on), gr.update(visible=on)


def watch_find():
    found = watch.detect()
    if not found:
        gr.Warning("ไม่พบ Google Drive ในเครื่องนี้ — ติดตั้งและเปิด Google Drive for desktop ก่อน "
                   "หรือคัดลอกที่อยู่โฟลเดอร์จาก File Explorer มาวางในช่องเอง", duration=12)
        return gr.update()
    gr.Info(f"พบ Google Drive แล้ว — กด \"เริ่มเฝ้าโฟลเดอร์\" ได้เลย (ถ้ายังไม่มีโฟลเดอร์ {watch.SUBFOLDER} โปรแกรมจะสร้างให้)")
    return found[0]


def watch_save(clips, length, awake):
    save_settings({"watch_clips": int(clips), "watch_length": length, "watch_awake": bool(awake)})


def watch_start(folder, clips, length, awake, asked):
    try:
        path = watch.check(folder)
    except ValueError as e:
        raise _err(e)
    n = watch.count(path)
    if n and asked != path:  # videos are already waiting there: every one of them would be cut, and moved
        gr.Warning(f"โฟลเดอร์นี้มีวิดีโออยู่แล้ว {n} ไฟล์ — ถ้าเริ่มเฝ้า โปรแกรมจะตัดทุกไฟล์ (ใช้เวลาและเครดิต Claude "
                   f"ตามจำนวน) แล้วย้ายไฟล์ไปไว้ใน \"{watch.ORIG_DIR}\" · ถ้าตั้งใจแบบนั้นให้กดเริ่มอีกครั้ง "
                   "ถ้าไม่ ให้เลือกโฟลเดอร์ว่างแทน", duration=None)
        return (*watch_view(), path, path)
    watch_save(clips, length, awake)
    try:
        path = watch.start(path)
    except ValueError as e:
        raise _err(e)
    gr.Info("เริ่มเฝ้าโฟลเดอร์แล้ว — วิดีโอที่วางในโฟลเดอร์นี้จะถูกตัดและเรนเดอร์ให้เอง")
    return (*watch_view(), path, "")


def watch_stop():
    watch.stop()
    return watch_view()


# ---------------------------------------------------------------- UI
def _saved(section, key):
    return "บันทึกไว้แล้ว — เว้นว่างได้" if accounts.get(section).get(key) else ""


def build(state):
    """Create the tab inside the current gr.Tabs(). Returns what app.py needs for the page-load event."""
    with gr.Tab("⑤ โพสต์", id="post") as tab:
        with gr.Row(equal_height=False):
            with gr.Column(scale=3):
                hint = gr.Markdown(NO_PROJECT)
                pick = gr.CheckboxGroup([], value=[], label="คลิปที่จะโพสต์ (เฉพาะคลิปที่เรนเดอร์แล้ว)",
                                        show_select_all=True)
                texts = gr.Dataframe(headers=TEXT_HEADERS, datatype=["str"] * 4, interactive=True, wrap=True,
                                     static_columns=[0], column_widths=["16%", "24%", "38%", "22%"],
                                     show_label=False, max_height=380, elem_id="post-table")
                targets = gr.CheckboxGroup([(v, k) for k, v in posting.PLATFORMS.items()], value=[],
                                           label="โพสต์ไปที่ (Shopee ใช้ \"หน้ามือถือ\" ทางขวา)")
                with gr.Row(equal_height=True):
                    when = gr.Radio([NOW, LATER], value=NOW, label="เวลาโพสต์", scale=2, min_width=200)
                    start = gr.DateTime(value=_default_start(), type="timestamp", label="คลิปแรกขึ้นเมื่อ",
                                        scale=2, visible=False)
                    gap = gr.Number(value=24, minimum=0, precision=1, label="คลิปถัดไปห่างกัน (ชั่วโมง)",
                                    scale=1, visible=False, min_width=140)
                privacy = gr.Radio(list(PRIVACY), value=next(iter(PRIVACY)), visible=False,
                                   label="YouTube: ใครดูได้")
                plan = gr.Markdown("")
                again = gr.Checkbox(False, label="โพสต์ซ้ำได้ แม้คลิปนั้นเคยส่งไปแพลตฟอร์มนั้นแล้ว")
                post_btn = gr.Button("โพสต์คลิปที่เลือก", variant="primary", size="lg")
                log = gr.Textbox(label="สถานะ", lines=7, max_lines=18, autoscroll=True)
                with gr.Accordion("ประวัติการโพสต์ของงานนี้", open=True):
                    history = gr.Markdown("")
            with gr.Column(scale=2):
                with gr.Accordion("📱 หน้ามือถือ — ส่งวิดีโอมาให้คอมตัด และดาวน์โหลดคลิปกลับไปโพสต์", open=True):
                    phone_box = gr.HTML("")
                    with gr.Row():
                        phone_on_btn = gr.Button("เปิดหน้าสำหรับมือถือ", size="sm", variant="primary")
                        phone_off_btn = gr.Button("ปิดหน้ามือถือ", size="sm", visible=False)
                        phone_key_btn = gr.Button("เปลี่ยนลิงก์ใหม่", size="sm", visible=False)
                    phone_ok = gr.Checkbox(visible=False)
                    gr.Markdown(post_guides.PHONE)
                w_folder, w_clips, w_length, w_awake = _watch_options()
                with gr.Accordion("☁️ นอกบ้าน — ส่งวิดีโอและรับคลิปผ่าน Google Drive",
                                  open=bool(load_settings().get("watch_on")), elem_id="watch-panel"):
                    watch_box = gr.Markdown(watch.status_md(), elem_id="watch-status")
                    watch_folder = gr.Textbox(value=w_folder, max_lines=1, elem_id="watch-folder",
                                              label="โฟลเดอร์ที่ให้โปรแกรมเฝ้า (อยู่ใน Google Drive บนคอมเครื่องนี้)",
                                              placeholder="เช่น G:\\My Drive\\AutoClip")
                    with gr.Row():
                        watch_clips = gr.Dropdown([(f"{n} คลิป", n) for n in WATCH_CLIPS], value=w_clips,
                                                  label="ตัดวิดีโอละ", min_width=110)
                        watch_length = gr.Dropdown(WATCH_LENGTHS, value=w_length, label="ความยาว", min_width=150)
                    watch_awake = gr.Checkbox(w_awake, label="กันคอมเข้าโหมดสลีปเองระหว่างเฝ้า (จอดับได้ตามปกติ)")
                    with gr.Row():
                        watch_find_btn = gr.Button("ค้นหา Google Drive ในเครื่องนี้", size="sm")
                        watch_on_btn = gr.Button("เริ่มเฝ้าโฟลเดอร์", size="sm", variant="primary")
                        watch_off_btn = gr.Button("หยุดเฝ้า", size="sm", visible=False)
                    watch_asked = gr.State("")
                    watch_timer = gr.Timer(10)
                    with gr.Accordion("วิธีตั้งค่าและใช้งาน", open=not load_settings().get("watch_on")):
                        gr.Markdown(post_guides.WATCH)
                with gr.Accordion("บัญชีที่เชื่อมต่อ (ตั้งค่าครั้งเดียว)", open=True):
                    gr.Markdown("รหัสและโทเคนทั้งหมดเก็บในไฟล์ `accounts.json` บนเครื่องนี้เท่านั้น "
                                "ไม่ถูกส่งไปที่อื่นนอกจากแพลตฟอร์มนั้น ๆ — อย่าส่งไฟล์นี้หรือค่าพวกนี้ให้ใคร")
                    with gr.Tabs():
                        with gr.Tab("YouTube"):
                            yt_status = gr.Markdown(post_youtube.status_text())
                            yt_id = gr.Textbox(value=accounts.get("youtube").get("client_id", ""), label="Client ID")
                            yt_secret = gr.Textbox(label="Client secret", type="password",
                                                   placeholder=_saved("youtube", "client_secret"))
                            with gr.Row():
                                yt_btn = gr.Button("เชื่อมต่อ YouTube", variant="primary", size="sm")
                                yt_off = gr.Button("ยกเลิกการเชื่อมต่อ", size="sm")
                            with gr.Accordion("วิธีตั้งค่า YouTube", open=False):
                                gr.Markdown(post_guides.YOUTUBE)
                        with gr.Tab("Facebook"):
                            fb_status = gr.Markdown(post_facebook.status_text())
                            _pages = post_facebook.pages()
                            fb_page = gr.Dropdown(_pages, value=accounts.get("facebook").get("page_id"),
                                                  label="เพจที่จะโพสต์", visible=bool(_pages))
                            fb_id = gr.Textbox(value=accounts.get("facebook").get("app_id", ""), label="App ID")
                            fb_secret = gr.Textbox(label="App secret", type="password",
                                                   placeholder=_saved("facebook", "app_secret"))
                            fb_token = gr.Textbox(label="Access Token (จาก Graph API Explorer)", type="password")
                            with gr.Row():
                                fb_btn = gr.Button("เชื่อมต่อ Facebook", variant="primary", size="sm")
                                fb_off = gr.Button("ยกเลิกการเชื่อมต่อ", size="sm")
                            with gr.Accordion("วิธีตั้งค่า Facebook", open=False):
                                gr.Markdown(post_guides.FACEBOOK)
                        with gr.Tab("TikTok"):
                            tt_status = gr.Markdown(post_tiktok.status_text())
                            tt_key = gr.Textbox(value=accounts.get("tiktok").get("client_key", ""), label="Client key")
                            tt_secret = gr.Textbox(label="Client secret", type="password",
                                                   placeholder=_saved("tiktok", "client_secret"))
                            with gr.Row():
                                tt_btn = gr.Button("เชื่อมต่อ TikTok", variant="primary", size="sm")
                                tt_off = gr.Button("ยกเลิกการเชื่อมต่อ", size="sm")
                            with gr.Accordion("วิธีตั้งค่า TikTok", open=False):
                                gr.Markdown(post_guides.TIKTOK)

    # ---- events
    tab.select(refresh, [state, targets, start],
               [state, pick, texts, history, targets, hint, start, yt_status, fb_status, tt_status],
               show_progress="hidden")
    texts.input(save_texts, [state, texts], state, show_progress="hidden")
    when.change(lambda w: (gr.update(visible=w == LATER), gr.update(visible=w == LATER)), when, [start, gap],
                show_progress="hidden")
    for comp in (when, targets):  # the YouTube visibility choice only matters for an immediate YouTube post
        comp.change(lambda w, t: gr.update(visible=w == NOW and "youtube" in (t or [])), [when, targets], privacy,
                    show_progress="hidden")
    plan_io = dict(fn=plan_text, inputs=[state, pick, targets, when, start, gap], outputs=plan,
                   show_progress="hidden")
    for comp in (pick, targets, when, start, gap):
        comp.change(**plan_io)
    post_btn.click(run, [state, texts, pick, targets, when, start, gap, privacy, again],
                   [log, state, pick, history], show_progress_on=log)

    yt_btn.click(yt_connect, [yt_id, yt_secret, targets], [yt_status, yt_secret, targets])
    yt_off.click(yt_disconnect, targets, [yt_status, targets])
    fb_btn.click(fb_connect, [fb_id, fb_secret, fb_token, targets],
                 [fb_status, fb_secret, fb_token, fb_page, targets])
    fb_page.input(fb_choose, fb_page, fb_status)
    fb_off.click(fb_disconnect, targets, [fb_status, fb_page, targets])
    tt_btn.click(tt_connect, [tt_key, tt_secret, targets], [tt_status, tt_secret, targets])
    tt_off.click(tt_disconnect, targets, [tt_status, targets])

    phone_outs = [phone_box, phone_on_btn, phone_off_btn, phone_key_btn]
    phone_on_btn.click(phone_on, None, phone_outs)
    phone_off_btn.click(phone_off, None, phone_outs)
    phone_key_btn.click(phone_new_link, phone_ok, phone_outs,
                        js="() => [confirm('เปลี่ยนลิงก์ใหม่? ลิงก์และบุ๊กมาร์กเดิมบนมือถือจะใช้ไม่ได้ ต้องสแกน QR ใหม่')]")

    watch_outs = [watch_box, watch_on_btn, watch_off_btn]
    watch_find_btn.click(watch_find, None, watch_folder)
    watch_on_btn.click(watch_start, [watch_folder, watch_clips, watch_length, watch_awake, watch_asked],
                       watch_outs + [watch_folder, watch_asked])
    watch_off_btn.click(watch_stop, None, watch_outs)
    for comp in (watch_clips, watch_length, watch_awake):
        comp.input(watch_save, [watch_clips, watch_length, watch_awake], None, show_progress="hidden")
    watch_timer.tick(watch_view, None, watch_outs, show_progress="hidden")

    def on_load():
        yt, fb, tt = accounts.get("youtube"), accounts.get("facebook"), accounts.get("tiktok")
        return (*phone_view(), *watch_view(), *_watch_options(),
                post_youtube.status_text(), post_facebook.status_text(), post_tiktok.status_text(),
                _fb_pages(), yt.get("client_id", ""), fb.get("app_id", ""), tt.get("client_key", ""),
                gr.update(placeholder=_saved("youtube", "client_secret")),
                gr.update(placeholder=_saved("facebook", "app_secret")),
                gr.update(placeholder=_saved("tiktok", "client_secret")))

    load_outs = (phone_outs + watch_outs + [watch_folder, watch_clips, watch_length, watch_awake]
                 + [yt_status, fb_status, tt_status, fb_page, yt_id, fb_id, tt_key, yt_secret, fb_secret, tt_secret])
    return types.SimpleNamespace(tab=tab, on_load=on_load, load_outs=load_outs)
