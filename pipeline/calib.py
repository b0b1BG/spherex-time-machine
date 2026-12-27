"""Cleaning: flag masking, zodiacal light removal, residual background."""

from __future__ import annotations

import numpy as np
import sep

from .config import BAD_FLAG_MASK
from .fetch import Cutout


def clean(c: Cutout) -> tuple[np.ndarray, np.ndarray]:
    """Return (image, variance) with bad pixels set to NaN and zodi subtracted.

    A constant sigma-clipped sky offset is also removed so frames from different
    epochs share the same zero point. Extended emission (nebulae) is kept.
    """
    bad = (c.flags & BAD_FLAG_MASK) != 0
    img = (c.image - c.zodi).astype(np.float32)
    var = c.variance.astype(np.float32)
    bad |= ~np.isfinite(img) | ~np.isfinite(var) | (var <= 0)
    img[bad] = np.nan
    var[bad] = np.nan
    good = img[~bad]
    if good.size > 20:
        med = np.median(good)
        mad = 1.4826 * np.median(np.abs(good - med))
        sky = good[np.abs(good - med) < 3 * mad] if mad > 0 else good
        img -= np.median(sky)
    return img, var


def local_background(img: np.ndarray, box: int = 24) -> np.ndarray:
    """Smooth background (sep) for point-source detection; NaN-safe."""
    data = np.ascontiguousarray(np.nan_to_num(img, nan=0.0), dtype=np.float32)
    mask = ~np.isfinite(img)
    box = max(8, min(box, min(img.shape) // 2))
    bkg = sep.Background(data, mask=mask, bw=box, bh=box, fw=3, fh=3)
    return bkg.back()
