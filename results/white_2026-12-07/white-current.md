# anduril-cal results: aux white, section `white-current`

Raw camera values (linear), dark level subtracted. Chromaticities from the camera's colour matrices: for narrowband LEDs a phone camera's absolute x, y can be off by several 0.01; shifts (with current, level, warm-up) are much more reliable than absolute values. 'LED light' columns come from decomposing each mix into the three LEDs alone (camera RGB, no colour matrix).

- **warning:** 5 saturated steps (not used)
- note: app: group 1: clipping (sat 50.00 %, peak 1.00): 32.000 ms ISO 198 -> 32.000 ms ISO 99
- note: app: group 1: clipping (sat 47.36 %, peak 0.99): 32.000 ms ISO 99 -> 32.000 ms ISO 50
- note: app: group 1: clipping (sat 0.69 %, peak 0.66): 32.000 ms ISO 50 -> 32.000 ms ISO 25
- note: app: S(g) corrected x7.70 after group 1
- note: app: group 2: clipping (sat 24.79 %, peak 1.00): 32.000 ms ISO 237 -> 32.000 ms ISO 119
- note: app: group 2: clipping (sat 5.22 %, peak 0.82): 32.000 ms ISO 119 -> 32.000 ms ISO 60
- note: app: S(b) corrected x5.95 after group 2
- note: exposure changes in the body: 1 plan, 2 gap, 5 clip
- note: 5 exposure changes after clipping (groups [1, 2]): steps of one group then have two exposure settings
- note: exposure plan: ISO per exposure group: g0 32 ms ISO 79, g1 32 ms ISO 198, g2 32 ms ISO 237
- note: raw (linear, divided by exposure x ISO / 100): 10 exposure settings, 10 frames right after an exposure change and 44 clipped frames (> 0.1 % saturated pixels) not used for measurements
- note: run.json: group 1: clipping (sat 50.00 %, peak 1.00): 32.000 ms ISO 198 -> 32.000 ms ISO 99
- note: run.json: group 1: clipping (sat 47.36 %, peak 0.99): 32.000 ms ISO 99 -> 32.000 ms ISO 50
- note: run.json: group 1: clipping (sat 0.69 %, peak 0.66): 32.000 ms ISO 50 -> 32.000 ms ISO 25
- note: run.json: S(g) corrected x7.70 after group 1
- note: run.json: group 2: clipping (sat 24.79 %, peak 1.00): 32.000 ms ISO 237 -> 32.000 ms ISO 119
- note: run.json: group 2: clipping (sat 5.22 %, peak 0.82): 32.000 ms ISO 119 -> 32.000 ms ISO 60
- note: run.json: S(b) corrected x5.95 after group 2

## red: light and colour vs current

