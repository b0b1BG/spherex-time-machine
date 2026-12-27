"""Known-object lookup: JPL SB Ident for asteroids/comets, Gaia DR3 for fast stars.

SPHEREx is in low Earth orbit (~700 km), we query SB Ident with the geocentric
observer (MPC code 500). The parallax error this introduces is ~1" for an
object at 1 au, well below a 6.15" SPHEREx pixel, but comparable to it for NEOs
passing close to Earth, so the match radius scales with the expected error.
"""

from __future__ import annotations

import logging
import math
import re

from astropy.time import Time

from .net import cached_json, get_json, retry

log = logging.getLogger(__name__)

SB_IDENT = "https://ssd-api.jpl.nasa.gov/sb_ident.api"
SB_VMAG_LIMIT = 20.5


def _sexa(value: float, places: int = 2) -> tuple[int, int, float]:
    """value -> (units, minutes, seconds) with rounding carried (no '60.00' seconds)."""
    total = round(abs(value) * 3600, places)
    d, rem = divmod(total, 3600)
    m, sec = divmod(rem, 60)
    return int(d), int(m), round(sec, places)


def _sexa_ra(deg: float) -> str:
    hh, mm, ss = _sexa((deg % 360) / 15)
    return f"{hh % 24:02d}-{mm:02d}-{ss:05.2f}"


def _sexa_dec(deg: float) -> str:
    dd, mm, ss = _sexa(deg)
    return f"{'-' if deg < 0 else ''}{dd:02d}-{mm:02d}-{ss:05.2f}"


def _parse_ra(s: str) -> float:
    h, m, sec = (float(x) for x in s.replace(":", " ").split())
    return 15 * (h + m / 60 + sec / 3600)


def _parse_dec(s: str) -> float:
    s = s.replace("'", " ").replace('"', " ").replace(":", " ")
    parts = s.split()
    sign = -1 if parts[0].startswith("-") else 1
    d, m, sec = (abs(float(x)) for x in parts[:3])
    return sign * (d + m / 60 + sec / 3600)


HORIZONS = "https://ssd.jpl.nasa.gov/api/horizons.api"
GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap"


def sb_ident(mjd: float, ra: float, dec: float, half_width_deg: float) -> list[dict]:
    """Small bodies possibly inside a box at time `mjd` (first-pass, ~1' accuracy; cached).

    Used only as a screening step: the box is padded and exact positions come
    from Horizons.
    """
    t = Time(mjd, format="mjd", scale="utc").datetime.strftime("%Y-%m-%d_%H:%M:%S")
    hw = round(min(max(half_width_deg, 0.02), 2.0), 3)

    def compute() -> list[dict]:
        params = {
            "mpc-code": "500",
            "obs-time": t,
            "fov-ra-center": _sexa_ra(ra),
            "fov-dec-center": _sexa_dec(dec),
            "fov-ra-hwidth": hw,
            "fov-dec-hwidth": hw,
            "vmag-lim": SB_VMAG_LIMIT,
        }
        d = get_json(SB_IDENT, params, timeout=180)
        fields = d.get("fields_first", [])
        out = []
        for row in d.get("data_first_pass", []):
            r = dict(zip(fields, row, strict=False))
            name = r.get("Object name", "")
            try:
                vmag = float(r.get("Visual magnitude (V)") or "nan")
            except ValueError:
                vmag = math.nan
            obj = {"name": name, "kind": "comet" if "/" in name else "asteroid", "vmag_approx": vmag, "mjd": mjd}
            try:  # first-pass position + rates, used to pre-filter before Horizons
                obj.update(
                    ra=_parse_ra(r["Astrometric RA (hh:mm:ss)"]),
                    dec=_parse_dec(r["Astrometric Dec (dd mm'ss\")"]),
                    ra_rate=float(r.get('RA rate ("/h)') or 0),
                    dec_rate=float(r.get('Dec rate ("/h)') or 0),
                    err_arcsec=max(float(r.get('Est. error RA (")') or 0), float(r.get('Est. error Dec (")') or 0)),
                )
            except (KeyError, ValueError):
                pass
            out.append(obj)
        return out

    return cached_json("sbident2", (t, round(ra, 4), round(dec, 4), hw, SB_VMAG_LIMIT), compute)


