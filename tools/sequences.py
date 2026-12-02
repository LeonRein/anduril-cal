#!/usr/bin/env python3
"""
Measurement sequences for the Lume10 calibration firmware.

This file is the single source of truth: it defines the sequences, checks every step
against the safety limits, and writes
  - a C header with the step tables for the firmware (cal-sequences.h)
  - one timeline JSON per sequence for the analysis (sequences/<name>.json)

Usage:
  tools/sequences.py --anduril anduril --header build/.../cal-sequences.h --timelines sequences

Step format (8 bytes, see firmware/overlay/ui/anduril/cal-mode.c):
  kind, ticks, p0..p5
  DARK: everything off
  MAIN: p0 = power path 1..3, p1 = vref (0: 1.024 V, 1: 2.5 V), p2/p3 = DAC low/high byte
  AUX:  p0 = bit 7 linear PWM, bits 0-1 GCR2.IMAX code; p1 = CUR red << 4 | CUR green;
        p2 = CUR blue; p3/p4/p5 = PWM red/green/blue
"""

import argparse
import json
import math
import pathlib
import re
import sys

# ---- limits (same values as cal-mode.c; checked here and again in the firmware) ----
MAX_PATH3_DAC = 24            # path 3 only at 1.024 V and DAC <= 24 (ramp level 51 = 20)
MAX_TICKS = 12 * 60 * 64      # firmware stops after this many ticks (CAL_MAX_TICKS)
TICK_HZ_NOMINAL = 64          # RTC PIT: 32768 Hz / 512 (real rate is fitted from the sync)
START_WAIT = 2 * 64           # firmware waits this long (all off) before step 0 (CAL_START_WAIT)

# ---- step kinds ----
END, DARK, MAIN, AUX = 0, 1, 2, 3
V10, V25 = 0, 1
IMAX_CODE = {15: 0b00, 30: 0b01, 5: 0b10, 10: 0b11}   # GCR2.IMAX
# highest aux LED current per color, in mA: what the stock firmware uses at most
# (red CUR 15 at 30 mA, green CUR 4 at 30 mA, blue CUR 5 at 30 mA); same as cal-mode.c
AUX_MAX_MA = (30, 8, 10)

STEP = 19       # ticks per measurement step (~0.3 s)
GAP = 32        # dark gap between blocks (~0.5 s)


class Seq:
    def __init__(self, name):
        self.name = name
        self.steps = []      # dicts, see add()
        self.block = None

    def add(self, kind, ticks, params, tag, **info):
        if not 1 <= ticks <= 255:
            raise ValueError(f"{self.name}: step ticks {ticks} out of range")
        self.steps.append(dict(kind=kind, ticks=ticks, params=list(params),
                               block=self.block, tag=tag, **info))

    def dark(self, ticks, tag="dark"):
        while ticks > 0:
            t = min(255, ticks)
            self.add(DARK, t, [0] * 6, tag)
            ticks -= t

    def main(self, path, vref, dac, tag, ticks=STEP, **info):
        check_main(path, vref, dac)
        self.add(MAIN, ticks, [path, vref, dac & 0xff, dac >> 8, 0, 0], tag,
                 path=path, vref=vref, dac=dac, **info)

    def aux(self, linear, imax_ma, cur, pwm, tag, ticks=STEP, **info):
        r, g, b = cur
        check_aux(imax_ma, cur, pwm)
        mode = (0x80 if linear else 0) | IMAX_CODE[imax_ma]
        self.add(AUX, ticks, [mode, (r << 4) | g, b, *pwm], tag,
                 linear=linear, imax=imax_ma, cur=list(cur), pwm=list(pwm), **info)

    def hold(self, ticks, fn, *args, **kw):
        """a long steady step, split into <= 255 tick pieces"""
        while ticks > 0:
            t = min(255, ticks)
            fn(*args, ticks=t, **kw)
            ticks -= t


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


def green(seq, linear, imax, cur_g, pwm_g, tag, **kw):
    seq.aux(linear, imax, (0, cur_g, 0), (0, pwm_g, 0), tag, **kw)


# ---- sync patterns: a few flashes, so the analysis can find start, end and clock rate ----

def sync(seq, on, flashes, name):
    seq.block = name
    seq.dark(62, tag="sync-dark")
    for i in range(flashes):
        on(tag="sync-on", ticks=16, flash=i)
        seq.dark(16, tag="sync-off")
    seq.dark(62, tag="sync-dark")


# ---- aux sequence (green LED, camera G channel) ----

