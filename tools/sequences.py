#!/usr/bin/env python3
"""
Measurement runs for the Lume10 calibration firmware and the anduril-cal app.

This file is the single source of truth: it defines the runs, checks every step against the
safety limits, and writes
  - a C header with one compact step table per run, for the firmware (cal-sequences.h)
  - one run file per run (runs/<name>.json), for the app and the analysis

A run is a list of sections. On the light every section is played as
  [WAIT for 1C]   only if the light setup changes before it (the app shows what to do)
  header          a pulse code: run number, section number, run hash (the app decodes it)
  setup window    the section's reference light, steady (the app sets its camera up here)
  start sync      dark, 3 flashes, dark (as in the old sequences)
  body            the measurement steps, in exposure groups separated by 1 s dark gaps
  end sync        dark, 2 flashes, dark
  trailer         dark
The run file describes every section with its own timeline, which starts at the setup window
(tick 0) like the old sequences/*.json, so the analysis can time each section on its own.
See docs/RUNS.md for the formats and the light-to-app protocol.

Usage:
  tools/sequences.py --anduril anduril --header build/.../cal-sequences.h --runs runs

Firmware table format (variable length entries, see firmware/overlay/ui/anduril/cal-mode.c):
  kind, ticks, params...
  DARK   (no params)          everything off
  MAIN   path | vref << 4, DAC low, DAC high
  AUX    mode, CUR r << 4 | CUR g, CUR b, PWM r, PWM g, PWM b
         mode: bit 7 linear PWM, bits 0-1 GCR2.IMAX code
  LEVEL  ramp level, method   main LED at a ramp level of the Lume10 table, switched with a method
  WAIT   (no params)          wait for 1C (ticks unused)
  RAMP   from, to, method     LEVEL steps from..to (one level per step, `ticks` each)
  REPEAT count, back low, back high   play the `back` bytes before this entry `count` more times
  AUX1   mode, LED << 4 | CUR, PWM    AUX with only one LED lit (LED 0 red, 1 green, 2 blue; the
         others CUR 0, PWM 0): the same step as the AUX entry, 3 bytes shorter
"""

import argparse
import hashlib
import json
import math
import pathlib
import re
import sys

# ---- limits (same values as cal-mode.c; checked here and again in the firmware) ----
MAX_PATH3_DAC = 24            # path 3 only at 1.024 V and DAC <= 24 (ramp level 51 = 20, 53 = 23)
MAX_LEVEL = 53                # highest ramp level within that limit
# LEVEL steps (the light's own ramp) in run 4 may go up to the normal ramp ceiling: path 3 at 2.5 V
# (never the DD FET at level 150). Only for short, time-resolved switch tests; the temperature
# cut-off stays active. All other steps keep the limit above.
MAX_LEVEL_HIGH = 53       # was 130 for the switch tests of 2026-12-03 (see analysis/legacy_runs/)
MAX_TICKS = 40 * 60 * 64      # firmware stops after this many ticks, WAIT steps not counted
WAIT_MAX_TICKS = 10 * 60 * 64 # a WAIT step gives up after this long
TICK_HZ_NOMINAL = 64          # RTC PIT: 32768 Hz / 512 (the real rate is fitted from the syncs)
START_WAIT = 2 * 64           # firmware waits this long (all off) before the first entry

# ---- step kinds ----
END, DARK, MAIN, AUX, LEVEL, WAIT, RAMP, REPEAT, AUX1 = 0, 1, 2, 3, 4, 5, 6, 7, 8
PARAM_BYTES = {END: 0, DARK: 0, MAIN: 3, AUX: 6, LEVEL: 2, WAIT: 0, RAMP: 3, REPEAT: 3, AUX1: 3}
KIND_NAMES = {DARK: "dark", MAIN: "main", AUX: "aux", LEVEL: "level", WAIT: "wait"}
V10, V25 = 0, 1
IMAX_CODE = {15: 0b00, 30: 0b01, 5: 0b10, 10: 0b11}   # GCR2.IMAX
# highest aux LED current per color, in mA (same as cal-mode.c): the most the light's own firmware
# uses, the stock one (red 30, green 8, blue 10 mA: CUR 15 / 4 / 5 at the 30 mA range) or the fork's
# colour balance 15:6:3 (green 12 mA); never more
AUX_MAX_MA = (30, 12, 10)
# the stock firmware's per-colour maximum: the aux run (2C) measures each LED up to this, as on
# 2026-12-03 (the white run, 3C, goes up to AUX_MAX_MA)
STOCK_MAX_MA = (30, 8, 10)

# LEVEL methods: how the change of power path / Vref into the step's level is done
METHODS = {
    "anduril": 0,   # hwdef set_level_udrf(): DAC, Vref, then the paths (as the light does)
    "dac0": 1,      # DAC 0 first, then Vref and paths, then the DAC value
    "safe": 2,      # gain decreases first, then the DAC, then gain increases (cal_main_raw)
    "kick": 3,      # like anduril; on a switch to a higher path the DAC at 2x for 8 ms first
    # kick variants (factor, duration), for tuning the fix of the 5 -> 6 dip
    "kick15": 4,    # 1.5x for 8 ms
    "kick15s": 5,   # 1.5x for 4 ms
    "kick125": 6,   # 1.25x for 8 ms
    "kick2s": 7,    # 2x for 4 ms
}
BASE_METHODS = ["anduril", "dac0", "safe", "kick"]
# kick per method: DAC factor in quarters, duration in 4 ms units (firmware table CAL_KICKS)
KICKS = {3: (8, 2), 4: (6, 2), 5: (6, 1), 6: (5, 2), 7: (8, 1)}

STEP = 19       # ticks per measurement step (~0.3 s)
GAP = 64        # dark gap between exposure groups (1 s); longer than any dark inside a group
MAX_GROUP_DARK = 40   # longest dark stretch allowed inside an exposure group (ticks)
MAX_GROUP_RANGE = 400 # brightest / dimmest lit step of one exposure group (expected)
SETUP_TICKS = {"raw": 256, "yuv": 256, "hs": 384}   # setup window per camera mode
TRAILER = 128   # dark after each section (the app saves and switches back to listening)
AIM = 320       # ref light, steady, before the first header and after every WAIT: time to aim (5 s)

# ---- header pulse code (the app reads it at 30 fps) ----
HEADER = dict(lead_dark=32, start_on=40, start_dark=12, bit0_on=6, bit1_on=14, bit_dark=6,
              tail_dark=24, data_bits=16, crc_bits=4)


def crc4(value, nbits):
    """CRC-4/ITU (x^4 + x + 1), MSB first, of the low `nbits` bits of value"""
    crc = 0
    for i in range(nbits - 1, -1, -1):
        bit = (value >> i) & 1
        top = (crc >> 3) & 1
        crc = ((crc << 1) & 0xF)
        if top ^ bit:
            crc ^= 0x3
    return crc


def header_bits(run, section, hash8):
    """the 20 header bits, MSB first: run (3), section (5), run hash (8), CRC-4 (4)"""
    if not (0 <= run < 8 and 0 <= section < 32 and 0 <= hash8 < 256):
        raise ValueError("header field out of range")
    data = (run << 13) | (section << 8) | hash8
    word = (data << 4) | crc4(data, 16)
    return [(word >> i) & 1 for i in range(19, -1, -1)]


