#!/usr/bin/env python3
"""
The fork's aux white table (AW2016_WHITE_TABLE) and per-colour range units (AW2016_RANGE_UNITS_*)
from a measurement of the white run (3C).

White table: each LED alone at the fork's colour balance (section white-table, the singles: 30 mA
range, the fork's CUR, PWM 255) gives its XYZ; mixes add (checked by the white run: measured vs
predicted rows agree within Δu'v' 0.0003). For each target colour temperature the mix of red, green
and blue that lies on the Planckian locus (Duv 0); where that needs a negative amount of one LED
(warm end: blue), the closest mix of the other two. Each row is scaled so its strongest LED is at
AW2016_UNITS_MAX (the brightest mix at that colour).

Range units: each LED's light in the 5 / 10 / 15 mA range relative to the 30 mA range, at the fork's
CUR and PWM 255 (section white-current), in the LED's own camera channel, times AW2016_UNITS_MAX.

The chromaticities come from the phone camera's colour matrices (not colorimetric for narrowband
LEDs: absolute x, y can be off by several 0.01). The table is exact in the camera's colour space;
how close that is to the eye is the camera's error.

Usage (from the repo root):
    uv run --project analysis python tools/white_table.py results/white_2026-12-07
    ... --cct 1800,2000,...   (default: the fork's current list)
"""

import argparse
import json
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "analysis"))
from anducal.balance import XYZ_to_xy, cct_duv, planck_xy, uv1960, uv1976, xy_to_XYZ  # noqa: E402

UNITS_MAX = 1530
CCTS = (1800, 2000, 2200, 2500, 2700, 3000, 3500, 4000, 5000, 6500)
LEDS = ("red", "green", "blue")


def duv1976(a, b):
    ua, va = uv1976(*a)
    ub, vb = uv1976(*b)
    return float(np.hypot(ua - ub, va - vb))


def mix_for(P, target):
    """weights (max 1) of the three LEDs (columns of P: XYZ at full) for the chromaticity target"""
    tX = xy_to_XYZ(*target)
    w = np.linalg.solve(P, tX)
    if np.all(w >= -1e-12):
        return np.clip(w, 0, None) / w.max()
    # one LED would be negative: the best mix of the other two, closest in CIE 1960 uv (the space
    # of CCT / Duv, so the row keeps its colour temperature and only misses the locus)
    best = None
    for drop in range(3):
        keep = [k for k in range(3) if k != drop]
        for f in np.linspace(0, 1, 4001):
            for order in ((keep[0], keep[1]), (keep[1], keep[0])):
                w3 = np.zeros(3)
                w3[order[0]], w3[order[1]] = 1.0, f
                u1, v1 = uv1960(*XYZ_to_xy(P @ w3))
                u0, v0 = uv1960(*target)
                d = float(np.hypot(u1 - u0, v1 - v0))
                if best is None or d < best[0]:
                    best = (d, w3)
    return best[1]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", help="results folder of a white run (white-table.json, white-current.json)")
    ap.add_argument("--cct", help="target colour temperatures, comma separated (default: %s)"
                    % ",".join(map(str, CCTS)))
    a = ap.parse_args(argv)
    res = pathlib.Path(a.results)
    cct = tuple(int(c) for c in a.cct.split(",")) if a.cct else CCTS

    table = json.loads((res / "white-table.json").read_text())["table"]
    singles = table["singles"]
    P = np.column_stack([xy_to_XYZ(singles[k]["colour"]["x"], singles[k]["colour"]["y"],
                                   singles[k]["colour"]["Y"]) for k in LEDS])
    Yfull = float(np.sum(P[1]))
    print(f"LEDs alone at the fork's balance (CUR {'/'.join(str(singles[k]['cur']) for k in LEDS)}, "
          f"30 mA range, PWM 255), from {res / 'white-table.json'}:")
    for k, c in zip(LEDS, P.T):
        x, y = XYZ_to_xy(c)
        print(f"  {k:<5} x, y = {x:.4f}, {y:.4f}  Y = {c[1] / Yfull:.3f} of all three")
    wx = XYZ_to_xy(P @ np.ones(3))
    T, d = cct_duv(*wx)
    print(f"  all three at full: {T:.0f} K, Duv {d:+.4f}\n")

    rows = []
    print("target  | units r, g, b      | CCT      Duv      Δu'v' | Y (all three at full = 1)")
    for t in cct:
        w = mix_for(P, planck_xy(t))
        u = [int(round(v * UNITS_MAX)) for v in w]
        X = P @ (np.array(u) / UNITS_MAX)
        xy = XYZ_to_xy(X)
        T, d = cct_duv(*xy)
        rows.append(u)
        print(f"{t:>5} K | {u[0]:>4}, {u[1]:>4}, {u[2]:>4} | {T:6.0f} K {d:+.4f}  {duv1976(xy, planck_xy(t)):.4f} | "
              f"{X[1] / Yfull:.3f}")

    print("\n//   CCT (K):  " + ", ".join(map(str, cct)))
    print("#define AW2016_WHITE_TABLE \\")
    print(", \\\n".join("    { %4d, %4d, %4d }" % tuple(r) for r in rows))

    cur_file = res / "white-current.json"
    if cur_file.is_file():
        ranges = json.loads(cur_file.read_text())["current"]["ranges"]
        print()
        for k in LEDS:
            got = {r["range_ma"]: r["measured"] for r in ranges[k]}
            units = [int(round(got[m] / got[30] * UNITS_MAX)) for m in (5, 10, 15)]
            print(f"#define AW2016_RANGE_UNITS_{k[0].upper()}  " + ", ".join(f"{v:>3}" for v in units)
                  + ", AW2016_UNITS_MAX")
    return 0


if __name__ == "__main__":
    sys.exit(main())