def build_aux():
    s = Seq("aux")
    # brightest aux step: green 8 mA (30 mA range, CUR 4), like the stock firmware's maximum
    bright = lambda tag, ticks, **kw: green(s, True, 30, 4, 255, tag, ticks=ticks, **kw)

    s.block = "preview"   # aim and check exposure: the brightest aux step
    s.hold(10 * 64, green, s, True, 30, 4, 255, "preview")
    sync(s, bright, 3, "sync-start")
    probe_steps(s, [
        (bright, "green 8 mA (preview level)", "g"),
        (lambda tag, ticks, **kw: s.aux(True, 30, (15, 0, 0), (255, 0, 0), tag, ticks=ticks, **kw),
         "red 30 mA (exp-low-red ruler top)", "r"),
        (lambda tag, ticks, **kw: s.aux(True, 10, (0, 0, 15), (0, 0, 255), tag, ticks=ticks, **kw),
         "blue 10 mA (exp-check-blue ruler top)", "b"),
    ], [
        (lambda tag, ticks, **kw: s.aux(True, 10, (1, 0, 0), (1, 0, 0), tag, ticks=ticks, **kw),
         "red dim ruler q=1 (10 mA, CUR 1)", "r"),
        (lambda tag, ticks, **kw: green(s, True, 5, 15, 1, tag, ticks=ticks, **kw),
         "green ruler q=1 (5 mA, CUR 15)", "g"),
        (lambda tag, ticks, **kw: s.aux(True, 10, (0, 0, 15), (0, 0, 1), tag, ticks=ticks, **kw),
         "blue ruler q=1 (10 mA, CUR 15)", "b"),
    ])

    s.block = "ruler-pwm"   # linear PWM is the ruler for the camera curve
    for q in [0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96,
              128, 160, 192, 224, 255]:
        green(s, True, 5, 15, q, "ruler", q=q)
    s.dark(GAP)

    s.block = "ruler-cur"   # the CUR register as a second, analog ruler
    for c in range(1, 16):
        green(s, True, 5, c, 255, "ruler-cur", c=c)
    s.dark(GAP)

    s.block = "exp-curve"   # the exponential PWM curve, with linear anchors for drift
    for p in range(256):
        if p % 32 == 0:
            green(s, True, 5, 15, 255, "anchor")
        green(s, False, 5, 15, p, "exp", p=p)
    green(s, True, 5, 15, 255, "anchor")
    s.dark(GAP)

    # the low end of the exponential curve (loneoceans' standby rows use p = 2, 6,
    # 24, 75, 150), with 6x more light: red at 30 mA, CUR 15 (the stock maximum for
    # red), measured on the camera's red channel with its own linear ruler
    s.block = "exp-low-red"
    red = lambda linear, pwm, tag, **kw: s.aux(linear, 30, (15, 0, 0), (pwm, 0, 0), tag, **kw)
    for q in [0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96,
              128, 160, 192, 224, 255]:
        red(True, q, "ruler", q=q)
    # a second, dim ruler (10 mA, CUR 1 instead of 30 mA, CUR 15): the linear rulers
    # only reach down to q = 1 (1/255 of full), the exponential curve goes far below
    # that; this one extends the reference ~45x lower (its scale is fitted from the
    # overlap)
    for q in [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96,
              128, 160, 192, 224, 255]:
        s.aux(True, 10, (1, 0, 0), (q, 0, 0), "ruler", q=q)
    for p in range(0, 101):
        if p % 32 == 0:
            red(True, 255, "anchor")
        # the dimmest steps get twice the time (more frames to average)
        red(False, p, "exp", p=p, ticks=2 * STEP if p <= 40 else STEP)
    red(True, 255, "anchor")
    s.dark(GAP)

    # blue check: is the exponential curve the same on the blue LED? (the stock
    # standby rows use all three colors). Blue at 10 mA, CUR 15: the stock maximum.
    s.block = "exp-check-blue"
    blue = lambda linear, pwm, tag, **kw: s.aux(linear, 10, (0, 0, 15), (0, 0, pwm), tag, **kw)
    for q in [0, 1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 255]:
        blue(True, q, "ruler", q=q)
    for p in [24, 48, 64, 80, 96, 112, 128, 160, 192, 224, 255]:
        blue(False, p, "exp", p=p)
    blue(True, 255, "anchor")
    s.dark(GAP)

    # current range ratios: reference A = range k at PWM 255,
    # candidates B = range k+1 around the nominal PWM, alternating;
    # green CUR 4 keeps the current within the stock maximum (the ratio of the
    # ranges does not depend on CUR)
    for lo, hi, q_from, q_to in [(5, 10, 115, 140), (10, 15, 155, 185),
                                 (15, 30, 115, 140), (5, 30, 36, 50)]:
        s.block = f"range-{lo}-{hi}"
        for q in range(q_from, q_to + 1):
            green(s, True, lo, 4, 255, "ref", ref=f"{lo}mA")
            green(s, True, hi, 4, q, "cand", q=q)
        green(s, True, lo, 4, 255, "ref", ref=f"{lo}mA")
        s.dark(GAP)

    sync(s, bright, 2, "sync-end")
    return s


