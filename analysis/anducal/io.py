"""Loading and checking sequence timelines and recordings."""

import json
import pathlib
import re

import numpy as np

DARK, MAIN, AUX, LEVEL = 1, 2, 3, 4      # LEVEL: a ramp level of the Lume10 table (main LED; run files)
LEDS = "rgb"     # aux LED index -> camera channel of the same color
PROBE_MARGIN_MS = 1000.0   # frames this long before the app's first probe exposure switch are not used

# native app recordings (docs/RUNS.md, "Section recording")
TAIL_DARK_TICKS = 24       # the setup window starts this many ticks after the header's end (headerEndT)
TICK_HZ_NOMINAL = 64.0
EXPOSURE_SWITCH_REL = 1e-3  # a frame whose exposure x ISO differs from the previous frame's by more: dropped
CLIP_SAT = 0.001           # raw: frames with more saturated ROI pixels are clipped (dropped from measurements)


def srgb_inv(y):
    """sRGB decoding, y in 0..1 -> linear 0..1"""
    y = np.clip(np.asarray(y, dtype=float), 0.0, 1.0)
    return np.where(y <= 0.04045, y / 12.92, ((y + 0.055) / 1.055) ** 2.4)


def is_aux(name):
    """aux LED sequences: the old combined "aux" and the native per-LED sections aux-r / aux-g / aux-b"""
    return name == "aux" or str(name).startswith("aux-")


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
    if step["kind"] in (MAIN, LEVEL):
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


