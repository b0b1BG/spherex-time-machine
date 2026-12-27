"""0.75-5 um spectrum at a sky position from every exposure that covers it.

Each SPHEREx exposure sees a given position at one wavelength (set by where it
lands on the LVF), so stacking ~100 exposures yields a low-resolution spectrum.
"""

from __future__ import annotations

import math

import numpy as np
from astropy.wcs import WCS

from .config import GRID_PIXEL_ARCSEC

# Pixel solid angle of the field grid in steradians.
_OMEGA = (GRID_PIXEL_ARCSEC / 206264.806) ** 2

FEATURES = [
    {"um": 1.4, "label": "H2O (stars/brown dwarfs)", "help": "Water vapour absorption in cool atmospheres."},
    {"um": 2.2, "label": "CH4", "help": "Methane absorption - a fingerprint of T-type brown dwarfs."},
    {"um": 3.0, "label": "H2O ice", "help": "Water ice on dust grains in cold molecular clouds."},
    {"um": 3.3, "label": "PAH / CH4", "help": "Organic (PAH) emission in nebulae; methane in brown dwarfs."},
    {"um": 4.27, "label": "CO2 ice", "help": "Carbon dioxide ice - one of SPHEREx's main science targets."},
    {"um": 4.67, "label": "CO", "help": "Carbon monoxide ice / gas."},
]


def aperture_flux(
    img: np.ndarray, var: np.ndarray, x: float, y: float, r: float = 3.0, r_in: float = 5.0, r_out: float = 8.0
) -> tuple[float, float]:
    """Background-subtracted aperture flux in microjansky (+ 1-sigma error).

    img is surface brightness in MJy/sr on the field grid.
    """
    ny, nx = img.shape
    yy, xx = np.ogrid[:ny, :nx]
    d2 = (xx - x) ** 2 + (yy - y) ** 2
    ap = d2 <= r * r
    ann = (d2 >= r_in * r_in) & (d2 <= r_out * r_out)
    a = img[ap]
    v = var[ap]
    if a.size == 0 or np.isnan(a).mean() > 0.3:
        return math.nan, math.nan
    sky_pix = img[ann]
    sky = float(np.nanmedian(sky_pix)) if np.isfinite(sky_pix).sum() > 5 else 0.0
    n = np.isfinite(a).sum()
    total = (np.nansum(a) - sky * n) * a.size / max(n, 1)
    err = math.sqrt(float(np.nansum(v))) * a.size / max(n, 1)
    to_ujy = _OMEGA * 1e12  # MJy/sr * sr -> MJy -> uJy
    return float(total * to_ujy), float(err * to_ujy)


def wavelength_at(wave_native: np.ndarray, native_wcs: WCS, ra: float, dec: float) -> float:
    x, y = native_wcs.world_to_pixel_values(ra, dec)
    ix, iy = int(round(float(x))), int(round(float(y)))
    if 0 <= iy < wave_native.shape[0] and 0 <= ix < wave_native.shape[1]:
        return float(wave_native[iy, ix])
    return math.nan
