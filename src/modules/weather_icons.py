#!/usr/bin/python
# -*- coding:utf-8 -*-
"""
weather_icons.py
----------------
Tiny weather icons drawn with Pillow primitives (no image files), crisp on a
1-bit e-ink panel. All icons are drawn inside a square of side `size` centred
on (cx, cy).

    draw_icon(draw, "rain", cx, cy, size=40, fill=0, bg=255, is_day=True, phase=None)

kind is one of: clear, partly, cloud, fog, drizzle, rain, snow, thunder
(see weather_client.describe()). `bg` must be the colour behind the icon (the
moon and the lightning bolt are cut out in it).

Animation is two-state: phase=None draws the still icon, and any int toggles
between two poses (phase % 2) -- call it with the current second and the icon
flips once a second:
    rain / drizzle / snow   neighbouring drops (flakes) swap high and low
    thunder                 the bolt switches on and off
    clear / partly (day)    the sun's rays swap between two angles
    clear / partly (night)  sparkles around the moon swap between two sets of spots
    cloud (overcast)        two clouds drift diagonally, one up and one down, then swap
    partly                  the cloud drifts a little left and right
    fog                     the lines shift sideways and back
Every weather state animates.
"""

import math


def _circle(draw, x, y, r, fill):
    draw.ellipse([(x - r, y - r), (x + r, y + r)], fill=fill)


def _sun(draw, cx, cy, size, fill, bg, phase=None):
    r = size * 0.19
    _circle(draw, cx, cy, r, fill)
    twist = math.pi / 8 if (phase is not None and phase % 2) else 0.0   # half a ray step
    for k in range(8):
        a = math.pi / 4 * k + twist
        draw.line([(cx + math.cos(a) * r * 1.5, cy + math.sin(a) * r * 1.5),
                   (cx + math.cos(a) * r * 2.2, cy + math.sin(a) * r * 2.2)],
                  fill=fill, width=max(2, int(size / 18)))


def _sparkle(draw, x, y, r, fill):
    """A small four-point star."""
    k = 0.28 * r
    draw.polygon([(x, y - r), (x + k, y - k), (x + r, y), (x + k, y + k),
                  (x, y + r), (x - k, y + k), (x - r, y), (x - k, y - k)], fill=fill)


# Where the stars sit around a moon, as fractions of its size. Two sets: the icon
# shows set 0 or set 1, so the stars appear to twinkle.
_STAR_SETS = (((0.36, -0.30), (-0.36, 0.30)),
              ((0.42, 0.10), (-0.30, -0.38)))


def _moon(draw, cx, cy, size, fill, bg, phase=None):
    r = size * 0.32
    _circle(draw, cx, cy, r, fill)
    _circle(draw, cx + r * 0.55, cy - r * 0.35, r * 0.85, bg)   # bite out of it
    if phase is not None:
        for dx, dy in _STAR_SETS[phase % 2]:
            _sparkle(draw, cx + dx * size, cy + dy * size, 0.075 * size, fill)


def _cloud(draw, cx, cy, size, fill):
    s = size
    _circle(draw, cx - 0.22 * s, cy + 0.04 * s, 0.17 * s, fill)
    _circle(draw, cx - 0.02 * s, cy - 0.08 * s, 0.23 * s, fill)
    _circle(draw, cx + 0.24 * s, cy + 0.05 * s, 0.16 * s, fill)
    draw.rectangle([(cx - 0.22 * s, cy + 0.02 * s), (cx + 0.24 * s, cy + 0.21 * s)], fill=fill)


def _two_clouds(draw, cx, cy, s, fill, bg, phase=None):
    """Overcast: a big cloud behind a smaller one in front, drifting along a diagonal
    in opposite directions: while one slides up and to the right the other slides down
    and to the left, then they swap. phase=None draws them at rest."""
    step = 0.05 * s
    dx = dy = 0.0
    if phase is not None:
        sign = 1 if phase % 2 == 0 else -1
        dx, dy = sign * step, -sign * step                 # the up-right direction
    # back cloud (larger, upper left) moves with +d; front cloud (smaller, lower right) with -d
    _cloud(draw, cx - 0.13 * s + dx, cy - 0.04 * s + dy, s * 0.80, fill)
    _cloud(draw, cx + 0.12 * s - dx, cy + 0.16 * s - dy, s * 0.76, bg)     # knock-out ring
    _cloud(draw, cx + 0.12 * s - dx, cy + 0.16 * s - dy, s * 0.66, fill)


