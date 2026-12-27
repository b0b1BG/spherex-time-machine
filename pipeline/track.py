"""Follow-the-object mode: frames re-centred on a comet/asteroid's ephemeris.

Every exposure that contains the object is cut out around the object's predicted
position at that exposure's time and resampled onto a grid centred on it, so the
object stays still and the stars stream past. A median of all frames ("stacked on
target") sharpens the object and suppresses the stars.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import requests
from astropy.time import Time

from . import __version__
from .align import field_grid, grid_wcs_json, to_grid
from .calib import clean
from .config import (
    ACKNOWLEDGEMENT,
    BANDS,
    COLLECTIONS,
    DATA_DOIS,
    FIELDS_DIR,
    GRID_PIXEL_ARCSEC,
    MAX_PARALLEL_FETCH,
    TAP_URL,
)
from .fetch import get_cutout, s3_path
from .known import HORIZONS, horizons_command, horizons_positions
from .net import cached_json, retry
from .render import save_gif, save_png, save_webp, stretch_from, to_gray

log = logging.getLogger(__name__)


def track_id(target: str, start: str, stop: str, size: float) -> str:
    key = f"track|{target.strip().lower()}|{start}|{stop}|{size:.1f}|{','.join(sorted(COLLECTIONS))}"
    return "f" + hashlib.sha1(key.encode()).hexdigest()[:12]


def _hourly(target: str, start: str, stop: str) -> list[dict]:
    def compute() -> list[dict]:
        p = {
            "format": "json", "COMMAND": f"'{horizons_command(target)}'", "OBJ_DATA": "NO", "MAKE_EPHEM": "YES",
            "EPHEM_TYPE": "OBSERVER", "CENTER": "'500@399'", "QUANTITIES": "'1,9'", "ANG_FORMAT": "DEG",
            "START_TIME": f"'{start}'", "STOP_TIME": f"'{stop}'", "STEP_SIZE": "'1h'", "CSV_FORMAT": "YES", "CAL_FORMAT": "JD",
        }
        res = retry(lambda: requests.get(HORIZONS, params=p, timeout=60).json()["result"], what="Horizons")
        m = re.search(r"\$\$SOE(.*?)\$\$EOE", res, re.S)
        if not m:
            raise RuntimeError(f"Horizons has no ephemeris for {target!r}")
        out = []
        for line in m.group(1).strip().splitlines():
            c = [x.strip() for x in line.split(",")]
            out.append({"mjd": float(c[0]) - 2400000.5, "ra": float(c[3]), "dec": float(c[4])})
        return out

    return cached_json("horizons_hourly", (target, start, stop), compute)


def _parse_polygon(s_region: str) -> list[tuple[float, float]]:
    nums = [float(x) for x in re.findall(r"[-+]?\d+\.?\d*(?:[eE][-+]?\d+)?", s_region)]
    return list(zip(nums[0::2], nums[1::2], strict=False))


def _inside(poly: list[tuple[float, float]], ra: float, dec: float) -> bool:
    """Point-in-polygon on the tangent plane at the point (fine for ~4 deg footprints)."""
    r0, d0 = np.radians(ra), np.radians(dec)

    def proj(a: float, d: float) -> tuple[float, float]:
        a, d = np.radians(a), np.radians(d)
        c = np.sin(d0) * np.sin(d) + np.cos(d0) * np.cos(d) * np.cos(a - r0)
        return (np.cos(d) * np.sin(a - r0) / c, (np.cos(d0) * np.sin(d) - np.sin(d0) * np.cos(d) * np.cos(a - r0)) / c)

    pts = [proj(a, d) for a, d in poly]
    inside = False
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1], strict=True):
        if (y1 > 0) != (y2 > 0) and 0 < x1 + (0 - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _sep_deg(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    r1, d1, r2, d2 = map(np.radians, (ra1, dec1, ra2, dec2))
    return float(np.degrees(np.arccos(np.clip(np.sin(d1) * np.sin(d2) + np.cos(d1) * np.cos(d2) * np.cos(r1 - r2), -1, 1))))


def _exposures_along(path: list[dict]) -> list[dict]:
    """Exposures whose footprint contains the object at the exposure's time.

    One TAP query per day of path (all footprints intersecting a circle around that
    day's track), then an exact local point-in-footprint test at each exposure time.
    """
    import pyvo

    svc = pyvo.dal.TAPService(TAP_URL)
    cols = ",".join(f"'{c}'" for c in COLLECTIONS)
    mjd = np.array([p["mjd"] for p in path])
    ras = np.unwrap(np.radians([p["ra"] for p in path]))
    decs = np.array([p["dec"] for p in path])
    rows: dict[str, dict] = {}
    day0 = float(np.floor(mjd.min()))
    while day0 < mjd.max():
        sel = (mjd >= day0) & (mjd <= day0 + 1)
        day0 += 1
        if sel.sum() < 1:
            continue
        seg = [p for p, k in zip(path, sel, strict=True) if k]
        mid = seg[len(seg) // 2]
        radius = max(_sep_deg(mid["ra"], mid["dec"], p["ra"], p["dec"]) for p in seg) + 0.05
        t_lo, t_hi = seg[0]["mjd"] - 1 / 24, seg[-1]["mjd"] + 1 / 24
        adql = f"""SELECT obs_id, obs_collection, energy_bandpassname, t_min, t_max, s_region FROM spherex.obscore
WHERE INTERSECTS(s_region, CIRCLE('ICRS', {mid['ra']:.6f}, {mid['dec']:.6f}, {radius:.4f})) = 1
AND obs_collection IN ({cols}) AND calib_level = 2 AND t_min BETWEEN {t_lo:.6f} AND {t_hi:.6f}"""
        tab = cached_json("tap_track2", (adql,), lambda adql=adql: [
            {"obs_id": str(r["obs_id"]), "collection": str(r["obs_collection"]),
             "band": str(r["energy_bandpassname"]).replace("SPHEREx-", ""),
             "mjd": 0.5 * (float(r["t_min"]) + float(r["t_max"])), "s_region": str(r["s_region"])}
            for r in retry(lambda: svc.run_sync(adql).to_table(), what="IRSA TAP")])
        for r in tab:
            ra_t = float(np.degrees(np.interp(r["mjd"], mjd, ras))) % 360
            dec_t = float(np.interp(r["mjd"], mjd, decs))
            if _inside(_parse_polygon(r["s_region"]), ra_t, dec_t):
                rows[f"{r['obs_id']}/{r['band']}"] = {k: v for k, v in r.items() if k != "s_region"} | {"det": int(r["band"][1:])}
    return sorted(rows.values(), key=lambda r: (r["mjd"], r["det"]))


def _centre_snr(stack: np.ndarray, n_probe: int = 80) -> float | None:
    """S/N of the target at the stack centre vs. the same aperture at random places.

    The empirical noise includes residual stars (confusion), so it is conservative.
    """
    from .spectrum import aperture_flux

    n = stack.shape[0]
    cx = (n - 1) / 2
    nan_var = np.full_like(stack, np.nan)
    f, _ = aperture_flux(stack, nan_var, cx, cx)
    rng = np.random.default_rng(0)
    vals = []
    for _ in range(n_probe):
        x, y = rng.uniform(12, n - 12, 2)
        if np.hypot(x - cx, y - cx) < 12:
            continue
        v, _ = aperture_flux(stack, nan_var, x, y)
        if np.isfinite(v):
            vals.append(v)
    if not np.isfinite(f) or len(vals) < 10:
        return None
    vals = np.array(vals)
    noise = 1.4826 * np.median(np.abs(vals - np.median(vals)))
    return float((f - np.median(vals)) / noise) if noise > 0 else None


def build_track(target: str, start: str, stop: str, size_arcmin: float = 10.0, name: str | None = None,
                caption: str | None = None, out_root: Path = FIELDS_DIR, force: bool = False,
                progress=lambda i, n, m: log.info("[%d/%d] %s", i, n, m)) -> Path:
    t0 = time.time()
    fid = track_id(target, start, stop, size_arcmin)
    out = Path(out_root) / fid
    if (out / "manifest.json").exists() and not force:
        return out / "manifest.json"
    tmp = Path(out_root) / f".{fid}.building"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    N = 5

    progress(1, N, f"Ephemeris of {target}")
    path = _hourly(target, start, stop)
    progress(2, N, f"Searching SPHEREx exposures along {len(path)} hourly positions")
    rows = _exposures_along(path)
    if not rows:
        raise RuntimeError(f"SPHEREx did not image {target} between {start} and {stop}")
    eph = {round(p["mjd"], 6): p for p in horizons_positions(target, [r["mjd"] for r in rows])}

    progress(3, N, f"Fetching {len(rows)} cutouts centred on {target}")

    def fetch(r):
        p = eph.get(round(r["mjd"], 6))
        if p is None:
            return r, None, None
        try:
            key = s3_path(r["collection"], r["obs_id"], r["det"])
            return r, p, (get_cutout(key, p["ra"], p["dec"], size_arcmin) if key else None)
        except Exception as exc:  # noqa: BLE001
            log.warning("skip %s: %s", r["obs_id"], exc)
            return r, p, None

    with ThreadPoolExecutor(MAX_PARALLEL_FETCH) as pool:
        got = [x for x in pool.map(fetch, rows) if x[2] is not None and x[2].meta["on_detector_fraction"] >= 0.5]
    if not got:
        raise RuntimeError("No usable cutouts")

    progress(4, N, "Re-centring frames on the target and rendering")
    mid = got[len(got) // 2][1]
    grid_mid, shape = field_grid(mid["ra"], mid["dec"], size_arcmin)
    by_band: dict[str, list] = {}
    for r, p, c in got:
        g, _ = field_grid(p["ra"], p["dec"], size_arcmin)  # same scale/orientation, centred on target
        img, _var = clean(c)
        by_band.setdefault(r["band"], []).append((r, p, to_grid(img, c.wcs, g, shape), c))

    bands_out, exposures = [], []
    for band in [b for b in BANDS if b in by_band]:
        frames = by_band[band]
        allpix = np.concatenate([f[2][np.isfinite(f[2])] for f in frames])
        st = stretch_from(allpix.reshape(-1, 1))
        stack = np.nanmedian(np.stack([f[2] for f in frames]), axis=0) if len(frames) >= 3 else frames[0][2]
        snr = _centre_snr(stack)
        # the stack has fewer stars left, so it gets its own stretch
        save_webp(to_gray(stack, stretch_from(stack, lo_pct=20, hi_pct=99.9)), tmp / band / "ontarget.webp")
        ims = []
        for r, p, img, c in frames:
            h = c.wave.shape[0] // 2
            fn = f"{r['obs_id']}.webp"
            im = to_gray(img, st)
            save_webp(im, tmp / band / "exp" / fn)
            ims.append(im)
            exposures.append({
                "key": f"{r['obs_id']}/{band}", "obs_id": r["obs_id"], "band": band, "collection": r["collection"],
                "mjd": round(r["mjd"], 6), "date": Time(r["mjd"], format="mjd").datetime.strftime("%Y-%m-%d %H:%M"),
                "epoch": 0, "wave_um": round(float(c.wave[h, h]), 4), "bandwidth_um": round(float(c.bandwidth[h, h]), 4),
                "fine_bin": 0, "image": f"{band}/exp/{fn}", "target_ra": p["ra"], "target_dec": p["dec"],
            })
        save_gif(ims, tmp / band / "blink.gif", ms=400, labels=[f"{target} {e['date']}" for e in exposures if e["band"] == band])
        bands_out.append({
            "id": band, "range_um": list(BANDS[band]), "stretch": st.to_json(), "wavelength_matched": False,
            "matched_fine_bins": None, "matched_wave_um": None,
            "epochs": [{"epoch": 0, "image": f"{band}/ontarget.webp", "n_stacked": len(frames)}],
            "deep": f"{band}/ontarget.webp", "diffs": [], "gif": f"{band}/blink.gif",
            "target_snr": None if snr is None else round(snr, 1),
        })

    # hero / preview from the band with the most frames
    best = max(bands_out, key=lambda b: (b["target_snr"] or -1e9, b["epochs"][0]["n_stacked"]))
    from PIL import Image

    hero = Image.open(tmp / best["deep"]).convert("RGB")
    save_webp(hero, tmp / "colour.webp")
    save_png(hero.resize((600, 600), Image.LANCZOS), tmp / "preview.png")

    mjds = [e["mjd"] for e in exposures]
    manifest = {
        "id": fid, "kind": "track", "target": target, "name": name or target, "caption": caption,
        "ra": mid["ra"], "dec": mid["dec"], "size_arcmin": size_arcmin, "pixel_arcsec": GRID_PIXEL_ARCSEC,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "build_seconds": round(time.time() - t0, 1),
        "pipeline_version": __version__, "grid": grid_wcs_json(grid_mid, shape),
        "epochs": [{"index": 0, "label": Time(float(np.median(mjds)), format="mjd").datetime.strftime("%d %b %Y"),
                    "mjd_start": min(mjds), "mjd_end": max(mjds),
                    "date_start": Time(min(mjds), format="mjd").iso[:16], "date_end": Time(max(mjds), format="mjd").iso[:16],
                    "n_exposures": len(exposures), "collections": sorted({e["collection"] for e in exposures})}],
        "bands": bands_out, "exposures": sorted(exposures, key=lambda e: (e["mjd"], e["band"])), "dropped": [],
        "colour": {"image": "colour.webp", "rgb_bands": [best["id"]]},
        "best_band": best["id"],
        "products": {"candidates": "candidates.json", "known": "known_objects.json", "spectra": "spectra.json", "preview": "preview.png"},
        "features": [], "counts": {"exposures": len(exposures), "dropped": 0, "candidates": 0, "unknown_candidates": 0, "known_small_bodies": 1},
        "attribution": {"acknowledgement": ACKNOWLEDGEMENT, "dois": {c: DATA_DOIS.get(c) for c in sorted({e["collection"] for e in exposures})},
                        "archive": "NASA/IPAC Infrared Science Archive (IRSA)", "data_url": "https://irsa.ipac.caltech.edu/Missions/spherex.html"},
    }
    (tmp / "candidates.json").write_text("[]")
    (tmp / "known_objects.json").write_text(json.dumps({"small_bodies": [], "single_detections": [], "gaia_movers": [],
                                                        "target": {"name": target, "path": [{"mjd": e["mjd"], "ra": e["target_ra"], "dec": e["target_dec"]} for e in exposures]}}))
    (tmp / "spectra.json").write_text(json.dumps({"columns": [], "sources": []}))
    (tmp / "manifest.json").write_text(json.dumps(manifest, indent=1))
    progress(5, N, "Done")
    if out.exists():
        shutil.rmtree(out)
    tmp.rename(out)
    log.info("track %s (%s) built from %d frames in %.0fs", fid, target, len(exposures), time.time() - t0)
    return out / "manifest.json"
