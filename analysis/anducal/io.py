"""Loading and checking sequence timelines and recordings."""

import json
import pathlib
import re

import numpy as np

DARK, MAIN, AUX = 1, 2, 3
LEDS = "rgb"     # aux LED index -> camera channel of the same color
PROBE_MARGIN_MS = 1000.0   # frames this long before the app's first probe exposure switch are not used


def aux_led(step):
    """index of the one aux LED a step drives (CUR > 0), None if none or several"""
    on = [i for i, c in enumerate(step.get("cur") or []) if c > 0]
    return on[0] if len(on) == 1 else None


def pass_label(kind):
    """the app's pass field: "1x" / "8x" (older files: "short" / "long") -> "1× exposure" / "8× exposure" """
    if not kind:
        return None
    k = str(kind).strip().lower()
    k = {"short": "1x", "long": "8x"}.get(k, k)
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*[x×]", k)
    return f"{m.group(1)}× exposure" if m else str(kind)


def is_probe(step):
    """steps of the probe section after the start sync (the app checks the setup there and switches
    the exposure for the dim probe steps): never used for measurements, timing or dark levels"""
    return step.get("block") == "probe" or str(step.get("tag", "")).startswith("probe")


def step_channel(step, default):
    """camera channel that measures a step: aux steps driving one LED use the camera channel of that
    color (derived from CUR, not from block names); main steps use `default`; DARK steps: None"""
    if step["kind"] == AUX:
        led = aux_led(step)
        return LEDS[led] if led is not None else default
    if step["kind"] == MAIN:
        return default
    return None


def load_json(path):
    """by content, not by extension (the app may share recordings as <name>.json.txt)"""
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8-sig"))


def recording_name(path):
    """file name without .json / .txt suffixes"""
    name = pathlib.Path(path).name
    for suf in (".txt", ".json"):
        if name.lower().endswith(suf):
            name = name[: -len(suf)]
    return name


def load_sequence(path_or_dict):
    seq = path_or_dict if isinstance(path_or_dict, dict) else load_json(path_or_dict)
    if seq.get("format") != "anduril-cal-sequence" or seq.get("version") != 1:
        raise ValueError("not an anduril-cal-sequence v1 file")
    t = 0
    for i, st in enumerate(seq["steps"]):
        if st["index"] != i or st["start_tick"] != t:
            raise ValueError(f"sequence step {i}: index / start_tick inconsistent")
        t += st["ticks"]
    if t != seq["total_ticks"]:
        raise ValueError("sequence total_ticks inconsistent")
    return seq


