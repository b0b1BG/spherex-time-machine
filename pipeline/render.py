"""Turn float images into web-ready 8-bit images.

The golden rule: one stretch per field+band, computed once from a reference
stack and applied to every frame. Per-frame stretches create fake flicker.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class Stretch:
    vmin: float
    vmax: float
    soft: float  # asinh softening as a fraction of (vmax - vmin)

    def apply(self, img: np.ndarray) -> np.ndarray:
        x = (img - self.vmin) / max(self.vmax - self.vmin, 1e-12)
        x = np.arcsinh(np.clip(x, 0, None) / self.soft) / np.arcsinh(1 / self.soft)
        return np.clip(np.nan_to_num(x, nan=0.0), 0, 1)

    def to_json(self) -> dict:
        return {"vmin": self.vmin, "vmax": self.vmax, "soft": self.soft, "kind": "asinh"}


def stretch_from(ref: np.ndarray, lo_pct: float = 5, hi_pct: float = 99.8, soft: float = 0.05) -> Stretch:
    v = ref[np.isfinite(ref)]
    if v.size == 0:
        return Stretch(0.0, 1.0, soft)
    lo, hi = np.percentile(v, [lo_pct, hi_pct])
    # Never let the sky sit exactly at black: start a little below the sky level.
    med = float(np.median(v))
    mad = float(1.4826 * np.median(np.abs(v - med))) or 1e-3
    lo = min(float(lo), med - 2 * mad)
    if hi <= lo:
        hi = lo + 1
    return Stretch(float(lo), float(hi), soft)


def _flip(a: np.ndarray) -> np.ndarray:
    # FITS row 0 is the bottom (south); images are drawn top-down.
    return a[::-1]


def fill_holes(img: np.ndarray) -> np.ndarray:
    """Display only: fill enclosed NaN holes with the nearest valid pixel.

    Saturated star cores (flagged) get the bright value of their rim; isolated
    flagged pixels (cosmic rays, hot pixels) get the local sky, so neither shows up
    as a black or white blotch. Holes touching the field edge (off-detector) stay NaN.
    The science arrays keep their NaNs.
    """
    from scipy import ndimage

    bad = ~np.isfinite(img)
    if not bad.any() or bad.all():
        return img
    enclosed = ndimage.binary_fill_holes(~bad) & bad
    if not enclosed.any():
        return img
    _, (iy, ix) = ndimage.distance_transform_edt(bad, return_indices=True)
    out = img.copy()
    out[enclosed] = img[iy[enclosed], ix[enclosed]]
    return out


def to_gray(img: np.ndarray, s: Stretch) -> Image.Image:
    x = s.apply(fill_holes(img))
    return Image.fromarray(_flip((x * 255).astype(np.uint8)), "L")


# Diverging, colour-blind safe: blue (fainter) <- black -> orange (brighter).
_NEG = np.array([0.25, 0.55, 1.0])
_POS = np.array([1.0, 0.6, 0.1])


def to_diverging(sig: np.ndarray, limit: float = 8.0, floor: float = 2.0) -> Image.Image:
    """Significance map -> RGB. |sig| < floor is black so noise doesn't look like signal."""
    v = np.nan_to_num(sig, nan=0.0)
    x = np.sign(v) * np.clip((np.abs(v) - floor) / (limit - floor), 0, 1)
    mag = np.sqrt(np.abs(x))[..., None]
    rgb = np.where(x[..., None] >= 0, mag * _POS, mag * _NEG)
    return Image.fromarray(_flip((rgb * 255).astype(np.uint8)), "RGB")


TIME_PALETTES = {
    # 3 epochs -> R, G, B: static = white/grey, movers = coloured dots.
    "rgb": [np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0])],
    # Colour-blind safe 2-colour version (first vs last epoch): blue + orange = white.
    "cb": [np.array([0.0, 0.45, 1.0]), np.array([1.0, 0.55, 0.0])],
}


def to_timecolour(frames: list[np.ndarray], s: Stretch, palette: str = "rgb") -> Image.Image:
    cols = TIME_PALETTES[palette]
    if palette == "cb":
        frames = [frames[0], frames[-1]]
    else:
        frames = frames[: len(cols)]
        cols = cols[: len(frames)]
    acc = np.zeros(frames[0].shape + (3,), np.float32)
    for f, c in zip(frames, cols, strict=True):
        acc += s.apply(fill_holes(f))[..., None] * c
    if palette == "rgb" and len(frames) == 2:
        # R = epoch 1, G+B (cyan) = epoch 2 so static stays white.
        acc[..., 2] = acc[..., 1]
    return Image.fromarray(_flip((np.clip(acc, 0, 1) * 255).astype(np.uint8)), "RGB")


def save_webp(im: Image.Image, path: Path, lossless: bool = False) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "WEBP", quality=90, lossless=lossless, method=4)
    return path.name


def save_png(im: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "PNG", optimize=True)


def save_gif(frames: list[Image.Image], path: Path, ms: int = 600, scale: int = 2, labels: list[str] | None = None) -> None:
    from PIL import ImageDraw

    out = []
    for i, f in enumerate(frames):
        g = f.convert("RGB").resize((f.width * scale, f.height * scale), Image.NEAREST)
        if labels:
            ImageDraw.Draw(g).text((6, 6), labels[i], fill=(255, 255, 255))
        out.append(g)
    path.parent.mkdir(parents=True, exist_ok=True)
    out[0].save(path, save_all=True, append_images=out[1:], duration=ms, loop=0, optimize=True)
