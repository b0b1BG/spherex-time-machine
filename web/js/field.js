// Field view: the comparator (blink / slider / swipe / difference / time-colour /
// exposures / wavelength demo), overlays, spectrum panel and sharing.

import { api, fieldURL } from "./api.js";
import { SpectrumPlot } from "./spectrum.js";
import { TanWCS, fmtRA, fmtDec } from "./wcs.js";
import { $, h, toast, store, reducedMotion, cbMode, loadImage, EPOCH_COLOURS } from "./util.js";
import { maybeTour } from "./tour.js";

const MODES = [
  { id: "blink", label: "Blink", key: "1", help: "Flips between visits taken about six months apart. Stars stay put; anything that jumps, appears or vanishes changed. Both visits use the same wavelengths, so stars don't flicker just because of the filter." },
  { id: "slider", label: "Slider", key: "2", help: "Drag the time slider to fade smoothly from one visit to the next." },
  { id: "swipe", label: "Swipe", key: "3", help: "Drag the divider across the image: the left side is one visit, the right side another." },
  { id: "diff", label: "Difference", key: "4", help: "Later visit minus earlier visit, in units of noise. Orange = brighter now, blue = fainter now. Static stars cancel out; a blue+orange pair means something moved." },
  { id: "timecolour", label: "Time-colour", key: "5", help: "Each visit gets its own colour. Things that didn't change add up to white or grey; anything that moved shows up as separate coloured dots." },
  { id: "exposures", label: "Exposures", key: "6", help: "Every individual 2-minute exposure in time order. Asteroids move noticeably between exposures taken hours apart. The circles mark known asteroids from JPL." },
  { id: "lvf", label: "Why match λ?", key: "7", help: "SPHEREx's filter changes wavelength across the detector, so the same star is seen at a different colour each time it lands somewhere new. A naive blink compares different wavelengths and every star seems to change. The matched blink compares the same wavelength." },
];

const TRACK_MODES = [
  { id: "exposures", label: "Follow", key: "1", help: "Every frame is centred on the moving object's predicted position (JPL Horizons), so it stays in the middle (circled) while background stars stream past." },
  { id: "blink", label: "Stacked on target", key: "2", help: "The median of all frames aligned on the object. The object adds up and gets sharper, while stars land in a different place in each frame and mostly vanish." },
];

export async function renderField(main, params) {
  main.replaceChildren();
  const view = new FieldView(main, params);
  await view.init();
  return () => view.destroy();
}

class FieldView {
  constructor(main, params) {
    this.main = main;
    this.params = params;
    this.imgs = new Map();
    this.view = { scale: 1, cx: 0, cy: 0 };
    this.frame = 0;
    this.slider = 0;
    this.split = 0.5;
    this.playing = false;
    this.speed = store.get("speed", 1.5);
    this.overlays = store.get("overlays", { known: true, gaia: true, cands: true });
    this.lvfVariant = "naive";
    this.selected = null;
    this.timers = [];
    this.onKey = (e) => this.key(e);
  }

  destroy() {
    this.stop();
    this.timers.forEach(clearInterval);
    document.removeEventListener("keydown", this.onKey);
    this.ro && this.ro.disconnect();
  }

  // ------------------------------------------------------------ layout
  buildLayout() {
    this.canvas = h("canvas", { tabindex: "0", "aria-label": "SPHEREx image viewer. Use arrow keys to change frames, space to play." });
    this.label = h("div", { class: "frame-label", "aria-live": "polite" });
    this.readout = h("div", { class: "readout" }, "—");
    this.legendEl = h("div", { class: "legend", hidden: true });
    this.loading = h("div", { class: "loading", hidden: true });
    const zoom = h("div", { class: "zoom" },
      h("button", { "aria-label": "Zoom in", onclick: () => this.zoomBy(1.5) }, "+"),
      h("button", { "aria-label": "Zoom out", onclick: () => this.zoomBy(1 / 1.5) }, "−"),
      h("button", { "aria-label": "Reset view", onclick: () => this.fit() }, "⤢"));
    this.viewer = h("div", { class: "viewer" }, this.canvas, h("div", { class: "hud" }, this.label, this.readout), this.legendEl, zoom, this.loading);
    this.panel = h("aside", { class: "panel", "aria-label": "Field controls" });
    this.main.append(h("div", { class: "fieldview" }, this.viewer, this.panel));
    this.ro = new ResizeObserver(() => this.draw());
    this.ro.observe(this.viewer);
    this.bindPointer();
    document.addEventListener("keydown", this.onKey);
  }

  showLoading(html, frac = null) {
    this.loading.hidden = false;
    this.loading.innerHTML = `<div>${html}${frac == null ? "" : `<div class="progress"><div style="width:${Math.round(frac * 100)}%"></div></div>`}</div>`;
  }

