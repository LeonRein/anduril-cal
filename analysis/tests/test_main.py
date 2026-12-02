"""Main LED sequence: power path ratios and offsets, Vref ratio and ramp ratios within 1 %."""

import pytest

import synth

TOL = 0.01


def test_path23(main_merged):
    tr = synth.main_true()
    m = main_merged["path23"]
    for p in m["per_dac"]:
        assert p["ratio"]["valid"], p["d"]
        assert p["ratio"]["value"] == pytest.approx(tr["r23"](p["d"]), rel=TOL), p["d"]
    assert m["fit"]["gain"]["value"] == pytest.approx(tr["path23_gain"], rel=TOL)
    assert m["fit"]["offset"]["value"] == pytest.approx(tr["path23_offset"], abs=0.1)


def test_path12(main_merged):
    tr = synth.main_true()
    m = main_merged["path12"]
    for p in m["per_dac"]:
        assert p["ratio"]["valid"], p["d"]
        assert p["ratio"]["value"] == pytest.approx(tr["r12"](p["d"]), rel=TOL), p["d"]
        # the dim path 1 -> 2 comparison comes from the long exposure
        assert any("long" in s for s in p["ratio"]["sources"])
    assert m["fit"]["gain"]["value"] == pytest.approx(tr["path12_gain"], rel=TOL)
    assert m["fit"]["offset"]["value"] == pytest.approx(tr["path12_offset"], abs=0.1)


def test_vref(main_merged):
    v = main_merged["vref"]["ratio"]
    assert v["value"] == pytest.approx(synth.TRUTH["vref_ratio"], rel=0.001)


def test_ramp(seq_main, main_merged):
    steps = {s["level"]: s for s in seq_main["steps"] if s["tag"] == "level"}
    checked = []
    for r in main_merged["ramp"]:
        e = r.get("ratio_to_previous")
        if not e or not e["valid"]:
            continue
        true = synth.step_light(steps[r["level"]])[1] / synth.step_light(steps[r["level"] - 1])[1]
        assert e["value"] == pytest.approx(true, rel=TOL), r["level"]
        checked.append(r["level"])
    # all level-to-level ratios, including the path and Vref transitions
    assert set(range(2, 54)) - set(checked) <= {53}, sorted(set(range(2, 54)) - set(checked))
    assert {4, 6, 39, 51} <= set(checked)


def test_led_drift(main_analyses):
    d = main_analyses[0]["response"]["led_drift"]
    assert d["value"] == pytest.approx(synth.TRUTH["led_drift"], abs=0.003)
