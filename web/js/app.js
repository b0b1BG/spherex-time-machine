// App shell: router, home, sky browser, about page, theme + colour-blind toggles.

import { api, fieldURL } from "./api.js";
import { renderField } from "./field.js";
import { renderGame } from "./game.js";
import { renderCandidates } from "./candidates.js";
import { parseCoords } from "./wcs.js";
import { $, $$, h, toast, store } from "./util.js";

const main = $("#main");
let cleanup = null;

// ------------------------------------------------------------------ theme
function applyPrefs() {
  const theme = store.get("theme", "dark");
  document.documentElement.dataset.theme = theme;
  const cb = store.get("cb", false);
  document.documentElement.dataset.cb = cb ? "1" : "0";
  $("#cb-toggle").setAttribute("aria-pressed", String(cb));
}
$("#theme-toggle").onclick = () => { store.set("theme", store.get("theme", "dark") === "dark" ? "light" : "dark"); applyPrefs(); route(); };
$("#cb-toggle").onclick = () => {
  store.set("cb", !store.get("cb", false));
  applyPrefs();
  toast(store.get("cb", false) ? "Colour-blind-safe palettes on (blue/orange time-colour)" : "Standard palettes");
  route();
};
applyPrefs();

// ------------------------------------------------------------------ router
export function navigate(url, replace = false) {
  if (replace) history.replaceState(null, "", url); else history.pushState(null, "", url);
  route();
}

document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-link]");
  if (!a || e.metaKey || e.ctrlKey || e.shiftKey || a.target === "_blank") return;
  e.preventDefault();
  navigate(a.getAttribute("href"));
});
window.addEventListener("popstate", route);

