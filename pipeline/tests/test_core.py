"""Unit tests for the pure (offline) parts of the pipeline."""

from __future__ import annotations

import math

import numpy as np
import pytest

from pipeline.align import field_grid, grid_wcs_json, measure_shift
from pipeline.detect import (
    Detection,
    link_tracklets,
    merge_simultaneous,
    remove_static,
    track_rate,
)
from pipeline.diff import flux_ratio, significance
from pipeline.field import clamp_size, field_id
from pipeline.known import (
    _parse_dec,
    _parse_ra,
    _sexa_dec,
    _sexa_ra,
    group_times,
    horizons_command,
    may_enter_field,
)
from pipeline.render import Stretch, stretch_from, to_diverging
from pipeline.spectrum import aperture_flux
from pipeline.wave import cluster_epochs, common_fine_bins, fine_bin, fine_bin_edges


# ------------------------------------------------------------------ wavelength
def test_fine_bin_edges_and_monotonic():
    assert fine_bin("D1", 0.75) == 0
    assert fine_bin("D1", 1.1099) == 16
    assert fine_bin("D1", 5.0) == 16  # clamped
    bins = [fine_bin("D4", w) for w in np.linspace(2.42, 3.82, 200)]
    assert bins == sorted(bins)
    lo, hi = fine_bin_edges("D4", 3)
    assert fine_bin("D4", (lo + hi) / 2) == 3


def test_fine_bin_rejects_nan():
    with pytest.raises(ValueError):
        fine_bin("D2", float("nan"))


def test_cluster_epochs():
    mjds = [100.0, 100.5, 101.0, 280.0, 281.0, 460.0, 99.0]
    assert cluster_epochs(mjds) == [0, 0, 0, 1, 1, 2, 0]
    assert cluster_epochs([]) == []


def test_common_fine_bins():
    assert common_fine_bins({0: {1, 2, 3, 4}, 1: {2, 3, 4, 9}}) == {2, 3, 4}
    assert common_fine_bins({0: {1, 2}, 1: {2, 3}}) is None  # too few overlap


# ------------------------------------------------------------------ field ids
def test_field_id_stable_and_rounded():
    a = field_id(56.75, 24.12, 10)
    assert a == field_id(56.75000001, 24.12000001, 10.1)  # rounding
    assert a == field_id(56.75 + 360, 24.12, 10)  # RA wraps
    assert a != field_id(56.76, 24.12, 10)
    assert a.startswith("f") and len(a) == 13


def test_clamp_size():
    assert clamp_size(0.1) == 2.0
    assert clamp_size(100) == 30.0
    assert clamp_size(12) == 12


# ------------------------------------------------------------------ grid
def test_field_grid_centre_and_roundtrip():
    w, shape = field_grid(56.75, 24.12, 10)
    assert shape[0] % 2 == 1
    c = (shape[0] - 1) / 2
    ra, dec = w.pixel_to_world_values(c, c)
    assert abs(ra - 56.75) < 1e-9 and abs(dec - 24.12) < 1e-9
    g = grid_wcs_json(w, shape)
    assert g["naxis"] == [shape[1], shape[0]] and g["flip_y"] is True
    # east is left (RA increases to smaller x)
    ra2, _ = w.pixel_to_world_values(c - 10, c)
    assert ra2 > 56.75


def test_measure_shift_recovers_offset():
    rng = np.random.default_rng(1)
    ref = np.zeros((80, 80), np.float32)
    for _ in range(30):
        y, x = rng.integers(10, 70, 2)
        ref[y - 1 : y + 2, x - 1 : x + 2] += rng.uniform(5, 20)
    img = np.roll(np.roll(ref, 2, 0), -1, 1)
    dy, dx = measure_shift(img, ref)
    assert round(dy) == -2 and round(dx) == 1


# ------------------------------------------------------------------ diff
def test_significance_cancels_static_and_finds_change():
    rng = np.random.default_rng(0)
    a = rng.normal(0, 1, (50, 50)).astype(np.float32)
    a[10, 10] += 100
    b = a * 1.1 + rng.normal(0, 0.01, a.shape).astype(np.float32)
    b[30, 30] += 50
    var = np.ones_like(a)
    sig, scale = significance(a, var, b, var)
    assert abs(scale - 1.1) < 0.05
    assert abs(sig[10, 10]) < 3
    assert sig[30, 30] > 20


def test_flux_ratio_clipped():
    a = np.linspace(1, 100, 1600).reshape(40, 40)
    assert flux_ratio(a, a * 10) == 1.4
    assert abs(flux_ratio(a, a * 1.2) - 1.2) < 1e-9


# ------------------------------------------------------------------ render
def test_stretch_same_for_all_frames():
    ref = np.linspace(0, 100, 10000).reshape(100, 100)
    s = stretch_from(ref)
    x = s.apply(np.array([s.vmin, s.vmax, np.nan]))
    assert x[0] == 0 and abs(x[1] - 1) < 1e-9 and x[2] == 0
    assert isinstance(s, Stretch) and s.to_json()["kind"] == "asinh"


