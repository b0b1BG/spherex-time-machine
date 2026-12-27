"""'New this week': build fields from the most recent exposures in the archive.

Picks the newest Level 2 exposures (by observation time), keeps those near the
ecliptic (where asteroids are plentiful), spreads them out on the sky, and builds a
field at each. The web app's /api/featured lists fields built in the last 7 days.
"""

from __future__ import annotations

import logging
import math

import astropy.units as u
from astropy.coordinates import GeocentricTrueEcliptic, SkyCoord

from .config import COLLECTIONS, TAP_URL
from .field import build_field
from .net import retry

log = logging.getLogger(__name__)


def newest_positions(limit: int = 400) -> list[tuple[float, float, float]]:
    import pyvo

    cols = ",".join(f"'{c}'" for c in COLLECTIONS)
    q = f"""SELECT TOP {limit} s_ra, s_dec, t_min FROM spherex.obscore
WHERE obs_collection IN ({cols}) AND calib_level = 2 AND energy_bandpassname = 'SPHEREx-D2'
ORDER BY t_min DESC"""
    tab = retry(lambda: pyvo.dal.TAPService(TAP_URL).run_sync(q).to_table(), what="IRSA TAP")
    return [(float(r["s_ra"]), float(r["s_dec"]), float(r["t_min"])) for r in tab]


def build_weekly(n: int = 3, size: float = 15.0, max_ecl_lat: float = 10.0) -> list[str]:
    picks: list[tuple[float, float]] = []
    for ra, dec, _t in newest_positions():
        lat = SkyCoord(ra * u.deg, dec * u.deg).transform_to(GeocentricTrueEcliptic()).lat.deg
        if abs(lat) > max_ecl_lat:
            continue
        # keep picks at least 5 degrees apart
        if all(math.hypot((ra - a) * math.cos(math.radians(dec)), dec - b) > 5 for a, b in picks):
            picks.append((ra, dec))
        if len(picks) >= n:
            break
    out = []
    for ra, dec in picks:
        try:
            path = build_field(ra, dec, size, name=f"New this week: RA {ra:.2f}, Dec {dec:+.2f}",
                               caption="A fresh field from the newest SPHEREx data, near the ecliptic where asteroids are common.")
            out.append(path.parent.name)
        except Exception:
            log.exception("weekly field at %.3f %.3f failed", ra, dec)
    return out
