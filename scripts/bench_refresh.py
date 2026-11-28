#!/usr/bin/env python3
"""
bench_refresh.py
----------------
Measures how long the e-paper panel really takes for partial refreshes, by timing
how long its BUSY line stays low after the refresh command (that is the waveform
itself, free of any delay the driver adds). See research.md for the results and
what they mean.

    sudo systemctl stop home-monitor          # REQUIRED: only one process may own the panel
    cd ~/home-monitor/src && ../.venv/bin/python ../scripts/bench_refresh.py
    sudo systemctl start home-monitor

    ... bench_refresh.py --frame-rates        # also sweep the PLL frame-rate register

If the dashboard is still running, one of the two falls back to "no display" mode
('GPIO busy'), so stop it first. Each run does a full refresh to start, then about
100 partial refreshes; the panel is put to sleep at the end.
"""
import logging
import statistics
import sys
import time
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC / "modules"))
sys.path.insert(0, str(SRC / "assets" / "lib"))
logging.basicConfig(level=logging.WARNING)

from PIL import Image, ImageDraw  # noqa: E402
import screen_renderer as sr  # noqa: E402
from waveshare_epd import epdconfig  # noqa: E402

FRS_HZ = {6: 50, 7: 60, 8: 70, 9: 80, 10: 90, 11: 100, 13: 130, 15: 200}   # spec: register 0x30
WINDOWS = {"icon 88x96": (552, 7, 640, 103), "header 800x112": (0, 0, 800, 112),
           "half 800x240": (0, 0, 800, 240), "full 800x480": (0, 0, 800, 480)}


def make_frame(renderer, i, label=""):
    img = Image.new("L", (800, 480), 255)
    d = ImageDraw.Draw(img)
    d.rectangle([(0, 0), (800, 110)], fill=0)
    d.text((15, 10), "12:%02d:%02d" % ((i // 60) % 60, i % 60), font=renderer.get_font(80), fill=255)
    d.text((370, 18), label, font=renderer.get_font(24), fill=255)
    d.rectangle([(640, 12), (780, 98)], fill=255 if i % 2 else 0, outline=255, width=2)
    d.rectangle([(0, 130), (800, 470)], fill=0 if i % 2 else 255)   # a big area that flips too
    return img


def timed_refresh(epd, img, box, frs=None):
    """One partial window refresh; returns (prep, spi, busy_on, waveform, total) seconds,
    or None if BUSY never asserted. The window sequence mirrors the vendor display_Partial
    but sends only the window's own bytes."""
    x0, y0, x1, y1 = box
    t0 = time.perf_counter()
    data = img.crop(box).convert("1").tobytes("raw")
    prep = time.perf_counter() - t0
    if frs is not None:
        epd.send_command(0x30)
        epd.send_data(frs)
    epd.send_command(0x50)
    epd.send_data(0xA9)
    epd.send_data(0x07)
    epd.send_command(0x91)
    epd.send_command(0x90)
    for v in (x0 >> 8, x0 & 255, (x1 - 1) >> 8, (x1 - 1) & 255,
              y0 >> 8, y0 & 255, (y1 - 1) >> 8, (y1 - 1) & 255, 1):
        epd.send_data(v)
    epd.send_command(0x13)
    t1 = time.perf_counter()
    epd.send_data2(data)
    spi = time.perf_counter() - t1
    epd.send_command(0x12)
    t2 = time.perf_counter()
    busy_on = None
    while time.perf_counter() - t2 < 1.0:
        epd.send_command(0x71)
        if epdconfig.digital_read(epd.busy_pin) == 0:        # 0 = busy
            busy_on = time.perf_counter() - t2
            break
    if busy_on is None:
        return None
    t3 = time.perf_counter()
    while time.perf_counter() - t3 < 6:
        epd.send_command(0x71)
        if epdconfig.digital_read(epd.busy_pin) != 0:
            break
    return prep, spi, busy_on, time.perf_counter() - t3, time.perf_counter() - t0


def main():
    renderer = sr.ScreenRenderer(preview_mode=False)
    if renderer.preview_mode:
        sys.exit("No display driver (is home-monitor still running? stop it first).")
    epd = renderer.epd
    renderer.render(make_frame(renderer, 0, "baseline"), full=True, mode="partial",
                    kind="full", full_clear=True)             # leaves the panel armed for partials

    print(f"{'window':<16}{'bytes':>7}  {'prep':>6} {'SPI':>6} {'busy-on':>8} {'waveform':>9} {'cycle':>7}  (ms, mean of 12)")
    n = 0
    for name, box in WINDOWS.items():
        rows = []
        for _ in range(12):
            n += 1
            row = timed_refresh(epd, make_frame(renderer, n), box)
            if row is None:
                print("  !! BUSY never asserted")
                continue
            rows.append(row)
            time.sleep(0.15)
        if not rows:
            continue
        mean = lambda k: statistics.mean(r[k] for r in rows) * 1000          # noqa: E731
        wave = [r[3] * 1000 for r in rows]
        nbytes = (box[2] - box[0]) // 8 * (box[3] - box[1])
        print(f"{name:<16}{nbytes:>7}  {mean(0):>6.1f} {mean(1):>6.1f} {mean(2):>8.1f} {mean(3):>9.1f} "
              f"{mean(4):>7.1f}   waveform min/max {min(wave):.0f}/{max(wave):.0f}")

    if "--frame-rates" in sys.argv:
        print("\nPLL frame-rate register (0x30) sweep, header window:")
        base = None
        for frs, hz in FRS_HZ.items():
            waves = []
            for _ in range(10):
                n += 1
                row = timed_refresh(epd, make_frame(renderer, n, f"FRS {frs} = {hz} Hz"),
                                    WINDOWS["header 800x112"], frs)
                if row:
                    waves.append(row[3] * 1000)
                time.sleep(0.1)
            if not waves:
                break
            mean = statistics.mean(waves)
            base = base or mean
            print(f"  FRS {frs:>2} = {hz:>3} Hz: waveform {mean:5.0f} ms  ({base / mean:.2f}x)", flush=True)
            time.sleep(3)
        timed_refresh(epd, make_frame(renderer, n + 1, "done: back to 50 Hz"), WINDOWS["header 800x112"], 6)
    renderer.sleep()


if __name__ == "__main__":
    main()
