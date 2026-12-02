# anduril-cal results: mainlow

Timeline: `sequences/mainlow.json` (11825 ticks, 390 steps)

## Recordings

| label | exposure factor | frames | tick rate (Hz) | rate drift | timing rms (ms) | dark | noise/frame | saturated steps |
|---|---|---|---|---|---|---|---|---|
| mainlow-1x (1× exposure) | 1× | 6260 | 64.6917 | -0.869 % | 11.7 | G 0.01 | G 0.105 | 0 |
| mainlow-8x (8× exposure) | 19.5122× | 6518 | 64.4921 | +0.000 % | 7.7 | G 0.01 | G 0.378 | 8 |

- **mainlow-1x (1× exposure)**
  - camera response, channel G: 2 ruler groups (all/path2/1.024V, all/path1/2.5V), camera range 0.40 … 198.7 above dark, ruler rms 9.84 %, reduced chi² 33.37, LED drift over the sequence -1.38 ± 1.55 %
  - note: 81 gaps longer than 1.5 frame intervals (dropped frames)
  - note: exposure locked at t = 44889 ms (exposureLockedT); 1110 earlier frames (auto exposure, 3 probe exposure changes) are not used
  - note: app: browser: Brave
  - note: app: lock: focusMode: OverconstrainedError
  - note: app: camera reports exposureMode "none" after asking for manual; checking by image brightness instead
  - note: 6 camera setting changes before the exposure lock (auto exposure)
- **mainlow-8x (8× exposure)**
  - camera response, channel G: 3 ruler groups (all/path2/1.024V, all/path1/2.5V, all/path1/1.024V), camera range 10.86 … 202.0 above dark, ruler rms 9.54 %, reduced chi² 1659.24, LED drift over the sequence +6.68 ± 1.70 %
  - note: 49 gaps longer than 1.5 frame intervals (dropped frames)
  - note: exposure locked at t = 237515 ms (exposureLockedT); 556 earlier frames (auto exposure) are not used
  - note: app: browser: Brave
  - note: app: focus and white balance kept from pass 1
  - note: app: started from the 1× pass exposure
  - note: app: camera reports exposureMode "none" after asking for manual; checking by image brightness instead
  - note: app: exposure factor only ×19.51 instead of ×24 (camera limits)
  - note: 5 camera setting changes before the exposure lock (auto exposure)


## Power path 1 → 2

Reference path 2 at 1.024 V, DAC d; candidates path 1 at 2.5 V, DAC a. a* = candidate DAC where both are equal, R(d) = a* · 2.5 / (d · 1.024) (nominal Vref ratio).

| d | a* | R(d) | sources |
|---|---|---|---|
| 4 | 188.945 ± 3.9 | 115.32 ± 2.4 | mainlow-8x (8× exposure) |
| 5 | 254.924 ± 3.4 | 124.47 ± 1.6 | mainlow-8x (8× exposure) |
| 6 | 347.088 ± 0.63 | 141.23 ± 0.25 | mainlow-8x (8× exposure) |
| 7 | 436.48 ± 0.63 | 152.23 ± 0.22 | mainlow-1x (1× exposure), mainlow-8x (8× exposure) |

Fit L(d) = G · (d − d0) in candidate-path DAC counts at 1.024 V: G = 214.33 ± 6.2, d0 = 2.04 ± 0.13 DAC counts

## Ramp

Ratio to the previous level: measured directly; 'from comparison fit' is predicted by the power path comparison fit (G, d0) where the step crosses a path or stays on path 3. The used ratio is the direct one if valid, else the fit's.

| level | path | Vref | DAC | ratio to previous (direct) | from comparison fit | nominal (DAC ratio) | used | relative (to level) |
|---|---|---|---|---|---|---|---|---|
| 1 | 1 | 1.024 V | 100 | – |  |  | – | 1 (level 1) |
| 2 | 1 | 1.024 V | 359 | – |  | 3.5900 | – | 1 (level 2) |
| 3 | 1 | 1.024 V | 790 | 1.5564 ± 0.005 |  | 2.2006 | 1.5564 ± 0.005 | 1.5564 ± 0.005 (to 2) |
| 4 | 1 | 2.5 V | 588 | 1.8736 ± 0.00089 |  |  | 1.8736 ± 0.00089 | 2.916 ± 0.0094 (to 2) |
| 5 | 1 | 2.5 V | 1023 | 1.7344 ± 0.00075 |  | 1.7398 | 1.7344 ± 0.00075 | 5.0576 ± 0.016 (to 2) |
| 6 | 2 | 1.024 V | 17 | 1.0551 ± 0.00031 | 1.2842 ± 0.026 (path12) |  | 1.0551 ± 0.00031 | 5.3361 ± 0.017 (to 2) |
| 7 | 2 | 1.024 V | 21 | 1.2135 ± 0.00068 |  | 1.2353 | 1.2135 ± 0.00068 | 6.4754 ± 0.021 (to 2) |
| 8 | 2 | 1.024 V | 25 | 1.2038 ± 0.00079 |  | 1.1905 | 1.2038 ± 0.00079 | 7.795 ± 0.026 (to 2) |
| 9 | 2 | 1.024 V | 30 | 1.2013 ± 0.00072 |  | 1.2000 | 1.2013 ± 0.00072 | 9.364 ± 0.032 (to 2) |
| 10 | 2 | 1.024 V | 36 | 1.201 ± 0.00093 |  | 1.2000 | 1.201 ± 0.00093 | 11.247 ± 0.04 (to 2) |
| 11 | 2 | 1.024 V | 42 | 1.1797 ± 0.001 |  | 1.1667 | 1.1797 ± 0.001 | 13.268 ± 0.048 (to 2) |
| 12 | 2 | 1.024 V | 49 | 1.1414 ± 0.00078 |  | 1.1667 | 1.1414 ± 0.00078 | 15.144 ± 0.056 (to 2) |

- step 5→6 from path12 fit: 1.2842 ± 0.026 (direct 1.0551 ± 0.00031, fit − direct = +8.76 σ)

## Plots

![mainlow_timing](mainlow_timing.png)
![mainlow_response](mainlow_response.png)
![mainlow_comparisons](mainlow_comparisons.png)
![mainlow_ramp](mainlow_ramp.png)
