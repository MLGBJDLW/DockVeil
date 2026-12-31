"""Recover fractional icon coverage from Explorer's opaque BGR taskbar capture."""
from __future__ import annotations

from dataclasses import dataclass, fields

import numpy as np


@dataclass(frozen=True)
class IconMatte:
    alpha: np.ndarray
    premul: np.ndarray
    transmission: np.ndarray
    backdrop_weight: np.ndarray
    backdrop_light: np.ndarray
    ink_lift: np.ndarray

    def replace_strip(self, patch: IconMatte, vertical: bool, start: int, end: int, offset: int):
        # Existing frames may still be on screen. Never modify their arrays.
        axis = -2 if vertical else -1
        planes = {}
        for field in fields(self):
            out = getattr(self, field.name).copy()
            source = getattr(patch, field.name)
            out.swapaxes(axis, 0)[start:end] = source.swapaxes(axis, 0)[offset:offset+end-start]
            planes[field.name] = out
        return IconMatte(**planes)


def _peak(a: np.ndarray, step: int = 1) -> np.ndarray:
    """Separable local maximum used to estimate solid paint, never blur the source."""
    x = a.copy()
    np.maximum(x[:, step:], a[:, :-step], out=x[:, step:])
    np.maximum(x[:, :-step], a[:, step:], out=x[:, :-step])
    y = x.copy()
    np.maximum(y[step:], x[:-step], out=y[step:])
    np.maximum(y[:-step], x[step:], out=y[:-step])
    return y


def _close(a: np.ndarray) -> np.ndarray:
    """Fill small gaps using 5x5 grayscale closing."""
    expanded = _peak(_peak(a))
    return -_peak(_peak(-expanded))


def extract_icons(raw: np.ndarray, vertical: bool, bounds: tuple[int, int, int, int],
                  previous: IconMatte | None = None, old_pixels: np.ndarray | None = None) -> IconMatte | None:
    """Bounds are the intersection with the observed XAML bridge, in capsule pixels."""
    x, y, w, h = bounds
    if min(w, h) < 8:
        return None
    roi = raw[y:y+h, x:x+w, :3]
    # PrintWindow fills pixels outside SetWindowRgn with black during a curtain
    # reveal. Sample just inside the painted strip, excluding both end cushions.
    strip = roi if vertical else roi.transpose(1, 0, 2)
    painted = np.flatnonzero(strip[..., 1].any(axis=0))
    if len(painted) < 4:
        return None
    sample = strip[:, painted[[0, 1, -2, -1]]].reshape(-1, 3)
    bg = np.median(sample, axis=0).astype(np.float32)
    # Hover transitions and clock updates usually touch a short strip. Keep
    # enough context for the 7x7 closing (radius 3 twice) and 1px shadow.
    if previous is not None and old_pixels is not None and raw.shape == old_pixels.shape:
        before = old_pixels[y:y+h, x:x+w, :3]
        before = before if vertical else before.transpose(1, 0, 2)
        if np.array_equal(strip[:, :2], before[:, :2]) and np.array_equal(strip[:, -2:], before[:, -2:]):
            changed = raw.view(np.uint32)[..., 0] != old_pixels.view(np.uint32)[..., 0]
            rows = np.flatnonzero(changed.any(axis=1 if vertical else 0))
            span = raw.shape[0 if vertical else 1]
            if not len(rows):
                return previous
            start, end = max(0, int(rows[0])-7), min(span, int(rows[-1])+8)
            lo, hi = max(0, start-7), min(span, end+7)
            if hi - lo < span * .75:
                if vertical:
                    view = raw[lo:hi]
                    rect = (x, max(0, y-lo), w, min(hi, y+h) - max(lo, y))
                else:
                    view = raw[:, lo:hi]
                    rect = (max(0, x-lo), y, min(hi, x+w) - max(lo, x), h)
                if min(rect[2:]) >= 8:
                    patch = _unmix(view, vertical, rect, bg)
                    if patch is not None:
                        return previous.replace_strip(patch, vertical, start, end, start-lo)
    return _unmix(raw, vertical, bounds, bg)


