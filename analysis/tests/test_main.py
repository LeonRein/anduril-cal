"""Main LED sequences: power path ratios and offsets, Vref ratio and ramp ratios within 1 %.
main: path 2 -> 3, Vref, ramp levels 6-53 (wall); mainlow: path 1 -> 2, ramp levels 1-12 (diffuser)."""

import copy

import numpy as np
import pytest

import synth
from anducal.io import Recording
from anducal.measure import analyze_recording
from anducal.merge import best_ratio, combine_ramps, merge, relative_levels
from anducal.segment import segment
from anducal.timing import find_timing

TOL = 0.01


def true_ratio(steps, level):
    return synth.step_light(steps[level])[1] / synth.step_light(steps[level - 1])[1]


def test_path23(main_merged):
    tr = synth.main_true()
    m = main_merged["path23"]
    for p in m["per_dac"]:
        assert p["ratio"]["valid"], p["d"]
        assert p["ratio"]["value"] == pytest.approx(tr["r23"](p["d"]), rel=TOL), p["d"]
    assert m["fit"]["gain"]["value"] == pytest.approx(tr["path23_gain"], rel=TOL)
    assert m["fit"]["offset"]["value"] == pytest.approx(tr["path23_offset"], abs=0.1)


def test_path12(mainlow_merged):
    tr = synth.main_true()
    m = mainlow_merged["path12"]
    assert len(m["per_dac"]) == 4
    for p in m["per_dac"]:
        assert p["ratio"]["valid"], p["d"]
        assert p["ratio"]["value"] == pytest.approx(tr["r12"](p["d"]), rel=TOL), p["d"]
    assert m["fit"]["gain"]["value"] == pytest.approx(tr["path12_gain"], rel=TOL)
    assert m["fit"]["offset"]["value"] == pytest.approx(tr["path12_offset"], abs=0.1)


def test_vref(main_merged):
    v = main_merged["vref"]["ratio"]
    assert v["value"] == pytest.approx(synth.TRUTH["vref_ratio"], rel=0.001)


@pytest.mark.parametrize("which,levels", [("main", range(7, 54)), ("mainlow", range(2, 13))])
def test_ramp(which, levels, request):
    seq = request.getfixturevalue(f"seq_{which}")
    m = request.getfixturevalue(f"{which}_merged")
    steps = {s["level"]: s for s in seq["steps"] if s["tag"] == "level"}
    assert sorted(steps) == list(range(min(levels) - 1, max(levels) + 1))
    checked = []
    for r in m["ramp"]:
        e = r.get("ratio_to_previous")
        if not e or not e["valid"]:
            continue
        assert e["value"] == pytest.approx(true_ratio(steps, r["level"]), rel=TOL), r["level"]
        checked.append(r["level"])
    assert set(levels) == set(checked), sorted(set(levels) - set(checked))


def test_ramp_from_path_fits(seq_main, main_merged, seq_mainlow, mainlow_merged):
    """the steps across the power path switches (and on path 3) also from the comparison fits"""
    for seq, m, levels in ((seq_main, main_merged, (51, 52, 53)), (seq_mainlow, mainlow_merged, (6,))):
        steps = {s["level"]: s for s in seq["steps"] if s["tag"] == "level"}
        rows = {r["level"]: r for r in m["ramp"]}
        for lv in levels:
            f = rows[lv]["ratio_from_fit"]
            assert f["valid"] and abs(f["value"] - true_ratio(steps, lv)) <= max(3 * f["sigma"], 2e-4), lv
            assert abs(rows[lv]["fit_vs_direct_z"]) < 4, lv


def test_ramp_fit_replaces_invalid_direct(seq_main, main_analyses):
    """levels 51-53 saturated in the 1x pass (bright spot), the 8x pass saturated anyway: the ratio
    50 -> 51 comes from the path 2 -> 3 comparison fit"""
    an = copy.copy(main_analyses)
    res = copy.deepcopy([a["results"] for a in an])
    for r in res:
        for row in r["ramp"]:
            if row["level"] >= 51:
                row["s"]["valid"] = False
                row["ratio_to_previous"]["valid"] = False
    m = merge(seq_main, [dict(a, results=r) for a, r in zip(an, res)])
    rows = {r["level"]: r for r in m["ramp"]}
    for lv in (51, 52, 53):
        assert rows[lv]["ratio_source"] == "path23 fit" and rows[lv]["ratio"]["valid"]
    steps = {s["level"]: s for s in seq_main["steps"] if s["tag"] == "level"}
    assert rows[51]["ratio"]["value"] == pytest.approx(true_ratio(steps, 51), rel=0.002)
    assert rows[53]["relative"]["valid"] and rows[53]["relative"]["to"] == 6