Reference: red at 30 mA (the fork's full current), every candidate between two references. Light: relative to the reference, in the LED's camera channel r (Y through the colour matrix in brackets); per mA: light / (current / reference current).

| range | CUR | mA | light | ± | per mA | x, y | Δu'v' to ref |
|---|---|---|---|---|---|---|---|
| 30 mA | 1 | 2.00 | 0.0450 (0.0451) | 0.0000 | 0.675 | 0.6179, 0.3188 | 0.0013 |
| 30 mA | 2 | 4.00 | 0.1024 (0.1026) | 0.0000 | 0.768 | 0.6185, 0.3187 | 0.0007 |
| 5 mA | 15 | 5.00 | 0.1395 (0.1399) | 0.0000 | 0.837 | 0.6186, 0.3190 | 0.0009 |
| 30 mA | 3 | 6.00 | 0.1658 (0.1662) | 0.0000 | 0.829 | 0.6188, 0.3191 | 0.0009 |
| 30 mA | 4 | 8.00 | 0.2321 (0.2325) | 0.0000 | 0.870 | 0.6191, 0.3190 | 0.0006 |
| 30 mA | 5 | 10.00 | 0.2996 (0.2999) | 0.0000 | 0.899 | 0.6191, 0.3188 | 0.0004 |
| 10 mA | 15 | 10.00 | 0.3043 (0.3046) | 0.0000 | 0.913 | 0.6191, 0.3188 | 0.0004 |
| 30 mA | 6 | 12.00 | 0.3653 (0.3656) | 0.0001 | 0.913 | 0.6191, 0.3187 | 0.0003 |
| 30 mA | 7 | 14.00 | 0.4344 (0.4346) | 0.0000 | 0.931 | 0.6189, 0.3185 | 0.0002 |
| 15 mA | 15 | 15.00 | 0.4745 (0.4747) | 0.0000 | 0.949 | 0.6189, 0.3185 | 0.0001 |
| 30 mA | 8 | 16.00 | 0.5057 (0.5059) | 0.0000 | 0.948 | 0.6189, 0.3185 | 0.0002 |
| 30 mA | 9 | 18.00 | 0.5760 (0.5762) | 0.0001 | 0.960 | 0.6189, 0.3184 | 0.0001 |
| 30 mA | 10 | 20.00 | 0.6440 (0.6441) | 0.0001 | 0.966 | 0.6189, 0.3184 | 0.0001 |
| 30 mA | 11 | 22.00 | 0.7154 (0.7156) | 0.0001 | 0.976 | 0.6189, 0.3184 | 0.0001 |
| 30 mA | 12 | 24.00 | 0.7868 (0.7870) | 0.0000 | 0.984 | 0.6189, 0.3183 | 0.0000 |
| 30 mA | 13 | 26.00 | 0.8586 (0.8587) | 0.0000 | 0.991 | 0.6189, 0.3183 | 0.0000 |
| 30 mA | 14 | 28.00 | 0.9276 (0.9277) | 0.0001 | 0.994 | 0.6189, 0.3183 | 0.0000 |
| 30 mA | 15 | 30.00 | 1.0001 (1.0000) | 0.0001 | 1.000 | 0.6189, 0.3183 | 0.0001 |

## green: light and colour vs current

Reference: green at 12 mA (the fork's full current), every candidate between two references. Light: relative to the reference, in the LED's camera channel g (Y through the colour matrix in brackets); per mA: light / (current / reference current).

| range | CUR | mA | light | ± | per mA | x, y | Δu'v' to ref |
|---|---|---|---|---|---|---|---|
| 5 mA | 6 | 2.00 | 0.1949 (0.1941) | 0.0001 | 1.169 | 0.2537, 0.7607 | 0.0156 |
| 30 mA | 1 | 2.00 | 0.1927 (0.1919) | – | 1.156 | 0.2539, 0.7605 | 0.0156 |
| 30 mA | 2 | 4.00 | 0.3728 (0.3716) | 0.0001 | 1.118 | 0.2473, 0.7379 | 0.0111 |
| 10 mA | 6 | 4.00 | 0.3795 (0.3782) | 0.0000 | 1.138 | 0.2471, 0.7376 | 0.0110 |
| 30 mA | 3 | 6.00 | 0.5448 (0.5435) | 0.0000 | 1.090 | 0.2432, 0.7218 | 0.0078 |
| 15 mA | 6 | 6.00 | 0.5492 (0.5479) | 0.0000 | 1.098 | 0.2432, 0.7216 | 0.0077 |
| 30 mA | 4 | 8.00 | 0.7082 (0.7072) | 0.0001 | 1.062 | 0.2399, 0.7073 | 0.0048 |
| 30 mA | 5 | 10.00 | 0.8600 (0.8595) | 0.0001 | 1.032 | 0.2370, 0.6954 | 0.0022 |
| 30 mA | 6 | 12.00 | 1.0000 (1.0000) | 0.0001 | 1.000 | 0.2346, 0.6855 | 0.0000 |

## blue: light and colour vs current

Reference: blue at 6 mA (the fork's full current), every candidate between two references. Light: relative to the reference, in the LED's camera channel b (Y through the colour matrix in brackets); per mA: light / (current / reference current).

| range | CUR | mA | light | ± | per mA | x, y | Δu'v' to ref |
|---|---|---|---|---|---|---|---|
| 5 mA | 3 | 1.00 | 0.1666 (0.1694) | 0.0000 | 1.000 | 0.1647, 0.1025 | 0.0026 |
| 30 mA | 1 | 2.00 | 0.3364 (0.3403) | 0.0001 | 1.009 | 0.1645, 0.1021 | 0.0018 |
| 10 mA | 3 | 2.00 | 0.3385 (0.3423) | 0.0000 | 1.016 | 0.1644, 0.1020 | 0.0018 |
| 15 mA | 3 | 3.00 | 0.5078 (0.5112) | 0.0001 | 1.016 | 0.1644, 0.1016 | 0.0011 |
| 30 mA | 2 | 4.00 | 0.6669 (0.6695) | 0.0001 | 1.000 | 0.1643, 0.1013 | 0.0007 |
| 30 mA | 3 | 6.00 | 0.9998 (0.9998) | 0.0001 | 1.000 | 0.1643, 0.1009 | 0.0000 |
| 30 mA | 4 | 8.00 | 1.3170 (1.3139) | 0.0001 | 0.988 | 0.1643, 0.1007 | 0.0004 |

## Range factors at the fork's colour balance (PWM 255)

Light of each range relative to the 30 mA range, measured and the fork's AW2016_RANGE_UNITS_* (units of the range / AW2016_UNITS_MAX).

| LED | range | measured | (Y) | fork | deviation | Δu'v' to 30 mA |
|---|---|---|---|---|---|---|
| red | 5 mA | 0.1395 | 0.1399 | 0.1386 | +0.7 % | 0.0009 |
| red | 10 mA | 0.3043 | 0.3046 | 0.3013 | +1.0 % | 0.0004 |
| red | 15 mA | 0.4745 | 0.4747 | 0.4712 | +0.7 % | 0.0001 |
| red | 30 mA | 1.0001 | 1.0000 | 1.0000 | +0.0 % | 0.0001 |
| green | 5 mA | 0.1949 | 0.1941 | 0.2065 | -5.6 % | 0.0156 |
| green | 10 mA | 0.3795 | 0.3782 | 0.3961 | -4.2 % | 0.0110 |
| green | 15 mA | 0.5492 | 0.5479 | 0.5562 | -1.3 % | 0.0077 |
| green | 30 mA | 1.0000 | 1.0000 | 1.0000 | -0.0 % | 0.0000 |
| blue | 5 mA | 0.1666 | 0.1694 | 0.1608 | +3.6 % | 0.0026 |
| blue | 10 mA | 0.3385 | 0.3423 | 0.3209 | +5.5 % | 0.0018 |
| blue | 15 mA | 0.5078 | 0.5112 | 0.4908 | +3.4 % | 0.0011 |
| blue | 30 mA | 0.9998 | 0.9998 | 1.0000 | -0.0 % | 0.0000 |
