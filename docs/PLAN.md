# Plan

Brightness calibration of Anduril lights with a smartphone camera.
First target: Fireflies E12 Eclipse with the Lume10 driver (AVR32DD20, aw2016 aux RGB chip).

## Order

1. Fork cleanup: drop the hybrid commit `1ba1e60` (branch `aw2016-linear-pwm`). **Done.**
2. Create this repo (fork as submodule). **Done** (public: github.com/LeonRein/anduril-cal).
3. Measurement app. **Done.** First a web app for Chrome (`app/`, GitHub Pages; manual exposure
   works on the Pixel), used for the first sessions; now frozen. Replaced by a native Android app
   (`native/`, Camera2): RAW frames with linear values and exposure / ISO per exposure group,
   240 fps video decoded on the phone, a camera test and free 240 fps recording.
4. Calibration firmware (calibration-only build on the fork), safety cut-offs, verified in
   [anduril-emu](https://github.com/LeonRein/anduril-emu) before it runs on the light. **Done.**
   It now plays **runs** from compact step tables, with a one-way protocol to the app (a pulse
   code header per section, a wait for `1C` before setup changes): [RUNS.md](RUNS.md). Run 1 =
   app self test, run 2 = aux LEDs (red, green, blue), run 3 = aux white, run 4 = main LED (bright,
   then dim).
5. Analysis (Python), tested first with synthetic data. **Done**, also for native app runs.
6. Measurement. **Partly done:** first sessions with the web app (aux, main bright, main dim,
   2026-12-02, `data/*.json`). Next: the aux and main runs with the native app.
7. Results: aw2016 exponential PWM curve, converted values for loneoceans' standby / breathing
   settings, current range ratios, main LED power path ratios. **Partly done** from the first
   sessions (`results/`); the range factors are in the fork, `tools/lume10_ramp.py` recomputes
   the main ramp from the path fits. To be confirmed with the native app runs.
8. Fork rework (separate plan): linear PWM everywhere, replace the `aw2016_ramp[]` row table with
   brightness levels through the auto-ranging path, range factors and E12 ramp from measurements.
9. Bug report to ToyKeeper with the measured data (draft first, posted only after approval).

Later: fine calibration of the main ramp step at level 50 → 51 (covered by steps 6–8).

**Ramp dip investigation. Done.** Time-resolved recordings (240 fps) of the ramp's power path and
Vref switches found one visible dip: at level 5 → 6 (power path 1 → 2), only when ramping up. It
comes from the driver, not from a firmware bug. Recordings: `data/native/switch_*`, `high_*`,
`kick_*` (report: `uv run analysis/run.py <folder>`, section "Which transitions dip?"). The test runs (`switch`, `high`, `kick`) are no
longer in the firmware; their run files are kept in `analysis/legacy_runs/` for those recordings.

## Background

There are three places where brightness ranges meet and the firmware has to *assume* a ratio:

1. **aw2016 PWM curve.** The chip ran in its default "exponential" mode (`LCTR` bit 3 `EXP` = 0),
   while Anduril computes linear PWM. With `EXP` = 1 the aux ramp is much smoother (confirmed on
   the light). Goal: linear everywhere, and loneoceans' by-eye values (standby rows PWM
   2 / 6 / 24 / 75 / 150 at current weights 4:1:1, breathing PWM 127) converted to linear values.
   That needs the exponential curve, measured.
2. **aw2016 current ranges** (5 / 10 / 15 / 30 mA, ±3 %): small remaining steps in the aux ramp.
3. **Main LED power paths** 1 → 2 and 2 → 3: step at ramp level 50 → 51 (currently an estimate).

## Measurement principle

- The firmware plays a fixed sequence; the phone films a white surface with fixed exposure and
  records the mean brightness of an image region per frame.
- Camera non-linearity does not matter:
  - *Ruler in the same run:* linear aw2016 PWM (q = 1…255), and DAC values within one power path,
    are proportional to light. Every run contains such a staircase → camera response curve for
    exactly that exposure (monotonic, interpolated in log-log).
  - *Comparison at transitions:* reference A and candidate Bᵢ alternate, Bᵢ is swept in fine steps;
    the zero crossing of (Bᵢ − A) is interpolated. Near equality the camera is locally linear.
