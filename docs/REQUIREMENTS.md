# Measurement requirements

What the calibration runs must deliver, how accurately, and what each value is for.
A measurement session is only worth doing when `analysis/tests/test_requirements.py` passes:
it plays the real `sequences/*.json` through `synth.py` (realistic camera: 8-bit, noise,
per-channel gamma, clock error and drift, dropped frames, the app's 1× / 8× passes) and checks
every requirement below on the analysis output, for several random seeds.

"σ" is the 1-sigma uncertainty the analysis reports; "measured" means inside the range covered by
a linear ruler (not extrapolated by a model).

## aw2016 aux chip (aux sequence)

| ID | Quantity | Requirement | Used for | Source blocks |
|---|---|---|---|---|
| A1 | Exponential PWM → linear equivalent f(p) for p = 24, 75, 127, 150 | measured, σ ≤ 3 % | converting loneoceans' by-eye standby and breathing values to linear PWM (fork, bug report) | exp-low-red, exp-curve |
| A2 | f(p) for p = 2 and 6 | measured, σ ≤ 10 % | same, the dimmest standby rows ("barely visible") | exp-low-red (dim ruler) |
| A3 | f(p) for p ≥ 24, whole curve | σ ≤ 2 % where measured | bug report, emulator model of the chip | exp-curve, exp-low-red |
| A4 | Current range ratios 5→10, 10→15, 15→30 mA | σ ≤ 0.3 % each; 5→30 consistent with the product within 3σ | correcting the auto-ranging multipliers, so range changes show < 1 % steps | range-* |
| A5 | Linearity of the linear PWM mode (PWM ruler vs CUR ruler) | deviation ≤ 1 % | validates the ruler assumption | ruler-pwm, ruler-cur |
| A6 | Same exponential curve on red, green and blue | ratio within 1 ± 0.02 where both are measured | validates combining the colors, and applying the converted values to all three | exp-curve, exp-low-red, exp-check-blue |

## Lume10 main LED (main sequence)

| ID | Quantity | Requirement | Used for | Source blocks |
|---|---|---|---|---|
| M1 | Path 2 → 3 gain ratio and path 3 offset (DAC 12…18 at 1.024 V) | gain σ ≤ 0.3 %, offset σ ≤ 0.2 DAC counts | a ramp table without the step at level 50 → 51 (< 1 %) | path23-* |
| M2 | Path 1 → 2 gain ratio | σ ≤ 2 % | the step at level 5 → 6 (moon levels) | mainlow: path12-* |
| M3 | Vref ratio 2.5 V / 1.024 V on path 2 | σ ≤ 0.3 % | validation (expected 2.441) | vref |
| M4 | Level-to-level ratios of the current ramp, levels 3 … 53 (levels 1–2 where measurable) | σ ≤ 1 % per step | checking the result, finding other steps | mainlow: ramp (levels 1–12); main: ramp (levels 6–53) |

Levels 1 and 2 (moon) are below what the phone camera resolves: in the first dim run, level 1
stayed at the camera's black clamp even at 8× the exposure set on level 12 (the camera crushes
everything below about 1/1000 of the preview). The dim run's long pass therefore uses ×24 (the
ISO limit), and its setup check only requires the path 1 → 2 reference step.

## Assumptions (not measured)

- The current ranges (GCR2.IMAX) are global, so their ratios are the same for red, green and blue.
- The exponential curve does not depend on CUR (the dim red ruler at CUR 1 is scaled onto the
  CUR 15 ruler from their overlap, which does not need this assumption; converting the standby rows,
  which use CUR 4:1:1, does).
- The main LED output is proportional to the DAC value within one path and Vref (offset only on path 3,
  which is fitted).
- The light does not move relative to the camera during a pass after its preview (between passes it may:
  each pass has its own rulers, and the exponential curve is merged with a fitted scale).

## Not in scope

Absolute brightness (lumens, mA), color balance of the aux LEDs, the DD FET turbo.
