# Measuring

## What you need

- The light with the calibration firmware (see below), a charged battery (> 3.5 V).
- A phone with Chrome and the app: https://leonrein.github.io/anduril-cal/
- A white, matte card (printer paper is fine) and a dark room.
- Something to hold phone and light still (a stand, books, tape).

## Setup

Each run has its own light setup (the app's buttons say it too):

| Run | Light button | Light |
|---|---|---|
| Aux LEDs | `1C` | head a few cm from the card (the aux LEDs are much dimmer than the main LED) |
| Main LED (bright) | `2C` | 10–30 cm from the card |
| Main LED (dim) | `3C` | a sheet of paper directly on the light head; the camera films the lit paper |

- Phone: point the camera at the lit spot (or the lit paper), about 20–40 cm away, so it fills the
  marked square in the middle of the picture. Nothing in the picture may move during a run.
- Room light off, no screens shining onto the card.

## Flash the calibration firmware

```bash
cd ~/checkout/anduril-cal && ./firmware/build.sh
cd ~/checkout/flashlights && ./tools/updi-flash.py \
  ~/checkout/anduril-cal/build/out/anduril-cal.fireflies-lume10.hex \
  --backup dumps/e12-lume10_2026-12-02_172558
```

No EEPROM image: the calibration firmware never loads saved settings.

## Runs

Three runs, each with two passes. The light plays the same sequence in both passes; only the
camera exposure differs (1× and 8×), so the analysis gets both the bright and the dim steps.

1. In the app tap **Aux LEDs**, wait for "press 1C", click `1C` on the light.
   Pass 1 of 2 (1× exposure) runs about 3.5 min. Then the app says "Pass 2 of 2 (8× exposure):
   press 1C again": click `1C` once more.
2. **Main LED (bright)**, same with `2C` (about 4 min per pass).
3. **Main LED (dim)**, same with `3C`, with the paper on the light head.

The first ~40 s of pass 1 are a setup check. It stops the run (with a sound) only for problems
that make it useless: too few or uneven camera frames, a camera that keeps adjusting its exposure
or ignores it, and on the dim run a lowest level the camera cannot see. Then click the light once
to stop it, fix the setup and start again. Anything else (for example clipped brightest steps) is
only a note. Every pass is downloaded as soon as it ends, also when it was stopped.

The app locks focus and white balance, waits for the light's 10 s preview, sets the exposure itself,
records, and stops on its own. Copy the recordings (from Downloads) to the laptop (e.g. to yourself by mail /
Drive) into `~/checkout/anduril-cal/data/`. Pressing the button may shake things a little: that is
fine, the exposure is set only during the preview, and each pass calibrates itself (a slightly
different position in pass 2 is fine too). What must not happen is movement during the 3–4 minutes
of measurement after the preview. Single passes can be repeated under "Advanced".

## The light during a run

- It waits 2 s dark, then shows a 10 s steady preview, then the measurement.
- A click stops the run at once; everything turns off.
- Red aux blinks after a stop by the light itself: 2 = too warm (≥ 45 °C), 3 = battery low,
  4 = time limit, 5 = invalid step. Nothing else in the light reacts to the button.

## Analyse

```bash
cd ~/checkout/anduril-cal
# all recordings at once; the sequence of each one is found automatically
uv run analysis/run.py data/*.json --out results/
```

## Afterwards

Flash the normal firmware again (see `~/checkout/flashlights/lights/fireflies-e12-eclipse.md`).

## Applying the results (E12 / Lume10)

1. Analyse the dim run (the bright run of the first session is in `results/main.json`):
   ```bash
   uv run analysis/run.py data/mainlow-1x_<new>.json data/mainlow-8x_<new>.json --out results/
   ```
   `results/mainlow.md` must show a path 1 → 2 fit (G, d0).
2. Preview the recomputed main ramp (levels 1–50; path 3 stays as it is):
   ```bash
   python3 tools/lume10_ramp.py --anduril ~/checkout/anduril --main results/main.json --mainlow results/mainlow.json
   ```
3. Build the E12 firmware (fork branch `aw2016-calibrated` + this ramp + half-speed hue, EEPROM
   preset) into `~/checkout/flashlights/firmware/fork-<commit>-e12-cal/`, then flash as its README says:
   ```bash
   ~/checkout/flashlights/tools/build-e12-fork.sh
   ```
The aw2016 current range factors are already in the fork (`AW2016_RANGE_UNITS`, from `results/aux.json`).
