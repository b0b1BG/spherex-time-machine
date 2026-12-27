# SPHEREx Sky Time Machine

**See how any patch of sky changed between NASA SPHEREx visits, and help find things that moved.**

SPHEREx maps the whole sky in 102 infrared colours (0.75–5 µm) every six months.
This tool takes every SPHEREx exposure of a spot, aligns them in time and by
wavelength, and lets anyone blink, swipe, subtract and colour-code the visits to
spot asteroids, comets, fast-moving stars and things nobody has catalogued yet.

> Data: NASA SPHEREx Quick Release 2 + 3 (IRSA) · DOIs
> [10.26131/IRSA652](https://doi.org/10.26131/IRSA652) (QR2),
> [10.26131/IRSA662](https://doi.org/10.26131/IRSA662) (QR3).
> Not an official NASA product. See [Acknowledgement](#acknowledgement).

## What's inside

| | |
|---|---|
| **Blink · Slider · Swipe** | flip between visits ~6 months apart, with one shared stretch so nothing flickers unless it changed |
| **Difference** | significance map (later − earlier) / σ, colour-blind-safe blue/orange |
| **Time-colour** | each visit gets a colour; static sky adds up to white, movers show up in colour |
| **Exposures** | every 2-minute exposure in time order; known asteroids circled (JPL SB Ident + Horizons) |
| **Why match λ?** | educational toggle: a naive blink across different wavelengths vs a wavelength-matched blink |
| **Follow** | comets/asteroids: frames re-centred on the JPL Horizons ephemeris, plus a stack aligned on the target (`python -m pipeline build-track`) |
| **Spectrum** | click a star: its 0.75–5 µm spectrum from ~100 exposures, per visit, with ice/PAH/methane markers, and a "♪ Listen" sonification |
| **Candidates + “Did it move?”** | unknown movers ranked by citizen votes, weighted by each player's accuracy on known-answer check images |

## Quick start (local, < 10 minutes)

Requirements: Python 3.11+, Go 1.23+, Node (only for `make lint`). Internet access to IRSA, AWS S3 (anonymous) and JPL.

```bash
make setup        # .venv + Python deps + Go deps
make demo-data    # precompute the fields in fields.json (a few minutes each, cached)
make server       # http://127.0.0.1:8090 (API + web app)
```

Build any other field:

```bash
make pipeline RA=83.822 DEC=-5.391 SIZE=12
# or just search for it in the web app: the server queues the build and shows progress
```

Follow a comet or asteroid, or build this week's newest fields:

```bash
.venv/bin/python -m pipeline build-track --target "433 Eros" --start 2026-02-20 --stop 2026-02-23
.venv/bin/python -m pipeline weekly --n 3
.venv/bin/python tools/find_mover.py "433 Eros" 2025-08-01 2026-08-31   # when did SPHEREx image it?
```

Tests and lint: `make test` · `make lint`. Slides: `/slides.html`. Plan coverage: [docs/plan_status.md](docs/plan_status.md).

## How it works

```
             IRSA TAP (spherex.obscore)           AWS Open Data s3://nasa-irsa-spherex (anonymous)
                       │ which exposures cover (ra,dec)?        │ byte-range reads of IMAGE/FLAGS/VARIANCE/ZODI/WCS-WAVE
                       ▼                                        ▼
 pipeline/ (Python) query → fetch → calib → wave → align → render/diff → detect → known → spectrum → manifest.json + .webp
                       │                                                     ▲ JPL SB Ident + Horizons, Gaia DR3
                       ▼
 data/fields/<id>/  ◄── server/ (Go): static files, /api/*, SQLite job queue + votes, runs the pipeline as a subprocess
                       ▲
 web/ (vanilla JS, no build step): canvas comparator, overlays, spectrum plot, game, Aladin Lite sky
```

Key design decisions (details in [docs/data.md](docs/data.md)):

* **Wavelength matching.** SPHEREx's Linear Variable Filters mean each pixel sees a different wavelength.
  Exposures are binned into 17 fine bins per detector (102 total), and the visit images only stack bins present in *every* visit.
* **One stretch per field + band**, computed from the deep stack and applied to every frame.
* **Multi-band confirmation.** All six detectors image the same sky at once, so a real mover is detected in ≥ 2 bands of
  the same exposure; cosmic rays and glitches hit one detector. That one rule removes most false fast-movers.
* **Cutouts, not files.** A 72 MB Level 2 file is read through S3 range requests: ~3 MB per 10′ cutout.

More: [docs/architecture.md](docs/architecture.md) · [docs/api.md](docs/api.md) · [docs/data_findings.md](docs/data_findings.md) · [notes.md](notes.md)

## Repository layout

```
pipeline/   Python package: python -m pipeline build-field|spectrum|demo|exposures
server/     Go API + static server (net/http, pure-Go SQLite)
web/        Frontend (ES modules, canvas)
notebooks/  Data spike notebook
tools/      find_mover.py: find when SPHEREx imaged an asteroid/comet
docs/       Architecture, API, data notes
deploy/     Dockerfile, Caddy/systemd examples
fields.json Featured/demo fields
```

## Limitations

Quick Release data (preliminary calibration, artifacts remain). Known-object positions are geocentric
(SPHEREx is ~700 km up: ≲1″ error for main-belt asteroids, more for close NEOs). Pixels are 6.2″, so proper
motions below ~3″/yr are invisible. “Unknown” means “not matched to a catalogue”, not “discovery”: check the
Minor Planet Center before claiming anything. Not peer-reviewed.

## Acknowledgement

This publication makes use of data products from the Spectro-Photometer for the History of the Universe,
Epoch of Reionization and Ices Explorer (SPHEREx), which is a joint project of the Jet Propulsion Laboratory
and the California Institute of Technology, and is funded by the National Aeronautics and Space Administration.

This research has made use of the NASA/IPAC Infrared Science Archive (IRSA), which is funded by the National
Aeronautics and Space Administration and operated by the California Institute of Technology.

Also uses JPL SSD APIs (SB Ident, Horizons), ESA Gaia DR3, CDS Sesame and Aladin Lite, Astropy, reproject, SEP.

## License

MIT (code). SPHEREx data: see IRSA terms and the acknowledgement above.
