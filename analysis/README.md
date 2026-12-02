# analysis

Turns camera recordings of the calibration sequences into light ratios: the aw2016 exponential PWM
curve and the linear equivalents of the key PWM values (loneoceans' standby rows p = 2, 6, 24, 75 and
p = 127, 150), the aw2016 current range ratios, the Lume10 power path ratios and offsets, the Vref
ratio and the main LED ramp. Sequences: `aux`, `main` (path 2 → 3, Vref, ramp levels 6–53, on a
card / wall) and `mainlow` (path 1 → 2, ramp levels 1–12, through a paper diffuser on the head).

## Usage

From the repository root:

```bash
uv run analysis/run.py data/*.json --out results/
uv run analysis/run.py data/aux-1x.json data/aux-8x.json --sequence sequences/aux.json --out results/
```

Recordings (the app's 1× and 8× exposure passes of one or more sequences) are grouped by sequence and
matched to the timeline they were recorded with: the current `sequences/*.json`, or an older one in
`analysis/legacy_sequences/` (by the recording's `sequenceInfo.total_ticks`, app v7; without it by the
best start / end sync match). The first session (`data/`, 2026-12-02) used the sequences of commit
7275c40, kept as `legacy_sequences/aux_7275c40.json` and `main_7275c40.json`; `uv run analysis/run.py
data/*.json --out results/` reproduces `results/`. `--sequence` forces one timeline for all files (an
error if a recording's `sequenceInfo.total_ticks` does not match). With `main` and `mainlow` (or an
old `main` alone) also `ramp_combined.json` / `.md`: the ramp 1–53 from all of them, levels in both
sequences (6–12) combined, with their agreement (z).

Files are read by content, so the app's `.json.txt` fallback works too. Options: `--channel g|r|b|luma|max` (camera
channel for the main LED; default: the recording's `channel` if r/g/b, else g; aux steps always use
the channel of their LED's color), `--name` (output base name, default: the sequence name),
`--no-drift` (constant MCU tick rate), `--name` (one sequence only).

App fields that are used: `sequence` and `sequenceInfo.total_ticks` (choose / check the timeline),
`pass` ("1x"/"8x", older "short"/"long", shown as "1× exposure"/"8× exposure"), `exposureFactor`
(reported), `previewStartT` (narrows the sync search), `aeLog` and `exposureLockedT` (the exposure lock:
the later of exposureLockedT and the last aeLog entry; frames before it are not used for any
measurement, the camera response or the dark level; setting changes before it are expected; aeLog
entries with phase "probe" mark the probe's exposure switches), `lockedSettings` (compared with
`settingsEnd`), `aeConverged`, `channel`, `stopReason` and `notes` (reported).

**Probe section** (sequences since the mainlow split): right after the start sync, steps tagged
`probe-bright` / `probe-dim` with dark gaps; in the 1× pass the app switches to 8× exposure for the
probe-dim steps and back. Probe steps are never measured, never rulers, never dark-level steps, and
step boundaries next to them are not used for timing.

Output in `--out`:

- `<name>.json`: all numbers, `timeline` (the sequence file used). `recordings[]` per recording (timing fit, warnings, camera response,
  results, per-step table with time window, frame count, mean, standard error, saturation, dark level,
  linearized light), `merged` the combined results. Every result is `{value, sigma, valid}`.
- `<name>.md`: report with the main tables. Main LED ramp: the direct level-to-level ratio and,
  where a step crosses a power path or stays on path 3, the ratio predicted by the comparison fit
  (`ratio_from_fit`, e.g. "step 50→51 from path23 fit: …"); the fit's ratio is used where the direct
  one is invalid (saturated levels 51–53 in the first session).
- `ramp_combined.json` / `.md` (main LED, see above).
- `<name>_timing.png` (signal and step windows), `<name>_response.png` (camera response and ruler
  residuals), `<name>_comparisons.png` (zero crossings), `aux_exp_curve.png`, `main_ramp.png`.

Synthetic recordings and tests:

```bash
cd analysis
uv run synth.py ../sequences/aux.json /tmp/aux-1x.json --exposure 1x --scenario card
uv run synth.py ../sequences/mainlow.json /tmp/mainlow-8x.json --exposure 8x --scenario diffuser-main
uv run pytest
```

## Synthetic data and the requirements test

`synth.py` plays a sequence through a model of the light, the phone camera and the app
(`synth.CAMERA`, `synth.SCENARIOS`, `synth.TRUTH`; conservative choices are marked "(c)" there).
Calibrated on the real first session (`data/`, 2026-12-02):

- **tone curve** ("toe", fitted to the ramp levels of main-1x / main-8x): log-like at the top (~52
  counts per doubling of light), a steep toe at the bottom, light below ~0.4 % of the clipping level
  crushed to 0. Much darker at the dim end than the earlier sRGB model: 1/50 of the preview gives
  ~1.7 counts instead of ~26; the 8× pass gives only ~4× the signal of the 1× pass;
- **exponential PWM curve** of the aux chip: the measured one (piecewise linear p/510, (p − 64)/254,
  (p − 128)/127), not the datasheet-like 2^(12 (p/255 − 1)) (`TRUTH["exp_model"] = "aw2016"`, ~10–100×
  dimmer at p < 128; the unit tests in `tests/test_aux.py` use it with the old sRGB camera);
- red LED 0.4× the camera signal per mA of green (real: ~0.45 at 30 mA, ~0.25 for the CUR 1 dim
  ruler); wall exposure as in the session (17.6 ms at base ISO; 8× pass 33 ms at 3.7× ISO);
- the app's auto exposure puts the preview at ~200/255 (aux: G channel; main: brightest channel)
  with < 0.1 % saturated pixels, then locks; the 8× pass multiplies the exposure time up to one frame
  (33 ms), the rest by ISO; in the 1× pass of a sequence with a probe, 8× exposure for the probe-dim
  steps (timed a few hundred ms off), then `exposureLockedT`;
- per work pixel: photon shot noise (3000 e⁻ per sensor pixel at full scale and base ISO, 20 sensor
  pixels per work pixel) and read noise (3 e⁻), ±20 % uneven illumination, per-channel tone exponent
  (R 1.12, G 1.04, B 1.0), 8 bit; only 256 work pixels are simulated (the app averages 16384:
  per-frame noise 8× too high, (c)), plus 0.2 % frame-wide light noise and 0.03 counts black level
  jitter; LED drift −1 % over a run; MCU clock ±5 % with drift; dropped frames, time stamp jitter.

Synthetic vs real (counts above dark, same steps of the old sequences): main / wall 8× pass:
level 4 0.01 (real 0.05), level 5 0.9 (1.0), level 6 3.0 (2.7), level 9 9.8 (11.8), level 20 85 (106);
1× pass: level 12 1.2 (1.7), level 30 65 (67), level 51 199 (199). Aux / card: green ruler q = 16 1×
5.9 (8.9), 8× 55 (55); green exp p = 24 1× 3.1 (4.5), 8× 39 (41); red exp p = 24 1× 11 (25), 8× 77 (82);
red dim ruler (10 mA, CUR 1) q = 255 8× 33 (16). The synthetic dark noise is higher than the real one
(G 0.1–0.15 vs 0.01–0.07 counts per frame; the real camera crushes the dark to exactly 0).

Scenarios, current sequences (signal above dark, counts 0…255, one simulated run):

| scenario | pass | exposure | dark noise / frame | green ruler q=1 | red dim ruler q=255 | red exp p=2 | green exp p=24 |
|---|---|---|---|---|---|---|---|
| `card`: aux LED on a white card ~3 cm away (~100 cd/m²) | 1× | 8 ms, ISO 400 | 0.12 | 0 | 2.1 | 0 | 3.1 |
| | 8× | 33 ms, ISO ~780 | 0.13 | 0.09 | 34 | 0.9 | 40 |
| `diffuser`: paper diffuser on the light head | 1× | 4 ms, ISO 100 | 0.10 | 0 | 2.0 | 0 | 3.1 |
| | 8× | 32 ms, ISO 100 | 0.09 | 0 | 34 | 0.9 | 40 |

| scenario | pass | exposure | dark noise / frame | level 1 | path 2 d = 4 | level 6 | level 12 | level 30 | level 53 |
|---|---|---|---|---|---|---|---|---|---|
| `wall`: main LED on a white card / wall (main, preview level 51) | 1× | 16 ms, ISO 100 | 0.15 | | | 0 | 1.2 | 66 | 210 |
| | 8× | 33 ms, ISO ~390 | 0.02 | | | 3.1 | 24 | 170 | saturated |
| `diffuser-main`: paper diffuser on the head, ~50–100× the wall's luminance (mainlow, preview level 12) | 1× | 12 ms, ISO 100 | 0.11 | 0 | 24 | 110 | 200 | | |
| | 8× | 33 ms, ISO ~290 | 0.16 | 5.2 | 110 | 230 | saturated | | |

`tests/test_requirements.py` plays the real `sequences/*.json` (1× + 8× pass, 5 seeds, random clock
error, drift and start) per scenario through `run.analyze_files` and checks docs/REQUIREMENTS.md: aux
on `card` and `diffuser`; main on `wall` together with mainlow on `diffuser-main` (M2 and M4 levels
1–6 from mainlow, M1, M3, M4 levels 6–53 from main, M4 6–12 from both and their agreement, the
combined ramp, and the path switch steps 5→6 and 50→51 from the comparison fits).
`uv run python tests/test_requirements.py` prints the table (worst sigma over the seeds, margin);
`uv run pytest -m "not requirements"` runs the other tests only.

## Method

1. **Timing.** The MCU tick (nominal 64 Hz) may be off by several percent and the recording starts
   at an unknown time. The signal (R + G + B, which shows every LED) is binarized (bright / dark) and cross-correlated with the predicted
   on/off pattern of the start sync (dark start wait, preview, dark, 3 flashes, dark) over tick rates
   ±6 %, then with the end sync (dark, 2 flashes, dark) near its predicted position. Then a fine fit:
   at every step boundary with enough contrast the time where the signal crosses half way between
   the two step levels is one observation; a robust fit `t(tick) = c0 + c1 u + c2 u²` (linear drift
   of the tick rate) over a few hundred boundaries, grown from both ends towards the middle (each
   round keeps the line or the quadratic, whichever predicts more boundaries of the whole sequence).
   Only frames with the final exposure: after the lock, plus those between the auto exposure lock and
   the probe's first exposure switch; no boundaries next to probe steps, and boundaries next to
   heavily saturated steps (biased by up to half an exposure) only if too few others.
2. **Segmentation.** Every step is measured in one camera channel: aux steps driving one LED (from
   CUR, not from block names) in the channel of that color, main steps in the main channel. Each
   channel has its own dark level and camera response. Only frames after the exposure lock, only the
   middle 60 % of every step; 20 % trimmed mean per step. Dark level: a smooth fit over all DARK
   steps except the probe's (interpolation if the dark level varies more than that). The standard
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
   - Ramp: level-to-level light ratios (and the product: brightness relative to the first level, or
     after a level without a valid ratio relative to that level). From the comparison fits: path p at
     2.5 V, DAC a → path p + 1 at 1.024 V, DAC d: `G (d − d0) / (2.5/1.024 · a)`; on path 3
     `(d2 − d0) / (d1 − d0)` (assumes path p at 2.5 V proportional to its DAC and path p + 1 linear
     with the fitted offset; d = 20–23 is slightly outside the compared DACs 12–18).
   - Ruler consistency: CUR ruler (block `ruler-cur`) linearized with the PWM ruler: s(c)/s(15) / (c/15),
     or where it is more precise (CUR 15 saturated in the 8× pass) s(c) / (255 c/15) in the PWM ruler's
     units (same IMAX and LED); 1 if both are linear.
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

- **Lowest measurable f(p) ≈ 1/255** (relevant for the datasheet-like steep curve; the real chip's
  curve has f(2) ≈ 1/256, so all key values are measured directly). An exponential step can only be linearized inside the camera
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
legacy_sequences/  older sequence timelines (git history) for older recordings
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