def _camera_results(data, t, key):
    """per-frame exposure (ms) / ISO from a separate `cameraResults` table {t, exposureMs, iso} (the
    first native prototype wrote them there), matched to the frames by the nearest time stamp"""
    cr = data.get("cameraResults")
    src = (cr or {}).get({"exposure": "exposureMs"}.get(key, key))
    if not cr or src is None or not cr.get("t"):
        return None
    tc = np.asarray(cr["t"], dtype=float)
    v = np.asarray([np.nan if x is None else x for x in src], dtype=float)
    tf = np.asarray([np.nan if x is None else x for x in t], dtype=float)
    if len(tc) < 2:
        return [float(v[0])] * len(tf)
    j = np.clip(np.searchsorted(tc, tf), 1, len(tc) - 1)
    j = np.where(np.abs(tc[j - 1] - tf) <= np.abs(tc[j] - tf), j - 1, j)
    return v[j].tolist()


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
        # native app (docs/RUNS.md): one recording per section, raw (linear) or hs (240 fps video) frames
        # with the exposure time and ISO of every frame
        self.native = data.get("source") == "native" or "linear" in data
        self.linear = bool(data.get("linear"))
        self.camera = data.get("camera") or {}
        self.mode = self.camera.get("mode") or ("raw" if self.linear else None)
        keys = ["t", "r", "g", "b", "sat"]
        if self.native:
            keys += ["exposure", "iso"]
        cols = {}
        for k in keys:
            src = s.get({"exposure": "exposureMs"}.get(k, k))
            if src is None and k in ("exposure", "iso"):
                src = _camera_results(data, s["t"], k)
            if src is None and k == "sat" and self.native:
                src = [0.0] * len(s["t"])
            cols[k] = np.asarray([np.nan if v is None else v for v in src], dtype=float)
        if self.native and np.isfinite(cols["exposure"]).any():
            # sensor time stamps mark the start of the exposure: use its middle (like the light integral)
            cols["t"] = cols["t"] + np.nan_to_num(cols["exposure"], nan=0.0) / 2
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
            for k in keys:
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
        self.measure_frames = self.locked
        if self.native:
            self._native_frames(data)

    def _native_frames(self, data):
        """native app: the setup window from the decoded header, exposure switch and clipped frames.
        raw (linear): values are divided by exposure x ISO / 100, so frames with other exposures are
        comparable: every frame is used except the first one after an exposure change (switch frames)
        and, for measurements, clipped ones. hs: AE locked at exposureLockedT (the base rules above)."""
        self.run = data.get("run") or {}
        self.section = data.get("section")
        self.header_end_t = data.get("headerEndT")          # (ms from the first frame: usually negative)
        self.setup_start_t = data.get("setupStartT")        # the app's estimate of the setup window start
        self.tick_hz_app = data.get("tickHz")
        self.end_sync_t = data.get("endSyncT")
        self.exposure_plan = data.get("exposurePlan") or {}
        self.exposure_changes = [c for c in data.get("exposureChanges") or [] if isinstance(c, dict)]
        if self.preview_start_t is None and self.setup_start_t is not None:
            self.preview_start_t = float(self.setup_start_t)
        if self.preview_start_t is None and self.header_end_t is not None:
            self.preview_start_t = float(self.header_end_t) + TAIL_DARK_TICKS * 1000.0 / TICK_HZ_NOMINAL
        if self.exposure_changes:
            reasons = {}
            for c in self.exposure_changes:
                reasons[c.get("reason", "?")] = reasons.get(c.get("reason", "?"), 0) + 1
            self.notes.append("exposure changes in the body: " + ", ".join(f"{n} {k}" for k, n in reasons.items()))
            clips = [c for c in self.exposure_changes if c.get("reason") == "clip"]
            if clips:
                self.notes.append(f"{len(clips)} exposure changes after clipping (groups "
                                  f"{sorted({c.get('group') for c in clips if c.get('group') is not None})}): "
                                  "steps of one group then have two exposure settings")
        if self.exposure_plan.get("isoPerGroup") or self.camera.get("isoPerGroup"):
            gl = self.exposure_plan.get("groups") or []
            self.notes.append("exposure plan: ISO per exposure group"
                              + (": " + ", ".join(f"g{g.get('group')} {g.get('exposureMs', 0):.3g} ms ISO {g.get('iso')}"
                                                  for g in gl if isinstance(g, dict)) if gl else ""))
        fps = self.camera.get("fps")
        if fps and abs(1000.0 / fps - self.frame_ms) > 0.25 * self.frame_ms:
            self.notes.append(f"frame interval {self.frame_ms:.2f} ms, camera fps {fps}")
        p = self.exposure * np.where(np.isfinite(self.iso), self.iso, 100.0) / 100.0
        self.exposure_iso = p
        self.switch = np.zeros(len(self.t), bool)
        if np.isfinite(p).any():
            prev = np.concatenate([[p[0]], p[:-1]])
            self.switch = np.abs(p / prev - 1) > EXPOSURE_SWITCH_REL
            self.switch &= np.isfinite(p) & np.isfinite(prev)
        n_exp = len(np.unique(np.round(p[np.isfinite(p)], 4)))
        self.clipped = (self.sat > CLIP_SAT) if self.linear else np.zeros(len(self.t), bool)
        if self.linear:
            # exposure-normalized: frames before the app's lock are usable too
            self.t_lock = None
            self.locked = np.ones(len(self.t), bool)
            self.timing_frames = ~self.switch
            self.measure_frames = ~self.switch & ~self.clipped
            self.notes = [n for n in self.notes if not n.startswith("exposure locked at")]
            self.notes.append(f"raw (linear, divided by exposure x ISO / 100): {n_exp} exposure settings, "
                              f"{int(self.switch.sum())} frames right after an exposure change and "
                              f"{int(self.clipped.sum())} clipped frames (> {100 * CLIP_SAT:g} % saturated "
                              "pixels) not used for measurements")
            if not np.isfinite(p).any():
                self.warnings.append("raw recording without exposureMs / iso per frame")
        else:
            self.timing_frames = self.timing_frames & ~self.switch
            self.measure_frames = self.locked & ~self.switch
            # (the first frames with the locked settings follow the lock: not counted)
            late = self.locked if self.t_lock is None else self.t > self.t_lock + 3 * self.frame_ms
            n_late = int(self.switch[late].sum())
            if n_late:
                self.warnings.append(f"{n_late} exposure changes after the lock")

    def light(self, name):
        """approximately linear light: raw recordings as recorded (already linear); hs (gamma-encoded
        0..255 video) through the sRGB decoding curve, in units of 255 = white (an assumption: the
        phone's video tone curve is not known exactly; relative values within a few % only);
        older recordings: the camera values"""
        if self.mode == "hs" and not self.linear:
            if name in ("sum", "luma"):
                w = (1, 1, 1) if name == "sum" else (0.2126, 0.7152, 0.0722)
                return sum(k * self.light(c) for k, c in zip(w, "rgb"))
            return 255.0 * srgb_inv(self.channel(name) / 255.0)
        return self.channel(name)

    def timing_signals(self, channel="sum"):
        """(signal for the coarse sync, signal for the fine fit). Older recordings: the camera values
        for both. Native: linear light scaled to ~200 at the bright end (fine fit: the half-way
        crossing is exact in linear light) and its logarithm for the coarse sync (a threshold between
        dark and the setup window that does not depend on the brightest step)"""
        v = self.channel(channel)
        if not self.native:
            return v, v
        lin = self.light(channel)
        sel = self.timing_frames if self.timing_frames.sum() > 100 else np.ones(len(lin), bool)
        hi = float(np.percentile(lin[sel], 99.5))
        if not hi > 0:
            return lin, lin
        fine = 200.0 * lin / hi
        eps = 1e-3 * hi
        coarse = 40.0 * np.log10(1.0 + np.clip(lin, 0, None) / eps)
        return coarse, fine

    def boundary_options(self):
        """options for the fine timing fit (timing.boundary_observations): native recordings use a
        contrast relative to the step level (exposure groups span decades) and no steps shorter than
        4 ticks (continuous ramps)"""
        return dict(rel_contrast=0.05, min_ticks=4) if self.native else {}

    def frame_exposure(self):
        """exposure time per frame (ms; native recordings), else None"""
        e = getattr(self, "exposure", None)
        if e is None or not np.isfinite(e).any():
            return None
        return np.where(np.isfinite(e), e, np.nanmedian(e))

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
