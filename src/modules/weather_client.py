#!/usr/bin/python
# -*- coding:utf-8 -*-
"""
weather_client.py
-----------------
Fetches the day's weather from Open-Meteo (https://open-meteo.com): free, no
API key. The city and country come from config.ini, e.g.

    [weather]
    city = London
    country = United Kingdom

Two calls are made: a geocoding lookup (city -> coordinates, once per process)
and a forecast (cached for `cache_minutes`; if a refresh fails the last good
forecast is kept so the dashboard doesn't go blank).

Quick test from the repo root:
    python src/modules/weather_client.py
"""

import configparser
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
REQUEST_TIMEOUT = 10  # seconds
CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config.ini"

DEFAULT_HOURS = (6, 9, 12, 15, 18, 21)


# ── Configuration ─────────────────────────────────────────────────────────────
@dataclass
class WeatherConfig:
    city: str = "London"
    country: str = "United Kingdom"
    units: str = "celsius"            # "celsius" or "fahrenheit"
    hours: tuple = DEFAULT_HOURS      # hours of the day shown in the strip
    cache_minutes: int = 30
    latitude: Optional[float] = None  # optional override of the city lookup
    longitude: Optional[float] = None

    @classmethod
    def load(cls, path=CONFIG_PATH):
        """Read the [weather] section of config.ini. Missing file or keys fall
        back to the defaults (London); bad values are logged and ignored."""
        cfg = cls()
        parser = configparser.ConfigParser(inline_comment_prefixes=("#",))
        try:
            if not parser.read(path):
                logging.info("No %s found — using default weather location (%s)", path, cfg.city)
                return cfg
        except configparser.Error as exc:
            logging.warning("Could not parse %s (%s) — using defaults", path, exc)
            return cfg
        if not parser.has_section("weather"):
            return cfg
        sec = parser["weather"]

        cfg.city = sec.get("city", cfg.city).strip() or cfg.city
        cfg.country = sec.get("country", cfg.country).strip()
        units = sec.get("units", cfg.units).strip().lower()
        if units in ("celsius", "fahrenheit"):
            cfg.units = units
        else:
            logging.warning("config.ini: units must be celsius or fahrenheit, got %r", units)

        try:
            hours = tuple(sorted({int(h) for h in sec.get("hours", "").replace(";", ",").split(",") if h.strip()}))
            if hours and all(0 <= h <= 23 for h in hours):
                cfg.hours = hours
            elif hours:
                logging.warning("config.ini: hours must be 0-23, got %r", hours)
        except ValueError:
            logging.warning("config.ini: hours must be comma-separated numbers, e.g. 6, 9, 12")

        try:
            cfg.cache_minutes = max(5, int(sec.get("cache_minutes", cfg.cache_minutes)))
        except ValueError:
            logging.warning("config.ini: cache_minutes must be a number")

        try:
            if sec.get("latitude", "").strip() and sec.get("longitude", "").strip():
                cfg.latitude = float(sec["latitude"])
                cfg.longitude = float(sec["longitude"])
        except ValueError:
            logging.warning("config.ini: latitude/longitude must be numbers — ignoring")
        return cfg


# ── Data ──────────────────────────────────────────────────────────────────────
@dataclass
class HourSlot:
    hour: int
    temp: float
    rain_pct: int
    code: int
    is_day: bool
    past: bool = False      # earlier than the current hour
    current: bool = False   # the slot covering the current time


@dataclass
class Forecast:
    place: str
    temp: float
    code: int
    is_day: bool
    high: float
    low: float
    sunrise: str
    sunset: str
    units: str
    date: str                       # city-local date this forecast covers
    slots: List[HourSlot] = field(default_factory=list)
    fetched_at: float = 0.0


# WMO weather codes -> (icon kind, short description)
def describe(code):
    if code == 0:
        return "clear", "Clear"
    if code == 1:
        return "partly", "Mostly clear"
    if code == 2:
        return "partly", "Partly cloudy"
    if code == 3:
        return "cloud", "Overcast"
    if code in (45, 48):
        return "fog", "Fog"
    if code in (51, 53, 55, 56, 57):
        return "drizzle", "Drizzle"
    if code in (61, 63, 65, 66, 67):
        return "rain", "Rain"
    if code in (80, 81, 82):
        return "rain", "Showers"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow", "Snow"
    if code in (95, 96, 99):
        return "thunder", "Thunderstorm"
    return "cloud", "Cloudy"


