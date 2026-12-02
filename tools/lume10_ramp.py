#!/usr/bin/env python3
"""Recompute the Lume10 main LED ramp (levels 1-50, power paths 1 and 2) from measured power path
gains, so the steps across the path switches (5 -> 6, 50 -> 51) follow the ramp's own curve.

Model, in units of "path 1 at 1.024 V, one DAC count" (v = Vref factor: 1 at 1.024 V, the
measured Vref ratio at 2.5 V; d = DAC value):
    path 1:  L = v d
    path 2:  L = G12 (v d - o12)
    path 3:  L = G12 G23 (v d - o23)
G12, o12 / G23, o23 come from the comparison fits of the analysis (results/mainlow.json path12,
results/main.json path23: "reference path at 1.024 V, DAC d = candidate path at 2.5 V, DAC
G (d - d0) / nominal Vref"; here G' = G * Vref ratio / nominal Vref, so v d is in the lower
path's 1.024 V counts).  The offsets are the regulator's offset voltage in 1.024 V DAC counts.

Target: path 3 (levels 51-149) is the anchor and stays as it is.  Every step inside a gear
keeps the ratio the table was designed with (proportional DAC ratio); a step across a power path
switch gets the ratio of the neighbouring step on path 2.  Levels 1-50 keep their gear (path and
Vref); only their DAC values change.

Usage:
  lume10_ramp.py --anduril ~/checkout/anduril --main results/main.json --mainlow results/mainlow.json
  lume10_ramp.py ... --write          # patch hw/fireflies/lume10/anduril.h in that tree
  lume10_ramp.py ... --g12 178 --o12 1.6   # override / supply values (e.g. estimates)
Without a path 1 -> 2 result (and no --g12), path 1 (levels 1-5) stays as it is.
"""
import argparse
import json
import math
import pathlib
import re
import sys

NOMINAL_VREF = 2.5 / 1.024
TABLE = "hw/fireflies/lume10/anduril.h"


def parse_table(text):
    def block(name):
        m = re.search(rf"#define {name} \\\n((?:.*\\\n)*.*\n)", text)
        if not m:
            sys.exit(f"{name} not found")
        return m.group(1)
    dacs = [int(x) for x in re.findall(r"\d+", block("PWM1_LEVELS"))]
    vrefs = re.findall(r"V(?:10|25)", block("PWM2_LEVELS"))
    mins = {p: int(re.search(rf"#define LED_PATH{p}_PIN_LEVEL_MIN\s+(\d+)", text).group(1)) for p in (1, 2, 3)}
    assert len(dacs) == len(vrefs) == 150, (len(dacs), len(vrefs))
    levels = []
    for i, (d, v) in enumerate(zip(dacs, vrefs), start=1):
        path = 3 if i >= mins[3] else 2 if i >= mins[2] else 1
        levels.append(dict(level=i, path=path, v25=(v == "V25"), dac=d))
    return levels[:-1]    # level 150 is the DD FET


