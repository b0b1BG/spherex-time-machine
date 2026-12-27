// 30-second first-visit tour of the field view.
import { h, store } from "./util.js";

const STEPS = [
  { t: "This is a patch of infrared sky", b: "NASA's SPHEREx telescope photographs the whole sky every six months. You're looking at a small piece of it, a few times the size of the full Moon." },
  { t: "Blinking shows what changed", b: "Blink mode flips between visits. Almost everything stays put. A dot that jumps, appears or vanishes changed: an asteroid, a comet or a nearby star." },
  { t: "Each visit is matched by wavelength", b: "SPHEREx sees a different infrared colour at each point on its detector. Every comparison here uses the same wavelength, so stars don't flicker for no reason. The 'Why match λ?' mode shows what goes wrong otherwise." },
  { t: "Find, click, share", b: "Pink markers are things nobody has identified yet, and blue ones are known. Click any star to see its spectrum. Use 'Did it move?' to help rank the unknowns." },
];

export function maybeTour(force = false) {
  if (!force && store.get("toured", false)) return;
  let i = 0;
  const title = h("h2", { id: "tour-title" });
  const body = h("p");
  const dots = h("div", { class: "dots" });
  const next = h("button", { class: "btn primary" });
  const skip = h("button", { class: "btn" }, "Skip");
  const card = h("div", { class: "card", role: "dialog", "aria-modal": "true", "aria-labelledby": "tour-title" }, title, body, dots, h("div", { class: "row", style: "justify-content:flex-end" }, skip, next));
  const ov = h("div", { class: "tour" }, card);
  const close = () => { ov.remove(); store.set("toured", true); document.removeEventListener("keydown", esc); };
  const esc = (e) => { if (e.key === "Escape") close(); };
  const show = () => {
    title.textContent = STEPS[i].t;
    body.textContent = STEPS[i].b;
    dots.replaceChildren(...STEPS.map((_, k) => h("span", { class: k === i ? "on" : "" })));
    next.textContent = i === STEPS.length - 1 ? "Start exploring" : "Next";
  };
  next.onclick = () => (i === STEPS.length - 1 ? close() : (i++, show()));
  skip.onclick = close;
  document.addEventListener("keydown", esc);
  show();
  document.body.append(ov);
  next.focus();
}
