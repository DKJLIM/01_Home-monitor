# E-paper refresh research

Notes from a long investigation (2026-11-27/28) into why the Waveshare 7.5" e-paper
looked washed out / streaky, and how fast it can be made to refresh. Written so a
future change doesn't have to rediscover any of it. **Measured** means timed on this
unit; **spec** means read from Waveshare's panel specification; **inferred** and
**unverified** are exactly what they say.

## TL;DR

| Question | Answer |
|---|---|
| Where is the display controller? | **Inside the panel** (chip-on-glass), not on the driver HAT. *Spec.* |
| Can another driver board make it faster? | **No.** The panel's controller makes the waveform, whatever board talks to it. |
| Fastest refresh with built-in waveforms | ~**0.41 s** (small window) to ~0.58 s (whole screen) per partial refresh, i.e. at most ~2.4 Hz. *Measured.* |
| Does the frame-rate register help? | **No.** 50 Hz to 200 Hz all gave the same 417 ms. *Measured.* |
| What caused the washed-out picture? | The panel was left powered (`init_part()`) after the periodic full refresh; a full refresh **followed by deep sleep** looked right. *Observed; the mechanism is inferred.* |
| What caused the streaks? | Partial refreshes accumulating ghosting; cleared by a full refresh. *Observed.* |
| Custom waveforms (LUTs)? | Could be faster, but risky, and no verified values exist for this panel generation. **Not attempted.** |
| 60 FPS like PaperBoy? | Needs a panel with **no** controller driven directly. Not possible with this panel. |

## The hardware

- **Panel:** Waveshare 7.5" e-Paper **V2**, 800x480, black/white (4 greys), raw panel
  170.2 x 111.2 x 1.18 mm. Driver HAT 65.0 x 30.2 mm. Interface **SPI** (4 MHz, mode 0).
- **Pi:** Raspberry Pi Zero 2 W (Debian 12). The Zero family has **no DSI** display
  connector; the 22-pin MIPI port is the *camera* (CSI) input. Direct MIPI connection is
  not an option, and an e-paper panel isn't a DSI device anyway.
- **Pins** (from `src/assets/lib/waveshare_epd/epdconfig.py`): RST GPIO17, DC GPIO25,
  CS GPIO8 (CE0), BUSY GPIO24, PWR GPIO18, plus SPI0 data/clock.
- **Driver:** the vendored `epd7in5_V2.py` (Waveshare's, unmodified).

### Where the controller lives

Waveshare's own spec ("7.5inch e-Paper V2 Specification", rev 2.0, 2019) says:

- p.4: "An integrated circuit contains gate buffer, source buffer, interface, timing
  control logic, oscillator, DC-DC, SRAM, LUT, VCOM, and border are supplied with each
  panel." Features include "Waveform stored in On-chip OTP" and "Available in COG
  package".
- p.6: the panel's 24-pin FPC carries the SPI pins (`CSB`, `SCL`, `SDA`, `DC`, `RST_N`,
  `BUSY_N`, `BS`) straight from the panel. It also lists `GDR` ("N-MOS gate control")
  and `RESE` ("current sense input"), which implies the driver board supplies the
  external boost parts. (That last point is **inferred**.)
- The HAT's own chip appears to be a level shifter ("level processing circuit" /
  "onboard voltage translator", Waveshare wiki and product page). **Inferred**; Waveshare
  doesn't say.

Consequences: the same panel works with other boards (Seeed's EN05 / ePaper Driver
Board list a 7.5" 800x480 mono panel; `bb_epaper` treats "Waveshare/Xiao V2 panels" as one
panel type), and no driver board can change the refresh physics. The Amazon listing for
the product could not be read (HTTP 503), so the spec is the source, not the listing.

The spec does not name the controller IC. A forum thread and the `bb_epaper` tags say
"UC81xx" / UC8179 for panels of this family; that is **unverified for this unit**.

## Refresh modes and what they do on this panel

The vendor driver offers `init()` (full), `init_fast()`, `init_part()`. **All three use
the panel's built-in waveform (LUT from OTP).** Fast and partial differ only in what
they write to register `0xE5`, which the spec calls **Force Temperature (TSSET)**:

| Mode | Driver call | Register `0xE5` | What it does |
|---|---|---|---|
| Full | `init()` + (`Clear()`) + `display()` | none | Normal-temperature waveform, flashes, cleanest |
| Fast | `init_fast()` + `display()` | `0x5A` | Pretends the panel is hot, so a shorter built-in waveform runs |
| Partial | `init_part()` + `display_Partial()` | `0x6E` | Hotter still: shortest waveform, changes only differing pixels |

The panel-setting register has a `REG` bit: `0` = LUT from OTP (default, what we use),
`1` = LUT from register (custom waveforms).

### Measured timings (this unit, Pi Zero 2 W)