def test_diverging_is_black_in_noise():
    im = np.asarray(to_diverging(np.array([[0.5, -1.5], [10, -10]])))
    assert im[1, 0].sum() == 0 and im[1, 1].sum() == 0  # flipped rows: noise row is last
    assert im[0, 0][0] > im[0, 0][2]  # positive = orange
    assert im[0, 1][2] > im[0, 1][0]  # negative = blue


# ------------------------------------------------------------------ detection
def _det(x, y, mjd, obs, snr=10, bands=("D1",)):
    cosd = math.cos(math.radians(24.12))
    return Detection(x, y, 56.75 - x * 3.075 / 3600 / cosd, 24.12 + y * 3.075 / 3600, mjd, snr, 1.0, obs, list(bands))


def test_link_linear_track_and_reject_noise():
    # an asteroid moving 2 px per 0.05 day (~5"/h) seen in 4 exposures, plus random junk
    dets = [_det(10 + 2 * i, 20 + i, 1000 + 0.05 * i, f"o{i}") for i in range(4)]
    dets += [_det(60, 5, 1000.02, "x1"), _det(5, 70, 1000.13, "x2")]
    tracks = link_tracklets(dets, 3.075)
    longest = max(tracks, key=len)
    assert [d.obs_id for d in longest] == ["o0", "o1", "o2", "o3"]
    rate, rms, _ = track_rate(longest)
    assert rms < 0.5
    expected = math.hypot(2, 1) * 3.075 / (0.05 * 24)
    assert abs(rate - expected) / expected < 0.05


def test_remove_static_drops_repeats():
    dets = [_det(10, 10, 1, "a"), _det(10.5, 10, 2, "b"), _det(40, 40, 3, "c")]
    kept = remove_static(dets)
    assert [d.obs_id for d in kept] == ["c"]


def test_merge_simultaneous_combines_bands():
    dets = [_det(10, 10, 1, "a", 5, ["D1"]), _det(10.4, 10.2, 1, "a", 5, ["D2"]), _det(30, 30, 1, "a", 5, ["D3"])]
    m = merge_simultaneous(dets)
    assert len(m) == 2
    two = [d for d in m if len(d.bands) == 2][0]
    assert two.bands == ["D1", "D2"] and abs(two.snr - math.sqrt(50)) < 1e-6


def test_merge_handles_zero_snr():
    dets = [_det(10, 10, 1, "a", 0.0, ["D1"]), _det(10.2, 10, 1, "a", 0.0, ["D2"])]
    assert len(merge_simultaneous(dets)) == 1


# ------------------------------------------------------------------ spectrum
def test_aperture_flux_point_source():
    img = np.zeros((40, 40), np.float32)
    img[20, 20] = 1.0  # 1 MJy/sr in one pixel
    var = np.full_like(img, 1e-4)
    f, e = aperture_flux(img, var, 20, 20)
    omega = (3.075 / 206264.806) ** 2
    assert abs(f - omega * 1e12) / (omega * 1e12) < 1e-6
    assert e > 0


# ------------------------------------------------------------------ known objects
def test_sexagesimal_format_and_parse():
    assert _sexa_ra(56.75) == "03-47-00.00"
    assert _sexa_dec(-0.5) == "-00-30-00.00"
    assert abs(_parse_ra("03:47:41") - 56.92083) < 1e-4
    assert abs(_parse_dec("+24 05'43\"") - 24.09528) < 1e-4
    assert abs(_parse_dec("-00 30'00\"") + 0.5) < 1e-9


def test_horizons_command():
    assert horizons_command("117460 (2005 AM74)") == "117460;"
    assert horizons_command("20412 Josemariamadiedo (1998 QG73)") == "20412;"
    assert horizons_command("(2010 CG121)") == "DES=2010 CG121;"
    assert horizons_command("13P/Olbers") == "DES=13P;CAP;NOFRAG"
    assert horizons_command("C/2018 U1 (Lemmon)") == "DES=C/2018 U1;CAP;NOFRAG"
    assert horizons_command("P/2004 V5-A (LINEAR-Hill)") == "DES=P/2004 V5-A;CAP;NOFRAG"


def test_group_times():
    assert group_times([0.0, 0.2, 2.0, 2.1, 0.5]) == [[0, 1, 4], [2, 3]]


def test_may_enter_field():
    obj = {"ra": 10.0, "dec": 0.0, "ra_rate": 36.0, "dec_rate": 0.0, "err_arcsec": 0, "mjd": 100.0}
    # moves 0.01 deg/h east: reaches RA 10.5 after 50 h
    assert may_enter_field(obj, [100 + 50 / 24], 10.5, 0.0, 0.05)
    assert not may_enter_field(obj, [100.0], 10.5, 0.0, 0.05)
    assert may_enter_field({"name": "x"}, [100.0], 50, 0, 0.05)  # no position -> keep


def test_track_point_in_footprint():
    from pipeline.track import _inside, _parse_polygon

    poly = _parse_polygon("POLYGON ICRS 58.2165 23.8214 61.9394 24.5634 62.5672 21.1279 58.9021 20.3898 58.2165 23.8214")
    assert len(poly) == 5
    assert _inside(poly, 60.4, 22.5)
    assert not _inside(poly, 64.5, 20.3)
    assert _inside(_parse_polygon("POLYGON ICRS 359 -1 1 -1 1 1 359 1"), 0.2, 0.1)  # wraps RA 0
