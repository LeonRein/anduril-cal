#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=1.26", "matplotlib>=3.8"]
# ///
"""
Analyze anduril-cal recordings.

  uv run analysis/run.py data/*.json --out results/
  uv run analysis/run.py REC.json [REC2.json ...] --sequence sequences/aux.json --out results/
  uv run analysis/run.py RUN_FOLDER [RUN_FOLDER ...] [--run-file runs/switch.json] --out results/

Native app runs (docs/RUNS.md): a run result folder (with run.json, or the run.json itself) holds
one recording per section. Its run file is runs/<name>.json (checked by hash; --run-file for another
one), every recording is matched to its section by index and name. Calibration sections (aux, main,
mainlow, selftest-raw, ...) are analyzed like the old recordings (one recording per section, no 1x / 8x
merge; raw sections have an identity camera response), sections with switch / ramp blocks by
anducal/dips.py: <out>/<run name>.json / .md and plots.

Recordings are grouped by sequence (the app's `sequence` field) and matched to their timeline: the
current sequences/*.json or an older one in analysis/legacy_sequences/ (by the recording's
sequenceInfo.total_ticks, else by the best sync match); --sequence forces one timeline for all.
Each recording is analyzed on its own (sync and timing, step means, camera response from the ruler
steps, results); several recordings of the same sequence (the 1x and 8x passes) are merged. Writes
<out>/<name>.json, <name>.md and PNG plots per sequence, and with both main and mainlow (or an older
main) <out>/ramp_combined.json / .md: the whole ramp 1-53 from all of them.
Recordings may be .json or .json.txt (the app shares them as text when .json is refused).
"""

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from anducal.balance import analyze_balance_section, is_balance_section  # noqa: E402
from anducal.dips import analyze_switch_section, is_switch_section  # noqa: E402
from anducal.io import Recording, load_sequence, match_timeline, timeline_mismatch  # noqa: E402
from anducal.measure import analyze_recording  # noqa: E402
from anducal.merge import combine_aux_run, combine_ramps, merge  # noqa: E402
from anducal.report import (write_all, write_aux_run, write_balance, write_combined_ramp,  # noqa: E402
                            write_switch, write_white)
from anducal.white import analyze_white_section, is_white_section  # noqa: E402
from anducal.runs import is_run_result, load_run_result  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recordings", nargs="+",
                    help="recording files from the app (.json or .json.txt; read by content), or run result "
                         "folders of the native app (with run.json)")
    ap.add_argument("--run-file", help="run file for the run result folder(s) (default: runs/<name>.json with the "
                                       "hash the light ran, or analysis/legacy_runs/)")
    ap.add_argument("--sequence", help="sequence timeline for all recordings (default: per recording, the "
                                       "matching one of sequences/*.json and analysis/legacy_sequences/*.json)")
    ap.add_argument("--out", default="results", help="output folder (default: results)")
    ap.add_argument("--name", help="output base name (default: the sequence name; only with one sequence)")
    ap.add_argument("--channel", choices=["g", "r", "b", "luma", "max"], default=None,
                    help="camera channel for the main LED (default: the recording's channel if r/g/b, "
                         "else g); aux steps always use the channel of their LED's color")
    ap.add_argument("--no-drift", action="store_true", help="assume a constant tick rate (no linear drift)")
    a = ap.parse_args(argv)

    folders = [f for f in a.recordings if is_run_result(f)]
    files = [f for f in a.recordings if f not in folders]
    for folder in folders:
        res = analyze_run(folder, a.run_file, a.channel, not a.no_drift, verbose=True)
        for p in write_run(res, a.out, a.name):
            print(f"wrote {p}")
    if not files:
        return
    groups = group_recordings(files, a.sequence)
    if a.name and len(groups) > 1:
        ap.error("--name needs recordings of one sequence")
    merged_by_name = {}
    for seq_path, files in groups.items():
        print(f"{load_sequence(seq_path)['name']}: timeline {seq_path}, {len(files)} recording(s)")
        seq, analyses, merged = analyze_files(files, seq_path, a.channel, not a.no_drift, verbose=True)
        merged_by_name[seq["name"]] = merged
        for p in write_all(seq, analyses, files, merged, a.out, a.name or seq["name"]):
            print(f"wrote {p}")
    ramps = {k: merged_by_name[k] for k in ("mainlow", "main") if k in merged_by_name}
    if ramps:
        for p in write_combined_ramp(combine_ramps(ramps), a.out):
            print(f"wrote {p}")


def _rel(p):
    p = pathlib.Path(p).resolve()
    try:
        return str(p.relative_to(pathlib.Path.cwd()))
    except ValueError:
        return str(p)


def group_recordings(files, sequence=None):
    """{timeline path: [recording files]}"""
    groups = {}
    for f in files:
        if sequence:
            path = sequence
        else:
            path, _ = match_timeline(Recording.load(f))
        groups.setdefault(_rel(path), []).append(f)
    return groups


def analyze_files(files, sequence, channel=None, drift=True, verbose=False):
    """the whole analysis without the output files: (sequence, per-recording analyses, merged)"""
    seq = load_sequence(sequence)
    seq["_path"] = _rel(sequence) if not isinstance(sequence, dict) else None
    analyses = []
    for f in files:
        rec = Recording.load(f)
        bad = timeline_mismatch(rec, seq)
        if bad:
            raise ValueError(f"{f}: {bad}")
        an = analyze_recording(rec, seq, channel=channel, quadratic=drift)
        if verbose:
            t = an["timing"]
            print(f"{f}: tick rate {t['rate_hz']:.4f} Hz ({t['rate_start_hz']:.4f} -> {t['rate_end_hz']:.4f}), "
                  f"timing rms {t.get('residual_rms_ms', float('nan')):.1f} ms, "
                  f"{an['n_saturated_steps']} saturated steps")
            for w in an["warnings"]:
                print(f"  warning: {w}")
        analyses.append(an)
    return seq, analyses, merge(seq, analyses)


