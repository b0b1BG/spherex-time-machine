// Candidates page: unknown movers ranked by reliability-weighted votes.
import { api, fieldURL } from "./api.js";
import { TanWCS, fmtRA, fmtDec } from "./wcs.js";
import { h, loadImage } from "./util.js";

export async function renderCandidates(main) {
  const body = h("div", { class: "tbl-wrap" }, h("p", { class: "muted" }, "Loading…"));
  main.replaceChildren(h("div", { class: "wrap" },
    h("h1", {}, "Unknown candidates"),
    h("p", { class: "muted prose" }, "These detections didn't match any known asteroid, comet or fast-moving star when the field was processed. Most are image glitches. Your votes in ",
      h("a", { href: "/game", "data-link": "" }, "Did it move?"),
      " push the real ones to the top. If something here keeps getting votes, the next step is to check it against the Minor Planet Center before telling anyone."),
    body));
  let rows;
  try {
    rows = await api.top();
  } catch (e) {
    body.replaceChildren(h("p", { class: "err" }, e.message));
    return;
  }
  if (!rows.length) {
    body.replaceChildren(h("p", { class: "muted" }, "No unknown candidates yet. Build a field near the ecliptic to find some!"));
    return;
  }
  const tbody = h("tbody");
  body.replaceChildren(h("table", { class: "tbl" },
    h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", {}, "Candidate"), h("th", {}, "Type / motion"), h("th", {}, "Pipeline score"), h("th", {}, "Votes"), h("th", {}, "Agreement"), h("th", {}, "First spotter"))),
    tbody));
  const manifests = new Map();
  for (const r of rows) {
    const c = r.candidate || {};
    const p = c.positions?.[0] || {};
    const thumb = h("canvas", { class: "thumb", width: 72, height: 72, "aria-label": "Cutout" });
    const motion = c.type === "fast" ? `fast · ${c.rate_arcsec_per_hour}″/h · ${c.n_detections}×` : c.type === "slow" ? `slow · ${c.rate_arcsec_per_year}″/yr` : `brightness (${c.direction})`;
    const link = `/field?id=${r.field_id}&mode=${c.type === "fast" ? "exposures" : "blink"}`;
    const votes = r.votes || {};
    tbody.append(h("tr", {},
      h("td", {}, h("a", { href: link, "data-link": "" }, thumb)),
      h("td", {}, h("a", { href: link, "data-link": "" }, r.candidate_id.split(":")[1]), h("div", { class: "small muted" }, `${fmtRA(p.ra || 0)} ${fmtDec(p.dec || 0)}`)),
      h("td", {}, motion),
      h("td", {}, `${Math.round(r.score * 100)}%`),
      h("td", { class: "small" }, Object.entries(votes).map(([k, v]) => `${k} ${v}`).join(" · ") || "—"),
      h("td", {}, r.voters ? `${Math.round(r.agreement * 100)}% moved` : "—"),
      h("td", {}, r.first_spotter || "—")));
    // thumbnail from the deep stack
    (async () => {
      if (!manifests.has(r.field_id)) manifests.set(r.field_id, api.manifest(r.field_id));
      const m = await manifests.get(r.field_id);
      const b = m.bands.find((x) => x.id === "D2") || m.bands[0];
      const img = await loadImage(fieldURL(r.field_id, b.deep));
      const [x, y] = new TanWCS(m.grid).worldToPix(p.ra, p.dec);
      const ctx = thumb.getContext("2d");
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(img, x - 15, y - 15, 30, 30, 0, 0, 72, 72);
      ctx.strokeStyle = "#ff5ccd"; ctx.beginPath(); ctx.arc(36, 36, 9, 0, Math.PI * 2); ctx.stroke();
    })().catch(() => {});
  }
}