# ── Client ────────────────────────────────────────────────────────────────────
class WeatherClient:
    """Fetches and caches today's forecast for the configured place.

    Args:
        config: WeatherConfig, or None to (re)load config.ini. When loaded from
                the file, it is re-read on every get_forecast() call so edits
                to config.ini apply without restarting the dashboard.
    """

    def __init__(self, config: Optional[WeatherConfig] = None):
        self._fixed_config = config
        self._geo_key = None      # (city, country, lat, lon) the cached lookup is for
        self._geo = None          # (lat, lon, label)
        self._cache: Optional[Forecast] = None
        self._cache_key = None

    # -- public ---------------------------------------------------------------
    def get_forecast(self) -> Optional[Forecast]:
        """Today's forecast, or None if nothing has ever been fetched."""
        cfg = self._fixed_config or WeatherConfig.load()
        key = (cfg.city, cfg.country, cfg.units, cfg.latitude, cfg.longitude)

        if self._cache is not None and self._cache_key == key:
            age = time.time() - self._cache.fetched_at
            same_day = self._cache.date == self._city_now(self._cache).strftime("%Y-%m-%d")
            if age < cfg.cache_minutes * 60 and same_day:
                return self._annotate(self._cache, cfg)

        try:
            fresh = self._fetch(cfg)
            self._cache, self._cache_key = fresh, key
        except Exception as exc:  # network down, bad city, API change...
            logging.warning("Weather update failed: %s", exc)
            if self._cache is None or self._cache_key != key:
                return None
            # keep showing the last good forecast
        return self._annotate(self._cache, cfg) if self._cache else None

    # -- internals ------------------------------------------------------------
    @staticmethod
    def _get_json(url, params):
        full = f"{url}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(full, headers={"User-Agent": "home-monitor/0.1"})
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            return json.loads(resp.read().decode())

    def _locate(self, cfg):
        key = (cfg.city, cfg.country, cfg.latitude, cfg.longitude)
        if self._geo is not None and self._geo_key == key:
            return self._geo
        if cfg.latitude is not None and cfg.longitude is not None:
            self._geo = (cfg.latitude, cfg.longitude, cfg.city)
        else:
            data = self._get_json(GEOCODE_URL, {"name": cfg.city, "count": 20,
                                                "language": "en", "format": "json"})
            results = data.get("results") or []
            want = cfg.country.strip().lower()
            if want:
                results = [r for r in results
                           if r.get("country_code", "").lower() == want
                           or r.get("country", "").lower() == want]
            if not results:
                raise ValueError(f"no match for city {cfg.city!r} in country {cfg.country!r}")
            best = max(results, key=lambda r: r.get("population") or 0)
            self._geo = (best["latitude"], best["longitude"], best["name"])
            logging.info("Weather location: %s, %s (%.3f, %.3f)", best["name"],
                         best.get("country", ""), best["latitude"], best["longitude"])
        self._geo_key = key
        return self._geo

    def _fetch(self, cfg) -> Forecast:
        lat, lon, label = self._locate(cfg)
        data = self._get_json(FORECAST_URL, {
            "latitude": lat, "longitude": lon,
            "current": "temperature_2m,weather_code,is_day",
            "hourly": "temperature_2m,precipitation_probability,weather_code,is_day",
            "daily": "temperature_2m_max,temperature_2m_min,sunrise,sunset",
            "temperature_unit": cfg.units,
            "timezone": "auto",
            "forecast_days": 1,
        })
        cur, hourly, daily = data["current"], data["hourly"], data["daily"]
        fc = Forecast(
            place=label,
            temp=cur["temperature_2m"],
            code=cur["weather_code"],
            is_day=bool(cur.get("is_day", 1)),
            high=daily["temperature_2m_max"][0],
            low=daily["temperature_2m_min"][0],
            sunrise=daily["sunrise"][0][11:16],
            sunset=daily["sunset"][0][11:16],
            units=cfg.units,
            date=daily["time"][0],
            fetched_at=time.time(),
        )
        fc._utc_offset = int(data.get("utc_offset_seconds", 0))
        fc._hourly = hourly
        return fc

    @staticmethod
    def _city_now(fc) -> datetime:
        """The current time in the forecast city, from the API's UTC offset."""
        return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=fc._utc_offset)

    def _annotate(self, fc, cfg) -> Forecast:
        """Build the slot list for the configured hours; mark past/current."""
        now_hour = self._city_now(fc).hour
        hourly = fc._hourly
        by_hour = {}
        for i, stamp in enumerate(hourly["time"]):
            by_hour[int(stamp[11:13])] = i
        slots = []
        for h in cfg.hours:
            i = by_hour.get(h)
            if i is None:
                continue
            rain = hourly["precipitation_probability"][i]
            slots.append(HourSlot(
                hour=h,
                temp=hourly["temperature_2m"][i],
                rain_pct=int(rain) if rain is not None else 0,
                code=hourly["weather_code"][i],
                is_day=bool(hourly["is_day"][i]),
                past=h < now_hour,
            ))
        started = [s for s in slots if s.hour <= now_hour]
        if started:
            started[-1].current = True
            started[-1].past = False
        fc.slots = slots
        return fc


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    config = WeatherConfig.load()
    print("Config:", config)
    forecast = WeatherClient(config).get_forecast()
    if forecast is None:
        raise SystemExit("No forecast available (see warnings above).")
    unit = "F" if forecast.units == "fahrenheit" else "C"
    print(f"\n{forecast.place}: {forecast.temp:.0f}°{unit}, {describe(forecast.code)[1]} "
          f"(high {forecast.high:.0f}°, low {forecast.low:.0f}°, "
          f"sunrise {forecast.sunrise}, sunset {forecast.sunset})")
    for s in forecast.slots:
        marker = "NOW " if s.current else ("past" if s.past else "    ")
        print(f"  {marker} {s.hour:02d}:00  {s.temp:>5.1f}°{unit}  rain {s.rain_pct:>3d}%  "
              f"{describe(s.code)[1]}{'' if s.is_day else '  (night)'}")
