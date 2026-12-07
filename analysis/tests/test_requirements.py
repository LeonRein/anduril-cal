"""Requirements A1-A6 and M1-M4 of docs/REQUIREMENTS.md, on the real sequences.

The real sequences/aux.json, main.json and mainlow.json are played through synth.py (camera and app
model calibrated on the real first session, see synth.CAMERA, synth.SCENARIOS and synth.TRUTH) as
the app's 1x and 8x passes (with the probe section's exposure switch), written to files and analyzed
through run.analyze_files (the run.py path, merged 1x + 8x), for several seeds and for each light
scenario: aux on a card and through a diffuser; main on the wall together with mainlow through the
diffuser (M2 and M4 levels 1-6 from mainlow, M1, M3 and M4 levels 6-53 from main; M4 levels 6-12
from both, which must agree, and the combined ramp 1-53). Each requirement is checked exactly as written: measured (not extrapolated) where required,
the reported sigma within the limit, and the true synthetic value within 3 sigma. For quantities with
many points (A3: the whole curve, M4: 52 ramp steps) the truth check is statistical, because
neighbouring points share errors: rms(z) <= 1.5, at most 5 % of the points beyond 3 sigma, none
beyond 5 sigma.

  uv run pytest tests/test_requirements.py          (part of the suite, ~1 min)
  uv run python tests/test_requirements.py          (prints the table: worst sigma, margin)
"""

import json
import pathlib
import sys

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import run  # noqa: E402
import synth  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
from anducal.merge import combine_ramps  # noqa: E402

SEEDS = (101, 202, 303, 404, 505)
AUX_SCENARIOS = ("card", "diffuser")
MAIN_SCENARIOS = (("wall", "diffuser-main"),)     # (main, mainlow)


def analyze(name, scenario, seed, tmp, seq_path=None):
    """1x and 8x pass of one run (clock offset, drift and start differ per pass), merged"""
    seq_path = seq_path or ROOT / f"sequences/{name}.json"
    seq = json.loads(pathlib.Path(seq_path).read_text())
    rng = np.random.default_rng(seed)
    files = []
    for k, exposure in enumerate(("1x", "8x")):
        rec = synth.make_recording(seq, exposure=exposure, scenario=scenario, seed=seed * 10 + k,
                                   tick_hz=64 * (1 + rng.uniform(-0.05, 0.05)),
                                   rate_drift=rng.uniform(-0.005, 0.005), lead_s=rng.uniform(1, 8),
                                   t_origin_ms=rng.uniform(0, 1e6))
        f = pathlib.Path(tmp) / f"{name}-{scenario}-{seed}-{exposure}.json"
        f.write_text(json.dumps(rec))
        files.append(str(f))
    return run.analyze_files(files, seq_path)


def _rel(e):
    return e["sigma"] / abs(e["value"])


def single(rid, est, true, limit, rel=True, measured=True):
    """one value: valid (and measured), sigma <= limit, |value - true| <= 3 sigma"""
    if est is None or not est.get("valid", est.get("value") is not None) or est.get("value") is None:
        return dict(id=rid, ok=False, sigma=None, limit=limit, detail="no valid value")
    s = _rel(est) if rel else est["sigma"]
    z = abs(est["value"] - true) / est["sigma"] if est["sigma"] > 0 else np.inf
    ok = measured and s <= limit and z <= 3
    return dict(id=rid, ok=bool(ok), sigma=float(s), limit=limit, z=float(z),
                detail="" if measured else "not measured")


def many(rid, ests, trues, limit, rel=True, required=None):
    """many values: all valid, sigma <= limit each. Truth: neighbouring points share errors
    (normalization, response curve), so a few points beyond 3 sigma come in clusters even with
    honest sigmas; required: rms(z) <= 1.5, <= 5 % of the points beyond 3 sigma, none beyond 5."""
    vals = [(e, t) for e, t in zip(ests, trues) if e is not None and e.get("value") is not None and e["valid"]]
    missing = (required - len(vals)) if required else 0
    if not vals:
        return dict(id=rid, ok=False, sigma=None, limit=limit, detail="no valid value")
    s = np.array([_rel(e) if rel else e["sigma"] for e, _ in vals])
    z = np.array([abs(e["value"] - t) / e["sigma"] for e, t in vals])
    rms = float(np.sqrt(np.mean(z ** 2)))
    ok = missing <= 0 and s.max() <= limit and (z > 3).mean() <= 0.05 and z.max() <= 5 and rms <= 1.5
    return dict(id=rid, ok=bool(ok), sigma=float(s.max()), limit=limit, z=float(z.max()),
                detail=(f"{missing} missing; " if missing > 0 else "")
                + f"max sigma {100 * s.max():.2f} %, {(z > 3).sum()}/{len(z)} beyond 3 sigma, rms z {rms:.2f}")


