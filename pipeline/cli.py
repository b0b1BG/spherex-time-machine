"""Command line: python -m pipeline <command> ...

build-field   build all products for (ra, dec, size)
spectrum      on-demand spectrum for a position in a built field
demo          build every field in fields.json
exposures     list exposures covering a position
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .config import FIELDS_DIR, ROOT


def _progress_json(i: int, n: int, msg: str) -> None:
    # Machine-readable progress for the Go job runner (one JSON object per line).
    print(json.dumps({"progress": i, "total": n, "message": msg}), flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m pipeline")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build-field")
    b.add_argument("--ra", type=float, required=True)
    b.add_argument("--dec", type=float, required=True)
    b.add_argument("--size", type=float, default=10.0, help="arcmin (2-30)")
    b.add_argument("--name")
    b.add_argument("--caption")
    b.add_argument("--out", type=Path, default=FIELDS_DIR)
    b.add_argument("--force", action="store_true")
    b.add_argument("--json-progress", action="store_true")

    s = sub.add_parser("spectrum")
    s.add_argument("--field", required=True)
    s.add_argument("--ra", type=float, required=True)
    s.add_argument("--dec", type=float, required=True)
    s.add_argument("--out", type=Path, default=FIELDS_DIR)

    d = sub.add_parser("demo")
    d.add_argument("--fields", type=Path, default=ROOT / "fields.json")
    d.add_argument("--only", help="comma-separated slugs")
    d.add_argument("--force", action="store_true")

    t = sub.add_parser("build-track", help="follow a comet/asteroid (frames centred on its ephemeris)")
    t.add_argument("--target", required=True, help='Horizons-style name, e.g. "433 Eros", "C/2025 N1 (ATLAS)"')
    t.add_argument("--start", required=True, help="YYYY-MM-DD[ HH:MM]")
    t.add_argument("--stop", required=True)
    t.add_argument("--size", type=float, default=10.0)
    t.add_argument("--name")
    t.add_argument("--force", action="store_true")

    wk = sub.add_parser("weekly", help="build a few fields from the newest exposures in the archive")
    wk.add_argument("--n", type=int, default=3)
    wk.add_argument("--size", type=float, default=15.0)
    wk.add_argument("--max-ecliptic-lat", type=float, default=10.0)

    e = sub.add_parser("exposures")
    e.add_argument("--ra", type=float, required=True)
    e.add_argument("--dec", type=float, required=True)

    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    logging.getLogger("botocore").setLevel(logging.WARNING)
    logging.getLogger("astroquery").setLevel(logging.WARNING)

    if args.cmd == "build-field":
        from .field import build_field

        kw = {"progress": _progress_json} if args.json_progress else {}
        path = build_field(args.ra, args.dec, args.size, name=args.name, caption=args.caption,
                           out_root=args.out, force=args.force, **kw)
        print(json.dumps({"manifest": str(path), "field_id": path.parent.name}), flush=True)
        return 0

    if args.cmd == "build-track":
        from .track import build_track

        path = build_track(args.target, args.start, args.stop, args.size, name=args.name, force=args.force)
        print(json.dumps({"manifest": str(path), "field_id": path.parent.name}), flush=True)
        return 0

    if args.cmd == "spectrum":
        from .field import spectrum_at

        print(json.dumps(spectrum_at(args.field, args.ra, args.dec, args.out)))
        return 0

    if args.cmd == "demo":
        from .field import build_field

        fields = json.loads(args.fields.read_text())
        only = set(args.only.split(",")) if args.only else None
        featured = []
        for f in fields:
            if only and f["slug"] not in only:
                continue
            logging.info("=== %s", f["name"])
            try:
                if "track" in f:
                    from .track import build_track

                    tr = f["track"]
                    path = build_track(tr["target"], tr["start"], tr["stop"], f.get("size", 10), name=f["name"],
                                       caption=f.get("caption"), force=args.force)
                else:
                    path = build_field(f["ra"], f["dec"], f.get("size", 10), name=f["name"],
                                       caption=f.get("caption"), force=args.force)
                featured.append({**f, "field_id": path.parent.name})
            except Exception:
                logging.exception("demo field %s failed", f["slug"])
        out = FIELDS_DIR / "featured.json"
        prev = json.loads(out.read_text()) if out.exists() else []
        merged = {x["slug"]: x for x in prev} | {x["slug"]: x for x in featured}
        order = [f["slug"] for f in fields]
        out.write_text(json.dumps([merged[s] for s in order if s in merged], indent=1))
        return 0

    if args.cmd == "weekly":
        from .weekly import build_weekly

        for fid in build_weekly(args.n, args.size, args.max_ecliptic_lat):
            print(json.dumps({"field_id": fid}), flush=True)
        return 0

    if args.cmd == "exposures":
        from .query import query_exposures

        for r in query_exposures(args.ra, args.dec):
            print(json.dumps(r))
        return 0
    return 1
