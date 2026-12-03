"""Tab ⑥ มือถือ: the two ways to use this computer from a phone, and what comes in through them.

At home the phone page (same Wi-Fi, opened with a QR code); away from home a folder that Google Drive keeps in
step and this computer watches. Both hand videos to one queue (phone.enqueue), which cuts and renders them with
the settings saved on this computer - SETTINGS_NOTE says which of them count.
"""
import html
import time
import types

import gradio as gr

import phone
import post_guides
import watch
from config import clip_plan, load_settings, save_settings

TAB = "⑥ มือถือ"
INTRO = ("ส่งวิดีโอจากมือถือให้คอมเครื่องนี้ตัดและเรนเดอร์เอง แล้วรับคลิปกลับไปโพสต์ · "
         "**อยู่บ้าน** ใช้หน้ามือถือ (สแกน QR) · **นอกบ้าน** ใช้ Google Drive")
SPLIT_LABEL = "ถ้าวิดีโอมีหลายสินค้า ตัดเป็นสินค้าละคลิปให้เอง (ใช้ Claude เพิ่ม เหมือนกดปุ่ม ✂️ ในแท็บ ②)"
SETTINGS_NOTE = """
งานที่ให้คอม **ตัดและเรนเดอร์เอง** (จากหน้ามือถือหรือ Google Drive) ใช้การตั้งค่าบนคอมเครื่องนี้แบบนี้

- ✅ **ใช้** — สไตล์ทั้งหมดในแท็บ ③ ตามที่ตั้งไว้ล่าสุด (ซับ ป้ายฮุก/CTA เสียงเอฟเฟค) และพจนานุกรมคำเฉพาะในแท็บ ②
- ☁️ **Google Drive** — จำนวนและความยาวคลิปใช้ค่าที่ตั้งไว้ล่าสุดในแท็บ ① (กล่อง "ตั้งค่าเพิ่มเติม") · ถ้าวิดีโอมีหลายสินค้าและติ๊ก "ตัดเป็นสินค้าละคลิปให้เอง" ที่แผงทางขวา สินค้าที่ยังไม่มีคลิปจะได้คลิปของตัวเอง เหมือนกดปุ่ม ✂️ ในแท็บ ② · ข้อมูลสินค้าใช้ชื่อไฟล์วิดีโอ
- 📱 **หน้ามือถือ** — จำนวนคลิป ความยาวคลิป และข้อมูลสินค้า เลือกและพิมพ์ในหน้ามือถือตอนส่ง
- ❌ **ไม่ใช้** — ตัวเลือกในแท็บ ④ (ไม่มีเพลงประกอบ ไม่มี "CTA เดียวกันทุกคลิป" ส่วนซับ เสียงเอฟเฟค และซูม เปิดเสมอ)
- ⏭️ **ข้าม** — ขั้นตรวจและแก้ซับในแท็บ ② และการโพสต์ในแท็บ ⑤ (ได้ไฟล์คลิปกับแคปชันกลับไป)

อยากตรวจหรือแก้ทีหลัง: ทุกงานถูกบันทึกเป็นงานปกติ เปิดได้ที่แท็บ ① → **เปิดงานเดิม** แล้วแก้และเรนเดอร์ใหม่ได้
"""


def _err(e):
    return gr.Error(str(e)[:900] or type(e).__name__, duration=None)


# ---------------------------------------------------------------- phone page (home network)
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


# ---------------------------------------------------------------- watched folder (Google Drive, anywhere)
def _watch_options():
    """(folder, one clip per product, keep awake) as saved, made safe for the controls."""
    cfg = load_settings()
    return cfg.get("watch_folder", ""), bool(cfg.get("watch_split", True)), bool(cfg.get("watch_awake", True))