| Refresh | Took | Waveshare quotes |
|---|---|---|
| Full (`init` + `Clear` + `display`) | ~8.2 s (10.0 s with the driver's 2 s sleep) | ~4 s |
| Fast | 1.85 to 2.04 s | ~1.5 s |
| Partial, whole screen | 0.69 to 0.70 s via the vendor `display_Partial` | ~0.4 s |
| Partial, first frame after a fast refresh | ~0.89 s (re-runs `init_part`) | |

The full refresh is slow because `Clear()` is itself a complete refresh; dropping it
should roughly halve the time, but **its effect on picture quality is untested**.

### Window sizes: the real floor

`bench_refresh.py` times how long the panel's BUSY line stays low (the waveform itself):

| Window | Bytes sent | Waveform | Whole cycle |
|---|---|---|---|
| Icon, 88x96 | 1,056 | 405 ms | 409 ms |
| **Header, 800x112** | 11,200 | **417 ms** | **445 ms** |
| Half screen, 800x240 | 24,000 | 433 ms | 491 ms |
| Whole screen, 800x480 | 48,000 | 462 ms | 576 ms |

- BUSY asserts within 0.1 ms of the refresh command, so the vendor's 100 ms settle
  delay is unnecessary, though it overlaps the waveform and costs nothing.
- Waveform time grows only slightly with window size; SPI transfer is the main
  difference (96 ms for the whole screen at 4 MHz).
- **Ceiling: about 2.4 partial refreshes per second**, set by the ~0.4 s waveform.
- 405 ms is roughly 20 frames at the default 50 Hz frame rate (**inferred**).

### Frame-rate register: a dead end

Spec register `0x30` (PLL control, `FRS[3:0]`, default `0x06` = 50 Hz, range 5 to 200 Hz).
Setting 50, 60, 70, 80, 90, 100, 130 and 200 Hz all gave **exactly 417 ms** (10 refreshes
each, no variation). The spec's "LUT from OTP" operating flow has no PLL-control step;
only the "LUT from register" flow does, so the register only matters for custom
waveforms. (The cause is **inferred** from the spec's flow diagrams.)

## What went wrong, and what fixed it

Timeline on this unit, so the symptoms are recognisable if they come back:

1. **Streaky/torn screen** after several partial refreshes in a row (the original design
   did a full refresh only every 10 cycles). Cleared by a full refresh. Fixed by doing a
   clearing refresh far more often.
2. **Washed-out colours that persisted even right after a full refresh.** The service's
   full-refresh path ended with `init_part()`, leaving the panel powered. A manual full
   refresh that ended in `epd.sleep()` looked good; making every update "full refresh,
   then sleep" cured it. The panel wasn't hot (CPU 43-46 C) or short of power
   (`throttled=0x0`), and the SPI bus showed no errors. The mechanism is **unproven**;
   leaving a powered panel holding voltage is the likely culprit.
3. **Fast refresh + deep sleep every minute looked broken.** Not isolated: it combined
   `init_fast()`, `display()` and sleeping each frame. Running fast refreshes *without*
   sleeping between them looked clean (and still does).
4. **Partial refresh depends on the controller remembering the previous frame.** The
   vendor `display_Partial` writes only the new frame. Deep sleep followed by a hardware
   reset can wipe that memory, so partial mode must not be combined with per-frame sleep.

Things that did **not** matter: heat, supply voltage, SPI errors, the ribbon seating
(ruled out earlier).

## Faster than 2.4 Hz: custom waveforms (not attempted)

### What they are

A waveform ("LUT") is the sequence of voltage pulses the controller applies to move a
pixel for each kind of change (white to white, white to black, black to white, black to
black), plus one for the electrode voltage. Refresh time is roughly the number of frames
times the frame period. Custom ones are loaded into registers `0x20` to `0x25` with the
panel-setting `REG` bit set to 1.

Larry Bank's `bb_epaper` (GPL-3.0-or-later) shows the layout: each table is 7 rows of 6
bytes: byte 0 holds four 2-bit pulse choices (`00` neutral, `01` black, `10` white), bytes
1 to 4 are the frame counts for each, byte 5 is a repeat count.

### What they could do

- Shorter partial refreshes. The built-in one is ~20 frames at 50 Hz (inferred); a custom
  table could use fewer frames and a higher frame rate. A rough guess is 0.15 to 0.25 s,
  at the cost of weaker contrast and more ghosting. **This is a guess, not a measurement.**
- A shorter ghost-clearing flash: TRMNL's worked single-flash-to-black example is ~1.0 s
  (50 frames at 50 Hz) against our 2 s fast refresh.
- Cheaper 4-grey: Waveshare quotes 2.1 s for its built-in 4-grey refresh; TRMNL's
  simplified custom 4-grey took ~0.6 s (on an unnamed panel).
- Finer control: leave unchanged pixels untouched, tune each direction, balance pushes.

### Why it was not attempted

- **Damage risk.** TRMNL: wrong parameters "can damage or destroy the panel's power
  circuit". `bb_epaper`'s README: "The display controller can also be permanently damaged
  by sending it the wrong commands or the wrong settings."
- **No verified values for this panel generation.** `bb_epaper` ships custom 7.5" LUTs
  only for the *older* panel (sold before Sept 2023), together with a VCOM DC value of
  -1.60 V. Newer ("GEN2", the Waveshare V2) panels use the built-in waveforms in
  `bb_epaper` too: fast `0xE5=0x5A`, partial `0xE5=0x6E`, no LUT writes. Which revision
  this unit is has not been confirmed (its `init_part()` works, which suggests newer).
- **Temperature.** Built-in waveforms adapt to temperature; a custom table doesn't. TRMNL
  says one table works well around 20 C +/- 10 C. The Pi's CPU runs at about 45 to 51 C
  and the panel sits right next to it; the panel's own temperature was never measured.
- **Licence.** Copying `bb_epaper`'s arrays brings GPL-3.0 obligations.

If this is ever revisited: confirm the panel revision first, find (or measure) the right
VCOM for it, change one thing at a time on a spare panel if possible, and keep the 4-grey
and `REG` experiments off the production unit.

## Other ideas that were ruled out

- **PaperBoy** (Wenting Zhang): a Game Boy emulator at ~60 FPS on e-ink. It runs on the
  M5Stack PaperS3 (ESP32-S3, 4.7" ED047TC1 panel), driving the panel's row/column lines
  directly through the EPDiy library, with no controller chip in between. This panel's
  controller is on the glass and only accepts SPI commands, so there is nothing to drive
  directly. (Source: press coverage and pin maps; the project's own write-up wasn't read.)
- **Seeed XIAO ePaper boards:** the EN05 is a fixed XIAO nRF52840 Plus (Bluetooth, NFC, no
  Wi-Fi); Seeed's separate "ePaper Driver Board" takes swappable XIAO modules (ESP32-S3 and
  C3 are listed for the 7.5" mono panel) and has a 24-pin 0.5 mm FPC connector. Plausible
  for this panel, but it brings **no refresh gain**, and an ESP32 would mean rewriting the
  dashboard in C++. Waveshare compatibility is not stated on Seeed's pages (unverified).
- **Different cable or interface:** SPI at 4 MHz moves the whole screen in ~97 ms; the
  waveform (~0.4 s) is the limit, not the bus.

## The design this led to: `live` mode

Chosen 2026-11-28. A real-time header with periodic clean-ups, using only built-in
waveforms (`[display] mode = live`, see `config.ini`):

| What | How often | How |
|---|---|---|
| Header band (clock with seconds, date, big weather icon) | every **1 s** | small-window partial refresh, 800x112 (~0.45 s) |
| Body (trains, weather strip, status) | every **30 s** | whole-screen partial (~0.7 s) |
| Whole-screen **fast** refresh | every **5 min** | `init_fast()` + `display()` (~2 s flash) |
| Whole-screen **full** refresh | every **60 min** | `init()` + `Clear()` + `display()` (~8 s) |

- **Only the big header icon animates**, as a simple two-state toggle each second. The
  weather strip's icons are still. Every weather state animates: sun (rays swap), moon
  (sparkles swap), overcast (two clouds drift diagonally, one up and one down, then swap), partly cloudy (sun rays or moon sparkles swap while its cloud drifts), fog (lines shift), rain/drizzle
  and snow (drops/flakes swap high and low), thunder (bolt flashes).
- Priority when several are due: full > fast > body > header. A whole-screen partial
  follows every fast/full refresh to re-arm the panel, because a header window can only
  be drawn while the panel is in partial state.
- The 30 s body refresh is a deliberate addition: with only the 5-minute fast refresh
  updating the body, train times would be up to 5 minutes stale. Set
  `body_refresh_seconds = 0` for the body to change only at fast/full refreshes.
- TfL arrivals and the weather are fetched in background threads so a slow or timed-out
  request (TfL reached 20 s) can never freeze the clock.
- Wear: ~3,600 header refreshes an hour, well above Waveshare's advice of roughly one
  refresh per 3 minutes. Whether the 5-minute fast / 60-minute full cadence is enough to
  keep ghosting away over days **has not been tested**.

### Running it

The profile lives in the git-ignored `config.local.ini` on the Pi (so nothing needs
committing to try or revert it); `config.ini` keeps the safe defaults (full refresh every
60 s). Config is re-read every cycle, no restart needed:

```ini
[display]
mode = live
header_refresh_seconds = 1
body_refresh_seconds = 30
fast_refresh_minutes = 5
full_refresh_minutes = 60
test_minutes = 0        # >0 reverts to the safe profile after that many minutes
```

Delete `config.local.ini` to return to the safe profile within a cycle.

## Gotchas for whoever edits this next

- **One process per panel.** If the dashboard and anything else (a benchmark, a test
  script) both run, one gets `GPIO busy` and silently falls back to "preview mode" (no
  display). Stop `home-monitor` before running `scripts/bench_refresh.py`.
- **The vendor `display_Partial` always sends a full 48 KB buffer**, even for a small
  window, and its extra bytes may overwrite the window on some controllers. The renderer's
  `render_window()` sends only the window's bytes (same commands, same pixel convention;
  verified byte-for-byte against the vendor convention in a test).
- **Pixel convention:** `getbuffer()` returns inverted PIL bytes; `display_Partial` inverts
  again, so the partial path writes plain PIL `'1'` bytes (1 = white) to register `0x13`.
- **`epd.sleep()` waits 2 s**, so a "full refresh + sleep" takes ~10 s.
- **At 1 Hz, per-frame logging is poison** (SD card wear, and `vcgencmd` spawns a process).
  Partial frames log a summary every 30 instead.
- **Auto-update:** the Pi's `home-monitor-update.timer` follows `main`. `auto_update.sh`
  skips any other branch, so testing a branch on the Pi doesn't get merged over. It
  restarts the dashboard only when `src/` or the dependency files changed.
- **Tracked `.pyc` files** under `src/assets/lib/waveshare_epd/__pycache__` show as
  modified on the Pi; harmless for fast-forward pulls.
- **SSH:** deploys used a multiplexed connection the user opens with
  `ssh -M -S ~/.ssh/cm-dogman -o ControlPersist=2h -fN dkjlim@<pi>`; it must be reopened
  from the Mac when it expires.

## Reproducing the measurements

```bash
sudo systemctl stop home-monitor
cd ~/home-monitor/src && ../.venv/bin/python ../scripts/bench_refresh.py --frame-rates
sudo systemctl start home-monitor
```

Per-refresh timings are also logged by the dashboard itself
(`[fast refresh, took 2.04s]`, `30 partial refreshes: avg 0.69s`,
`30 window refreshes: avg 0.43s`), with CPU temperature and throttle flags.

## Open questions

- Which panel revision is this (pre- or post-September 2023)? Decides whether the
  `bb_epaper` custom LUTs could ever apply.
- Does `Clear()` matter for picture quality? Dropping it (`full_clear = false`) would
  roughly halve full-refresh time.
- Does the 5 min / 60 min clean-up cadence hold ghosting off in the header over days? What
  does the panel temperature do under continuous 1 Hz refreshing?
- Was the washed-out picture really the powered-panel state? A test that holds a panel
  powered with a static image for hours would settle it.
- Could the forced-temperature value (`force_temp` in the config, register `0xE5`) buy
  anything between `0x5A` and `0x6E`? Untested; the accepted range is 0x14 to 0x7F.

## Sources

- Waveshare, [7.5inch e-Paper V2 Specification (PDF)](https://files.waveshare.com/upload/6/60/7.5inch_e-Paper_V2_Specification.pdf)
- Waveshare, [7.5inch e-Paper HAT Manual](https://www.waveshare.com/wiki/7.5inch_e-Paper_HAT_Manual)
- Waveshare, [7.5inch e-Paper product page](https://www.waveshare.com/product/7.5inch-e-paper.htm)
- Larry Bank, [bb_epaper](https://github.com/bitbank2/bb_epaper) (GPL-3.0-or-later)
- Larry Bank / TRMNL, [Bending ePaper To Our Will with Custom LUTs](https://trmnl.com/blog/custom-luts)
- Seeed Studio, [XIAO ePaper Display Board EN05](https://wiki.seeedstudio.com/epaper_en05/),
  [ePaper Driver Board](https://wiki.seeedstudio.com/xiao_eink_expansion_board_v2/),
  [Driver Board overview](https://wiki.seeedstudio.com/xiao_epaper_display_board_overview/)
- Seeed forum, [Optimizing Refresh/Quality on Xiao EN05 + 7.5" (UC8179)](https://forum.seeedstudio.com/t/optimizing-refresh-quality-on-xiao-en05-epaper-7-5-monochrome-display-uc8179-driver/295683)
- Adafruit, [Paperboy reaches 60 FPS pixel draws without a full refresh](https://blog.adafruit.com/2026/10/12/paperboy-reaches-60-fps-pixel-draws-without-a-full-refresh/)
- M5Stack, [PaperS3 docs](https://docs.m5stack.com/en/core/papers3)
- Raspberry Pi, [Zero models](https://www.raspberrypi.com/documentation/computers/zero.html)
