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


def test_ranges_single_recording(aux_analyses):
    true = synth.range_ratios_true()
    r = aux_analyses[0]["results"]["ranges"]
    for k, v in true.items():
        assert r[k]["ratio"]["valid"], k
        assert r[k]["ratio"]["value"] == pytest.approx(v, rel=TOL), k
    # the long exposure saturates the range blocks: no result rather than a wrong one
    assert not any(x["ratio"]["valid"] for x in aux_analyses[1]["results"]["ranges"].values())


def test_exp_curve_single_recording(aux_analyses):
    p, err, rel = exp_errors(aux_analyses[0]["results"]["exp_curve"]["points"])
    good = rel < 0.003                     # "above noise": claimed precision better than 0.3 %
    assert good.sum() >= 50 and p[good].min() <= 200
    assert np.abs(err[good]).max() < TOL, (p[good][np.argmax(np.abs(err[good]))], np.abs(err[good]).max())
    # the claimed uncertainties are honest
    assert np.sqrt(np.mean((err / rel) ** 2)) < 2.0


def test_exp_curve_merged(aux_merged):
    ec = aux_merged["exp_curve"]
    long_scale = next(s for s in ec["scales"] if not s["reference"])
    assert long_scale["scale"] == pytest.approx(1.0, abs=0.02) and long_scale["n_overlap"] >= 20
    p, err, rel = exp_errors(ec["points"])
    good = rel < 0.003
    # the long exposure extends the curve far down (f ~ 0.5 % and below)
    assert p[good].min() <= 110 and good.sum() >= 140
    assert np.abs(err[good]).max() < TOL, (p[good][np.argmax(np.abs(err[good]))], np.abs(err[good]).max())
    # down to f ~ 1e-3 still within a few percent
    mid = (p >= 50) & (p < 100)
    assert mid.sum() > 30 and np.median(np.abs(err[mid])) < 0.02


def test_lone_rows_merged(aux_merged):
    """the rows at CUR 1 are dim: direct measurement within its (larger) uncertainty, 1 % where it is
    above noise; the same p from the exp curve (CUR 15) within 1 %"""
    rows = {r["p"]: r for r in aux_merged["lone_rows"]}
    for p in (127, 150, 255):
        true = float(synth.exp_curve_true(p))
        fr = rows[p]["fraction"]
        assert fr["valid"], p
        err = abs(fr["value"] / true - 1)
        rel = fr["sigma"] / fr["value"]
        assert err < (TOL if rel < 0.003 else 4 * rel), (p, err, rel)
        assert rows[p]["q_equivalent"]["value"] == pytest.approx(255 * fr["value"], rel=1e-9)
        assert rows[p]["exp_curve_f"] == pytest.approx(true, rel=TOL), p
    assert rows[255]["fraction"]["sigma"] < 0.003


def test_ranges_merged(aux_merged):
    true = synth.range_ratios_true()
    for k, v in true.items():
        assert aux_merged["ranges"][k]["ratio"]["value"] == pytest.approx(v, rel=TOL), k


def test_ruler_consistency(aux_analyses):
    """linear PWM ruler and CUR ruler agree (both linear in the synthetic data)"""
    cl = [c for c in aux_analyses[0]["results"]["cur_linearity"] if c["valid"] and c["c"] >= 3]
    assert len(cl) >= 12
    assert max(abs(c["value"] - 1) for c in cl) < 0.01
