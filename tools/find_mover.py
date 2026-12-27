"""Find when/where SPHEREx imaged a solar-system object (for demo fields).

SPHEREx observes near 90 deg solar elongation, so only days near quadrature are
checked against the IRSA exposure table.

usage: python tools/find_mover.py "3I" 2025-07-01 2025-09-30 [--kind comet]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pyvo  # noqa: E402
import requests  # noqa: E402

from pipeline.config import COLLECTIONS, TAP_URL  # noqa: E402
from pipeline.known import horizons_command  # noqa: E402


def ephem(name: str, start: str, stop: str, step: str) -> list[dict]:
    p = {
        "format": "json", "COMMAND": f"'{horizons_command(name)}'", "OBJ_DATA": "NO", "MAKE_EPHEM": "YES",
        "EPHEM_TYPE": "OBSERVER", "CENTER": "'500@399'", "QUANTITIES": "'1,9,23'", "ANG_FORMAT": "DEG",
        "START_TIME": f"'{start}'", "STOP_TIME": f"'{stop}'", "STEP_SIZE": f"'{step}'", "CSV_FORMAT": "YES",
        "CAL_FORMAT": "JD",
    }
    res = requests.get("https://ssd.jpl.nasa.gov/api/horizons.api", params=p, timeout=60).json()["result"]
    m = re.search(r"\$\$SOE(.*?)\$\$EOE", res, re.S)
    if not m:
        sys.exit(res[-2000:])
    out = []
    for line in m.group(1).strip().splitlines():
        c = [x.strip() for x in line.split(",")]
        try:
            vm = float(c[5])
        except ValueError:
            vm = float("nan")
        elong = float(c[7]) if len(c) > 7 and c[7] else float("nan")
        out.append({"mjd": float(c[0]) - 2400000.5, "ra": float(c[3]), "dec": float(c[4]), "vmag": vm, "elong": elong})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("start")
    ap.add_argument("stop")
    ap.add_argument("--max-off", type=float, default=6.0, help="max |elongation-90| deg")
    a = ap.parse_args()
    daily = ephem(a.name, a.start, a.stop, "1d")
    days = [d for d in daily if abs(d["elong"] - 90) < a.max_off]
    print(f"{len(days)} days near quadrature", file=sys.stderr)
    svc = pyvo.dal.TAPService(TAP_URL)
    cols = ",".join(f"'{c}'" for c in COLLECTIONS)
    best = []
    for d in days:
        fine = ephem(a.name, f"JD{d['mjd'] + 2400000.5 - 0.5}", f"JD{d['mjd'] + 2400000.5 + 0.5}", "2h")
        for f in fine:
            q = f"""SELECT COUNT(*) AS n FROM spherex.obscore
WHERE CONTAINS(POINT('ICRS', {f['ra']:.6f}, {f['dec']:.6f}), s_region) = 1
AND obs_collection IN ({cols}) AND t_min BETWEEN {f['mjd'] - 0.05:.5f} AND {f['mjd'] + 0.05:.5f}"""
            n = int(svc.run_sync(q).to_table()["n"][0])
            if n:
                print(f"MJD {f['mjd']:.3f} RA {f['ra']:.5f} Dec {f['dec']:+.5f} V {f['vmag']} elong {f['elong']:.1f}: {n} exposures", flush=True)
                best.append((n, f))
    if not best:
        print("no coverage found")


if __name__ == "__main__":
    main()