# ---- brightness model: expected relative light of every step (nominal values) ----
# the app plans its exposures with these, and corrects them with what it measures

PATH_GAIN = {1: 1.0, 2: 215.0, 3: 215.0 * 154.0}       # measured (results/main*.json), rounded
AUX_RANGE = {5: 1.0, 10: 1.980, 15: 2.889, 30: 5.358}  # measured (fork AW2016_RANGE_UNITS)


def main_units(path, vref, dac):
    return dac / 1023 * (2.5 if vref == V25 else 1.024) * PATH_GAIN[path]


# the aw2016 "exponential" PWM curve relative to PWM 255, as measured on the E12 (results/aux.json,
# 2026-12-02); it is close to linear below ~128. p = 0 and 1 are not measured (guesses).
AUX_EXP_TABLE = [(0, 0.001), (1, 0.002), (2, 0.003894), (3, 0.006566), (4, 0.007836), (6, 0.011806),
                 (8, 0.015695), (12, 0.023481), (16, 0.032037), (24, 0.047215), (32, 0.06361),
                 (48, 0.09436), (64, 0.125512), (96, 0.188334), (128, 0.251122), (160, 0.376919),
                 (192, 0.503078), (224, 0.754944), (255, 1.0)]


def aux_exp_curve(p):
    """expected light of exponential PWM p relative to PWM 255 (log interpolation of the measurement)"""
    for (p0, f0), (p1, f1) in zip(AUX_EXP_TABLE, AUX_EXP_TABLE[1:]):
        if p0 <= p <= p1:
            u = (p - p0) / (p1 - p0)
            return math.exp(math.log(f0) + u * (math.log(f1) - math.log(f0)))
    raise ValueError(f"PWM {p}")


def aux_units(linear, imax, cur, pwm):
    """expected light per LED (r, g, b)"""
    out = []
    for c, q in zip(cur, pwm):
        f = (q / 255) if linear else (aux_exp_curve(q) if q > 0 else 0.0)
        out.append(AUX_RANGE[imax] * c / 15 * f)
    return out


# ---- checks ----

def check_main(path, vref, dac):
    if path not in (1, 2, 3) or vref not in (V10, V25) or not 0 <= dac <= 1023:
        raise ValueError(f"main step out of range: path {path} vref {vref} dac {dac}")
    if path == 3 and (vref != V10 or dac > MAX_PATH3_DAC):
        raise ValueError(f"main step above the limit: path 3 vref {vref} dac {dac}")


def check_aux(imax, cur, pwm):
    if imax not in IMAX_CODE:
        raise ValueError(f"aux IMAX {imax} mA")
    if any(not 0 <= c <= 15 for c in cur) or any(not 0 <= p <= 255 for p in pwm):
        raise ValueError(f"aux CUR {cur} / PWM {pwm} out of range")
    for color, c, limit in zip("rgb", cur, AUX_MAX_MA):
        if imax * c > limit * 15:
            raise ValueError(f"aux {color} {imax} mA x CUR {c}/15 is above {limit} mA")


# ---- the Lume10 ramp ----

def define_values(text, name):
    """the comma separated values of a #define (on its line and its backslash continuation lines)"""
    lines = text.splitlines()
    i = next(n for n, l in enumerate(lines) if re.match(r"\s*#define\s+%s\b" % name, l))
    body = [re.sub(r"^\s*#define\s+%s" % name, "", lines[i])]
    while lines[i].rstrip().endswith("\\"):
        i += 1
        body.append(lines[i])
    body = [re.sub(r"//.*", "", l).replace("\\", " ") for l in body]
    return [v.strip() for v in " ".join(body).split(",") if v.strip()]


def read_ramp(anduril):
    """main LED ramp of the fork's Lume10 build: level -> (path, vref, dac)"""
    text = (pathlib.Path(anduril) / "hw/fireflies/lume10/anduril.h").read_text()
    table = lambda name: define_values(text, name)
    dac = [int(v) for v in table("PWM1_LEVELS")]
    vrefs = {"V10": V10, "V25": V25}
    tokens = table("PWM2_LEVELS")
    unknown = sorted(set(tokens) - set(vrefs))
    if unknown:
        raise ValueError(f"unknown Vref in PWM2_LEVELS: {unknown}")
    vref = [vrefs[v] for v in tokens]
    p2 = int(re.search(r"LED_PATH2_PIN_LEVEL_MIN\s+(\d+)", text).group(1))
    p3 = int(re.search(r"LED_PATH3_PIN_LEVEL_MIN\s+(\d+)", text).group(1))
    ramp = {}
    for level in range(1, len(dac) + 1):
        path = 3 if level >= p3 else 2 if level >= p2 else 1
        ramp[level] = (path, vref[level - 1], dac[level - 1])
    return ramp


# ---- the fork's aux LED settings (aw2016): colour balance, current ranges, aux ramp, white table ----

AW2016_IMAX = (5, 10, 15, 30)     # current ranges, lowest first (aw2016_range_current[])


def read_fork_aux(anduril):
    """the Lume10 build's aux settings, from the fork's sources: colour balance (CUR r, g, b), full scale
    of each current range per colour (aw2016 units), the aux ramp (PWM3_LEVELS, units), the white table
    (rows r, g, b in units, warmest first) and its colour temperatures (from the comment above it)"""
    a = pathlib.Path(anduril)
    hw = (a / "hw/fireflies/lume10/anduril.h").read_text()
    lib = (a / "lib/aw2016/aw2016.h").read_text()
    if re.search(r"#define\s+AW2016_WHITE_TABLE", hw):
        raise ValueError("the Lume10 hwdef has its own AW2016_WHITE_TABLE: read it from there")
    units_max = int(re.search(r"#define\s+AW2016_UNITS_MAX\s+(\d+)", lib).group(1))
    num = lambda v: units_max if v == "AW2016_UNITS_MAX" else int(v)
    cal = tuple(int(re.search(r"#define\s+AW2016_ACTIVE_CAL_%s\s+(\d+)" % c, hw).group(1)) for c in "RGB")
    ranges = tuple(tuple(num(v) for v in define_values(hw, f"AW2016_RANGE_UNITS_{c}")) for c in "RGB")
    ramp = [int(v) for v in define_values(hw, "PWM3_LEVELS")]
    flat = [int(v.strip("{} ")) for v in define_values(lib, "AW2016_WHITE_TABLE")]
    table = [tuple(flat[i:i + 3]) for i in range(0, len(flat), 3)]
    m = re.search(r"//\s*CCT \(K\):\s*([\d,\s]+)\n#ifndef AW2016_WHITE_TABLE", lib)
    cct = [int(v) for v in m.group(1).replace(",", " ").split()]
    if len(cct) != len(table) or any(len(r) != len(AW2016_IMAX) for r in ranges) or ramp[-1] != units_max:
        raise ValueError("unexpected aw2016 white table / range units / aux ramp in the fork")
    return dict(cal=cal, ranges=ranges, ramp=ramp, table=table, cct=cct, units_max=units_max)


