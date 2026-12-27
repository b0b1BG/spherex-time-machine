# Architecture

```mermaid
flowchart LR
  subgraph Browser
    W[web/ ES modules<br/>canvas comparator · spectrum · game · Aladin Lite]
  end
  subgraph Server["server/ (Go, single binary)"]
    A[/api/* handlers/]
    S[static: /fields/*, web/]
    Q[(SQLite: jobs, fields,<br/>candidates, votes, sessions)]
    R[job runner<br/>N workers]
  end
  subgraph Pipeline["pipeline/ (Python)"]
    P[build-field] --> C[(data/cache: TAP, S3 listings,<br/>cutouts .npz, aligned cubes,<br/>SB Ident/Horizons/Gaia JSON)]
    P --> F[(data/fields/&lt;id&gt;/<br/>manifest.json, *.webp, *.gif, *.json)]
  end
  W -- fetch --> A
  W -- images --> S
  A --> Q
  R -- exec (arg list, no shell) --> P
  R --> Q
  S --> F
  P -- TAP --> IRSA[(IRSA TAP<br/>spherex.obscore)]
  P -- byte ranges --> S3[(AWS Open Data<br/>nasa-irsa-spherex)]
  P --> JPL[(JPL SB Ident + Horizons)]
  P --> GAIA[(ESA Gaia TAP)]
  A --> SES[(CDS Sesame / Horizons)]
```

## Pipeline stages (`pipeline/field.py:build_field`)

1. **query**: TAP for every exposure × detector containing the field centre (cached).
2. **fetch**: list S3 folders once per (release, group, detector); read cutouts with `.section` (4 threads).
   Drop exposures with < 60 % on the detector, > 40 % flagged, or a failed L2 QA flag.
3. **epochs and wavelengths**: cluster times (gaps > 30 d = new visit); per-exposure λ at the field centre from the
   `W` WCS; 17 fine bins per detector.
4. **known objects**: SB Ident first pass per day (padded box) → Horizons per object at every exposure time; Gaia DR3 PM > 50 mas/yr.
5. **per band**: clean (mask flags, subtract ZODI, remove sky offset) → reproject onto a north-up TAN grid
   (3.075″/px) → visit stacks = median of exposures in the **fine bins every visit shares** → cross-correlation
   astrometric check (shifts > 0.6 px corrected) → one asinh stretch from the deep stack → render visits, exposures,
   differences, time-colour, blink GIF, LVF demo pair → fast-mover detections (exposure − visit stack, SEP 4.5σ).
6. **colour composite**: D4/D2/D1 → `colour.webp`, `preview.png` (Open Graph).
7. **candidates**: merge simultaneous detections across detectors → drop repeats at the same spot → keep
   detections seen in ≥ 2 detectors → link straight-line tracks (≤ 1 day) → label with JPL objects.
   Slow movers/brightness changes from ± peaks in difference maps (≥ 6× measured RMS, ≥ 2 bands, ≥ 25 % of the local
   brightness) → label with propagated Gaia positions.
8. **spectra**: aperture photometry (3 px radius, 5–8 px annulus) on every aligned exposure at the 80 brightest
   sources + candidates; λ from each exposure's own spectral WCS at that position.
9. **manifest**: written to `data/fields/.<id>.building/`, then renamed into place in one step.

## Server

* `GET /api/field` computes the same field ID as Python (`internal/fieldid`, tested against Python output).
  If the manifest exists it's served; otherwise a job row is inserted (deduplicated per field).
* Workers claim jobs with an atomic `UPDATE … RETURNING` and run `python -m pipeline build-field … --json-progress`.
  Each stdout line is a progress update; stderr's last line becomes the error message.
* On success the candidates (+ known-answer check items) are imported into SQLite for voting.
* Static files: field products are cached for a day (manifests for 5 minutes); unknown routes fall back to `index.html`.

## Frontend

No build step. `app.js` (router, home, sky, about) · `field.js` (comparator) · `spectrum.js` (canvas plot) ·
`game.js` · `candidates.js` · `wcs.js` (TAN projection) · `tour.js`. State is in the URL
(`/field?id=&ra=&dec=&size=&band=&mode=&epochs=`), so every view can be shared as a link.
