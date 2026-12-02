"""run.py end to end: JSON, Markdown and plots; camera setting changes are reported."""

import copy
import json

import run
from anducal.io import Recording
from anducal.measure import analyze_recording
from conftest import ROOT


def test_run_writes_outputs(tmp_path, main_recs):
    files = []
    for i, r in enumerate(main_recs):
        f = tmp_path / f"rec{i}.json.txt"          # the app's text fallback: read by content
        f.write_text(json.dumps(r))
        files.append(str(f))
    out = tmp_path / "results"
    run.main(files + ["--sequence", str(ROOT / "sequences/main.json"), "--out", str(out)])
    data = json.loads((out / "main.json").read_text())
    assert data["format"] == "anduril-cal-results" and len(data["recordings"]) == 2
    seq = json.loads((ROOT / "sequences/main.json").read_text())
    assert len(data["recordings"][0]["steps"]) == len(seq["steps"]) and data["total_ticks"] == seq["total_ticks"]
    assert data["merged"]["vref"]["ratio"]["valid"]
    md = (out / "main.md").read_text()
    assert "Power path 2 → 3" in md and "Vref ratio" in md
    for p in ("timing", "response", "comparisons", "ramp"):
        assert (out / f"main_{p}.png").stat().st_size > 10000


def test_setting_change_warning(seq_aux, aux_recs):
    rec = copy.deepcopy(aux_recs[0])
    t = rec["samples"]["t"]
    rec["settingChanges"] = [{"t": t[len(t) // 2], "settings": {"exposureTime": 99}}]
    a = analyze_recording(Recording(rec), seq_aux)
    assert any("camera settings changed" in w for w in a["warnings"])


def test_sequence_mismatch(seq_aux, main_recs):
    import pytest
    with pytest.raises(ValueError, match="recorded for sequence 'main'"):
        analyze_recording(Recording(main_recs[0]), seq_aux)


def test_pass_spellings():
    from anducal.io import pass_label
    assert pass_label("1x") == pass_label("short") == "1× exposure"
    assert pass_label("8x") == pass_label("long") == "8× exposure"


def test_auto_timeline_and_combined_ramp(tmp_path, main_recs, mainlow_recs):
    """without --sequence: recordings grouped by sequence and matched to their timeline (here the
    current main and mainlow, and a legacy main from before the probe and mainlow); main + mainlow
    give ramp_combined"""
    import synth
    from anducal.io import LEGACY_DIR, Recording, match_timeline
    files = []
    for i, r in enumerate(list(main_recs) + list(mainlow_recs)):
        f = tmp_path / f"rec{i}.json"
        f.write_text(json.dumps(r))
        files.append(str(f))
    out = tmp_path / "results"
    run.main(files + ["--out", str(out)])
    for n in ("main", "mainlow"):
        assert json.loads((out / f"{n}.json").read_text())["timeline"].endswith(f"sequences/{n}.json")
    comb = json.loads((out / "ramp_combined.json").read_text())
    assert [r["level"] for r in comb["ramp"]] == list(range(1, 54))
    assert "z = " in (out / "ramp_combined.md").read_text()
    # an old recording (old main timeline): matched by sequenceInfo.total_ticks, or without it by the
    # sync patterns
    legacy = LEGACY_DIR / "main_7275c40.json"
    seq_old = json.loads(legacy.read_text())
    rec = synth.make_recording(seq_old, exposure="1x", seed=4)
    assert match_timeline(Recording(rec))[0] == legacy
    del rec["sequenceInfo"]
    assert match_timeline(Recording(rec))[0] == legacy


def test_timeline_mismatch(tmp_path, main_recs):
    import pytest
    rec = copy.deepcopy(main_recs[0])
    rec["sequenceInfo"]["total_ticks"] = 15979
    f = tmp_path / "old.json"
    f.write_text(json.dumps(rec))
    with pytest.raises(ValueError, match="legacy_sequences"):
        run.main([str(f), "--sequence", str(ROOT / "sequences/main.json"), "--out", str(tmp_path)])
