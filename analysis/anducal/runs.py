"""Native app runs: a run result folder (run.json + one recording per section, docs/RUNS.md) and the
run file it was recorded with (runs/<name>.json, written by tools/sequences.py).

Every section recording is matched to its section timeline by index and name (each recording holds
exactly one section, so there is no search for the sync across the whole run); the run file is found
by name and checked by its hash.
"""

import pathlib
import re

from .io import ANALYSIS_DIR, Recording, load_json, load_sequence

RUNS_DIR = ANALYSIS_DIR.parent / "runs"          # current run files (tools/sequences.py)
LEGACY_RUNS_DIR = ANALYSIS_DIR / "legacy_runs"   # older run files, for older recordings
RESULT_FORMAT = "anduril-cal-run-result"
RUN_FORMAT = "anduril-cal-run"


def _read(path):
    try:
        return load_json(path)
    except (OSError, ValueError):
        return None


def _section_files(folder):
    """native section recordings <index>-<name>.json in a folder"""
    return sorted(f for f in pathlib.Path(folder).glob("*.json*") if re.match(r"\d+-.+\.json", f.name))


def is_run_result(path):
    """a run result folder (with run.json, or, if the app did not get to write it, with section
    recordings <index>-<name>.json) or its run.json"""
    p = pathlib.Path(path)
    if p.is_dir():
        return (p / "run.json").is_file() or bool(_section_files(p))
    if p.is_file() and p.name.lower().startswith("run.json"):
        d = _read(p)
        return isinstance(d, dict) and d.get("format") == RESULT_FORMAT
    return False


def load_run_file(path_or_dict):
    """a run file (format anduril-cal-run v1); every section timeline is checked like a sequence"""
    run = path_or_dict if isinstance(path_or_dict, dict) else load_json(path_or_dict)
    if run.get("format") != RUN_FORMAT or run.get("version") != 1:
        raise ValueError("not an anduril-cal-run v1 file")
    for i, sec in enumerate(run["sections"]):
        if sec.get("index", i) != i:
            raise ValueError(f"run file section {i}: index {sec.get('index')}")
        load_sequence(sec["timeline"])
    return run


def run_file_candidates():
    return sorted(RUNS_DIR.glob("*.json")) + sorted(LEGACY_RUNS_DIR.glob("*.json"))


def find_run_file(name, hash_=None):
    """(path, run) of the run file with this name (and hash): runs/<name>.json first, then the other
    files in runs/ and analysis/legacy_runs/"""
    cands = [RUNS_DIR / f"{name}.json"] + [p for p in run_file_candidates() if p.name != f"{name}.json"]
    seen = []
    for p in cands:
        if not p.is_file():
            continue
        d = _read(p)
        if not isinstance(d, dict) or d.get("format") != RUN_FORMAT or d.get("name") != name:
            continue
        seen.append((p, d.get("hash")))
        if hash_ is None or d.get("hash") == hash_:
            return p, load_run_file(d)
    if seen:
        raise ValueError(f"run {name!r}: no run file with hash {hash_} (found "
                         + ", ".join(f"{p} hash {h}" for p, h in seen)
                         + "): the light ran another version of the run; pass that run file with --run-file "
                           "(git history of runs/), or keep it in analysis/legacy_runs/")
    raise ValueError(f"run {name!r}: no run file in {RUNS_DIR} or {LEGACY_RUNS_DIR}")


def section_timeline(run, index, label=None):
    """the section's timeline as a sequence dict (with _path for the reports and _section)"""
    sec = run["sections"][index]
    seq = load_sequence(dict(sec["timeline"]))
    seq["_path"] = f"{label or run['name']}#sections[{index}] ({sec['name']})"
    seq["_section"] = {k: v for k, v in sec.items() if k != "timeline"}
    seq["_kicks"] = kick_table(run)
    return seq


def kick_table(run):
    """{method name: {factor, ms}} of the kick methods (run file `kicks` by method code; older run files:
    "kick" = DAC x 2 for 8 ms, docs/RUNS.md)"""
    methods = run.get("methods") or {}
    kicks = run.get("kicks")
    if kicks:
        return {name: dict(kicks[str(code)]) for name, code in methods.items() if str(code) in kicks}
    return {"kick": dict(factor=2.0, ms=8)} if "kick" in methods else {}


