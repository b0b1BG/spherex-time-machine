// "Did it move?" - citizen-science blink game.
// Items are candidate cutouts, mixed with known-answer test items (known asteroids =
// moved, catalogue stars = static). Test answers grade the player; the server weights
// votes by that reliability.

import { api, fieldURL } from "./api.js";
import { TanWCS } from "./wcs.js";
import { h, toast, store, loadImage, reducedMotion } from "./util.js";

const CROP = 44; // image pixels (3.075" each) ~ 2.3 arcmin

export async function renderGame(main) {
  const stage = h("canvas", { width: 352, height: 352, role: "img", "aria-label": "Blinking cutout" });
  const badge = h("div", { class: "badge" });
  const fb = h("div", { class: "feedback", "aria-live": "polite" });
  const score = h("div", { class: "small muted" });
  const nick = h("input", { type: "text", maxlength: "24", placeholder: "Nickname for 'first spotter' credit (optional)", value: store.get("nick", ""), style: "padding:8px;border-radius:8px;border:1px solid var(--line);background:var(--bg2);width:100%;max-width:380px" });
  nick.addEventListener("change", () => store.set("nick", nick.value.trim()));
  const answers = h("div", { class: "answers" });
  main.replaceChildren(h("div", { class: "game" },
    h("h1", {}, "Did it move?"),
    h("p", { class: "muted" }, "Watch the blink. Is there a dot that jumps between frames? Some of these are real asteroids, some are glitches, and some have never been checked by anyone."),
    h("div", { class: "stage" }, stage, badge),
    answers, fb, score, h("p", {}, nick),
    h("p", { class: "small muted" }, "Keys: ", h("kbd", {}, "M"), " moved · ", h("kbd", {}, "S"), " didn't move · ", h("kbd", {}, "A"), " artifact · ", h("kbd", {}, "U"), " not sure")));

  const stats = store.get("gameStats", { n: 0, tests: 0, right: 0 });
  const showScore = () => (score.textContent = `${stats.n} answered${stats.tests ? ` · ${stats.right}/${stats.tests} check images right` : ""}`);
  showScore();

  let timer = null, current = null, busy = false;
  const ctx = stage.getContext("2d");
  ctx.imageSmoothingEnabled = false;

  const opts = [["moved", "Moved", "M"], ["static", "Didn't move", "S"], ["artifact", "Artifact", "A"], ["unsure", "Not sure", "U"]];
  answers.replaceChildren(...opts.map(([v, label, k]) => h("button", { class: "btn", onclick: () => answer(v) }, h("b", {}, label), h("span", { class: "small muted" }, k))));
  const onKey = (e) => {
    if (e.target === nick) return;
    const o = opts.find((x) => x[2].toLowerCase() === e.key.toLowerCase());
    if (o) answer(o[0]);
  };
  document.addEventListener("keydown", onKey);

  async function answer(v) {
    if (!current || busy) return;
    busy = true;
    try {
      const r = await api.vote(current.candidate_id, v, nick.value.trim());
      stats.n++;
      if (r.test) {
        stats.tests++;
        const ok = r.correct_answer === v;
        if (ok) stats.right++;
        fb.textContent = ok ? "✓ Correct! That was a check image." : `That was a check image: the right answer was "${r.correct_answer === "moved" ? "moved" : "didn't move"}".`;
        fb.style.color = ok ? "var(--ok)" : "var(--warn)";
      } else {
        fb.textContent = "Thanks! Recorded.";
        fb.style.color = "";
      }
      store.set("gameStats", stats);
      showScore();
      setTimeout(next, 900);
    } catch (e) {
      toast(e.message);
      busy = false;
    }
  }

  async function next() {
    clearInterval(timer);
    busy = true;
    fb.textContent = "";
    badge.textContent = "Loading…";
    try {
      current = await api.gameNext();
      const frames = await framesFor(current);
      if (frames.length < 2) throw new Error("not enough frames");
      let i = 0;
      const draw = () => {
        const f = frames[i % frames.length];
        ctx.imageSmoothingEnabled = false;
        ctx.fillStyle = "#000"; ctx.fillRect(0, 0, 352, 352);
        ctx.drawImage(f.img, f.sx, f.sy, CROP, CROP, 0, 0, 352, 352);
        badge.textContent = `${f.label} (${(i % frames.length) + 1}/${frames.length})`;
        i++;
      };
      draw();
      timer = setInterval(draw, reducedMotion() ? 1600 : 700);
      busy = false;
    } catch (e) {
      badge.textContent = "";
      fb.textContent = e.status === 404 ? e.message : "Couldn't load an item. " + (e.message || "");
      busy = e.status === 404;
      if (e.status !== 404) setTimeout(next, 1500);
    }
  }

  next();
  return () => { clearInterval(timer); document.removeEventListener("keydown", onKey); };
}

const manifests = new Map();
async function framesFor(item) {
  const fid = item.field_id;
  if (!manifests.has(fid)) manifests.set(fid, api.manifest(fid));
  const m = await manifests.get(fid);
  const wcs = new TanWCS(m.grid);
  const it = item.item;
  const p0 = it.positions[0];
  const [cx, cy] = wcs.worldToPix(p0.ra, p0.dec);
  const sx = Math.round(Math.min(Math.max(cx - CROP / 2, 0), m.grid.naxis[0] - CROP));
  const sy = Math.round(Math.min(Math.max(cy - CROP / 2, 0), m.grid.naxis[1] - CROP));
  const band = m.bands.find((b) => b.id === "D2") || m.bands[0];
  let list;
  if (it.type === "fast") {
    // the exposures with sightings, plus the closest-in-time exposure before and after
    const ex = m.exposures.filter((e) => e.band === band.id).sort((a, b) => a.mjd - b.mjd);
    const ids = new Set(it.positions.map((p) => p.obs_id));
    let idx = ex.map((e, k) => (ids.has(e.obs_id) ? k : -1)).filter((k) => k >= 0);
    if (!idx.length) idx = [0];
    const pick = new Set(idx);
    pick.add(Math.max(idx[0] - 1, 0));
    pick.add(Math.min(idx[idx.length - 1] + 1, ex.length - 1));
    list = [...pick].sort((a, b) => a - b).slice(0, 5).map((k) => ({ path: ex[k].image, label: ex[k].date.slice(0, 16) }));
  } else {
    list = band.epochs.map((e) => ({ path: e.image, label: m.epochs[e.epoch].label }));
  }
  const imgs = await Promise.all(list.map((f) => loadImage(fieldURL(fid, f.path))));
  return imgs.map((img, k) => ({ img, sx, sy, label: list[k].label }));
}
