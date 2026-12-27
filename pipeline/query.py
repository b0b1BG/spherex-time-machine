"""Find SPHEREx Level 2 exposures covering a sky position (IRSA TAP)."""

from __future__ import annotations

import logging

from .config import COLLECTIONS, TAP_URL
from .net import cached_json, retry

log = logging.getLogger(__name__)


def _adql(ra: float, dec: float, collections: tuple[str, ...]) -> str:
    cols = ",".join(f"'{c}'" for c in collections)
    return f"""
SELECT obs_id, obs_collection, energy_bandpassname, em_min, em_max, t_min, t_max
FROM spherex.obscore
WHERE CONTAINS(POINT('ICRS', {ra:.7f}, {dec:.7f}), s_region) = 1
  AND obs_collection IN ({cols})
  AND dataproduct_type = 'image'
  AND calib_level = 2
"""


def query_exposures(ra: float, dec: float, collections: tuple[str, ...] = COLLECTIONS) -> list[dict]:
    """Every exposure (one row per obs_id + detector) whose footprint contains (ra, dec).

    Sorted by time. Cached on disk so a field is only ever queried once.
    """
    if not (0 <= ra < 360 and -90 <= dec <= 90):
        raise ValueError(f"bad coordinates {ra}, {dec}")

    def compute() -> list[dict]:
        import pyvo

        svc = pyvo.dal.TAPService(TAP_URL)
        table = retry(lambda: svc.run_sync(_adql(ra, dec, collections)).to_table(), what="IRSA TAP")
        rows = []
        for r in table:
            band = str(r["energy_bandpassname"]).replace("SPHEREx-", "")
            rows.append(
                {
                    "obs_id": str(r["obs_id"]),
                    "collection": str(r["obs_collection"]),
                    "band": band,
                    "det": int(band[1:]),
                    "em_min_um": float(r["em_min"]) * 1e6,
                    "em_max_um": float(r["em_max"]) * 1e6,
                    "mjd": 0.5 * (float(r["t_min"]) + float(r["t_max"])),
                }
            )
        rows.sort(key=lambda x: (x["mjd"], x["det"]))
        log.info("TAP: %d exposures cover (%.4f, %.4f)", len(rows), ra, dec)
        return rows

    return cached_json("tap", (round(ra, 5), round(dec, 5), sorted(collections)), compute)
