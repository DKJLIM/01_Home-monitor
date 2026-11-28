#!/usr/bin/python
# -*- coding:utf-8 -*-
"""
screen_renderer.py
------------------
Dedicated module for rendering images to the WaveShare epd7in5_V2 e-ink display.
Supports a preview_mode flag so the dashboard can be developed and tested
without physical hardware (saves a PNG instead of driving the display).
"""

import logging
import sys
import time
from pathlib import Path
from PIL import Image, ImageFont

PICDIR = Path(__file__).parent.parent / "assets" / "pic"
LIBDIR = Path(__file__).parent.parent / "assets" / "lib"

# True: power the panel down (deep sleep) after every refresh. Leaving an e-paper
# panel powered between updates is suspected of causing progressive wash-out.
# Each update then flashes (fast full refresh). False restores silent partial refresh.
SLEEP_BETWEEN_REFRESHES = True

def cpu_temp_c():
    """Pi CPU temperature in °C, or None if unavailable (e.g. not on a Pi)."""
    try:
        return int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    except (OSError, ValueError):
        return None


def throttled_flags():
    """Raw `vcgencmd get_throttled` value (0x0 = no undervoltage/throttling), or None."""
    import subprocess  # noqa: PLC0415
    try:
        out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True,
                             text=True, timeout=2).stdout.strip()
        return out.split("=", 1)[1] if "=" in out else None
    except (OSError, subprocess.SubprocessError):
        return None


def _fmt_temp(temp):
    return f"{temp:.1f}C" if temp is not None else "n/a"


DISPLAY_WIDTH = 800
DISPLAY_HEIGHT = 480


