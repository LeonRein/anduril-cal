# Plan

Brightness calibration of Anduril lights with a smartphone camera.
First target: Fireflies E12 Eclipse with the Lume10 driver (AVR32DD20, aw2016 aux RGB chip).

## Order

1. Fork cleanup: drop the hybrid commit `1ba1e60` (branch `aw2016-linear-pwm`). **Done.**
2. Create this repo (`~/checkout/anduril-cal`, fork as submodule).
3. Measurement app: first a camera capability page → GitHub Pages (ask before creating/pushing
   the GitHub repo) → test on the Pixel whether Chrome allows manual exposure. Then the full app.
4. Calibration firmware (a calibration-only build on the fork: Off → `1C` aux, `2C` main LED) with aux and main LED sequences,
   safety cut-offs, verified in [anduril-emu](https://github.com/LeonRein/anduril-emu) before it
   runs on the light.
5. Analysis (Python), tested first with synthetic data.
6. Measurement: flash the calibration firmware, run aux and main LED sequences, each with a short
   and a long exposure.
7. Results: aw2016 exponential PWM curve, converted values for loneoceans' standby / breathing
   settings, current range ratios, main LED power path ratios.
8. Fork rework (separate plan): linear PWM everywhere, replace the `aw2016_ramp[]` row table with
   brightness levels through the auto-ranging path, range factors and E12 ramp from measurements.
9. Bug report to ToyKeeper with the measured data (draft first, posted only after approval).

Later: fine calibration of the main ramp step at level 50 → 51 (covered by steps 6–8).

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
- Large dynamic range (exponential curve down to ~1/4096): the same sequence is recorded twice,
  with a short and a long exposure preset; each run calibrates itself, the analysis stitches the
  curve together in the overlap.
- Sync: start code (3 flashes) and end code, dark gaps between blocks. The analysis estimates start
  time and MCU clock drift from start/end code and re-anchors at the dark gaps.

## Repo layout

```
anduril/                 submodule: github.com/LeonRein/anduril, pinned to 1aab8fb
firmware/overlay/        files laid over a copy of the fork for the calibration build
firmware/build.sh        git archive of the submodule → build/, overlay, ./make
emu/                     submodule: github.com/LeonRein/anduril-emu (runs the real binary)
firmware/test/           node tests: the calibration build in anduril-emu
sequences/*.json         single source of truth for firmware and analysis
tools/gen-sequence.py    JSON → validated C table (PROGMEM) for the firmware
app/                     measurement web app (GitHub Pages)
analysis/                Python (uv project): segmentation, camera curve, results, plots, report
docs/                    this plan, measurement guide
```

The Awinic documents are marked confidential: they are not added to this repo, only register bit
meanings are quoted.

## Calibration firmware

- Full Anduril base from the fork (same hardware init, aw2016 driver, DAC), plus a calibration
  state. It uses `aw2016_write_reg()` (`lib/aw2016/aw2016.c`) for `LCTR`, `GCR2.IMAX`,
  `LCFGx.CUR`, `PWMx`, and the DAC / power path registers like `set_level_udrf()` /
  `set_power_path()` (`hw/fireflies/lume10/hwdef.c`) through one function `cal_main_raw()`.
- Calibration-only build: from Off, `1C` plays the aux sequence and `2C` the main LED sequence;
  every other button action is ignored (no ramp, turbo, strobes, menus). Aux is off in Off mode.
- A run first waits 2 s with everything off for fresh temperature / voltage readings, then starts
  with a 10 s preview at the sequence's highest brightness, which the app uses for automatic exposure.
- `cal_state` steps through the table on `EV_tick` (16 ms). Steps are about 300 ms.

### Safety (the light must never overheat or be damaged)

- **No turbo / FET path at all** in calibration code; the DD FET is never touched.
- **Current limits, enforced twice:**
  - at build time, `gen-sequence.py` rejects any step above the limits;
  - at run time, `cal_main_raw()` / the aux setter refuse out-of-range values and abort.
  Main LED limit: brightness of ramp level 50 (≈ MAX_1x7135, path 2 full or path 3 low DAC values
  only). Aux: chip maximum 30 mA per channel.
- **Temperature:** abort and switch everything off at 45 °C (light's thermal ceiling is 50 °C),
  and on any `EV_temperature_high`.
- **Battery:** abort on `EV_voltage_low` and below 3.3 V at start.
- **Time:** each run has a fixed maximum duration; the sequence table is bounded.
- **Abort on any button press.** Every exit path (end, abort, error) turns main LEDs, buck and aux
  off and returns to Off mode; errors are signalled with a distinct blink.
- No other Anduril function is reachable in this build (tested for 1–15 clicks and holds).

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
- The same limit checks run in `gen-sequence.py` on the real tables.
- Code review of the calibration code before flashing.
- On the light: first the aux sequence, then the main LED sequence, with the light in hand.

## Measurement app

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
(known curve, noise, clock drift).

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