# ---- main LED sequence ----

def read_ramp(anduril):
    """main LED ramp of the fork's Lume10 build: level -> (path, vref, dac)"""
    text = (pathlib.Path(anduril) / "hw/fireflies/lume10/anduril.h").read_text()
    lines = text.splitlines()
    def table(name):
        # the #define line and its backslash continuation lines
        i = next(n for n, l in enumerate(lines) if re.match(r"#define\s+%s\b" % name, l))
        body = []
        while lines[i].rstrip().endswith("\\"):
            i += 1
            body.append(re.sub(r"//.*", "", lines[i]).replace("\\", " "))
        return [v.strip() for v in " ".join(body).split(",") if v.strip()]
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


def build_main(anduril):
    s = Seq("main")
    bright = lambda tag, ticks, **kw: s.main(3, V10, 20, tag, ticks=ticks, **kw)

    s.block = "preview"   # the brightest main step: ramp level 51
    s.hold(10 * 64, s.main, 3, V10, 20, "preview")
    sync(s, bright, 3, "sync-start")
    ramp = read_ramp(anduril)
    lvl = lambda lv: (lambda tag, ticks, **kw: s.main(*ramp[lv], tag, ticks=ticks, level=lv, **kw))
    probe_steps(s, [(lvl(53), "ramp level 53 (brightest)", "max")],
                [(lvl(6), "ramp level 6 (dimmest in this run)", "max")])

    # path 2 -> 3: fixed reference on path 3 (low DAC values, like ramp level 51),
    # candidates on path 2 at 2.5 V around the expected match (gain ratio 105..150)
    for d in [12, 14, 16, 18]:
        s.block = f"path23-d{d}"
        lo = round(d * 1.024 / 2.5 * 105)
        hi = min(1023, round(d * 1.024 / 2.5 * 150))
        for a in range(lo - lo % 8, hi + 1, 8):
            s.main(3, V10, d, "ref", ref=f"p3-d{d}")
            s.main(2, V25, a, "cand", a=a)
        s.main(3, V10, d, "ref", ref=f"p3-d{d}")
        s.dark(GAP)

    # (path 1 -> 2 and ramp levels 1-5 are in the mainlow sequence: too dim here)

    # Vref check: 2.5 V / 1.024 V on path 2 (expected match at DAC 976.6)
    s.block = "vref"
    for a in range(940, 1024, 2):
        s.main(2, V25, 400, "ref", ref="p2-v25-400")
        s.main(2, V10, a, "cand", a=a)
    s.main(2, V25, 400, "ref", ref="p2-v25-400")
    s.dark(GAP)

    # the fork's ramp from level 6 (path 2) up to the limit
    s.block = "ramp"
    for level, (path, vref, dac) in read_ramp(anduril).items():
        if path == 3 and dac > MAX_PATH3_DAC or path == 3 and vref != V10:
            break
        if level >= 6:
            s.main(path, vref, dac, "level", level=level)
    s.dark(GAP)

    sync(s, bright, 2, "sync-end")
    return s


SETTLE_STEP = 32   # steps right after a switch to a higher power path (the analysis skips 190 ms)


def path12_blocks(s):
    # path 1 -> 2: fixed reference on path 2, candidates on path 1 at 2.5 V.
    # Ratio range 70..220 (the second session measured about 107 at DAC 4, about 136 at DAC 7;
    # the first guess, 180..330, missed the crossing).
    for d in [4, 5, 6, 7]:
        s.block = f"path12-d{d}"
        lo = round(d * 1.024 / 2.5 * 70)
        hi = min(1023, round(d * 1.024 / 2.5 * 220))
        for a in range(lo - lo % 8, hi + 1, 8):
            s.main(2, V10, d, "ref", ticks=SETTLE_STEP, ref=f"p2-d{d}")
            s.main(1, V25, a, "cand", a=a)
        s.main(2, V10, d, "ref", ticks=SETTLE_STEP, ref=f"p2-d{d}")
        s.dark(GAP)


LOW_TOP_LEVEL = 12    # brightest step of the mainlow sequence (preview, sync)