def check_aux(m, allow_interpolated=False, a3_required=232):
    """allow_interpolated: key values between two measured neighbours count as measured (native runs
    measure every 2nd PWM value); a3_required: the number of PWM values p >= 24 the sequence has"""
    ec = m["exp_curve"]
    kv = {r["p"]: dict(r, value=r["f"], valid=r["f"] is not None) for r in ec["key_values"]}
    out = []
    for rid, ps, lim in (("A1", (24, 75, 127, 150), 0.03), ("A2", (2, 6), 0.10)):
        for p in ps:
            st = kv[p]["status"]
            r = single(f"{rid} p={p}", kv[p], float(synth.exp_curve_true(p)), lim,
                       measured=st == "measured" or (allow_interpolated and st.startswith("interpolated")))
            out.append(r)
    pts = [dict(q, value=q["f"]) for q in ec["points"] if q["p"] >= 24]
    out.append(many("A3 p>=24", pts, [float(synth.exp_curve_true(q["p"])) for q in pts], 0.02,
                    required=a3_required))
    tr = synth.range_ratios_true()
    for k in ("5-10", "10-15", "15-30"):
        out.append(single(f"A4 {k}", m["ranges"][k]["ratio"], tr[k], 0.003))
    r = [m["ranges"][k]["ratio"] for k in ("5-10", "10-15", "15-30", "5-30")]
    if all(x["valid"] for x in r):
        prod = r[0]["value"] * r[1]["value"] * r[2]["value"]
        sp = prod * np.sqrt(sum(_rel(x) ** 2 for x in r[:3]))
        z = abs(r[3]["value"] - prod) / np.hypot(r[3]["sigma"], sp)
        # docs/REQUIREMENTS.md: "5->30 consistent with the product within 3 sigma"
        out.append(dict(id="A4 5-30 = product", ok=bool(z <= 3), sigma=float(_rel(r[3])), limit=None,
                        z=float(z), detail=f"{z:.2f} sigma from the product (limit 3)"))
    else:
        out.append(dict(id="A4 5-30 = product", ok=False, sigma=None, limit=None, detail="missing"))
    # A5: |deviation| <= 1 % for every CUR value, and measured well enough to tell (sigma <= 0.5 %)
    cl = [c for c in m["cur_linearity"] if c["valid"]]
    if cl:
        dev = max(abs(c["value"] - 1) for c in cl)
        s = max(_rel(c) for c in cl)
        out.append(dict(id="A5 PWM vs CUR ruler", ok=bool(dev <= 0.01 and s <= 0.005 and len(cl) == 15),
                        sigma=float(s), limit=0.005, z=None,
                        detail=f"max deviation {100 * dev:.2f} % (limit 1 %), {len(cl)}/15 CUR values"))
    else:
        out.append(dict(id="A5 PWM vs CUR ruler", ok=False, sigma=None, limit=0.005, detail="missing"))
    lcs = {c["leds"]: c for c in ec.get("led_checks") or []}
    for leds in ("r/g", "b/g"):
        lc = lcs.get(leds)
        if lc:
            dev = abs(lc["mean_ratio"] - 1)
            out.append(dict(id=f"A6 {leds}", ok=bool(dev <= 0.02 and dev <= 3 * lc["sigma"]),
                            sigma=float(lc["sigma"]), limit=0.02, z=float(dev / lc["sigma"]),
                            detail=f"ratio {lc['mean_ratio']:.4f} ± {lc['sigma']:.4f} over p "
                                   f"{lc['p_range'][0]}-{lc['p_range'][1]} ({lc['n']} points)"))
        else:
            out.append(dict(id=f"A6 {leds}", ok=False, sigma=None, limit=0.02, detail="no overlap"))
    return out


def _ramp_ratios(m, steps, levels, key="ratio_to_previous"):
    rows = {r["level"]: r for r in m["ramp"]}
    ests = [rows[lv].get(key) if lv in rows else None for lv in levels]
    trues = [synth.step_light(steps[lv])[1] / synth.step_light(steps[lv - 1])[1] for lv in levels]
    return ests, trues


