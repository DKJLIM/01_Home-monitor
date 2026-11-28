#!/usr/bin/python
# -*- coding:utf-8 -*-
"""
run.py
------
Main entry point for the home monitor.
Renders the dashboard to the e-ink display. How often, and in which e-paper
mode (full / fast / partial), comes from the [display] section of config.ini
(see src/modules/display_config.py); the default is a full refresh each minute.

Usage:
    python src/run.py            # run forever, driving the physical display
    python src/run.py --preview  # render once, save dashboard_preview.png, exit

Stop with Ctrl+C — the display will be put to sleep cleanly.
"""

import json
import logging
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from PIL import ImageDraw

sys.path.insert(0, str(Path(__file__).parent / "modules"))

from screen_renderer import ScreenRenderer, DISPLAY_WIDTH, DISPLAY_HEIGHT
from tfl_client import TflClient
from display_config import DisplayConfig, SAFE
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

# The header band is what the "live" mode refreshes every second (a small-window
# partial refresh). Two extra rows take in the white edge under the black band.
HEADER_BOX = (0, 0, DISPLAY_WIDTH, HEADER_H + 2)
HEADER_ICON_SIZE = 92       # the big weather icon: large, and a little below centre
HEADER_ICON_CY = 61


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


def draw_header(draw, renderer, forecast, phase=None):
    """Black header, three unequal sections (no dividers):
    clock | date (weekday over date) | current weather (icon, temp, description).
    `phase` (0/1) animates the big weather icon; None draws it still."""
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
        icon_size, gap = HEADER_ICON_SIZE, 10
        text_w = max(draw.textlength(temp_str, font=font_temp),
                     draw.textlength(desc, font=font_small),
                     draw.textlength(hl_str, font=font_small))
        weather_left = DISPLAY_WIDTH - PADDING - (icon_size + gap + text_w)
        draw_icon(draw, kind, weather_left + icon_size / 2, HEADER_ICON_CY, icon_size,
                  fill=WHITE, bg=BLACK, is_day=forecast.is_day, phase=phase)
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


def draw_weather_strip(draw, forecast, renderer, rect, phase=None):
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
        draw_icon(draw, kind, cx, y + 38, 34, fill=ink, bg=WHITE, is_day=slot.is_day, phase=phase)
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


class ArrivalsFeed:
    """TfL arrivals kept fresh by a background thread, so a slow or timed-out
    request never delays a screen refresh (essential at a 1 s refresh, where the
    clock would visibly freeze). `get(max_age)` returns the latest good list at
    once; max_age is the minimum time between fetch attempts. A list older than
    10 minutes is dropped rather than shown. Only the very first call waits for
    data, so the first frame has something to draw."""

    STALE_AFTER = 600

    def __init__(self, tfl):
        self._tfl = tfl
        self._lock = threading.Lock()
        self._data, self._data_at, self._tried_at = [], 0.0, -1e9
        self._thread = None

    def _fetch(self):
        logging.info("Fetching TfL arrivals…")
        arrivals = self._tfl.get_arrivals()        # returns [] on any error
        with self._lock:
            if arrivals:
                self._data, self._data_at = arrivals, time.monotonic()
                logging.info("Got %d arrivals", len(arrivals))
            else:
                logging.warning("TfL fetch returned nothing — keeping the last good list")

    def get(self, max_age):
        now = time.monotonic()
        with self._lock:
            busy = self._thread is not None and self._thread.is_alive()
            due = now - self._tried_at >= max_age
            if due and not busy:
                self._tried_at = now
                self._thread = threading.Thread(target=self._fetch, daemon=True)
                self._thread.start()
                thread, first = self._thread, not self._data
            else:
                thread, first = None, False
        if first:
            thread.join(timeout=25)
        with self._lock:
            fresh = self._data and (time.monotonic() - self._data_at) < self.STALE_AFTER
            return list(self._data) if fresh else []


