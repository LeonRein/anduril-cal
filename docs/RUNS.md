# Runs: firmware, app and analysis

A **run** is started on the light (calibration firmware, Off mode: `N` clicks = run `N`) and is a
list of **sections**. The current runs:

| Run | Button | Name | Sections |
|---|---|---|---|
| 1 | `1C` | `selftest` | `selftest-raw` (RAW 60 fps), `selftest-hs` (240 fps video); waits for `1C` before `selftest-hs` |
| 2 | `2C` | `aux` | `aux-r`, `aux-g`, `aux-b` (aux LEDs red, green, blue; RAW 30 fps), one after another without a click; each starts with that LED's brightest step steady, so the app meters it |
| 3 | `3C` | `white` | `aux-balance`, `white-current`, `white-table` (aux white; RAW 30 fps), one after another without a click, same setup as `aux` |
| 4 | `4C` | `main` | `main` (bright, on the card or a wall; RAW 60 fps), then a WAIT (paper on the head, `1C`), `mainlow` (dim; RAW 30 fps) |

The order is that of a measurement session: the app check first, the two aux runs on the white card,
the main LED (its own setup) last. Until 2026-12-07 the runs were 1 `aux` (with `aux-balance`),
2 `main`, 3 `selftest`; those run files are in `analysis/legacy_runs/`.

Run 3 (`white`) measures the fork's aux white channel (`AW2016_WHITE_TABLE`, colour balance
`AW2016_ACTIVE_CAL_*`, range units `AW2016_RANGE_UNITS_*`, aux ramp `PWM3_LEVELS`: read from the fork's
sources by `tools/sequences.py`, which converts colours to registers as `aw2016_show()` does):

- `aux-balance`: red, green, blue alone and white at the stock balance 15:4:5, at the fork's balance
  and at equal currents (5 mA range, CUR 15).
