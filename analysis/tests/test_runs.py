"""Native app runs (docs/RUNS.md): run result folders, raw (linear) and hs sections, run.py."""

import json
import pathlib

import numpy as np
import pytest

import run as runcli
import synth
from anducal.io import Recording
from anducal.runs import load_run_file, load_run_result, section_timeline
from anducal.segment import segment
from anducal.timing import find_timing
from conftest import ROOT, run_file


@pytest.fixture(scope="session")
def runs():
    return {n: load_run_file(run_file(n)) for n in ("aux", "white", "main", "switch", "selftest")}


@pytest.fixture(scope="session")
def folders(tmp_path_factory, runs):
    base = tmp_path_factory.mktemp("runs")
    return {n: synth.make_run_folder(r, base / n, seed=5) for n, r in runs.items()}


def test_load_run_folder(folders, runs, tmp_path):
    rr = load_run_result(folders["switch"])
    assert rr["name"] == "switch" and rr["run"]["hash"] == runs["switch"]["hash"]
    assert [s["name"] for s in rr["sections"]] == ["switch-bright", "switch-dim"]
    for s in rr["sections"]:
        assert s["rec"] is not None and s["rec"].sequence == s["name"] and not s["problems"]
        assert s["seq"]["name"] == s["name"] and s["seq"]["_section"]["camera"]["mode"] == s["rec"].mode
    # the run.json itself works too
    assert load_run_result(folders["switch"] / "run.json")["name"] == "switch"
    # another run file version: an error that names --run-file
    bad = tmp_path / "bad"
    bad.mkdir()
    res = json.loads((folders["switch"] / "run.json").read_text())
    res["hash"] = "0000000000000000"
    (bad / "run.json").write_text(json.dumps(res))
    with pytest.raises(ValueError, match="--run-file"):
        load_run_result(bad)
    # ... which works with the run file given (a hash mismatch is reported as a problem)
    for e in res["sections"]:
        (bad / e["file"]).write_text((folders["switch"] / e["file"]).read_text())
    rr = load_run_result(bad, run_file=run_file("switch"))
    assert any("hash" in p for p in rr["problems"])
    # a missing section recording is reported, the others still load
    (bad / res["sections"][1]["file"]).unlink()
    rr = load_run_result(bad, run_file=run_file("switch"))
    assert rr["sections"][0]["rec"] is not None and rr["sections"][1]["rec"] is None
    assert rr["sections"][1]["problems"]
    # a recording of another section in its place is an error
    (bad / res["sections"][1]["file"]).write_text((folders["switch"] / res["sections"][0]["file"]).read_text())
    with pytest.raises(ValueError, match="section"):
        load_run_result(bad, run_file=run_file("switch"))


def _timing_error(run, index, rec):
    seq = section_timeline(run, index)
    model, info = find_timing(Recording(rec), seq)
    k = np.arange(seq["total_ticks"] + 1)
    err = model.t(k) - synth.true_tick_times(run, index, rec, k)
    return np.abs(err).max(), info


@pytest.mark.parametrize("fps", [30, 60])
def test_raw_timing(runs, fps):
    """raw (linear) sections at 30 and 60 fps, exposure switching between groups, clock off by +-5 %"""
    for index, tick_hz, drift in ((0, 61.2, 0.004), (1, 66.5, -0.003)):       # main, mainlow
        rec = synth.make_section_recording(runs["main"], index, fps=fps, tick_hz=tick_hz,
                                           rate_drift=drift, seed=fps + index)
        err, info = _timing_error(runs["main"], index, rec)
        assert err < 3.0, (fps, index, err, info)


def test_hs_timing_240fps(runs):
    # (the short self test has only a dozen usable step boundaries)
    for name, index, tol in (("switch", 0, 1.0), ("selftest", 1, 2.0)):
        rec = synth.make_section_recording(runs[name], index, tick_hz=63.3, rate_drift=-0.004, seed=9)
        assert rec["camera"]["mode"] == "hs" and not rec["linear"]
        r = Recording(rec)
        assert 230 < 1000 / r.frame_ms < 250
        err, info = _timing_error(runs[name], index, rec)
        assert err < tol, (name, err, info)


