#!/usr/bin/python
# -*- coding:utf-8 -*-
"""
run.py
------
Main entry point for the home monitor.
Renders the dashboard to the e-ink display and refreshes every 60 seconds,
using a fast partial refresh. Every 10 minutes (FULL_REFRESH_EVERY cycles) it
instead does a full refresh, which clears the ghosting partial refreshes
leave behind over time.

Usage:
    python src/run.py            # run forever, driving the physical display
    python src/run.py --preview  # render once, save dashboard_preview.png, exit

Stop with Ctrl+C — the display will be put to sleep cleanly.
"""

import json
import logging
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from PIL import ImageDraw

sys.path.insert(0, str(Path(__file__).parent / "modules"))

from screen_renderer import ScreenRenderer, DISPLAY_WIDTH, DISPLAY_HEIGHT
from tfl_client import TflClient
from weather_client import WeatherClient, describe
from weather_icons import draw_icon

REPO_ROOT = Path(__file__).parent.parent
STATUS_PATH = REPO_ROOT / "status.json"
TUNNEL_URL_PATH = REPO_ROOT / "tunnel_url.txt"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)

REFRESH_INTERVAL = 60  # seconds between display updates (every update is a full refresh)
FULL_REFRESH_EVERY = 1  # every update is a full refresh, then the panel sleeps

# ── Layout constants ───────────────────────────────────────────────────────────
BLACK      = 0
WHITE      = 255
LIGHT_GREY = 200
MID_GREY   = 120

PADDING  = 15
ROW_H    = 40
HEADER_H = 110
FOOTER_H = 28

# Body below the header. Trains take the whole left column; the right column is
# split into two quadrants: (row, col), 0 = top/left.
BODY_TOP    = HEADER_H + 12
BODY_BOTTOM = DISPLAY_HEIGHT - FOOTER_H - 4
WEATHER_QUADRANT = (0, 1)   # top-right
STATUS_QUADRANT  = (1, 1)   # bottom-right