class Recording:
    """Frame samples of one recording, sorted by time. Times in ms."""

    def __init__(self, data, name="recording"):
        if data.get("format") != "anduril-cal-recording" or data.get("version") != 1:
            raise ValueError(f"{name}: not an anduril-cal-recording v1 file")
        if data.get("timeUnit", "ms") != "ms":
            raise ValueError(f"{name}: timeUnit {data.get('timeUnit')} not supported")
        self.raw = data
        self.name = name
        self.label = data.get("label") or name
        self.warnings = []
        self.notes = []
        s = data["samples"]
        cols = {k: np.asarray([np.nan if v is None else v for v in s[k]], dtype=float)
                for k in ("t", "r", "g", "b", "sat")}
        ok = np.isfinite(cols["t"]) & np.isfinite(cols["r"]) & np.isfinite(cols["g"]) & np.isfinite(cols["b"])
        if (~ok).any():
            self.warnings.append(f"{(~ok).sum()} samples with missing values dropped")
        order = np.argsort(cols["t"][ok], kind="stable")
        for k, v in cols.items():
            setattr(self, k, v[ok][order])
        self.sat = np.nan_to_num(self.sat, nan=0.0)
        # duplicate time stamps would break interpolation
        keep = np.concatenate([[True], np.diff(self.t) > 0])
        if (~keep).any():
            self.warnings.append(f"{(~keep).sum()} samples with duplicate time stamps dropped")
            for k in ("t", "r", "g", "b", "sat"):
                setattr(self, k, getattr(self, k)[keep])
        if len(self.t) < 100:
            raise ValueError(f"{name}: only {len(self.t)} samples")
        dt = np.diff(self.t)
        self.frame_ms = float(np.median(dt))
        gaps = int((dt > 1.5 * self.frame_ms).sum())
        if gaps:
            msg = f"{gaps} gaps longer than 1.5 frame intervals (dropped frames)"
            (self.warnings if gaps > 0.05 * len(dt) else self.notes).append(msg)
        self.settings_start = data.get("settingsStart") or {}
        self.settings_end = data.get("settingsEnd") or {}
        self.setting_changes = data.get("settingChanges") or []

        # app v4 pass metadata (all optional)
        self.sequence = data.get("sequence")
        self.pass_kind = data.get("pass")
        self.exposure_factor = data.get("exposureFactor")
        self.preview_start_t = data.get("previewStartT")
        self.app_channel = data.get("channel")
        self.locked_settings = data.get("lockedSettings") or {}
        self.ae_log = data.get("aeLog") or []
        self.stop_reason = data.get("stopReason")
        self.sequence_info = data.get("sequenceInfo") or {}
        self.expected_stop_t = data.get("expectedStopT")
        self.exposure_locked_t = data.get("exposureLockedT")
        self.pass_kind = pass_label(self.pass_kind)
        if self.pass_kind and self.pass_kind not in self.label:
            self.label = f"{self.label} ({self.pass_kind})"
        # the app runs its own auto exposure during the preview and locks the camera afterwards; newer
        # sequences have a probe section after the start sync, where the app switches the 1x pass to
        # 8x exposure for the dim probe steps and back (aeLog phase "probe"), and exposureLockedT marks
        # the final lock after it. Frames before the lock (the last auto exposure / probe entry, or
        # exposureLockedT if later) have a different exposure: not used for timing or measurements.
        ts = [e.get("t") for e in self.ae_log if isinstance(e, dict) and e.get("t") is not None]
        self.probe_log = [e for e in self.ae_log if isinstance(e, dict) and e.get("phase") == "probe"]
        if self.exposure_locked_t is not None:
            ts.append(self.exposure_locked_t)
        self.t_lock = float(max(ts)) if ts else None
        self.locked = self.t > self.t_lock if self.t_lock is not None else np.ones(len(self.t), bool)
        # timing only needs the step boundaries, which do not depend on the exposure as long as it is
        # constant around them: also the frames between the auto exposure lock and the first probe
        # switch (the start sync; the app returns to the same exposure after the probe). Without probe
        # entries in aeLog but with exposureLockedT, only frames after it.
        ae_ts = [e["t"] for e in self.ae_log if isinstance(e, dict) and e.get("t") is not None
                 and e.get("phase") != "probe"]
        # (app v8: t = first settled frame after the switch, requestT = when it was asked for)
        probe_ts = [x for e in self.probe_log for x in (e.get("requestT"), e.get("t")) if x is not None]
        self.timing_frames = self.locked.copy()
        if self.t_lock is not None and probe_ts and ae_ts:
            t_ae = max(ae_ts)
            self.timing_frames |= (self.t > t_ae) & (self.t < min(probe_ts) - PROBE_MARGIN_MS)
        if self.t_lock is not None:
            what = "auto exposure" + (f", {len(self.probe_log)} probe exposure changes" if self.probe_log else "")
            self.notes.append(f"exposure locked at t = {self.t_lock:.0f} ms"
                              + (" (exposureLockedT)" if self.exposure_locked_t is not None
                                 and self.t_lock == self.exposure_locked_t else "")
                              + f"; {int((~self.locked).sum())} earlier frames ({what}) are not used")
        pr = data.get("probe")
        if isinstance(pr, dict) and pr.get("evaluated") and pr.get("ok") is False:
            self.warnings.append("the app's setup check (probe) failed: the app marks this recording as not usable")
        if data.get("aeConverged") is False:
            self.warnings.append("the app's auto exposure did not converge (aeConverged = false)")
        if self.stop_reason not in (None, "complete"):
            self.notes.append(f"recording stopped: {self.stop_reason}")
        for n in data.get("notes") or []:
            self.notes.append(f"app: {n}")

    @classmethod
    def load(cls, path):
        return cls(load_json(path), name=recording_name(path))

    def channel(self, name):
        if name == "luma":   # Rec. 709 weights on the sRGB values (monotone, not linear light)
            return 0.2126 * self.r + 0.7152 * self.g + 0.0722 * self.b
        if name == "max":
            return np.maximum(np.maximum(self.r, self.g), self.b)
        if name == "sum":
            return self.r + self.g + self.b
        return getattr(self, name)

    def check_settings(self, t_from, t_to, t_measure_start=None):
        """(warnings, notes) about camera setting changes during [t_from, t_to] (ms); changes before
        the exposure lock (the app's auto exposure and probe) are expected. t_measure_start: start of
        the first measurement step (after the preview, start sync and probe)"""
        warn, notes = [], []
        n_before, n_outside = 0, 0
        for ch in self.setting_changes:
            t = ch.get("t")
            if t is not None and self.t_lock is not None and t <= self.t_lock:
                n_before += 1
            elif t is None or t_from - 1000 <= t <= t_to + 1000:
                warn.append(f"camera settings changed during the run (t = {t}): {ch.get('settings')}")
            else:
                n_outside += 1
        if n_before:
            notes.append(f"{n_before} camera setting changes before the exposure lock (auto exposure)")
        if n_outside:
            notes.append(f"{n_outside} camera setting changes outside the run (ignored)")
        ref = self.locked_settings or self.settings_start
        if ref and self.settings_end:
            keys = (set(ref) & set(self.settings_end)) - {"focusWbLock"}
            diff = {k for k in keys if ref.get(k) != self.settings_end.get(k)}
            if diff:
                warn.append(f"camera settings differ between {'lock' if self.locked_settings else 'start'} "
                            f"and end: {sorted(diff)}")
        if self.t_lock is not None and t_measure_start is not None and self.t_lock > t_measure_start:
            warn.append(f"the exposure was locked {(self.t_lock - t_measure_start) / 1000:.1f} s after the start "
                        "of the first measurement step: steps before the lock have no usable frames")
        return warn, notes