- aw2016 PWM is 250 Hz: exposure times are multiples of 4 ms; large image region.
- Large dynamic range (exponential curve down to ~1/4096): the web app recorded the same sequence
  twice, with a short and a long exposure preset, and the analysis stitched the curve together in
  the overlap. The native app records RAW (linear sensor values) and sets exposure and ISO per
  exposure group of a section (groups separated by dark gaps); results are taken within a group,
  and the same setting is compared across group changes.
- Sync: start code (3 flashes) and end code, dark gaps between blocks. The analysis estimates start
  time and MCU clock drift from start/end code and re-anchors at the dark gaps. With the native app
  each section also starts with a pulse code header (run, section, run file hash), see
  [RUNS.md](RUNS.md).

## Repo layout

```
anduril/                 submodule: github.com/LeonRein/anduril, pinned to 1aab8fb
firmware/overlay/        files laid over a copy of the fork for the calibration build
firmware/build.sh        clone of the submodule → build/, overlay, hook patch, run tables, ./make
emu/                     submodule: github.com/LeonRein/anduril-emu (runs the real binary)
firmware/test/           node tests: the calibration build in anduril-emu
tools/sequences.py       single source of truth: defines the runs, checks the limits, writes the
                         firmware step tables and runs/*.json
runs/*.json              run files for app and analysis (docs/RUNS.md)
native/                  measurement app for Android (Java, Camera2, built without Gradle)
app/, sequences/         first measurement web app (GitHub Pages) and its sequences, frozen
analysis/                Python (uv project): segmentation, camera curve, results, plots, report
tools/lume10_ramp.py     Lume10 main ramp recomputed from the measured power path gains
docs/                    this plan, measurement guide, run format, requirements
```

The Awinic documents are marked confidential: they are not added to this repo, only register bit
meanings are quoted.

## Calibration firmware

- Full Anduril base from the fork (same hardware init, aw2016 driver, DAC), plus a calibration
  state. It uses `aw2016_write_reg()` (`lib/aw2016/aw2016.c`) for `LCTR`, `GCR2.IMAX`,
  `LCFGx.CUR`, `PWMx`, and the DAC / power path registers like `set_level_udrf()` /
  `set_power_path()` (`hw/fireflies/lume10/hwdef.c`) through one function `cal_main_raw()`.
- Calibration-only build: from Off, `N` clicks play run `N` (now: `1C` app self test, `2C` aux,
  `3C` aux white, `4C` main LED); every other button action is ignored (no ramp, turbo, strobes, menus). Aux is off in Off mode.
- A run first waits 2 s with everything off for fresh temperature / voltage readings. Each section
  then shows a steady reference light for aiming (5 s, first section and after a setup change),
  its header code, a setup window for the camera, and the measurement; before a setup change the
  light waits for `1C` with a blinking red aux LED ([RUNS.md](RUNS.md)).
- `cal_state` steps through the table on `EV_tick` (RTC PIT, 64 Hz).

### Safety (the light must never overheat or be damaged)