def may_enter_field(obj: dict, mjds: list[float], ra: float, dec: float, half_deg: float, margin_deg: float = 5 / 60) -> bool:
    """Could this first-pass object be inside the field at any of `mjds`? (True if unsure.)"""
    if "ra" not in obj:
        return True
    cosd = max(math.cos(math.radians(dec)), 1e-6)
    lim = half_deg + margin_deg + min(obj.get("err_arcsec", 0), 1800) / 3600
    for t in mjds:
        dt_h = (t - obj["mjd"]) * 24
        pdec = obj["dec"] + obj["dec_rate"] * dt_h / 3600
        pra = obj["ra"] + obj["ra_rate"] * dt_h / 3600 / max(math.cos(math.radians(obj["dec"])), 1e-6)
        if abs(((pra - ra + 180) % 360 - 180) * cosd) <= lim and abs(pdec - dec) <= lim:
            return True
    return False


def horizons_command(name: str) -> str:
    """SB Ident object name -> Horizons COMMAND string."""
    name = name.strip()
    m = re.match(r"^(\d+)\s", name + " ")
    if m and "/" not in name.split()[0]:
        return f"{m.group(1)};"  # numbered asteroid
    if "/" in name:  # comet: '13P/Olbers', 'C/2018 U1 (Lemmon)', '3I/ATLAS'
        des = name.split(" (")[0]
        if re.match(r"^\d+[PI]/", des):
            des = des.split("/")[0]
        return f"DES={des};CAP;NOFRAG"
    inner = re.search(r"\(([^)]+)\)", name)
    return f"DES={inner.group(1) if inner else name};"


def horizons_positions(name: str, mjds: list[float]) -> list[dict]:
    """Geocentric astrometric RA/Dec (+ V mag) at each MJD (UTC); cached."""
    mjds = sorted(round(m, 6) for m in mjds)

    def compute() -> list[dict]:
        params = {
            "format": "json",
            "COMMAND": f"'{horizons_command(name)}'",
            "OBJ_DATA": "NO",
            "MAKE_EPHEM": "YES",
            "EPHEM_TYPE": "OBSERVER",
            "CENTER": "'500@399'",
            "QUANTITIES": "'1,9'",
            "ANG_FORMAT": "DEG",
            "TIME_TYPE": "UT",
            "TLIST_TYPE": "MJD",
            "TLIST": " ".join(f"'{m:.6f}'" for m in mjds),
            "CSV_FORMAT": "YES",
        }
        res = get_json(HORIZONS, params, timeout=60).get("result", "")
        m = re.search(r"\$\$SOE(.*?)\$\$EOE", res, re.S)
        if not m:
            log.info("Horizons: no ephemeris for %s", name)
            return []
        out = []
        for line, mjd in zip([ln for ln in m.group(1).strip().splitlines() if ln.strip()], mjds, strict=False):
            cols = [c.strip() for c in line.split(",")]
            try:
                vmag = float(cols[5]) if cols[5] not in ("", "n.a.") else math.nan
            except (IndexError, ValueError):
                vmag = math.nan
            out.append({"mjd": mjd, "ra": float(cols[3]), "dec": float(cols[4]), "vmag": vmag})
        return out

    try:
        return cached_json("horizons", (name, mjds), compute)
    except Exception as exc:  # noqa: BLE001
        log.warning("Horizons failed for %s: %s", name, exc)
        return []


def group_times(mjds: list[float], max_span_h: float = 24.0) -> list[list[int]]:
    """Group exposure indices whose times lie within max_span_h of the group start."""
    order = sorted(range(len(mjds)), key=lambda i: mjds[i])
    groups: list[list[int]] = []
    for i in order:
        if groups and (mjds[i] - mjds[groups[-1][0]]) * 24 <= max_span_h:
            groups[-1].append(i)
        else:
            groups.append([i])
    return groups


