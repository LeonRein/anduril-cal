"""Requirements A1-A6 and M1-M4 of docs/REQUIREMENTS.md for the native app's calibration runs.

The real runs/aux.json (sections aux-r, aux-g, aux-b: each LED on its own) and runs/main.json (main,
mainlow) are played through synth.make_run_folder (one raw recording per section: linear 12-bit sensor
with clipping, black level error and noise, a sensor gain that is not exactly ISO / 100, per-frame
exposure and ISO from the app's plan, switched in the gaps between exposure groups; aux and mainlow at
30 fps, main at 60 fps; dropped frames; clock error and drift) and analyzed through run.analyze_run (the
run.py path: one recording per section, identity camera response; the aux sections combined across
colors). The checks are the ones of test_requirements.py (the old 1x / 8x passes), with key values
between two measured PWM values counted as measured (the run measures every 2nd PWM value), plus per
color: A4 range ratios (each within 0.3 %, and the colors agreeing within 3 sigma: the ranges are
global in the chip) and A5 linearity of the CUR ruler.

  uv run pytest tests/test_requirements_native.py
  uv run python tests/test_requirements_native.py     (prints the table: worst sigma, margin)
"""

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import run  # noqa: E402
import synth  # noqa: E402
from anducal.runs import load_run_file  # noqa: E402
from conftest import run_file  # noqa: E402
from test_requirements import check_aux, check_main, single, summary  # noqa: E402

SEEDS = (11, 22, 33)


def per_color(comb):
    """A4 and A5 per color, and A4 agreement across colors"""
    tr = synth.range_ratios_true()
    out = []
    for k in ("5-10", "10-15", "15-30"):
        for led, e in comb["ranges"][k]["per_led"].items():
            out.append(single(f"A4 {k} ({led})", e, tr[k], 0.003))
        ag = comb["ranges"][k]["agreement"]
        out.append(dict(id=f"A4 {k} r=g=b", ok=bool(ag and ag["max_z"] <= 3), sigma=None, limit=None,
                        z=ag["max_z"] if ag else None, detail=f"max |z| {ag['max_z']:.2f}" if ag else "missing"))
    for led, v in comb["per_led"].items():
        cl = [c for c in v["cur_linearity"] if c["valid"]]
        dev = max(abs(c["value"] - 1) for c in cl) if cl else None
        s = max(c["sigma"] for c in cl) if cl else None
        out.append(dict(id=f"A5 CUR ruler ({led})", ok=bool(cl and dev <= 0.01 and s <= 0.005 and len(cl) == 15),
                        sigma=s, limit=0.005, z=None,
                        detail=f"max deviation {100 * dev:.2f} %, {len(cl)}/15 CUR values" if cl else "missing"))
    return out


def evaluate(seeds, tmp):
    aux_run = load_run_file(run_file("aux"))
    main_run = load_run_file(run_file("main"))
    # PWM values p >= 24 the exp blocks measure (every 2nd value)
    n_p = len({st["p"] for sec in aux_run["sections"] for st in sec["timeline"]["steps"]
               if st["tag"] == "exp" and st["p"] >= 24})
    res = {}
    for seed in seeds:
        fa = synth.make_run_folder(aux_run, pathlib.Path(tmp) / f"aux-{seed}", seed=seed)
        fm = synth.make_run_folder(main_run, pathlib.Path(tmp) / f"main-{seed}", seed=seed + 1)
        oa, om = run.analyze_run(fa), run.analyze_run(fm)
        assert set(oa["calibration"]) == {"aux-r", "aux-g", "aux-b"}, oa["skipped"]
        c = om["calibration"]
        assert set(c) == {"main", "mainlow"}, om["skipped"]
        comb = oa["aux_combined"]
        rows = (check_aux(comb, allow_interpolated=True, a3_required=n_p) + per_color(comb)
                + check_main(c["main"][2], c["main"][0], c["mainlow"][2], c["mainlow"][0]))
        for r in rows:
            res.setdefault(r["id"], []).append(dict(r, seed=seed))
    return res


@pytest.mark.requirements
def test_requirements_native(tmp_path):
    rows = summary(evaluate(SEEDS, tmp_path))
    bad = [r for r in rows if not r["ok"]]
    assert not bad, "\n".join(f"{r['id']}: {r['failed']}" for r in bad)


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        print(f"{'requirement':26} {'pass':5} {'worst sigma':>12} {'limit':>8} {'margin':>8}")
        for r in summary(evaluate(SEEDS, tmp)):
            pct = "" if r["id"].startswith("M1 offset") else "%"
            k = 1 if pct == "" else 100
            ws = f"{k * r['worst_sigma']:.3g}{pct}" if r["worst_sigma"] is not None else "-"
            lim = f"{k * r['limit']:.3g}{pct}" if r["limit"] else "-"
            mg = f"x{r['margin']:.1f}" if r["margin"] else "-"
            print(f"{r['id']:26} {'ok' if r['ok'] else 'FAIL':5} {ws:>12} {lim:>8} {mg:>8}  " + "; ".join(r["failed"][:3]))
