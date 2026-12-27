"""Wavelength bookkeeping: broad bands, fine LVF bins and epochs.

SPHEREx uses Linear Variable Filters: the wavelength a pixel sees depends on where
it lands on the detector. The same star observed twice at different detector
positions is observed at different wavelengths, so every time comparison has to be
made between exposures in the SAME fine wavelength bin.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from .config import BANDS, EPOCH_GAP_DAYS, FINE_BINS_PER_BAND


def fine_bin(band: str, wave_um: float) -> int:
    """Index 0..FINE_BINS_PER_BAND-1 of the log-spaced fine bin within `band`."""
    lo, hi = BANDS[band]
    if not math.isfinite(wave_um):
        raise ValueError("wavelength is not finite")
    f = (math.log(wave_um) - math.log(lo)) / (math.log(hi) - math.log(lo))
    return min(FINE_BINS_PER_BAND - 1, max(0, int(f * FINE_BINS_PER_BAND)))


def fine_bin_edges(band: str, idx: int) -> tuple[float, float]:
    lo, hi = BANDS[band]
    r = math.log(hi / lo) / FINE_BINS_PER_BAND
    return lo * math.exp(r * idx), lo * math.exp(r * (idx + 1))


def fine_bin_id(band: str, idx: int) -> str:
    return f"{band}.{idx:02d}"


def cluster_epochs(mjds: Sequence[float], gap_days: float = EPOCH_GAP_DAYS) -> list[int]:
    """Assign an epoch index to each time: a new epoch starts after a gap > gap_days.

    Returns labels in the input order; epochs are numbered chronologically.
    """
    if not mjds:
        return []
    order = sorted(range(len(mjds)), key=lambda i: mjds[i])
    labels = [0] * len(mjds)
    epoch = 0
    prev = mjds[order[0]]
    for i in order:
        if mjds[i] - prev > gap_days:
            epoch += 1
        labels[i] = epoch
        prev = mjds[i]
    return labels


def common_fine_bins(bins_by_epoch: dict[int, set[int]], min_bins: int = 3) -> set[int] | None:
    """Fine bins present in every epoch, or None if fewer than `min_bins` overlap."""
    if not bins_by_epoch:
        return None
    common = set.intersection(*bins_by_epoch.values())
    return common if len(common) >= min_bins else None