def _swing(i, phase, amount):
    """Vertical offset for item i: +amount or -amount, neighbours opposite, and
    everything swapping when the phase flips. 0 for the still icon."""
    if phase is None:
        return 0.0
    return amount if (phase + i) % 2 == 0 else -amount


def draw_icon(draw, kind, cx, cy, size, fill=0, bg=255, is_day=True, phase=None):
    s = size
    w = max(2, int(s / 16))

    if kind == "clear":
        if is_day:
            _sun(draw, cx, cy, s, fill, bg, phase)
        else:
            _moon(draw, cx, cy, s, fill, bg, phase)

    elif kind == "partly":
        # small sun/moon peeking out behind a cloud that drifts a little
        drift = 0.0 if phase is None else (0.03 * s if phase % 2 == 0 else -0.03 * s)
        if is_day:
            _sun(draw, cx - 0.17 * s, cy - 0.15 * s, s * 0.62, fill, bg, phase)
        else:
            _moon(draw, cx - 0.17 * s, cy - 0.15 * s, s * 0.62, fill, bg, phase)
        _cloud(draw, cx + 0.06 * s + drift, cy + 0.12 * s, s * 0.82, bg)       # knock-out ring
        _cloud(draw, cx + 0.06 * s + drift, cy + 0.12 * s, s * 0.74, fill)

    elif kind == "cloud":
        _two_clouds(draw, cx, cy, s, fill, bg, phase)

    elif kind == "fog":
        for i, (dx, half) in enumerate([(0.0, 0.34), (0.06, 0.28), (-0.04, 0.34)]):
            y = cy - 0.2 * s + i * 0.2 * s
            if phase is not None:                       # lines drift apart and back
                dx += 0.05 if (phase + i) % 2 == 0 else -0.05
            draw.line([(cx + dx * s - half * s, y), (cx + dx * s + half * s, y)], fill=fill, width=w + 1)

    elif kind in ("drizzle", "rain"):
        _cloud(draw, cx, cy - 0.16 * s, s * 0.9, fill)
        n = 2 if kind == "drizzle" else 3
        for i in range(n):
            x = cx + (i - (n - 1) / 2) * 0.22 * s
            dy = _swing(i, phase, 0.05 * s)            # one drop up, its neighbour down
            draw.line([(x + 0.04 * s, cy + 0.18 * s + dy), (x - 0.04 * s, cy + 0.34 * s + dy)],
                      fill=fill, width=w + (1 if kind == "rain" else 0))

    elif kind == "snow":
        _cloud(draw, cx, cy - 0.16 * s, s * 0.9, fill)
        for i in range(3):
            x = cx + (i - 1) * 0.22 * s
            y = cy + 0.28 * s + _swing(i, phase, 0.05 * s)
            _circle(draw, x, y, max(2, s * 0.04), fill)
            draw.line([(x - s * 0.06, y), (x + s * 0.06, y)], fill=fill, width=1)
            draw.line([(x, y - s * 0.06), (x, y + s * 0.06)], fill=fill, width=1)

    elif kind == "thunder":
        _cloud(draw, cx, cy - 0.16 * s, s * 0.9, fill)
        bolt = [(cx + 0.06 * s, cy + 0.06 * s), (cx - 0.08 * s, cy + 0.22 * s),
                (cx + 0.0, cy + 0.22 * s), (cx - 0.06 * s, cy + 0.38 * s),
                (cx + 0.1 * s, cy + 0.18 * s), (cx + 0.02 * s, cy + 0.18 * s)]
        if phase is None or phase % 2 == 0:             # flashes: on, off, on, off
            draw.polygon(bolt, fill=bg)
            draw.polygon(bolt, outline=fill)

    else:  # unknown -> generic overcast
        _two_clouds(draw, cx, cy, s, fill, bg, phase)
