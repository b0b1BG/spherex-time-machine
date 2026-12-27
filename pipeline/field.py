"""Build every web product for one field: the orchestrator."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import shutil
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from astropy.time import Time
from astropy.wcs import WCS
from scipy import ndimage

from . import __version__
from .align import field_grid, grid_wcs_json, measure_shift, to_grid
from .calib import clean, local_background
from .config import (
    ACKNOWLEDGEMENT,
    BAD_FLAG_MASK,
    BANDS,
    CACHE_DIR,
    COLLECTIONS,
    DATA_DOIS,
    FIELD_SIZE_MAX_ARCMIN,
    FIELD_SIZE_MIN_ARCMIN,
    FIELDS_DIR,
    GRID_PIXEL_ARCSEC,
    MAX_PARALLEL_FETCH,
)
from .detect import (
    GRID_MATCH_PX,
    Detection,
    extract,
    find_dipoles,
    link_tracklets,
    merge_simultaneous,
    remove_static,
    score_track,
    track_rate,
)
from .diff import residual_stats, significance
from .fetch import Cutout, get_cutout, s3_path
from .known import gaia_movers, known_small_bodies, propagate_gaia
from .query import query_exposures
from .render import (
    save_gif,
    save_png,
    save_webp,
    stretch_from,
    to_diverging,
    to_gray,
    to_timecolour,
)
from .spectrum import FEATURES, aperture_flux, wavelength_at
from .wave import cluster_epochs, common_fine_bins, fine_bin, fine_bin_edges

log = logging.getLogger(__name__)

Progress = Callable[[int, int, str], None]


def _noprogress(i: int, n: int, msg: str) -> None:
    log.info("[%d/%d] %s", i, n, msg)


def clamp_size(size_arcmin: float) -> float:
    return float(min(max(size_arcmin, FIELD_SIZE_MIN_ARCMIN), FIELD_SIZE_MAX_ARCMIN))


def field_id(ra: float, dec: float, size_arcmin: float) -> str:
    """Stable ID: same (rounded) request -> same cached products."""
    key = f"{ra % 360:.4f},{dec:.4f},{round(clamp_size(size_arcmin) * 2) / 2:.1f},{','.join(sorted(COLLECTIONS))}"
    return "f" + hashlib.sha1(key.encode()).hexdigest()[:12]


def _date(mjd: float) -> str:
    return Time(mjd, format="mjd").datetime.strftime("%Y-%m-%d %H:%M")


def _month(mjd: float) -> str:
    return Time(mjd, format="mjd").datetime.strftime("%b %Y")


def _pix_to_world(w: WCS, x: float, y: float) -> tuple[float, float]:
    ra, dec = w.pixel_to_world_values(x, y)
    return float(ra) % 360, float(dec)


def _world_to_pix(w: WCS, ra: float, dec: float) -> tuple[float, float]:
    x, y = w.world_to_pixel_values(ra, dec)
    return float(x), float(y)


def _nanstack(arrs: list[np.ndarray]) -> np.ndarray:
    if not arrs:
        raise ValueError("empty stack")
    with np.errstate(all="ignore"):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            return np.nanmedian(np.stack(arrs), axis=0).astype(np.float32)


def _stack_var(vars_: list[np.ndarray]) -> np.ndarray:
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        v = np.stack(vars_)
        n = np.isfinite(v).sum(0).clip(1)
        # variance of a median ~ (pi/2) * mean_var / N
        return (np.pi / 2 * np.nanmean(v, 0) / n).astype(np.float32)


def _shift(img: np.ndarray, dy: float, dx: float) -> np.ndarray:
    mask = ~np.isfinite(img)
    out = ndimage.shift(np.nan_to_num(img), (dy, dx), order=1, mode="constant", cval=np.nan)
    m = ndimage.shift(mask.astype(np.float32), (dy, dx), order=1, mode="constant", cval=1) > 0.01
    out[m] = np.nan
    return out.astype(np.float32)


# --------------------------------------------------------------------------- build


def build_field(
    ra: float,
    dec: float,
    size_arcmin: float = 10.0,
    name: str | None = None,
    caption: str | None = None,
    out_root: Path = FIELDS_DIR,
    progress: Progress = _noprogress,
    force: bool = False,
) -> Path:
    t0 = time.time()
    ra = float(ra) % 360
    dec = float(dec)
    if not -90 <= dec <= 90:
        raise ValueError("dec out of range")
    size = clamp_size(size_arcmin)
    fid = field_id(ra, dec, size)
    out = Path(out_root) / fid
    if (out / "manifest.json").exists() and not force:
        return out / "manifest.json"
    tmp_out = Path(out_root) / f".{fid}.building"
    shutil.rmtree(tmp_out, ignore_errors=True)
    tmp_out.mkdir(parents=True)
    work = Path(CACHE_DIR) / "aligned" / fid
    work.mkdir(parents=True, exist_ok=True)

    N = 10
    progress(1, N, "Finding SPHEREx exposures (IRSA TAP)")
    rows = query_exposures(ra, dec)
    if not rows:
        raise RuntimeError("No SPHEREx exposures cover this position yet.")

    # ---------------------------------------------------------------- fetch
    progress(2, N, f"Fetching {len(rows)} cutouts from AWS Open Data")
    dropped: list[dict] = []

    def fetch(r: dict) -> tuple[dict, Cutout | None, str | None]:
        try:
            key = s3_path(r["collection"], r["obs_id"], r["det"])
            if key is None:
                return r, None, "file not found on S3"
            return r, get_cutout(key, ra, dec, size), None
        except Exception as exc:  # noqa: BLE001
            return r, None, f"fetch failed: {exc}"

    done = 0
    results: list[tuple[dict, Cutout]] = []
    with ThreadPoolExecutor(MAX_PARALLEL_FETCH) as pool:
        for r, c, err in pool.map(fetch, rows):
            done += 1
            if done % 20 == 0:
                progress(2, N, f"Fetched {done}/{len(rows)} cutouts")
            k = f"{r['obs_id']}/{r['band']}"
            if c is None:
                dropped.append({"key": k, "reason": err})
                continue
            frac_on = c.meta["on_detector_fraction"]
            bad = float(np.mean((c.flags & BAD_FLAG_MASK) != 0))
            if frac_on < 0.6:
                dropped.append({"key": k, "reason": f"field {100 * (1 - frac_on):.0f}% off the detector edge"})
                continue
            if bad > 0.4:
                dropped.append({"key": k, "reason": f"{100 * bad:.0f}% of pixels flagged"})
                continue
            if c.meta.get("l2_quality") not in ("Pass", ""):
                dropped.append({"key": k, "reason": f"L2 quality flag {c.meta.get('l2_quality')}"})
                continue
            results.append((r, c))
    if not results:
        raise RuntimeError("All exposures were unusable for this field.")
    log.info("using %d exposures, dropped %d", len(results), len(dropped))

    # --------------------------------------------------- epochs & wavelengths
    progress(3, N, "Grouping exposures into epochs and wavelength bins")
    epochs_lbl = cluster_epochs([c.meta["mjd_avg"] for _, c in results])
    exposures: list[dict] = []
    for (r, c), ep in zip(results, epochs_lbl, strict=True):
        h = c.wave.shape[0] // 2
        w_um = float(c.wave[h, h])
        exposures.append(
            {
                "key": f"{r['obs_id']}/{r['band']}",
                "obs_id": r["obs_id"],
                "band": r["band"],
                "collection": r["collection"],
                "mjd": round(c.meta["mjd_avg"], 6),
                "date": _date(c.meta["mjd_avg"]),
                "epoch": ep,
                "wave_um": round(w_um, 4),
                "bandwidth_um": round(float(c.bandwidth[h, h]), 4),
                "fine_bin": fine_bin(r["band"], w_um),
                "s3key": c.meta["s3key"],
            }
        )
    cut_by_key = {e["key"]: c for e, (_, c) in zip(exposures, results, strict=True)}
    del results
    n_ep = max(epochs_lbl) + 1
    epochs = []
    for i in range(n_ep):
        m = [e["mjd"] for e in exposures if e["epoch"] == i]
        epochs.append(
            {
                "index": i,
                "label": _month(float(np.median(m))),
                "mjd_start": min(m),
                "mjd_end": max(m),
                "date_start": _date(min(m)),
                "date_end": _date(max(m)),
                "n_exposures": len(m),
                "collections": sorted({e["collection"] for e in exposures if e["epoch"] == i}),
            }
        )

    grid, shape = field_grid(ra, dec, size)

    # -------------------------------------------- known objects (for labels)
    progress(4, N, "Looking up known asteroids, comets (JPL) and fast stars (Gaia)")
    sb = known_small_bodies(exposures, ra, dec, size)
    gaia = gaia_movers(ra, dec, size)

    # ---------------------------------------------------- per band products
    bands_out = []
    stacks: dict[str, dict[int, np.ndarray]] = {}
    stack_vars: dict[str, dict[int, np.ndarray]] = {}
    all_dets: list[Detection] = []
    slow_raw: list[dict] = []
    band_list = [b for b in BANDS if any(e["band"] == b for e in exposures)]

    for bi, band in enumerate(band_list):
        progress(5, N, f"Aligning + stacking band {band} ({bi + 1}/{len(band_list)})")
        exps = [e for e in exposures if e["band"] == band]
        imgs, vars_ = [], []
        for e in exps:
            c = cut_by_key[e["key"]]
            img, var = clean(c)
            imgs.append(to_grid(img, c.wcs, grid, shape))
            vars_.append(to_grid(var, c.wcs, grid, shape))

        # Wavelength matching: only fine bins observed in every epoch go in the stacks.
        bins_by_epoch: dict[int, set[int]] = defaultdict(set)
        for e in exps:
            bins_by_epoch[e["epoch"]].add(e["fine_bin"])
        common = common_fine_bins(dict(bins_by_epoch)) if len(bins_by_epoch) > 1 else None
        matched = common is not None

        def stack_members(ep: int, _exps=exps, _common=common) -> list[int]:
            idx = [i for i, e in enumerate(_exps) if e["epoch"] == ep]
            if _common is not None:
                idx = [i for i in idx if _exps[i]["fine_bin"] in _common]
            return idx

        # first-pass stacks, then astrometric check against them
        for it in range(2):
            ep_stack = {}
            for ep in sorted(bins_by_epoch):
                mem = stack_members(ep)
                if mem:
                    ep_stack[ep] = _nanstack([imgs[i] for i in mem])
            if it == 1:
                break
            ref = _nanstack(list(ep_stack.values()))
            for i, e in enumerate(exps):
                dy, dx = measure_shift(imgs[i], ref)
                e["shift_px"] = [round(dx, 2), round(dy, 2)]
                # 0.3 native px = 0.6 grid px
                if math.hypot(dx, dy) > 0.6 and math.hypot(dx, dy) < 3:
                    imgs[i] = _shift(imgs[i], -dy, -dx)
                    vars_[i] = _shift(vars_[i], -dy, -dx)
                    e["shift_applied"] = True

        ep_var = {ep: _stack_var([vars_[i] for i in stack_members(ep)]) for ep in ep_stack}
        stacks[band], stack_vars[band] = ep_stack, ep_var
        for i, e in enumerate(exps):
            e["used_in_stack"] = i in stack_members(e["epoch"])

        deep = _nanstack(list(ep_stack.values()))
        st = stretch_from(deep)

        bdir = tmp_out / band
        band_rec: dict = {
            "id": band,
            "range_um": list(BANDS[band]),
            "stretch": st.to_json(),
            "wavelength_matched": matched,
            "matched_fine_bins": sorted(common) if common else None,
            "matched_wave_um": (
                [round(fine_bin_edges(band, min(common))[0], 3), round(fine_bin_edges(band, max(common))[1], 3)]
                if common
                else None
            ),
            "epochs": [],
            "diffs": [],
        }
        for ep, im in ep_stack.items():
            name_ = f"epoch{ep}.webp"
            save_webp(to_gray(im, st), bdir / name_)
            band_rec["epochs"].append({"epoch": ep, "image": f"{band}/{name_}", "n_stacked": len(stack_members(ep))})
        save_webp(to_gray(deep, st), bdir / "deep.webp")
        band_rec["deep"] = f"{band}/deep.webp"

        # individual exposures (needed for fast movers)
        for i, e in enumerate(exps):
            fn = e["obs_id"] + ".webp"
            save_webp(to_gray(imgs[i], st), bdir / "exp" / fn)
            e["image"] = f"{band}/exp/{fn}"

        # differences between epochs (consecutive + first->last)
        eps = sorted(ep_stack)
        pairs = list(zip(eps[:-1], eps[1:], strict=True))
        if len(eps) > 2:
            pairs.append((eps[0], eps[-1]))
        for a, b in pairs:
            sig, scale = significance(ep_stack[a], ep_var[a], ep_stack[b], ep_var[b])
            fn = f"diff_{a}_{b}.webp"
            save_webp(to_diverging(sig), bdir / fn)
            band_rec["diffs"].append(
                {"a": a, "b": b, "image": f"{band}/{fn}", "flux_scale": round(scale, 4), "stats": residual_stats(sig)}
            )
            if band in ("D1", "D2", "D3", "D4"):
                rawdiff = ep_stack[b] / scale - ep_stack[a]
                # VARIANCE underestimates the noise of stacked, resampled data: use the
                # measured scatter of the map itself.
                rms = band_rec["diffs"][-1]["stats"].get("robust_rms") or 1.0
                for d in find_dipoles(sig / max(rms, 1.0), thresh=6.0):
                    d.update(band=band, a=a, b=b)
                    # reject PSF-mismatch residuals of bright stars: the change must be a
                    # sizeable fraction of the local brightness
                    xy = d.get("to_xy") or d["xy"]
                    iy, ix = int(round(xy[1])), int(round(xy[0]))
                    if not (0 <= iy < deep.shape[0] and 0 <= ix < deep.shape[1]):
                        continue  # SEP can report centroids outside the image
                    loc = float(np.nanmax(deep[max(iy - 2, 0) : iy + 3, max(ix - 2, 0) : ix + 3]))
                    chg = abs(float(rawdiff[iy, ix])) if np.isfinite(rawdiff[iy, ix]) else 0.0
                    d["change_frac"] = round(chg / loc, 3) if loc > 0 else None
                    if loc <= 0 or chg / loc > 0.25:
                        slow_raw.append(d)

        # time-colour composites
        frames = [ep_stack[e] for e in eps]
        if len(frames) >= 2:
            save_webp(to_timecolour(frames, st, "rgb"), bdir / "timecolour_rgb.webp")
            save_webp(to_timecolour(frames, st, "cb"), bdir / "timecolour_cb.webp")
            band_rec["timecolour"] = {"rgb": f"{band}/timecolour_rgb.webp", "cb": f"{band}/timecolour_cb.webp"}
            save_gif(
                [to_gray(f, st) for f in frames],
                bdir / "blink.gif",
                labels=[f"SPHEREx {band}  {epochs[e]['label']}" for e in eps],
            )
            band_rec["gif"] = f"{band}/blink.gif"

        # LVF demo: same-epoch-pair naive (most different wavelength) vs matched (closest)
        if len(eps) >= 2:
            ea = [i for i, e in enumerate(exps) if e["epoch"] == eps[0]]
            eb = [i for i, e in enumerate(exps) if e["epoch"] == eps[1]]
            pairs_ab = [(abs(exps[i]["wave_um"] - exps[j]["wave_um"]), i, j) for i in ea for j in eb]
            if pairs_ab:
                _, mi, mj = min(pairs_ab)
                _, ni, nj = max(pairs_ab)
                band_rec["lvf_demo"] = {
                    "matched": [exps[mi]["key"], exps[mj]["key"]],
                    "naive": [exps[ni]["key"], exps[nj]["key"]],
                }

        # fast movers: exposure minus its epoch stack
        for i, e in enumerate(exps):
            s = ep_stack.get(e["epoch"])
            if s is None:
                continue
            _, ratio = significance(s, ep_var[e["epoch"]], imgs[i], vars_[i])
            resid = imgs[i] / ratio - s
            resid = resid - local_background(resid, box=16)
            err = np.sqrt(vars_[i] / ratio**2 + ep_var[e["epoch"]])
            cat = extract(resid, err, thresh=4.5, minarea=4)
            for o in cat:
                x, y = float(o["x"]), float(o["y"])
                iy, ix = int(round(y)), int(round(x))
                if not (0 <= iy < resid.shape[0] and 0 <= ix < resid.shape[1]):
                    continue  # SEP can report centroids outside the image
                peak = float(resid[iy, ix]) if np.isfinite(resid[iy, ix]) else 0.0
                base = float(s[iy, ix]) if np.isfinite(s[iy, ix]) else 0.0
                if base > 0 and peak < 0.5 * base:
                    continue  # colour residual of a static star
                snr = float(o["peak"] / max(np.nanmedian(err), 1e-12))
                r_, d_ = _pix_to_world(grid, x, y)
                all_dets.append(
                    Detection(x, y, r_, d_, e["mjd"], snr, float(o["flux"]), e["obs_id"], [band])
                )

        np.savez_compressed(
            work / f"{band}.npz",
            imgs=np.stack(imgs),
            vars=np.stack(vars_),
            keys=np.array([e["key"] for e in exps]),
        )
        bands_out.append(band_rec)
        del imgs, vars_

    # ------------------------------------------------ colour composite (hero)
    progress(6, N, "Rendering colour composite")
    colour = _colour_composite(stacks, tmp_out)

    # ---------------------------------------------------- motion candidates
    progress(7, N, "Detecting and linking moving objects")
    candidates, known_out = _candidates(
        all_dets, slow_raw, exposures, sb, gaia, grid, epochs, stacks
    )

    # -------------------------------------------------------------- spectra
    progress(8, N, "Extracting spectra")
    sources = _source_list(stacks, grid, candidates)
    spectra = _spectra(sources, exposures, cut_by_key, work, grid)

    # ------------------------------------------------------------ manifest
    progress(9, N, "Writing manifest")
    manifest = {
        "id": fid,
        "name": name or f"RA {ra:.3f}, Dec {dec:+.3f}",
        "caption": caption,
        "ra": ra,
        "dec": dec,
        "size_arcmin": size,
        "pixel_arcsec": GRID_PIXEL_ARCSEC,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "build_seconds": round(time.time() - t0, 1),
        "pipeline_version": __version__,
        "grid": grid_wcs_json(grid, shape),
        "epochs": epochs,
        "bands": bands_out,
        "exposures": exposures,
        "dropped": dropped,
        "colour": colour,
        "products": {
            "candidates": "candidates.json",
            "known": "known_objects.json",
            "spectra": "spectra.json",
            "preview": "preview.png",
        },
        "features": FEATURES,
        "counts": {
            "exposures": len(exposures),
            "dropped": len(dropped),
            "candidates": len(candidates),
            "unknown_candidates": sum(1 for c in candidates if c["label"]["status"] == "unknown"),
            "known_small_bodies": len(known_out["small_bodies"]),
        },
        "attribution": {
            "acknowledgement": ACKNOWLEDGEMENT,
            "dois": {c: DATA_DOIS.get(c) for c in sorted({e["collection"] for e in exposures})},
            "archive": "NASA/IPAC Infrared Science Archive (IRSA)",
            "data_url": "https://irsa.ipac.caltech.edu/Missions/spherex.html",
        },
    }
    (tmp_out / "candidates.json").write_text(json.dumps(candidates, separators=(",", ":")))
    (tmp_out / "known_objects.json").write_text(json.dumps(known_out, separators=(",", ":")))
    (tmp_out / "spectra.json").write_text(json.dumps(spectra, separators=(",", ":")))
    (tmp_out / "manifest.json").write_text(json.dumps(manifest, indent=1))

    progress(10, N, "Done")
    if out.exists():
        shutil.rmtree(out)
    tmp_out.rename(out)
    log.info("field %s built in %.0fs", fid, time.time() - t0)
    return out / "manifest.json"


# --------------------------------------------------------------------------- helpers


def _colour_composite(stacks: dict, out: Path) -> dict | None:
    from PIL import Image

    from .render import stretch_from as sf

    choice = [b for b in ("D4", "D2", "D1") if b in stacks]
    if len(choice) < 3:
        choice = (list(stacks)[-1:] + list(stacks)[:2]) if len(stacks) >= 3 else None
    if not choice:
        return None
    chans = []
    for b in choice:
        deep = _nanstack(list(stacks[b].values()))
        chans.append(sf(deep, lo_pct=10, hi_pct=99.7, soft=0.08).apply(deep))
    rgb = (np.stack(chans, -1)[::-1] * 255).astype(np.uint8)
    im = Image.fromarray(rgb, "RGB")
    save_webp(im, out / "colour.webp")
    big = im.resize((max(600, im.width * 2), max(600, im.height * 2)), Image.LANCZOS)
    save_png(big, out / "preview.png")
    return {"image": "colour.webp", "rgb_bands": choice}


def _candidates(all_dets, slow_raw, exposures, sb, gaia, grid, epochs, stacks):
    pixscale = GRID_PIXEL_ARCSEC
    cands: list[dict] = []
    known_sb_detected: set[str] = set()

    # --- fast movers
    merged = merge_simultaneous(all_dets)
    moving = remove_static(merged)
    # All six detectors see the same sky at the same moment, so a real object is
    # detected in several bands of one exposure; cosmic rays and glitches hit one.
    multiband = [d for d in moving if len(d.bands) >= 2]
    tracks = link_tracklets(multiband, pixscale, max_dt_days=1.0)
    by_obs_sb: dict[str, list[dict]] = defaultdict(list)
    for e in exposures:
        by_obs_sb[e["obs_id"]].extend(sb.get(e["key"], []))

    def match_sb(d: Detection) -> dict | None:
        best, bd = None, None
        for o in by_obs_sb.get(d.obs_id, []):
            sep_as = 3600 * math.hypot((o["ra"] - d.ra) * math.cos(math.radians(d.dec)), o["dec"] - d.dec)
            tol = max(12.0, min(3 * o.get("err_arcsec", 0), 60.0))
            if sep_as < tol and (bd is None or sep_as < bd):
                best, bd = o, sep_as
        return None if best is None else {**best, "sep_arcsec": round(bd, 1)}

    in_track = set()
    for tr in tracks:
        rate, rms, pa = track_rate(tr)
        if len(tr) == 2 and min(d.snr for d in tr) < 6:
            continue  # weak pairs are mostly chance alignments
        if len(tr) == 2 and rms == 0.0 and max(d.mjd for d in tr) - min(d.mjd for d in tr) > 0.5:
            continue  # two sightings far apart in time can't confirm a straight line
        matches = [m for m in (match_sb(d) for d in tr) if m]
        names = [m["name"] for m in matches]
        label = {"status": "unknown", "name": None}
        if names:
            top = max(set(names), key=names.count)
            if names.count(top) >= max(1, len(tr) // 2):
                label = {"status": "known", "name": top, "kind": matches[names.index(top)]["kind"],
                         "vmag": matches[names.index(top)]["vmag"], "source": "JPL SB Ident"}
                known_sb_detected.add(top)
        for d in tr:
            in_track.add(id(d))
        cands.append(
            {
                "type": "fast",
                "positions": [
                    {"ra": round(d.ra, 6), "dec": round(d.dec, 6), "mjd": d.mjd, "obs_id": d.obs_id,
                     "snr": round(d.snr, 1), "bands": d.bands}
                    for d in tr
                ],
                "rate_arcsec_per_hour": round(rate, 2),
                "position_angle_deg": round(pa, 1),
                "fit_rms_arcsec": round(rms, 2),
                "n_detections": len(tr),
                "score": score_track(tr, rms, pixscale),
                "label": label,
            }
        )
    # single detections that coincide with a known object are still useful overlays
    single_known = []
    for d in moving:
        if id(d) in in_track:
            continue
        m = match_sb(d)
        if m:
            known_sb_detected.add(m["name"])
            single_known.append({"name": m["name"], "ra": d.ra, "dec": d.dec, "obs_id": d.obs_id, "snr": round(d.snr, 1)})

    # --- slow movers & brightness changes (merge across bands)
    groups: list[dict] = []
    for d in slow_raw:
        xy = d.get("to_xy") or d["xy"]
        for g in groups:
            gxy = g["xy"]
            if g["kind"] == d["kind"] and (g["a"], g["b"]) == (d["a"], d["b"]) and math.hypot(xy[0] - gxy[0], xy[1] - gxy[1]) < GRID_MATCH_PX * 1.5:
                g["bands"].append(d["band"])
                g["snr"] = max(g["snr"], d["snr"])
                break
        else:
            groups.append({**d, "xy": xy, "bands": [d["band"]]})

    for g in groups:
        g["bands"] = sorted(set(g["bands"]))
        if len(g["bands"]) < 2:
            continue  # a real change shows up in more than one band
        ea, eb = epochs[g["a"]], epochs[g["b"]]
        mid_a = 0.5 * (ea["mjd_start"] + ea["mjd_end"])
        mid_b = 0.5 * (eb["mjd_start"] + eb["mjd_end"])
        label = {"status": "unknown", "name": None}
        if g["kind"] == "dipole":
            ra0, dec0 = _pix_to_world(grid, *g["from_xy"])
            ra1, dec1 = _pix_to_world(grid, *g["to_xy"])
            years = (mid_b - mid_a) / 365.25
            sep_as = 3600 * math.hypot((ra1 - ra0) * math.cos(math.radians(dec0)), dec1 - dec0)
            for s in gaia:
                pra, pdec = propagate_gaia(s, mid_b)
                if 3600 * math.hypot((pra - ra1) * math.cos(math.radians(pdec)), pdec - dec1) < 2 * pixscale:
                    label = {"status": "known", "name": f"Gaia DR3 {s['source_id']}", "kind": "star",
                             "pm_masyr": round(math.hypot(s["pmra"], s["pmdec"]), 1), "source": "Gaia DR3"}
                    break
            cands.append(
                {
                    "type": "slow",
                    "positions": [
                        {"ra": round(ra0, 6), "dec": round(dec0, 6), "mjd": mid_a, "epoch": g["a"]},
                        {"ra": round(ra1, 6), "dec": round(dec1, 6), "mjd": mid_b, "epoch": g["b"]},
                    ],
                    "rate_arcsec_per_year": round(sep_as / years, 2) if years > 0 else None,
                    "bands": sorted(set(g["bands"])),
                    "snr": round(g["snr"], 1),
                    "score": round(min(1.0, 0.4 * min(1, g["snr"] / 15) + 0.3 * min(1, len(set(g["bands"])) / 3) + 0.3), 3),
                    "label": label,
                }
            )
        else:
            r_, d_ = _pix_to_world(grid, *g["xy"])
            cands.append(
                {
                    "type": "brightness",
                    "direction": g["kind"],
                    "positions": [{"ra": round(r_, 6), "dec": round(d_, 6), "mjd": mid_b, "epoch": g["b"]}],
                    "epochs": [g["a"], g["b"]],
                    "bands": sorted(set(g["bands"])),
                    "snr": round(g["snr"], 1),
                    "score": round(min(1.0, 0.5 * min(1, g["snr"] / 15) + 0.5 * min(1, len(set(g["bands"])) / 3)), 3),
                    "label": label,
                }
            )

    cands.sort(key=lambda c: -c["score"])
    for i, c in enumerate(cands):
        c["id"] = f"c{i + 1:03d}"

    # known objects for overlays
    sb_out = []
    seen = set()
    for e in exposures:
        for o in sb.get(e["key"], []):
            k = (o["name"], e["obs_id"])
            if k in seen:
                continue
            seen.add(k)
            sb_out.append({"name": o["name"], "kind": o["kind"], "vmag": o["vmag"], "obs_id": e["obs_id"],
                           "mjd": e["mjd"], "ra": round(o["ra"], 6), "dec": round(o["dec"], 6),
                           "detected": o["name"] in known_sb_detected})
    gaia_out = []
    for s in gaia:
        pos = []
        for ep in epochs:
            pra, pdec = propagate_gaia(s, 0.5 * (ep["mjd_start"] + ep["mjd_end"]))
            pos.append({"epoch": ep["index"], "ra": round(pra, 6), "dec": round(pdec, 6)})
        gaia_out.append({"name": f"Gaia DR3 {s['source_id']}", "gmag": round(s["gmag"], 2),
                         "pm_masyr": round(math.hypot(s["pmra"], s["pmdec"]), 1),
                         "parallax_mas": s["parallax"], "positions": pos})
    return cands, {"small_bodies": sb_out, "single_detections": single_known, "gaia_movers": gaia_out}


def _source_list(stacks, grid, candidates, n_max: int = 80) -> list[dict]:
    """Bright static sources (+ candidate positions) to precompute spectra for."""
    bands = [b for b in ("D1", "D2", "D3") if b in stacks] or list(stacks)
    deep = np.nansum([_nanstack(list(stacks[b].values())) for b in bands], axis=0)
    bg = local_background(deep, box=24)
    resid = deep - bg
    noise = 1.4826 * np.nanmedian(np.abs(resid - np.nanmedian(resid)))
    cat = extract(resid, np.full_like(resid, noise), thresh=8, minarea=5)
    order = np.argsort(-cat["flux"]) if len(cat) else []
    out = []
    for k in order[:n_max]:
        x, y = float(cat["x"][k]), float(cat["y"][k])
        r_, d_ = _pix_to_world(grid, x, y)
        out.append({"id": f"s{len(out) + 1:03d}", "ra": round(r_, 6), "dec": round(d_, 6), "x": x, "y": y})
    for c in candidates[:20]:
        p = c["positions"][-1]
        x, y = _world_to_pix(grid, p["ra"], p["dec"])
        out.append({"id": c["id"], "ra": p["ra"], "dec": p["dec"], "x": x, "y": y, "candidate": True})
    return out


def spectrum_from_arrays(points, exposures_by_key, cut_lookup, band_arrays, grid) -> dict[str, list]:
    """points: list of {id, ra, dec, x, y}. Returns id -> list of spectral samples."""
    res: dict[str, list] = {p["id"]: [] for p in points}
    for band, (imgs, vars_, keys) in band_arrays.items():
        for i, key in enumerate(keys):
            e = exposures_by_key.get(str(key))
            if e is None:
                continue
            c = cut_lookup(str(key))
            for p in points:
                f, err = aperture_flux(imgs[i], vars_[i], p["x"], p["y"])
                if not math.isfinite(f):
                    continue
                w = wavelength_at(c.wave, c.wcs, p["ra"], p["dec"]) if c is not None else e["wave_um"]
                if not math.isfinite(w):
                    w = e["wave_um"]
                res[p["id"]].append([round(w, 4), round(f, 2), round(err, 2), e["epoch"], band])
    for v in res.values():
        v.sort()
    return res


def _spectra(sources, exposures, cut_by_key, work: Path, grid) -> dict:
    by_key = {e["key"]: e for e in exposures}
    band_arrays = {}
    for f in sorted(work.glob("D*.npz")):
        z = np.load(f)
        band_arrays[f.stem] = (z["imgs"], z["vars"], z["keys"])
    samples = spectrum_from_arrays(sources, by_key, cut_by_key.get, band_arrays, grid)
    return {
        "columns": ["wave_um", "flux_ujy", "err_ujy", "epoch", "band"],
        "sources": [{**{k: s[k] for k in ("id", "ra", "dec")}, "candidate": s.get("candidate", False),
                     "samples": samples[s["id"]]} for s in sources],
    }


def spectrum_at(fid: str, ra: float, dec: float, out_root: Path = FIELDS_DIR) -> dict:
    """On-demand spectrum for any position inside an already-built field."""
    manifest = json.loads((Path(out_root) / fid / "manifest.json").read_text())
    work = Path(CACHE_DIR) / "aligned" / fid
    g = manifest["grid"]
    grid, _ = field_grid(manifest["ra"], manifest["dec"], manifest["size_arcmin"])
    x, y = _world_to_pix(grid, ra, dec)
    n = g["naxis"][0]
    if not (0 <= x < n and 0 <= y < n):
        raise ValueError("position outside field")
    by_key = {e["key"]: e for e in manifest["exposures"]}
    band_arrays = {}
    for f in sorted(work.glob("D*.npz")):
        z = np.load(f)
        band_arrays[f.stem] = (z["imgs"], z["vars"], z["keys"])
    if not band_arrays:
        raise FileNotFoundError("aligned cache missing; rebuild field")
    pt = [{"id": "p", "ra": ra, "dec": dec, "x": x, "y": y}]

    def lookup(key: str) -> Cutout | None:
        e = by_key.get(key)
        try:
            return get_cutout(e["s3key"], manifest["ra"], manifest["dec"], manifest["size_arcmin"]) if e else None
        except Exception:  # noqa: BLE001 - fall back to the exposure's centre wavelength
            return None

    samples = spectrum_from_arrays(pt, by_key, lookup, band_arrays, grid)["p"]
    return {"ra": ra, "dec": dec, "columns": ["wave_um", "flux_ujy", "err_ujy", "epoch", "band"], "samples": samples}