  // ------------------------------------------------------------ data
  async init() {
    this.buildLayout();
    const p = this.params;
    try {
      let id = p.get("id");
      if (!id) {
        const ra = parseFloat(p.get("ra")), dec = parseFloat(p.get("dec"));
        const size = parseFloat(p.get("size") || "10");
        if (!Number.isFinite(ra) || !Number.isFinite(dec)) throw new Error("This link is missing coordinates.");
        this.showLoading("Checking the archive…");
        const r = await api.field(ra, dec, size);
        id = r.body.field_id;
        if (r.status === 202) await this.waitForJob(r.body.job);
      }
      this.showLoading("Loading images…");
      this.m = await api.manifest(id);
    } catch (e) {
      this.showLoading(`<p class="err">${escapeHTML(e.message)}</p><p><a class="btn" href="/" data-link>Back to featured fields</a></p>`);
      return;
    }
    this.id = this.m.id;
    this.isTrack = this.m.kind === "track";
    this.modes = this.isTrack ? TRACK_MODES : MODES;
    this.wcs = new TanWCS(this.m.grid);
    document.title = `${this.m.name} · Sky Time Machine`;
    const want = p.get("band");
    const bands = this.m.bands.map((b) => b.id);
    this.band = bands.includes(want) ? want : this.m.best_band || (bands.includes("D2") ? "D2" : bands[0]);
    const mode = p.get("mode");
    this.mode = this.modes.some((m) => m.id === mode) ? mode : this.isTrack ? "exposures" : reducedMotion() ? "slider" : "blink";
    const eps = (p.get("epochs") || "").split(",").map(Number).filter(Number.isFinite);
    this.pairA = eps[0] ?? 0;
    this.pairB = eps[1] ?? this.m.epochs.length - 1;
    Promise.all([
      api.candidates(this.id).catch(() => api.fieldJSON(this.id, "candidates.json")).catch(() => []),
      api.fieldJSON(this.id, "known_objects.json").catch(() => ({})),
      api.fieldJSON(this.id, "spectra.json").catch(() => ({ sources: [] })),
    ]).then(([c, k, s]) => {
      this.cands = c || [];
      this.known = k || {};
      this.spectra = s || { sources: [] };
      this.renderPanel();
      this.draw();
    });
    this.cands = []; this.known = {}; this.spectra = { sources: [] };
    this.renderPanel();
    await this.loadBand();
    this.fit();
    if ((this.mode === "blink" || (this.isTrack && this.mode === "exposures")) && !reducedMotion()) this.play();
    maybeTour();
  }

  async waitForJob(job) {
    let j = job;
    for (;;) {
      if (j.status === "failed") throw new Error(j.error || "The build failed.");
      if (j.status === "done") return;
      const frac = j.total ? j.progress / j.total : 0;
      this.showLoading(`<b>Building this field from SPHEREx data</b><br><span class="small">${escapeHTML(j.message || "Queued")}</span><br><span class="small muted">First visits take a few minutes; afterwards it's instant for everyone.</span>`, frac);
      await new Promise((r) => setTimeout(r, 3000));
      j = await api.job(j.id);
    }
  }

  bandRec() { return this.m.bands.find((b) => b.id === this.band); }

  // Track frames are each centred on the target: same grid, different centre.
  wcsFor(fr) {
    const e = fr && fr.exposure;
    if (!this.isTrack || !e || e.target_ra == null) return this.wcs;
    return new TanWCS({ ...this.m.grid, crval: [e.target_ra, e.target_dec] });
  }

  bandExposures() {
    return this.m.exposures.filter((e) => e.band === this.band).sort((a, b) => a.mjd - b.mjd);
  }

  async getImg(path) {
    if (!this.imgs.has(path)) this.imgs.set(path, loadImage(fieldURL(this.id, path)));
    return this.imgs.get(path);
  }

  async loadBand() {
    const b = this.bandRec();
    const paths = [...b.epochs.map((e) => e.image), ...b.diffs.map((d) => d.image)];
    if (b.timecolour) paths.push(b.timecolour.rgb, b.timecolour.cb);
    this.showLoading(`Loading ${this.band} images…`);
    await Promise.allSettled(paths.map((p) => this.getImg(p)));
    this.loading.hidden = true;
    if (this.mode === "exposures" || this.mode === "lvf") await this.loadModeExtras();
    this.draw();
  }

  async loadModeExtras() {
    let paths = [];
    if (this.mode === "exposures") paths = this.bandExposures().map((e) => e.image);
    if (this.mode === "lvf" && this.bandRec().lvf_demo) {
      const d = this.bandRec().lvf_demo;
      paths = [...d.naive, ...d.matched].map((k) => this.m.exposures.find((e) => e.key === k)?.image).filter(Boolean);
    }
    if (!paths.length) return;
    this.showLoading(`Loading ${paths.length} exposures…`);
    let done = 0;
    await Promise.allSettled(paths.map((p) => this.getImg(p).finally(() => {
      done++;
      if (done % 5 === 0) this.showLoading(`Loading exposures… ${done}/${paths.length}`, done / paths.length);
    })));
    this.loading.hidden = true;
  }

