"""Aux LED colour balance (anducal/balance.py) on the synthetic aux-balance section: a colorimetric
synthetic camera (synth.BALANCE_TRUTH, cameraFacts derived from its matrix), so chromaticities,
luminance ratios, additivity and the recommended weights are recovered."""

import copy

import numpy as np
import pytest

import synth
from anducal import balance as B
from anducal.io import Recording
from anducal.runs import load_run_file, section_timeline
from conftest import run_file

BT = synth.BALANCE_TRUTH


@pytest.fixture(scope="module")
def run():
    return load_run_file(run_file("white"))     # the aux-balance section moved to the white run (3C)


def _analyze(run, facts=True, **kw):
    i = next(k for k, s in enumerate(run["sections"]) if s["name"] == "aux-balance")
    rec = synth.make_section_recording(run, i, seed=17, **kw)
    if not facts:
        rec.pop("cameraFacts")
    return B.analyze_balance_section(Recording(rec), section_timeline(run, i))


def test_colour_helpers():
    cct, duv = B.cct_duv(*B.WHITE_XY["D65"])
    assert cct == pytest.approx(6504, abs=20) and duv == pytest.approx(0.0032, abs=0.0005)
    assert B.cct_duv(*B.planck_xy(5000))[0] == pytest.approx(5000, abs=5)
    assert B.cct_duv(*B.WHITE_XY["A"])[0] == pytest.approx(2856, abs=20)


@pytest.fixture(scope="module")
def result(run):
    return _analyze(run)


def test_chromaticity_and_luminance(result):
    col = result["colour"]
    for blk in ("balance-max", "balance-fork", "balance-5ma"):
        for led in "rgb":
            r = col[blk][led]
            assert (r["x"], r["y"]) == pytest.approx(BT["xy"][led], abs=0.002), (blk, led)
            assert r["other_matrix"]["dxy"] < 1e-3          # colorimetric camera: matrices agree
    # equal current (5 mA range, CUR 15 each): Y ratios = the luminous efficiency ratios
    y5 = {k: col["balance-5ma"][k]["Y"] for k in "rgb"}
    for k in "rb":
        assert y5[k] / y5["g"] == pytest.approx(BT["Y_per_mA"][k] / BT["Y_per_mA"]["g"], rel=0.01)
    # the stock white: chromaticity of the truth sum, additive
    X = sum(synth._xyz(*BT["xy"][k], BT["Y_per_mA"][k] * synth.TRUTH["imax_ma"][30] * c / 15)
            for k, c in zip("rgb", (15, 4, 5)))
    xw, yw = B.XYZ_to_xy(X)
    w = col["balance-max"]["white"]
    assert (w["x"], w["y"]) == pytest.approx((xw, yw), abs=0.002) and w["Y"] == pytest.approx(1.0)
    assert col["balance-max"]["_additivity"]["Y_white_over_sum"] == pytest.approx(1.0, abs=0.005)
    assert np.allclose(result["blocks"]["balance-max"]["_additivity_rgb"]["ratio"], 1.0, atol=0.005)


def test_recommendations(result):
    rec = result["recommendation"]
    assert rec["limits_cur"] == [15, 4, 5] and rec["stock"]["cur"] == [15, 4, 5]
    for name, t in rec["targets"].items():
        for k in ("closest", "brightest_ok"):
            c = t[k]["cur"]
            assert all(0 <= v <= lim for v, lim in zip(c, rec["limits_cur"]))
        assert t["closest"]["duv"] < 0.01
        # the exact fractions hit the target (in the synthetic truth)
        f = t["exact"]["fraction_of_limit"]
        X = sum(synth._xyz(*BT["xy"][k], BT["Y_per_mA"][k] * synth.TRUTH["imax_ma"][30] * lim / 15 * w)
                for k, lim, w in zip("rgb", rec["limits_cur"], f))
        assert B.XYZ_to_xy(X) == pytest.approx((t["target"]["x"], t["target"]["y"]), abs=0.002)
    eq = rec["equal_luminance"]
    Ylim = np.array([BT["Y_per_mA"][k] * lim for k, lim in zip("rgb", (30, 8, 10))])
    assert eq["factor"] == pytest.approx(list(Ylim.min() / Ylim), rel=0.01)


def test_additivity_droop_and_no_facts(run):
    bt = copy.deepcopy(BT)
    bt["white_droop"] = 0.05
    r = _analyze(run, balance_truth=bt)
    assert r["colour"]["balance-max"]["_additivity"]["Y_white_over_sum"] == pytest.approx(0.95, abs=0.005)
    r = _analyze(run, facts=False)
    assert not r["camera_facts"] and "colour" not in r and "balance-max" in r["blocks"]
    md = __import__("anducal.report", fromlist=["balance_md"]).balance_md(r)
    assert "Caveats" in md and "brighteners" in md
