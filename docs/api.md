# API reference

All endpoints are served by `server/` (Go). JSON in and out. Errors look like `{"error": "message"}`.
Rate limits are per client IP (token bucket); exceeding one returns `429`.

| Method | Path | Description |
|---|---|---|
| GET | `/api/health` | `{status, queue, builds_enabled, time}`; use for uptime checks |
| GET | `/api/resolve?name=` | Name → coordinates. CDS Sesame first, then JPL Horizons (moving objects, position *now*). `404` if unknown. 30/min. |
| GET | `/api/field?ra=&dec=&size=` | `200 {status:"ready", field_id, manifest}` if built; otherwise queues a build: `202 {status:"queued", field_id, job}`. The same field requested twice reuses one job. `503` when builds are disabled or the queue is full. New builds 2/min (burst 5). |
| GET | `/api/jobs/{id}` | Build status `{status: queued|running|done|failed, progress, total, message, error}` |
| GET | `/fields/{field_id}/manifest.json` | Field manifest (see below). Images and JSON products sit next to it. |
| GET | `/api/field/{id}/candidates` | `candidates.json` merged with vote tallies (`votes`, `agreement`) |
| GET | `/api/spectrum?field=&ra=&dec=` | On-demand spectrum at any position inside a built field (runs the pipeline; cached). 20/min. |
| GET | `/api/featured` | `{featured: [...fields.json entries + field_id], recent: [fields built in the last 7 days]}` |
| POST | `/api/vote` | `{candidate_id: "<field_id>:<cid>", answer: moved|static|artifact|unsure, nickname?}`. Anonymous cookie session. Answers to check images return `{test:true, correct_answer}`. 60/min. |
| GET | `/api/candidates/top?limit=` | Unknown candidates ranked by reliability-weighted agreement |
| GET | `/api/game/next` | Random item for "Did it move?" (~25 % known-answer check images; the label is never sent) |

Validation: RA ∈ [0, 360), Dec ∈ [−90, 90], size ∈ [2, 30] arcmin, names ≤ 80 chars, nicknames ≤ 24 chars
(`[\p{L}\p{N} _.-]`). Field IDs must match `^f[0-9a-f]{12}$` before any file access.

## Manifest (abridged)

```jsonc
{
  "id": "f25be71d25b07", "name": "The Pleiades", "ra": 56.75, "dec": 24.12, "size_arcmin": 10,
  "grid": {"ctype": ["RA---TAN","DEC--TAN"], "crval": [..], "crpix": [..], "cd": [[..],[..]], "naxis": [195,195], "flip_y": true},
  "epochs": [{"index": 0, "label": "Aug 2025", "date_start": "...", "n_exposures": 111, "collections": ["spherex_qr2"]}, ...],
  "bands": [{
    "id": "D2", "range_um": [1.1, 1.64], "stretch": {"kind": "asinh", "vmin": .., "vmax": .., "soft": ..},
    "wavelength_matched": true, "matched_fine_bins": [0..16], "matched_wave_um": [1.1, 1.64],
    "epochs": [{"epoch": 0, "image": "D2/epoch0.webp", "n_stacked": 18}, ...],
    "deep": "D2/deep.webp",
    "diffs": [{"a": 0, "b": 2, "image": "D2/diff_0_2.webp", "flux_scale": 0.95, "stats": {"robust_rms": 0.9, ...}}],
    "timecolour": {"rgb": "D2/timecolour_rgb.webp", "cb": "D2/timecolour_cb.webp"},
    "gif": "D2/blink.gif",
    "lvf_demo": {"naive": [key, key], "matched": [key, key]}
  }],
  "exposures": [{"key": "2025W34_1B_0278_1/D2", "obs_id": "...", "band": "D2", "mjd": .., "date": "..", "epoch": 0,
                 "wave_um": 1.37, "bandwidth_um": 0.035, "fine_bin": 7, "image": "D2/exp/<obs_id>.webp",
                 "shift_px": [dx, dy], "used_in_stack": true}],
  "dropped": [{"key": "...", "reason": "91% of pixels flagged"}],
  "colour": {"image": "colour.webp", "rgb_bands": ["D4","D2","D1"]},
  "products": {"candidates": "candidates.json", "known": "known_objects.json", "spectra": "spectra.json", "preview": "preview.png"},
  "features": [{"um": 3.0, "label": "H2O ice", "help": "..."}],
  "attribution": {"acknowledgement": "...", "dois": {"spherex_qr2": "10.26131/IRSA652", "spherex_qr3": "10.26131/IRSA662"}}
}
```

Images are drawn north-up (FITS rows flipped). The `grid` WCS converts image pixels ↔ RA/Dec (`web/js/wcs.js`).
