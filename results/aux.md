# anduril-cal results: aux

Timeline: `analysis/legacy_sequences/aux_7275c40.json` (15149 ticks, 712 steps)

## Key values: linear equivalents of exponential PWM p

f(p) = light of exponential PWM p / light of linear PWM 255 at the same IMAX / CUR; q = 255 · f(p) is the linear PWM with the same light.

| p | f(p) | ± | linear q | ± | status | model values (loglinear / quant12) |
|---|---|---|---|---|---|---|
| 2 | 0.003894 | 9.9e-05 | 0.993 | 0.025 | measured | 0.06163 / 0.02026 |
| 6 | 0.011805 | 8.5e-05 | 3.01 | 0.022 | measured | 0.06443 / 0.02148 |
| 24 | 0.047209 | 0.00012 | 12.04 | 0.031 | measured | 0.07872 / 0.02881 |
| 75 | 0.14691 | 0.00042 | 37.46 | 0.11 | measured | 0.1388 / 0.06519 |
| 127 | 0.25008 | 0.00048 | 63.77 | 0.12 | measured | 0.2476 / 0.1499 |
| 150 | 0.33691 | 0.00071 | 85.91 | 0.18 | measured | 0.3198 / 0.2168 |

## Recordings

| label | exposure factor | frames | tick rate (Hz) | rate drift | timing rms (ms) | dark | noise/frame | saturated steps |
|---|---|---|---|---|---|---|---|---|
| aux-1x (1× exposure) | 1× | 8861 | 64.4734 | -0.004 % | 11.9 | R 0.00, G 0.01, B 0.00 | R 0.003, G 0.069, B 0.029 | 15 |
| aux-8x (8× exposure) | 8× | 8135 | 64.4878 | +0.023 % | 12.5 | R 0.00, G 0.01, B 0.01 | R 0.002, G 0.064, B 0.092 | 234 |

- **aux-1x (1× exposure)**
  - camera response, channel R: 1 ruler groups (exp-low-red/30mA/R15), camera range 0.72 … 195.1 above dark, ruler rms 0.07 %, reduced chi² 4.23
  - camera response, channel G: 5 ruler groups (ruler-pwm/5mA/G15, range-10-15/15mA/G4, range-5-10/10mA/G4, range-15-30/30mA/G4, range-5-30/30mA/G4), camera range 1.30 … 169.1 above dark, ruler rms 1.44 %, reduced chi² 4.64
  - camera response, channel B: 1 ruler groups (exp-check-blue/10mA/B15), camera range 2.11 … 183.6 above dark, ruler rms 0.03 %, reduced chi² 0.44
  - note: 107 gaps longer than 1.5 frame intervals (dropped frames)
  - note: exposure locked at t = 65569 ms; 1253 earlier frames (auto exposure) are not used
  - note: app: lock: focusMode: OverconstrainedError
  - note: app: camera reports exposureMode "none" after asking for manual; checking by image brightness instead (use Chrome if this fails)
  - note: 9 camera setting changes before the exposure lock (auto exposure)
- **aux-8x (8× exposure)**
  - camera response, channel R: 2 ruler groups (exp-low-red/30mA/R15, exp-low-red/10mA/R1), camera range 0.39 … 191.8 above dark, ruler rms 0.23 %, reduced chi² 11.06
  - camera response, channel G: 3 ruler groups (ruler-pwm/5mA/G15, range-5-10/10mA/G4, range-5-30/30mA/G4), camera range 1.49 … 182.7 above dark, ruler rms 0.51 %, reduced chi² 5.79
  - camera response, channel B: 1 ruler groups (exp-check-blue/10mA/B15), camera range 5.71 … 188.9 above dark, ruler rms 0.03 %, reduced chi² 0.26
  - note: 47 gaps longer than 1.5 frame intervals (dropped frames)
  - note: exposure locked at t = 336238 ms; 459 earlier frames (auto exposure) are not used
  - note: app: focus and white balance kept from pass 1
  - note: app: started from the 1× pass exposure
  - note: app: camera reports exposureMode "none" after asking for manual; checking by image brightness instead (use Chrome if this fails)
  - note: 2 camera setting changes before the exposure lock (auto exposure)

## Current range ratios

| ranges | nominal | ratio (merged) | q match | aux-1x (1× exposure) | aux-8x (8× exposure) |
|---|---|---|---|---|---|
| 10-15 mA | 1.5 | 1.4595 ± 0.00047 | 174.72 ± 0.056 | 1.4595 ± 0.00047 | – |
| 15-30 mA | 2 | 1.8544 ± 0.00049 | 137.51 ± 0.036 | 1.8544 ± 0.00049 | – |
| 5-10 mA | 2 | 1.9797 ± 0.00039 | 128.81 ± 0.025 | 1.9812 ± 0.00062 | 1.9787 ± 0.0005 |
| 5-30 mA | 6 | 5.3975 ± 0.0022 | 47.244 ± 0.02 | 5.3963 ± 0.0029 | 5.3994 ± 0.0036 |

