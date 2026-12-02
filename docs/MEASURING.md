# Measuring

## What you need

- The light with the calibration firmware (see below), a charged battery (> 3.5 V).
- A phone with Chrome and the app: https://leonrein.github.io/anduril-cal/
- A white, matte card (printer paper is fine) and a dark room.
- Something to hold phone and light still (a stand, books, tape).

## Setup

- Light: lay it so it shines onto the card from 10–30 cm. The aux LEDs are much dimmer than the
  main LED, so for the aux runs put the head close to the card (a few cm).
- Phone: point the camera at the lit spot on the card, about 20–40 cm away, so the spot fills the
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

Two runs, each with two passes. The light plays the same sequence in both passes; only the
camera exposure differs (1× and 8×), so the analysis gets both the bright and the dim steps.

1. In the app tap **Aux LEDs**, wait for "press 1C", click `1C` on the light.
   Pass 1 of 2 (1× exposure) runs about 3.5 min. Then the app says "Pass 2 of 2 (8× exposure):
   press 1C again": click `1C` once more.
2. Tap **Main LED**, same with `2C` (about 4 min per pass). Move the light back first if the spot
   is very bright.

The app locks focus and white balance, waits for the light's 10 s preview, sets the exposure itself,
records, and stops on its own. Share the recordings to the laptop (e.g. to yourself by mail /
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
# the two aux recordings (1× and 8× exposure), then the two main recordings
uv run analysis/run.py data/<aux pass 1> data/<aux pass 2> --sequence sequences/aux.json --out results/
uv run analysis/run.py data/<main pass 1> data/<main pass 2> --sequence sequences/main.json --out results/
```

## Afterwards

Flash the normal firmware again (see `~/checkout/flashlights/lights/fireflies-e12-eclipse.md`).
