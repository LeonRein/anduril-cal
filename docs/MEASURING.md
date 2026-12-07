# Measuring

## What you need

- The light with the calibration firmware (see below), a charged battery (> 3.5 V).
- An Android phone with the app from `native/` ([native/README.md](../native/README.md)): RAW
  capture and 240 fps high-speed video are needed (tested: Pixel 10 Pro XL). Run the app's
  **Camera test** once on a new phone.
- A white, matte card (printer paper is fine) and a dark room.
- Something to hold phone and light still (a stand, books, tape).

## Flash the calibration firmware

```bash
./firmware/build.sh      # -> build/out/anduril-cal.fireflies-lume10.hex, and the run files in runs/
```

Flash the `.hex` with the UPDI tool you normally use for the light, for example Anduril's
`bin/flash-avr32dd20.sh` (in `anduril/`) or `avrdude` / `pymcuprog` with a serial UPDI adapter. Back up the light's
flash and EEPROM first if you want to go back to its exact factory firmware. No EEPROM image is
needed: the calibration firmware never loads saved settings.

The app must have the run files of this build (they carry a hash that the light also sends):
rebuild and reinstall the app after a firmware change that changed `runs/` (`native/build.sh
--install`), or push the new run files to the phone (see native/README.md).

In the calibration firmware, `N` clicks from Off start run `N`; nothing else is reachable.

## Runs

| Run | Light | Sections (setup) | Time |
|---|---|---|---|
| 1 `selftest` | `1C` | a short check of the app and the camera (RAW, then 240 fps), main LED 10–30 cm from the card; one `1C` in between | about 1 min |
| 2 `aux` | `2C` | aux LEDs red, green, blue, one after another without a click (head a few cm from the card, aux LEDs pointing at it) | about 8 min |
| 3 `white` | `3C` | aux white (same setup as `aux`, no click): colour balance, each LED against its current, the white table rows (also down the aux ramp), then two warm-up sections (1800 K and 6500 K, about 3 min each) | about 9 min |
| 4 `main` | `4C` | main LED bright (light 10–30 cm from the card or a white wall), then the light waits with the red aux blink: put a sheet of paper directly on the head, click `1C`, main LED dim (the camera films the lit paper) | about 6 min plus the paper change |

In one session: `1C` first (does the app work?), then `2C` and `3C` with the same setup, `4C` last.
For `3C` use a card without optical brighteners (they glow under blue and make the white look
cooler), and keep the light still on the table for the warm-up sections.

Phone: about 20–40 cm from the lit spot (or the lit paper), so the spot fills the square in the
middle of the preview. Room light off, no screens shining onto the card.

## Doing a run

1. In the app tap the run. It shows the setup of the first section and the button to press.
2. Set up the light and phone, then press that button on the light.
3. The light is on steadily for 5 s: aim the camera so the spot is in the square. Then hands off.
4. The light plays a short pulse code (the app reads it), then the measurement. The app sets the
   exposure itself (no click needed, see "When the app sets the exposure" in
   [native/README.md](../native/README.md)) and records each section through to its end, then the
   next one.
5. Only when the physical setup must change (the paper on the head in the main run) the red aux
   LED blinks (¼ s on, ¾ s off) and the app vibrates and says what to change. Change the setup,
   then click the light once (`1C`). The light waits up to 10 min; aim again during the next 5 s
   of steady light.
6. The app says "Done" when all sections are recorded.

Pressing the button may shake things a little: that is fine, aiming and the exposure setup come
after it. What must not happen is movement during the measurement of a section. If the light is
too bright for the camera even at the shortest exposure, the app says so: move the light further
away and start again.

Results go to `Download/anduril-cal/<run>_<time>/` on the phone (and the app folder, for `adb
pull`). Copy the folder to the computer, e.g. into `data/native/`.

## The light during a run

- It waits 2 s dark (fresh temperature and voltage readings), then plays the sections.
- A click stops the run at once; everything turns off. While it waits for a setup change, any
  click other than `1C` stops it.
- Red aux blinks after a stop by the light itself: 2 = too warm (≥ 45 °C), 3 = battery low,
  4 = time limit, 5 = invalid step, 6 = no `1C` within 10 min while waiting. It does not start
  above 40 °C or below 3.3 V.

## Analyse

```bash
cd analysis && uv run run.py ../data/native/<run>_<time> --out ../results/
```

The run file is found by the hash the light sent. Recordings of the first session with the web app
(`data/*.json`): `uv run analysis/run.py data/*.json --out results/` from the repository root.
Details: [analysis/README.md](../analysis/README.md).

## Afterwards

Flash the light's normal firmware again (and its EEPROM settings, if you backed them up).

## Applying the results (E12 / Lume10)

1. Analyse a main run (above). `results/mainlow.md` must show a path 1 → 2 fit (G, d0),
   `results/main.md` a path 2 → 3 fit.
2. Preview the recomputed main ramp (levels 1–50; path 3 stays as it is):
   ```bash
   python3 tools/lume10_ramp.py --anduril anduril --main results/main.json --mainlow results/mainlow.json
   ```
   `--write` patches the ramp table in that Anduril tree.
3. Build your Anduril firmware with that ramp and flash it as usual.

The aw2016 current range factors are already in the fork (`AW2016_RANGE_UNITS`, from `results/aux.json`).
