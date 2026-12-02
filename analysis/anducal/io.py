"""Loading and checking sequence timelines and recordings."""

import json
import pathlib

import numpy as np

DARK, MAIN, AUX = 1, 2, 3


def load_json(path):
    return json.loads(pathlib.Path(path).read_text())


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

    @classmethod
    def load(cls, path):
        return cls(load_json(path), name=pathlib.Path(path).stem)

    def channel(self, name):
        if name == "luma":   # Rec. 709 weights on the sRGB values (monotone, not linear light)
            return 0.2126 * self.r + 0.7152 * self.g + 0.0722 * self.b
        return getattr(self, name)

    def check_settings(self, t_from, t_to):
        """warnings about camera setting changes during [t_from, t_to] (ms)"""
        out = []
        for ch in self.setting_changes:
            t = ch.get("t")
            if t is None or t_from - 1000 <= t <= t_to + 1000:
                out.append(f"camera settings changed during the run (t = {t}): {ch.get('settings')}")
        if not out and self.setting_changes:
            out.append(f"{len(self.setting_changes)} camera setting changes outside the run (ignored)")
        if self.settings_start and self.settings_end:
            diff = {k for k in set(self.settings_start) | set(self.settings_end)
                    if self.settings_start.get(k) != self.settings_end.get(k)}
            if diff:
                out.append(f"camera settings differ between start and end: {sorted(diff)}")
        return out
