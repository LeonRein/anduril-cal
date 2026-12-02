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
    assert len(data["recordings"][0]["steps"]) == 781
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