class ForecastFeed:
    """Same idea as ArrivalsFeed for the weather: the lookup runs in a background
    thread so a slow request can't freeze the 1 Hz clock. WeatherClient already
    caches the real download, so polling it every `max_age` seconds is cheap; this
    also keeps the past/current hour flags in the strip fresh."""

    def __init__(self, weather):
        self._weather = weather
        self._lock = threading.Lock()
        self._forecast, self._tried_at, self._thread = None, -1e9, None

    def _fetch(self):
        try:
            forecast = self._weather.get_forecast()
        except Exception as exc:                       # never let weather break the screen
            logging.warning("Weather unavailable: %s", exc)
            return
        if forecast is not None:
            with self._lock:
                self._forecast = forecast

    def get(self, max_age=20):
        now = time.monotonic()
        with self._lock:
            busy = self._thread is not None and self._thread.is_alive()
            if now - self._tried_at >= max_age and not busy:
                self._tried_at = now
                self._thread = threading.Thread(target=self._fetch, daemon=True)
                self._thread.start()
                thread, first = self._thread, self._forecast is None
            else:
                thread, first = None, False
        if first:
            thread.join(timeout=15)             # first call only: wait so frame 1 has weather
        with self._lock:
            return self._forecast


_feeds = {}


def get_arrivals_cached(tfl, max_age):
    feed = _feeds.get(id(tfl))
    if feed is None:
        feed = _feeds[id(tfl)] = ArrivalsFeed(tfl)
    return feed.get(max_age)


def render_once(renderer, tfl, fonts, save_preview=None, full=False, weather=None,
                display_cfg=None, kind=None, phase=None, forecast=False):
    """Draw the whole dashboard and send it to the panel; returns the image.
    forecast=False means "look it up via `weather`"; pass a Forecast (or None for
    "no weather") to use that instead."""
    font_clock, font_date, font_section, font_row, font_label = fonts

    arrivals = get_arrivals_cached(tfl, display_cfg.data_refresh_seconds if display_cfg else 0)

    if forecast is False:
        forecast = None
        if weather is not None:
            try:
                forecast = weather.get_forecast()   # cached; refetched per config.ini
            except Exception as exc:                # never let weather break the trains
                logging.warning("Weather unavailable: %s", exc)

    img  = renderer.new_canvas()
    draw = ImageDraw.Draw(img)

    # Only the big header icon animates (two-state); the strip's icons stay still.
    if phase is None and display_cfg and display_cfg.animating:
        phase = int(time.time()) % 2
    draw_header(draw, renderer, forecast, phase)
    draw_trains(draw, arrivals, font_section, font_label, font_row,
                start_y=BODY_TOP, bottom=BODY_BOTTOM)
    if forecast:
        draw_weather_strip(draw, forecast, renderer, quadrant(*WEATHER_QUADRANT))
    draw_status(draw, renderer, quadrant(*STATUS_QUADRANT))
    draw_footer(draw, font_label)

    if display_cfg is None:
        renderer.render(img, save_preview=save_preview, full=full)
    else:
        # "live" drives the panel in partial mode between its periodic clean-ups
        mode = "partial" if display_cfg.mode == "live" else display_cfg.mode
        renderer.render(img, save_preview=save_preview, full=full, mode=mode,
                        full_clear=display_cfg.full_clear, force_temp=display_cfg.force_temp,
                        kind=kind)
    return img


class LiveState:
    """Schedule memory for the "live" mode."""

    def __init__(self):
        self.img = None                         # last whole-screen image (header gets redrawn onto it)
        self.t_full = self.t_fast = self.t_body = -1e9