- `white-current`: each LED alone against its current (30 mA range, CUR 1 up to the limit: red 30,
  green 12, blue 10 mA; the lower ranges at the fork's CUR), each candidate between two references.
- `white-table`: the table rows at full aux brightness with the three LEDs alone; four rows (1800, 2700,
  4000, 6500 K) at the top level of each current range and the level above.
- From the results of this run, `tools/white_table.py` computes the fork's white table and range
  units (`uv run --project analysis python tools/white_table.py results/<folder>`): the LEDs alone at
  the fork's balance, mixed on the Planckian locus. The fork's table of 2026-12-07 (b82d9a8) comes
  from `results/white_2026-12-07`.
- Until 2026-12-07 also `white-drift-1800` / `white-drift-6500` (warm-up at full brightness, about
  2 min each): the first measurement found less than 0.3 % change, so they are left out
  (`section_white_drift()` in `tools/sequences.py`; that run file is in `analysis/legacy_runs/`).

Older runs (a single `calibration` run, and the time-resolved ramp switch tests `switch`, `high`,
`kick`) were removed from the firmware; their run files are kept in `analysis/legacy_runs/` for
the recordings made with them. When the app changes the camera exposure: native/README.md, "When the app
sets the exposure".

`tools/sequences.py` defines all runs and writes

- `build/.../cal-sequences.h`: one compact step table per run (firmware),
- `runs/<name>.json` + `runs/index.json`: the run files (app and analysis).

The app loads run files at run time (no app rebuild when a run changes, only new firmware).

## What the light plays

Per section, in this order (ticks: RTC PIT, nominal 64 Hz, the real rate may be off by up to ±6 %):

| Part | Light | Duration |
|---|---|---|
| WAIT (only if `wait_before`) | main LED off; aux red blinks 250 ms on / 750 ms off; waits for `1C` (other clicks abort), gives up after 10 min | until `1C` |
| aim (first section, and after every WAIT) | `ref`, steady: time to aim the camera at the light | `aim_ticks` (320 = 5 s) |
| header | pulse code on the section's reference light (`ref`), see below | `header.ticks` |
| setup window (`preview`) | `ref`, steady | 256 ticks (raw/yuv), 384 (hs) |
| start sync | dark 62, 3 × (ref 16, dark 16), dark 62 | |
| body | measurement steps; exposure groups separated by `gap` (dark 64 ticks) | |
| end sync | dark 62, 2 × (ref 16, dark 16), dark 62 | |
| trailer | dark | 128 ticks |

The run starts with 128 ticks (2 s) of darkness while the firmware gets fresh temperature and
voltage readings.

### Header code

All on/off times in ticks, light = the section's `ref`, off = everything dark:

```
dark 32 | on 40 (start mark) | dark 12 | 20 x (on 6 = bit 0, on 14 = bit 1; then dark 6) | dark 24
```

20 bits, MSB first: run number (3 bits), section index (5 bits), `hash8` of the run file (8 bits),
CRC-4/ITU (x⁴ + x + 1, init 0, MSB first, over the 16 data bits) (4 bits). The run file has the
exact bits per section (`sections[i].header.bits`). At 30 fps: bit 0 ≈ 94 ms ≈ 3 frames, bit 1 ≈
219 ms, gaps ≈ 94 ms, start mark ≈ 625 ms (the WAIT blink is 250 ms on, so it is never a start mark).

The setup window starts `header.tail_dark` (24) ticks after the last bit's dark.

## Run file (`runs/<name>.json`)

```
format "anduril-cal-run", version 1
name, run (1..7), button ("1C"), title, hash (16 hex), hash8 (0..255)
tick_hz_nominal 64, start_wait_ticks 128, total_ticks (without WAIT time), table_bytes
protocol: the header timing above (lead_dark, start_on, ..., data_bits 16, crc_bits 4) and kinds
methods: {"anduril": 0, "dac0": 1, "safe": 2, "kick": 3}
sections: [
  index, name, title, setup (instruction text for the user), wait_before (bool),
  camera: {mode: "raw" | "yuv" | "hs", fps, pwm_ms (aux: exposure must be a multiple), channel: "g" | "max"},
  ref: the reference step (kind, level/path/vref/dac or aux settings, led, expect),
  aim_ticks: steady ref light before the header (320 for the first section and after a WAIT, else 0),
  header: {bits: [20 x 0/1], ticks},
  start_tick: run tick of the setup window, without WAIT time,
  trailer_ticks: dark after the end sync (128),
  groups: [{group, max_expect, min_expect, ticks, leds, blocks}]  exposure groups of the body,
  timeline: {format "anduril-cal-sequence", version 1, name, tick_hz_nominal, start_wait_ticks 24,
             total_ticks, steps: [...]}
]
```

The timeline has the same structure as the old `sequences/*.json`: tick 0 is the start of the setup
window (block/tag `preview`), then `sync-start`, the body, `sync-end`. It does not contain the
header, the WAIT or the trailer. Step fields:

- `kind`: 1 dark, 2 main (raw path / Vref / DAC), 3 aux, 4 level (ramp level of the Lume10 table)
- `ticks`, `start_tick`, `index`, `block`, `tag`
- `group`: exposure group (−1 for preview and syncs). Gaps (`tag` `gap`, 64 ticks dark) separate
  groups; inside a group no dark stretch is longer than 40 ticks.
- `expect`: expected relative light (nominal model; 0 = dark), `led`: `main`, `r`, `g`, `b` or null
- main: `path`, `vref` (0 = 1.024 V, 1 = 2.5 V), `dac`; level: also `level`, `method`
- aux: `linear`, `imax` (mA), `cur` [r, g, b], `pwm` [r, g, b]
- extra info from the builders: `q`, `p`, `c`, `a`, `ref`, `pair`, `rep` (repeat number), `overlap`, ...

## Firmware step table (`cal_runN[]`)

Variable length entries: `kind, ticks, params...`, ending with `0, 0`:

| kind | params | |
|---|---|---|
| 0 END | – | |
| 1 DARK | – | |
| 2 MAIN | path \| vref << 4, DAC low, DAC high | |
| 3 AUX | mode (bit 7 linear, bits 0-1 IMAX code), CUR r << 4 \| CUR g, CUR b, PWM r, g, b | |
| 4 LEVEL | ramp level (1..53), method | |
| 5 WAIT | – | ticks byte unused (1) |
| 6 RAMP | from, to, method | one LEVEL step per level from..to, `ticks` each |
| 7 REPEAT | count, back low, back high | play the `back` bytes before this entry `count` more times (no nesting); ticks byte unused (1) |
| 8 AUX1 | mode, LED << 4 \| CUR, PWM | the AUX step with only this LED (0 red, 1 green, 2 blue) lit, the others CUR 0 / PWM 0; the timeline keeps kind 3 |

LEVEL methods (how the change into the step's level is made, only matters when path or Vref change):
0 `anduril`: hwdef `set_level_udrf()` (DAC, Vref, paths); 1 `dac0`: DAC 0, Vref, paths, DAC;
2 `safe`: gain decreases, DAC, gain increases (as `cal_main_raw()`); 3 `kick`: as 0, then, when the
path goes up, DAC × 2 for 8 ms (at most 1023, and at most 24 on path 3: the safety limit), then the DAC value.

## Section recording (app output → analysis)

The app writes one folder per run: `Download/anduril-cal/<run name>_<yyyy-mm-ddTHH-MM-SS>/`

- `run.json`: `format "anduril-cal-run-result"`, version 1, run name, hash, app version, device,
  camera capabilities, `sections: [{index, name, file, video, status, notes}]`, `headers` (every
  decoded header with its time).
- `<index>-<name>.json`: one recording per section, in the web app's format plus:
  - `format "anduril-cal-recording"`, `version 1`, `source "native"`, `appVersion`, `label`,
    `sequence` (= section name), `run` {name, hash}, `section` (index), `startedAt`, `timeUnit "ms"`,
    `channel`, `camera` {mode, fps, width, height, cameraId, ...}
  - `linear`: true for raw: `r`, `g`, `b` are black-level corrected sensor means divided by
    (exposure in ms × ISO / 100), i.e. comparable over exposure changes. false for hs/yuv (camera
    values 0..255 as delivered).
  - `samples`: `t` (ms, sensor timestamps), `frame`, `r`, `g`, `b`, `sat` (fraction of ROI pixels
    near clipping), `exposureMs`, `iso` per frame.
  - `headerEndT`: time of the end of the decoded header (the setup window starts `tail_dark` ticks
    later), `exposureLockedT` (hs: when AE was locked; raw: the first measurement frame),
    `notes`, `aeLog`.
- hs sections also keep the video `<index>-<name>.mp4`; the samples come from decoding it on the
  phone (every frame).
