"""Motion candidate detection.

Fast movers (asteroids, comets): detections in single exposures that are absent
from the epoch median stack, linked across exposure times by linear motion.
Slow movers (high proper motion stars, brown dwarfs): +/- dipoles in the
significance map between ~6-month epochs.
Brightness changes: single-signed residuals at the position of a static source.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import sep

GRID_MATCH_PX = 2.0  # same-position tolerance on the field grid (3.075"/px)


@dataclass
class Detection:
    x: float  # grid pixel (0-based, FITS orientation)
    y: float
    ra: float
    dec: float
    mjd: float
    snr: float
    flux: float
    obs_id: str
    bands: list[str] = field(default_factory=list)


def extract(img: np.ndarray, err: np.ndarray, thresh: float = 5.0, minarea: int = 4) -> np.ndarray:
    """sep.extract on a NaN-holed image; returns the sep catalogue (possibly empty)."""
    data = np.ascontiguousarray(np.nan_to_num(img, nan=0.0), dtype=np.float32)
    e = np.ascontiguousarray(np.where(np.isfinite(err) & (err > 0), err, 1e30), dtype=np.float32)
    mask = ~np.isfinite(img)
    sep.set_extract_pixstack(1_000_000)
    try:
        return sep.extract(data, thresh, err=e, mask=mask, minarea=minarea, deblend_cont=0.01)
    except Exception:  # noqa: BLE001 - sep raises on pathological inputs (too many objects)
        return np.zeros(0, dtype=[("x", float), ("y", float), ("flux", float), ("peak", float)])


def _peak_snr(sig_or_flux: np.ndarray, err: np.ndarray, x: float, y: float) -> float:
    iy, ix = int(round(y)), int(round(x))
    y0, y1 = max(iy - 1, 0), min(iy + 2, sig_or_flux.shape[0])
    x0, x1 = max(ix - 1, 0), min(ix + 2, sig_or_flux.shape[1])
    with np.errstate(invalid="ignore", divide="ignore"):
        s = sig_or_flux[y0:y1, x0:x1] / err[y0:y1, x0:x1]
    return float(np.nanmax(s)) if np.isfinite(s).any() else 0.0


def merge_simultaneous(dets: list[Detection]) -> list[Detection]:
    """SPHEREx images all six detectors at once: merge detections of one obs_id across bands."""
    by_obs: dict[str, list[Detection]] = {}
    for d in dets:
        by_obs.setdefault(d.obs_id, []).append(d)
    out = []
    for lst in by_obs.values():
        lst.sort(key=lambda d: -d.snr)
        used = [False] * len(lst)
        for i, d in enumerate(lst):
            if used[i]:
                continue
            group = [d]
            for j in range(i + 1, len(lst)):
                if not used[j] and math.hypot(lst[j].x - d.x, lst[j].y - d.y) < GRID_MATCH_PX:
                    used[j] = True
                    group.append(lst[j])
            w = np.array([max(g.snr, 1e-3) for g in group])
            out.append(
                Detection(
                    x=float(np.average([g.x for g in group], weights=w)),
                    y=float(np.average([g.y for g in group], weights=w)),
                    ra=float(np.average([g.ra for g in group], weights=w)),
                    dec=float(np.average([g.dec for g in group], weights=w)),
                    mjd=d.mjd,
                    snr=float(np.sqrt(np.sum(w**2))),
                    flux=d.flux,
                    obs_id=d.obs_id,
                    bands=sorted({b for g in group for b in g.bands}),
                )
            )
    return out


def remove_static(dets: list[Detection]) -> list[Detection]:
    """Drop detections that recur at the same grid position at different times.

    Real movers never come back to the same spot; colour residuals of static stars
    (LVF wavelength differences inside a band) and persistent artifacts do.
    """
    return [
        d
        for d in dets
        if not any(
            o.obs_id != d.obs_id and math.hypot(o.x - d.x, o.y - d.y) < GRID_MATCH_PX for o in dets
        )
    ]


def link_tracklets(
    dets: list[Detection],
    pixscale_arcsec: float,
    min_rate: float = 2.0,
    max_rate: float = 600.0,
    max_dt_days: float = 2.0,
    tol_px: float = 2.5,
) -> list[list[Detection]]:
    """Greedy linear-motion linking. Rates in arcsec/hour.

    Seeds are pairs of detections at different times with a plausible rate; each
    seed is extended with every other detection lying on the predicted line.
    Tracklets with >= 3 detections are preferred; isolated pairs are kept as weak.
    """
    dets = sorted(dets, key=lambda d: d.mjd)
    n = len(dets)
    seeds = []
    for i in range(n):
        for j in range(i + 1, n):
            dt = dets[j].mjd - dets[i].mjd
            if dt <= 1e-4 or dt > max_dt_days:
                continue
            dist = math.hypot(dets[j].x - dets[i].x, dets[j].y - dets[i].y) * pixscale_arcsec
            rate = dist / (dt * 24)
            if min_rate <= rate <= max_rate:
                seeds.append((dets[i].snr + dets[j].snr, i, j))
    # Grow every seed into its full set of collinear detections, then accept the
    # longest/strongest tracks first so chance pairs can't steal real detections.
    proposals = []
    for _, i, j in seeds:
        a, b = dets[i], dets[j]
        vx = (b.x - a.x) / (b.mjd - a.mjd)
        vy = (b.y - a.y) / (b.mjd - a.mjd)
        by_obs: dict[str, int] = {}
        for k in range(n):
            c = dets[k]
            if k not in (i, j) and c.obs_id in (a.obs_id, b.obs_id):
                continue
            if abs(c.mjd - a.mjd) > max_dt_days:
                continue
            px = a.x + vx * (c.mjd - a.mjd)
            py = a.y + vy * (c.mjd - a.mjd)
            if math.hypot(c.x - px, c.y - py) < tol_px:
                if c.obs_id not in by_obs or c.snr > dets[by_obs[c.obs_id]].snr:
                    by_obs[c.obs_id] = k
        members = frozenset(by_obs.values())
        if len(members) >= 2:
            proposals.append((len(members), sum(dets[k].snr for k in members), members))
    proposals.sort(key=lambda p: (p[0], p[1]), reverse=True)
    used: set[int] = set()
    tracks: list[list[Detection]] = []
    for _, _, members in proposals:
        if members & used:
            continue
        used |= members
        tracks.append(sorted((dets[k] for k in members), key=lambda d: d.mjd))
    return tracks


def track_rate(track: list[Detection]) -> tuple[float, float, float]:
    """Least-squares linear motion -> (rate "/h, position RMS in px, PA deg E of N)."""
    t = np.array([d.mjd for d in track]) * 24
    ra = np.array([d.ra for d in track])
    dec = np.array([d.dec for d in track])
    cosd = math.cos(math.radians(float(np.mean(dec))))
    xs = (ra - ra[0]) * cosd * 3600
    ys = (dec - dec[0]) * 3600
    if len(track) == 2:
        dt = t[1] - t[0]
        vx, vy, rms = xs[1] / dt, ys[1] / dt, 0.0
    else:
        A = np.vstack([t - t[0], np.ones_like(t)]).T
        (vx, cx), *_ = np.linalg.lstsq(A, xs, rcond=None)
        (vy, cy), *_ = np.linalg.lstsq(A, ys, rcond=None)
        res = np.hypot(xs - (vx * (t - t[0]) + cx), ys - (vy * (t - t[0]) + cy))
        rms = float(np.sqrt(np.mean(res**2)))
    return float(math.hypot(vx, vy)), rms, float(math.degrees(math.atan2(vx, vy)) % 360)


def find_dipoles(sig: np.ndarray, thresh: float = 5.0, max_sep_px: float = 6.0) -> list[dict]:
    """Positive/negative peak pairs in a significance map (B - A): something moved.

    Also returns unpaired peaks as brightness-change candidates.
    """
    ones = np.ones_like(sig)
    pos = extract(sig, ones, thresh=thresh, minarea=3)
    neg = extract(-sig, ones, thresh=thresh, minarea=3)
    out = []
    used_neg = set()
    for p in pos:
        best, bj = None, -1
        for j, q in enumerate(neg):
            if j in used_neg:
                continue
            dd = math.hypot(p["x"] - q["x"], p["y"] - q["y"])
            if 1.0 <= dd <= max_sep_px and (best is None or dd < best):
                best, bj = dd, j
        if bj >= 0:
            used_neg.add(bj)
            q = neg[bj]
            out.append(
                {
                    "kind": "dipole",
                    "from_xy": [float(q["x"]), float(q["y"])],
                    "to_xy": [float(p["x"]), float(p["y"])],
                    "sep_px": float(best),
                    "snr": float(min(p["peak"], q["peak"])),
                }
            )
        else:
            out.append({"kind": "brighter", "xy": [float(p["x"]), float(p["y"])], "snr": float(p["peak"])})
    for j, q in enumerate(neg):
        if j not in used_neg:
            out.append({"kind": "fainter", "xy": [float(q["x"]), float(q["y"])], "snr": float(q["peak"])})
    return out


def score_track(track: list[Detection], rms_arcsec: float, pixscale: float) -> float:
    """0..1: more detections, higher S/N and a straighter line score higher."""
    n = len(track)
    snr = float(np.median([d.snr for d in track]))
    s_n = min(1.0, (n - 1) / 3)
    s_snr = min(1.0, snr / 15)
    s_line = 1.0 if n == 2 else max(0.0, 1 - rms_arcsec / (2 * pixscale))
    nb = np.mean([len(d.bands) for d in track])
    s_bands = min(1.0, nb / 3)
    return round(0.35 * s_n + 0.25 * s_snr + 0.25 * s_line + 0.15 * s_bands, 3)