  // ------------------------------------------------------------ frames
  // Returns { layers: [{img, alpha, clip}], label, epoch, exposure }
  async currentFrame() {
    const b = this.bandRec();
    const eps = b.epochs;
    const epLabel = (i) => this.m.epochs[i]?.label ?? `epoch ${i + 1}`;
    const get = (p) => this.imgs.get(p);
    switch (this.mode) {
      case "blink": {
        const e = eps[this.frame % eps.length];
        if (this.isTrack) return { layers: [{ img: await get(e.image) }], label: `Stacked on ${this.m.target} · ${e.n_stacked} frames · ${this.band}`, target: true };
        return { layers: [{ img: await get(e.image) }], label: `${epLabel(e.epoch)} · ${this.band}`, epoch: e.epoch };
      }
      case "slider": {
        const i0 = Math.floor(this.slider), i1 = Math.min(i0 + 1, eps.length - 1), t = this.slider - i0;
        return {
          layers: [{ img: await get(eps[i0].image) }, { img: await get(eps[i1].image), alpha: t }],
          label: t < 0.5 ? epLabel(eps[i0].epoch) : epLabel(eps[i1].epoch), epoch: t < 0.5 ? eps[i0].epoch : eps[i1].epoch,
        };
      }
      case "swipe": {
        const A = eps.find((e) => e.epoch === this.pairA) || eps[0];
        const B = eps.find((e) => e.epoch === this.pairB) || eps[eps.length - 1];
        return { layers: [{ img: await get(A.image) }, { img: await get(B.image), clip: this.split }], label: `◀ ${epLabel(A.epoch)} | ${epLabel(B.epoch)} ▶`, epoch: B.epoch, swipe: true };
      }
      case "diff": {
        const d = b.diffs.find((x) => x.a === this.pairA && x.b === this.pairB) || b.diffs[0];
        if (!d) return { layers: [], label: "Only one visit so far - no difference yet" };
        this.pairA = d.a; this.pairB = d.b;
        return { layers: [{ img: await get(d.image) }], label: `${epLabel(d.b)} − ${epLabel(d.a)}`, epoch: d.b, legend: "diff" };
      }
      case "timecolour": {
        if (!b.timecolour) return { layers: [], label: "Needs two or more visits" };
        const cb = cbMode();
        const n = eps.length;
        return { layers: [{ img: await get(cb ? b.timecolour.cb : b.timecolour.rgb) }], label: "Time-colour", legend: cb ? "tc-cb" : n >= 3 ? "tc-rgb3" : "tc-rgb2" };
      }
      case "exposures": {
        const ex = this.bandExposures();
        const e = ex[this.frame % ex.length];
        const img = await this.getImg(e.image);
        return { layers: [{ img }], label: `${e.date} UTC · λ ${e.wave_um.toFixed(3)} µm · ${this.frame % ex.length + 1}/${ex.length}`, epoch: e.epoch, exposure: e };
      }
      case "lvf": {
        const d = b.lvf_demo;
        if (!d) return { layers: [], label: "Not enough exposures for this demo" };
        const keys = d[this.lvfVariant];
        const e = this.m.exposures.find((x) => x.key === keys[this.frame % 2]);
        const other = this.m.exposures.find((x) => x.key === keys[(this.frame + 1) % 2]);
        const img = await this.getImg(e.image);
        const tag = this.lvfVariant === "naive" ? "NAIVE" : "MATCHED";
        return { layers: [{ img }], label: `${tag}: ${e.wave_um.toFixed(3)} µm vs ${other.wave_um.toFixed(3)} µm · ${this.m.epochs[e.epoch].label}`, epoch: e.epoch };
      }
    }
    return { layers: [], label: "" };
  }

  frameCount() {
    if (this.mode === "exposures") return this.bandExposures().length;
    if (this.mode === "lvf") return 2;
    return this.bandRec().epochs.length;
  }

  // ------------------------------------------------------------ drawing
  fit() {
    const r = this.viewer.getBoundingClientRect();
    const n = this.m ? this.m.grid.naxis[0] : 1;
    this.view = { scale: Math.min(r.width, r.height) / n * 0.98, cx: (n - 1) / 2, cy: (n - 1) / 2 };
    this.draw();
  }

  zoomBy(f, sx, sy) {
    const r = this.viewer.getBoundingClientRect();
    if (sx == null) { sx = r.width / 2; sy = r.height / 2; }
    const [px, py] = this.screenToPix(sx, sy);
    this.view.scale = Math.min(Math.max(this.view.scale * f, 0.3), 60);
    // keep the point under the cursor fixed
    this.view.cx = px - (sx - r.width / 2) / this.view.scale;
    this.view.cy = py - (sy - r.height / 2) / this.view.scale;
    this.draw();
  }

  screenToPix(sx, sy) {
    const r = this.viewer.getBoundingClientRect();
    return [(sx - r.width / 2) / this.view.scale + this.view.cx, (sy - r.height / 2) / this.view.scale + this.view.cy];
  }

  pixToScreen(px, py) {
    const r = this.viewer.getBoundingClientRect();
    return [(px - this.view.cx) * this.view.scale + r.width / 2, (py - this.view.cy) * this.view.scale + r.height / 2];
  }

