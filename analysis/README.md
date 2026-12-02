# analysis

Turns camera recordings of the calibration sequences into light ratios: the aw2016 exponential PWM
curve and the linear equivalents of the key PWM values (loneoceans' standby rows p = 2, 6, 24, 75 and
p = 127, 150), the aw2016 current range ratios, the Lume10 power path ratios and offsets, the Vref
ratio and the main LED ramp.

## Usage

From the repository root:

```bash
uv run analysis/run.py data/aux-1x.json data/aux-8x.json --sequence sequences/aux.json --out results/
uv run analysis/run.py data/main-1x.json.txt data/main-8x.json.txt --sequence sequences/main.json --out results/
```

One or more recordings of the same sequence (the app's 1× and 8× exposure passes). Files are read by
content, so the app's `.json.txt` fallback works too. Options: `--channel g|r|b|luma|max` (camera
channel for the main LED; default: the recording's `channel` if r/g/b, else g; aux steps always use
the channel of their LED's color), `--name` (output base name, default: the sequence name),
`--no-drift` (constant MCU tick rate).

App v4 fields that are used: `sequence` (must match `--sequence`), `pass` ("1x"/"8x", older "short"/
"long", shown as "1× exposure"/"8× exposure"), `exposureFactor` (reported), `previewStartT` (narrows
the sync search), `aeLog` (frames up to its last entry, the exposure lock, are not used for any
measurement; setting changes before the lock are expected), `lockedSettings` (compared with
`settingsEnd`), `aeConverged`, `channel`, `stopReason` and `notes` (reported).

Output in `--out`:

- `<name>.json`: all numbers. `recordings[]` per recording (timing fit, warnings, camera response,
  results, per-step table with time window, frame count, mean, standard error, saturation, dark level,
  linearized light), `merged` the combined results. Every result is `{value, sigma, valid}`.
- `<name>.md`: report with the main tables.
- `<name>_timing.png` (signal and step windows), `<name>_response.png` (camera response and ruler
  residuals), `<name>_comparisons.png` (zero crossings), `aux_exp_curve.png`, `main_ramp.png`.

Synthetic recordings and tests:

```bash
cd analysis
uv run synth.py ../sequences/aux.json /tmp/aux-1x.json --exposure 1x --scenario card
uv run pytest
```

## Synthetic data and the requirements test

`synth.py` plays a sequence through a model of the light, the phone camera and the app
(`synth.CAMERA`, `synth.SCENARIOS`; conservative choices are marked "(c)" there):

- the app's auto exposure puts the preview at ~200/255 (aux: G channel; main: brightest channel)
  with < 0.1 % saturated pixels, then locks; the 8× pass multiplies the exposure time up to one
  frame (33 ms), the rest by ISO;
- per work pixel: photon shot noise (3000 e⁻ per sensor pixel at full scale and base ISO, 20 sensor
  pixels per work pixel) and read noise (3 e⁻), ±20 % uneven illumination, black level crushed by
  ~1 count, sRGB tone curve with a different exponent per channel (R 1.12, G 1.04, B 1.0), 8 bit;
  only 256 work pixels are simulated (the app averages 16384: per-frame noise 8× too high, (c)),
  plus 0.2 % frame-wide light noise and 0.03 counts black level jitter;
- red and blue LEDs give 0.7× the camera signal per mA of green (c); LED drift −1 % over a run;
  MCU clock ±5 % with drift; dropped frames, time stamp jitter.

Scenarios (signal levels above dark, counts 0…255, from one simulated run):

| scenario | pass | exposure | dark noise / frame | green ruler q=1 | red dim ruler q=1 | red exp p=2 | red exp p=24 |
|---|---|---|---|---|---|---|---|
| `card`: aux LED on a white card ~3 cm away (~100 cd/m²) | 1× | 8 ms, ISO 400 | 0.11 | 2.9 | 0.4 | 0.3 | 0.8 |
| | 8× | 33 ms, ISO ~780 | 0.16 | 23 | 5.2 | 5.0 | 10 |
| `diffuser`: paper diffuser on the light head | 1× | 4 ms, ISO 100 | 0.07 | 3.5 | 0.3 | 0.3 | 0.9 |
| | 8× | 32 ms, ISO 100 | 0.06 | 25 | 6.4 | 6.0 | 11 |

| scenario | pass | exposure | dark noise / frame | level 1 | level 6 | level 53 |
|---|---|---|---|---|---|---|
| `wall`: main LED on a white card / wall | 1× | 4 ms, ISO 100 | 0.09 | 0.1 | 11 | 214 |
| | 8× | 32 ms, ISO 100 | 0.03 | 2.4 | 46 | saturated |

`tests/test_requirements.py` plays the real `sequences/*.json` (1× + 8× pass, 5 seeds, random clock
error, drift and start) per scenario through `run.analyze_files` and checks docs/REQUIREMENTS.md.
`uv run python tests/test_requirements.py` prints the table (worst sigma over the seeds, margin);
`uv run pytest -m "not requirements"` runs the other tests only.

## Method

1. **Timing.** The MCU tick (nominal 64 Hz) may be off by several percent and the recording starts
   at an unknown time. The signal (R + G + B, which shows every LED) is binarized (bright / dark) and cross-correlated with the predicted
   on/off pattern of the start sync (dark start wait, preview, dark, 3 flashes, dark) over tick rates
   ±6 %, then with the end sync (dark, 2 flashes, dark) near its predicted position. Then a fine fit:
   at every step boundary with enough contrast the time where the signal crosses half way between
   the two step levels is one observation; a robust fit `t(tick) = c0 + c1 u + c2 u²` (linear drift
   of the tick rate) over a few hundred boundaries, grown from both ends towards the middle.
2. **Segmentation.** Every step is measured in one camera channel: aux steps driving one LED (from
   CUR, not from block names) in the channel of that color, main steps in the main channel. Each
   channel has its own dark level and camera response. Only frames after the exposure lock, only the
   middle 60 % of every step; 20 % trimmed mean per step. Dark level: a smooth fit over all DARK
   steps (interpolation if the dark level varies more than that). The standard
   error uses the step's own frame spread, shrunk towards the typical spread of steps at the same
   level. The dark level is subtracted.
3. **Camera response** (per recording and camera channel, from the recording itself). Ruler steps
   have light ∝ a known setting: aux linear PWM q (grouped per block, IMAX, LED and CUR), main DAC
   within one power path and Vref (paths 1 and 2; path 3 has an offset). Units: green = linear PWM q
   at 5 mA, CUR 15 (block `ruler-pwm`); other channels: their largest ruler group (red: block
   `exp-low-red`, 30 mA, CUR 15); main = DAC counts of path 2 at 1.024 V. One weighted least-squares fit gives a smooth
   monotone curve log(light) = h(log(camera − dark)) (cubic B-spline with a small smoothness
   penalty) and the unknown scale of every other ruler group; groups are added only if they overlap
   the range covered so far. For main, whose groups span several blocks, a common linear LED drift
   is fitted as well. Saturated steps (> 0.1 % saturated pixels) and steps too close to dark are
   dropped. Absolute results are only valid inside the ruler range; comparisons may extrapolate a
   little (near equality only local monotonicity matters).
4. **Results.**
   - Exp curve f(p): light of exponential PWM p / linear PWM 255 at the same IMAX / CUR / LED, per
     block with exponential steps (green `exp-curve`, red `exp-low-red`), normalized by the block's
     linear-255 anchors interpolated in time (corrects slow drift). Without unsaturated anchors (8×
     exposure, the bright red block) by the linear ruler of the same setting (f = s / (255 · scale)).
   - Comparisons (current ranges, power paths, Vref): for every candidate,
     `rel = cand / mean(previous ref, next ref) − 1` (adjacent references cancel drift), a weighted
     line through the 12 candidates nearest the sign change, zero crossing x*.
     Range ratio = 255 / q*; power paths R(d) = a* · 2.5 / (d · 1.024) and a fit
     `L(d) = G · (d − d0)` with `L = a* · 2.5 / 1.024` (reference light in candidate-path DAC counts
     at 1.024 V, nominal Vref ratio); Vref ratio = a* / 400.
   - Ramp: level-to-level light ratios (and the product: brightness relative to level 1).
   - Ruler consistency: CUR ruler (block `ruler-cur`) linearized with the PWM ruler; 1 if both are
     linear.
5. **Merge.** Per quantity, the valid estimates with standard error within 3× of the best one,
   inverse-variance weighted. Exp curve: every block × recording is a series; series without anchors
   are scaled onto the anchored series of the same LED in the overlap (never across LEDs); then all
   series are combined into one f(p), assuming the curve is the same for every LED. That is checked:
   f_red / f_green over the overlap is reported (`led_check`).
6. **Key values** p = 2, 6, 24, 75, 127, 150: f(p) and q = 255 · f(p) with sigma, "measured" where
   the merged curve has a value, else "extrapolated" with a model fitted on the measured range:
   `loglinear` (ln f = a + b p) or `quant12` (exponential on a 12-bit duty grid with a 1-LSB floor),
   whichever fits better (reduced chi², residuals reported). The sigma of an extrapolated value
   combines the model's statistical sigma with the difference to the other model. Uncertainties include camera noise and the response-curve fit (not
   model errors such as non-linear rulers).

