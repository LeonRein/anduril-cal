# anduril-cal results: aux LED colour balance

Red, green, blue alone and white (all three), 6 repetitions each, in two blocks: `balance-max` (30 mA range, CUR 15 : 4 : 5, the stock white balance and the stock per-colour current limits red 30 mA, green 8 mA, blue 10 mA) and `balance-5ma` (5 mA range, CUR 15 each: equal currents). Raw camera values (linear), dark level subtracted.

**Caveats.** A phone camera is not colorimetric (its spectral sensitivities are not a linear combination of the CIE colour matching functions), so the chromaticities of narrowband LEDs can be off by several 0.01 in x, y, and luminance ratios by several %. White paper with optical brighteners fluoresces under blue light (blue reads too bright, white too cool): use a card without brighteners. The card's colour and stray light enter the result. Treat the recommendations as a starting point to check by eye.

- note: app: S(r) corrected x0.61 after group 0
- note: app: S(g) corrected x3.84 after group 0
- note: app: S(b) corrected x3.66 after group 0
- note: app: S(rgb@[15,6,3][255,255,255]30) corrected x1.15 after group 1
- note: app: S(r) corrected x0.75 after group 2
- note: app: S(rgb@[15,15,15][255,255,255]5) corrected x1.57 after group 2
- note: exposure changes in the body: 1 plan, 2 gap
- note: exposure plan: ISO per exposure group: g0 32 ms ISO 31, g1 32 ms ISO 28, g2 32 ms ISO 60
- note: raw (linear, divided by exposure x ISO / 100): 9 exposure settings, 8 frames right after an exposure change and 29 clipped frames (> 0.1 % saturated pixels) not used for measurements
- note: run.json: S(r) corrected x0.61 after group 0
- note: run.json: S(g) corrected x3.84 after group 0
- note: run.json: S(b) corrected x3.66 after group 0
- note: run.json: S(rgb@[15,6,3][255,255,255]30) corrected x1.15 after group 1
- note: run.json: S(r) corrected x0.75 after group 2
- note: run.json: S(rgb@[15,15,15][255,255,255]5) corrected x1.57 after group 2

Camera RGB → XYZ: the camera's DNG forward / colour matrix for **D65** (6504 K; the set closest to D65), adapted from D50 to D65 (Bradford). 'Matrix spread': the largest Δxy to the chromaticity from the inverse colour matrices (XYZ → camera, unadapted) of both calibration sets (D65, standard A): an indication of the matrix error for these narrowband lights (0 for a colorimetric camera).
Y is relative: 1 = the stock white (balance-max).

## Camera RGB (per LED and white)

| block | light | CUR | R | G | B | white / (R+G+B) |
|---|---|---|---|---|---|---|
| balance-max | r | 15/0/0 @ 30 mA | 16.88 ± 0.002 | 5.401 ± 0.0011 | 1.461 ± 0.00051 |  |
| balance-max | g | 0/4/0 @ 30 mA | 3.01 ± 0.00052 | 28.28 ± 0.0027 | 8.2 ± 0.00073 |  |
| balance-max | b | 0/0/5 @ 30 mA | 1.637 ± 0.00051 | 6.338 ± 0.00042 | 33.64 ± 0.0027 |  |
| balance-max | white | 15/4/5 @ 30 mA | 21.62 ± 0.0012 | 40.27 ± 0.0021 | 43.52 ± 0.0023 | 1.004, 1.006, 1.005 |
| balance-fork | r | 15/0/0 @ 30 mA | 17.1 ± 0.0022 | 5.471 ± 0.0012 | 1.479 ± 0.00055 |  |
| balance-fork | g | 0/6/0 @ 30 mA | 4.212 ± 0.00054 | 40.45 ± 0.0012 | 12.23 ± 0.00057 |  |
| balance-fork | b | 0/0/3 @ 30 mA | 1.021 ± 0.00037 | 3.991 ± 0.00026 | 20.85 ± 0.00085 |  |
| balance-fork | white | 15/6/3 @ 30 mA | 22.44 ± 0.0019 | 50.14 ± 0.0026 | 34.78 ± 0.0023 | 1.005, 1.005, 1.006 |
| balance-5ma | r | 15/0/0 @ 5 mA | 2.408 ± 0.00043 | 0.7761 ± 0.00019 | 0.21 ± 0.0003 |  |
| balance-5ma | g | 0/15/0 @ 5 mA | 2.106 ± 0.00044 | 19.28 ± 0.0017 | 5.414 ± 0.00064 |  |
| balance-5ma | b | 0/0/15 @ 5 mA | 0.8901 ± 0.00027 | 3.475 ± 0.00049 | 18.19 ± 0.0017 |  |
| balance-5ma | white | 15/15/15 @ 5 mA | 5.445 ± 0.00046 | 23.63 ± 0.0014 | 23.92 ± 0.0017 | 1.008, 1.004, 1.004 |