def uses_md():
    """The line of the panel that says how a video from the folder is cut: with the values of tab ①, as they are
    saved right now."""
    n, lo, hi = clip_plan(load_settings())
    return (f"✂️ วิดีโอที่เข้ามาจะถูกตัดตามค่าในแท็บ ① ตอนนี้คือ **{n} คลิป ยาว {lo}–{hi} วินาที** "
            "(เปลี่ยนได้ที่แท็บ ① ในกล่อง “ตั้งค่าเพิ่มเติม”)")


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


def watch_save(split, awake):
    save_settings({"watch_split": bool(split), "watch_awake": bool(awake)})


def watch_start(folder, split, awake, asked):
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
    watch_save(split, awake)
    try:
        path = watch.start(path)
    except ValueError as e:
        raise _err(e)
    gr.Info("เริ่มเฝ้าโฟลเดอร์แล้ว — วิดีโอที่วางในโฟลเดอร์นี้จะถูกตัดและเรนเดอร์ให้เอง")
    return (*watch_view(), path, "")


def watch_stop():
    watch.stop()
    return watch_view()


# ---------------------------------------------------------------- what came in
def jobs_md():
    """The videos sent in during the last day, from either way in, newest first (Markdown)."""
    lines = []
    for j in phone.recent_jobs()[:12]:
        text = {"queued": "รอคิว",
                "saved": "รอให้เปิดเอง → แท็บ ① หัวข้อ \"วิดีโอที่ส่งมาจากมือถือ\"",
                "working": f"⏳ {j['status'] or 'กำลังทำ…'} · {j['progress'] * 100:.0f}%",
                "done": f"✅ เสร็จ {j['clips']} คลิป → งาน `{j['project']}`"
                        + "".join(f" · ⚠️ {str(t)[:260]}" for t in (j.get("notes") or [])[:2]),
                "error": "❌ ไม่สำเร็จ: " + str(j["status"])[:200]}[j["state"]]
        way = "☁️" if j.get("origin") == "drive" else "📱"
        lines.append(f"- {time.strftime('%H:%M', time.localtime(j['at']))} {way} **{j['name']}** — {text}")
    if not lines:
        return "ยังไม่มีวิดีโอส่งเข้ามาใน 24 ชั่วโมงนี้"
    return "\n".join(lines) + "\n\n📱 = หน้ามือถือ · ☁️ = Google Drive · งานที่เสร็จแล้วเปิดแก้ต่อได้ที่แท็บ ① → **เปิดงานเดิม**"


def live():
    """What the timer refreshes: the folder's status with its buttons, the list of jobs, and the line that says
    how a video from the folder is cut (tab ① may have been set differently meanwhile)."""
    return (*watch_view(), jobs_md(), uses_md())


def entered():
    """Coming to the tab: show how things stand now, and keep it fresh from here on."""
    return (*phone_view(), *live(), gr.Timer(active=True))


def tick_only_here(evt: gr.SelectData):
    """Another tab was picked: the status is refreshed by the timer only while this tab is the one on screen."""
    return gr.Timer(active=evt.value == TAB)


