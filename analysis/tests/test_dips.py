"""Dips of the main LED at level changes (anducal/dips.py) on synthetic switch sections: the simulated
regulator dip (synth.DIP_TRUTH: up to a higher power path, the output drops to 30 % (safe: 60 %) and
recovers with tau = 40 ms; kick avoids it and overshoots) is found at the right transitions, only
going up, nowhere else, with depth, duration and tau within tolerance."""

import numpy as np
import pytest

import synth
from anducal.dips import analyze_switch_section
from anducal.io import Recording
from anducal.runs import load_run_file, section_timeline
from conftest import ROOT, run_file

DIP = synth.DIP_TRUTH
DIPPING = {m for m, r in DIP["remaining"].items() if r is not None}


@pytest.fixture(scope="module")
def switch_run():
    return load_run_file(run_file("switch"))


@pytest.fixture(scope="module", params=[0, 1], ids=["bright-hs-240fps", "dim-raw-60fps"])
def section(request, switch_run):
    i = request.param
    rec = synth.make_section_recording(switch_run, i, seed=40 + i, tick_hz=65.1, rate_drift=-0.003)
    seq = section_timeline(switch_run, i)
    return seq, analyze_switch_section(Recording(rec), seq)


def _path_up(r):
    return r["path"][1] > r["path"][0]


def test_transitions(section):
    seq, a = section
    hs = a["mode"] == "hs"
    assert not a["warnings"]
    n_dip_rows = 0
    for r in a["summary"]:
        should = r["direction"] == "up" and _path_up(r) and r["method"] in DIPPING
        assert r["n"] == 6
        if not should:
            assert r["n_dip"] == 0, r
            continue
        n_dip_rows += 1
        assert r["n_dip"] == 6, r
        rem = DIP["remaining"][r["method"]]
        # the measured minimum is frame-averaged (240 fps: 4 ms, raw 60 fps: up to 16 ms exposures):
        # shallower than the light's, by up to ~0.25 at 60 fps; the fit accounts for the exposure
        if hs:
            assert r["min_rel_new"]["median"] == pytest.approx(rem, abs=0.08)
        else:
            assert rem - 0.03 <= r["min_rel_new"]["median"] <= rem + 0.25
        assert r["remaining"]["median"] == pytest.approx(rem, abs=0.05)
        assert r["tau_ms"]["median"] == pytest.approx(DIP["tau_ms"], rel=0.2)
        below = DIP["tau_ms"] * np.log((1 - rem) / 0.05)          # time below 95 % of the new level
        assert r["duration_ms"]["median"] == pytest.approx(below, abs=10 if hs else 20)
    assert n_dip_rows == 3
    v = {tuple(x["pair"]): x for x in a["verdict"]}
    sw = (50, 51) if hs else (5, 6)
    assert v[sw]["dips"] and v[sw]["only_up"] and v[sw]["avoided_by"] == ["kick"]
    assert sum(x["dips"] for x in v.values()) == 1
    # kick: no dip but the 8 ms overshoot (visible at 240 fps)
    if hs:
        kick = next(r for r in a["summary"] if tuple(r["pair"]) == sw and r["direction"] == "up"
                    and r["method"] == "kick")
        assert kick["overshoot"]["median"] == pytest.approx(DIP["kick_overshoot"], abs=0.08)