## Exponential PWM curve f(p)

Series (blocks × recordings); series without unsaturated anchors are scaled onto the anchored series of the same LED where they overlap:

| series | LED | normalization | scale | overlap points |
|---|---|---|---|---|
| aux-1x (1× exposure): exp-curve (g) | g | anchors | 1 (not scaled) |  |
| aux-1x (1× exposure): exp-low-red (r) | r | ruler exp-low-red/30mA/R15 (no unsaturated anchors) | 1 (not scaled) |  |
| aux-1x (1× exposure): exp-check-blue (b) | b | ruler exp-check-blue/10mA/B15 (no unsaturated anchors) | 1 (not scaled) |  |
| aux-8x (8× exposure): exp-curve (g) | g | ruler ruler-pwm/5mA/G15 (no unsaturated anchors) | 1.0097 ± 0.00055 | 147 |
| aux-8x (8× exposure): exp-low-red (r) | r | ruler exp-low-red/30mA/R15 (no unsaturated anchors) | 1 (not scaled) |  |
| aux-8x (8× exposure): exp-check-blue (b) | b | ruler exp-check-blue/10mA/B15 (no unsaturated anchors) | 1 (not scaled) |  |

- aux-1x (1× exposure): exp-low-red (r): normalized by its own linear ruler (no anchored series of this LED to scale it onto; slow drift between ruler and exp steps not corrected)
- aux-1x (1× exposure): exp-check-blue (b): normalized by its own linear ruler (no anchored series of this LED to scale it onto; slow drift between ruler and exp steps not corrected)
- aux-8x (8× exposure): exp-low-red (r): normalized by its own linear ruler (no anchored series of this LED to scale it onto; slow drift between ruler and exp steps not corrected)
- aux-8x (8× exposure): exp-check-blue (b): normalized by its own linear ruler (no anchored series of this LED to scale it onto; slow drift between ruler and exp steps not corrected)

Same curve for all LEDs? f_b(p) / f_g(p) over p 24–160 (8 points): mean 0.9971 ± 0.0035, reduced chi² 1.86

Same curve for all LEDs? f_r(p) / f_g(p) over p 2–100 (99 points): mean 0.9939 ± 0.0064, reduced chi² 2.57

Models fitted on the measured range p 2–255 (254 points, relative sigma < 5 %); used for extrapolation: **loglinear**

| model | formula | parameters | reduced chi² | residual rms | residual max |
|---|---|---|---|---|---|
| loglinear | `f = exp(a + b p)` | a = -2.8089, b = 0.011124, octaves_over_full_range = 4.0925 | 2533.04 | 21.54 % | 93.68 % |
| quant12 | `f = max(round(4096 * 2^(k (p - 255)/255 + c)), 1) / 4096` | k = 5.9, c = 0.224 | 26274.72 | 74.81 % | 130.37 % |

