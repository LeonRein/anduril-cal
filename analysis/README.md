# analysis

Turns camera recordings of the calibration sequences into light ratios: the aw2016 exponential PWM
curve, linear equivalents of loneoceans' standby rows, the aw2016 current range ratios, the Lume10
power path ratios and offsets, the Vref ratio and the main LED ramp.

## Usage

From the repository root:

```bash
uv run analysis/run.py data/aux-short.json data/aux-long.json --sequence sequences/aux.json --out results/
uv run analysis/run.py data/main-short.json data/main-long.json --sequence sequences/main.json --out results/
```

One or more recordings of the same sequence (typically a short and a long exposure). Options:
`--channel g|r|b|luma` (default `g`), `--name` (output base name, default: the sequence name),
`--no-drift` (constant MCU tick rate).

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
uv run synth.py ../sequences/aux.json /tmp/aux-short.json --exposure short
uv run pytest
```

## Method

1. **Timing.** The MCU tick (nominal 64 Hz) may be off by several percent and the recording starts
   at an unknown time. The signal is binarized (bright / dark) and cross-correlated with the predicted
   on/off pattern of the start sync (dark start wait, preview, dark, 3 flashes, dark) over tick rates
   ±6 %, then with the end sync (dark, 2 flashes, dark) near its predicted position. Then a fine fit:
   at every step boundary with enough contrast the time where the signal crosses half way between
   the two step levels is one observation; a robust fit `t(tick) = c0 + c1 u + c2 u²` (linear drift
   of the tick rate) over a few hundred boundaries, grown from both ends towards the middle.
2. **Segmentation.** Only the middle 60 % of every step; 20 % trimmed mean per step. The standard
   error uses the step's own frame spread, shrunk towards the typical spread of steps at the same
   level. Dark level: DARK steps, interpolated in time, subtracted.
3. **Camera response** (per recording, from the recording itself). Ruler steps have light ∝ a known
   setting: aux linear PWM q (grouped per block, IMAX and CUR), main DAC within one power path and
   Vref (paths 1 and 2; path 3 has an offset). Units: aux = linear PWM q at 5 mA, CUR 15 (block
   `ruler-pwm`); main = DAC counts of path 2 at 1.024 V. One weighted least-squares fit gives a smooth
   monotone curve log(light) = h(log(camera − dark)) (cubic B-spline with a small smoothness
   penalty) and the unknown scale of every other ruler group; groups are added only if they overlap
   the range covered so far. For main, whose groups span several blocks, a common linear LED drift
   is fitted as well. Saturated steps (> 0.1 % saturated pixels) and steps too close to dark are
   dropped. Absolute results are only valid inside the ruler range; comparisons may extrapolate a
   little (near equality only local monotonicity matters).
4. **Results.**
   - Exp curve f(p): light of exponential PWM p / linear PWM 255 at the same setting, normalized by
     the linear-255 anchors interpolated in time (corrects slow drift). Without unsaturated anchors
     (long exposure) f = light / 255 ruler units, and the merge scales it onto the anchored curve in
     the overlap.
   - loneoceans' rows (5 mA, CUR green 1): light / (light per q of the linear rows of the same block)
     = equivalent linear PWM q; fraction = q / 255. These are dim; the report also lists f(p) from the
     exp curve (same p at CUR 15).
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
   inverse-variance weighted. Uncertainties include camera noise and the response-curve fit (not
   model errors such as non-linear rulers).

## Assumptions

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
tests/           pytest: synthetic short + long recordings, parameters recovered within 1 %
```