def live_frame(state, renderer, tfl, fonts, forecast_feed, cfg, tick):
    """One tick of the live mode. Returns what was drawn: "full", "fast", "partial"
    (whole screen) or "header" (just the top band, the once-a-second frame).

    Priority when several are due: full > fast > whole-screen partial > header.
    A whole-screen partial also follows a fast or full refresh to re-arm the panel
    for partial updates (a header window can only be drawn while it is armed)."""
    now = time.monotonic()
    forecast = forecast_feed.get()
    phase = tick % 2 if cfg.animating else None

    if state.img is None or now - state.t_full >= cfg.full_refresh_minutes * 60:
        kind = "full"
    elif cfg.fast_refresh_minutes and now - state.t_fast >= cfg.fast_refresh_minutes * 60:
        kind = "fast"
    elif (renderer.state != "part"
          or (cfg.body_refresh_seconds and now - state.t_body >= cfg.body_refresh_seconds)):
        kind = "partial"
    else:
        kind = "header"

    if kind == "header":
        frame = state.img.copy()
        draw_header(ImageDraw.Draw(frame), renderer, forecast, phase)
        if renderer.render_window(frame, HEADER_BOX):
            return "header"
        kind = "partial"                        # panel wasn't armed after all

    state.img = render_once(renderer, tfl, fonts, full=(kind == "full"), display_cfg=cfg,
                            kind=kind, phase=phase, forecast=forecast)
    state.t_body = now
    if kind == "full":
        state.t_full = state.t_fast = now
    elif kind == "fast":
        state.t_fast = now
    return kind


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
    tick = 0                      # animation frame counter: the icon flips on every update
    live, forecast_feed = None, ForecastFeed(weather)
    last_cfg, profile_start, expired = None, time.monotonic(), False
    try:
        while True:
            cycle_start = time.monotonic()
            cfg = DisplayConfig.load()          # re-read each cycle: config edits apply live

            if cfg != last_cfg:                 # new profile: restart its counters and clock
                logging.info("Display profile: %s%s", cfg.describe(),
                             f" — safe fallback after {cfg.test_minutes} min"
                             if cfg.experimental and cfg.test_minutes else "")
                last_cfg, profile_start, expired, cycle, live = cfg, cycle_start, False, 0, None
            if (cfg.experimental and cfg.test_minutes
                    and cycle_start - profile_start > cfg.test_minutes * 60):
                if not expired:
                    logging.warning("Test window of %d min is over — reverting to the safe "
                                    "profile (%s) until the config changes",
                                    cfg.test_minutes, SAFE.describe())
                    expired = True
                cfg = SAFE

            cycle += 1
            interval = cfg.header_refresh_seconds if cfg.mode == "live" else cfg.refresh_seconds
            kind = None
            try:
                tick += 1
                if cfg.mode == "live":
                    live = live or LiveState()
                    kind = live_frame(live, renderer, tfl, fonts, forecast_feed, cfg, tick)
                else:
                    # The first frame of a profile is a full refresh (clean baseline). After
                    # that, every `full_every`-th frame is the clearing refresh (full or fast,
                    # per config) and the rest use the profile's mode.
                    if cfg.mode == "full" or cycle == 1:
                        kind = "full"
                    elif cycle % cfg.full_every == 0:
                        kind = cfg.periodic_refresh
                    else:
                        kind = cfg.mode
                    render_once(renderer, tfl, fonts, full=(kind == "full"), weather=weather,
                                display_cfg=cfg, kind=kind, phase=tick % 2 if cfg.animating else None)
            except Exception as exc:
                # Log the error but keep the loop running
                logging.error("Render error (will retry next cycle): %s", exc)

            elapsed = time.monotonic() - cycle_start
            if elapsed < interval:
                logging.debug("Cycle took %.2fs", elapsed)
                time.sleep(interval - elapsed)
            else:
                # Overran the interval: still pause before the next frame so a stall
                # can't be followed by a burst of refreshes. (A full or fast refresh
                # is expected to take several seconds, so only warn for the quick ones.)
                gap = min(interval, 5)
                if kind not in ("full", "fast"):
                    logging.warning("Cycle took %.1fs, longer than the %gs interval — waiting %gs",
                                    elapsed, interval, gap)
                time.sleep(gap)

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