def fit_from(path, key):
    if not path:
        return None
    m = json.loads(pathlib.Path(path).read_text())["merged"]
    f = m.get(key, {}).get("fit")
    if not f or not f["gain"]["valid"] or not f["offset"]["valid"]:
        return None
    vr = m.get("vref", {}).get("ratio", {})
    return dict(G=f["gain"]["value"], d0=f["offset"]["value"], sG=f["gain"]["sigma"],
                sd0=f["offset"]["sigma"], vref=vr.get("value") if vr.get("valid") else None)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--anduril", required=True, help="Anduril source tree")
    ap.add_argument("--main", help="results/main.json (path23 fit, Vref ratio)")
    ap.add_argument("--mainlow", help="results/mainlow.json (path12 fit)")
    ap.add_argument("--g23", type=float), ap.add_argument("--o23", type=float)
    ap.add_argument("--g12", type=float), ap.add_argument("--o12", type=float)
    ap.add_argument("--vref", type=float, help="measured Vref ratio 2.5 V / 1.024 V")
    ap.add_argument("--write", action="store_true", help=f"patch {TABLE} in the tree")
    a = ap.parse_args()

    hpath = pathlib.Path(a.anduril).expanduser() / TABLE
    text = hpath.read_text()
    if "Lume10 ramp levels 1-50 recomputed" in text:
        sys.exit(f"{hpath} already has a recomputed ramp; start from a clean tree")
    levels = parse_table(text)

    f23, f12 = fit_from(a.main, "path23"), fit_from(a.mainlow, "path12")
    vr = a.vref or (f23 or {}).get("vref") or NOMINAL_VREF
    g23 = a.g23 if a.g23 is not None else (f23 or {}).get("G")
    o23 = a.o23 if a.o23 is not None else (f23 or {}).get("d0")
    g12 = a.g12 if a.g12 is not None else (f12 or {}).get("G")
    o12 = a.o12 if a.o12 is not None else (f12 or {}).get("d0")
    if g23 is None or o23 is None:
        sys.exit("need the path 2 -> 3 fit (--main results/main.json, or --g23/--o23)")
    G23 = g23 * vr / NOMINAL_VREF
    have12 = g12 is not None and o12 is not None
    G12 = g12 * vr / NOMINAL_VREF if have12 else None
    o12 = o12 if have12 else 0.0

    def vf(l):
        return vr if l["v25"] else 1.0

    # light per level, in path 2 units (path 1 only when G12 is known)
    def light(l, dac=None):
        d = l["dac"] if dac is None else dac
        if l["path"] == 3:
            return G23 * (vf(l) * d - o23)
        if l["path"] == 2:
            return vf(l) * d - o12
        return vf(l) * d / G12 if have12 else None

    def design_ratio(i):   # ratio level i / level i-1 the table was designed with (proportional)
        lo, hi = levels[i - 2], levels[i - 1]
        return (vf(hi) * hi["dac"]) / (vf(lo) * lo["dac"])

    def smooth_ratio(i):
        # across a path switch: the ratio of the neighbouring step on path 2 (49 -> 50 for the
        # switch to path 3, 6 -> 7 for the switch from path 1); the path 3 steps right after the
        # switch are coarse (DAC 20, 21, ...) and the moon levels are a separate curve
        return design_ratio(i - 1) if levels[i - 2]["path"] == 2 else design_ratio(i + 1)

    switch = {l["level"] for l in levels[1:] if l["path"] != levels[l["level"] - 2]["path"]}
    first3 = min(l["level"] for l in levels if l["path"] == 3)

    def ratio(i):
        return smooth_ratio(i) if i in switch else design_ratio(i)

    def solve(l, t):        # DAC for light t on this level's gear
        if l["path"] == 2:
            return round((t + o12) / vf(l))
        return round(t * G12 / vf(l))

    # path 2: target light from the anchor down (design ratios), each level rounded on its own
    # (no drift from rounding); path 1 then follows the *rounded* level 6, since path 1 has
    # fine DAC steps and the 5 -> 6 step should come out right
    new = {l["level"]: l["dac"] for l in levels if l["path"] == 3}
    t = light(levels[first3 - 1])
    first2 = min(l["level"] for l in levels if l["path"] == 2)
    for i in range(first3 - 1, 0, -1):
        l = levels[i - 1]
        t = t / ratio(i + 1)
        if l["path"] == 1:
            if not have12:
                new[i] = l["dac"]       # unknown path 1 -> 2 gain: leave path 1 as it is
                continue
            if i == first2 - 1:
                t = light(levels[first2 - 1], new[first2]) / ratio(first2)
            if solve(l, t) > 1023:      # path 1 can't reach: top it out, the rest follows
                t = light(l, 1023)
        new[i] = solve(l, t)
    bad = [i for i, d in new.items() if d is None or not (1 <= d <= 1023)]
    if bad:
        sys.exit(f"DAC out of range for levels {bad}: {[new[i] for i in bad]}")

    # report
    print(f"model: Vref ratio {vr:.5f}; path 2->3 G {g23:.3f} (G' {G23:.3f}), offset {o23:.3f}; "
          + (f"path 1->2 G {g12:.3f} (G' {G12:.3f}), offset {o12:.3f}" if have12
             else "path 1->2 unknown (path 1 unchanged)"))
    print(f"{'level':>5} {'gear':>8} {'old':>5} {'new':>5}   ratio old  ratio new  design")
    for l in levels:
        i = l["level"]
        if i == 1 or (i > 55 and i not in switch and i not in (149,)):
            continue
        if not have12 and l["path"] == 1 and i not in (5,):
            continue
        lo = levels[i - 2]
        if not have12 and lo["path"] == 1:
            ro = rn = None
        else:
            ro = light(l) / light(lo)
            rn = light(l, new[i]) / light(lo, new[i - 1])
        dr = smooth_ratio(i) if i in switch else design_ratio(i)
        gear = f"p{l['path']} {'V25' if l['v25'] else 'V10'}"
        fmt = lambda x: f"{x:9.4f}" if x else "        –"
        print(f"{i:5d} {gear:>8} {l['dac']:5d} {new[i]:5d}  {fmt(ro)}  {fmt(rn)}  {dr:7.4f}"
              + ("  <- path switch" if i in switch else ""))

    if a.write:
        lines = text.split("\n")
        k = next(n for n, s in enumerate(lines) if s.startswith("#define PWM1_LEVELS"))
        count = 0
        for n in (k + 1, k + 2, k + 3):    # levels 1-5, 6-38, 39-50
            vals = [int(v) for v in re.findall(r"\d+", lines[n])]
            lines[n] = "        " + ",".join(f"{new[count + j + 1]:4d}" for j in range(len(vals))) + ", \\"
            count += len(vals)
        assert count == first3 - 1, count
        src = ", ".join(x for x in (a.main and f"{pathlib.Path(a.main).name}", a.mainlow and
                                    f"{pathlib.Path(a.mainlow).name}") if x)
        lines[k:k] = [
            "// Lume10 ramp levels 1-50 recomputed from measured power path gains",
            f"// (anduril-cal, tools/lume10_ramp.py; {src or 'values given on the command line'}):",
            f"//   Vref ratio {vr:.5f}, path 2->3 gain {g23:.3f} offset {o23:.3f} DAC counts"
            + (f", path 1->2 gain {g12:.3f} offset {o12:.3f}" if have12 else ", path 1 unchanged"),
            "// so the steps across the power path switches follow the ramp's curve.  Path 3",
            "// (levels 51-149) is unchanged.",
        ]
        hpath.write_text("\n".join(lines))
        print(f"wrote {hpath}")


if __name__ == "__main__":
    main()