# ---------------- which timeline a recording belongs to ----------------

ANALYSIS_DIR = pathlib.Path(__file__).resolve().parents[1]
LEGACY_DIR = ANALYSIS_DIR / "legacy_sequences"     # older sequences (git history), for older recordings


def timeline_candidates():
    """current sequences (repository sequences/*.json) first, then the legacy ones"""
    cur = sorted((ANALYSIS_DIR.parent / "sequences").glob("*.json"))
    return cur + sorted(LEGACY_DIR.glob("*.json"))


def measurement_start_tick(seq):
    """start tick of the first step after the preview, start sync and probe"""
    for s in seq["steps"]:
        if not (s["block"] == "preview" or s["block"].startswith("sync") or is_probe(s)):
            return s["start_tick"]
    return 0


def timeline_mismatch(rec, seq):
    """None if the recording may belong to this timeline, else the reason"""
    if rec.sequence and rec.sequence != seq["name"]:
        return f"recorded for sequence {rec.sequence!r}, not {seq['name']!r}"
    tt = rec.sequence_info.get("total_ticks")
    if tt is not None and int(tt) != seq["total_ticks"]:
        return (f"recorded with a {seq['name']} timeline of {tt} ticks, this one has {seq['total_ticks']} "
                "(an older or newer sequence: omit --sequence to pick the matching one, older ones are in "
                "analysis/legacy_sequences/)")
    return None


def match_timeline(rec, candidates=None):
    """(path, sequence) of the timeline a recording was made with: the recording's sequence name and
    sequenceInfo.total_ticks (app v7); if that is missing or ambiguous, the candidate whose start and
    end sync match the recording best"""
    cands = []
    for p in candidates or timeline_candidates():
        try:
            seq = load_sequence(p)
        except (ValueError, KeyError, json.JSONDecodeError):
            continue
        if timeline_mismatch(rec, seq) is None:
            cands.append((p, seq))
    if not cands:
        raise ValueError(f"{rec.name}: no sequence timeline matches (sequence {rec.sequence!r}, "
                         f"total_ticks {rec.sequence_info.get('total_ticks')})")
    if len(cands) == 1 or rec.sequence_info.get("total_ticks") is not None:
        return cands[0]
    from .timing import coarse_sync      # by the sync patterns
    best = None
    for p, seq in cands:
        try:
            _, info = coarse_sync(rec.t, rec.channel("sum"), seq)
        except ValueError:
            continue
        score = min(info["start_score"], info["end_score"])
        if best is None or score > best[0]:
            best = (score, p, seq)
    if best is None:
        raise ValueError(f"{rec.name}: the sync of no candidate timeline was found")
    return best[1], best[2]
