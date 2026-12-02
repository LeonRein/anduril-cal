# anduril-cal results: main

Timeline: `analysis/legacy_sequences/main_7275c40.json` (15979 ticks, 781 steps)

## Recordings

| label | exposure factor | frames | tick rate (Hz) | rate drift | timing rms (ms) | dark | noise/frame | saturated steps |
|---|---|---|---|---|---|---|---|---|
| main-1x (1× exposure) | 1× | 8208 | 64.4808 | -0.023 % | 11.1 | G 0.01 | G 0.008 | 3 |
| main-8x (8× exposure) | 7.96944× | 8308 | 64.4911 | -0.057 % | 7.0 | G 0.01 | G 0.006 | 374 |

- **main-1x (1× exposure)**
  - camera response, channel G: 3 ruler groups (all/path2/1.024V, all/path2/2.5V, all/path3/1.024V-d0), camera range 0.36 … 192.9 above dark, ruler rms 0.11 %, reduced chi² 17.21, LED drift over the sequence -0.04 ± 0.03 %
  - note: 158 gaps longer than 1.5 frame intervals (dropped frames)
  - note: exposure locked at t = 717507 ms; 256 earlier frames (auto exposure) are not used
  - note: app: lock: focusMode: OverconstrainedError
  - note: app: camera reports exposureMode "none" after asking for manual; checking by image brightness instead (use Chrome if this fails)
  - note: app: brightest unsaturated exposure (bright spots in the region)
  - note: 9 camera setting changes before the exposure lock (auto exposure)
- **main-8x (8× exposure)**
  - camera response, channel G: 1 ruler groups (all/path2/1.024V), camera range 2.65 … 187.5 above dark, ruler rms 0.03 %, reduced chi² 4.51, LED drift over the sequence -0.13 ± 10.62 %
  - note: 84 gaps longer than 1.5 frame intervals (dropped frames)
  - note: exposure locked at t = 997929 ms; 336 earlier frames (auto exposure) are not used
  - note: app: focus and white balance kept from pass 1
  - note: app: started from the 1× pass exposure
  - note: app: camera reports exposureMode "none" after asking for manual; checking by image brightness instead (use Chrome if this fails)
  - note: 7 camera setting changes before the exposure lock (auto exposure)
  - note: channel g: ruler groups without overlap with the ruler range, not used for the camera response: [['all', 'path1', '2.5V']]


## Power path 2 → 3

Reference path 3 at 1.024 V, DAC d; candidates path 2 at 2.5 V, DAC a. a* = candidate DAC where both are equal, R(d) = a* · 2.5 / (d · 1.024) (nominal Vref ratio).

| d | a* | R(d) | sources |
|---|---|---|---|
| 12 | 598.812 ± 0.14 | 121.83 ± 0.029 | main-1x (1× exposure) |
| 14 | 722.952 ± 0.16 | 126.07 ± 0.028 | main-1x (1× exposure) |
| 16 | 850.879 ± 0.096 | 129.83 ± 0.015 | main-1x (1× exposure) |
| 18 | 975.46 ± 0.098 | 132.31 ± 0.013 | main-1x (1× exposure) |

Fit L(d) = G · (d − d0) in candidate-path DAC counts at 1.024 V: G = 153.48 ± 0.6, d0 = 2.48 ± 0.053 DAC counts

## Power path 1 → 2

Reference path 2 at 1.024 V, DAC d; candidates path 1 at 2.5 V, DAC a. a* = candidate DAC where both are equal, R(d) = a* · 2.5 / (d · 1.024) (nominal Vref ratio).

| d | a* | R(d) | sources |
|---|---|---|---|
| 4 | – | – |  |
| 5 | – | – |  |
| 6 | – | – |  |
| 7 | – | – |  |

## Vref ratio

2.5 V / 1.024 V reference (path 2): measured 2.45149 ± 0.00015, nominal 2.441406, measured / nominal 1.00413 ± 6.1e-05

## Ramp

Ratio to the previous level: measured directly; 'from comparison fit' is predicted by the power path comparison fit (G, d0) where the step crosses a path or stays on path 3. The used ratio is the direct one if valid, else the fit's.