def build_mainlow(anduril):
    # the dim end of the main LED, filmed through a paper diffuser on the light head:
    # power path 1 -> 2 and ramp levels 1-12; preview at level 12 so the app exposes
    # for this range
    s = Seq("mainlow")
    ramp = read_ramp(anduril)
    top = ramp[LOW_TOP_LEVEL]
    bright = lambda tag, ticks, **kw: s.main(*top, tag, ticks=ticks, **kw)

    s.block = "preview"
    s.hold(10 * 64, s.main, *top, "preview")
    sync(s, bright, 3, "sync-start")
    probe_steps(s, [(bright, f"ramp level {LOW_TOP_LEVEL} (brightest)", "max")], [
        (lambda tag, ticks, **kw: s.main(*ramp[1], tag, ticks=ticks, level=1, **kw), "ramp level 1 (dimmest)", "max"),
        (lambda tag, ticks, **kw: s.main(2, V10, 4, tag, ticks=ticks, **kw), "path 2 DAC 4 (path12 reference)", "max"),
    ])
    path12_blocks(s)
    s.block = "ramp"
    for level in range(1, LOW_TOP_LEVEL + 1):
        # levels 1-5 are barely above dark: 4x the time; level 6 is the first on path 2
        # (settling after the path switch)
        s.main(*ramp[level], "level", level=level,
               ticks=4 * STEP if level <= 5 else 2 * STEP if level == 6 else STEP)
    s.dark(GAP)
    sync(s, bright, 2, "sync-end")
    return s


# ---- probe: the start of every run, right after the start sync ----
# the run's brightest steps ("probe-bright": must not saturate at 1x exposure) and
# its dimmest steps that must be measured ("probe-dim": at least need_counts_8x
# camera counts above dark at 8x exposure; the app switches to 8x for them and
# back), each ~4 s with 2 s dark in between. The app checks the setup here and
# tells the user to stop the run if it is not good enough.

PROBE_STEP = 250
PROBE_GAP = 128
NEED_8X = 4.0     # counts above dark the dimmest steps need in the 8x pass


def probe_steps(s, bright, dim):
    for fn, label, chan in bright:
        s.block = "probe"
        fn("probe-bright", PROBE_STEP, probe_label=label, camera_channel=chan)
        s.dark(PROBE_GAP)
    for fn, label, chan in dim:
        s.block = "probe"
        fn("probe-dim", PROBE_STEP, probe_label=label, camera_channel=chan, need_counts_8x=NEED_8X)
        s.dark(PROBE_GAP)


# ---- output ----

def total_ticks(seq):
    return sum(st["ticks"] for st in seq.steps)


def c_table(seq):
    rows = [f"    {st['kind']}, {st['ticks']}, " + ", ".join(str(p) for p in st["params"]) + ","
            for st in seq.steps]
    rows.append("    0, 0, 0, 0, 0, 0, 0, 0,  // end")
    return (f"// {seq.name}: {len(seq.steps)} steps, {total_ticks(seq)} ticks\n"
            f"const uint8_t cal_seq_{seq.name}[] PROGMEM = {{\n" + "\n".join(rows) + "\n};\n")


def timeline(seq):
    t = 0
    out = []
    for i, st in enumerate(seq.steps):
        d = {k: v for k, v in st.items() if k != "params"}
        d.update(index=i, start_tick=t)
        out.append(d)
        t += st["ticks"]
    return {"format": "anduril-cal-sequence", "version": 1, "name": seq.name,
            "tick_hz_nominal": TICK_HZ_NOMINAL, "start_wait_ticks": START_WAIT,
            "total_ticks": t, "steps": out}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--anduril", required=True, help="Anduril source tree (for the ramp tables)")
    ap.add_argument("--header", help="write the firmware header here")
    ap.add_argument("--timelines", help="write <name>.json timelines into this folder")
    args = ap.parse_args()

    # order = firmware sequence index (CAL_SEQ_*) = clicks - 1
    seqs = [build_aux(), build_main(args.anduril), build_mainlow(args.anduril)]
    for s in seqs:
        n = total_ticks(s) + START_WAIT
        if n > MAX_TICKS * 0.9:
            sys.exit(f"{s.name}: {n} ticks is too close to the firmware timeout {MAX_TICKS}")
        print(f"{s.name}: {len(s.steps)} steps, {n} ticks "
              f"(~{n / TICK_HZ_NOMINAL:.0f} s), {8 * (len(s.steps) + 1)} bytes")

    if args.header:
        h = ["// generated by tools/sequences.py, do not edit",
             "#pragma once", ""] + [c_table(s) for s in seqs]
        pathlib.Path(args.header).write_text("\n".join(h))
    if args.timelines:
        out = pathlib.Path(args.timelines)
        out.mkdir(parents=True, exist_ok=True)
        for s in seqs:
            (out / f"{s.name}.json").write_text(json.dumps(timeline(s), indent=1))


if __name__ == "__main__":
    main()