class ScreenRenderer:
    """Renders PIL images to the WaveShare 7.5" V2 e-ink display."""

    def __init__(self, preview_mode: bool = False):
        """
        Args:
            preview_mode: When True the display hardware is not initialised;
                          render() only saves a PNG preview file.
        """
        self.preview_mode = preview_mode
        self.epd = None
        self._asleep = True   # panel starts un-initialised; every refresh wakes it itself
        self._state = "asleep"   # asleep | fast | part  (what the panel was last set up for)
        self._partial_times = []  # durations of recent partial frames, logged in batches
        self._window_times = []   # same for small-window updates

        if not preview_mode:
            if LIBDIR.exists():
                sys.path.append(str(LIBDIR))
            try:
                from waveshare_epd import epd7in5_V2  # noqa: PLC0415
                self.epd = epd7in5_V2.EPD()
                logging.info("WaveShare epd7in5_V2 driver loaded")
            except (ImportError, OSError, Exception) as exc:
                logging.warning(
                    "WaveShare library not available — falling back to preview mode: %s", exc
                )
                self.preview_mode = True

    # ------------------------------------------------------------------
    # Display lifecycle
    # ------------------------------------------------------------------

    def init(self) -> None:
        """Initialise the display."""
        if not self.preview_mode and not SLEEP_BETWEEN_REFRESHES:
            logging.info("Initialising display")
            self.epd.init_part()
            self._asleep = False

    def clear(self) -> None:
        """Clear the display to white."""
        if not self.preview_mode:
            logging.info("Clearing display")
            if SLEEP_BETWEEN_REFRESHES:
                self.epd.init()          # wake the panel first (it may be asleep)
                self._asleep = False
            self.epd.Clear()
            if SLEEP_BETWEEN_REFRESHES:
                self.sleep()

    def sleep(self) -> None:
        """Put the display into low-power sleep mode."""
        if not self.preview_mode and not self._asleep:
            logging.info("Display going to sleep")
            self.epd.sleep()
            self._asleep = True
            self._state = "asleep"

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def render(self, image: Image.Image, save_preview: str = None, full: bool = False,
               mode: str = None, full_clear: bool = True, force_temp: int = None,
               kind: str = None) -> None:
        """
        Send a PIL Image to the display.

        Args:
            image: PIL Image (mode 'L', size 800×480).
            save_preview: Optional filesystem path; if given, the image is
                          also saved as a PNG (useful for debugging).
            full: When True, do a full-quality refresh (init + Clear +
                  display) instead of the fast partial refresh. Partial
                  refreshes accumulate visible ghosting over time, so this
                  should be used periodically to clear it.
        """
        if save_preview:
            image.save(save_preview)
            logging.info("Preview saved to %s", save_preview)

        if not self.preview_mode and mode is not None:
            started = time.monotonic()
            label = self._render_mode(image, kind or ("full" if full else mode), mode,
                                      full_clear, force_temp)
            took = time.monotonic() - started
            if label == "partial":
                # At one frame a second, logging each (and running vcgencmd) would
                # hammer the SD card and the CPU. Log a summary every 30 frames.
                self._partial_times.append(took)
                if len(self._partial_times) >= 30:
                    times, self._partial_times = self._partial_times, []
                    logging.info("%d partial refreshes: avg %.2fs, max %.2fs  cpu_temp=%s",
                                 len(times), sum(times) / len(times), max(times),
                                 _fmt_temp(cpu_temp_c()))
            else:
                logging.info("Image rendered to display [%s refresh, took %.2fs] cpu_temp=%s throttled=%s",
                             label, took, _fmt_temp(cpu_temp_c()), throttled_flags() or "n/a")
            return

        if not self.preview_mode:
            if SLEEP_BETWEEN_REFRESHES:
                # Deep sleep can wipe the controller's previous-frame memory, which
                # partial refresh depends on. So wake with init()/init_fast() and
                # write both frames via display(), then power the panel down again.
                if full:
                    logging.info("Performing full refresh (clears ghosting)")
                    self.epd.init()
                    self.epd.Clear()
                else:
                    self.epd.init_fast()
                self.epd.display(self.epd.getbuffer(image))
                self._asleep = False
                self.sleep()
            elif full:
                logging.info("Performing full refresh (clears ghosting)")
                self.epd.init()
                self.epd.Clear()
                self.epd.display(self.epd.getbuffer(image))
                self.epd.init_part()
            else:
                self.epd.display_Partial(self.epd.getbuffer(image), 0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT)
            temp = cpu_temp_c()
            logging.info("Image rendered to display [%s refresh] cpu_temp=%s throttled=%s",
                         "full" if full else "partial",
                         f"{temp:.1f}C" if temp is not None else "n/a",
                         throttled_flags() or "n/a")

    @property
    def state(self) -> str:
        """What the panel was last set up for: "asleep", "fast" or "part"."""
        return self._state

    def render_window(self, image: Image.Image, box) -> bool:
        """Partial refresh of just one rectangle (x is rounded out to a multiple of 8).
        Same command sequence and pixel convention as the vendor display_Partial(),
        but only the window's own bytes are sent: the vendor routine sends a full
        48 KB buffer even for a small window. Only valid while the panel is armed
        for partial updates (after a partial frame); returns False if it isn't."""
        if self.preview_mode or self._state != "part":
            return False
        x0, y0, x1, y1 = box
        x0, x1 = x0 // 8 * 8, (x1 + 7) // 8 * 8
        # PIL '1' bytes (1 = white). The vendor path stores ~getbuffer() = these bytes.
        data = image.crop((x0, y0, x1, y1)).convert("1").tobytes("raw")
        epd, started = self.epd, time.monotonic()
        epd.send_command(0x50)
        epd.send_data(0xA9)
        epd.send_data(0x07)
        epd.send_command(0x91)             # partial in
        epd.send_command(0x90)             # window: x start/end, y start/end, scan flag
        for value in (x0 >> 8, x0 & 0xFF, (x1 - 1) >> 8, (x1 - 1) & 0xFF,
                      y0 >> 8, y0 & 0xFF, (y1 - 1) >> 8, (y1 - 1) & 0xFF, 0x01):
            epd.send_data(value)
        epd.send_command(0x13)
        epd.send_data2(data)
        epd.send_command(0x12)
        time.sleep(0.1)
        epd.ReadBusy()
        self._asleep = False
        self._window_times.append(time.monotonic() - started)
        if len(self._window_times) >= 30:
            times, self._window_times = self._window_times, []
            logging.info("%d window refreshes: avg %.2fs, max %.2fs",
                         len(times), sum(times) / len(times), max(times))
        return True

    def _force_temperature(self, value) -> None:
        """Override the forced temperature (register 0xE5) the init sequence set.
        The panel picks a built-in waveform to match; no custom waveform is loaded."""
        if value is not None:
            logging.info("Forcing temperature register 0xE5 = 0x%02X", value)
            self.epd.send_command(0xE5)
            self.epd.send_data(value)

    def _render_mode(self, image, kind, mode, full_clear, force_temp) -> str:
        """Draw one frame of the given `kind` ("full", "fast" or "partial") and
        return it for the log line. `mode` is the profile's steady-state mode: it
        decides how the panel is left afterwards.

          full     init + (Clear) + display. Left asleep, or (partial mode) re-armed
                   with init_part so the next frames can be partial.
          fast     init_fast if not already in fast state, then display() (both frames
                   written, so it doesn't depend on the controller's memory). Awake.
          partial  init_part if not already in partial state, then display_Partial().
                   Awake.
        Switching between kinds just re-runs the matching init the next time.
        """
        epd = self.epd
        buf = epd.getbuffer(image)

        if kind == "full" or mode == "full":
            logging.info("Performing full refresh%s", "" if full_clear else " (no Clear pass)")
            epd.init()
            if full_clear:
                epd.Clear()
            epd.display(buf)
            self._asleep = False
            if mode == "partial":
                epd.init_part()           # partial updates need the panel awake in partial mode
                self._force_temperature(force_temp)
                self._state = "part"
            else:
                self.sleep()
            return "full"

        if kind == "fast":
            if self._state != "fast":
                epd.init_fast()
                self._force_temperature(force_temp)
                self._state = "fast"
            epd.display(buf)
            self._asleep = False
            return "fast"

        # partial
        if self._state != "part":
            epd.init_part()
            self._force_temperature(force_temp)
            self._state = "part"
        epd.display_Partial(buf, 0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT)
        self._asleep = False
        return "partial"

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def get_font(self, size: int) -> ImageFont.FreeTypeFont:
        """Return a TrueType font at the requested point size."""
        font_path = PICDIR / "Font.ttc"
        return ImageFont.truetype(str(font_path), size)

    def new_canvas(self) -> Image.Image:
        """Return a blank white 800×480 grayscale canvas."""
        return Image.new("L", (DISPLAY_WIDTH, DISPLAY_HEIGHT), 255)
