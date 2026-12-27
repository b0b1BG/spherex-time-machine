"""Locate SPHEREx Level 2 files on AWS Open Data and extract cutouts.

Files live at s3://nasa-irsa-spherex/<qrN>/level2/<group>/<version>/<det>/
level2_<obs_id>D<det>_spx_<version>.fits. We list each (group, det) folder once
(cached) and read only the rows we need with astropy's lazy `.section`, so a
cutout costs a few MB of range requests instead of a 72 MB download.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import warnings
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS, FITSFixedWarning

from .config import CACHE_DIR, NATIVE_PIXEL_ARCSEC, S3_BUCKET
from .net import cache_key, cached_json, retry

log = logging.getLogger(__name__)
warnings.filterwarnings("ignore", category=FITSFixedWarning)
warnings.filterwarnings("ignore", message=".*s3fs is very old.*")

_fs_lock = threading.Lock()
_fs = None


def _s3():
    global _fs
    with _fs_lock:
        if _fs is None:
            import s3fs

            _fs = s3fs.S3FileSystem(anon=True, default_block_size=2**20)
        return _fs


def _version_date(version_dir: str) -> str:
    m = re.search(r"(\d{4}-\d{3})$", version_dir)
    return m.group(1) if m else ""


def s3_path(collection: str, obs_id: str, det: int) -> str | None:
    """S3 key (bucket-relative) of the Level 2 file, newest processing version wins."""
    release = collection.replace("spherex_", "")  # qr2, qr3
    group = obs_id.rsplit("_", 2)[0]  # 2025W34_1B_0278_1 -> 2025W34_1B

    def listing() -> dict[str, str]:
        fs = _s3()
        base = f"{S3_BUCKET}/{release}/level2/{group}"
        out: dict[str, tuple[str, str]] = {}
        for vdir in retry(lambda: fs.ls(base), what=f"s3 ls {base}"):
            vname = vdir.rsplit("/", 1)[-1]
            try:
                files = retry(lambda v=vdir: fs.ls(f"{v}/{det}"), what=f"s3 ls {vdir}/{det}")
            except FileNotFoundError:
                continue
            for f in files:
                m = re.match(r".*/level2_(.+)D\d_spx_.*\.fits$", f)
                if not m:
                    continue
                oid = m.group(1)
                if oid not in out or _version_date(vname) > _version_date(out[oid][0]):
                    out[oid] = (vname, f)
        return {k: v[1] for k, v in out.items()}

    paths = cached_json("s3ls", (release, group, det), listing)
    return paths.get(obs_id)


@dataclass
class Cutout:
    image: np.ndarray  # MJy/sr, zodi NOT yet subtracted
    flags: np.ndarray
    variance: np.ndarray
    zodi: np.ndarray
    wave: np.ndarray  # per-pixel central wavelength (um)
    bandwidth: np.ndarray  # per-pixel bandwidth (um)
    wcs: WCS
    meta: dict


def _wave_wcs(hdr: fits.Header, hdul: fits.HDUList) -> WCS:
    # The 'W' alternate WCS is a -TAB lookup into the WCS-WAVE extension.
    h = hdr.copy()
    for k in list(h.keys()):
        if re.match(r"^(A|B|AP|BP)_(\d+_\d+|ORDER)$", k):
            del h[k]
    return WCS(h, fobj=hdul, key="W")


def _read_cutout(s3key: str, ra: float, dec: float, half_px: int) -> dict:
    with fits.open(
        f"s3://{s3key}", use_fsspec=True, fsspec_kwargs={"anon": True, "default_block_size": 2**20}
    ) as hdul:
        hdr = hdul["IMAGE"].header
        w = WCS(hdr)
        x, y = (float(v) for v in w.world_to_pixel_values(ra, dec))
        ny, nx = hdr["NAXIS2"], hdr["NAXIS1"]
        cx, cy = int(np.round(x)), int(np.round(y))
        x0, x1, y0, y1 = cx - half_px, cx + half_px + 1, cy - half_px, cy + half_px + 1
        size = 2 * half_px + 1
        # Clip to detector, remember where the clipped region lands in the padded cutout.
        sx0, sx1, sy0, sy1 = max(x0, 0), min(x1, nx), max(y0, 0), min(y1, ny)
        if sx1 <= sx0 or sy1 <= sy0:
            raise ValueError("target not on detector")
        dst = (slice(sy0 - y0, sy1 - y0), slice(sx0 - x0, sx1 - x0))
        out = {}
        for ext, fill, dtype in (
            ("IMAGE", np.nan, np.float32),
            ("FLAGS", 1 << 9, np.int32),  # pad = MISSING_DATA
            ("VARIANCE", np.nan, np.float32),
            ("ZODI", np.nan, np.float32),
        ):
            arr = np.full((size, size), fill, dtype=dtype)
            arr[dst] = hdul[ext].section[sy0:sy1, sx0:sx1]
            out[ext] = arr
        yy, xx = np.mgrid[y0:y1, x0:x1]
        ww = _wave_wcs(hdr, hdul)
        wave, bw = ww.pixel_to_world_values(
            np.clip(xx, 0, nx - 1).astype(float), np.clip(yy, 0, ny - 1).astype(float)
        )
        cw = w.slice((slice(y0, y1), slice(x0, x1)))
        meta = {
            "s3key": s3key,
            "obs_id": hdr.get("OBSID"),
            "det": int(hdr.get("DETECTOR", 0)),
            "mjd_avg": float(hdr["MJD-AVG"]),
            "date_avg": str(hdr["DATE-AVG"]),
            "exptime": float(hdr.get("XPOSURE", 0)),
            "psf_fwhm_px": float(hdr.get("PSF_FWHM", np.nan)),
            "sc_xyz_km": [float(hdr.get(k, np.nan)) for k in ("X_SC", "Y_SC", "Z_SC")],
            "detector_xy": [x, y],
            "on_detector_fraction": float((sx1 - sx0) * (sy1 - sy0)) / size**2,
            "wcs_header": cw.to_header(relax=True).tostring(),
            "l2_quality": str(hdr.get("L2DQAFLG", "")),
        }
        out["WAVE"] = np.asarray(wave, dtype=np.float32)
        out["BANDW"] = np.asarray(bw, dtype=np.float32)
        return {"arrays": out, "meta": meta}


def get_cutout(s3key: str, ra: float, dec: float, size_arcmin: float) -> Cutout:
    """Cutout of `size_arcmin` (plus a margin for reprojection) centred on (ra, dec).

    Cached on disk as .npz + .json keyed on (file, ra, dec, size).
    """
    half_px = int(np.ceil(size_arcmin * 60 / 2 / NATIVE_PIXEL_ARCSEC)) + 4
    key = cache_key(s3key, round(ra, 5), round(dec, 5), half_px)
    d = Path(CACHE_DIR) / "cutouts" / key[:2]
    npz, js = d / f"{key}.npz", d / f"{key}.json"
    if npz.exists() and js.exists():
        arrays = dict(np.load(npz))
        meta = json.loads(js.read_text())
    else:
        res = retry(lambda: _read_cutout(s3key, ra, dec, half_px), what=f"cutout {s3key}", attempts=3)
        arrays, meta = res["arrays"], res["meta"]
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f"{key}.tmp.npz"
        np.savez_compressed(tmp, **arrays)
        tmp.replace(npz)
        js.write_text(json.dumps(meta))
    wcs = WCS(fits.Header.fromstring(meta["wcs_header"]))
    return Cutout(
        image=arrays["IMAGE"],
        flags=arrays["FLAGS"],
        variance=arrays["VARIANCE"],
        zodi=arrays["ZODI"],
        wave=arrays["WAVE"],
        bandwidth=arrays["BANDW"],
        wcs=wcs,
        meta=meta,
    )