def _unmix(raw, vertical, bounds, bg):
    x, y, w, h = bounds
    roi = raw[y:y+h, x:x+w, :3]
    bgr = np.ascontiguousarray(roi.transpose(2, 0, 1), dtype=np.float32)
    db, dg, dr = bgr - bg[:, None, None]
    high = np.maximum(np.maximum(db, dg), dr)
    low = np.minimum(np.minimum(db, dg), dr)
    dist = np.maximum(high, -low)
    gray = float(bg.mean())
    # An empty, possibly dithered, slab is not a usable capture. Connected
    # black pixels at the cut edge are outside the HRGN, not black text.
    if gray > 8:
        black = (bgr[0] == 0) & (bgr[1] == 0) & (bgr[2] == 0)
        across = black if vertical else black.T
        cut = (np.logical_and.accumulate(across, axis=1)
               | np.logical_and.accumulate(across[:, ::-1], axis=1)[:, ::-1])
        outside = cut if vertical else cut.T
        dist[outside] = 0
    if np.count_nonzero(dist > 12) < 4:
        return None

    # For neutral strokes estimate coverage against dark/light ink. A narrow
    # fixed chroma key turns even 12% coverage into an opaque gray edge.
    stroke = np.where(high > -low, np.float32(max(20., (255 - gray) * .90)),
                      np.float32(max(20., gray * .90)))
    # Preserve the light plate behind a dark logo (or vice versa in dark
    # mode). Closing over narrow gaps only affects the backing, not glyph AA.
    plate = low if gray >= 128 else -high
    expanded = _peak(_peak(plate), 2)
    filled = -_peak(_peak(-expanded), 2)
    backing = .88 * np.clip((filled - 4) / 12, 0, 1)
    if gray < 128:
        # Dark themes also use a lightly brightened hover plate. Require a
        # broad, neutral patch so this never promotes a thin text edge.
        tile = np.clip((low - 5) / 16, 0, 1) * np.clip((54 - high) / 10, 0, 1)
        tile *= np.clip((9 - _peak(high) - _peak(-low)) / 4, 0, 1)
        tile = -_close(-tile)
        np.maximum(backing, .85 * tile, out=backing)
    contrast = _peak(dist)
    neutral = np.minimum(1, dist / stroke)
    # A saturated edge and its nearest solid neighbour share the same hue.
    # Also enforce the minimum alpha that keeps every unmixed channel in gamut.
    color_weight = np.clip((high - low - 2) / 12, 0, 1)
    color = dist / np.maximum(contrast, 1)
    coverage = neutral + color_weight * (color - neutral)
    for diff, base in zip((db, dg, dr), bg):
        np.maximum(coverage, diff / max(1., 255 - base), out=coverage)
        np.maximum(coverage, -diff / max(1., base), out=coverage)
    # Reject XAML's +/-3 levels of noise smoothly without expanding contours.
    gate = np.clip((dist - 3) / 5, 0, 1)
    coverage = backing + (1 - backing) * coverage * gate
    # Pale pixels *between* solid colors are often part of the logo itself
    # (a white divider, for example), rather than translucent outer edges.
    core = np.clip((high - low - 32) / 40, 0, 1) * np.clip((color - .87) / .10, 0, 1)
    interior = _close(core)
    np.maximum(coverage, interior, out=coverage)
    if gray > 8:
        coverage[outside] = 0
    np.clip(coverage, 0, 1, out=coverage)

    # Work in premultiplied color: C - (1 - a) * slab. No division of
    # small alpha values and no repeated color spill removal on each frame.
    alpha = np.zeros(raw.shape[:2], np.float32)
    alpha[y:y+h, x:x+w] = coverage
    premul = np.zeros((3, *alpha.shape), np.float32)
    paint = premul[:, y:y+h, x:x+w]
    paint[:] = bgr - (1 - coverage) * bg[:, None, None]
    np.maximum(paint, 0, out=paint)
    np.minimum(paint, coverage * 255, out=paint)
    light = .114 * premul[0] + .587 * premul[1] + .299 * premul[2]
    ink = np.clip((86 - light / np.maximum(alpha, 1e-4)) / 42, 0, 1)
    ink[y:y+h, x:x+w] *= (1 - color_weight) * np.clip((_peak(-high) - 64) / 48, 0, 1)
    if gray >= 128:
        ink[y:y+h, x:x+w] *= np.clip(1 - backing * 1.25, 0, 1)
    ink[alpha == 0] = 0
    transmission = 1 - alpha
    transmission[1:, 1:] *= 1 - alpha[:-1, :-1] * .42
    return IconMatte(alpha, premul, transmission, 1 - alpha * (1 - ink),
                     light * (1 - ink), (250 * alpha - premul) * ink)