def test_exposure_switch_and_clipped_frames(runs):
    """raw: frames right after an exposure change and clipped frames are not measured (here an exposure
    plan with too little headroom: every group's brightest steps clip)"""
    run = runs["aux"]
    ir = next(k for k, s_ in enumerate(run["sections"]) if s_["name"] == "aux-r")
    rec = synth.make_section_recording(run, ir, seed=3, plan_from="expect", native=dict(headroom=3.0))
    r = Recording(rec)
    p = np.asarray(rec["samples"]["exposureMs"]) * np.asarray(rec["samples"]["iso"]) / 100
    n_changes = int(np.sum(np.abs(np.diff(p)) > 1e-9))
    assert n_changes >= 10 and r.switch.sum() == n_changes
    assert r.clipped.sum() > 100
    assert not np.any(r.measure_frames & (r.switch | r.clipped))
    assert np.all(r.timing_frames == ~r.switch)
    seq = section_timeline(run, ir)
    model, _ = find_timing(r, seq)
    st = segment(r, seq, model, "r")
    # clipped steps: no frames and marked saturated
    assert st["saturated"].sum() > 10 and np.all(st["n"][st["saturated"]] <= st["n_clipped"][st["saturated"]])
    # the per-exposure dark model finds the app's black level error (synth: 0.5 DN too high)
    assert st["dark_model"]["b_dn"] == pytest.approx(-synth.NATIVE_CAMERA["black_error_dn"], abs=0.1)


def test_run_cli(folders, tmp_path):
    out = tmp_path / "results"
    runcli.main([str(folders["switch"]), str(folders["main"] / "run.json"), str(folders["aux"]),
                 str(folders["white"]), str(folders["selftest"]), "--out", str(out)])
    for f in ("switch.json", "switch.md", "switch_switch-bright_profiles.png", "switch_switch-dim_ramps.png",
              "aux-r.json", "aux-g.md", "aux-b.json", "aux_combined.json", "aux_combined.md",
              "white_balance.json", "white_balance.md", "white-current.json", "white-current.md",
              "white-table.json", "white-table.md", "white-drift-1800.md", "white-drift-6500.json",
              "main.json", "mainlow.json", "ramp_combined.json", "ramp_combined.md",
              "selftest-raw.json", "selftest.md"):
        assert (out / f).stat().st_size > 1000, f
    md = (out / "switch.md").read_text()
    assert "Which transitions dip?" in md and "50↔51" in md and "5↔6" in md
    data = json.loads((out / "main.json").read_text())
    assert data["timeline"].startswith("main.json#sections[0]")
    assert data["merged"]["vref"]["ratio"]["valid"] and len(data["recordings"]) == 1
    assert data["recordings"][0]["responses"]["g"]["linear"]
    comb = json.loads((out / "ramp_combined.json").read_text())
    assert [r["level"] for r in comb["ramp"]] == list(range(1, 54))
    ac = json.loads((out / "aux_combined.json").read_text())
    assert set(ac["per_led"]) == {"r", "g", "b"} and {c["leds"] for c in ac["exp_curve"]["led_checks"]} == {"r/g", "b/g"}
    assert all(v["agreement"] and v["agreement"]["max_z"] < 4 for v in ac["ranges"].values())
    sw = json.loads((out / "switch.json").read_text())
    assert [s["section"] for s in sw["sections"]] == ["switch-bright", "switch-dim"]


def test_exposure_group_links(runs):
    """the camera gain at each ISO is not exactly ISO / 100 (synth: 2 % rms per ISO here): the light of
    the same setting across an exposure group change shows it (measure.group_links), and the ramp,
    whose ratios at group changes use the repeated level of the new group, is not affected"""
    from anducal.measure import analyze_recording
    run = runs["main"]                    # section 1: mainlow
    seq = section_timeline(run, 1)
    rec = synth.make_section_recording(run, 1, seed=8, native=dict(iso_gain_error=0.02))
    a = analyze_recording(Recording(rec), seq)
    links = a["results"]["group_links"]
    plan = {g["group"]: g["iso"] for g in rec["exposurePlan"]["groups"]}
    err = rec["synth"]["iso_gain_error"]
    assert len(links) >= 2 and len({plan[g] for g in plan}) >= 2
    n_bad = 0
    for x in links:
        ga, gb = x["groups"]
        true = (1 + err[str(plan[gb])]) / (1 + err[str(plan[ga])])
        assert x["ratio"]["value"] == pytest.approx(true, abs=4 * x["ratio"]["sigma"] + 0.002), x
        n_bad += abs(true - 1) > 0.01
    if n_bad:
        assert any("exposure groups not consistent" in w for w in a["warnings"])
    steps = {s["level"]: s for s in seq["steps"] if s["tag"] == "level"}
    z = []
    for r in a["results"]["ramp"]:
        e = r.get("ratio_to_previous")
        if e and e["valid"] and r["level"] - 1 in steps:
            tr = synth.step_light(steps[r["level"]])[1] / synth.step_light(steps[r["level"] - 1])[1]
            z.append((e["value"] - tr) / e["sigma"])
    assert len(z) >= 10 and np.max(np.abs(z)) < 5, z
