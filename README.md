# anduril-cal

Brightness calibration for Anduril flashlights with a smartphone camera.

The light runs a calibration firmware that plays fixed sequences of brightness settings; a phone
app films them; a Python analysis turns the recordings into the numbers a ramp needs (PWM curves,
current range ratios, power path ratios, level-to-level steps). First target: Fireflies E12 Eclipse
with the Lume10 driver (aw2016 aux chip). Runs on the light: `1C` app self test, `2C` aux LEDs (red,
green, blue), `3C` aux white (colour balance, current, the fork's white table, warm-up), `4C` main LED
(bright, then dim).

- `firmware/` – calibration firmware: my Anduril fork (`anduril/` submodule) plus a calibration
  mode that plays measurement runs, with safety cut-offs and tests in an emulator (`emu/`).
- `native/` – the measurement app for Android (Camera2 RAW and 240 fps video), see
  [native/README.md](native/README.md).
- `runs/` – the run files (written by `tools/sequences.py`), shared by firmware, app and analysis.
- `analysis/` – Python analysis: turns the recordings into PWM curves, range and path ratios.
- `app/`, `sequences/` – the first measurement app (web app for Chrome, GitHub Pages) and its
  sequences. Frozen: kept for the recordings of the first session (`data/*.json`), no new runs.

How to measure: [docs/MEASURING.md](docs/MEASURING.md). Light ↔ app protocol and file formats:
[docs/RUNS.md](docs/RUNS.md). Status and plan: [docs/PLAN.md](docs/PLAN.md).

## Setup

```bash
git clone --recurse-submodules https://github.com/LeonRein/anduril-cal
```

Firmware build needs `avr-gcc` and `avr-libc`; the app needs the Android SDK and JDK 17 (no
Gradle); the analysis uses `uv`.
