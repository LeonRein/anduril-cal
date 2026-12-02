"""Aux sequence: exp PWM curve, loneoceans' rows and current range ratios within 1 %."""

import numpy as np
import pytest

import synth

TOL = 0.01


def exp_errors(points):
    p = np.array([q["p"] for q in points if q["valid"]])
    f = np.array([q["f"] for q in points if q["valid"]])
    s = np.array([q["sigma"] for q in points if q["valid"]])
    return p, f / synth.exp_curve_true(p) - 1, s / f


def series(a, block):
    return next(s for s in a["results"]["exp_series"] if s["block"] == block)


def test_channels_per_step(seq_aux, aux_analyses):
    """aux steps are measured in the camera channel of their LED's color, each with its own response"""
    a = aux_analyses[0]
    ch = a["step_channels"]
    for st, c in zip(seq_aux["steps"], ch):
        if st["block"] == "exp-low-red":
            assert c in ("r", None)
        elif st["block"] in ("ruler-pwm", "exp-curve") and st["kind"] == 3:
            assert c == "g"
    assert set(a["responses"]) == {"r", "g"}
    assert series(a, "exp-low-red")["channel"] == "r" and series(a, "exp-curve")["channel"] == "g"


def test_ranges_single_recording(aux_analyses):
    true = synth.range_ratios_true()
    r = aux_analyses[0]["results"]["ranges"]
    for k, v in true.items():
        assert r[k]["ratio"]["valid"], k
        assert r[k]["ratio"]["value"] == pytest.approx(v, rel=TOL), k


def test_exp_curve_single_recording(aux_analyses):
    s = series(aux_analyses[0], "exp-curve")
    assert s["normalization"] == "anchors"
    p, err, rel = exp_errors(s["points"])
    good = rel < 0.003                     # "above noise": claimed precision better than 0.3 %
    assert good.sum() >= 50 and p[good].min() <= 200
    assert np.abs(err[good]).max() < TOL, (p[good][np.argmax(np.abs(err[good]))], np.abs(err[good]).max())
    # the claimed uncertainties are honest
    assert np.sqrt(np.mean((err / rel) ** 2)) < 2.0


def test_exp_curve_merged(aux_merged):
    ec = aux_merged["exp_curve"]
    g8 = next(s for s in ec["series"] if "8×" in s["label"] and s["led"] == "g")
    assert g8["stitched"] and g8["scale"] == pytest.approx(1.0, abs=0.02) and g8["n_overlap"] >= 20
    p, err, rel = exp_errors(ec["points"])
    good = rel < 0.003
    assert p[good].min() <= 110 and good.sum() >= 120
    assert np.abs(err[good]).max() < TOL, (p[good][np.argmax(np.abs(err[good]))], np.abs(err[good]).max())
    assert np.abs(err).max() < 0.02          # everything valid within 2 %


def test_led_check(aux_merged):
    """red and green exp curves agree in the overlap (same curve in the synthetic data)"""
    lc = aux_merged["exp_curve"]["led_check"]
    assert lc["leds"] == "r/g" and lc["n"] >= 5
    assert lc["mean_ratio"] == pytest.approx(1.0, abs=TOL)


def test_key_values(aux_merged):
    """p = 127, 150 measured within 1 %; p = 2, 6, 24, 75 are below the linear rulers (f < 1/255) and
    come from the model, marked as extrapolated"""
    kv = {r["p"]: r for r in aux_merged["exp_curve"]["key_values"]}
    for p in (127, 150):
        assert kv[p]["status"] == "measured"
        assert kv[p]["f"] == pytest.approx(float(synth.exp_curve_true(p)), rel=TOL)
        assert kv[p]["q"] == pytest.approx(255 * kv[p]["f"])
    for p in (2, 6, 24, 75):
        assert kv[p]["status"].startswith("extrapolated")
        true = float(synth.exp_curve_true(p))
        assert abs(kv[p]["f"] - true) <= max(3 * kv[p]["sigma"], 0.01 * true), p
    m = aux_merged["exp_curve"]["model"]
    assert m["chosen"] == "quant12"         # the synthetic curve is a 12-bit quantized exponential
    q = next(x for x in m["models"] if x["name"] == "quant12")
    assert q["params"]["k"] == pytest.approx(12, abs=0.05)


def test_dim_red_ruler(seq_aux):
    """with a dim red linear ruler (CUR 1) the low end becomes measurable: all key values measured"""
    import conftest
    from anducal.io import Recording
    from anducal.measure import analyze_recording
    from anducal.merge import merge
    seq = conftest.with_dim_red_ruler(seq_aux)
    recs = conftest._recordings(seq, 31)
    m = merge(seq, [analyze_recording(Recording(r), seq) for r in recs])
    kv = {r["p"]: r for r in m["exp_curve"]["key_values"]}
    for p in (2, 6, 24, 75, 127, 150):
        assert kv[p]["status"] == "measured", p
        true = float(synth.exp_curve_true(p))
        assert abs(kv[p]["f"] / true - 1) < max(0.03, 3 * kv[p]["sigma"] / kv[p]["f"]), p


def test_ranges_merged(aux_merged):
    true = synth.range_ratios_true()
    for k, v in true.items():
        assert aux_merged["ranges"][k]["ratio"]["value"] == pytest.approx(v, rel=TOL), k


def test_ruler_consistency(aux_analyses):
    """linear PWM ruler and CUR ruler agree (both linear in the synthetic data)"""
    cl = [c for c in aux_analyses[0]["results"]["cur_linearity"] if c["valid"] and c["c"] >= 3]
    assert len(cl) >= 12
    assert max(abs(c["value"] - 1) for c in cl) < 0.01


def test_exposure_lock(seq_aux, aux_recs, aux_analyses):
    """frames before the app's exposure lock are not used; AE setting changes are no warning"""
    a = aux_analyses[0]
    rec = a["_rec"]
    t_lock = aux_recs[0]["synth"]["t_lock_ms"]
    assert rec.t_lock == pytest.approx(t_lock) and (~rec.locked).sum() > 50
    assert not any("settings changed" in w for w in a["warnings"])
    st = a["_stats"]
    for i in np.nonzero(st["n"] > 0)[0]:      # every step mean uses exactly the locked frames
        inside = (rec.t >= st["t_lo"][i]) & (rec.t <= st["t_hi"][i])
        assert st["n"][i] == (inside & rec.locked).sum()
    assert (st["t_lo"] < rec.t_lock).any()   # (the preview overlaps the auto exposure)
    # a late lock (after the preview): the steps before it have no frames, and a warning
    late = synth.make_recording(seq_aux, exposure="short", seed=3,
                                camera=dict(synth.CAMERA, ae_s=16.0))
    from anducal.io import Recording
    from anducal.measure import analyze_recording
    b = analyze_recording(Recording(late), seq_aux)
    assert any("locked" in w and "after the end of the preview" in w for w in b["warnings"])
    rl = b["_rec"]
    st = b["_stats"]
    early = st["t_hi"] < rl.t_lock
    assert early.sum() > 10 and np.all(st["n"][early] == 0)