def test_ramps(section):
    """the simulated dips in the continuous ramps: only going up, only for the dipping methods, at the
    path change (240 fps: exactly there; 60 fps, a frame as long as a level: among the possible onsets),
    nothing else; kick: the overshoot instead"""
    seq, a = section
    rp = a["ramps"]
    hs = a["mode"] == "hs"
    target = "50→51" if hs else "5→6"
    assert all(d["direction"] == "up" and d["method"] in DIPPING for d in rp["dips"]), rp["summary"]
    for m in DIPPING:
        ds = [d for d in rp["dips"] if d["method"] == m]
        assert len(ds) == 3, (m, [(d["transition"], d["rep"]) for d in ds])      # every up pass, once
        if hs:
            assert {d["transition"] for d in ds} == {target}
            assert np.median([d["depth"] for d in ds]) == pytest.approx(1 - DIP["remaining"][m], abs=0.1)
        else:
            assert all(target in d["possible_onsets"] for d in ds), [d["possible_onsets"] for d in ds]
    spikes = [x for x in rp["spikes"] if x["overshoot"] >= 0.15]
    if hs:
        assert {(x["method"], x["transition"]) for x in spikes} == {("kick", target)}
    else:
        assert not spikes, [(x["method"], x["transition"], x["overshoot"]) for x in spikes]
    assert not [x for x in rp["non_monotone"] if x["level"] not in (51, 6)]   # (synthetic truth: 51 < 50, 6 < 5)


def test_real_switch_run():
    """the first real switch run (2026-12-03, Pixel 10 Pro XL; tests/data, without the video): the
    5 → 6 path change dips going up (~70 % for ~35 ms) with anduril, not with kick; no dips >= 10 % in
    the bright transitions; the ramp analysis gives plausible deviations (the +40-50 % spike at 50 → 51,
    no huge residuals)"""
    import run as runcli
    res = runcli.analyze_run(ROOT / "analysis/tests/data/switch_2026-12-03T20-01-39")
    secs = {a["section"]: a for a, _ in res["switch"]}
    dim, bright = secs["switch-dim"], secs["switch-bright"]
    row = {(tuple(r["pair"]), r["direction"], r["method"]): r for r in dim["summary"]}
    up = row[((5, 6), "up", "anduril")]
    assert up["n_dip"] >= 4 and up["depth"]["median"] > 0.5 and 20 <= up["duration_ms"]["median"] <= 60
    assert row[((5, 6), "up", "kick")]["n_dip"] == 0
    assert row[((5, 6), "down", "anduril")]["n_dip"] == 0
    assert max(r["depth"]["max"] for r in bright["summary"]) < 0.10
    for a in (bright, dim):
        rp = a["ramps"]
        for p in rp["passes"]:
            # (dim, 60 fps: dac0 shows a single-frame flash of ~+260 % at 5 -> 6 in one pass)
            assert p["min_deviation"] > -1.0 and p["max_deviation"] < (4.0 if a is dim else 1.0), p
        assert not rp["non_monotone"] or all(x["ratio_to_below"] > 0.9 for x in rp["non_monotone"])
    # bright ramps: the spike at the path change 50 -> 51 going up, every method and pass
    sp = [r for r in bright["ramps"]["summary"] if r["transition"] == "50→51" and r["direction"] == "up"]
    assert len(sp) == 4 and all(r["n_spike"] == 3 and r["overshoot"]["median"] > 0.25 for r in sp)
    # typical deviation at a level boundary: a few %
    assert bright["ramps"]["typical"]["dip_median"] < 0.05 and bright["ramps"]["typical"]["spike_median"] < 0.05


def test_kick_variants():
    """the high run (run 4, analysis/legacy_runs/high_*.json): kick-tune with the kick variants of the run file's `kicks` table; the
    report shows them side by side (synthetic: every kick variant avoids the dip)"""
    from anducal.report import switch_md
    run = load_run_file(run_file("high"))
    i = next(k for k, s in enumerate(run["sections"]) if s["name"] == "kick-tune")
    rec = synth.make_section_recording(run, i, seed=12)
    a = analyze_switch_section(Recording(rec), section_timeline(run, i))
    kicks = {m for m in run["methods"] if m.startswith("kick")}
    assert set(a["kicks"]) == kicks and a["kicks"]["kick15s"] == {"factor": 1.5, "ms": 4}
    rows = {r["method"]: r for r in a["summary"] if tuple(r["pair"]) == (5, 6) and r["direction"] == "up"}
    assert rows["anduril"]["n_dip"] == 6 and all(rows[k]["n_dip"] == 0 for k in kicks)
    md = switch_md("high", [a])
    assert "### Kick variants" in md and all(f"| {k} | ×" in md for k in kicks)