| level | path | Vref | DAC | ratio to previous (direct) | from comparison fit | nominal (DAC ratio) | used | relative (to level) |
|---|---|---|---|---|---|---|---|---|
| 1 | 1 | 1.024 V | 100 | – |  |  | – | 1 (level 1) |
| 2 | 1 | 1.024 V | 359 | – |  | 3.5900 | – | 1 (level 2) |
| 3 | 1 | 1.024 V | 790 | – |  | 2.2006 | – | 1 (level 3) |
| 4 | 1 | 2.5 V | 588 | – |  |  | – | 1 (level 4) |
| 5 | 1 | 2.5 V | 1023 | – |  | 1.7398 | – | 1 (level 5) |
| 6 | 2 | 1.024 V | 17 | – |  |  | – | 1 (level 6) |
| 7 | 2 | 1.024 V | 21 | 1.2353 ± 0.0032 |  | 1.2353 | 1.2353 ± 0.0032 | 1.2353 ± 0.0032 (to 6) |
| 8 | 2 | 1.024 V | 25 | 1.1905 ± 0.001 |  | 1.1905 | 1.1905 ± 0.001 | 1.4706 ± 0.004 (to 6) |
| 9 | 2 | 1.024 V | 30 | 1.2 ± 0.00058 |  | 1.2000 | 1.2 ± 0.00058 | 1.7647 ± 0.0049 (to 6) |
| 10 | 2 | 1.024 V | 36 | 1.2 ± 0.00072 |  | 1.2000 | 1.2 ± 0.00072 | 2.1176 ± 0.006 (to 6) |
| 11 | 2 | 1.024 V | 42 | 1.1667 ± 0.00074 |  | 1.1667 | 1.1667 ± 0.00074 | 2.4706 ± 0.0071 (to 6) |
| 12 | 2 | 1.024 V | 49 | 1.1667 ± 0.00061 |  | 1.1667 | 1.1667 ± 0.00061 | 2.8823 ± 0.0085 (to 6) |
| 13 | 2 | 1.024 V | 58 | 1.1837 ± 0.00072 |  | 1.1837 | 1.1837 ± 0.00072 | 3.4117 ± 0.01 (to 6) |
| 14 | 2 | 1.024 V | 67 | 1.1552 ± 0.00064 |  | 1.1552 | 1.1552 ± 0.00064 | 3.9411 ± 0.012 (to 6) |
| 15 | 2 | 1.024 V | 77 | 1.1493 ± 0.00035 |  | 1.1493 | 1.1493 ± 0.00035 | 4.5293 ± 0.014 (to 6) |
| 16 | 2 | 1.024 V | 88 | 1.1429 ± 0.00027 |  | 1.1429 | 1.1429 ± 0.00027 | 5.1765 ± 0.016 (to 6) |
| 17 | 2 | 1.024 V | 100 | 1.1362 ± 0.00027 |  | 1.1364 | 1.1362 ± 0.00027 | 5.8817 ± 0.018 (to 6) |
| 18 | 2 | 1.024 V | 114 | 1.1408 ± 0.00038 |  | 1.1400 | 1.1408 ± 0.00038 | 6.7096 ± 0.021 (to 6) |
| 19 | 2 | 1.024 V | 130 | 1.1391 ± 0.00039 |  | 1.1404 | 1.1391 ± 0.00039 | 7.6431 ± 0.024 (to 6) |
| 20 | 2 | 1.024 V | 147 | 1.1314 ± 0.0003 |  | 1.1308 | 1.1314 ± 0.0003 | 8.6474 ± 0.027 (to 6) |
| 21 | 2 | 1.024 V | 166 | 1.1292 ± 0.00028 |  | 1.1293 | 1.1292 ± 0.00028 | 9.765 ± 0.031 (to 6) |
| 22 | 2 | 1.024 V | 186 | 1.1204 ± 0.00024 |  | 1.1205 | 1.1204 ± 0.00024 | 10.941 ± 0.034 (to 6) |
| 23 | 2 | 1.024 V | 209 | 1.1231 ± 0.00025 |  | 1.1237 | 1.1231 ± 0.00025 | 12.288 ± 0.039 (to 6) |
| 24 | 2 | 1.024 V | 234 | 1.1202 ± 0.00028 |  | 1.1196 | 1.1202 ± 0.00028 | 13.765 ± 0.044 (to 6) |
| 25 | 2 | 1.024 V | 262 | 1.1201 ± 0.00026 |  | 1.1197 | 1.1201 ± 0.00026 | 15.418 ± 0.049 (to 6) |
| 26 | 2 | 1.024 V | 292 | 1.1132 ± 0.00021 |  | 1.1145 | 1.1132 ± 0.00021 | 17.163 ± 0.055 (to 6) |
| 27 | 2 | 1.024 V | 325 | 1.1134 ± 0.00022 |  | 1.1130 | 1.1134 ± 0.00022 | 19.11 ± 0.061 (to 6) |
| 28 | 2 | 1.024 V | 361 | 1.1114 ± 0.00019 |  | 1.1108 | 1.1114 ± 0.00019 | 21.24 ± 0.068 (to 6) |
| 29 | 2 | 1.024 V | 400 | 1.1073 ± 0.00016 |  | 1.1080 | 1.1073 ± 0.00016 | 23.519 ± 0.075 (to 6) |
| 30 | 2 | 1.024 V | 442 | 1.1063 ± 0.00042 |  | 1.1050 | 1.1063 ± 0.00042 | 26.018 ± 0.084 (to 6) |
| 31 | 2 | 1.024 V | 488 | 1.1036 ± 0.00045 |  | 1.1041 | 1.1036 ± 0.00045 | 28.713 ± 0.093 (to 6) |
| 32 | 2 | 1.024 V | 538 | 1.102 ± 0.00043 |  | 1.1025 | 1.102 ± 0.00043 | 31.641 ± 0.1 (to 6) |
| 33 | 2 | 1.024 V | 593 | 1.101 ± 0.0004 |  | 1.1022 | 1.101 ± 0.0004 | 34.838 ± 0.11 (to 6) |
| 34 | 2 | 1.024 V | 652 | 1.1001 ± 0.00033 |  | 1.0995 | 1.1001 ± 0.00033 | 38.325 ± 0.13 (to 6) |
| 35 | 2 | 1.024 V | 715 | 1.0982 ± 0.0003 |  | 1.0966 | 1.0982 ± 0.0003 | 42.087 ± 0.14 (to 6) |
| 36 | 2 | 1.024 V | 784 | 1.0984 ± 0.00029 |  | 1.0965 | 1.0984 ± 0.00029 | 46.229 ± 0.15 (to 6) |
| 37 | 2 | 1.024 V | 858 | 1.094 ± 0.0003 |  | 1.0944 | 1.094 ± 0.0003 | 50.572 ± 0.17 (to 6) |
| 38 | 2 | 1.024 V | 938 | 1.0919 ± 0.0003 |  | 1.0932 | 1.0919 ± 0.0003 | 55.222 ± 0.18 (to 6) |
| 39 | 2 | 2.5 V | 419 | 1.0941 ± 0.00026 |  |  | 1.0941 ± 0.00026 | 60.418 ± 0.2 (to 6) |
| 40 | 2 | 2.5 V | 457 | 1.0905 ± 0.00023 |  | 1.0907 | 1.0905 ± 0.00023 | 65.883 ± 0.22 (to 6) |
| 41 | 2 | 2.5 V | 497 | 1.0883 ± 0.00021 |  | 1.0875 | 1.0883 ± 0.00021 | 71.699 ± 0.24 (to 6) |
| 42 | 2 | 2.5 V | 541 | 1.0906 ± 0.0002 |  | 1.0885 | 1.0906 ± 0.0002 | 78.193 ± 0.26 (to 6) |
| 43 | 2 | 2.5 V | 588 | 1.0869 ± 0.00025 |  | 1.0869 | 1.0869 ± 0.00025 | 84.99 ± 0.29 (to 6) |
| 44 | 2 | 2.5 V | 638 | 1.0837 ± 0.00029 |  | 1.0850 | 1.0837 ± 0.00029 | 92.105 ± 0.31 (to 6) |
| 45 | 2 | 2.5 V | 692 | 1.0842 ± 0.00025 |  | 1.0846 | 1.0842 ± 0.00025 | 99.864 ± 0.34 (to 6) |
| 46 | 2 | 2.5 V | 750 | 1.0835 ± 0.00018 |  | 1.0838 | 1.0835 ± 0.00018 | 108.2 ± 0.37 (to 6) |
| 47 | 2 | 2.5 V | 811 | 1.0813 ± 0.00015 |  | 1.0813 | 1.0813 ± 0.00015 | 117 ± 0.4 (to 6) |
| 48 | 2 | 2.5 V | 876 | 1.0808 ± 0.00032 |  | 1.0801 | 1.0808 ± 0.00032 | 126.46 ± 0.43 (to 6) |
| 49 | 2 | 2.5 V | 946 | 1.0798 ± 0.00035 |  | 1.0799 | 1.0798 ± 0.00035 | 136.55 ± 0.47 (to 6) |
| 50 | 2 | 2.5 V | 1020 | 1.0779 ± 0.00036 |  | 1.0782 | 1.0779 ± 0.00036 | 147.19 ± 0.51 (to 6) |
| 51 | 3 | 1.024 V | 20 | – | 1.08 ± 0.0011 (path23) |  | 1.08 ± 0.0011 (path23 fit) | 158.96 ± 0.57 (to 6) |
| 52 | 3 | 1.024 V | 21 | – | 1.0571 ± 0.00017 (path23) |  | 1.0571 ± 0.00017 (path23 fit) | 168.04 ± 0.61 (to 6) |
| 53 | 3 | 1.024 V | 23 | – | 1.108 ± 0.00031 (path23) |  | 1.108 ± 0.00031 (path23 fit) | 186.18 ± 0.67 (to 6) |

- step 50→51 from path23 fit: 1.08 ± 0.0011 (direct step invalid: level 50: 98.3 % saturated pixels in main-8x (8× exposure); level 51: 4.7 % saturated pixels in main-1x (1× exposure); level 51: 99.0 % saturated pixels in main-8x (8× exposure))
- step 51→52 from path23 fit: 1.0571 ± 0.00017 (direct step invalid: level 51: 4.7 % saturated pixels in main-1x (1× exposure); level 51: 99.0 % saturated pixels in main-8x (8× exposure); level 52: 8.9 % saturated pixels in main-1x (1× exposure); level 52: 99.4 % saturated pixels in main-8x (8× exposure))
- step 52→53 from path23 fit: 1.108 ± 0.00031 (direct step invalid: level 52: 8.9 % saturated pixels in main-1x (1× exposure); level 52: 99.4 % saturated pixels in main-8x (8× exposure); level 53: 16.7 % saturated pixels in main-1x (1× exposure); level 53: 99.9 % saturated pixels in main-8x (8× exposure))

## Plots

![main_timing](main_timing.png)
![main_response](main_response.png)
![main_comparisons](main_comparisons.png)
![main_ramp](main_ramp.png)
