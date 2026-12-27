# Notes: SPHEREx source material (Part 0.2)

Goal: *See how any patch of sky changed between SPHEREx visits, and help find things that moved.*
Deadline: hackathon (48 h). Scope: MVP (Part 13) first, then unique features. Team: solo + Claude.

## Sources read
* IRSA SPHEREx mission page: https://irsa.ipac.caltech.edu/Missions/spherex.html
* Quick Release overview: https://irsa.ipac.caltech.edu/data/SPHEREx/docs/overview_qr.html
  QR1 DOI 10.26131/IRSA629 (retired Feb 2026) · **QR2 DOI 10.26131/IRSA652** (Oct 2025–) · **QR3 DOI 10.26131/IRSA662** (Sep 2026–)
* SPHEREx Explanatory Supplement (Level 2 products, LVF, spectral WCS, flags, survey strategy)
* IRSA tutorials: "Introduction to SPHEREx Spectral Images", "SPHEREx Spectral Image Cutouts", "SPHEREx PSF in Spectral Image Cutouts"
* AWS Open Data: `s3://nasa-irsa-spherex/` (prefixes `qr2/`, `qr3/`), anonymous: `aws s3 ls --no-sign-request s3://nasa-irsa-spherex/qr2/`

## File format (verified on real files; see docs/data_findings.md)
Extensions: IMAGE, FLAGS, VARIANCE, ZODI, PSF, WCS-WAVE. Units MJy/sr. Celestial WCS TAN-SIP.

## Wavelength per pixel
`WCS(hdr, fobj=hdul, key='W').pixel_to_world_values(x, y) -> (lambda_um, bandwidth_um)` (strip SIP keys first).

## Flags
MP_* header keywords give bit numbers (see config.BAD_FLAG_BITS).

## Revisit cadence
Whole sky every ~6 months; a given spot gets bursts of exposures over a few days per visit.
Three visits available (Aug 2025, Feb 2026, Aug 2026).

## Access methods
TAP (pyvo) for discovery → S3 byte ranges for pixels. The IBE cutout service is an alternative, but it was down (503) during the spike.

## Citation text (must be shown in app + README)
> This publication makes use of data products from the Spectro-Photometer for the History of the Universe,
> Epoch of Reionization and Ices Explorer (SPHEREx), which is a joint project of the Jet Propulsion Laboratory
> and the California Institute of Technology, and is funded by the National Aeronautics and Space Administration.

Plus the IRSA acknowledgement and the QR DOIs.

## Decision log
* Use QR2 **and** QR3 (the plan said "QR2 only" to exclude QR1; QR3 adds the 3rd visit). Configurable via `STM_COLLECTIONS`.
* No Vite: the frontend is plain ES modules served by Go (no build step, works offline).
* SQLite via pure-Go driver (modernc.org/sqlite): no cgo, static binary.
* Gaia via pyvo TAP (astroquery.gaia failed with a logger error).
