/* AutoClip timeline (tab ②).
   One clip at a time: its phrases are blocks in play order, with the sound's waveform inside. Drag a block's
   edge to move the cut point, split at the red line, play the cut sequence straight from the source video.
   Python (timeline.py / app.py) sends the data through window.acTL.load(json); edits go back as small
   commands that app.py picks up with window.acTL.takeCmd() when the hidden #tl-go button is clicked. */
(() => {
  "use strict";
  const PAD = 14, RULER = 20, BY = 24, BH = 74, LANE_M = 102, LANE_L = 119, H = 136, EDGE = 7;
  const T = { d: null, wave: null, step: 0.02, pps: 60, fit: true, sel: -1, head: 0, drag: null, seq: null,
              cmds: [], hover: null, dirty: true, lastW: 0, msg: "", msgAt: 0, key: "", down: null, scrub: 0 };
  const el = (id) => document.getElementById(id);
  const vid = () => document.querySelector("#src-video video");
  const clamp = (x, a, b) => Math.min(Math.max(x, a), b);
  const fmt = (t) => { const m = Math.floor(t / 60); return m + ":" + (t - m * 60).toFixed(2).padStart(5, "0"); };
  const say = (text) => { T.msg = text; T.msgAt = Date.now(); T.dirty = true; };

  // ------------------------------------------------------------ data
  function load(json) {
    let d = null;
    try { d = typeof json === "string" ? JSON.parse(json || "null") : json; } catch (e) { d = null; }
    if (!d) return;
    if (d.wave !== undefined) {
      const bin = atob(d.wave || ""), a = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) a[i] = bin.charCodeAt(i);
      T.wave = a; T.step = d.step || 0.02;
    }
    const key = d.empty ? "" : d.proj + "/" + d.uid;
    if (key !== T.key) { T.key = key; T.fit = true; T.head = 0; T.sel = -1; stopSeq(); }
    T.d = d; T.drag = null;
    if (d.blocks) {
      if (d.sel !== null && d.sel !== undefined) T.sel = d.blocks.findIndex((b) => b.pi === d.sel);
      if (T.sel >= d.blocks.length) T.sel = -1;
      T.head = clamp(T.head, 0, d.total || 0);
    }
    T.dirty = true;
  }
  function segs() {            // every kept piece of source, in play order: {s, e, o, bi}
    const out = [];
    if (T.d && T.d.blocks) T.d.blocks.forEach((b, bi) => b.segs.forEach((g) => out.push({ s: g[0], e: g[1], o: g[2], bi })));
    return out;
  }
  function locate(pos) {       // clip time -> which piece, and the source time there
    const S = segs();
    for (let i = 0; i < S.length; i++) {
      const len = S[i].e - S[i].s;
      if (pos < S[i].o + len - 1e-6 || i === S.length - 1) return { i, bi: S[i].bi, src: S[i].s + clamp(pos - S[i].o, 0, len) };
    }
    return null;
  }
  function outOf(src, prefer) { // source time -> clip time (the selected block wins when a moment is used twice)
    let hit = null;
    for (const g of segs()) {
      if (src < g.s - 0.02 || src > g.e + 0.02) continue;
      const o = g.o + clamp(src - g.s, 0, g.e - g.s);
      if (g.bi === prefer) return o;
      if (hit === null) hit = o;
    }
    return hit;
  }
  function send(cmd) {
    const b = document.querySelector("#tl-go");
    if (!b) return;
    T.cmds.push(JSON.stringify(cmd));
    b.click();
  }

  // ------------------------------------------------------------ geometry
  function geom() {            // pixel span of every block, with the edge being dragged applied
    const d = T.d, out = [];
    let shift = 0;
    d.blocks.forEach((b, bi) => {
      let x0 = PAD + b.o * T.pps + shift, x1 = x0 + b.len * T.pps, s = b.s, e = b.e, live = false;
      if (T.drag && T.drag.bi === bi) {
        live = true;
        const dx = (T.drag.v - T.drag.base) * T.pps;
        if (T.drag.side === "R") { x1 += dx; e = T.drag.v; shift += dx; }   // later blocks ride along
        else { x0 += dx; s = T.drag.v; }                                     // the left edge follows the mouse
      }
      out.push({ x0, x1: Math.max(x1, x0 + 2), s, e, live });
    });
    return out;
  }
  function hit(x, y) {
    if (!T.d || !T.d.blocks || !T.d.blocks.length) return null;
    const G = geom();
    if (y >= BY && y <= BY + BH) {
      let best = null;
      G.forEach((g, bi) => {
        [["L", g.x0], ["R", g.x1]].forEach(([side, ex]) => {
          const dist = Math.abs(x - ex);
          // on a shared border the side of the border decides: left of it = end of the earlier block
          const ok = dist <= EDGE && (side === "R" ? x <= ex + (bi === G.length - 1 ? EDGE : 0.5) : x >= ex - (bi === 0 ? EDGE : 0.5));
          if (ok && (!best || dist < best.dist)) best = { type: "edge", bi, side, dist };
        });
      });
      if (best) return best;
      const bi = G.findIndex((g) => x >= g.x0 && x <= g.x1);
      if (bi >= 0) return { type: "block", bi };
    }
    return { type: "bg" };
  }

  // ------------------------------------------------------------ drawing
  function drawWave(g, x0, x1, s, e, y, h, color) {
    const w = T.wave;
    if (!w || !w.length || x1 - x0 < 1) return;
    const mid = y + h / 2, per = (e - s) / (x1 - x0);   // seconds per pixel
    g.strokeStyle = color; g.lineWidth = 1; g.beginPath();
    for (let px = Math.ceil(x0); px < x1; px++) {
      const t = s + (px - x0) * per;
      let a = Math.floor(t / T.step), b = Math.max(a + 1, Math.floor((t + per) / T.step));
      let v = 0;
      for (let i = Math.max(a, 0); i < b && i < w.length; i++) if (w[i] > v) v = w[i];
      const amp = Math.max(0.5, (v / 255) * (h / 2 - 1));
      g.moveTo(px + 0.5, mid - amp); g.lineTo(px + 0.5, mid + amp);
    }
    g.stroke();
  }
  function label(g, text, x, y, w, color, font) {
    if (w < 14) return;
    g.save(); g.beginPath(); g.rect(x, y - 13, w, 18); g.clip();
    g.fillStyle = color; g.font = font || "12px sans-serif"; g.textBaseline = "alphabetic";
    g.fillText(text, x + 5, y);
    g.restore();
  }
  function draw() {
    const c = el("tl-canvas"), box = el("tl-scroll");
    if (!c || !box) return;
    const W0 = box.clientWidth;
    if (!W0) return;                                        // the tab is not on screen
    const d = T.d, has = d && d.blocks && d.blocks.length, total = has ? d.total : 0;
    if (T.fit && total) T.pps = clamp((W0 - 2 * PAD) / total, 6, 600);
    if (total) T.pps = Math.min(T.pps, 30000 / total);      // browsers cap the size of a canvas
    const G = has ? geom() : [];
    const right = has ? Math.max(G[G.length - 1].x1, PAD + total * T.pps) : 0;
    const W = Math.max(W0, Math.ceil(right + PAD)), dpr = window.devicePixelRatio || 1;
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) {
      c.width = Math.round(W * dpr); c.height = Math.round(H * dpr);
    }
    c.style.width = W + "px"; c.style.height = H + "px";
    const g = c.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = "#15171c"; g.fillRect(0, 0, W, H);
    const info = el("tl-info");
    if (!has) {
      g.fillStyle = "#9aa4b2"; g.font = "14px sans-serif";
      g.fillText((d && d.empty) || "คลิกแถวในตารางเพื่อดูไทม์ไลน์ของคลิปนั้น", PAD, H / 2 + 5);
      if (info) info.textContent = "";
      return;
    }
    // ruler
    const steps = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 30, 60];
    const major = steps.find((s) => s * T.pps >= 56) || 60, minor = major / (major >= 1 ? 5 : 2);
    g.strokeStyle = "#3a4050"; g.fillStyle = "#9aa4b2"; g.font = "11px sans-serif"; g.lineWidth = 1;
    g.beginPath();
    for (let t = 0; t <= total + 1e-6; t += minor) {
      const x = Math.round(PAD + t * T.pps) + 0.5, big = Math.abs(t / major - Math.round(t / major)) < 1e-6;
      g.moveTo(x, big ? 4 : 12); g.lineTo(x, RULER - 2);
      if (big) g.fillText(major < 1 ? t.toFixed(1) : (t >= 60 ? fmt(t).slice(0, -3) : Math.round(t) + " วิ"), x + 3, 11);
    }
    g.stroke();
    // blocks
    d.blocks.forEach((b, bi) => {
      const q = G[bi], w = q.x1 - q.x0, on = bi === T.sel;
      g.fillStyle = q.live ? "#3b6fb0" : (bi % 2 ? "#27466f" : "#2d5282");
      g.globalAlpha = q.live ? 0.92 : 1;
      g.fillRect(q.x0, BY, w, BH);
      g.globalAlpha = 1;
      if (q.live) drawWave(g, q.x0, q.x1, q.s, q.e, BY + 18, BH - 20, "rgba(255,255,255,.75)");
      else {
        const off = q.x0 - (PAD + b.o * T.pps);              // blocks pushed along by a drag keep their own sound
        b.segs.forEach((sg, k) => {
          const sx = PAD + sg[2] * T.pps + off, ex = sx + (sg[1] - sg[0]) * T.pps;
          drawWave(g, sx, ex, sg[0], sg[1], BY + 18, BH - 20, "rgba(255,255,255,.62)");
          if (k) { g.strokeStyle = "rgba(255,255,255,.45)"; g.setLineDash([3, 3]); g.beginPath();
                   g.moveTo(Math.round(sx) + 0.5, BY + 18); g.lineTo(Math.round(sx) + 0.5, BY + BH); g.stroke(); g.setLineDash([]); }
        });
      }
      g.fillStyle = "rgba(0,0,0,.28)"; g.fillRect(q.x0, BY, w, 18);
      label(g, (b.pi + 1) + " · " + b.text, q.x0, BY + 13, w, "#fff");
      g.strokeStyle = on ? "#f59e0b" : "#15171c"; g.lineWidth = on ? 2 : 1;
      g.strokeRect(q.x0 + (on ? 1 : 0.5), BY + (on ? 1 : 0.5), w - (on ? 2 : 1), BH - (on ? 2 : 1));
      const hv = T.hover && T.hover.type === "edge" && T.hover.bi === bi ? T.hover.side : (q.live ? T.drag.side : "");
      if (on || hv) {
        g.fillStyle = "#f59e0b";
        if (on || hv === "L") { g.globalAlpha = hv === "L" ? 1 : 0.55; g.fillRect(q.x0, BY, 4, BH); }
        if (on || hv === "R") { g.globalAlpha = hv === "R" ? 1 : 0.55; g.fillRect(q.x1 - 4, BY, 4, BH); }
        g.globalAlpha = 1;
      }
      if (b.media) {
        g.fillStyle = "#7c3aed"; g.fillRect(q.x0 + 0.5, LANE_M, w - 1, 13);
        label(g, "ภาพ " + b.media, q.x0, LANE_M + 11, w, "#fff", "10px sans-serif");
      }
    });
    // label lane: where the hook and the call-to-action banners are on screen
    const end = PAD + total * T.pps;
    if (d.hook > 0) { g.fillStyle = "#f59e0b"; g.fillRect(PAD, LANE_L, d.hook * T.pps, 11);
                      label(g, "ป้ายฮุก", PAD, LANE_L + 9, d.hook * T.pps, "#111", "10px sans-serif"); }
    if (d.cta > 0) { g.fillStyle = "#10b981"; g.fillRect(end - d.cta * T.pps, LANE_L, d.cta * T.pps, 11);
                     label(g, "ป้าย CTA", end - d.cta * T.pps, LANE_L + 9, d.cta * T.pps, "#111", "10px sans-serif"); }
    // playhead
    const hx = Math.round(PAD + T.head * T.pps) + 0.5;
    g.strokeStyle = "#ff4d4f"; g.lineWidth = 1.5; g.beginPath(); g.moveTo(hx, 2); g.lineTo(hx, H - 2); g.stroke();
    g.fillStyle = "#ff4d4f"; g.beginPath(); g.moveTo(hx - 5, 0); g.lineTo(hx + 5, 0); g.lineTo(hx, 8); g.closePath(); g.fill();
    // text under the canvas
    if (info) {
      let s = "คลิป " + d.label + " · ยาว " + total.toFixed(1) + " วิ · เส้นแดงที่ " + T.head.toFixed(2) + " วิ";
      const b = T.drag ? d.blocks[T.drag.bi] : d.blocks[T.sel];
      if (b) {
        const q = G[T.drag ? T.drag.bi : T.sel];
        s += " · ท่อน " + (b.pi + 1) + ": " + fmt(q.s) + "–" + fmt(q.e) + " (" + (q.e - q.s).toFixed(2) + " วิ)";
      }
      if (T.msg && Date.now() - T.msgAt < 6000) s += " · " + T.msg;
      if (info.textContent !== s) info.textContent = s;
    }
    const play = el("tl-play"), want = T.seq ? "⏸ หยุด" : "▶ เล่นตามที่ตัด";
    if (play && play.textContent !== want) play.textContent = want;
    const undo = el("tl-undo");
    if (undo) undo.disabled = !(d.undo > 0);
  }

  // ------------------------------------------------------------ playing the cut
  function seek(src) { const v = vid(); if (v && isFinite(src)) { try { v.currentTime = src; } catch (e) {} } }
  function setHead(pos, alsoSeek) {
    if (!T.d || !T.d.total) return;
    T.head = clamp(pos, 0, T.d.total);
    if (alsoSeek) { const at = locate(T.head); if (at) seek(at.src); }
    T.dirty = true;
  }
  function stopSeq(pause) {
    if (!T.seq) return;
    T.seq = null; T.dirty = true;
    const v = vid(); if (pause && v) v.pause();
  }
  function startSeq() {
    const v = vid();
    if (!v || !T.d || !T.d.total) { say("ยังไม่มีวิดีโอต้นฉบับให้เล่น"); return; }
    if (T.head >= T.d.total - 0.05) T.head = 0;
    const at = locate(T.head);
    if (!at) return;
    T.seq = { i: at.i, wait: performance.now() + 150 };
    seek(at.src);
    const p = v.play(); if (p && p.catch) p.catch(() => {});
    requestAnimationFrame(stepSeq);
  }
  function stepSeq() {
    if (!T.seq) return;
    const v = vid(), S = segs();
    if (!v || !S.length || T.seq.i >= S.length) { stopSeq(true); return; }
    const g = S[T.seq.i], t = v.currentTime, settling = v.seeking || performance.now() < T.seq.wait;
    if (!settling) {
      if (v.paused) { stopSeq(false); return; }                       // paused with the video's own button
      if (t < g.s - 0.6 || t > g.e + 0.6) { stopSeq(false); return; } // the user jumped somewhere else
      if (t >= g.e - 0.03) {                                           // end of this piece: on to the next one
        T.seq.i++;
        if (T.seq.i >= S.length) { T.head = T.d.total; stopSeq(true); return; }
        const n = S[T.seq.i];
        if (Math.abs(n.s - t) > 0.08) { seek(n.s); T.seq.wait = performance.now() + 120; }
      } else {
        T.head = g.o + clamp(t - g.s, 0, g.e - g.s);
      }
      const box = el("tl-scroll");                                     // keep the red line in view
      if (box) { const x = PAD + T.head * T.pps; if (x < box.scrollLeft + 30 || x > box.scrollLeft + box.clientWidth - 30) box.scrollLeft = Math.max(0, x - 80); }
      T.dirty = true;
    }
    requestAnimationFrame(stepSeq);
  }

  // ------------------------------------------------------------ mouse
  function pos(e) { const c = el("tl-canvas"), r = c.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; }
  document.addEventListener("mousedown", (e) => {
    if (!e.target.closest || !e.target.closest("#tl-canvas") || e.button !== 0 || !T.d || !T.d.blocks) return;
    const p = pos(e), h = hit(p.x, p.y);
    if (!h) return;
    e.preventDefault();
    stopSeq(true);
    if (h.type === "edge") {
      const b = T.d.blocks[h.bi], base = h.side === "R" ? b.e : b.s;
      T.drag = { bi: h.bi, side: h.side, base, v: base, x: p.x, sent: false };
      const v = vid(); if (v) v.pause();
      select(h.bi);
    } else {
      T.down = { x: p.x, bi: h.type === "block" ? h.bi : -1 };
    }
    T.dirty = true;
  }, true);
  document.addEventListener("mousemove", (e) => {
    const c = el("tl-canvas");
    if (!c || !T.d || !T.d.blocks) return;
    if (T.drag && !T.drag.sent) {
      const p = pos(e), b = T.d.blocks[T.drag.bi], dur = T.d.dur || 1e9;
      let v = T.drag.base + (p.x - T.drag.x) / T.pps;
      v = T.drag.side === "R" ? clamp(v, b.s + 0.2, Math.min(dur, b.s + 60)) : clamp(v, Math.max(0, b.e - 60), b.e - 0.2);
      T.drag.v = Math.round(v * 100) / 100;
      const now = performance.now();
      if (now - T.scrub > 70) { T.scrub = now; seek(T.drag.side === "R" ? Math.max(T.drag.v - 0.04, 0) : T.drag.v); }
      T.dirty = true;
      return;
    }
    if (e.target === c) {
      const p = pos(e), h = hit(p.x, p.y), key = h ? h.type + (h.bi ?? "") + (h.side || "") : "";
      const old = T.hover ? T.hover.type + (T.hover.bi ?? "") + (T.hover.side || "") : "";
      if (key !== old) { T.hover = h; T.dirty = true; }
      c.style.cursor = h && h.type === "edge" ? "ew-resize" : (h && h.type === "block" ? "pointer" : "default");
    } else if (T.hover) { T.hover = null; T.dirty = true; }
  }, true);
  document.addEventListener("mouseup", (e) => {
    if (T.drag && !T.drag.sent) {
      const dg = T.drag, b = T.d.blocks[dg.bi];
      if (Math.abs(dg.v - dg.base) >= 0.01) {
        dg.sent = true;                                    // keep showing the new edge until Python answers
        setTimeout(() => { if (T.drag === dg) { T.drag = null; T.dirty = true; } }, 4000);
        send({ op: "trim", ci: T.d.ci, pi: b.pi, s: dg.side === "L" ? dg.v : b.s, e: dg.side === "R" ? dg.v : b.e });
      } else T.drag = null;
      T.dirty = true;
      return;
    }
    if (T.down) {
      const c = el("tl-canvas"), dn = T.down;
      T.down = null;
      if (!c || !T.d) return;
      const p = pos(e);
      if (Math.abs(p.x - dn.x) > 4) return;
      if (dn.bi >= 0) select(dn.bi);
      setHead((p.x - PAD) / T.pps, true);
    }
  }, true);
  function select(bi) {
    if (!T.d || !T.d.blocks[bi]) return;
    if (T.sel !== bi) { T.sel = bi; send({ op: "select", ci: T.d.ci, pi: T.d.blocks[bi].pi }); }
    T.dirty = true;
  }

  // ------------------------------------------------------------ buttons
  document.addEventListener("click", (e) => {
    const b = e.target.closest && e.target.closest("#ac-tl button");
    if (!b) return;
    const d = T.d, has = d && d.blocks && d.blocks.length, cur = has && T.sel >= 0 ? d.blocks[T.sel] : null;
    const box = el("tl-scroll");
    switch (b.id) {
      case "tl-play": T.seq ? stopSeq(true) : startSeq(); break;
      case "tl-split": {
        if (!has) break;
        stopSeq(true);
        const at = locate(T.head), blk = at ? d.blocks[at.bi] : null;
        if (!blk) break;
        if (at.src < blk.s + 0.25 || at.src > blk.e - 0.25) { say("เลื่อนเส้นแดงเข้ามาในท่อนที่จะตัดก่อน (คลิกบนไทม์ไลน์)"); break; }
        send({ op: "split", ci: d.ci, pi: blk.pi, t: Math.round(at.src * 100) / 100, s: blk.s, e: blk.e });
        break;
      }
      case "tl-left": case "tl-right":
        if (!cur) { say("คลิกเลือกท่อนบนไทม์ไลน์ก่อน"); break; }
        stopSeq(true); send({ op: "move", ci: d.ci, pi: cur.pi, delta: b.id === "tl-left" ? -1 : 1 }); break;
      case "tl-del":
        if (!cur) { say("คลิกเลือกท่อนบนไทม์ไลน์ก่อน"); break; }
        stopSeq(true); send({ op: "delete", ci: d.ci, pi: cur.pi }); break;
      case "tl-undo": stopSeq(true); send({ op: "undo" }); break;
      case "tl-fit": T.fit = true; if (box) box.scrollLeft = 0; break;
      case "tl-zi": case "tl-zo": {
        const keep = PAD + T.head * T.pps - (box ? box.scrollLeft : 0);     // the red line stays where it is on screen
        T.fit = false; T.pps = clamp(T.pps * (b.id === "tl-zi" ? 1.6 : 1 / 1.6), 6, 600);
        draw();
        if (box) box.scrollLeft = Math.max(0, PAD + T.head * T.pps - keep);
        break;
      }
    }
    T.dirty = true;
  }, true);

  // ------------------------------------------------------------ housekeeping
  setInterval(() => {
    const box = el("tl-scroll"), cv = el("tl-canvas");
    if (box && box.clientWidth !== T.lastW) { T.lastW = box.clientWidth; T.dirty = true; }
    if (cv !== T.canvas) { T.canvas = cv; T.dirty = true; }               // the page rebuilt the canvas: draw again
    const v = vid();
    if (v && !T.seq && !T.drag && !v.paused && T.d && T.d.blocks) {       // the video plays on its own: follow it
      const o = outOf(v.currentTime, T.sel);
      if (o !== null && Math.abs(o - T.head) > 0.01) { T.head = o; T.dirty = true; }
    }
    if (T.msg && Date.now() - T.msgAt >= 6000) { T.msg = ""; T.dirty = true; }
  }, 120);
  const loop = () => { if (T.dirty) { T.dirty = false; try { draw(); } catch (e) { console.error("timeline", e); } } requestAnimationFrame(loop); };
  requestAnimationFrame(loop);

  // takeCmd hands over everything that is waiting, so a click that never reached Python loses nothing
  window.acTL = { load, takeCmd: () => JSON.stringify(T.cmds.splice(0).map((c) => JSON.parse(c))), state: T };
})();