- **No turbo / FET path at all** in calibration code; the DD FET is never touched.
- **Current limits, enforced twice:**
  - at build time, `tools/sequences.py` rejects any step above the limits;
  - at run time, `cal_main_raw()` / the aux setter refuse out-of-range values and abort.
  Main LED limit: about ramp level 53 (path 2, or path 3 only at 1.024 V with DAC ≤ 24). Aux: red 30 mA, green 12 mA, blue
  10 mA per LED (`CAL_AUX_MAX_MA_*` / `AUX_MAX_MA`; green was 8 mA until 2026-12-07: 12 mA is what the
  fork's balance 15:6:3 uses, so the white run measures it).
- **Temperature:** abort and switch everything off at 45 °C (light's thermal ceiling is 50 °C),
  and on any `EV_temperature_high`.
- **Battery:** abort on `EV_voltage_low` and below 3.3 V at start.
- **Time:** each run has a fixed maximum duration; the sequence table is bounded.
- **Abort on any button press.** Every exit path (end, abort, error) turns main LEDs, buck and aux
  off and returns to Off mode; errors are signalled with a distinct blink.
- No other Anduril function is reachable in this build (tested for 1–15 clicks and holds).
  The unreachable UI modes (strobes, candle, beacon, SOS, momentary, tactical, lockout, sunset timer,
  version check, simple UI) are left out of the build, which makes room for the run tables.

### Verification before it runs on the light

- **anduril-emu** (`emu/` submodule) runs the real calibration `.elf` instruction by instruction,
  with models of the AVR32DD20 peripherals (DAC, Vref, ports, ADC temperature/voltage, TWI),
  the Lume10 board (buck enable, current-sense paths, FET) and the aw2016. Node tests in
  `firmware/test/`:
  - every sequence plays to the end with the expected timing and output for each step
    (main path / DAC / Vref, aw2016 IMAX / CUR / PWM / LCTR);
  - no output ever exceeds the limits: checked on every I/O write via the emulator's `io` event,
    FET never on;
  - abort paths: button press, temperature rise (`setTemperature`), low battery (`setBattery`),
    injected at many points of each sequence;
  - after every exit everything is off and the light is back in Off mode;
  - normal Anduril use (the emulator's existing firmware tests) still passes on the calibration build.
- The same limit checks run in `tools/sequences.py` on the real tables.
- Code review of the calibration code before flashing.
- On the light: first the aux sequence, then the main LED sequence, with the light in hand.

## Measurement app

The web app below was the first version and is frozen. The native Android app that replaced it is
described in [native/README.md](../native/README.md): it follows the light by the header codes,
records RAW (30 / 60 fps) with exposure / ISO planned per exposure group, or 240 fps video decoded
on the phone, and saves one recording per section.

Web app (first sessions):

- `getUserMedia` rear camera, show `track.getCapabilities()`; `applyConstraints` for
  `exposureMode: manual`, `exposureTime` (multiples of 4 ms), `iso`, `focusMode` / `focusDistance`,
  `whiteBalanceMode: manual`, `colorTemperature`. First milestone: the capability page. If Chrome
  on the Pixel cannot fix the exposure, fallback is a native Android app (Camera2), only if needed.
- Per frame via `requestVideoFrameCallback`: downscale the region, mean R/G/B, share of saturated
  pixels, frame timestamps.
- Live graph, saturation warning, exposure presets, start/stop.
- Export JSON (samples, camera settings, sequence name) via Web Share or download.

## Analysis

`uv run analysis/run.py data/<file>.json sequences/<seq>.json`: segmentation (sync, drift, dark
gaps), robust mean per step, camera curve from the ruler, then the exponential curve f(p),
linear equivalents of loneoceans' rows, current range ratios, main power path ratios and offsets.
Output: `results/*.json`, plots, `results/report.md`. Tested first with synthetic recordings
(known curve, noise, clock drift). Native app runs: `uv run analysis/run.py <run folder> --out
results/` (the run file is found by its hash), see [analysis/README.md](../analysis/README.md).

## Sequences

**Aux** (green LED only, camera G channel; red / blue spot checks for range ratios):
1. Ruler: linear, 5 mA, CUR 15, q log-spaced 1…255 (24 values), plus CUR 1…15 at q = 255.
2. Exponential curve: `EXP` = 0, same setting, p = 0…255.
3. loneoceans' rows: 5 mA, CUR 4:1:1 (green = 1), p ∈ {2, 6, 24, 75, 150, 127, 255},
   exponential and linear.
4. Range ratios (comparison): A = range k, q = 255; Bᵢ = range k+1, q around the nominal value
   ±10 % in steps of 1 (5→10, 10→15, 15→30, and 5→30).

**Main LED** (white wall):
1. Path 2 → 3: B = path 3, V10, DAC ∈ {12, 14, 16, 18}; A = path 2, V25, DAC 550…1023 step 4
   → gain and offset of path 3 at low DAC values.
2. Path 1 → 2: B = path 2, V10, DAC ∈ {4, 5, 6, 7}; A = path 1, V25, DAC 300…1023.
   Very dim → separate run with long exposure.
3. Vref check: path 2, V25 DAC 400 against V10 sweep 950…1023 (expected 976.6).
4. Verification: all ramp levels up to the limit in order.