def test_combined_ramp(main_merged, mainlow_merged, seq_main, seq_mainlow):
    c = combine_ramps({"mainlow": mainlow_merged, "main": main_merged})
    rows = {r["level"]: r for r in c["ramp"]}
    assert sorted(rows) == list(range(1, 54))
    steps = {s["level"]: s for s in seq_mainlow["steps"] if s["tag"] == "level"}
    steps.update({s["level"]: s for s in seq_main["steps"] if s["tag"] == "level"})
    for lv in range(2, 54):
        r = rows[lv]["ratio"]
        assert r["valid"], lv
        assert r["value"] == pytest.approx(true_ratio(steps, lv), rel=TOL), lv
    # levels 7-12 are in both: they agree
    for lv in range(7, 13):
        assert set(rows[lv]["sources"]) == {"main", "mainlow"}
        assert abs(rows[lv]["agreement"]["z"]) < 4
    assert rows[53]["relative"]["to"] == 1 and rows[53]["relative"]["valid"]


def test_relative_restarts_after_gap():
    rows = [dict(level=1), dict(level=2, ratio=dict(value=2.0, sigma=0.0, valid=True)),
            dict(level=3, ratio=dict(value=None, sigma=None, valid=False)),
            dict(level=4, ratio=dict(value=3.0, sigma=0.03, valid=True))]
    relative_levels(rows)
    assert rows[1]["relative"]["value"] == 2.0 and rows[1]["relative"]["to"] == 1
    assert rows[3]["relative"]["value"] == 3.0 and rows[3]["relative"]["to"] == 3
    assert best_ratio(dict(ratio_to_previous=dict(valid=False),
                           ratio_from_fit=dict(value=1.1, sigma=0.01, valid=True, fit="path23")))["ratio_source"] == "path23 fit"


def test_led_drift(main_analyses):
    d = main_analyses[0]["response"]["led_drift"]
    assert d["value"] == pytest.approx(synth.TRUTH["led_drift"], abs=0.003)


def test_probe_frames_not_used(seq_mainlow, mainlow_recs, mainlow_analyses):
    """1x pass: the app switched to 8x exposure for the probe-dim steps and back; nothing before
    exposureLockedT is used (timing fine fit, step means, dark level), probe steps never"""
    rec = mainlow_recs[0]
    assert any(e["phase"] == "probe" for e in rec["aeLog"])
    a = mainlow_analyses[0]
    r = a["_rec"]
    assert r.t_lock == pytest.approx(rec["exposureLockedT"])
    st = a["_stats"]
    probe = np.array([s["block"] == "probe" for s in seq_mainlow["steps"]])
    lit = np.array([s["tag"].startswith("probe") for s in seq_mainlow["steps"]])
    assert np.all(st["n"][lit] == 0)          # all before the lock (only the last dark gap after it)
    assert not any("measurement step" in w for w in a["warnings"])
    # a recording without exposureLockedT (lock = last aeLog entry, the probe's switch back): the
    # probe steps partly have frames, but the dark fit and the rulers do not use them
    old = copy.deepcopy(rec)
    del old["exposureLockedT"]
    for e in old["aeLog"]:
        if e["phase"] == "probe":
            e["t"] -= 5000.0           # pretend the switch back was logged early
    ro = Recording(old)
    b = analyze_recording(ro, seq_mainlow)
    assert ro.t_lock < rec["exposureLockedT"]
    model, _ = find_timing(ro, seq_mainlow)
    seg = segment(ro, seq_mainlow, model, "g")
    assert np.any(seg["n"][probe & (np.array([s["kind"] for s in seq_mainlow["steps"]]) == 1)] >= 2)
    assert not set(seg["dark_steps"]) & set(np.nonzero(probe)[0])
    for g in b["responses"]["g"]["groups"]:
        assert not set(g["steps"]) & set(np.nonzero(probe)[0])
    m = merge(seq_mainlow, [b, a])
    assert m["path12"]["fit"]["gain"]["value"] == pytest.approx(synth.main_true()["path12_gain"], rel=TOL)
