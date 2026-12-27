# SPHEREx data used

* **Mission**: SPHEREx (NASA/JPL-Caltech), all-sky 0.75–5.0 µm spectral survey, 6 detectors (D1–D6) with
  Linear Variable Filters, 6.15″ pixels, two all-sky passes per year.
* **Products**: Level 2 calibrated spectral images (`calib_level = 2`) from Quick Release 2
  ([doi:10.26131/IRSA652](https://doi.org/10.26131/IRSA652)) and Quick Release 3
  ([doi:10.26131/IRSA662](https://doi.org/10.26131/IRSA662)), served by NASA/IPAC IRSA and AWS Open Data
  (`s3://nasa-irsa-spherex`). QR1 is not used (retired; QR2 reprocesses it). Which releases are used is set by
  `STM_COLLECTIONS`.

## Wavelength matching

Each pixel's wavelength comes from the image's spectral WCS (`WCS-WAVE` lookup table). For each exposure we take
λ at the field centre and assign one of 17 log-spaced bins per detector (102 in total). A visit image for a
band is the median of that visit's exposures **restricted to the fine bins observed in every visit**. If fewer
than 3 bins overlap, the band is marked `wavelength_matched: false` in the manifest and the UI warns.
The "Exposures" mode deliberately shows unmatched single exposures (different λ). Use it for fast movers
within a visit, not for brightness comparisons.

## Calibration steps

1. Mask FLAGS bits 0, 1, 2, 4, 5, 6, 7, 9, 10, 11, 14, 15, 17 → NaN.
2. Subtract the ZODI model extension, then a sigma-clipped constant sky offset (extended emission is kept).
3. Bilinear reprojection to the field grid (NaNs stay NaN; no ringing).
4. Per-visit flux scale for difference maps from the median ratio of the brightest 3 % of pixels (clipped to 0.7–1.4).
5. Significance = (B/scale − A) / √(var_A + var_B/scale²), where the variance of a median stack ≈ (π/2)·mean(var)/N.

PSF matching between visits is not done (the PSF varies across the detector and we stack many positions);
residuals of bright stars are the main source of false slow-mover candidates and are filtered (see architecture.md).

## Known limitations

* Quick Release calibration is preliminary: ghosts, persistence, and satellite/glint trails remain.
* Saturation: the brightest stars (e.g. the naked-eye Pleiades) have masked cores; the exact limit depends on the band
  and has not been measured here.
* Geocentric ephemerides for known objects: SPHEREx is ~700 km up, so the parallax error is ≲ 1″ for main-belt
  asteroids and can reach arcminutes for very close NEOs (the matching radius is 12″ minimum).
* Proper motions below ~3″/yr are not detectable with 6.15″ pixels over one year.
* Spectra are aperture sums without aperture correction or colour correction. Treat the shape as approximate
  and the absolute flux as uncalibrated (not yet validated against a reference catalogue).
* "Unknown" candidates are unmatched detections, not discoveries.

## Required acknowledgement

> This publication makes use of data products from the Spectro-Photometer for the History of the Universe,
> Epoch of Reionization and Ices Explorer (SPHEREx), which is a joint project of the Jet Propulsion Laboratory
> and the California Institute of Technology, and is funded by the National Aeronautics and Space Administration.

> This research has made use of the NASA/IPAC Infrared Science Archive (IRSA), which is funded by the National
> Aeronautics and Space Administration and operated by the California Institute of Technology.