def analyze_run(folder, run_file=None, channel=None, drift=True, verbose=False):
    """a native run result folder: {name, run, folder, calibration: {section: (seq, [analysis], merged,
    [file])}, switch: [(analysis, file)], skipped: [(section, reason)], problems}"""
    rr = load_run_result(folder, run_file)
    out = dict(name=rr["name"], run=rr["run"], run_path=str(rr["run_path"]), folder=str(rr["folder"]),
               calibration={}, switch=[], balance=[], white=[], skipped=[], problems=list(rr["problems"]))
    if verbose:
        print(f"run {rr['name']} (hash {rr['run']['hash']}, {rr['run_path']}): {rr['folder']}")
        for p in rr["problems"]:
            print(f"  warning: {p}")
    for item in rr["sections"]:
        seq, rec = item["seq"], item["rec"]
        for p in item["problems"]:
            out["problems"].append(f"section {item['index']} {item['name']}: {p}")
            if verbose:
                print(f"  section {item['index']} {item['name']}: {p}")
        if rec is None:
            out["skipped"].append((item["name"], "; ".join(item["problems"])))
            continue
        for n in item["notes"]:
            rec.notes.append(f"run.json: {n}")
        if item.get("status") not in (None, "complete", "ok"):
            rec.warnings.append(f"run.json status {item['status']!r}")
        try:
            if is_switch_section(seq):
                an = analyze_switch_section(rec, seq, channel=channel, quadratic=drift)
                out["switch"].append((an, item["file"]))
                if verbose:
                    t = an["timing"]
                    nd = sum(r["n_dip"] for r in an["summary"])
                    print(f"  {item['name']}: {an['mode']} {an['fps']:.0f} fps, tick rate {t['rate_hz']:.4f} Hz, "
                          f"timing rms {t.get('residual_rms_ms', float('nan')):.2f} ms, {len(an['transitions'])} "
                          f"transitions, {nd} dips")
            elif is_white_section(seq):
                facts = rec.raw.get("cameraFacts") or rr["result"].get("cameraFacts")
                an = analyze_white_section(rec, seq, facts=facts, quadratic=drift)
                out["white"].append((an, item["file"]))
                if verbose:
                    print(f"  {item['name']}: aux white" + ("" if an["camera_facts"] else " (no cameraFacts)"))
            elif is_balance_section(seq):
                facts = rec.raw.get("cameraFacts") or rr["result"].get("cameraFacts")
                an = analyze_balance_section(rec, seq, facts=facts, quadratic=drift)
                out["balance"].append((an, item["file"]))
                if verbose:
                    print(f"  {item['name']}: colour balance, {len(an['blocks'])} blocks"
                          + ("" if an["camera_facts"] else " (no cameraFacts: camera RGB only)"))
            else:
                an = analyze_recording(rec, seq, channel=channel, quadratic=drift)
                out["calibration"][item["name"]] = (seq, [an], merge(seq, [an]), [item["file"]])
                if verbose:
                    t = an["timing"]
                    print(f"  {item['name']}: tick rate {t['rate_hz']:.4f} Hz, timing rms "
                          f"{t.get('residual_rms_ms', float('nan')):.1f} ms, {an['n_saturated_steps']} saturated steps")
            if verbose:
                for w in an["warnings"]:
                    print(f"    warning: {w}")
        except ValueError as e:
            out["skipped"].append((item["name"], str(e)))
            out["problems"].append(f"section {item['index']} {item['name']}: not analyzed: {e}")
            if verbose:
                print(f"  {item['name']}: not analyzed: {e}")
    aux = {k: (v[1], v[2]) for k, v in out["calibration"].items() if k.startswith("aux-")}
    if aux:      # native aux run: one section per LED, combined across colors
        out["aux_combined"] = combine_aux_run(aux)
    return out


def write_run(res, out, name=None):
    """results of analyze_run: per calibration section <out>/<section>.json / .md / plots (as for older
    recordings), ramp_combined with main and mainlow, <out>/<run name>.json / .md for switch sections"""
    written = []
    merged_by_name = {}
    for sec, (seq, analyses, merged, files) in res["calibration"].items():
        merged_by_name[sec] = merged
        written += write_all(seq, analyses, files, merged, out, sec)
    ramps = {k: merged_by_name[k] for k in ("mainlow", "main") if k in merged_by_name}
    if ramps:
        written += write_combined_ramp(combine_ramps(ramps), out)
    if res.get("aux_combined"):
        written += write_aux_run(res["aux_combined"], out)
    for an, f in res.get("balance", []):
        written += write_balance(an, out, name=f"{res['name']}_balance" if res["name"] != "aux" else "aux_balance",
                                 file=f)
    for an, f in res.get("white", []):
        written += write_white(an, out, file=f)
    if res["switch"]:
        info = dict(name=res["name"], hash=res["run"]["hash"], run_file=res["run_path"], folder=res["folder"],
                    problems=res["problems"], skipped=res["skipped"])
        written += write_switch(name or res["name"], [a for a, _ in res["switch"]], out,
                                [f for _, f in res["switch"]], run_info=info)
    return written


if __name__ == "__main__":
    main()
