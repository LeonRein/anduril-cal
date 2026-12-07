# anduril-cal results: aux white, section `white-drift-1800`

Raw camera values (linear), dark level subtracted. Chromaticities from the camera's colour matrices: for narrowband LEDs a phone camera's absolute x, y can be off by several 0.01; shifts (with current, level, warm-up) are much more reliable than absolute values. 'LED light' columns come from decomposing each mix into the three LEDs alone (camera RGB, no colour matrix).

- note: app: S(rgb@[15,6,3][248,44,0]5) corrected x0.78 after group 0
- note: app: S(r) corrected x1.10 after group 0
- note: app: S(g) corrected x10.67 after group 0
- note: exposure changes in the body: 1 plan
- note: exposure plan: ISO per exposure group: g0 32 ms ISO 75
- note: raw (linear, divided by exposure x ISO / 100): 4 exposure settings, 3 frames right after an exposure change and 5 clipped frames (> 0.1 % saturated pixels) not used for measurements
- note: run.json: S(rgb@[15,6,3][248,44,0]5) corrected x0.78 after group 0
- note: run.json: S(r) corrected x1.10 after group 0
- note: run.json: S(g) corrected x10.67 after group 0

## Warm-up: 1800 K row (`drift-1800`)

Full aux brightness after a low level; light relative to the first second at full (Y, or camera channel r without a matrix); LED light from the decomposition with the first probes as the basis, relative to the start of the full phase (1 = at the start).

| time | light | CCT | Δu'v' to start | LED light |
|---|---|---|---|---|
| 1 s | 0.9988 | 1790 K | 0.0000 | red 0.9989, green 0.9986 |
| 5 s | 1.0016 | 1797 K | 0.0007 | red 0.9987, green 1.0068 |
| 10 s | 1.0028 | 1800 K | 0.0010 | red 0.9983, green 1.0108 |
| 30 s | 1.0039 | 1803 K | 0.0012 | red 0.9983, green 1.0138 |
| 60 s | 1.0023 | 1798 K | 0.0008 | red 0.9988, green 1.0087 |
| 90 s | 1.0020 | 1798 K | 0.0007 | red 0.9987, green 1.0078 |
| 115 s | 0.9985 | 1790 K | 0.0000 | red 0.9986, green 0.9982 |

LEDs alone (probes, every ~15 s, each in its own camera channel), relative to their first probe: red 1.0008 after 115 s; green 0.9791 after 116 s

Low level right after the full phase / before it: 0.9990; after cooling 20 s: 0.9998.