def quadrant(row, col):
    """(left, top, right, bottom) of one quadrant of the body area."""
    mid_y = (BODY_TOP + BODY_BOTTOM) // 2
    left, right = ((PADDING, DISPLAY_WIDTH // 2 - PADDING),
                   (DISPLAY_WIDTH // 2 + PADDING, DISPLAY_WIDTH - PADDING))[col]
    top, bottom = ((BODY_TOP, mid_y - 2), (mid_y + 2, BODY_BOTTOM))[row]
    return left, top, right, bottom

TRAIN_WIDTH = DISPLAY_WIDTH // 2  # train widget only occupies the left half

COL_DEST = PADDING
COL_LINE = 160
COL_PLAT = 240
COL_MINS = 300


_font_cache = {}


def _font(renderer, size):
    """Load each font size from disk once, not on every refresh."""
    if size not in _font_cache:
        _font_cache[size] = renderer.get_font(size)
    return _font_cache[size]


def _centered(draw, text, font, cx, y, fill):
    draw.text((cx - draw.textlength(text, font=font) / 2, y), text, font=font, fill=fill)


def draw_header(draw, renderer, forecast):
    """Black header, three unequal sections (no dividers):
    clock | date (weekday over date) | current weather (icon, temp, description)."""
    draw.rectangle([(0, 0), (DISPLAY_WIDTH, HEADER_H)], fill=BLACK)
    now = time.localtime()
    font_clock = _font(renderer, 80)

    # Clock, left. Its width is measured on a fixed string so the other
    # sections don't shift from one refresh to the next.
    draw.text((PADDING, 10), time.strftime("%H:%M:%S", now), font=font_clock, fill=WHITE)
    clock_right = PADDING + draw.textlength("00:00:00", font=font_clock)

    # Weather, right-aligned.
    if forecast is None:
        font_na = _font(renderer, 16)
        text = "Weather unavailable"
        w = draw.textlength(text, font=font_na)
        draw.text((DISPLAY_WIDTH - PADDING - w, 46), text, font=font_na, fill=MID_GREY)
        weather_left = DISPLAY_WIDTH - PADDING - w
    else:
        font_temp, font_small = _font(renderer, 60), _font(renderer, 16)
        kind, desc = describe(forecast.code)
        temp_str = f"{round(forecast.temp)}°"
        hl_str = f"H {round(forecast.high)}°  L {round(forecast.low)}°"
        icon_size, gap = 76, 10
        text_w = max(draw.textlength(temp_str, font=font_temp),
                     draw.textlength(desc, font=font_small),
                     draw.textlength(hl_str, font=font_small))
        weather_left = DISPLAY_WIDTH - PADDING - (icon_size + gap + text_w)
        draw_icon(draw, kind, weather_left + icon_size / 2, HEADER_H / 2, icon_size,
                  fill=WHITE, bg=BLACK, is_day=forecast.is_day)
        tx = weather_left + icon_size + gap
        draw.text((tx, 0), temp_str, font=font_temp, fill=WHITE)
        draw.text((tx, 68), desc, font=font_small, fill=WHITE)
        draw.text((tx, 88), hl_str, font=font_small, fill=WHITE)

    # Date, centred in the space between the clock and the weather.
    cx = (clock_right + weather_left) / 2
    _centered(draw, time.strftime("%A", now), _font(renderer, 36), cx, 16, WHITE)
    _centered(draw, time.strftime("%d %B %Y", now).lstrip("0"), _font(renderer, 24), cx, 64, WHITE)


def draw_widget_title(draw, text, font, left, right, y, aside=None, aside_font=None):
    """The title style shared by every widget: 20 px text, black rule beneath.
    `aside` is optional small grey text right-aligned on the title row.
    Returns the y where the widget's content starts."""
    draw.text((left, y), text, font=font, fill=BLACK)
    if aside:
        draw.text((right - draw.textlength(aside, font=aside_font), y + 4), aside,
                  font=aside_font, fill=MID_GREY)
    y += 36
    draw.line([(left, y), (right, y)], fill=BLACK, width=2)
    return y + 6


def wrap_text(draw, text, font, max_width):
    """Greedily word-wrap text to max_width, hard-breaking any single word
    (e.g. a long URL) that doesn't fit on its own."""
    lines = []
    for paragraph in text.split("\n"):
        current = ""
        for word in paragraph.split():
            candidate = f"{current} {word}".strip()
            if draw.textlength(candidate, font=font) <= max_width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            if draw.textlength(word, font=font) <= max_width:
                current = word
            else:
                chunk = ""
                for ch in word:
                    if draw.textlength(chunk + ch, font=font) <= max_width:
                        chunk += ch
                    else:
                        lines.append(chunk)
                        chunk = ch
                current = chunk
        lines.append(current)
    return lines


def draw_weather_strip(draw, forecast, renderer, rect):
    """The day on one line inside `rect`: a column per configured hour with the
    time, an icon, the temperature and the chance of rain. Past hours are greyed
    out and the current one is boxed."""
    left, top, right, bottom = rect
    font_label, font_temp = _font(renderer, 16), _font(renderer, 20)

    y = draw_widget_title(draw, f"{forecast.place}  —  Today", _font(renderer, 20),
                          left, right, top,
                          aside=f"Sun {forecast.sunrise} – {forecast.sunset}",
                          aside_font=font_label)
    if not forecast.slots:
        return
    col_w = (right - left) / len(forecast.slots)
    for i, slot in enumerate(forecast.slots):
        cx = left + col_w * (i + 0.5)
        ink = MID_GREY if slot.past else BLACK
        if slot.current:
            draw.rectangle([(cx - col_w / 2 + 2, y - 2), (cx + col_w / 2 - 2, min(bottom, y + 106))],
                           outline=BLACK, width=2)
        _centered(draw, f"{slot.hour:02d}:00", font_label, cx, y + 2, ink)
        kind, _ = describe(slot.code)
        draw_icon(draw, kind, cx, y + 38, 34, fill=ink, bg=WHITE, is_day=slot.is_day)
        _centered(draw, f"{round(slot.temp)}°", font_temp, cx, y + 58, ink)
        _centered(draw, f"{slot.rain_pct}%", font_label, cx, y + 82, ink)


def draw_trains(draw, arrivals, font_section, font_label, font_row, start_y, bottom=None):
    right_edge = TRAIN_WIDTH - PADDING

    y = draw_widget_title(draw, "Canning Town  —  Upcoming Trains", font_section,
                          PADDING, right_edge, start_y)

    draw.text((COL_DEST, y), "Destination", font=font_label, fill=MID_GREY)
    draw.text((COL_LINE, y), "Line",        font=font_label, fill=MID_GREY)
    draw.text((COL_PLAT, y), "Plat",        font=font_label, fill=MID_GREY)
    draw.text((COL_MINS, y), "Min",         font=font_label, fill=MID_GREY)
    y += 20

    draw.line([(PADDING, y), (right_edge, y)], fill=LIGHT_GREY, width=1)
    y += 4

    max_rows = ((bottom if bottom is not None else BODY_BOTTOM) - y) // ROW_H
    visible  = arrivals[:max_rows]

    for i, arrival in enumerate(visible):
        bg = LIGHT_GREY if i % 2 == 0 else WHITE
        draw.rectangle([(PADDING, y), (right_edge, y + ROW_H - 2)], fill=bg)
        dest = (arrival.destination
                .replace(" Underground Station", "")
                .replace(" DLR Station", "")
                .replace(" Rail Station", ""))
        # Platform names are verbose (e.g. "Eastbound - Platform 6") — too wide
        # for the halved column, so just show the platform number.
        platform_match = re.search(r"(\d+)\s*$", arrival.platform)
        platform_label = platform_match.group(1) if platform_match else arrival.platform
        mins_label = "Due" if arrival.minutes_away == 0 else str(arrival.minutes_away)
        draw.text((COL_DEST, y + 6), dest,              font=font_row, fill=BLACK)
        draw.text((COL_LINE, y + 6), arrival.line_name, font=font_row, fill=BLACK)
        draw.text((COL_PLAT, y + 6), platform_label,    font=font_row, fill=BLACK)
        draw.text((COL_MINS, y + 6), mins_label,        font=font_row, fill=BLACK)
        y += ROW_H

    if not visible:
        draw.text((PADDING, y + 8), "No live data available.", font=font_row, fill=MID_GREY)


def draw_status(draw, renderer, rect):
    """Status widget (bottom-right quadrant): the posted message, word-wrapped,
    or "No status set." when there isn't one."""
    left, top, right, bottom = rect
    font_title, font_row, font_label = _font(renderer, 20), _font(renderer, 20), _font(renderer, 16)
    y = draw_widget_title(draw, "Status", font_title, left, right, top)

    message, posted = "", ""
    try:
        data = json.loads(STATUS_PATH.read_text())
        message = data.get("message", "").strip()
        if data.get("updated_at"):
            posted = datetime.fromisoformat(data["updated_at"]).astimezone().strftime("%H:%M")
    except (FileNotFoundError, json.JSONDecodeError, ValueError):
        pass

    if not message:
        draw.text((left, y + 2), "No status set.", font=font_row, fill=MID_GREY)
        try:
            url = TUNNEL_URL_PATH.read_text().strip()
        except FileNotFoundError:
            url = ""
        if url:   # how to post one (the tunnel URL changes whenever it restarts)
            for k, line in enumerate(wrap_text(draw, f"Post one at {url}", font_label, right - left)[:2]):
                draw.text((left, y + 34 + k * 20), line, font=font_label, fill=MID_GREY)
        return

    line_h = 26
    foot_h = 22 if posted else 0
    max_lines = max(1, (bottom - foot_h - y) // line_h)
    lines = wrap_text(draw, message, font_row, right - left)
    if len(lines) > max_lines:                      # too long: cut with an ellipsis
        lines = lines[:max_lines]
        while lines[-1] and draw.textlength(lines[-1] + "…", font=font_row) > right - left:
            lines[-1] = lines[-1][:-1]
        lines[-1] += "…"
    for k, line in enumerate(lines):
        draw.text((left, y + k * line_h), line, font=font_row, fill=BLACK)
    if posted:
        draw.text((left, bottom - 18), f"Posted {posted}", font=font_label, fill=MID_GREY)


def draw_footer(draw, font_label):
    footer_y = DISPLAY_HEIGHT - FOOTER_H
    draw.line([(0, footer_y - 4), (DISPLAY_WIDTH, footer_y - 4)], fill=BLACK, width=1)
    draw.text((PADDING, footer_y), f"Updated: {time.strftime('%H:%M:%S')}",
              font=font_label, fill=MID_GREY)


def render_once(renderer, tfl, fonts, save_preview=None, full=False, weather=None):
    font_clock, font_date, font_section, font_row, font_label = fonts

    logging.info("Fetching TfL arrivals…")
    arrivals = tfl.get_arrivals()
    logging.info("Got %d arrivals", len(arrivals))

    forecast = None
    if weather is not None:
        try:
            forecast = weather.get_forecast()   # cached; refetched per config.ini
        except Exception as exc:                # never let weather break the trains
            logging.warning("Weather unavailable: %s", exc)

    img  = renderer.new_canvas()
    draw = ImageDraw.Draw(img)

    draw_header(draw, renderer, forecast)
    draw_trains(draw, arrivals, font_section, font_label, font_row,
                start_y=BODY_TOP, bottom=BODY_BOTTOM)
    if forecast:
        draw_weather_strip(draw, forecast, renderer, quadrant(*WEATHER_QUADRANT))
    draw_status(draw, renderer, quadrant(*STATUS_QUADRANT))
    draw_footer(draw, font_label)

    renderer.render(img, save_preview=save_preview, full=full)


def main(preview_only=False):
    renderer = ScreenRenderer(preview_mode=preview_only)
    tfl      = TflClient()
    weather  = WeatherClient()   # city/country come from config.ini (default London)

    # Load fonts once — reused every iteration
    fonts = (
        renderer.get_font(80),   # clock
        renderer.get_font(32),   # date
        renderer.get_font(20),   # section heading
        renderer.get_font(20),   # table rows
        renderer.get_font(16),   # labels / footer
    )

    if preview_only:
        preview_path = str(REPO_ROOT / "dashboard_preview.png")
        render_once(renderer, tfl, fonts, save_preview=preview_path, weather=weather)
        return

    logging.info("Initialising display")
    renderer.init()
    renderer.clear()

    cycle = 0
    try:
        while True:
            cycle += 1
            try:
                full_refresh = (cycle % FULL_REFRESH_EVERY == 0)
                render_once(renderer, tfl, fonts, full=full_refresh, weather=weather)
            except Exception as exc:
                # Log the error but keep the loop running
                logging.error("Render error (will retry next cycle): %s", exc)

            logging.info("Sleeping %ds until next refresh…", REFRESH_INTERVAL)
            time.sleep(REFRESH_INTERVAL)

    except KeyboardInterrupt:
        logging.info("Interrupted — putting display to sleep")
        renderer.sleep()
        try:
            from waveshare_epd import epd7in5_V2
            epd7in5_V2.epdconfig.module_exit(cleanup=True)
        except Exception:
            pass


if __name__ == "__main__":
    main(preview_only="--preview" in sys.argv)