def check_main(m, seq, ml, seq_low):
    """m, seq: main (wall); ml, seq_low: mainlow (diffuser)"""
    t = synth.main_true()
    out = []
    f23, f12 = m["path23"]["fit"], ml["path12"]["fit"]
    out.append(single("M1 gain", f23["gain"] if f23 else None, t["path23_gain"], 0.003))
    out.append(single("M1 offset", f23["offset"] if f23 else None, t["path23_offset"], 0.2, rel=False))
    out.append(single("M2 gain (mainlow)", f12["gain"] if f12 else None, t["path12_gain"], 0.02))
    out.append(single("M3 vref", m["vref"]["ratio"], synth.TRUTH["vref_ratio"], 0.003))
    steps = {s["level"]: s for s in seq_low["steps"] if s["tag"] == "level"}
    steps.update({s["level"]: s for s in seq["steps"] if s["tag"] == "level"})
    out.append(many("M4 1-6 (mainlow)", *_ramp_ratios(ml, steps, range(2, 7)), 0.01, required=5))
    out.append(many("M4 6-12 (mainlow)", *_ramp_ratios(ml, steps, range(7, 13)), 0.01, required=6))
    out.append(many("M4 6-12 (main)", *_ramp_ratios(m, steps, range(7, 13)), 0.01, required=6))
    out.append(many("M4 12-53 (main)", *_ramp_ratios(m, steps, range(13, 54)), 0.01, required=41))
    # the steps across the path switches, from the comparison fits (used where the direct steps are
    # invalid, e.g. saturated levels 51-53)
    e, tr = _ramp_ratios(m, steps, [51], "ratio_from_fit")
    out.append(single("M4 50-51 (path23 fit)", e[0], tr[0], 0.01))
    e, tr = _ramp_ratios(ml, steps, [6], "ratio_from_fit")
    out.append(single("M4 5-6 (path12 fit)", e[0], tr[0], 0.01))
    comb = combine_ramps({"mainlow": ml, "main": m})
    z = [abs(r["agreement"]["z"]) for r in comb["ramp"] if r.get("agreement")]
    out.append(dict(id="M4 6-12 main = mainlow", ok=bool(len(z) == 6 and max(z) <= 3), sigma=None, limit=None,
                    z=float(max(z)) if z else None,
                    detail=f"{len(z)} ratios in both, max |z| {max(z):.2f} (limit 3)" if z else "no overlap"))
    out.append(many("M4 1-53 combined", *_ramp_ratios(dict(ramp=comb["ramp"]), steps, range(2, 54), "ratio"),
                    0.01, required=52))
    return out


def evaluate(name, scenario, seeds, tmp, seq_path=None):
    """{requirement id: [result per seed]}. name "aux", or "main" with scenario (main, mainlow)"""
    res = {}
    for seed in seeds:
        if name == "aux":
            _, _, m = analyze(name, scenario, seed, tmp, seq_path)
            rows = check_aux(m)
        else:
            seq, _, m = analyze("main", scenario[0], seed, tmp)
            seq_low, _, ml = analyze("mainlow", scenario[1], seed, tmp)
            rows = check_main(m, seq, ml, seq_low)
        for r in rows:
            res.setdefault(r["id"], []).append(dict(r, seed=seed))
    return res


def summary(res):
    rows = []
    for rid, rs in res.items():
        sig = [r["sigma"] for r in rs if r["sigma"] is not None]
        worst = max(sig) if len(sig) == len(rs) else None
        lim = rs[0]["limit"]
        rows.append(dict(id=rid, ok=all(r["ok"] for r in rs), worst_sigma=worst, limit=lim,
                         margin=(lim / worst if worst and lim else None),
                         failed=[f"seed {r['seed']}: {r['detail']}" for r in rs if not r["ok"]]))
    return rows


@pytest.mark.requirements
@pytest.mark.parametrize("name,scenario", [("aux", s) for s in AUX_SCENARIOS] +
                         [("main", s) for s in MAIN_SCENARIOS])
def test_requirements(name, scenario, tmp_path):
    rows = summary(evaluate(name, scenario, SEEDS, tmp_path))
    bad = [r for r in rows if not r["ok"]]
    assert not bad, "\n".join(f"{r['id']}: {r['failed']}" for r in bad)


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for name, scs in (("aux", AUX_SCENARIOS), ("main", MAIN_SCENARIOS)):
            for sc in scs:
                if name == "aux":
                    print(f"\naux / {sc}: {synth.SCENARIOS[sc]['description']}")
                else:
                    print(f"\nmain / {sc[0]}: {synth.SCENARIOS[sc[0]]['description']}\n"
                          f"mainlow / {sc[1]}: {synth.SCENARIOS[sc[1]]['description']}")
                print(f"{'requirement':26} {'pass':5} {'worst sigma':>12} {'limit':>8} {'margin':>8}")
                for r in summary(evaluate(name, sc, SEEDS, tmp)):
                    pct = "" if r["id"].startswith("M1 offset") else "%"
                    k = 1 if pct == "" else 100
                    ws = f"{k * r['worst_sigma']:.3g}{pct}" if r["worst_sigma"] is not None else "-"
                    lim = f"{k * r['limit']:.3g}{pct}" if r["limit"] else "-"
                    mg = f"x{r['margin']:.1f}" if r["margin"] else "-"
                    print(f"{r['id']:26} {'ok' if r['ok'] else 'FAIL':5} {ws:>12} {lim:>8} {mg:>8}  "
                          + "; ".join(r["failed"][:3]))
