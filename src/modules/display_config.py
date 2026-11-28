#!/usr/bin/python
# -*- coding:utf-8 -*-
"""
display_config.py
-----------------
How often and in which e-paper mode the dashboard refreshes, read from the
[display] section of config.ini, then overridden by config.local.ini if it
exists (that file is git-ignored, so it is the place for per-device experiments
that you don't want to commit). Re-read every cycle: edit and save, no restart.

Modes (all use the panel's built-in waveforms; nothing custom is loaded):
    full     every update: init + (Clear) + display, then the panel sleeps.
             Slowest (~4-8 s) but the cleanest picture.
    fast     init_fast + display: ~2 s, no sleep between updates; a clearing
             refresh every `full_every` updates removes ghosting.
    partial  init_part + display_Partial: ~0.4 s; same periodic clearing refresh.
The clearing refresh is a full one by default; `periodic_refresh = fast` makes it a
fast one instead (e.g. 5 quiet partial updates, then one fast flash).

Safety: a profile that is not the safe default (refresh below 60 s, a mode other
than "full", or a forced temperature) only lasts `test_minutes`, after which the
dashboard falls back to the safe default by itself until the config changes.
"""

import configparser
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATHS = (REPO_ROOT / "config.ini", REPO_ROOT / "config.local.ini")

MODES = ("full", "fast", "partial")
PERIODIC_KINDS = ("full", "fast")
MIN_REFRESH_SECONDS = 1
MIN_ANIMATE_SECONDS = 0.3   # the panel can't flip faster than ~0.55 s anyway
# Forced-temperature (register 0xE5) values we accept. The panel treats the value as
# a temperature and picks a built-in waveform to match; the vendor uses 0x5A (fast)
# and 0x6E (partial). Anything outside this range is rejected, not tried.
FORCE_TEMP_RANGE = (0x14, 0x7F)


@dataclass(frozen=True)
class DisplayConfig:
    refresh_seconds: int = 60          # target time between display updates
    mode: str = "full"                 # full | fast | partial
    full_every: int = 1                # in fast/partial: a clearing refresh every N updates
    periodic_refresh: str = "full"     # kind of that clearing refresh: full | fast
    full_clear: bool = True            # full refresh: do the extra Clear pass first
    force_temp: Optional[int] = None   # optional 0xE5 override for fast/partial
    test_minutes: int = 0              # experimental profile lifetime; 0 = no limit
    data_refresh_seconds: int = 30     # minimum age before TfL data is re-fetched
    animate: str = "auto"              # weather icon animation: auto | on | off
    animate_seconds: float = 0.0       # partial mode: flip the big header icon this often
                                       # between screen updates (0 = off)

    @property
    def animating(self) -> bool:
        """auto = animate only when the screen redraws every 3 s or faster."""
        return (self.animate == "on"
                or (self.animate == "auto" and (self.refresh_seconds <= 3 or self.animate_seconds > 0)))

    @property
    def experimental(self) -> bool:
        return (self.mode != "full" or self.refresh_seconds < 60
                or self.force_temp is not None)

    @classmethod
    def load(cls, paths=CONFIG_PATHS):
        cfg = cls()
        parser = configparser.ConfigParser(inline_comment_prefixes=("#",))
        try:
            if not parser.read([str(p) for p in paths]):
                return cfg
        except configparser.Error as exc:
            logging.warning("Could not parse display config (%s) — using safe defaults", exc)
            return cfg
        if not parser.has_section("display"):
            return cfg
        sec = parser["display"]
        values = {}

        def number(key, minimum, default):
            raw = sec.get(key, "").strip()
            if not raw:
                return default
            try:
                return max(minimum, int(raw))
            except ValueError:
                logging.warning("config: [display] %s must be a whole number, got %r", key, raw)
                return default

        values["refresh_seconds"] = number("refresh_seconds", MIN_REFRESH_SECONDS, cfg.refresh_seconds)
        values["full_every"] = number("full_every", 1, cfg.full_every)
        values["test_minutes"] = number("test_minutes", 0, cfg.test_minutes)
        values["data_refresh_seconds"] = number("data_refresh_seconds", 5, cfg.data_refresh_seconds)

        raw = sec.get("animate_seconds", "").strip()
        if raw:
            try:
                values["animate_seconds"] = 0.0 if float(raw) <= 0 else max(MIN_ANIMATE_SECONDS, float(raw))
            except ValueError:
                logging.warning("config: [display] animate_seconds must be a number, got %r", raw)

        mode = sec.get("mode", cfg.mode).strip().lower()
        if mode in MODES:
            values["mode"] = mode
        else:
            logging.warning("config: [display] mode must be one of %s, got %r", MODES, mode)

        values["full_clear"] = sec.getboolean("full_clear", fallback=cfg.full_clear)

        animate = sec.get("animate", cfg.animate).strip().lower()
        if animate in ("auto", "on", "off"):
            values["animate"] = animate
        else:
            logging.warning("config: [display] animate must be auto, on or off, got %r", animate)

        periodic = sec.get("periodic_refresh", cfg.periodic_refresh).strip().lower()
        if periodic in PERIODIC_KINDS:
            values["periodic_refresh"] = periodic
        else:
            logging.warning("config: [display] periodic_refresh must be one of %s, got %r",
                            PERIODIC_KINDS, periodic)

        raw = sec.get("force_temp", "").strip()
        if raw:
            try:
                temp = int(raw, 0)           # accepts 90 or 0x5A
                if FORCE_TEMP_RANGE[0] <= temp <= FORCE_TEMP_RANGE[1]:
                    values["force_temp"] = temp
                else:
                    logging.warning("config: force_temp %s is outside 0x%02X-0x%02X — ignored",
                                    raw, *FORCE_TEMP_RANGE)
            except ValueError:
                logging.warning("config: force_temp must be a number like 90 or 0x5A, got %r", raw)
        return cls(**values)

    def describe(self) -> str:
        temp = f" force_temp=0x{self.force_temp:02X}" if self.force_temp is not None else ""
        anim = f", icon flips every {self.animate_seconds:g}s" if self.animate_seconds else ""
        if self.mode == "full":
            return f"mode=full every {self.refresh_seconds}s{' (no Clear)' if not self.full_clear else ''}"
        return (f"mode={self.mode} every {self.refresh_seconds}s, a {self.periodic_refresh} refresh "
                f"every {self.full_every}{' (no Clear)' if self.periodic_refresh == 'full' and not self.full_clear else ''}{temp}{anim}")


SAFE = DisplayConfig()
