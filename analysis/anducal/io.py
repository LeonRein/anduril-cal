"""Loading and checking sequence timelines and recordings."""

import json
import pathlib
import re

import numpy as np

DARK, MAIN, AUX = 1, 2, 3
LEDS = "rgb"     # aux LED index -> camera channel of the same color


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
        self.pass_kind = pass_label(self.pass_kind)
        if self.pass_kind and self.pass_kind not in self.label:
            self.label = f"{self.label} ({self.pass_kind})"
        # the app runs its own auto exposure during the preview and locks the camera afterwards:
        # frames before the last auto-exposure measurement have a changing exposure
        ts = [e.get("t") for e in self.ae_log if isinstance(e, dict) and e.get("t") is not None]
        self.t_lock = float(max(ts)) if ts else None
        self.locked = self.t > self.t_lock if self.t_lock is not None else np.ones(len(self.t), bool)
        if self.t_lock is not None:
            self.notes.append(f"exposure locked at t = {self.t_lock:.0f} ms; {int((~self.locked).sum())} "
                              "earlier frames (auto exposure) are not used for measurements")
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

    def check_settings(self, t_from, t_to, t_preview_end=None):
        """(warnings, notes) about camera setting changes during [t_from, t_to] (ms); changes before
        the exposure lock (the app's auto exposure) are expected"""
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
        if self.t_lock is not None and t_preview_end is not None and self.t_lock > t_preview_end:
            warn.append(f"the exposure was locked {(self.t_lock - t_preview_end) / 1000:.1f} s after the end of "
                        "the preview: steps before the lock have no usable frames")
        return warn, notes
