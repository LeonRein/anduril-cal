#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=1.26", "matplotlib>=3.8"]
# ///
"""
Analyze anduril-cal recordings of one measurement sequence.

  uv run analysis/run.py REC.json [REC2.json ...] --sequence sequences/aux.json --out results/

Each recording is analyzed on its own (sync and timing, step means, camera response from the ruler
steps, results); with several recordings of the same sequence (e.g. short and long exposure) the
results are merged. Writes results/<name>.json, results/<name>.md and PNG plots.
Recordings may be .json or .json.txt (the app shares them as text when .json is refused).
"""

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from anducal.io import Recording, load_sequence  # noqa: E402
from anducal.measure import analyze_recording  # noqa: E402
from anducal.merge import merge  # noqa: E402
from anducal.report import write_all  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recordings", nargs="+",
                    help="recording files from the app (.json or .json.txt; read by content)")
    ap.add_argument("--sequence", required=True, help="sequence timeline (sequences/aux.json or main.json)")
    ap.add_argument("--out", default="results", help="output folder (default: results)")
    ap.add_argument("--name", help="output base name (default: the sequence name)")
    ap.add_argument("--channel", choices=["g", "r", "b", "luma", "max"], default=None,
                    help="camera channel for the main LED (default: the recording's channel if r/g/b, "
                         "else g); aux steps always use the channel of their LED's color")
    ap.add_argument("--no-drift", action="store_true", help="assume a constant tick rate (no linear drift)")
    a = ap.parse_args(argv)

    seq, analyses, merged = analyze_files(a.recordings, a.sequence, a.channel, not a.no_drift, verbose=True)
    for p in write_all(seq, analyses, a.recordings, merged, a.out, a.name or seq["name"]):
        print(f"wrote {p}")


def analyze_files(files, sequence, channel=None, drift=True, verbose=False):
    """the whole analysis without the output files: (sequence, per-recording analyses, merged)"""
    seq = load_sequence(sequence)
    analyses = []
    for f in files:
        rec = Recording.load(f)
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
