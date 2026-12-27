# Plan status

Status of every part of the original step-by-step plan. ✅ done · 🟡 partial / simplified · ⛔ not done (reason given).

## Part 0: before code
* ✅ 0.1 Goal, deadline (48 h hackathon), roles (solo): `notes.md`, `README.md`
* ✅ 0.2 Source material summarised: `notes.md`; checked against real files: `docs/data_findings.md`
* ✅ 0.3 Short/long-timescale change and brightness changes are all handled (fast/slow/brightness candidates)
* ✅ 0.4 MIT license; no secrets in the repo; external services cached and rate-limited

## Part 1: environment
* ✅ 1.1 Repo layout: `pipeline/ server/ web/ notebooks/ docs/ tools/ deploy/`, `.gitignore`
* ✅ 1.2 Python 3.13 venv, Go 1.27 (user-space), Node 20, AWS CLI v2, SQLite, ImageMagick; `pipeline/requirements.txt` frozen
* ✅ 1.3 ruff, pytest, gofmt/vet/test, JS syntax check; `Makefile` (setup, notebook, pipeline, server, web, test, lint, demo-data)
* ⛔ Push to GitHub: needs your account (`git remote add origin … && git push`)

## Part 2: data spike
* ✅ 2.1 Test fields: `fields.json` (+ asteroid Eros, comet 3I/ATLAS, Barnard's/Kapteyn's stars, Pleiades, Orion, NGC 1333)
* ✅ 2.2 TAP discovery (`pipeline/query.py`)
* ✅ 2.3 File structure, celestial and spectral WCS, cutouts (S3 byte ranges; the IBE cutout service was down)
* ✅ 2.4 Wavelength-matched vs naive comparison: `notebooks/01_spike.ipynb`, `docs/img/lvf_matched_vs_naive.png`
* ✅ 2.5 `docs/data_findings.md`

## Part 3: pipeline
* ✅ 3.1 Modules: query, fetch, calib, wave, align, render, diff, detect, known, spectrum, field, cli (+ track, weekly, net)
* ✅ 3.2 Field definition, stable hash IDs, common TAN grid
* ✅ 3.3 Exposure selection, epochs, broad bands + 17 fine bins/detector, per-exposure frames + median stacks
* ✅ 3.4 Flag masking, ZODI subtraction, NaN-safe reprojection
* 🟡 3.5 Alignment: reprojection plus a cross-correlation shift check against the stack (not a Gaia cross-match)
* 🟡 3.6 One stretch per field+band ✅, photometric scaling ✅, PSF matching ⛔ (the PSF varies across the
  detector; stacks of many positions are used instead)
* ✅ 3.7 Difference / significance maps, blue/orange colour map
* ✅ 3.8 Time-colour composites (RGB + colour-blind blue/orange)
* ✅ 3.9 Motion candidates: fast (linked tracklets, ≥ 2 detectors), slow (dipoles), brightness changes; scores
* ✅ 3.10 Known objects: SB Ident (screen) + Horizons (exact), Gaia DR3; all cached
* ✅ 3.11 Spectra (precomputed for the 80 brightest sources + candidates; on-demand for any pixel) with feature markers
* ✅ 3.12 manifest.json, webp products, GIFs, candidates/known/spectra JSON, grid WCS
* 🟡 3.13 Unit tests ✅ (22), logging ✅, retries/backoff ✅, concurrency limits ✅; the "known asteroid detected" regression
  test ⛔: the demo ecliptic field (Pleiades) only has V > 18 asteroids, detected at S/N 3–4 (below the linking threshold)

## Part 4: backend (Go)
* ✅ 4.1–4.2 All endpoints (+ `/api/game/next`); see `docs/api.md`
* ✅ 4.3 SQLite job queue, dedupe, limits, progress from the worker's JSON lines
* ✅ 4.4 Tables + embedded migrations
* 🟡 4.5 Local-disk storage with cache headers; S3/R2 + LRU eviction ⛔ (`deploy/cron.example` prunes old cutouts)
* ✅ 4.6 Input validation, CORS allow-list, rate limits, anonymous session cookie, no shell
* ✅ 4.7 httptest handler + validation tests

## Part 5: frontend
* 🟡 5.1 Vanilla ES modules with no Vite (no build step needed); Aladin Lite v3.6.5
* ✅ 5.2 Home, Sky, Field view (7 modes), Candidates, "Did it move?", About
* 🟡 5.3 Preloading, shared zoom/pan, keyboard, pinch/drag, RA/Dec readout ✅; WebGL ⛔ (Canvas 2D is enough)
* ✅ 5.4 Overlays: known asteroids, Gaia stars, candidate trails, unknowns in pink + vote buttons
* ✅ 5.5 Spectrum panel (own canvas plot, no library), per-visit colours, feature tooltips
* 🟡 5.6 URL state ✅, copy link ✅, GIF download ✅, per-field Open Graph tags ✅; MP4 ⛔
* ✅ 5.7 Colour-blind toggle, reduced motion, keyboard, ARIA labels, light/dark (dark default)
* ✅ 5.8 First-visit tour; featured moving examples

## Part 6: unique features
* ✅ 6.1 Known-object overlay + UNKNOWN highlighting
* ✅ 6.2 Time-colour composite
* ✅ 6.3 Naive vs wavelength-matched toggle ("Why match λ?")
* ✅ 6.4 Click-for-spectrum
* ✅ 6.5 "Did it move?" with known-answer check images, reliability-weighted votes, first-spotter nickname
* ⛔ 6.6 Parallax wobble: not observable. Even Proxima's parallax (0.77″) is about 1/8 of a 6.15″ pixel.
* ✅ 6.7 Follow-the-object mode (`python -m pipeline build-track`): frames centred on the JPL Horizons ephemeris,
  plus a stack aligned on the target, with its S/N per band
* ✅ 6.8 "New this week": `python -m pipeline weekly` + cron example; `/api/featured` lists fields from the last 7 days
* 🟡 6.9 Sonification of spectra ✅; motion → tone ⛔
* 🟡 6.10 GIF export ✅; MP4 ⛔

## Part 7: demo data
* ✅ Seven featured fields with captions in `fields.json`; `make demo-data`; served offline from cache (`STM_BUILDS=0`)

## Part 8: testing & validation
* ✅ Static stars cancel in stacked differences (robust RMS ~0.7–1.6σ, see manifests)
* ✅ False-positive tuning on the Pleiades: 200 → 3 candidates after the multi-detector and multi-band rules
* 🟡 Known asteroid positions match Horizons by construction; independent validation needs a brighter ecliptic field
* 🟡 High-proper-motion stars: Barnard's and Kapteyn's stars saturate SPHEREx, so their motion is visible only as a
  blue/orange split in Difference mode (in the right direction) and is not measured or Gaia-labelled. The slow-mover
  candidates in those fields are false positives near other bright stars
* ⛔ CI ran locally only (workflow is in `.github/workflows/ci.yml`; it runs once pushed); cross-browser,
  load and usability tests need people and devices

## Parts 9–12
* ✅ 9 Dockerfile, systemd, Caddy (HTTPS), cron backups/cleanup, env config (`deploy/`, `.env.example`)
* ✅ 10 README, architecture (mermaid), data, API, CONTRIBUTING, LICENSE, limitations
* 🟡 11 Slides (`/slides.html`), video shot list and submission checklist (`docs/presentation.md`); recording the
  video and submitting are yours
* ⛔ 12 After-launch tasks (by definition)