## Assumptions and limits

- **Lowest measurable f(p) ≈ 1/255.** An exponential step can only be linearized inside the camera
  range covered by a linear ruler, and the lowest linear step at a given setting is q = 1, i.e.
  f = 1/255. More light (the red block) does not lower this limit, so with the current sequence
  p = 2, 6, 24, 75 (f ≈ 2.4e-4 … 2.9e-3) are extrapolated. A dim linear ruler at the same setting
  except CUR, e.g. red 30 mA CUR (1, 0, 0) with q = 1…255 in the `exp-low-red` block, extends the
  ruler down to 1/(15·255) ≈ 2.6e-4: then all p ≥ 1 are measured, p ≥ 24 to < 1 %, the floor
  region (p ≤ ~21) to a few % (test `test_dim_red_ruler`, with a test-only sequence variant). This uses CUR linearity only for the stitching of the two
  rulers' scales, which the analysis fits in the overlap, so it does not have to be exact.
- The exponential curve is assumed to be the same for every LED channel (checked in the overlap).

- Linear aw2016 PWM (LCTR.EXP = 1) and the DAC within one power path / Vref are proportional to light
  (path 3 has an offset and is not used as a ruler; path 1 and 2 offsets are assumed zero, so the
  Vref ratio and R12 include any path 2 offset).
- R(d) uses the nominal 2.5 / 1.024 V ratio; divide by the measured `ratio_vs_nominal` to correct.
- Frame time stamps have a constant offset to the exposure (absorbed in the fitted start time).
- The sequence JSON is the one the firmware ran (`tools/sequences.py`).

## Layout

```
run.py           command line
synth.py         synthetic recordings with known parameters (true values in TRUTH)
anducal/io.py        load and check sequences and recordings
anducal/timing.py    sync, tick rate, drift
anducal/segment.py   step windows, robust means, dark level
anducal/response.py  camera response from the ruler steps
anducal/measure.py   results of one recording
anducal/merge.py     combine recordings
anducal/report.py    JSON, Markdown, plots
anducal/expmodel.py  models of the exp curve for extrapolation
tests/           pytest: synthetic 1× + 8× recordings, parameters recovered within 1 %
```