def load_run_result(path, run_file=None):
    """{folder, result (run.json), run (run file), run_path, sections: [{index, name, section, seq,
    file, status, notes, rec, problems}]}. Sections without a recording file have rec None (problems
    say why). run_file: a run file to use instead of the one found by name and hash."""
    p = pathlib.Path(path)
    folder = p if p.is_dir() else p.parent
    rj = folder / "run.json"
    if rj.is_file():
        result = load_json(rj)
    else:
        # no run.json (the app was stopped before writing it): the run from the recordings themselves
        entries, runinfo = [], {}
        for f in _section_files(folder):
            d = _read(f)
            if not isinstance(d, dict) or d.get("format") != "anduril-cal-recording":
                continue
            runinfo = runinfo or (d.get("run") or {})
            entries.append(dict(index=d.get("section"), name=d.get("sequence"), file=f.name, status=None,
                                notes=["(no run.json: section from the recording)"]))
        if not entries:
            raise ValueError(f"{folder}: no run.json and no section recordings")
        result = dict(format=RESULT_FORMAT, version=1, name=runinfo.get("name"), hash=runinfo.get("hash"),
                      sections=entries, _no_run_json=True)
    if result.get("format") != RESULT_FORMAT or result.get("version") != 1:
        raise ValueError(f"{rj}: not an {RESULT_FORMAT} v1 file")
    r = result.get("run")
    rd = r if isinstance(r, dict) else {}
    name = (r if isinstance(r, str) else None) or rd.get("name") or result.get("name")
    hash_ = result.get("hash") or rd.get("hash")
    problems = []
    if run_file is not None:
        run_path = pathlib.Path(run_file)
        run = load_run_file(run_path)
        if name and run.get("name") != name:
            raise ValueError(f"{rj}: run {name!r}, but the run file {run_path} is {run.get('name')!r}")
        if hash_ and run.get("hash") != hash_:
            problems.append(f"run file {run_path} has hash {run.get('hash')}, the light ran {hash_}")
    else:
        if not name:
            raise ValueError(f"{rj}: no run name")
        run_path, run = find_run_file(name, hash_)
    entries = {e.get("index"): e for e in result.get("sections") or [] if isinstance(e, dict)}
    out = []
    for i, sec in enumerate(run["sections"]):
        e = entries.get(i) or next((x for x in entries.values() if x.get("name") == sec["name"]), None) or {}
        item = dict(index=i, name=sec["name"], section=sec, seq=section_timeline(run, i, run_path.name),
                    status=e.get("status"), notes=list(e.get("notes") or []), file=None, rec=None, problems=[])
        if e.get("name") not in (None, sec["name"]):
            item["problems"].append(f"run.json names section {i} {e.get('name')!r}, the run file {sec['name']!r}")
        f = folder / e["file"] if e.get("file") else None
        if f is None or not f.is_file():
            alts = sorted(folder.glob(f"{i}-{sec['name']}.json*"))
            f = alts[0] if alts else None
        if f is None:
            item["problems"].append("no recording" + (f" (status {e.get('status')})" if e.get("status") else ""))
            out.append(item)
            continue
        item["file"] = f
        rec = Recording.load(f)
        if rec.sequence not in (None, sec["name"]):
            raise ValueError(f"{f}: recorded for section {rec.sequence!r}, run file section {i} is {sec['name']!r}")
        if rec.raw.get("section") not in (None, i):
            raise ValueError(f"{f}: section index {rec.raw.get('section')}, expected {i}")
        rh = (rec.raw.get("run") or {}).get("hash")
        if rh and rh != run.get("hash"):
            item["problems"].append(f"recording made with run hash {rh}, run file {run.get('hash')}")
        mode = (rec.camera or {}).get("mode")
        if mode and mode != sec["camera"]["mode"]:
            item["problems"].append(f"camera mode {mode}, the run file asks for {sec['camera']['mode']}")
        if (rec.raw.get("headerEndT") is not None and rec.raw.get("setupStartT") is None
                and rec.raw.get("previewStartT") is None):
            # the setup window starts tail_dark ticks after the decoded header (nominal tick rate)
            tail = run.get("protocol", {}).get("tail_dark", 24)
            rec.preview_start_t = float(rec.raw["headerEndT"]) + tail * 1000.0 / run.get("tick_hz_nominal", 64)
        item["rec"] = rec
        out.append(item)
    if result.get("_no_run_json"):
        problems.append("no run.json in the folder (the app was stopped?): run and sections taken from the recordings")
    return dict(folder=folder, result=result, run=run, run_path=run_path, name=run["name"], sections=out,
                problems=problems)