  async draw() {
    if (!this.m) return;
    const token = (this._drawToken = (this._drawToken || 0) + 1);
    const fr = await this.currentFrame().catch(() => null);
    if (token !== this._drawToken || !fr) return;
    const r = this.viewer.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const c = this.canvas;
    if (c.width !== Math.round(r.width * dpr) || c.height !== Math.round(r.height * dpr)) {
      c.width = Math.round(r.width * dpr);
      c.height = Math.round(r.height * dpr);
    }
    const ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#000";
    ctx.fillRect(0, 0, r.width, r.height);
    const n = this.m.grid.naxis[0];
    const [x0, y0] = this.pixToScreen(-0.5, -0.5);
    const size = n * this.view.scale;
    ctx.imageSmoothingEnabled = this.view.scale < 3;
    for (const L of fr.layers) {
      if (!L.img) continue;
      ctx.save();
      if (L.clip != null) {
        const xs = r.width * L.clip;
        ctx.beginPath(); ctx.rect(xs, 0, r.width - xs, r.height); ctx.clip();
      }
      ctx.globalAlpha = L.alpha ?? 1;
      ctx.drawImage(L.img, x0, y0, size, size);
      ctx.restore();
    }
    if (fr.swipe) {
      const xs = r.width * this.split;
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(xs, 0); ctx.lineTo(xs, r.height); ctx.stroke();
      ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(xs, r.height / 2, 9, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = "#000"; ctx.font = "12px system-ui"; ctx.textAlign = "center"; ctx.fillText("⇔", xs, r.height / 2 + 4);
    }
    this.lastWCS = this.wcsFor(fr);
    this.drawOverlays(ctx, fr);
    this.label.textContent = fr.label;
    this.renderLegend(fr);
    this.updateFrameInfo(fr);
  }

  drawOverlays(ctx, fr) {
    const ring = (ra, dec, col, rad, label, dashed = false) => {
      const [px, py] = this.wcs.worldToPix(ra, dec);
      const [sx, sy] = this.pixToScreen(px, py);
      ctx.strokeStyle = col; ctx.lineWidth = 1.6;
      ctx.setLineDash(dashed ? [4, 3] : []);
      ctx.beginPath(); ctx.arc(sx, sy, rad, 0, Math.PI * 2); ctx.stroke();
      ctx.setLineDash([]);
      if (label) {
        ctx.font = "12px system-ui"; ctx.textAlign = "left";
        ctx.fillStyle = "rgba(0,0,0,.6)";
        const w = ctx.measureText(label).width;
        ctx.fillRect(sx + rad + 2, sy - 8, w + 6, 16);
        ctx.fillStyle = col; ctx.fillText(label, sx + rad + 5, sy + 4);
      }
      return [sx, sy];
    };
    const css = getComputedStyle(document.documentElement);
    const cUnknown = css.getPropertyValue("--unknown").trim();
    const cKnown = "#56b4e9";
    const cGaia = "#f0e442";
    const rad = Math.max(7, 2.2 * this.view.scale);

    if (this.isTrack) {
      const n = this.m.grid.naxis[0];
      const [sx, sy] = this.pixToScreen((n - 1) / 2, (n - 1) / 2);
      ctx.strokeStyle = cKnown; ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.arc(sx, sy, rad * 2.2, 0, Math.PI * 2); ctx.stroke();
      ctx.font = "12px system-ui"; ctx.fillStyle = cKnown; ctx.textAlign = "left";
      ctx.fillText(this.m.target, sx + rad * 2.2 + 4, sy - rad);
    }
    if (this.overlays.known && fr.exposure && this.known.small_bodies) {
      for (const o of this.known.small_bodies) {
        if (o.obs_id !== fr.exposure.obs_id) continue;
        ring(o.ra, o.dec, cKnown, rad * 1.3, `${o.name}${Number.isFinite(o.vmag) ? ` V${o.vmag.toFixed(1)}` : ""}`, !o.detected);
      }
    }
    if (this.overlays.gaia && this.known.gaia_movers && fr.epoch != null) {
      for (const s of this.known.gaia_movers) {
        const p = s.positions.find((q) => q.epoch === fr.epoch);
        if (!p) continue;
        const [px, py] = this.wcs.worldToPix(p.ra, p.dec);
        const [sx, sy] = this.pixToScreen(px, py);
        ctx.strokeStyle = cGaia; ctx.lineWidth = 1.4;
        ctx.beginPath(); ctx.moveTo(sx, sy - rad); ctx.lineTo(sx + rad, sy); ctx.lineTo(sx, sy + rad); ctx.lineTo(sx - rad, sy); ctx.closePath(); ctx.stroke();
      }
    }
    if (this.overlays.cands) {
      for (const c of this.cands) {
        const unknown = c.label?.status !== "known";
        const col = unknown ? cUnknown : cKnown;
        const sel = this.selected === c.id;
        if (!sel && c.score < 0.35) continue;
        const pts = c.positions.map((p) => this.pixToScreen(...this.wcs.worldToPix(p.ra, p.dec)));
        ctx.strokeStyle = col; ctx.lineWidth = sel ? 2.4 : 1.4;
        if (c.type === "brightness") {
          ctx.setLineDash([3, 3]);
          ctx.beginPath(); ctx.arc(pts[0][0], pts[0][1], rad * 1.4, 0, Math.PI * 2); ctx.stroke();
          ctx.setLineDash([]);
        } else {
          ctx.setLineDash([2, 4]);
          ctx.beginPath(); pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y))); ctx.stroke();
          ctx.setLineDash([]);
          pts.forEach(([x, y], i) => {
            const cur = fr.exposure ? c.positions[i].obs_id === fr.exposure.obs_id : c.positions[i].epoch === fr.epoch;
            ctx.beginPath(); ctx.arc(x, y, cur ? rad : rad * 0.55, 0, Math.PI * 2); ctx.stroke();
          });
          if (c.type === "slow" && pts.length === 2) arrowHead(ctx, pts[0], pts[1], 8);
        }
        if (sel || this.view.scale > 2) {
          const [x, y] = pts[pts.length - 1];
          ctx.font = "12px system-ui"; ctx.fillStyle = col; ctx.textAlign = "left";
          ctx.fillText(unknown ? `${c.id} UNKNOWN` : c.label.name, x + rad + 3, y - rad);
        }
      }
    }
    if (this.marker) {
      const [sx, sy] = this.pixToScreen(...this.wcs.worldToPix(this.marker.ra, this.marker.dec));
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.moveTo(sx - 12, sy); ctx.lineTo(sx - 5, sy); ctx.moveTo(sx + 5, sy); ctx.lineTo(sx + 12, sy);
      ctx.moveTo(sx, sy - 12); ctx.lineTo(sx, sy - 5); ctx.moveTo(sx, sy + 5); ctx.lineTo(sx, sy + 12); ctx.stroke();
    }
  }

  renderLegend(fr) {
    const L = this.legendEl;
    const sw = (col) => `<span class="sw" style="background:${col}"></span>`;
    const parts = [];
    if (fr.legend === "diff") parts.push(`${sw("#4089ff")}fainter now ${sw("#ff9a1a")}brighter now`);
    if (fr.legend === "tc-rgb3") {
      const e = this.m.epochs;
      parts.push(`${sw("#f00")}${e[0].label} ${sw("#0f0")}${e[1].label} ${sw("#00f")}${e[2].label} · white = unchanged`);
    }
    if (fr.legend === "tc-rgb2") parts.push(`${sw("#f00")}${this.m.epochs[0].label} ${sw("#0ff")}${this.m.epochs.at(-1).label} · white = unchanged`);
    if (fr.legend === "tc-cb") parts.push(`${sw("#0073ff")}${this.m.epochs[0].label} ${sw("#ff8c00")}${this.m.epochs.at(-1).label} · white = unchanged`);
    if (this.overlays.cands && this.cands.length) parts.push(`${sw("var(--unknown)")}unknown ${sw("#56b4e9")}known`);
    if (this.overlays.gaia && this.known.gaia_movers?.length) parts.push(`${sw("#f0e442")}Gaia fast star`);
    L.hidden = !parts.length;
    L.innerHTML = parts.join("<br>");
  }

  // ------------------------------------------------------------ playback
  play() {
    if (this.playing) return;
    this.playing = true;
    const step = () => {
      if (this.mode === "slider") {
        const n = this.bandRec().epochs.length - 1;
        this.slider = (this.slider + 0.04 * this.speed) % (n + 0.999);
        if (this.sliderInput) this.sliderInput.value = this.slider;
        this.draw();
        this.raf = requestAnimationFrame(step);
        return;
      }
      this.frame = (this.frame + 1) % this.frameCount();
      this.syncTimeline();
      this.draw();
      this.timer = setTimeout(step, 1000 / this.speed);
    };
    if (this.mode === "slider") this.raf = requestAnimationFrame(step); else this.timer = setTimeout(step, 1000 / this.speed);
    this.updatePlayBtn();
  }

  stop() {
    this.playing = false;
    clearTimeout(this.timer);
    cancelAnimationFrame(this.raf);
    this.updatePlayBtn();
  }

  toggle() { this.playing ? this.stop() : this.play(); }

  updatePlayBtn() {
    if (!this.playBtn) return;
    this.playBtn.textContent = this.playing ? "❚❚ Pause" : "▶ Play";
    this.playBtn.setAttribute("aria-pressed", String(this.playing));
  }

  syncTimeline() {
    if (this.timeInput) this.timeInput.value = this.frame % this.frameCount();
  }

  // ------------------------------------------------------------ interaction
  key(e) {
    if (!this.m || e.target.matches("input[type=text], input[type=search], textarea, select")) return;
    const k = e.key;
    if (k === " ") { e.preventDefault(); this.toggle(); }
    else if (k === "ArrowRight" || k === "ArrowLeft") {
      e.preventDefault();
      this.stop();
      const d = k === "ArrowRight" ? 1 : -1;
      if (this.mode === "slider") {
        const n = this.bandRec().epochs.length - 1;
        this.slider = Math.min(Math.max(Math.round(this.slider) + d, 0), n);
        if (this.sliderInput) this.sliderInput.value = this.slider;
      } else this.frame = (this.frame + d + this.frameCount()) % this.frameCount();
      this.syncTimeline();
      this.draw();
    } else if (k >= "1" && k <= String(this.modes.length)) this.setMode(this.modes[+k - 1].id);
    else if (k === "+" || k === "=") this.zoomBy(1.5);
    else if (k === "-") this.zoomBy(1 / 1.5);
    else if (k === "0") this.fit();
  }

  bindPointer() {
    const c = this.canvas;
    const pts = new Map();
    let drag = null, pinch = null, moved = 0;
    c.addEventListener("pointerdown", (e) => {
      c.setPointerCapture(e.pointerId);
      pts.set(e.pointerId, [e.offsetX, e.offsetY]);
      moved = 0;
      if (pts.size === 2) {
        const [a, b] = [...pts.values()];
        pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), scale: this.view.scale };
        drag = null;
      } else {
        const swipeX = this.viewer.getBoundingClientRect().width * this.split;
        drag = { x: e.offsetX, y: e.offsetY, cx: this.view.cx, cy: this.view.cy, swipe: this.mode === "swipe" && Math.abs(e.offsetX - swipeX) < 24 };
      }
    });
    c.addEventListener("pointermove", (e) => {
      const [ra, dec] = this.m ? (this.lastWCS || this.wcs).pixToWorld(...this.screenToPix(e.offsetX, e.offsetY)) : [0, 0];
      if (this.m) this.readout.textContent = `${fmtRA(ra)} ${fmtDec(dec)}`;
      if (!pts.has(e.pointerId)) return;
      pts.set(e.pointerId, [e.offsetX, e.offsetY]);
      if (pinch && pts.size === 2) {
        const [a, b] = [...pts.values()];
        const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
        this.view.scale = Math.min(Math.max(pinch.scale * d / pinch.d, 0.3), 60);
        moved = 99;
        this.draw();
      } else if (drag) {
        const dx = e.offsetX - drag.x, dy = e.offsetY - drag.y;
        moved = Math.max(moved, Math.hypot(dx, dy));
        if (drag.swipe) {
          this.split = Math.min(Math.max(e.offsetX / this.viewer.getBoundingClientRect().width, 0), 1);
        } else {
          this.view.cx = drag.cx - dx / this.view.scale;
          this.view.cy = drag.cy - dy / this.view.scale;
        }
        this.draw();
      }
    });
    const up = (e) => {
      pts.delete(e.pointerId);
      if (pts.size < 2) pinch = null;
      if (drag && moved < 4 && !drag.swipe) this.clickAt(e.offsetX, e.offsetY);
      drag = null;
    };
    c.addEventListener("pointerup", up);
    c.addEventListener("pointercancel", up);
    c.addEventListener("wheel", (e) => {
      e.preventDefault();
      this.zoomBy(e.deltaY < 0 ? 1.2 : 1 / 1.2, e.offsetX, e.offsetY);
    }, { passive: false });
  }

  async clickAt(sx, sy) {
    const [px, py] = this.screenToPix(sx, sy);
    const n = this.m.grid.naxis[0];
    if (px < 0 || py < 0 || px >= n || py >= n) return;
    if (this.isTrack) { toast("Spectra aren't available in follow mode: the background moves between frames."); return; }
    // candidate under cursor?
    for (const c of this.cands) {
      for (const p of c.positions) {
        const [cx, cy] = this.wcs.worldToPix(p.ra, p.dec);
        if (Math.hypot(cx - px, cy - py) < 3) { this.selectCandidate(c.id, false); }
      }
    }
    let [ra, dec] = this.wcs.pixToWorld(px, py);
    // snap to a nearby precomputed source
    let best = null, bd = 3;
    for (const s of this.spectra.sources || []) {
      const [x, y] = this.wcs.worldToPix(s.ra, s.dec);
      const d = Math.hypot(x - px, y - py);
      if (d < bd) { bd = d; best = s; }
    }
    if (best) { ra = best.ra; dec = best.dec; }
    this.marker = { ra, dec };
    this.draw();
    const title = `${fmtRA(ra)} ${fmtDec(dec)}`;
    if (best) { this.spec.set(best.samples, title); return; }
    this.spec.set([], "Measuring…");
    try {
      const r = await api.spectrum(this.id, ra, dec);
      this.spec.set(r.samples, title);
    } catch (e) {
      this.spec.set([], "");
      toast(e.message);
    }
  }

  // ------------------------------------------------------------ panel
  setMode(id) {
    if (this.mode === id) return;
    const wasPlaying = this.playing;
    this.stop();
    this.mode = id;
    this.frame = 0;
    this.slider = 0;
    this.renderPanel();
    this.loadModeExtras().then(() => {
      this.draw();
      if ((id === "lvf" || (id === "blink" && !this.isTrack) || ((wasPlaying || this.isTrack) && id === "exposures")) && !reducedMotion()) this.play();
    });
    this.updateURL();
  }

  async setBand(id) {
    this.band = id;
    this.frame = Math.min(this.frame, this.frameCount() - 1);
    this.renderPanel();
    await this.loadBand();
    this.updateURL();
  }

  updateURL() {
    const q = new URLSearchParams({
      id: this.id, ra: this.m.ra.toFixed(5), dec: this.m.dec.toFixed(5), size: this.m.size_arcmin,
      band: this.band, mode: this.mode, epochs: `${this.pairA},${this.pairB}`,
    });
    history.replaceState(null, "", `/field?${q}`);
  }

  selectCandidate(cid, zoom = true) {
    this.selected = cid;
    const c = this.cands.find((x) => x.id === cid);
    if (c && zoom) {
      const [px, py] = this.wcs.worldToPix(c.positions[0].ra, c.positions[0].dec);
      const r = this.viewer.getBoundingClientRect();
      this.view.scale = Math.max(this.view.scale, Math.min(r.width, r.height) / 50);
      this.view.cx = px; this.view.cy = py;
      if (c.type === "fast" && this.mode !== "exposures") this.setMode("exposures");
      if (c.type === "slow" && !["blink", "diff", "timecolour"].includes(this.mode)) this.setMode("blink");
    }
    this.renderCandidates();
    this.draw();
  }

  renderPanel() {
    const m = this.m;
    const P = this.panel;
    P.replaceChildren();
    if (!m) return;
    const modeInfo = this.modes.find((x) => x.id === this.mode);
    const dois = Object.entries(m.attribution.dois || {}).filter(([, d]) => d);

    P.append(
      h("div", {},
        h("h2", {}, m.name),
        m.caption ? h("p", { class: "small muted", style: "margin:.3em 0 0" }, m.caption) : null,
        h("p", { class: "small muted", style: "margin:.3em 0 0" },
          `${fmtRA(m.ra)} ${fmtDec(m.dec)} · ${m.size_arcmin}′ · ${m.epochs.length} visits · ${m.counts.exposures} exposures`)),
    );

    // modes
    const seg = h("div", { class: "seg", role: "group", "aria-label": "Comparison mode" },
      ...this.modes.map((x) => h("button", { "aria-pressed": String(x.id === this.mode), title: `${x.label} (key ${x.key})`, onclick: () => this.setMode(x.id) }, x.label)));
    P.append(h("div", { class: "controls" }, h("h3", {}, "Mode"), seg, h("div", { class: "explain" }, modeInfo.help)));

    // band
    const bands = h("div", { class: "seg bands", role: "group", "aria-label": "Wavelength band" },
      ...m.bands.map((b) => h("button", { "aria-pressed": String(b.id === this.band), title: `${b.range_um[0]}–${b.range_um[1]} µm`, onclick: () => this.setBand(b.id) }, b.id)));
    const br = this.bandRec();
    P.append(h("div", { class: "controls" }, h("h3", {}, "Wavelength band"), bands,
      h("div", { class: "small muted" }, `${br.range_um[0]}–${br.range_um[1]} µm infrared`,
        this.isTrack ? ` · single visit, frames at different λ${br.target_snr != null ? ` · target S/N in stack ≈ ${br.target_snr}` : ""}` : br.wavelength_matched ? ` · visits matched at ${br.matched_wave_um[0]}–${br.matched_wave_um[1]} µm` : " · ⚠ visits could not be wavelength-matched")));

    // time controls
    const t = h("div", { class: "controls" }, h("h3", {}, "Time"));
    this.playBtn = h("button", { class: "btn", onclick: () => this.toggle() });
    this.updatePlayBtn();
    const speed = h("input", { type: "range", min: "0.5", max: "6", step: "0.5", value: this.speed, "aria-label": "Playback speed",
      oninput: (e) => { this.speed = +e.target.value; store.set("speed", this.speed); } });
    if (this.mode === "slider") {
      const n = br.epochs.length - 1;
      this.sliderInput = h("input", { type: "range", min: "0", max: String(n), step: "0.01", value: this.slider, "aria-label": "Time",
        oninput: (e) => { this.stop(); this.slider = +e.target.value; this.draw(); } });
      t.append(h("div", { class: "timeline" }, this.sliderInput,
        h("div", { class: "ticks" }, ...br.epochs.map((e) => h("span", {}, m.epochs[e.epoch].label)))));
    } else if (this.mode === "swipe" || this.mode === "diff") {
      const opts = (sel) => m.epochs.map((e) => h("option", { value: e.index, selected: e.index === sel }, `${e.label} (${e.n_exposures} exp.)`));
      const a = h("select", { "aria-label": "Earlier visit", onchange: (e) => { this.pairA = +e.target.value; this.draw(); this.updateURL(); } }, opts(this.pairA));
      const b = h("select", { "aria-label": "Later visit", onchange: (e) => { this.pairB = +e.target.value; this.draw(); this.updateURL(); } }, opts(this.pairB));
      t.append(h("div", { class: "row" }, a, h("span", {}, "→"), b));
      if (this.mode === "diff") {
        const d = br.diffs.find((x) => x.a === this.pairA && x.b === this.pairB);
        if (d?.stats) t.append(h("div", { class: "small muted" }, `Residual scatter ${d.stats.robust_rms}σ · ${(d.stats.frac_abs_gt5 * 100).toFixed(2)}% of pixels beyond 5σ`));
        if (!d) t.append(h("div", { class: "small muted" }, "This pair has no difference image; available: " + br.diffs.map((x) => `${m.epochs[x.a].label}→${m.epochs[x.b].label}`).join(", ")));
      }
    } else if (this.mode === "lvf") {
      t.append(h("div", { class: "seg", role: "group", "aria-label": "Blink variant" },
        ...["naive", "matched"].map((v) => h("button", { "aria-pressed": String(this.lvfVariant === v), onclick: () => { this.lvfVariant = v; this.renderPanel(); this.loadModeExtras().then(() => this.draw()); } },
          v === "naive" ? "Naive (different λ)" : "Matched (same λ)"))), h("div", { class: "row" }, this.playBtn));
    }
    if (!["slider", "swipe", "diff", "timecolour", "lvf"].includes(this.mode)) {
      const n = this.frameCount();
      this.timeInput = h("input", { type: "range", min: "0", max: String(Math.max(n - 1, 0)), step: "1", value: this.frame % Math.max(n, 1), "aria-label": "Frame",
        oninput: (e) => { this.stop(); this.frame = +e.target.value; this.draw(); } });
      const ticks = this.mode === "blink" ? br.epochs.map((e) => h("span", {}, m.epochs[e.epoch].label)) : [h("span", {}, "earliest"), h("span", {}, "latest")];
      t.append(h("div", { class: "timeline" }, this.timeInput, h("div", { class: "ticks" }, ...ticks)));
    }
    if (["blink", "slider", "exposures"].includes(this.mode)) t.append(h("div", { class: "row" }, this.playBtn, h("label", { class: "small muted row" }, "speed", speed)));
    t.append(h("div", { class: "small muted" }, h("kbd", {}, "Space"), " play · ", h("kbd", {}, "←"), h("kbd", {}, "→"), " step · ", h("kbd", {}, "1"), "–", h("kbd", {}, "7"), " modes · scroll/pinch to zoom"));
    P.append(t);

    // overlays
    const tog = (k, label) => h("label", { class: "toggle" },
      h("input", { type: "checkbox", checked: this.overlays[k], onchange: (e) => { this.overlays[k] = e.target.checked; store.set("overlays", this.overlays); this.draw(); } }), label);
    P.append(h("div", { class: "controls" }, h("h3", {}, "Overlays"),
      tog("cands", "Moving-object candidates"), tog("known", "Known asteroids & comets (Exposures mode)"), tog("gaia", "Fast-moving stars (Gaia)")));

    // candidates
    this.candBox = h("div", { class: "controls" });
    P.append(this.candBox);
    this.renderCandidates();

    // frame info + spectrum
    this.infoBox = h("div", { class: "info" });
    P.append(h("div", { class: "controls" }, h("h3", {}, "What you're looking at"), this.infoBox));
    const specBox = h("div");
    P.append(h("div", { class: "controls" }, h("h3", {}, "Spectrum (click the image)"), specBox));
    const prev = this.spec?.samples;
    this.spec = new SpectrumPlot(specBox, { features: m.features, epochLabels: m.epochs.map((e) => e.label) });
    if (prev) this.spec.set(prev, this.spec.title);

    // share
    const gif = br.gif ? h("a", { class: "btn", href: fieldURL(this.id, br.gif), download: `spherex-${this.id}-${this.band}.gif` }, "⬇ GIF") : null;
    P.append(h("div", { class: "controls" }, h("h3", {}, "Share"),
      h("div", { class: "row" },
        h("button", { class: "btn", onclick: () => this.share() }, "🔗 Copy link"), gif,
        h("a", { class: "btn", href: fieldURL(this.id, "manifest.json"), target: "_blank", rel: "noopener" }, "{ } Data"))));

    P.append(h("p", { class: "small muted" },
      "SPHEREx data: NASA/JPL-Caltech via IRSA. ", ...dois.map(([c, d]) => h("span", {}, `${c.replace("spherex_", "").toUpperCase()} `, h("a", { href: `https://doi.org/${d}`, rel: "noopener" }, d), " ")),
      h("a", { href: "/about", "data-link": "" }, "Acknowledgement")));
  }

  renderCandidates() {
    const box = this.candBox;
    if (!box) return;
    const list = this.cands.filter((c) => c.score >= 0.35).slice(0, 25);
    const unknown = list.filter((c) => c.label?.status !== "known").length;
    box.replaceChildren(h("h3", {}, `Things that changed (${list.length}${unknown ? `, ${unknown} unknown` : ""})`));
    if (!list.length) {
      box.append(h("div", { class: "small muted" }, this.cands.length ? "Only low-confidence detections here." : "Nothing obvious moved here. Try Exposures mode and look for yourself!"));
      return;
    }
    const css = getComputedStyle(document.documentElement);
    const ul = h("div", { class: "cand-list" });
    for (const c of list) {
      const unknownC = c.label?.status !== "known";
      const what = c.type === "fast" ? `moving ${c.rate_arcsec_per_hour}″/h · ${c.n_detections} sightings`
        : c.type === "slow" ? `shifted ${c.rate_arcsec_per_year ?? "?"}″/yr` : `got ${c.direction}`;
      const row = h("button", { class: "cand", "aria-current": String(this.selected === c.id), onclick: () => this.selectCandidate(c.id) },
        h("span", { class: "dot", style: `background:${unknownC ? css.getPropertyValue("--unknown") : "#56b4e9"}` }),
        h("span", { style: "flex:1" }, h("b", {}, unknownC ? `${c.id} · unknown` : c.label.name), h("br"), h("span", { class: "muted" }, what)),
        h("span", { class: "pill" }, `${Math.round(c.score * 100)}%`));
      ul.append(row);
      if (this.selected === c.id && unknownC) {
        const vote = (ans) => api.vote(`${this.id}:${c.id}`, ans).then(() => toast("Thanks! Your vote helps rank candidates.")).catch((e) => toast(e.message));
        ul.append(h("div", { class: "row small" }, "Is it real?",
          h("button", { class: "btn", onclick: () => vote("moved") }, "Moved"),
          h("button", { class: "btn", onclick: () => vote("static") }, "Didn't move"),
          h("button", { class: "btn", onclick: () => vote("artifact") }, "Artifact")));
      }
    }
    box.append(ul);
  }

  updateFrameInfo(fr) {
    if (!this.infoBox) return;
    const m = this.m, br = this.bandRec();
    const rows = [];
    if (fr.exposure) {
      const e = fr.exposure;
      rows.push(["Exposure", e.obs_id], ["Time (UTC)", e.date], ["Wavelength", `${e.wave_um.toFixed(3)} µm (±${(e.bandwidth_um / 2).toFixed(3)})`], ["Release", e.collection.replace("spherex_", "").toUpperCase()]);
    } else if (fr.epoch != null) {
      const ep = m.epochs[fr.epoch];
      const st = br.epochs.find((x) => x.epoch === fr.epoch);
      rows.push(["Visit", `${ep.date_start.slice(0, 10)} → ${ep.date_end.slice(0, 10)}`], ["Stacked", `${st?.n_stacked ?? "?"} exposures (median)`],
        ["Matched λ", br.matched_wave_um ? `${br.matched_wave_um[0]}–${br.matched_wave_um[1]} µm` : "not matched"]);
    }
    rows.push(["Band", `${br.id} · ${br.range_um[0]}–${br.range_um[1]} µm`], ["Pixel", `${m.pixel_arcsec}″ (SPHEREx native 6.15″)`]);
    this.infoBox.replaceChildren(h("dl", {}, ...rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])));
  }

  async share() {
    this.updateURL();
    const url = location.href;
    try {
      if (navigator.share && matchMedia("(pointer: coarse)").matches) await navigator.share({ title: this.m.name, url });
      else { await navigator.clipboard.writeText(url); toast("Link copied"); }
    } catch {
      prompt("Copy this link", url);
    }
  }
}

function arrowHead(ctx, [x0, y0], [x1, y1], s) {
  const a = Math.atan2(y1 - y0, x1 - x0);
  ctx.beginPath();
  ctx.moveTo(x1, y1); ctx.lineTo(x1 - s * Math.cos(a - 0.5), y1 - s * Math.sin(a - 0.5));
  ctx.moveTo(x1, y1); ctx.lineTo(x1 - s * Math.cos(a + 0.5), y1 - s * Math.sin(a + 0.5));
  ctx.stroke();
}

function escapeHTML(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

export { EPOCH_COLOURS };
