"""Shared constants and settings for the SPHEREx Sky Time Machine pipeline."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = Path(os.environ.get("STM_CACHE_DIR", ROOT / "data" / "cache"))
FIELDS_DIR = Path(os.environ.get("STM_FIELDS_DIR", ROOT / "data" / "fields"))

TAP_URL = "https://irsa.ipac.caltech.edu/TAP"
S3_BUCKET = "nasa-irsa-spherex"

# Quick Release collections to use. QR1 is superseded; QR2 + QR3 cover
# Aug 2025 -> Aug 2026, i.e. three ~6-month sky passes.
COLLECTIONS = tuple(
    c.strip()
    for c in os.environ.get("STM_COLLECTIONS", "spherex_qr2,spherex_qr3").split(",")
    if c.strip()
)

# Native SPHEREx pixel is ~6.15"; the field grid is 2x oversampled for display.
NATIVE_PIXEL_ARCSEC = 6.15
GRID_PIXEL_ARCSEC = 3.075

FIELD_SIZE_MIN_ARCMIN = 2.0
FIELD_SIZE_MAX_ARCMIN = 30.0

# The six detectors double as broad bands (microns).
BANDS = {
    "D1": (0.75, 1.11),
    "D2": (1.10, 1.64),
    "D3": (1.63, 2.42),
    "D4": (2.42, 3.82),
    "D5": (3.82, 4.42),
    "D6": (4.42, 5.00),
}
# Each detector's LVF is sampled by ~17 spectral channels -> 102 fine bins total.
FINE_BINS_PER_BAND = 17

# New epoch when consecutive exposures are separated by more than this (days).
EPOCH_GAP_DAYS = 30.0

# FLAGS bits treated as bad pixels (from the FLAGS header MP_* keywords).
BAD_FLAG_BITS = {
    "TRANSIENT": 0,
    "OVERFLOW": 1,
    "SUR_ERROR": 2,
    "PHANTOM": 4,
    "REFERENCE": 5,
    "NONFUNC": 6,
    "DICHROIC": 7,
    "MISSING_DATA": 9,
    "HOT": 10,
    "COLD": 11,
    "PHANMISS": 14,
    "NONLINEAR": 15,
    "PERSIST": 17,
}
BAD_FLAG_MASK = sum(1 << b for b in BAD_FLAG_BITS.values())

# Be polite to IRSA / AWS.
MAX_PARALLEL_FETCH = int(os.environ.get("STM_MAX_PARALLEL_FETCH", "4"))

ACKNOWLEDGEMENT = (
    "This publication makes use of data products from the Spectro-Photometer for the "
    "History of the Universe, Epoch of Reionization and Ices Explorer (SPHEREx), which "
    "is a joint project of the Jet Propulsion Laboratory and the California Institute "
    "of Technology, and is funded by the National Aeronautics and Space Administration. "
    "This research has made use of the NASA/IPAC Infrared Science Archive (IRSA), which "
    "is funded by the National Aeronautics and Space Administration and operated by the "
    "California Institute of Technology."
)
DATA_DOIS = {
    "spherex_qr2": "10.26131/IRSA652",
    "spherex_qr3": "10.26131/IRSA662",
}
