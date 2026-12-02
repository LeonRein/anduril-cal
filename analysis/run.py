#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=1.26", "matplotlib>=3.8"]
# ///
"""
Analyze anduril-cal recordings.

  uv run analysis/run.py data/*.json --out results/
  uv run analysis/run.py REC.json [REC2.json ...] --sequence sequences/aux.json --out results/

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

from anducal.io import Recording, load_sequence, match_timeline, timeline_mismatch  # noqa: E402
from anducal.measure import analyze_recording  # noqa: E402
from anducal.merge import combine_ramps, merge  # noqa: E402
from anducal.report import write_all, write_combined_ramp  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recordings", nargs="+",
                    help="recording files from the app (.json or .json.txt; read by content)")
    ap.add_argument("--sequence", help="sequence timeline for all recordings (default: per recording, the "
                                       "matching one of sequences/*.json and analysis/legacy_sequences/*.json)")
    ap.add_argument("--out", default="results", help="output folder (default: results)")
    ap.add_argument("--name", help="output base name (default: the sequence name; only with one sequence)")
    ap.add_argument("--channel", choices=["g", "r", "b", "luma", "max"], default=None,
                    help="camera channel for the main LED (default: the recording's channel if r/g/b, "
                         "else g); aux steps always use the channel of their LED's color")
    ap.add_argument("--no-drift", action="store_true", help="assume a constant tick rate (no linear drift)")
    a = ap.parse_args(argv)

    groups = group_recordings(a.recordings, a.sequence)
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


if __name__ == "__main__":
    main()
