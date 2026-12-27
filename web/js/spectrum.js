// Spectrum plot on a <canvas>: flux vs wavelength, error bars, per-epoch colours,
// feature markers with plain-language tooltips. No external chart library.

import { h, EPOCH_COLOURS } from "./util.js";

const WMIN = 0.7, WMAX = 5.1;

export class SpectrumPlot {
  constructor(container, { features = [], epochLabels = [] } = {}) {
    this.features = features;
    this.epochLabels = epochLabels;
    this.canvas = h("canvas", { role: "img", "aria-label": "Spectrum plot" });
    this.tip = h("div", { class: "tip" });
    this.legend = h("div", { class: "small muted" });
    this.listenBtn = h("button", { class: "btn", style: "margin-top:6px", onclick: () => this.listen(), "aria-label": "Play the spectrum as sound" }, "♪ Listen");
    this.root = h("div", { class: "spec" }, this.canvas, this.tip, this.legend, this.listenBtn);
    container.replaceChildren(this.root);
    this.samples = [];
    this.canvas.addEventListener("mousemove", (e) => this.hover(e));
    this.canvas.addEventListener("mouseleave", () => (this.tip.style.display = "none"));
    new ResizeObserver(() => this.draw()).observe(this.canvas);
  }

  // samples: [[wave_um, flux_ujy, err_ujy, epoch, band], ...]
  set(samples, title = "") {
    this.samples = (samples || []).filter((s) => Number.isFinite(s[1]));
    this.title = title;
    const eps = [...new Set(this.samples.map((s) => s[3]))].sort();
    this.legend.replaceChildren(
      ...eps.map((e) => h("span", { style: "margin-right:10px" },
        h("span", { style: `display:inline-block;width:9px;height:9px;border-radius:50%;background:${EPOCH_COLOURS[e % EPOCH_COLOURS.length]};margin-right:4px` }),
        this.epochLabels[e] || `epoch ${e + 1}`)),
    );
    const n = this.samples.length;
    this.canvas.setAttribute("aria-label", n ? `Spectrum with ${n} measurements from ${WMIN} to ${WMAX} microns. ${title}` : "No spectrum");
    this.draw();
  }

  // Sonification: sweep from short to long wavelength in 4 s; brighter = higher pitch.
  listen() {
    const pts = [...this.samples].sort((a, b) => a[0] - b[0]);
    if (pts.length < 3) return;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    const ac = (this._ac ||= new AC());
    const fl = pts.map((p) => Math.max(p[1], 1e-3));
    const lo = Math.log(Math.min(...fl)), hi = Math.log(Math.max(...fl));
    const osc = ac.createOscillator(), gain = ac.createGain();
    osc.type = "sine";
    const t0 = ac.currentTime + 0.05, dur = 4;
    gain.gain.setValueAtTime(0, t0);
    gain.gain.linearRampToValueAtTime(0.15, t0 + 0.1);
    gain.gain.setValueAtTime(0.15, t0 + dur - 0.2);
    gain.gain.linearRampToValueAtTime(0, t0 + dur);
    pts.forEach((p, i) => {
      const t = t0 + ((p[0] - WMIN) / (WMAX - WMIN)) * dur;
      const f = 220 * 2 ** (2 * (Math.log(fl[i]) - lo) / (hi - lo || 1)); // 220-880 Hz
      if (i === 0) osc.frequency.setValueAtTime(f, t0);
      else osc.frequency.linearRampToValueAtTime(f, Math.max(t, t0));
    });
    osc.connect(gain).connect(ac.destination);
    osc.start(t0);
    osc.stop(t0 + dur + 0.05);
  }

  geom() {
    const r = this.canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    return { w: r.width, h: r.height, dpr, l: 46, r: 8, t: 14, b: 26 };
  }

  scales(g) {
    const ys = this.samples.map((s) => s[1]);
    let lo = Math.min(0, ...ys), hi = Math.max(...ys, 1);
    // robust top: ignore extreme outliers
    const sorted = [...ys].sort((a, b) => a - b);
    if (sorted.length > 10) hi = Math.max(sorted[Math.floor(sorted.length * 0.98)] * 1.15, 1);
    if (sorted.length > 10) lo = Math.min(0, sorted[Math.floor(sorted.length * 0.02)] * 1.15);
    const x = (w) => g.l + ((w - WMIN) / (WMAX - WMIN)) * (g.w - g.l - g.r);
    const y = (f) => g.t + (1 - (f - lo) / (hi - lo || 1)) * (g.h - g.t - g.b);
    return { x, y, lo, hi };
  }

