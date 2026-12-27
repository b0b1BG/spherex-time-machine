# Data findings (Part 2 data spike)

Measured on 2026-10-07 on the Pleiades test field (RA 56.75, Dec +24.12, 10′), plus file-level checks.
Reproduce with `notebooks/01_spike.ipynb` or `python -m pipeline exposures --ra 56.75 --dec 24.12`.

## Access

| What | Finding |
|---|---|
| Discovery | IRSA TAP `spherex.obscore`, `CONTAINS(POINT(ra,dec), s_region)=1`. One row per (exposure, detector), with `energy_bandpassname` = `SPHEREx-D1..D6`. Times are `t_min/t_max` (MJD); `em_min/em_max` give the detector's whole range in metres, **not** the wavelength at your target. |
| Releases | `obs_collection` ∈ `spherex_qr2`, `spherex_qr3` (+ `_deep`, `_cal`). QR1 is retired. QR2 covers Aug 2025 – Feb 2026, QR3 starts Aug 2026. There are no duplicate `obs_id`s between them. |
| Files | `access_url` is a DataLink URL. The file itself is at `https://irsa.ipac.caltech.edu/ibe/data/spherex/<qr>/level2/<group>/<version>/<det>/level2_<obs_id>D<det>_spx_<version>.fits`, mirrored to `s3://nasa-irsa-spherex/<qr>/level2/...` (anonymous). One group can have **several processing-version folders**; we use the newest that contains the file. |
| Cutouts | The IBE cutout service returned **503** during our tests. Reading byte ranges from S3 with `astropy.io.fits` + `fsspec` `.section[...]` works reliably: about 1 s and ~3 MB per 10′ cutout, versus 72 MB for a full file. |
| Size | 306 exposures (×detector) cover the Pleiades centre across QR2+QR3. A 10′ field is ~1 GB of S3 range reads on first build and ~25 MB of compressed cutout cache. |

## File structure (Level 2, `l2b-v20` / `l2b-v27`)

`PRIMARY` · `IMAGE` (2040², float32, MJy/sr) · `FLAGS` (int32 bitmask) · `VARIANCE` (MJy²/sr²) ·
`ZODI` (zodiacal-light model, MJy/sr) · `PSF` (101×101×121 cube: 11×11 grid of 10× oversampled PSFs) ·
`WCS-WAVE` (binary table, 9×9 grid of (λ, Δλ) lookup values).

* Celestial WCS: `RA---TAN-SIP` in the IMAGE header (3rd-order SIP).
* Spectral WCS: alternate WCS `W` (`CTYPE1W='WAVE-TAB'`), a lookup into `WCS-WAVE`.
  `WCS(header, fobj=hdul, key='W')` works once the SIP keywords are stripped from the header copy.
  It returns (central λ, bandwidth) per pixel. λ varies mainly along detector **y**
  (D1: 1.126 µm at y=0 → 0.739 µm at y=2039).
* Header extras: spacecraft geocentric position/velocity (`X_SC`…), `PSF_FWHM` (5.25″ for D1), `XPOSURE` 113.6 s,
  `L2DQAFLG`.
* FLAGS bits (from `MP_*` keywords): 0 TRANSIENT, 1 OVERFLOW, 2 SUR_ERROR, 4 PHANTOM, 5 REFERENCE, 6 NONFUNC,
  7 DICHROIC, 9 MISSING_DATA, 10 HOT, 11 COLD, 12 FULLSAMPLE, 14 PHANMISS, 15 NONLINEAR, 17 PERSIST,
  19 OUTLIER, 21 SOURCE. We mask everything except 12, 19 and 21. 19 OUTLIER is left unmasked as a precaution
  because it might mark moving objects (not yet verified); 21 SOURCE only marks sources.

## Cadence

* Three visits ("epochs") so far: **Aug 2025, Feb 2026 (QR2), Aug 2026 (QR3)**, about 6 months apart.
* Within a visit the exposures of one spot come in bursts: several exposures **~2 minutes apart** (consecutive
  pointings that overlap), repeated hours to days later (largest gap inside a visit: ~57 h). 153 distinct
  exposure times over 3 visits.
* Per detector: 56 (D1, D2, D5), 54 (D4), 41 (D3, D6) exposures. D3/D6 have fewer usable wavelength bins in
  common across visits (4–5 exposures per visit stack instead of 18).

## Wavelength

* Spectral resolving power per exposure (λ/Δλ): ~39 (D1), ~34 (D4), ~130 (D6).
* Within a visit each exposure lands at a different λ, so a visit covers the full band.
* With 17 log-spaced fine bins per detector, every visit shares most bins (D1/D2/D4/D5: all 17).
* **LVF gotcha confirmed** (brightest 1 % of pixels, ratio later/earlier, 10th/50th/90th percentile):
  D4 naive pair 3.80 vs 2.46 µm → 0.95 / **1.76** / 2.87; D4 matched pair 2.660 vs 2.660 µm → 0.61 / **0.95** / 1.43.
  In D1 (1.11 vs 0.74 µm) the median barely moves (1.04) but the spread widens (0.55–2.39, matched 0.65–1.81).
  Single exposures scatter a lot pixel-to-pixel even when matched (undersampled PSF), which is why visit images
  are medians of many exposures. The "Why match λ?" mode shows the effect.

## Image quality

* Pixel scale 6.15″ (`s_pixel_scale`). PSF FWHM ~5″ at 1 µm, so the PSF is **undersampled**.
* The brightest stars saturate: cores are flagged OVERFLOW/NONLINEAR → NaN holes (filled white only for display).
* Exposure-to-exposure astrometric scatter after reprojection: median 0.16 grid px (0.5″), 90th percentile
  1.0 grid px (3″). Shifts > 0.6 grid px are corrected by cross-correlation (82 of 304 exposures).
* The pipeline VARIANCE underestimates the scatter of stacked, resampled difference maps by ~1–1.6×.
  Detection thresholds use the measured robust RMS of each difference map.
* Even a wavelength-matched pair of *single* exposures leaves +/- residuals at every star (undersampled,
  position-dependent PSF and sub-pixel offsets). Visit stacks (medians of ~18 exposures) cancel much better.
* Artifacts seen: saturated-star residuals in difference maps (PSF changes with position on the detector),
  isolated single-detector hits (cosmic rays / glitches → removed by requiring ≥ 2 detectors),
  2 exposures with > 90 % of pixels flagged in D4 (dropped).

## Known objects

* JPL SB Ident's precise "two-pass" mode takes 1–3 min per query. We use the fast first pass (~28 s,
  positions ~1′ off) as a screen with a 0.3° pad, then JPL Horizons (0.5 s per object) for exact positions at
  each exposure time. Horizons rejects parallel requests (HTTP 503), so they run one at a time.
* Pleiades, Aug 2025 – Aug 2026: 13 known asteroids V 18.0–20.5 inside the field at some exposure;
  2 detected at S/N 3–4 (at the per-exposure depth limit).
* Gaia DR3 (ESA TAP, via pyvo; astroquery's Gaia module failed with a logger error): 6 stars with
  > 50 mas/yr in the field.

## Consequences for the design

1. Fetch via S3 byte ranges, not the cutout service. Cache everything on disk.
2. Group by visit **and** fine wavelength bin; stack only shared bins.
3. One stretch per field+band; fill saturated cores for display only.
4. Fast movers must be confirmed in ≥ 2 detectors of the same exposure.
5. Slow movers / brightness changes must be seen in ≥ 2 bands and exceed 6× the measured RMS.