# ---------------------------------------------------------------- UI
def build(tabs):
    """Create the tab inside the current gr.Tabs() `tabs`. Returns what app.py needs for the page-load event."""
    w_folder, w_split, w_awake = _watch_options()
    with gr.Tab(TAB, id="mobile") as tab:
        gr.Markdown(INTRO)
        with gr.Row(equal_height=False):
            with gr.Column():
                with gr.Column(elem_id="phone-panel"):
                    gr.Markdown("### 📱 อยู่บ้าน — หน้ามือถือ (Wi-Fi เดียวกับคอม)")
                    phone_box = gr.HTML("", elem_id="phone-box")
                    with gr.Row():
                        phone_on_btn = gr.Button("เปิดหน้าสำหรับมือถือ", variant="primary")
                        phone_off_btn = gr.Button("ปิดหน้ามือถือ", visible=False)
                        phone_key_btn = gr.Button("เปลี่ยนลิงก์ใหม่", visible=False)
                    phone_ok = gr.Checkbox(visible=False)
                    with gr.Accordion("📖 วิธีใช้หน้ามือถือ — กดเพื่ออ่าน", open=False):
                        gr.Markdown(post_guides.PHONE)
                gr.Markdown("### งานที่ส่งเข้ามา (24 ชั่วโมงล่าสุด)")
                jobs_box = gr.Markdown(jobs_md(), elem_id="mobile-jobs")
                with gr.Accordion("📖 งานจากมือถือใช้การตั้งค่าอะไรบ้าง — กดเพื่ออ่าน", open=False):
                    gr.Markdown(SETTINGS_NOTE, elem_id="mobile-settings")
            with gr.Column():
                with gr.Column(elem_id="watch-panel"):
                    gr.Markdown("### ☁️ นอกบ้าน — ส่งวิดีโอและรับคลิปผ่าน Google Drive")
                    watch_box = gr.Markdown(watch.status_md(), elem_id="watch-status")
                    watch_folder = gr.Textbox(value=w_folder, max_lines=1, elem_id="watch-folder",
                                              label="โฟลเดอร์ที่ให้โปรแกรมเฝ้า (อยู่ใน Google Drive บนคอมเครื่องนี้)",
                                              placeholder="เช่น G:\\My Drive\\AutoClip")
                    watch_uses = gr.Markdown(uses_md(), elem_id="watch-uses")
                    watch_split = gr.Checkbox(w_split, label=SPLIT_LABEL, elem_id="watch-split")
                    watch_awake = gr.Checkbox(w_awake, label="กันคอมเข้าโหมดสลีปเองระหว่างเฝ้า (จอดับได้ตามปกติ)")
                    with gr.Row():
                        watch_find_btn = gr.Button("ค้นหา Google Drive ในเครื่องนี้", scale=3, min_width=300)
                        watch_on_btn = gr.Button("เริ่มเฝ้าโฟลเดอร์", variant="primary", scale=2, min_width=180)
                        watch_off_btn = gr.Button("หยุดเฝ้า", scale=2, min_width=180, visible=False)
                    watch_asked = gr.State("")
                    with gr.Accordion("📖 วิธีตั้งค่าและใช้งาน Google Drive — กดเพื่ออ่าน", open=False):
                        gr.Markdown(post_guides.WATCH)
        timer = gr.Timer(10, active=False)

    # ---- events
    phone_outs = [phone_box, phone_on_btn, phone_off_btn, phone_key_btn]
    phone_on_btn.click(phone_on, None, phone_outs)
    phone_off_btn.click(phone_off, None, phone_outs)
    phone_key_btn.click(phone_new_link, phone_ok, phone_outs,
                        js="() => [confirm('เปลี่ยนลิงก์ใหม่? ลิงก์และบุ๊กมาร์กเดิมบนมือถือจะใช้ไม่ได้ ต้องสแกน QR ใหม่')]")

    watch_outs = [watch_box, watch_on_btn, watch_off_btn]
    watch_find_btn.click(watch_find, None, watch_folder)
    watch_on_btn.click(watch_start, [watch_folder, watch_split, watch_awake, watch_asked],
                       watch_outs + [watch_folder, watch_asked])
    watch_off_btn.click(watch_stop, None, watch_outs)
    for comp in (watch_split, watch_awake):
        comp.input(watch_save, [watch_split, watch_awake], None, show_progress="hidden")

    live_outs = watch_outs + [jobs_box, watch_uses]
    timer.tick(live, None, live_outs, show_progress="hidden")
    tab.select(entered, None, phone_outs + live_outs + [timer], show_progress="hidden")
    tabs.select(tick_only_here, None, timer, show_progress="hidden")

    def on_load():
        return (*phone_view(), *live(), *_watch_options())

    load_outs = phone_outs + live_outs + [watch_folder, watch_split, watch_awake]
    return types.SimpleNamespace(tab=tab, on_load=on_load, load_outs=load_outs)