  draw() {
    const g = this.geom();
    if (!g.w) return;
    const c = this.canvas;
    c.width = Math.round(g.w * g.dpr);
    c.height = Math.round(g.h * g.dpr);
    const ctx = c.getContext("2d");
    ctx.setTransform(g.dpr, 0, 0, g.dpr, 0, 0);
    const css = getComputedStyle(document.documentElement);
    const fg = css.getPropertyValue("--fg").trim(), muted = css.getPropertyValue("--muted").trim(), line = css.getPropertyValue("--line").trim();
    ctx.clearRect(0, 0, g.w, g.h);
    ctx.font = "11px system-ui, sans-serif";
    if (!this.samples.length) {
      ctx.fillStyle = muted;
      ctx.textAlign = "center";
      ctx.fillText("Click a star or anywhere in the image to see its spectrum", g.w / 2, g.h / 2);
      return;
    }
    const s = this.scales(g);
    // axes
    ctx.strokeStyle = line;
    ctx.fillStyle = muted;
    ctx.lineWidth = 1;
    ctx.textAlign = "center";
    for (let w = 1; w <= 5; w++) {
      const xx = s.x(w);
      ctx.beginPath(); ctx.moveTo(xx, g.t); ctx.lineTo(xx, g.h - g.b); ctx.stroke();
      ctx.fillText(`${w} µm`, xx, g.h - 8);
    }
    ctx.textAlign = "right";
    for (const f of niceTicks(s.lo, s.hi, 4)) {
      const yy = s.y(f);
      ctx.beginPath(); ctx.moveTo(g.l, yy); ctx.lineTo(g.w - g.r, yy); ctx.stroke();
      ctx.fillText(fmtFlux(f), g.l - 4, yy + 3);
    }
    // features
    ctx.setLineDash([3, 3]);
    ctx.strokeStyle = muted;
    ctx.textAlign = "left";
    for (const f of this.features) {
      const xx = s.x(f.um);
      ctx.beginPath(); ctx.moveTo(xx, g.t); ctx.lineTo(xx, g.h - g.b); ctx.stroke();
      ctx.save(); ctx.translate(xx + 3, g.t + 2); ctx.rotate(Math.PI / 2); ctx.fillText(f.label, 0, 0); ctx.restore();
    }
    ctx.setLineDash([]);
    // points
    for (const [w, f, e, ep] of this.samples) {
      const col = EPOCH_COLOURS[ep % EPOCH_COLOURS.length];
      const xx = s.x(w), yy = s.y(f);
      ctx.strokeStyle = col;
      ctx.globalAlpha = 0.5;
      ctx.beginPath(); ctx.moveTo(xx, s.y(f - e)); ctx.lineTo(xx, s.y(f + e)); ctx.stroke();
      ctx.globalAlpha = 1;
      ctx.fillStyle = col;
      ctx.beginPath(); ctx.arc(xx, yy, 2.4, 0, Math.PI * 2); ctx.fill();
    }
    ctx.fillStyle = fg;
    ctx.textAlign = "left";
    ctx.fillText(this.title || "", g.l + 4, g.t + 10);
    ctx.fillStyle = muted;
    ctx.save(); ctx.translate(11, g.h / 2); ctx.rotate(-Math.PI / 2); ctx.textAlign = "center"; ctx.fillText("flux (µJy)", 0, 0); ctx.restore();
    this._s = s; this._g = g;
  }

  hover(ev) {
    if (!this._s) return;
    const r = this.canvas.getBoundingClientRect();
    const mx = ev.clientX - r.left, my = ev.clientY - r.top;
    let text = "";
    for (const f of this.features) {
      if (Math.abs(this._s.x(f.um) - mx) < 5) text = `<b>${f.label}</b> (${f.um} µm)<br>${f.help}`;
    }
    if (!text) {
      let best = null, bd = 12;
      for (const smp of this.samples) {
        const d = Math.hypot(this._s.x(smp[0]) - mx, this._s.y(smp[1]) - my);
        if (d < bd) { bd = d; best = smp; }
      }
      if (best) text = `${best[0].toFixed(3)} µm · ${fmtFlux(best[1])} ± ${fmtFlux(best[2])} µJy<br>${this.epochLabels[best[3]] || ""} · ${best[4]}`;
    }
    if (!text) { this.tip.style.display = "none"; return; }
    this.tip.innerHTML = text; // feature text comes from our own manifest
    this.tip.style.display = "block";
    this.tip.style.left = Math.min(mx + 10, r.width - 200) + "px";
    this.tip.style.top = my + 10 + "px";
  }
}

function niceTicks(lo, hi, n) {
  const span = hi - lo || 1;
  const step0 = span / n;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= step0) || step0;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
  return out;
}

function fmtFlux(f) {
  const a = Math.abs(f);
  if (a >= 1e6) return (f / 1e6).toFixed(1) + "M";
  if (a >= 1e3) return (f / 1e3).toFixed(a >= 1e4 ? 0 : 1) + "k";
  return f.toFixed(a < 10 ? 1 : 0);
}
