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

Each pass in the app: tap the pass button, wait for "press 1C / 2C", then click the light.
The app locks focus and white balance, waits for the light's 10 s preview, sets the exposure itself,
records, and stops on its own (aux about 3.5 min, main about 4 min). Then share the recording to the
laptop (e.g. to yourself by mail / Drive) into `~/checkout/anduril-cal/data/`.

1. Aux – pass 1 (short), light: `1C`
2. Aux – pass 2 (long), light: `1C`
3. Main – pass 1 (short), light: `2C` (move the light back so the spot is not too bright)
4. Main – pass 2 (long), light: `2C`

Between passes nothing in the setup may move (the app compares passes of the same sequence).

## The light during a run

- It waits 2 s dark, then shows a 10 s steady preview, then the measurement.
- A click stops the run at once; everything turns off.
- Red aux blinks after a stop by the light itself: 2 = too warm (≥ 45 °C), 3 = battery low,
  4 = time limit, 5 = invalid step. Nothing else in the light reacts to the button.

## Analyse

```bash
cd ~/checkout/anduril-cal
# the two aux recordings (short and long pass), then the two main recordings
uv run analysis/run.py data/<aux pass 1> data/<aux pass 2> --sequence sequences/aux.json --out results/
uv run analysis/run.py data/<main pass 1> data/<main pass 2> --sequence sequences/main.json --out results/
```

## Afterwards

Flash the normal firmware again (see `~/checkout/flashlights/lights/fireflies-e12-eclipse.md`).