| p | f(p) | ± (rel.) | 2^(12(p/255−1)) | sources |
|---|---|---|---|---|
| 0 | – | – | 0.00024414 | |
| 1 | – | – | 0.00025224 | |
| 2 | 0.003894 | 2.54 % | 0.0002606 | aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 3 | 0.0065647 | 2.99 % | 0.00026924 | aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 6 | 0.011805 | 0.72 % | 0.00029692 | aux-1x (1× exposure): exp-curve (g), aux-1x (1× exposure): exp-low-red (r), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 8 | 0.015694 | 0.56 % | 0.00031693 | aux-1x (1× exposure): exp-low-red (r), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 16 | 0.032034 | 0.61 % | 0.00041143 | aux-1x (1× exposure): exp-low-red (r), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 24 | 0.047209 | 0.26 % | 0.00053411 | aux-1x (1× exposure): exp-curve (g), aux-1x (1× exposure): exp-low-red (r), aux-1x (1× exposure): exp-check-blue (b), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r), aux-8x (8× exposure): exp-check-blue (b) |
| 32 | 0.063602 | 0.42 % | 0.00069336 | aux-1x (1× exposure): exp-low-red (r), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 40 | 0.078892 | 0.37 % | 0.00090009 | aux-1x (1× exposure): exp-curve (g), aux-1x (1× exposure): exp-low-red (r), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 48 | 0.094349 | 0.19 % | 0.0011685 | aux-1x (1× exposure): exp-curve (g), aux-1x (1× exposure): exp-low-red (r), aux-1x (1× exposure): exp-check-blue (b), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r), aux-8x (8× exposure): exp-check-blue (b) |
| 56 | 0.10932 | 0.49 % | 0.0015168 | aux-1x (1× exposure): exp-low-red (r), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 64 | 0.1255 | 0.10 % | 0.0019691 | aux-1x (1× exposure): exp-check-blue (b), aux-8x (8× exposure): exp-check-blue (b) |
| 72 | 0.14114 | 0.31 % | 0.0025562 | aux-1x (1× exposure): exp-low-red (r), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 75 | 0.14691 | 0.28 % | 0.002819 | aux-1x (1× exposure): exp-curve (g), aux-1x (1× exposure): exp-low-red (r), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 80 | 0.15706 | 0.18 % | 0.0033184 | aux-1x (1× exposure): exp-curve (g), aux-1x (1× exposure): exp-low-red (r), aux-1x (1× exposure): exp-check-blue (b), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 88 | 0.1723 | 0.27 % | 0.0043078 | aux-1x (1× exposure): exp-curve (g), aux-1x (1× exposure): exp-low-red (r), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 96 | 0.18831 | 0.20 % | 0.0055923 | aux-1x (1× exposure): exp-curve (g), aux-1x (1× exposure): exp-low-red (r), aux-1x (1× exposure): exp-check-blue (b), aux-8x (8× exposure): exp-curve (g), aux-8x (8× exposure): exp-low-red (r) |
| 104 | 0.2046 | 0.29 % | 0.0072597 | aux-1x (1× exposure): exp-curve (g), aux-8x (8× exposure): exp-curve (g) |
| 112 | 0.22033 | 0.15 % | 0.0094242 | aux-1x (1× exposure): exp-curve (g), aux-1x (1× exposure): exp-check-blue (b), aux-8x (8× exposure): exp-curve (g) |
| 120 | 0.23526 | 0.21 % | 0.012234 | aux-1x (1× exposure): exp-curve (g), aux-8x (8× exposure): exp-curve (g) |
| 127 | 0.25008 | 0.19 % | 0.015372 | aux-1x (1× exposure): exp-curve (g), aux-8x (8× exposure): exp-curve (g) |
| 128 | 0.25109 | 0.13 % | 0.015882 | aux-1x (1× exposure): exp-curve (g), aux-1x (1× exposure): exp-check-blue (b), aux-8x (8× exposure): exp-curve (g) |
| 136 | 0.28277 | 0.20 % | 0.020617 | aux-1x (1× exposure): exp-curve (g), aux-8x (8× exposure): exp-curve (g) |
| 144 | 0.3138 | 0.19 % | 0.026765 | aux-1x (1× exposure): exp-curve (g), aux-8x (8× exposure): exp-curve (g) |
| 150 | 0.33691 | 0.21 % | 0.032551 | aux-1x (1× exposure): exp-curve (g), aux-8x (8× exposure): exp-curve (g) |
| 152 | 0.34513 | 0.22 % | 0.034745 | aux-1x (1× exposure): exp-curve (g), aux-8x (8× exposure): exp-curve (g) |
| 160 | 0.37687 | 0.14 % | 0.045104 | aux-1x (1× exposure): exp-curve (g), aux-1x (1× exposure): exp-check-blue (b), aux-8x (8× exposure): exp-curve (g) |
| 168 | 0.40926 | 0.18 % | 0.058553 | aux-1x (1× exposure): exp-curve (g) |
| 176 | 0.44036 | 0.19 % | 0.076011 | aux-1x (1× exposure): exp-curve (g) |
| 184 | 0.47181 | 0.21 % | 0.098675 | aux-1x (1× exposure): exp-curve (g) |
| 192 | 0.50302 | 0.20 % | 0.1281 | aux-1x (1× exposure): exp-curve (g) |
| 200 | 0.56497 | 0.15 % | 0.16629 | aux-1x (1× exposure): exp-curve (g) |
| 208 | 0.628 | 0.14 % | 0.21587 | aux-1x (1× exposure): exp-curve (g) |
| 216 | 0.69042 | 0.13 % | 0.28023 | aux-1x (1× exposure): exp-curve (g) |
| 224 | 0.75485 | 0.12 % | 0.36379 | aux-1x (1× exposure): exp-curve (g) |
| 232 | 0.81655 | 0.11 % | 0.47226 | aux-1x (1× exposure): exp-curve (g) |
| 240 | 0.87716 | 0.09 % | 0.61307 | aux-1x (1× exposure): exp-curve (g) |
| 248 | 0.93674 | 0.06 % | 0.79586 | aux-1x (1× exposure): exp-curve (g) |
| 255 | 0.99988 | 0.03 % | 1 | aux-1x (1× exposure): exp-curve (g) |

Full table: `merged.exp_curve.points` in the JSON file.

Ruler consistency: linear PWM ruler vs CUR ruler (block ruler-cur, linearized with the PWM ruler; s(c)/s(15) / (c/15), or where CUR 15 is saturated s(c) / (255 c/15) in the PWM ruler's units; 1 if both are linear):

- aux-1x (1× exposure): max deviation 10.82 % over CUR 1…15
- aux-8x (8× exposure): max deviation 12.31 % over CUR 1…6

## Plots

![aux_timing](aux_timing.png)
![aux_response](aux_response.png)
![aux_exp_curve](aux_exp_curve.png)
![aux_comparisons](aux_comparisons.png)
