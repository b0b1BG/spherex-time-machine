from __future__ import annotations

import numpy as np
from astropy.wcs import WCS
from reproject import reproject_interp

from .config import GRID_PIXEL_ARCSEC


def field_grid(ra: float, dec: float, size_arcmin: float) -> tuple[WCS, tuple[int, int]]:
    n = int(round(size_arcmin * 60 / GRID_PIXEL_ARCSEC))
    n += n % 2 == 0
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [ra, dec]
    w.wcs.crpix = [(n + 1) / 2, (n + 1) / 2]
    s = GRID_PIXEL_ARCSEC / 3600
    w.wcs.cd = [[-s, 0], [0, s]]
    w.wcs.radesys = "ICRS"
    return w, (n, n)


def grid_wcs_json(w: WCS, shape: tuple[int, int]) -> dict:
    return {
        "ctype": list(w.wcs.ctype),
        "crval": [float(v) for v in w.wcs.crval],
        "crpix": [float(v) for v in w.wcs.crpix],
        "cd": [[float(v) for v in row] for row in w.wcs.cd],
        "naxis": [int(shape[1]), int(shape[0])],
        "flip_y": True,
    }


def to_grid(data: np.ndarray, wcs: WCS, grid: WCS, shape: tuple[int, int]) -> np.ndarray:
    out, foot = reproject_interp((data, wcs), grid, shape_out=shape, order="bilinear")
    out[foot == 0] = np.nan
    return out.astype(np.float32)


def measure_shift(img: np.ndarray, ref: np.ndarray, max_shift: int = 3) -> tuple[float, float]:
    a = np.nan_to_num(img - np.nanmedian(img))
    b = np.nan_to_num(ref - np.nanmedian(ref))
    best, by, bx = -np.inf, 0, 0
    scores = {}
    for dy in range(-max_shift, max_shift + 1):
        for dx in range(-max_shift, max_shift + 1):
            s = float(np.sum(np.roll(np.roll(a, dy, 0), dx, 1) * b))
            scores[(dy, dx)] = s
            if s > best:
                best, by, bx = s, dy, dx

    def parab(m, c, p):
        d = m - 2 * c + p
        return 0.0 if d == 0 else 0.5 * (m - p) / d

    fy = parab(scores.get((by - 1, bx), best), best, scores.get((by + 1, bx), best))
    fx = parab(scores.get((by, bx - 1), best), best, scores.get((by, bx + 1), best))
    return by + fy, bx + fx
