# TODO

## Full-refresh edges lighter than center

**Symptom:** during a full refresh (see `FULL_REFRESH_EVERY` in `src/run.py`),
the edges of the e-ink panel render visibly lighter/washed-out compared to
the center of the display.

**Ruled out:** FPC ribbon cable seating — checked, looks fine.

**Suspected causes, in order of likely payoff:**

1. **Power supply sag under load.** A full refresh drives the panel's
   internal boost converter to generate its ±20V/±15V rails
   (`src/assets/lib/waveshare_epd/epd7in5_V2.py:107-111` —
   `VGH=20V, VGL=-20V, VDH=15V, VDL=-15V`). These voltages travel across the
   glass panel's internal traces from the FPC connector; if the Pi's 5V
   supply sags under the current spike a full refresh draws (underpowered or
   cheap USB adapter, long/thin cable), the far edges of the panel receive
   less voltage than the center — showing up as lighter edges. Try a known-good
   official Pi power supply if not already using one.

2. **Driver init parameters.** The vendored driver ships two
   vendor-commented alternates for exactly this kind of uniformity issue,
   currently unused:
   - `epd7in5_V2.py:104` — booster soft-start value, currently `0x28`;
     vendor comment says "if an exception is displayed, try using `0x38`".
   - `epd7in5_V2.py:129-137` — VCOM/border waveform setting; vendor comment
     says "if the screen appears gray, use the annotated initialization
     command" (the currently-commented-out `0x50`/`0x52` block).

   Worth trying one at a time and visually comparing, since there's no way
   to verify without seeing the physical display.

**Not yet tried:** the two driver register tweaks above (deferred until
someone can watch the physical panel while testing).
