#!/usr/bin/python
# -*- coding:utf-8 -*-
"""
weather_icons.py
----------------
Tiny weather icons drawn with Pillow primitives (no image files), crisp on a
1-bit e-ink panel. All icons are drawn inside a square of side `size` centred
on (cx, cy).

    draw_icon(draw, "rain", cx, cy, size=40, fill=0, bg=255, is_day=True)

kind is one of: clear, partly, cloud, fog, drizzle, rain, snow, thunder
(see weather_client.describe()). `bg` must be the colour behind the icon (the
moon and the lightning bolt are cut out in it).
"""

import math


def _circle(draw, x, y, r, fill):
    draw.ellipse([(x - r, y - r), (x + r, y + r)], fill=fill)


def _sun(draw, cx, cy, size, fill, bg):
    r = size * 0.19
    _circle(draw, cx, cy, r, fill)
    for k in range(8):
        a = math.pi / 4 * k
        draw.line([(cx + math.cos(a) * r * 1.5, cy + math.sin(a) * r * 1.5),
                   (cx + math.cos(a) * r * 2.2, cy + math.sin(a) * r * 2.2)],
                  fill=fill, width=max(2, int(size / 18)))


def _moon(draw, cx, cy, size, fill, bg):
    r = size * 0.32
    _circle(draw, cx, cy, r, fill)
    _circle(draw, cx + r * 0.55, cy - r * 0.35, r * 0.85, bg)   # bite out of it


def _cloud(draw, cx, cy, size, fill):
    s = size
    _circle(draw, cx - 0.22 * s, cy + 0.04 * s, 0.17 * s, fill)
    _circle(draw, cx - 0.02 * s, cy - 0.08 * s, 0.23 * s, fill)
    _circle(draw, cx + 0.24 * s, cy + 0.05 * s, 0.16 * s, fill)
    draw.rectangle([(cx - 0.22 * s, cy + 0.02 * s), (cx + 0.24 * s, cy + 0.21 * s)], fill=fill)


PHASES = 4   # frames in the rain/snow/lightning loop


def _fall(i, phase, top, bottom, length):
    """Top y of falling item i at this phase: it moves down one step per frame
    and wraps to the top; neighbours are one step apart so they don't move in sync."""
    span = bottom - top - length
    return top + ((phase + i) % PHASES) / (PHASES - 1) * span


def draw_icon(draw, kind, cx, cy, size, fill=0, bg=255, is_day=True, phase=None):
    """phase=None draws the still icon. An int (0..3, normally the current second
    mod 4) animates rain/drizzle (falling drops), snow (drifting flakes) and
    thunder (flickering bolt); other icons ignore it."""
    s = size
    w = max(2, int(s / 16))

    if kind == "clear":
        (_sun if is_day else _moon)(draw, cx, cy, s, fill, bg)

    elif kind == "partly":
        # small sun/moon peeking out behind a cloud
        (_sun if is_day else _moon)(draw, cx - 0.17 * s, cy - 0.15 * s, s * 0.62, fill, bg)
        _cloud(draw, cx + 0.06 * s, cy + 0.12 * s, s * 0.82, bg)       # knock-out ring
        _cloud(draw, cx + 0.06 * s, cy + 0.12 * s, s * 0.74, fill)

    elif kind == "cloud":
        _cloud(draw, cx, cy - 0.04 * s, s * 0.95, fill)

    elif kind == "fog":
        for i, (dx, half) in enumerate([(0.0, 0.34), (0.06, 0.28), (-0.04, 0.34)]):
            y = cy - 0.2 * s + i * 0.2 * s
            draw.line([(cx + dx * s - half * s, y), (cx + dx * s + half * s, y)], fill=fill, width=w + 1)

    elif kind in ("drizzle", "rain"):
        _cloud(draw, cx, cy - 0.16 * s, s * 0.9, fill)
        n = 2 if kind == "drizzle" else 3
        for i in range(n):
            x = cx + (i - (n - 1) / 2) * 0.22 * s
            if phase is None:
                y0, y1 = cy + 0.18 * s, cy + 0.34 * s
            else:   # fall through the gap under the cloud, wrapping round
                y0 = _fall(i, phase, cy + 0.14 * s, cy + 0.46 * s, 0.14 * s)
                y1 = y0 + 0.14 * s
            draw.line([(x + 0.04 * s, y0), (x - 0.04 * s, y1)],
                      fill=fill, width=w + (1 if kind == "rain" else 0))

    elif kind == "snow":
        _cloud(draw, cx, cy - 0.16 * s, s * 0.9, fill)
        for i in range(3):
            x = cx + (i - 1) * 0.22 * s
            y = cy + 0.28 * s
            if phase is not None:   # drift down, swaying side to side
                y = _fall(i, phase, cy + 0.14 * s, cy + 0.46 * s, 0.1 * s) + 0.05 * s
                x += (0.04 * s) * (1 if (phase + i) % 2 else -1)
            _circle(draw, x, y, max(2, s * 0.04), fill)
            draw.line([(x - s * 0.06, y), (x + s * 0.06, y)], fill=fill, width=1)
            draw.line([(x, y - s * 0.06), (x, y + s * 0.06)], fill=fill, width=1)

    elif kind == "thunder":
        _cloud(draw, cx, cy - 0.16 * s, s * 0.9, fill)
        bolt = [(cx + 0.06 * s, cy + 0.06 * s), (cx - 0.08 * s, cy + 0.22 * s),
                (cx + 0.0, cy + 0.22 * s), (cx - 0.06 * s, cy + 0.38 * s),
                (cx + 0.1 * s, cy + 0.18 * s), (cx + 0.02 * s, cy + 0.18 * s)]
        if phase is None or phase % PHASES in (0, 1):   # flickers: on, on, off, off
            draw.polygon(bolt, fill=bg)
            draw.polygon(bolt, outline=fill)

    else:  # unknown -> generic cloud
        _cloud(draw, cx, cy, s * 0.95, fill)
