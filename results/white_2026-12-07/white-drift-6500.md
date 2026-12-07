# anduril-cal results: aux white, section `white-drift-6500`

Raw camera values (linear), dark level subtracted. Chromaticities from the camera's colour matrices: for narrowband LEDs a phone camera's absolute x, y can be off by several 0.01; shifts (with current, level, warm-up) are much more reliable than absolute values. 'LED light' columns come from decomposing each mix into the three LEDs alone (camera RGB, no colour matrix).

- note: app: S(rgb@[15,6,3][248,153,175]5) corrected x0.78 after group 0
- note: app: S(r) corrected x0.57 after group 0
- note: app: S(g) corrected x3.36 after group 0
- note: app: S(b) corrected x3.46 after group 0
- note: exposure changes in the body: 1 plan
- note: exposure plan: ISO per exposure group: g0 32 ms ISO 30
- note: raw (linear, divided by exposure x ISO / 100): 7 exposure settings, 6 frames right after an exposure change and 19 clipped frames (> 0.1 % saturated pixels) not used for measurements
- note: run.json: S(rgb@[15,6,3][248,153,175]5) corrected x0.78 after group 0
- note: run.json: S(r) corrected x0.57 after group 0
- note: run.json: S(g) corrected x3.36 after group 0
- note: run.json: S(b) corrected x3.46 after group 0

## Warm-up: 6500 K row (`drift-6500`)

Full aux brightness after a low level; light relative to the first second at full (Y, or camera channel g without a matrix); LED light from the decomposition with the first probes as the basis, relative to the start of the full phase (1 = at the start).

| time | light | CCT | Δu'v' to start | LED light |
|---|---|---|---|---|
| 1 s | 0.9986 | 5831 K | 0.0001 | red 0.9988, green 0.9990, blue 0.9965 |
| 5 s | 0.9989 | 5841 K | 0.0001 | red 0.9980, green 0.9995, blue 0.9985 |
| 10 s | 0.9976 | 5838 K | 0.0000 | red 0.9976, green 0.9976, blue 0.9974 |
| 30 s | 0.9975 | 5827 K | 0.0002 | red 0.9983, green 0.9975, blue 0.9952 |
| 60 s | 0.9994 | 5844 K | 0.0001 | red 0.9984, green 0.9998, blue 0.9999 |
| 90 s | 0.9983 | 5839 K | 0.0001 | red 0.9975, green 0.9988, blue 0.9973 |
| 117 s | 0.9974 | 5839 K | 0.0000 | red 0.9973, green 0.9975, blue 0.9974 |

LEDs alone (probes, every ~15 s, each in its own camera channel), relative to their first probe: red 1.0000 after 117 s; green 1.0022 after 118 s; blue 0.9987 after 118 s

Low level right after the full phase / before it: 0.9983; after cooling 20 s: 0.9993.
