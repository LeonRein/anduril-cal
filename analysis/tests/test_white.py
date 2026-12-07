"""Aux white (anducal/white.py) on the synthetic white run (3C): a colorimetric synthetic camera and the
balance model of synth.BALANCE_TRUTH (light proportional to the true current of each LED, the same
range ratios for every colour), with a warm-up of the red LED for the drift sections (in the white run until 2026-12-07; tested on its
archived run file). The analysis must recover the light against current, the colour of the table rows, each LED's share in a mix
(decomposition) and the warm-up."""

import numpy as np
import pytest

import synth
from anducal import balance as B
from anducal.io import Recording
from anducal.runs import load_run_file, section_timeline
from anducal.white import analyze_white_section, is_white_section
from conftest import LEGACY_RUNS, run_file

BT = dict(synth.BALANCE_TRUTH)                                  # no warm-up
BT_WARM = dict(synth.BALANCE_TRUTH, thermal={"r": (0.08, 20.0)})  # the red LED loses 8 % when warm
IMA = synth.TRUTH["imax_ma"]
TICK_HZ = 62.8


@pytest.fixture(scope="module")
def run():
    return load_run_file(run_file("white"))


@pytest.fixture(scope="module")
def run_drift():
    """the white run of 2026-12-07 with the warm-up sections"""
    return load_run_file(LEGACY_RUNS / "white_23146fd2e7103dfa.json")


def _index(run, name):
    return next(k for k, s in enumerate(run["sections"]) if s["name"] == name)


def _analyze(run, name, seed=7, bt=BT):
    i = _index(run, name)
    rec = synth.make_section_recording(run, i, seed=seed, tick_hz=TICK_HZ, rate_drift=0.0, balance_truth=bt)
    seq = section_timeline(run, i)
    assert is_white_section(seq)
    return analyze_white_section(Recording(rec), seq), seq


def _truth_xy(imax, cur, pwm):
    X = sum(synth._xyz(*BT["xy"][k], BT["Y_per_mA"][k] * IMA[imax] * c / 15 * p / 255)
            for k, c, p in zip("rgb", cur, pwm) if c and p)
    return B.XYZ_to_xy(X)


def test_sections(run):
    names = [s["name"] for s in run["sections"]]
    assert names == ["aux-balance", "white-current", "white-table"]
    assert run["run"] == 3 and run["button"] == "3C"


def test_current(run):
    an, seq = _analyze(run, "white-current")
    assert an["camera_facts"] and not an["warnings"]
    for i, (led, k) in enumerate(zip(("red", "green", "blue"), "rgb")):
        cal = next(s for s in seq["steps"] if s["block"] == f"current-{k}" and s["tag"] == "ref")["cur"]
        d = an["current"]["leds"][led]
        assert d["ref_ma"] == pytest.approx(30 * cal[i] / 15)
        assert len(d["rows"]) >= 7
        for r in d["rows"]:
            want = IMA[r["imax"]] * r["cur"] / (IMA[30] * cal[i])
            assert r["light"] == pytest.approx(want, rel=0.006), (led, r)
            assert (r["x"], r["y"]) == pytest.approx(BT["xy"][k], abs=0.003), (led, r)
            assert r["duv_to_ref"] < 0.002
        # range factors: the truth's range ratio against the fork's per-colour units
        for rr in an["current"]["ranges"][led]:
            assert rr["measured"] == pytest.approx(IMA[rr["range_ma"]] / IMA[30], rel=0.006)
            assert rr["deviation"] == pytest.approx(rr["measured"] / rr["fork"] - 1)
    # the green limit: 12 mA (CUR 6 at the 30 mA range)
    assert max(r["ma"] for r in an["current"]["leds"]["green"]["rows"]) == pytest.approx(12.0)


def test_table(run):
    an, seq = _analyze(run, "white-table")
    tb = an["table"]
    assert len(tb["full"]) == 10 and set(tb["singles"]) == {"red", "green", "blue"}
    st_row = {s["row"]: s for s in seq["steps"] if s["block"] == "table-full" and s["tag"] == "row"}
    for d in tb["full"]:
        st = st_row[d["row"]]
        assert np.allclose(d["led_light"], d["led_light_expected"], atol=0.012), d
        assert d["duv_measured_vs_predicted"] < 0.002
        x, y = _truth_xy(st["imax"], st["cur"], st["pwm"])
        assert (d["measured"]["x"], d["measured"]["y"]) == pytest.approx((x, y), abs=0.003)
    assert tb["full"][-1]["light_rel"] == pytest.approx(1.0)
    # down the ramp: each LED's light against full, as the truth says (same range ratio for all colours)
    st_lv = {(s["row"], s["level"]): s for s in seq["steps"] if s["block"] == "table-levels" and s["tag"] == "row-level"}
    n = 0
    for d in tb["levels"]:
        st, top = st_lv[(d["row"], d["level"])], st_lv[(d["row"], 150)]
        for k in range(3):
            if st["pwm"][k] < 20:          # too dim in the mix for the decomposition to be precise
                continue
            want = IMA[st["imax"]] * st["pwm"][k] / (IMA[top["imax"]] * top["pwm"][k])
            assert d["led_ratio"][k] == pytest.approx(want, rel=0.02), (d["row"], d["level"], k)
            n += 1
    assert n > 40
    assert tb["range_switches"] and all(j["to_ma"] > j["from_ma"] for j in tb["range_switches"])


@pytest.mark.parametrize("name", ["white-drift-1800", "white-drift-6500"])
def test_drift(run_drift, name):
    an, seq = _analyze(run_drift, name, bt=BT_WARM)
    (blk, d), = an["drift"].items()
    steps = seq["steps"]
    f = synth.thermal_factors(steps, synth.TRUTH, BT_WARM, TICK_HZ)
    full = [i for i, s in enumerate(steps) if s["block"] == blk and s["tag"] == "full"]
    want_red = f[full[-1]][0] / f[full[0]][0]
    assert want_red < 0.95                                 # the red LED warms up noticeably
    last = d["series"][-1]
    assert last["led"]["red"] == pytest.approx(want_red, abs=0.01)
    assert last["led"]["green"] == pytest.approx(1.0, abs=0.015)   # (plus synth's slow drift of all LEDs)
    assert d["probes"]["red"][-1]["light"] < 0.97 and d["probes"]["green"][-1]["light"] > 0.98
    assert d["marks"][-1]["t"] > 100 and d["series"][0]["light"] == pytest.approx(1.0)
    assert d["low"]["after_first_over_before_last"] < 1.0