## Chromaticity and luminance

| block | light | x, y | ± (x, y) | Y (rel.) | matrix spread Δxy | CCT / Duv |
|---|---|---|---|---|---|---|
| balance-max | r | 0.6191, 0.3185 | 0.0000, 0.0000 | 0.2942 ± 3e-05 | 0.0502 |  |
| balance-max | g | 0.2399, 0.7079 | 0.0000, 0.0001 | 0.4585 ± 3.8e-05 | 0.1681 |  |
| balance-max | b | 0.1642, 0.1005 | 0.0000, 0.0000 | 0.2419 ± 1.4e-05 | 0.0670 |  |
| balance-max | white | 0.2820, 0.2502 | 0.0000, 0.0000 | 1.0000 ± 3.4e-05 | 0.0424 | 13769 K / -0.0225 |
| balance-fork | r | 0.6191, 0.3186 | 0.0000, 0.0000 | 0.2980 ± 3.3e-05 | 0.0502 |  |
| balance-fork | g | 0.2344, 0.6861 | 0.0000, 0.0000 | 0.6566 ± 1.9e-05 | 0.1552 |  |
| balance-fork | b | 0.1643, 0.1011 | 0.0000, 0.0000 | 0.1508 ± 6.8e-06 | 0.0662 |  |
| balance-fork | white | 0.3096, 0.3264 | 0.0000, 0.0000 | 1.1107 ± 4.4e-05 | 0.0448 | 6694 K / +0.0034 |
| balance-5ma | r | 0.6187, 0.3190 | 0.0001, 0.0000 | 0.0420 ± 6.2e-06 | 0.0498 |  |
| balance-5ma | g | 0.2452, 0.7235 | 0.0000, 0.0001 | 0.3125 ± 2.4e-05 | 0.1775 |  |
| balance-5ma | b | 0.1643, 0.1010 | 0.0000, 0.0000 | 0.1315 ± 1e-05 | 0.0663 |  |
| balance-5ma | white | 0.2153, 0.2606 | 0.0000, 0.0000 | 0.4883 ± 2.1e-05 | 0.0541 | 25000 K / +0.0317 |

Additivity (white vs red + green + blue, same block):

- balance-max: Y(white) / ΣY = 1.0054; chromaticity of the sum 0.2821, 0.2500 (Δxy to the white 0.0002)
- balance-fork: Y(white) / ΣY = 1.0048; chromaticity of the sum 0.3098, 0.3267 (Δxy to the white 0.0004)
- balance-5ma: Y(white) / ΣY = 1.0046; chromaticity of the sum 0.2151, 0.2606 (Δxy to the white 0.0002)

Luminance at equal current (5 mA range, CUR 15 each): r 0.135, g 1.000, b 0.421 (relative to green).

## Recommendations (30 mA range, CUR within the stock current limits)

CUR limits 15/4/5 (red 30 mA, green 8 mA, blue 10 mA); light ∝ CUR (checked by the CUR rulers, A5). Chromaticity error Δu'v' (CIE 1976).

**Stock 15/4/5**: x, y = 0.2820, 0.2502; CCT 13769 K, Duv -0.0225; Δu'v' to D65 0.0551.

| target | x, y | closest CUR r/g/b | Δu'v' | Y | brightest with Δu'v' ≤ 0.005 | Δu'v' | Y | exact (fraction of the limits) |
|---|---|---|---|---|---|---|---|---|
| D65 | 0.3127, 0.3290 | 10/4/2 | 0.0057 | 0.751 | 10/4/2 | 0.0057 | 0.751 | 0.714/1.000/0.434 (Y 0.774) |
| 5000 K | 0.3450, 0.3516 | 13/4/2 | 0.0092 | 0.810 | 13/4/2 | 0.0092 | 0.810 | 0.852/1.000/0.339 (Y 0.791) |

**Equal luminance of the colours** (so that the hues have the same Y): factors on the limits r 0.822, g 0.528, b 1.000; as CUR 12/2/5 (exact 12.33, 2.11, 5.00), remaining spread 6 %; or PWM at the limits 210/135/255.

The exact weights can be reached with PWM at the CUR limits (fine balance); integer CUR alone gives the steps above.