async function route() {
  if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
  const path = location.pathname;
  const params = new URLSearchParams(location.search);
  $$(".topbar nav a").forEach((a) => (a.getAttribute("href") === path ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  window.scrollTo(0, 0);
  if (path === "/field") cleanup = await renderField(main, params);
  else if (path === "/sky") cleanup = await renderSky(main);
  else if (path === "/game") cleanup = await renderGame(main);
  else if (path === "/candidates") cleanup = await renderCandidates(main);
  else if (path === "/about") renderAbout(main);
  else cleanup = await renderHome(main);
  if (path !== "/field") document.title = "SPHEREx Sky Time Machine";
  main.focus({ preventScroll: true });
}

// ------------------------------------------------------------------ search
async function goSearch(text, size = 10) {
  const t = text.trim();
  if (!t) return;
  const c = parseCoords(t);
  if (c) return navigate(`/field?ra=${c[0].toFixed(5)}&dec=${c[1].toFixed(5)}&size=${size}`);
  try {
    const r = await api.resolve(t);
    if (r.note) toast(r.note, 5000);
    navigate(`/field?ra=${r.ra.toFixed(5)}&dec=${r.dec.toFixed(5)}&size=${size}`);
  } catch (e) {
    toast(e.message, 4000);
  }
}

function searchBox() {
  const input = h("input", { type: "search", placeholder: "Try M45, Orion Nebula, Barnard's Star or 56.75 24.12", "aria-label": "Object name or coordinates" });
  const size = h("select", { "aria-label": "Field size" }, ...[5, 10, 15, 20].map((s) => h("option", { value: s, selected: s === 10 }, `${s}′`)));
  const form = h("form", { class: "search", role: "search", onsubmit: (e) => { e.preventDefault(); goSearch(input.value, +size.value); } },
    input, size, h("button", { class: "btn primary", type: "submit" }, "Go"));
  return form;
}

// ------------------------------------------------------------------ home
async function renderHome(main) {
  const heroImg = h("img", { alt: "Animated blink of a SPHEREx field", src: "/img/hero-placeholder.svg" });
  const heroTag = h("span", { class: "tag" }, "");
  const featuredGrid = h("div", { class: "grid" }, h("p", { class: "muted" }, "Loading featured fields…"));
  const recentBox = h("div");
  main.replaceChildren(
    h("section", { class: "hero" }, h("div", { class: "wrap" },
      h("div", {},
        h("h1", {}, "Watch the sky change."),
        h("p", { class: "lead" }, "NASA's SPHEREx telescope maps the whole sky in 102 infrared colours every six months. Pick any patch of sky, flip between visits, and spot what moved: asteroids, comets, nearby stars, and maybe something nobody has noticed yet."),
        searchBox(),
        h("p", { class: "small muted" }, "Or ", h("a", { href: "/sky", "data-link": "" }, "browse the sky"), " · ", h("a", { href: "/game", "data-link": "" }, "play “Did it move?”"))),
      h("a", { class: "hero-blink", href: "#", "data-link": "", "aria-label": "Open featured field" }, heroImg, heroTag))),
    h("section", { class: "wrap" },
    ),
    h("section", { class: "wrap" }, h("h2", {}, "Featured fields"), featuredGrid, recentBox),
  );
  try {
    const f = await api.featured();
    const cards = f.featured.map((x) => fieldCard(x.field_id, x.name, x.caption));
    featuredGrid.replaceChildren(...(cards.length ? cards : [h("p", { class: "muted" }, "No precomputed fields yet - run `make demo-data`.")]));
    const first = f.featured.find((x) => x.field_id);
    if (first) {
      const m = await api.manifest(first.field_id).catch(() => null);
      const b = m?.bands.find((x) => x.id === "D2") || m?.bands[0];
      if (b?.gif) {
        heroImg.src = fieldURL(first.field_id, b.gif);
        heroTag.textContent = `${first.name} · blinking ${m.epochs.length} visits`;
        heroImg.parentElement.setAttribute("href", `/field?id=${first.field_id}`);
      }
    }
    const featuredIds = new Set(f.featured.map((x) => x.field_id));
    const recent = (f.recent || []).filter((x) => !featuredIds.has(x.field_id));
    if (recent.length) recentBox.replaceChildren(h("h2", { style: "margin-top:28px" }, "New this week"), h("div", { class: "grid" }, ...recent.map((x) => fieldCard(x.field_id, x.name))));
  } catch (e) {
    featuredGrid.replaceChildren(h("p", { class: "err" }, "Couldn't reach the server: " + e.message));
  }
}

function fieldCard(id, name, caption) {
  return h("a", { class: "card field-card", href: `/field?id=${id}`, "data-link": "" },
    h("img", { src: fieldURL(id, "colour.webp"), alt: `False-colour SPHEREx image of ${name}`, loading: "lazy" }),
    h("div", { class: "body" }, h("b", {}, name), caption ? h("p", { class: "small muted", style: "margin:.3em 0 0" }, caption) : null));
}

// ------------------------------------------------------------------ sky
const ALADIN_SRC = "https://cdn.jsdelivr.net/npm/aladin-lite@3.6.5/dist/aladin.js";

async function renderSky(main) {
  const box = h("div", { id: "aladin" });
  const info = h("div", { class: "row small muted" }, "Click anywhere on the sky to pick a spot.");
  const openBtn = h("button", { class: "btn primary", disabled: true }, "Open this spot");
  let pick = null;
  openBtn.onclick = () => pick && navigate(`/field?ra=${pick[0].toFixed(5)}&dec=${pick[1].toFixed(5)}&size=10`);
  main.replaceChildren(h("div", { class: "wrap" },
    h("div", { class: "row", style: "justify-content:space-between" }, h("h1", { style: "margin:0" }, "Sky"), searchBox()),
    h("p", { class: "muted small" }, "The background is the 2MASS near-infrared survey. Yellow markers are featured fields. Zoom in, click a spot, then open it to build its SPHEREx time sequence."),
    box, h("div", { class: "row", style: "margin-top:10px;justify-content:space-between" }, info, openBtn)));
  try {
    window.A = (await import(ALADIN_SRC)).default
    await window.A.init;
    const aladin = window.A.aladin(box, { survey: "https://irsa.ipac.caltech.edu/data/hips/CDS/2MASS/Color", fov: 60, target: "56.75 24.12", cooFrame: "ICRS", showReticle: true, showFullscreenControl: true });
    const f = await api.featured().catch(() => ({ featured: [] }));
    const cat = window.A.catalog({ name: "Featured", sourceSize: 14, color: "#f0e442" });
    aladin.addCatalog(cat);
    cat.addSources(f.featured.filter((x) => x.field_id).map((x) => window.A.marker(x.ra, x.dec, { popupTitle: x.name, popupDesc: `<a href="/field?id=${x.field_id}">Open field</a>` })));
    aladin.on("click", (o) => {
      if (!o || o.ra == null) return;
      pick = [o.ra, o.dec];
      info.textContent = `Selected RA ${o.ra.toFixed(4)}°, Dec ${o.dec.toFixed(4)}°`;
      openBtn.disabled = false;
    });
  } catch {
    box.replaceChildren(h("div", { class: "wrap muted" }, "The interactive sky map (Aladin Lite) couldn't load. Use the search box instead."));
  }
}

function loadScript(src) {
  return new Promise((res, rej) => {
    if ([...document.scripts].some((s) => s.src === src)) return res();
    const s = document.createElement("script");
    s.src = src; s.onload = res; s.onerror = rej;
    document.head.append(s);
  });
}

// ------------------------------------------------------------------ about
function renderAbout(main) {
  main.replaceChildren(h("div", { class: "wrap prose" },
    h("h1", {}, "About the Sky Time Machine"),
    h("p", {}, "SPHEREx (the Spectro-Photometer for the History of the Universe, Epoch of Reionization and Ices Explorer) is a NASA space telescope launched in March 2025. Every six months it photographs the entire sky in 102 infrared colours, from 0.75 to 5 microns. This tool takes those images and lines them up in time, so anyone can see what changed."),
    h("h2", {}, "How the tool works"),
    h("ol", {},
      h("li", {}, "We ask NASA's Infrared Science Archive (IRSA) for every SPHEREx exposure that covers your spot (Quick Release 2 and 3 Level 2 images)."),
      h("li", {}, "For each one we read a small cutout straight from NASA's public AWS archive, mask flagged pixels (cosmic rays, hot pixels, saturation), and subtract the zodiacal-light model."),
      h("li", {}, "Exposures are grouped into visits (~6 months apart) and into fine wavelength bins. Each visit's picture is the median of the exposures in the wavelength bins that every visit has, so all visits are compared at the same colours."),
      h("li", {}, "All visits share one brightness stretch, so nothing flickers unless it really changed."),
      h("li", {}, "We look for detections that move in a straight line between exposures (asteroids, comets), and for stars that shifted or changed brightness between visits. Each detection is checked against JPL's small-body database (SB Ident + Horizons) and the Gaia catalogue of star motions.")),
    h("h2", {}, "Data & services"),
    h("ul", {},
      h("li", {}, "JPL Solar System Dynamics: SB Ident and Horizons APIs (known asteroids and comets)."),
      h("li", {}, "ESA Gaia DR3: stellar proper motions. This work has made use of data from the European Space Agency (ESA) mission Gaia, processed by the Gaia Data Processing and Analysis Consortium (DPAC)."),
      h("li", {}, "CDS Sesame name resolver and Aladin Lite (CDS, Strasbourg)."),
      h("li", {}, "Software: Astropy, reproject, SEP, photutils, NumPy, SciPy, Go."))));
}

route();