def known_small_bodies(exposures: list[dict], ra: float, dec: float, size_arcmin: float) -> dict[str, list[dict]]:
    """Known asteroids/comets inside the field, per exposure key ('obs_id/band').

    1. SB Ident (fast first pass) once per day of exposures, box padded by 0.3 deg
       to cover first-pass errors and motion within the day.
    2. Horizons ephemeris of every candidate object at each exposure time.
    """
    from concurrent.futures import ThreadPoolExecutor

    mjds = [e["mjd"] for e in exposures]
    half = size_arcmin / 60 / 2
    groups = group_times(mjds)

    def screen(grp: list[int]) -> list[dict]:
        tmid = sum(mjds[i] for i in grp) / len(grp)
        try:
            return sb_ident(tmid, ra, dec, half + 0.3)
        except Exception as exc:  # noqa: BLE001 - never fail a build on a lookup
            log.warning("SB Ident failed at MJD %.4f: %s", tmid, exc)
            return []

    with ThreadPoolExecutor(2) as pool:
        screened = list(pool.map(screen, groups))

    result: dict[str, list[dict]] = {f"{e['obs_id']}/{e['band']}": [] for e in exposures}
    lim = half * 1.15
    cosd = max(math.cos(math.radians(dec)), 1e-6)
    tasks = []
    for grp, objs in zip(groups, screened, strict=True):
        times = sorted({mjds[i] for i in grp})
        for o in objs:
            if may_enter_field(o, times, ra, dec, half):
                tasks.append((grp, o["name"], o["kind"], times))
    log.info("known objects: %d candidates after first-pass filter", len(tasks))
    # Horizons asks for one request at a time per client: go sequentially.
    ephs = [horizons_positions(t[1], t[3]) for t in tasks]
    for (grp, name, kind, _), eph_list in zip(tasks, ephs, strict=True):
        eph = {p["mjd"]: p for p in eph_list}
        for i in grp:
            p = eph.get(round(mjds[i], 6))
            if p is None:
                continue
            dra = ((p["ra"] - ra + 180) % 360 - 180) * cosd
            if abs(dra) > lim or abs(p["dec"] - dec) > lim:
                continue
            key = f"{exposures[i]['obs_id']}/{exposures[i]['band']}"
            result[key].append({"name": name, "kind": kind, "ra": p["ra"], "dec": p["dec"],
                                "vmag": p["vmag"], "mjd": mjds[i], "err_arcsec": 2.0})
    return result


def gaia_movers(ra: float, dec: float, size_arcmin: float, min_pm_masyr: float = 50, gmax: float = 19) -> list[dict]:
    """Gaia DR3 stars in the field with significant proper motion (cached)."""
    radius = size_arcmin / 60 / 2 * math.sqrt(2)

    def compute() -> list[dict]:
        import pyvo

        q = f"""
SELECT TOP 2000 source_id, ra, dec, pmra, pmdec, parallax, phot_g_mean_mag, ref_epoch
FROM gaiadr3.gaia_source
WHERE 1 = CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {ra:.6f}, {dec:.6f}, {radius:.5f}))
  AND SQRT(pmra*pmra + pmdec*pmdec) > {min_pm_masyr}
  AND phot_g_mean_mag < {gmax}
"""
        svc = pyvo.dal.TAPService(GAIA_TAP)
        tab = retry(lambda: svc.run_sync(q, maxrec=2000).to_table(), what="Gaia TAP")
        out = []
        for r in tab:
            out.append(
                {
                    "source_id": str(r["source_id"]),
                    "ra": float(r["ra"]),
                    "dec": float(r["dec"]),
                    "pmra": float(r["pmra"]),
                    "pmdec": float(r["pmdec"]),
                    "parallax": _finite_or_none(r["parallax"]),
                    "gmag": float(r["phot_g_mean_mag"]),
                    "ref_epoch": float(r["ref_epoch"]),
                }
            )
        return out

    try:
        return cached_json("gaia", (round(ra, 5), round(dec, 5), round(radius, 4), min_pm_masyr, gmax), compute)
    except Exception as exc:  # noqa: BLE001
        log.warning("Gaia query failed: %s", exc)
        return []


def _finite_or_none(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def propagate_gaia(star: dict, mjd: float) -> tuple[float, float]:
    """Proper-motion-only propagation from the Gaia reference epoch (no parallax)."""
    years = Time(mjd, format="mjd").jyear - star["ref_epoch"]
    dec = star["dec"] + star["pmdec"] * years / 3.6e6
    ra = star["ra"] + star["pmra"] * years / 3.6e6 / max(math.cos(math.radians(star["dec"])), 1e-6)
    return ra % 360, dec
