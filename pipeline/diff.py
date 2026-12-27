"""Difference images between wavelength-matched epochs."""

from __future__ import annotations

import numpy as np


def flux_ratio(a: np.ndarray, b: np.ndarray, pct: float = 97) -> float:
    """Robust B/A brightness ratio measured on the brightest (mostly static) pixels."""
    ok = np.isfinite(a) & np.isfinite(b)
    if ok.sum() < 50:
        return 1.0
    thr = np.percentile(a[ok], pct)
    sel = ok & (a > thr) & (b > 0) & (a > 0)
    if sel.sum() < 10:
        return 1.0
    r = float(np.median(b[sel] / a[sel]))
    return float(np.clip(r, 0.7, 1.4))


def significance(a: np.ndarray, var_a: np.ndarray, b: np.ndarray, var_b: np.ndarray) -> tuple[np.ndarray, float]:
    """(B/scale - A) / sigma; returns the map and the scale applied to B."""
    scale = flux_ratio(a, b)
    d = b / scale - a
    sig = np.sqrt(var_a + var_b / scale**2)
    with np.errstate(invalid="ignore", divide="ignore"):
        s = d / sig
    s[~np.isfinite(s)] = np.nan
    return s.astype(np.float32), scale


def residual_stats(sig: np.ndarray) -> dict:
    v = sig[np.isfinite(sig)]
    if v.size == 0:
        return {"rms": None, "frac_gt5": None}
    med = float(np.median(v))
    return {
        "median": round(med, 3),
        "robust_rms": round(float(1.4826 * np.median(np.abs(v - med))), 3),
        "frac_abs_gt5": round(float(np.mean(np.abs(v) > 5)), 5),
    }
