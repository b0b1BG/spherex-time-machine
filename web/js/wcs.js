// Gnomonic (TAN) projection matching the pipeline's field grid (align.py).
// Pixel coordinates here are *image* coordinates: (0,0) = top-left pixel centre,
// because rendered images are flipped vertically so north is up.

const D2R = Math.PI / 180;

export class TanWCS {
  constructor(g) {
    this.crval = g.crval;
    this.crpix = g.crpix;
    this.cd = g.cd;
    this.nx = g.naxis[0];
    this.ny = g.naxis[1];
    this.flipY = g.flip_y !== false;
    const [[a, b], [c, d]] = this.cd;
    const det = a * d - b * c;
    this.inv = [[d / det, -b / det], [-c / det, a / det]];
  }

  // image pixel (0-based, top-left origin) -> [ra, dec] degrees
  pixToWorld(px, py) {
    const fy = this.flipY ? this.ny - 1 - py : py;
    const dx = px + 1 - this.crpix[0];
    const dy = fy + 1 - this.crpix[1];
    const xi = (this.cd[0][0] * dx + this.cd[0][1] * dy) * D2R;
    const eta = (this.cd[1][0] * dx + this.cd[1][1] * dy) * D2R;
    const ra0 = this.crval[0] * D2R;
    const dec0 = this.crval[1] * D2R;
    const den = Math.cos(dec0) - eta * Math.sin(dec0);
    const ra = ra0 + Math.atan2(xi, den);
    const dec = Math.atan2(Math.sin(dec0) + eta * Math.cos(dec0), Math.hypot(xi, den));
    return [((ra / D2R) % 360 + 360) % 360, dec / D2R];
  }

  // [ra, dec] degrees -> image pixel (0-based, top-left origin)
  worldToPix(ra, dec) {
    const r = ra * D2R, d = dec * D2R;
    const ra0 = this.crval[0] * D2R, dec0 = this.crval[1] * D2R;
    const cosc = Math.sin(dec0) * Math.sin(d) + Math.cos(dec0) * Math.cos(d) * Math.cos(r - ra0);
    const xi = (Math.cos(d) * Math.sin(r - ra0)) / cosc / D2R;
    const eta = (Math.cos(dec0) * Math.sin(d) - Math.sin(dec0) * Math.cos(d) * Math.cos(r - ra0)) / cosc / D2R;
    const dx = this.inv[0][0] * xi + this.inv[0][1] * eta;
    const dy = this.inv[1][0] * xi + this.inv[1][1] * eta;
    const px = dx + this.crpix[0] - 1;
    const fy = dy + this.crpix[1] - 1;
    return [px, this.flipY ? this.ny - 1 - fy : fy];
  }
}

export function fmtRA(deg) {
  const h = (((deg % 360) + 360) % 360) / 15;
  const hh = Math.floor(h), m = (h - hh) * 60, mm = Math.floor(m), ss = (m - mm) * 60;
  return `${String(hh).padStart(2, "0")}h${String(mm).padStart(2, "0")}m${ss.toFixed(1).padStart(4, "0")}s`;
}

export function fmtDec(deg) {
  const s = deg < 0 ? "−" : "+";
  const a = Math.abs(deg), dd = Math.floor(a), m = (a - dd) * 60, mm = Math.floor(m), ss = (m - mm) * 60;
  return `${s}${String(dd).padStart(2, "0")}°${String(mm).padStart(2, "0")}′${ss.toFixed(0).padStart(2, "0")}″`;
}

// Parse "56.75 24.12", "03:47:00 +24:07:00", "3h47m +24d07m" -> [ra, dec] or null
export function parseCoords(text) {
  const t = text.trim().replace(/,/g, " ");
  const dec2 = t.match(/^(-?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)$/);
  if (dec2) {
    const ra = parseFloat(dec2[1]), dec = parseFloat(dec2[2]);
    if (ra >= 0 && ra < 360 && dec >= -90 && dec <= 90) return [ra, dec];
    return null;
  }
  const sx = t.match(/^(\d{1,2})[h: ]\s*(\d{1,2})[m: ]\s*(\d{1,2}(?:\.\d+)?)s?\s+([+-−]?)(\d{1,2})[d°: ]\s*(\d{1,2})['′m: ]\s*(\d{1,2}(?:\.\d+)?)?/i);
  if (sx) {
    const ra = 15 * (+sx[1] + sx[2] / 60 + sx[3] / 3600);
    const sign = sx[4] === "-" || sx[4] === "−" ? -1 : 1;
    const dec = sign * (+sx[5] + sx[6] / 60 + (sx[7] ? +sx[7] : 0) / 3600);
    if (ra < 360 && Math.abs(dec) <= 90) return [ra, dec];
  }
  return null;
}
