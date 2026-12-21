"""Draw the theme's background pattern and toggle images into ``assets/theme``.

The pattern is the orange pinwheel swirl: four interlocking spiral arms in deep
orange and light orange with dark green speckles. It is drawn from maths (no
source image), so it can be re-made at any size::

    python scripts/make_theme_assets.py

Run it again only when the theme colours change; the PNG/SVG files are committed.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "theme"

DEEP = np.array([0xD9, 0x4F, 0x00], np.float32)     # deep orange
LIGHT = np.array([0xFF, 0x9A, 0x3C], np.float32)    # light orange
SPECK = np.array([0x0E, 0x3B, 0x16], np.float32)    # dark green speckles


def _smooth_noise(rng: np.random.Generator, h: int, w: int, cell: int) -> np.ndarray:
    """Value noise: a coarse random grid, bilinearly enlarged to h x w (range 0..1)."""
    gh, gw = h // cell + 2, w // cell + 2
    g = rng.random((gh, gw), dtype=np.float32)
    y = np.linspace(0, gh - 1.001, h, dtype=np.float32)
    x = np.linspace(0, gw - 1.001, w, dtype=np.float32)
    y0, x0 = y.astype(int), x.astype(int)
    fy, fx = (y - y0)[:, None], (x - x0)[None, :]
    fy, fx = fy * fy * (3 - 2 * fy), fx * fx * (3 - 2 * fx)
    a = g[y0][:, x0]
    b = g[y0][:, x0 + 1]
    c = g[y0 + 1][:, x0]
    d = g[y0 + 1][:, x0 + 1]
    return a * (1 - fx) * (1 - fy) + b * fx * (1 - fy) + c * (1 - fx) * fy + d * fx * fy


def pattern(w: int = 1600, h: int = 1000, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = w * 0.52, h * 0.48
    dx, dy = (xx - cx) / h, (yy - cy) / h
    # rounded-square distance (p-norm) gives the squarish turns of the reference swirl
    p = 4.0
    r = (np.abs(dx) ** p + np.abs(dy) ** p) ** (1 / p)
    theta = np.arctan2(dy, dx)
    wobble = (_smooth_noise(rng, h, w, 260) - 0.5) * 0.05 + (_smooth_noise(rng, h, w, 14) - 0.5) * 0.004
    arms = 4
    phase = r * 7.0 + arms * theta / (2 * np.pi) + wobble * 7.0
    band = np.sin(phase * 2 * np.pi)
    # soft edge between the two oranges (a few pixels wide)
    t = np.clip(band * 6.0 + 0.5, 0, 1)[..., None]
    img = DEEP * (1 - t) + LIGHT * t
    # speckles: dense in one corner, thin elsewhere, like the reference
    density = _smooth_noise(rng, h, w, 160)
    density = 0.0015 + 0.16 * np.clip((density - 0.62) * 3.0, 0, 1)
    density += 0.22 * np.clip(1 - np.hypot(xx / w, (yy - h * 0.6) / h) * 2.6, 0, 1) ** 1.5
    specks = rng.random((h, w), dtype=np.float32) < density
    grain = _smooth_noise(rng, h, w, 3) > 0.62
    mask = (specks & grain)[..., None]
    img = np.where(mask, SPECK + rng.random((h, w, 1), dtype=np.float32) * 22, img)
    return np.clip(img, 0, 255).astype(np.uint8)


TOGGLE = """<svg xmlns="http://www.w3.org/2000/svg" width="40" height="22" viewBox="0 0 40 22">
<defs>
<linearGradient id="track" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="{t0}"/><stop offset="1" stop-color="{t1}"/></linearGradient>
<radialGradient id="knob" cx="0.4" cy="0.35" r="0.75">
<stop offset="0" stop-color="{k0}"/><stop offset="1" stop-color="{k1}"/></radialGradient>
</defs>
<rect x="1" y="2" width="38" height="18" rx="9" fill="url(#track)" stroke="{stroke}" stroke-width="1"/>
{glow}
<circle cx="{kx}" cy="11" r="7" fill="url(#knob)" stroke="#0b0806" stroke-width="1"/>
<circle cx="{kx}" cy="11" r="2" fill="{dot}"/>
</svg>
"""


def toggles() -> dict[str, str]:
    off = dict(t0="#0f0c0a", t1="#231d19", stroke="#3a2f28", k0="#5a504a", k1="#2c2521", dot="#6b625c", kx=11, glow="")
    on = dict(t0="#B83F00", t1="#FF8A2A", stroke="#FFB070", k0="#4a3f39", k1="#1e1815", dot="#FF9A3C", kx=29,
              glow='<rect x="1" y="2" width="38" height="18" rx="9" fill="none" stroke="#FF9A3C" '
                   'stroke-opacity="0.35" stroke-width="3"/>')
    dis = dict(off, k0="#3a332f", k1="#221c19", dot="#3a332f", stroke="#2a231f")
    dis_on = dict(on, t0="#5a2a10", t1="#6e3a1a", stroke="#6e3a1a", dot="#8a5a3a", glow="")
    return {"toggle_off.svg": TOGGLE.format(**off), "toggle_on.svg": TOGGLE.format(**on),
            "toggle_off_disabled.svg": TOGGLE.format(**dis), "toggle_on_disabled.svg": TOGGLE.format(**dis_on)}


ARROW = """<svg xmlns="http://www.w3.org/2000/svg" width="12" height="8" viewBox="0 0 12 8">
<path d="M1 1.5 L6 6.5 L11 1.5" fill="none" stroke="{c}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
"""
SPIN_UP = """<svg xmlns="http://www.w3.org/2000/svg" width="8" height="5" viewBox="0 0 8 5">
<path d="M0.5 4.5 L4 1 L7.5 4.5" fill="none" stroke="#FF9A3C" stroke-width="1.4"/></svg>
"""
SPIN_DOWN = """<svg xmlns="http://www.w3.org/2000/svg" width="8" height="5" viewBox="0 0 8 5">
<path d="M0.5 0.5 L4 4 L7.5 0.5" fill="none" stroke="#FF9A3C" stroke-width="1.4"/></svg>
"""


def main() -> None:
    from PySide6.QtGui import QImage

    OUT.mkdir(parents=True, exist_ok=True)
    img = np.ascontiguousarray(pattern())
    h, w, _ = img.shape
    QImage(img.data, w, h, w * 3, QImage.Format_RGB888).copy().save(str(OUT / "pattern.png"))
    files = toggles()
    files["arrow_down.svg"] = ARROW.format(c="#FF9A3C")
    files["arrow_down_disabled.svg"] = ARROW.format(c="#5a4c42")
    files["spin_up.svg"] = SPIN_UP
    files["spin_down.svg"] = SPIN_DOWN
    for name, text in files.items():
        (OUT / name).write_text(text, encoding="utf-8")
    print(f"Wrote {len(files) + 1} files to {OUT}")


if __name__ == "__main__":
    main()