def fork_pick_range(fa, units):
    """aw2016_pick_range(): the lowest range in which every colour fits (with its 1.2 % margin)"""
    for k in range(len(AW2016_IMAX) - 1):
        if all(u <= f[k] + (f[k] >> 7) + (f[k] >> 8) for u, f in zip(units, fa["ranges"])):
            return k
    return len(AW2016_IMAX) - 1


def fork_registers(fa, units):
    """aw2016_show(): (IMAX mA, CUR r/g/b, PWM r/g/b) for a colour in aw2016 units"""
    k = fork_pick_range(fa, units)
    pwm = []
    for u, f in zip(units, fa["ranges"]):
        full = f[k]
        pwm.append((min(u, full) * 255 + (full >> 1)) // full)
    return AW2016_IMAX[k], fa["cal"], tuple(pwm)


def fork_white_units(fa, row, level):
    """set_level_auxrgb_cct() at a white table row (no interpolation) and a 1-based aux ramp level"""
    v = fa["ramp"][level - 1]
    div = fa["ramp"][-1] * 255
    return tuple((a * 255 * v + (div >> 1)) // div for a in fa["table"][row])


def fork_range_tops(fa, row):
    """per current range below the top one: the highest aux ramp level the white row still shows in it"""
    tops = []
    for k in range(len(AW2016_IMAX) - 1):
        lv = [l for l in range(1, len(fa["ramp"]) + 1)
              if fork_pick_range(fa, fork_white_units(fa, row, l)) == k]
        if lv:
            tops.append(max(lv))
    return tops


# ---- sections ----

class Section:
    """one section: firmware entries (code) and the expanded steps (timeline)"""

    def __init__(self, name, title, setup, camera, ramp, wait_before=False, high=False):
        self.high = high      # LEVEL steps up to MAX_LEVEL_HIGH
        self.name = name
        self.title = title
        self.setup = setup
        self.camera = camera
        self.wait_before = wait_before
        self.ramp = ramp
        self.code = []        # (kind, ticks, params) firmware entries of the body
        self.steps = []       # expanded body steps (dicts)
        self.block = None
        self.group = 0        # exposure group
        self.ref = None       # (kind, params, info) of the reference light
        self._rep = None

    # --- reference light: header, setup window and syncs use it ---
    def set_ref(self, kind, **kw):
        if kind == "main":
            check_main(kw["path"], kw["vref"], kw["dac"])
            self.ref = (MAIN, [kw["path"] | (kw["vref"] << 4), kw["dac"] & 0xff, kw["dac"] >> 8],
                        dict(kind=MAIN, path=kw["path"], vref=kw["vref"], dac=kw["dac"], led="main",
                             expect=main_units(kw["path"], kw["vref"], kw["dac"])))
        elif kind == "level":
            path, vref, dac = self.ramp[kw["level"]]
            check_level(self.ramp, kw["level"], self.high)
            self.ref = (LEVEL, [kw["level"], 0],
                        dict(kind=LEVEL, level=kw["level"], method="anduril", path=path, vref=vref, dac=dac,
                             led="main", expect=main_units(path, vref, dac)))
        elif kind == "aux":
            linear, imax, cur, pwm = kw["linear"], kw["imax"], kw["cur"], kw["pwm"]
            check_aux(imax, cur, pwm)
            mode = (0x80 if linear else 0) | IMAX_CODE[imax]
            r, g, b = cur
            u = aux_units(linear, imax, cur, pwm)
            lit = [i for i in range(3) if pwm[i] and cur[i]]
            # several LEDs (white): the same LED key and expect as such a body step ("rgb", the sum)
            led = "rgb" if len(lit) > 1 else "rgb"[max(range(3), key=lambda i: u[i])]
            self.ref = (AUX, [mode, (r << 4) | g, b, *pwm],
                        dict(kind=AUX, linear=linear, imax=imax, cur=list(cur), pwm=list(pwm), led=led,
                             expect=sum(u) if len(lit) > 1 else max(u)))
        else:
            raise ValueError(kind)

    # --- body steps ---
    def _step(self, kind, ticks, params, tag, **info):
        if not 1 <= ticks <= 255:
            raise ValueError(f"{self.name}: step ticks {ticks} out of range")
        st = dict(kind=kind, ticks=ticks, block=self.block, group=self.group, tag=tag, **info)
        self.steps.append(st)
        self.code.append((kind, ticks, list(params)))
        if self._rep is not None:
            self._rep["steps"].append(st)
        return st

    def dark(self, ticks, tag="dark"):
        while ticks > 0:
            t = min(255, ticks)
            self._step(DARK, t, [], tag, expect=0.0, led=None)
            ticks -= t

    def gap(self):
        """1 s dark between exposure groups (the app may change its exposure here)"""
        if self._rep is not None:
            raise ValueError("no exposure gap inside a repeat")
        self.dark(GAP, tag="gap")
        self.group += 1

    def main(self, path, vref, dac, tag, ticks=STEP, **info):
        check_main(path, vref, dac)
        self._step(MAIN, ticks, [path | (vref << 4), dac & 0xff, dac >> 8], tag,
                   path=path, vref=vref, dac=dac, led="main", expect=main_units(path, vref, dac), **info)

    def level(self, lv, tag, method="anduril", ticks=STEP, **info):
        path, vref, dac = self.ramp[lv]
        check_level(self.ramp, lv, self.high)
        self._step(LEVEL, ticks, [lv, METHODS[method]], tag, level=lv, method=method,
                   path=path, vref=vref, dac=dac, led="main", expect=main_units(path, vref, dac), **info)

    def ramp_levels(self, lo, hi, method, tag, ticks=1, **info):
        """one RAMP entry: levels lo..hi (or down), one level per `ticks`"""
        step = 1 if hi >= lo else -1
        levels = list(range(lo, hi + step, step))
        for lv in levels:
            check_level(self.ramp, lv, self.high)
        kind_ticks = ticks
        start = len(self.steps)
        for lv in levels:
            path, vref, dac = self.ramp[lv]
            st = dict(kind=LEVEL, ticks=kind_ticks, block=self.block, group=self.group, tag=tag, level=lv,
                      method=method, path=path, vref=vref, dac=dac, led="main",
                      expect=main_units(path, vref, dac), **info)
            self.steps.append(st)
            if self._rep is not None:
                self._rep["steps"].append(st)
        self.code.append((RAMP, kind_ticks, [lo, hi, METHODS[method]]))
        return self.steps[start:]

    def aux(self, linear, imax_ma, cur, pwm, tag, ticks=STEP, **info):
        r, g, b = cur
        check_aux(imax_ma, cur, pwm)
        mode = (0x80 if linear else 0) | IMAX_CODE[imax_ma]
        u = aux_units(linear, imax_ma, cur, pwm)
        lit = [i for i in range(3) if pwm[i] and cur[i]]
        led = "rgb"[max(lit, key=lambda i: u[i])] if lit else None
        used = [i for i in range(3) if pwm[i] or cur[i]]
        if len(lit) > 1:
            led = "rgb"     # several LEDs: plan with their sum (the camera sees the mix)
        st = self._step(AUX, ticks, [mode, (r << 4) | g, b, *pwm], tag,
                        linear=linear, imax=imax_ma, cur=list(cur), pwm=list(pwm), led=led,
                        expect=(sum(u) if len(lit) > 1 else max(u)) if lit else 0.0, **info)
        if len(used) <= 1:
            # one LED (or none): the compact entry (the timeline keeps kind AUX)
            j = used[0] if used else 0
            self.code[-1] = (AUX1, ticks, [mode, (j << 4) | cur[j], pwm[j]])

    def hold(self, ticks, fn, *args, **kw):
        """a long steady step, split into <= 255 tick pieces"""
        while ticks > 0:
            t = min(255, ticks)
            fn(*args, ticks=t, **kw)
            ticks -= t

    # --- repeats: play the entries between begin and end `count` times in all ---
    def repeat_begin(self):
        if self._rep is not None:
            raise ValueError("nested repeat")
        self._rep = dict(code_start=len(self.code), steps=[])

    def repeat_end(self, count):
        rep, self._rep = self._rep, None
        if count < 1 or count > 256:
            raise ValueError("repeat count")
        body = self.code[rep["code_start"]:]
        back = sum(2 + PARAM_BYTES[k] for k, _, _ in body)
        if count > 1:
            self.code.append((REPEAT, 1, [count - 1, back & 0xff, back >> 8]))
            for n in range(1, count):
                for st in rep["steps"]:
                    c = dict(st)
                    c["rep"] = n
                    self.steps.append(c)


def check_level(ramp, lv, high=False):
    top = MAX_LEVEL_HIGH if high else MAX_LEVEL
    if lv not in ramp or lv > top:
        raise ValueError(f"ramp level {lv} out of range (max {top})")
    if not high:
        check_main(*ramp[lv])


def green(s, linear, imax, cur_g, pwm_g, tag, **kw):
    s.aux(linear, imax, (0, cur_g, 0), (0, pwm_g, 0), tag, **kw)


# ---- run 1: calibration ----

AUX_COLORS = {"r": (0, "red"), "g": (1, "green"), "b": (2, "blue")}
BALANCE_CUR = (15, 4, 5)   # the stock firmware's white balance at the 30 mA range (r, g, b)


def section_aux_balance(ramp, fa):
    """the three LEDs next to each other and together (white), in the same exposure, for their
    relative brightness and colour (XYZ from the camera's colour matrices) and the colour balance:
    at the stock balance (as on 2026-12-03), at the fork's balance and at equal currents"""
    s = Section("aux-balance", "Aux LEDs (colour balance)",
                "Aux LEDs: the light head a few cm from the white card, aux LEDs pointing at it. "
                "Best with a card without optical brighteners (they glow under blue).",
                dict(mode="raw", fps=30, pwm_ms=4, channel="max"), ramp)
    s.set_ref("aux", linear=True, imax=30, cur=BALANCE_CUR, pwm=(255, 255, 255))

    def cycle(imax, cur, q, tag_sfx, reps=6):
        for k in range(reps):
            for i, cname in enumerate(("red", "green", "blue")):
                c = [0, 0, 0]
                p = [0, 0, 0]
                c[i], p[i] = cur[i], q
                s.aux(True, imax, tuple(c), tuple(p), "single", led_name=cname, balance=tag_sfx, rep_k=k)
            s.aux(True, imax, tuple(cur), (q, q, q), "white", balance=tag_sfx, rep_k=k)
            s.dark(STEP, tag="dark")

    # at the stock maximum (30 mA range, the stock CUR balance 15:4:5, PWM 255)
    s.block = "balance-max"
    cycle(30, BALANCE_CUR, 255, "max")
    s.gap()
    # at the fork's colour balance (30 mA range, CUR AW2016_ACTIVE_CAL_*: 15:6:3, green 12 mA)
    s.block = "balance-fork"
    cycle(30, fa["cal"], 255, "fork")
    s.gap()
    # at the 5 mA range, every LED at CUR 15 (equal current: the LEDs' own efficiency)
    s.block = "balance-5ma"
    cycle(5, (15, 15, 15), 255, "5mA")
    s.gap()
    return s


def aux_max_cur(i, imax, limits=STOCK_MAX_MA):
    """highest CUR for LED i at IMAX imax within `limits` (mA per colour; default the stock maximum)"""
    return min(15, limits[i] * 15 // imax)


def section_aux_color(ramp, color):
    """one aux LED (r, g or b): its own section, so the app meters this LED in the setup window"""
    i, cname = AUX_COLORS[color]
    curmax = aux_max_cur(i, 30)          # red 15, green 4, blue 5 at the 30 mA range
    s = Section(f"aux-{color}", f"Aux LEDs ({cname})",
                "Aux LEDs: the light head a few cm from the white card, aux LEDs pointing at it.",
                dict(mode="raw", fps=30, pwm_ms=4, channel=color), ramp)

    def one(linear, imax, cur, pwm, tag, **kw):
        c = [0, 0, 0]
        p = [0, 0, 0]
        c[i], p[i] = cur, pwm
        s.aux(linear, imax, tuple(c), tuple(p), tag, led_name=cname, **kw)

    # reference: this LED at its stock maximum (30 mA range, highest allowed CUR, PWM 255)
    rc = [0, 0, 0]
    rp = [0, 0, 0]
    rc[i], rp[i] = curmax, 255
    s.set_ref("aux", linear=True, imax=30, cur=tuple(rc), pwm=tuple(rp))

    s.block = "ruler-pwm"   # linear PWM: checks the camera's linearity (RAW should be linear)
    for q in [0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96,
              128, 160, 192, 224, 255]:
        one(True, 5, 15, q, "ruler", q=q)
    s.gap()

    s.block = "ruler-cur"   # the CUR register as a second, analog ruler
    for c in range(1, 16):
        one(True, 5, c, 255, "ruler-cur", c=c)
    s.gap()

    # the exponential PWM curve (5 mA, CUR 15) in two exposure groups, every 2nd PWM value,
    # with linear anchors of about each group's brightest step (drift) and an overlap
    s.block = "exp-curve"
    for k, p in enumerate(range(120, 256, 2)):
        if k % 16 == 0:
            one(True, 5, 15, 255, "anchor")
        one(False, 5, 15, p, "exp", p=p)
    one(False, 5, 15, 255, "exp", p=255)
    one(True, 5, 15, 255, "anchor")
    s.gap()
    for k, p in enumerate(range(0, 128, 2)):
        if k % 16 == 0:
            one(True, 5, 15, 64, "anchor")
        one(False, 5, 15, p, "exp", p=p)
    one(True, 5, 15, 64, "anchor")
    s.gap()

    # the low end of the curve with more light (this LED at its stock maximum), its linear
    # ruler, and a dim ruler (10 mA, CUR 1) that reaches ~45x lower than the 5 mA one
    s.block = "exp-low"
    for q in [0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96,
              128, 160, 192, 224, 255]:
        one(True, 30, curmax, q, "ruler", q=q)
    s.gap()
    for q in [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96,
              128, 160, 192, 224, 255]:
        one(True, 10, 1, q, "ruler", q=q, ruler="dim")
    s.gap()
    for k, p in enumerate(range(0, 101, 2)):
        if k % 16 == 0:
            one(True, 30, curmax, 48, "anchor")
        # the dimmest steps get twice the time (more frames to average)
        one(False, 30, curmax, p, "exp", p=p, ticks=2 * STEP if p <= 40 else STEP)
    one(True, 30, curmax, 48, "anchor")
    s.gap()

    # current range ratios of this LED: reference A = range k at PWM 255, candidates B = range
    # k+1 around the nominal PWM (every 2nd value), alternating; CUR within the stock maximum
    # at 30 mA (the ratio of the ranges does not depend on CUR)
    for lo, hi, q_from, q_to in [(5, 10, 115, 140), (10, 15, 155, 185),
                                 (15, 30, 115, 140), (5, 30, 36, 50)]:
        s.block = f"range-{lo}-{hi}"
        for q in range(q_from, q_to + 1, 2):
            one(True, lo, curmax, 255, "ref", ref=f"{lo}mA")
            one(True, hi, curmax, q, "cand", q=q)
        one(True, lo, curmax, 255, "ref", ref=f"{lo}mA")
        s.gap()
    return s


# ---- run 3: aux white (the fork's white channel and what it is made of) ----

WHITE_SETUP = ("Aux LEDs: the light head a few cm from the white card, aux LEDs pointing at it. "
               "Best with a card without optical brighteners (they glow under blue).")
WHITE_CAMERA = dict(mode="raw", fps=30, pwm_ms=4, channel="max")


def _fork_step(s, fa, units, tag, ticks=STEP, **info):
    """an aux step as the fork shows `units` (aw2016_show(): range, balance, PWM)"""
    imax, cur, pwm = fork_registers(fa, units)
    s.aux(True, imax, cur, pwm, tag, ticks=ticks, units=list(units), **info)


def _single(fa, i, imax, cur_i, pwm_i):
    c, p = [0, 0, 0], [0, 0, 0]
    c[i], p[i] = cur_i, pwm_i
    return imax, tuple(c), tuple(p)


def _white_rows(fa, ccts):
    """table rows nearest to these colour temperatures (no repeats)"""
    rows = []
    for k in ccts:
        r = min(range(len(fa["cct"])), key=lambda i: abs(fa["cct"][i] - k))
        if r not in rows:
            rows.append(r)
    return rows


def section_white_current(ramp, fa):
    """each LED alone, light and colour against its current: the 30 mA range with CUR 1 up to the
    limit (AUX_MAX_MA: red 30, green 12, blue 10 mA), and the lower ranges at the fork's CUR (the
    currents the aux ramp uses when dimmer). Every candidate alternates with the reference (the LED
    at the fork's full current), so slow drift cancels in the ratio."""
    s = Section("white-current", "Aux LEDs (light and colour vs current)", WHITE_SETUP, WHITE_CAMERA, ramp)
    cal = fa["cal"]
    s.set_ref("aux", linear=True, imax=30, cur=(cal[0], 0, 0), pwm=(255, 0, 0))
    for i, (color, (_, cname)) in enumerate(AUX_COLORS.items()):
        s.block = f"current-{color}"
        ref = _single(fa, i, 30, cal[i], 255)
        cands = [(30, c) for c in range(1, aux_max_cur(i, 30, AUX_MAX_MA) + 1)]
        cands += [(AW2016_IMAX[k], cal[i]) for k in range(len(AW2016_IMAX) - 1)]
        for k in range(2):
            for imax, c in cands:
                s.aux(True, *ref, "ref", led_name=cname, ma=30 * cal[i] / 15, rep_k=k)
                rng = AW2016_IMAX.index(imax) if c == cal[i] else None
                s.aux(True, *_single(fa, i, imax, c, 255), "cand", led_name=cname, ma=imax * c / 15, rep_k=k,
                      **({} if rng is None else dict(
                          range_ma=imax, fork_ratio=fa["ranges"][i][rng] / fa["ranges"][i][-1])))
        s.aux(True, *ref, "ref", led_name=cname, ma=30 * cal[i] / 15)
        s.gap()
    return s


def section_white_table(ramp, fa):
    """the fork's white table: every row at full aux brightness, with the three LEDs alone at full
    (their sum, scaled by PWM, predicts each row); then some rows down the aux ramp, at the top level
    of each current range and the level above it (the colour at every range switch)"""
    s = Section("white-table", "Aux white (the white table)", WHITE_SETUP, WHITE_CAMERA, ramp)
    top = len(fa["ramp"])
    n = len(fa["table"])
    imax, cur, pwm = fork_registers(fa, fa["table"][-1])
    s.set_ref("aux", linear=True, imax=imax, cur=cur, pwm=pwm)
    s.block = "table-full"
    for k in range(3):
        for i, (color, (_, cname)) in enumerate(AUX_COLORS.items()):
            s.aux(True, *_single(fa, i, 30, fa["cal"][i], 255), "single", led_name=cname, rep_k=k)
        order = range(n) if k % 2 == 0 else range(n - 1, -1, -1)
        for r in order:
            _fork_step(s, fa, fork_white_units(fa, r, top), "row", row=r, cct=fa["cct"][r], level=top, rep_k=k)
    s.gap()
    s.block = "table-levels"
    rows = _white_rows(fa, (1800, 2700, 4000, 6500))
    for k in range(3):
        for r in rows:
            levels = sorted({lv for t_ in fork_range_tops(fa, r) for lv in (t_, t_ + 1)} | {top})
            for lv in levels:
                u = fork_white_units(fa, r, lv)
                _fork_step(s, fa, u, "row-level", row=r, cct=fa["cct"][r], level=lv,
                           range_ma=AW2016_IMAX[fork_pick_range(fa, u)], rep_k=k)
    s.gap()
    return s


DRIFT_LOW_S = 20        # before and after: the row at the top of the 5 mA range (LEDs nearly cold)
DRIFT_BLOCKS = 8        # full brightness: this many blocks of DRIFT_BLOCK_S s, each ending with probes
DRIFT_BLOCK_S = 14


def section_white_drift(ramp, fa, target_cct):
    """warm-up of one white row (the table row nearest target_cct): first at a low level (the LEDs cool
    down), then at full brightness for about 2 minutes in 1 s steps, with the LEDs alone (same PWM as in
    the row) every 15 s: which LED changes how much while it warms up, then low again (cooling).
    One section per row, so the app meters each row in its own setup window."""
    top = len(fa["ramp"])
    rows = _white_rows(fa, (target_cct,))
    cct = fa["cct"][rows[0]]
    s = Section(f"white-drift-{cct}", f"Aux white {cct} K (warm-up drift)", WHITE_SETUP, WHITE_CAMERA, ramp)
    imax, cur, pwm = fork_registers(fa, fa["table"][rows[0]])
    s.set_ref("aux", linear=True, imax=imax, cur=cur, pwm=pwm)
    for r in rows:
        s.block = f"drift-{cct}"
        low = fork_white_units(fa, r, fork_range_tops(fa, r)[0])
        full = fork_white_units(fa, r, top)
        f_imax, f_cur, f_pwm = fork_registers(fa, full)
        for k in range(DRIFT_LOW_S):
            _fork_step(s, fa, low, "low", ticks=64, row=r, cct=cct, phase="before", t_s=k)
        s.repeat_begin()
        for k in range(DRIFT_BLOCK_S):
            _fork_step(s, fa, full, "full", ticks=64, row=r, cct=cct, phase="full", t_s=k)
        for i, (color, (_, cname)) in enumerate(AUX_COLORS.items()):
            if f_pwm[i]:
                s.aux(True, *_single(fa, i, f_imax, f_cur[i], f_pwm[i]), "probe", led_name=cname, row=r,
                      cct=cct, phase="full")
        s.repeat_end(DRIFT_BLOCKS)
        for k in range(DRIFT_LOW_S):
            _fork_step(s, fa, low, "low", ticks=64, row=r, cct=cct, phase="after", t_s=k)
        s.gap()
    return s


def section_main(ramp, wait_before=True):
    s = Section("main", "Main LED (bright)",
                "Main LED: the light 10-30 cm from the white card (or a white wall).",
                dict(mode="raw", fps=60, channel="max"), ramp, wait_before=wait_before)
    s.set_ref("main", path=3, vref=V10, dac=23)   # ramp level 53: the brightest step

    # path 2 -> 3: fixed reference on path 3 (low DAC values, like ramp level 51),
    # candidates on path 2 at 2.5 V around the expected match (gain ratio 105..170)
    for d in [12, 14, 16, 18]:
        s.block = f"path23-d{d}"
        lo = round(d * 1.024 / 2.5 * 105)
        hi = min(1023, round(d * 1.024 / 2.5 * 170))
        for a in range(lo - lo % 8, hi + 1, 8):
            s.main(3, V10, d, "ref", ref=f"p3-d{d}")
            s.main(2, V25, a, "cand", a=a)
        s.main(3, V10, d, "ref", ref=f"p3-d{d}")
        s.gap()

    # Vref check: 2.5 V / 1.024 V on path 2 (expected match at DAC 976.6)
    s.block = "vref"
    for a in range(940, 1024, 2):
        s.main(2, V25, 400, "ref", ref="p2-v25-400")
        s.main(2, V10, a, "cand", a=a)
    s.main(2, V25, 400, "ref", ref="p2-v25-400")
    s.gap()

    # the ramp from level 6 (path 2) up to the limit, one exposure group per path and Vref,
    # each starting with the last level of the group before (overlap)
    s.block = "ramp"
    prev = None
    for level in range(6, MAX_LEVEL + 1):
        path, vref, dac = ramp[level]
        if prev is not None and (path, vref) != (ramp[prev][0], ramp[prev][1]):
            s.gap()
            s.main(*ramp[prev], "level", level=prev, overlap=True)
        s.main(path, vref, dac, "level", level=level)
        prev = level
    s.gap()
    return s


def section_mainlow(ramp):
    s = Section("mainlow", "Main LED (dim)",
                "Dim main LED: a sheet of paper directly on the light head; the camera films the lit paper.",
                dict(mode="raw", fps=30, channel="max"), ramp, wait_before=True)
    s.set_ref("main", path=ramp[12][0], vref=ramp[12][1], dac=ramp[12][2])

    # path 1 -> 2: fixed reference on path 2, candidates on path 1 at 2.5 V, ratio 70..220
    for d in [4, 5, 6, 7]:
        s.block = f"path12-d{d}"
        lo = round(d * 1.024 / 2.5 * 70)
        hi = min(1023, round(d * 1.024 / 2.5 * 220))
        for a in range(lo - lo % 8, hi + 1, 8):
            s.main(2, V10, d, "ref", ticks=32, ref=f"p2-d{d}")
            s.main(1, V25, a, "cand", a=a)
        s.main(2, V10, d, "ref", ticks=32, ref=f"p2-d{d}")
        s.gap()

    # ramp levels 1-12, one exposure group per path and Vref (levels 1-5 get 4x the time)
    s.block = "ramp"
    prev = None
    for level in range(1, 13):
        path, vref, dac = ramp[level]
        ticks = 4 * STEP if level <= 5 else 2 * STEP if level == 6 else STEP
        if prev is not None and (path, vref) != (ramp[prev][0], ramp[prev][1]):
            s.gap()
            s.main(*ramp[prev], "level", level=prev, overlap=True, ticks=4 * STEP if prev <= 5 else STEP)
        s.main(path, vref, dac, "level", level=level, ticks=ticks)
        prev = level
    s.gap()
    return s


# ---- run 2: power path / Vref switches of the real ramp, time resolved ----

HOLD = 32       # ticks per level in the transition tests (0.5 s)
REPEATS = 6


def switch_tests(s, pairs, ramp_lo, ramp_hi, ramp_methods=BASE_METHODS, ramp_repeats=3):
    """pairs: (a, b, methods); each pair goes a <-> b REPEATS times per method"""
    for a, b, methods in pairs:
        for m in methods:
            s.block = f"switch-{a}-{b}-{m}"
            s.level(a, "settle", method="anduril", ticks=HOLD)
            s.repeat_begin()
            s.level(b, "up", method=m, ticks=HOLD, pair=[a, b])
            s.level(a, "down", method=m, ticks=HOLD, pair=[a, b])
            s.repeat_end(REPEATS)
    # whole ramps at Anduril's speed (one level per tick), 3x per method
    for m in ramp_methods:
        s.block = f"ramp-{m}"
        s.level(ramp_lo, "settle", method="anduril", ticks=HOLD)
        s.repeat_begin()
        s.ramp_levels(ramp_lo, ramp_hi, m, "ramp-up")
        s.hold(HOLD, s.level, ramp_hi, "top", method="anduril")
        s.ramp_levels(ramp_hi, ramp_lo, m, "ramp-down")
        s.hold(HOLD, s.level, ramp_lo, "bottom", method="anduril")
        s.repeat_end(ramp_repeats)


def section_switch_bright(ramp):
    s = Section("switch-bright", "Ramp switches (bright)",
                "Main LED: the light 10-30 cm from the white card (or a white wall).",
                dict(mode="hs", fps=240, channel="max"), ramp)
    s.set_ref("level", level=MAX_LEVEL)
    all_m = list(BASE_METHODS)
    switch_tests(s, [(37, 38, ["anduril"]), (38, 39, all_m), (49, 50, ["anduril"]),
                     (50, 51, all_m), (51, 52, ["anduril"])], 30, MAX_LEVEL)
    s.gap()
    return s


def section_switch_dim(ramp):
    s = Section("switch-dim", "Ramp switches (dim)",
                "Dim main LED: a sheet of paper directly on the light head; the camera films the lit paper.",
                dict(mode="raw", fps=60, channel="max"), ramp, wait_before=True)
    s.set_ref("level", level=12)
    all_m = list(BASE_METHODS)
    switch_tests(s, [(2, 3, ["anduril"]), (3, 4, all_m), (4, 5, ["anduril"]),
                     (5, 6, all_m), (6, 7, ["anduril"])], 1, 12)
    s.gap()
    return s


# ---- run 4: the upper ramp (up to the ramp ceiling) and kick variants for 5 -> 6 ----

def section_switch_high(ramp):
    s = Section("switch-high", "Ramp switches (upper ramp)",
                "Main LED, bright: the light about 1 m from the white wall (it gets much brighter).",
                dict(mode="hs", fps=240, channel="max"), ramp, high=True)
    s.set_ref("level", level=MAX_LEVEL_HIGH)
    switch_tests(s, [(123, 124, ["anduril"]), (124, 125, ["anduril", "dac0", "safe"]),
                     (125, 126, ["anduril"])], 54, MAX_LEVEL_HIGH, ramp_methods=["anduril"])
    s.gap()
    return s


def section_kick_tune(ramp, wait_before=True):
    s = Section("kick-tune", "Kick variants (5 -> 6, dim)",
                "Dim main LED: a sheet of paper directly on the light head; the camera films the lit paper.",
                dict(mode="raw", fps=60, channel="max"), ramp, wait_before=wait_before)
    s.set_ref("level", level=12)
    kicks = ["anduril", "kick", "kick15", "kick15s", "kick125", "kick2s"]
    switch_tests(s, [(5, 6, kicks)], 1, 12, ramp_methods=kicks)
    s.gap()
    return s


# ---- run 3: a short self test of the app (every camera mode, a wait, headers) ----

def section_selftest_raw(ramp):
    s = Section("selftest-raw", "Self test (RAW)",
                "Main LED: the light 10-30 cm from the white card.",
                dict(mode="raw", fps=60, channel="max"), ramp)
    s.set_ref("level", level=40)
    s.block = "steps"
    for lv in [40, 30, 20, 30, 40]:
        s.level(lv, "level")
    s.gap()
    s.block = "dim"
    for lv in [10, 8, 6, 8, 10]:
        s.level(lv, "level")
    s.gap()
    return s


def section_selftest_hs(ramp):
    s = Section("selftest-hs", "Self test (240 fps)",
                "Main LED: the light 10-30 cm from the white card.",
                dict(mode="hs", fps=240, channel="max"), ramp, wait_before=True)
    s.set_ref("level", level=MAX_LEVEL)
    s.block = "switch-50-51-anduril"
    s.level(50, "settle", ticks=HOLD)
    s.repeat_begin()
    s.level(51, "up", ticks=HOLD, pair=[50, 51])
    s.level(50, "down", ticks=HOLD, pair=[50, 51])
    s.repeat_end(3)
    s.gap()
    return s


# ---- assembling a run ----

def ref_step(sec, ticks, tag, block):
    kind, params, info = sec.ref
    st = dict(info, ticks=ticks, tag=tag, block=block, group=-1)
    return (kind, ticks, params), st


def section_code(sec, run_no, sec_no, hash8):
    """firmware entries of one whole section, and its timeline (from the setup window on)"""
    H = HEADER
    pre = []
    if sec.wait_before:
        pre.append((WAIT, 1, []))
    # aiming: the reference light, steady, at the start of the run and after every WAIT
    aim_ticks = AIM if (sec_no == 0 or sec.wait_before) else 0
    t = aim_ticks
    while t > 0:
        pre.append(ref_step(sec, min(255, t), "aim", "aim")[0])
        t -= min(255, t)
    # header
    pre.append((DARK, H["lead_dark"], []))
    on = lambda t: ref_step(sec, t, "header", "header")[0]
    pre.append(on(H["start_on"]))
    pre.append((DARK, H["start_dark"], []))
    for bit in header_bits(run_no, sec_no, hash8):
        pre.append(on(H["bit1_on"] if bit else H["bit0_on"]))
        pre.append((DARK, H["bit_dark"], []))
    pre.append((DARK, H["tail_dark"], []))
    header_ticks = sum(t for k, t, _ in pre if k != WAIT) - aim_ticks

    # timeline: setup window ("preview"), start sync, body, end sync
    tl_code, tl_steps = [], []

    def add(entry, st):
        tl_code.append(entry)
        tl_steps.append(st)

    def dark(ticks, tag, block):
        add((DARK, ticks, []), dict(kind=DARK, ticks=ticks, tag=tag, block=block, group=-1, expect=0.0, led=None))

    setup = SETUP_TICKS[sec.camera["mode"]]
    while setup > 0:
        t = min(255, setup)
        add(*ref_step(sec, t, "preview", "preview"))
        setup -= t

    def sync(flashes, block):
        dark(62, "sync-dark", block)
        for i in range(flashes):
            e, st = ref_step(sec, 16, "sync-on", block)
            st["flash"] = i
            add(e, st)
            dark(16, "sync-off", block)
        dark(62, "sync-dark", block)

    sync(3, "sync-start")
    body_start = len(tl_steps)
    tl_code.extend(sec.code)
    tl_steps.extend(sec.steps)
    sync(2, "sync-end")
    trailer = [(DARK, TRAILER, [])]
    return pre, tl_code, tl_steps, header_ticks, body_start, trailer, aim_ticks


def encode(entries):
    out = bytearray()
    for kind, ticks, params in entries:
        if len(params) != PARAM_BYTES[kind]:
            raise ValueError(f"kind {kind}: {len(params)} params")
        out += bytes([kind, ticks if kind != WAIT else 1, *params])
    out += bytes([END, 0])
    return bytes(out)


def group_info(steps):
    """per exposure group: brightest expected step (for the app's exposure plan) and checks"""
    groups = {}
    for st in steps:
        g = st["group"]
        if g < 0:
            continue
        d = groups.setdefault(g, dict(group=g, max_expect=0.0, min_expect=None, ticks=0, leds=set(), blocks=[]))
        d["ticks"] += st["ticks"]
        if st["block"] not in d["blocks"]:
            d["blocks"].append(st["block"])
        e = st.get("expect", 0.0)
        if e > 0:
            d["max_expect"] = max(d["max_expect"], e)
            d["min_expect"] = e if d["min_expect"] is None else min(d["min_expect"], e)
            d["leds"].add(st["led"])
    out = []
    for g in sorted(groups):
        d = groups[g]
        d["leds"] = sorted(d["leds"])
        out.append(d)
    return out


def check_section(sec, steps):
    # dark stretches inside an exposure group must be shorter than the gaps between groups
    run_dark, prev_group = 0, None
    for st in steps:
        g = st["group"]
        if g < 0:
            run_dark, prev_group = 0, None
            continue
        if st["expect"] == 0 and st["tag"] != "gap":
            run_dark = run_dark + st["ticks"] if g == prev_group else st["ticks"]
            if run_dark > MAX_GROUP_DARK:
                raise ValueError(f"{sec.name}: {run_dark} dark ticks inside exposure group {g} ({st['block']})")
        else:
            run_dark = 0
        prev_group = g
    if sec.camera["mode"] != "hs":
        for d in group_info(steps):
            if d["min_expect"] and d["max_expect"] / d["min_expect"] > MAX_GROUP_RANGE:
                raise ValueError(f"{sec.name}: exposure group {d['group']} ({d['blocks']}) spans "
                                 f"{d['max_expect'] / d['min_expect']:.0f}:1 (max {MAX_GROUP_RANGE})")


def build_run(run_no, name, title, sections):
    # the hash covers the firmware table without the headers (which contain it)
    bodies = []
    for i, sec in enumerate(sections):
        _, tl_code, tl_steps, _, _, _, _ = section_code(sec, run_no, i, 0)
        bodies.append(encode(tl_code))
    h = hashlib.sha256(json.dumps([run_no, name]).encode() + b"".join(bodies)).hexdigest()
    hash8 = int(h[:2], 16)

    code, out_sections, tick = [], [], 0
    for i, sec in enumerate(sections):
        pre, tl_code, tl_steps, header_ticks, body_start, trailer, aim_ticks = section_code(sec, run_no, i, hash8)
        check_section(sec, tl_steps)
        code += pre + tl_code + trailer
        tick += aim_ticks + header_ticks
        t = 0
        steps = []
        for j, st in enumerate(tl_steps):
            d = {k: v for k, v in st.items()}
            d.update(index=j, start_tick=t)
            steps.append(d)
            t += st["ticks"]
        ref_info = dict(sec.ref[2])
        out_sections.append(dict(
            index=i, name=sec.name, title=sec.title, setup=sec.setup, wait_before=sec.wait_before,
            camera=sec.camera, ref=ref_info,
            aim_ticks=aim_ticks,    # steady ref light before the header (after the WAIT), for aiming
            header=dict(bits=header_bits(run_no, i, hash8), ticks=header_ticks),
            start_tick=tick,        # run tick of the setup window (WAIT time not counted)
            trailer_ticks=TRAILER,  # dark after the end sync, before the next section's WAIT / header
            groups=group_info(tl_steps),
            timeline=dict(format="anduril-cal-sequence", version=1, name=sec.name,
                          tick_hz_nominal=TICK_HZ_NOMINAL, start_wait_ticks=HEADER["tail_dark"],
                          total_ticks=t, steps=steps)))
        tick += t + TRAILER
    table = encode(code)
    return dict(name=name, run=run_no, title=title, hash=h[:16], hash8=hash8, table=table, sections=out_sections,
                total_ticks=tick)


def run_file(run):
    r = dict(format="anduril-cal-run", version=1, name=run["name"], run=run["run"], button=f"{run['run']}C",
             title=run["title"], hash=run["hash"], hash8=run["hash8"], tick_hz_nominal=TICK_HZ_NOMINAL,
             start_wait_ticks=START_WAIT, total_ticks=run["total_ticks"], table_bytes=len(run["table"]),
             protocol=dict(HEADER, kinds={"dark": DARK, "main": MAIN, "aux": AUX, "level": LEVEL}),
             methods=METHODS, kicks={str(k): dict(factor=v[0] / 4, ms=v[1] * 4) for k, v in KICKS.items()},
             sections=run["sections"])
    return r


def c_table(run):
    b = run["table"]
    rows = []
    for i in range(0, len(b), 16):
        rows.append("    " + ", ".join(str(x) for x in b[i:i + 16]) + ",")
    return (f"// run {run['run']} ({run['name']}): {len(run['sections'])} sections, {run['total_ticks']} ticks, "
            f"{len(b)} bytes, hash {run['hash']}\n"
            f"const uint8_t cal_run{run['run']}[] PROGMEM = {{\n" + "\n".join(rows) + "\n};\n")


def build_runs(anduril):
    ramp = read_ramp(anduril)
    fa = read_fork_aux(anduril)
    # The standard runs. The time-resolved switch tests (switch, kick, high) found one dip in the
    # Lume10 ramp (power path 1 -> 2 at level 5 -> 6, driver behaviour, see docs); their builders
    # stay here, their run files are archived in analysis/legacy_runs/ for those recordings.
    # in the order of a measurement session: app self test, aux LEDs alone, aux white (both on the
    # white card), main LED last (its own setup)
    return [
        build_run(1, "selftest", "App self test (short)",
                  [section_selftest_raw(ramp), section_selftest_hs(ramp)]),
        build_run(2, "aux", "Aux LEDs (red, green, blue)",
                  [section_aux_color(ramp, c) for c in "rgb"]),
        # (the warm-up sections, section_white_drift(), were in it until 2026-12-07: the warm-up
        # was below 0.3 %, so they are left out)
        build_run(3, "white", "Aux white (colour balance, current, white table)",
                  [section_aux_balance(ramp, fa), section_white_current(ramp, fa),
                   section_white_table(ramp, fa)]),
        build_run(4, "main", "Main LED (bright, then dim)",
                  [section_main(ramp, wait_before=False), section_mainlow(ramp)]),
    ]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--anduril", required=True, help="Anduril source tree (for the ramp tables)")
    ap.add_argument("--header", help="write the firmware header here")
    ap.add_argument("--runs", help="write <name>.json run files into this folder")
    args = ap.parse_args()

    runs = build_runs(args.anduril)
    total_bytes = 0
    for r in runs:
        if r["total_ticks"] + START_WAIT > MAX_TICKS * 0.9:
            sys.exit(f"{r['name']}: {r['total_ticks']} ticks is too close to the firmware timeout {MAX_TICKS}")
        total_bytes += len(r["table"])
        secs = ", ".join(f"{s['name']} {s['timeline']['total_ticks'] / TICK_HZ_NOMINAL:.0f} s"
                         for s in r["sections"])
        print(f"run {r['run']} {r['name']}: {r['total_ticks'] / TICK_HZ_NOMINAL:.0f} s without waits "
              f"({secs}), {len(r['table'])} bytes, hash {r['hash']}")
    print(f"tables: {total_bytes} bytes")

    if args.header:
        kicks = ", ".join(f"{{ {KICKS[m][0]}, {KICKS[m][1]} }}" for m in sorted(KICKS))
        h = ["// generated by tools/sequences.py, do not edit", "#pragma once", "",
             f"#define CAL_NUM_RUNS {len(runs)}",
             f"#define CAL_MAX_LEVEL_HIGH {MAX_LEVEL_HIGH}  // LEVEL steps: highest ramp level",
             f"#define CAL_KICK_FIRST {min(KICKS)}  // first kick method",
             f"#define CAL_NUM_KICKS {len(KICKS)}",
             "// per kick method: DAC factor in quarters, duration in 4 ms units",
             f"static const uint8_t cal_kicks[CAL_NUM_KICKS][2] = {{ {kicks} }};", ""] + [c_table(r) for r in runs]
        h.append("static const uint8_t * const cal_runs[CAL_NUM_RUNS] = { " +
                 ", ".join(f"cal_run{r['run']}" for r in runs) + " };\n")
        pathlib.Path(args.header).write_text("\n".join(h))
    if args.runs:
        out = pathlib.Path(args.runs)
        out.mkdir(parents=True, exist_ok=True)
        for r in runs:
            (out / f"{r['name']}.json").write_text(json.dumps(run_file(r), indent=1))
        (out / "index.json").write_text(json.dumps(
            dict(format="anduril-cal-run-index", version=1,
                 runs=[dict(name=r["name"], run=r["run"], title=r["title"], hash=r["hash"], file=f"{r['name']}.json")
                       for r in runs]), indent=1))


if __name__ == "__main__":
    main()
