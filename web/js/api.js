// Thin API client. All endpoints are same-origin (served by the Go server).

async function req(path, opts = {}) {
  const r = await fetch(path, { credentials: "same-origin", ...opts });
  let body = null;
  try { body = await r.json(); } catch { /* non-JSON */ }
  if (!r.ok && r.status !== 202) {
    const err = new Error((body && body.error) || `Request failed (${r.status})`);
    err.status = r.status;
    throw err;
  }
  return { status: r.status, body };
}

export const api = {
  resolve: (name) => req(`/api/resolve?name=${encodeURIComponent(name)}`).then((r) => r.body),
  field: (ra, dec, size) => req(`/api/field?ra=${ra.toFixed(5)}&dec=${dec.toFixed(5)}&size=${size}`),
  job: (id) => req(`/api/jobs/${encodeURIComponent(id)}`).then((r) => r.body),
  manifest: (id) => req(`/fields/${id}/manifest.json`).then((r) => r.body),
  fieldJSON: (id, file) => req(`/fields/${id}/${file}`).then((r) => r.body),
  candidates: (id) => req(`/api/field/${id}/candidates`).then((r) => r.body),
  spectrum: (id, ra, dec) => req(`/api/spectrum?field=${id}&ra=${ra.toFixed(5)}&dec=${dec.toFixed(5)}`).then((r) => r.body),
  featured: () => req("/api/featured").then((r) => r.body),
  vote: (candidate_id, answer, nickname = "") =>
    req("/api/vote", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ candidate_id, answer, nickname }) }).then((r) => r.body),
  top: () => req("/api/candidates/top").then((r) => r.body),
  gameNext: () => req("/api/game/next").then((r) => r.body),
};

export const fieldURL = (id, path) => `/fields/${id}/${path}`;
