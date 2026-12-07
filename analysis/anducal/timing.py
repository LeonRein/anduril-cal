"""Find the sequence in a recording: start time, MCU tick rate and its drift.

1. Coarse: binarize the signal (bright / dark), cross-correlate the predicted on/off template of the
   start sync (end of the dark start wait if the sequence has one, preview, dark, 3 flashes, dark)
   over a grid of tick rates (+-6 %), then the
   end sync (dark gap, 2 flashes, dark) near its predicted position. Start and end give rate and offset.
2. Fine: at every step boundary with enough contrast, the time where the signal crosses half way
   between the two step levels is an observation (tick, time). A robust quadratic fit
   t(tick) = c0 + c1 u + c2 u^2 (u = tick / total_ticks) allows a linear drift of the tick rate.
   Repeated a few times, with step means from the current model. Only frames after the app's
   exposure lock are used here (before it: auto exposure, and in newer sequences the probe section,
   where the app switches the exposure); boundaries next to probe steps are never used. The fitted
   region grows from the first locked step and from the end.
"""

import numpy as np

from .io import DARK, is_probe
from .segment import step_windows, window_stats

GRID_MS = 4.0
SAT_BOUNDARY_MAX = 0.3   # boundaries next to steps with more saturated pixels are avoided
CONTRAST_MIN = 0.03    # a step boundary is used if the step changes by > 3 % of the full range (and > 12x noise)


class TimeModel:
    """t_ms(tick) = c0 + c1 u + c2 u^2, u = tick / total"""

    def __init__(self, c, total):
        self.c = np.asarray(c, dtype=float)
        self.total = float(total)

    def t(self, tick):
        u = np.asarray(tick, dtype=float) / self.total
        return self.c[0] + self.c[1] * u + self.c[2] * u * u

    def rate_hz(self, tick=None):
        """tick rate at `tick` (default: mean over the sequence)"""
        if tick is None:
            return 1000.0 * self.total / (self.t(self.total) - self.t(0))
        u = np.asarray(tick, dtype=float) / self.total
        return 1000.0 * self.total / (self.c[1] + 2 * self.c[2] * u)

    def summary(self):
        return dict(t0_ms=float(self.t(0)), t_end_ms=float(self.t(self.total)),
                    rate_hz=float(self.rate_hz()),
                    rate_start_hz=float(self.rate_hz(0)), rate_end_hz=float(self.rate_hz(self.total)),
                    coefficients_ms=[float(x) for x in self.c])


def _step_class(seq):
    """+1 known bright (preview, sync flash), -1 dark, 0 unknown"""
    out = []
    for s in seq["steps"]:
        if s["tag"] in ("preview", "sync-on"):
            out.append(1.0)
        elif s["kind"] == DARK:
            out.append(-1.0)
        else:
            out.append(0.0)
    return np.array(out)


def _template(seq, k_from, k_to, rate, dt=GRID_MS):
    starts = np.array([s["start_tick"] for s in seq["steps"]], dtype=float)
    cls = _step_class(seq)
    m = np.arange(int(np.ceil((k_to - k_from) * 1000.0 / rate / dt)))
    k = k_from + m * dt * rate / 1000.0
    idx = np.searchsorted(starts, k, side="right") - 1
    val = np.where((k >= 0) & (k < seq["total_ticks"]), cls[np.clip(idx, 0, len(cls) - 1)], 0.0)
    # the firmware waits start_wait_ticks with everything dark before step 0
    wait = seq.get("start_wait_ticks", 0)
    val[(k < 0) & (k >= -wait)] = -1.0
    return val


def _xcorr(sig, tmpl):
    """score[j] = sum_m sig[j + m] tmpl[m] / sum |tmpl|"""
    n = len(sig) + len(tmpl)
    nfft = 1 << int(np.ceil(np.log2(n)))
    c = np.fft.irfft(np.fft.rfft(sig, nfft) * np.conj(np.fft.rfft(tmpl, nfft)), nfft)[:len(sig)]
    return c / max(np.abs(tmpl).sum(), 1.0)


def _block_range(seq, block, dark_before=False, before_ticks=0):
    idx = [i for i, s in enumerate(seq["steps"]) if s["block"] == block]
    if not idx:
        raise ValueError(f"sequence has no block {block!r}")
    i0, i1 = idx[0], idx[-1]
    if dark_before:
        while i0 > 0 and seq["steps"][i0 - 1]["kind"] == DARK:
            i0 -= 1
    k0 = seq["steps"][i0]["start_tick"] - before_ticks
    k1 = seq["steps"][i1]["start_tick"] + seq["steps"][i1]["ticks"]
    return max(k0, -seq.get("start_wait_ticks", 0)), k1


def binarize(v):
    lo = np.percentile(v, 2)
    hi = np.percentile(v, 99.5)
    if hi - lo < 5:
        raise ValueError(f"no bright frames found (signal {lo:.1f} .. {hi:.1f})")
    thr = lo + 0.5 * (hi - lo)
    return np.where(v > thr, 1.0, -1.0), thr


def coarse_sync(t, v, seq, rate_tolerance=0.06, hint_t0=None, hint_window_ms=2500.0, end_rate_tol=0.01,
                full_end_template=False):
    """hint_t0: approximate time of step 0 (the app's previewStartT); limits the start search.
    end_rate_tol: the end sync is searched at the start sync's rate +- this; full_end_template: the
    end template is scored over its whole length also at positions near the end of the search window
    (short sections, where the window is shorter than the template)"""
    b, thr = binarize(v)
    nominal = float(seq.get("tick_hz_nominal", 64))
    # the grid starts well before the first frame (no information there: 0), so that a template
    # may begin before the recording does
    pad = 1100 * 1000.0 / nominal
    tg = np.arange(t[0] - pad, t[-1], GRID_MS)
    bg = b[np.clip(np.searchsorted(t, tg, side="right") - 1, 0, len(b) - 1)]
    bg[tg < t[0]] = 0.0

    # start template: (the end of the dark start wait,) the preview, dark, 3 flashes, dark
    preview_ticks = sum(s["ticks"] for s in seq["steps"] if s["block"] == "preview")
    ks0, ks1 = _block_range(seq, "sync-start",
                            before_ticks=preview_ticks + min(seq.get("start_wait_ticks", 0), 64))
    best = (-np.inf, None, None)
    for f in np.arange(1 - rate_tolerance, 1 + rate_tolerance + 1e-9, 0.0015):
        r = nominal * f
        sc = _xcorr(bg, _template(seq, ks0, ks1, r))
        if hint_t0 is not None:
            t0 = tg - ks0 * 1000.0 / r            # time of step 0 for each template position
            sc = np.where(np.abs(t0 - hint_t0) <= hint_window_ms, sc, -np.inf)
        j = int(np.argmax(sc))
        if sc[j] > best[0]:
            best = (sc[j], r, tg[j])
    score_s, r_s, t_s = best
    if r_s is None:
        raise ValueError("start sync not found")

    ke0, ke1 = _block_range(seq, "sync-end", dark_before=True)
    t_pred = t_s + (ke0 - ks0) * 1000.0 / r_s
    span = 0.08 * (t_pred - t_s)
    sel = (tg >= t_pred - span) & (tg <= t_pred + span)
    if not sel.any():
        raise ValueError("the recording ends before the end sync")
    j0 = int(np.argmax(sel))
    best = (-np.inf, None, None)
    n_sel = int(sel.sum())
    for f in np.arange(1 - end_rate_tol, 1 + end_rate_tol + 1e-9, 0.0005):
        r = r_s * f
        tmpl = _template(seq, ke0, ke1, r)
        sig = bg[j0:j0 + n_sel + len(tmpl)] if full_end_template else bg[sel]
        sc = _xcorr(sig, tmpl)[:n_sel]
        j = int(np.argmax(sc))
        if sc[j] > best[0]:
            best = (sc[j], r, tg[j0 + j])
    score_e, _, t_e = best
    rate = 1000.0 * (ke0 - ks0) / (t_e - t_s)
    total = seq["total_ticks"]
    c0 = t_s - ks0 * 1000.0 / rate
    model = TimeModel([c0, total * 1000.0 / rate, 0.0], total)
    info = dict(threshold=float(thr), start_score=float(score_s), end_score=float(score_e),
                rate_hz_coarse=float(rate))
    if score_s < 0.8 or score_e < 0.8:
        info["warning"] = f"weak sync match (start {score_s:.2f}, end {score_e:.2f})"
    return model, info


def boundary_observations(t, v, seq, model, stats, noise, with_sat=False, rel_contrast=None, min_ticks=0):
    """(tick, time) pairs where the signal crosses half way between two step levels.
    with_sat: also the saturation regressor per boundary: a frame integrates over its exposure, and
    half way in camera counts is half way in light only without clipping; next to a saturated step
    the crossing comes early when rising to it and late when falling from it (up to half an
    exposure). Regressor: -sat(brighter step) when rising, +sat(brighter step) when falling.
    rel_contrast (native, linear light): a boundary is used if the step changes by more than this
    fraction of the brighter step and by > 6x the frame noise of the two steps (instead of a
    fraction of the whole recording's range); min_ticks: only steps at least this long."""
    steps = seq["steps"]
    sd = stats.get("std")
    m = stats["mean"]
    sat = stats.get("sat")
    if sat is None:
        sat = np.zeros(len(m))
    sat = np.nan_to_num(sat, nan=0.0)
    obs_s = []
    contrast = np.nanpercentile(m, 99) - np.nanpercentile(m, 1)
    obs_k, obs_t = [], []
    for i in range(len(steps) - 1):
        if is_probe(steps[i]) or is_probe(steps[i + 1]):
            continue
        a, b = m[i], m[i + 1]
        if not (np.isfinite(a) and np.isfinite(b)):
            continue
        if rel_contrast is None:
            if abs(b - a) < max(12 * noise, CONTRAST_MIN * contrast):
                continue
        else:
            if min(steps[i]["ticks"], steps[i + 1]["ticks"]) < min_ticks:
                continue
            nab = np.hypot(*[sd[j] if sd is not None and np.isfinite(sd[j]) else noise for j in (i, i + 1)])
            if abs(b - a) < max(6 * nab, rel_contrast * max(abs(a), abs(b))):
                continue
        kb = steps[i + 1]["start_tick"]
        tb = float(model.t(kb))
        w = 0.4 * min(steps[i]["ticks"], steps[i + 1]["ticks"]) * 1000.0 / model.rate_hz(kb)
        j0 = np.searchsorted(t, tb - w)
        j1 = np.searchsorted(t, tb + w)
        if j1 - j0 < 2:
            continue
        mid = 0.5 * (a + b)
        x = (v[j0:j1] - mid) * np.sign(b - a)      # rises from < 0 to > 0
        cross = np.nonzero((x[:-1] < 0) & (x[1:] >= 0))[0]
        if len(cross) == 0:
            continue
        tc = []
        for c in cross:
            ta, tb2 = t[j0 + c], t[j0 + c + 1]
            tc.append(ta + (-x[c]) / (x[c + 1] - x[c]) * (tb2 - ta))
        tc = np.array(tc)
        obs_k.append(kb)
        obs_t.append(tc[np.argmin(np.abs(tc - tb))])
        obs_s.append(-sat[i + 1] if b > a else sat[i])
    if with_sat:
        return np.array(obs_k, dtype=float), np.array(obs_t), np.array(obs_s)
    return np.array(obs_k, dtype=float), np.array(obs_t)


def fit_quadratic(k, tt, total, quadratic=True, sat=None):
    """robust fit t = c0 + c1 u + c2 u^2 (+ beta sat: the saturation bias of the crossing, see
    boundary_observations; fitted only if some boundaries have it). Returns (c, residuals, kept, beta)"""
    u = k / total
    keep = np.ones(len(u), bool)
    deg = 2 if quadratic and len(u) >= 8 else 1
    use_sat = sat is not None and np.sum(np.abs(sat) > 0.05) >= 4
    def design(sel):
        A = np.vander(u[sel], deg + 1, increasing=True)
        return np.hstack([A, sat[sel][:, None]]) if use_sat else A
    allrows = np.ones(len(u), bool)
    for _ in range(6):
        c, *_ = np.linalg.lstsq(design(keep), tt[keep], rcond=None)
        res = tt - design(allrows) @ c
        s = 1.4826 * np.median(np.abs(res[keep])) + 1e-6
        new = np.abs(res) < max(4 * s, 3.0)
        if (new == keep).all():
            break
        keep = new
    beta = float(c[-1]) if use_sat else 0.0
    c = c[:deg + 1]
    c = np.concatenate([c, np.zeros(3 - len(c))])
    return c, res, keep, beta


def find_timing(rec, seq, channel="sum", iterations=2, quadratic=True):
    """time model of the sequence in the recording, plus diagnostics. The default signal is
    R + G + B, which shows the steps of every LED."""
    t = rec.t
    v_coarse, v = rec.timing_signals(channel) if hasattr(rec, "timing_signals") else (rec.channel(channel),) * 2
    bopt = rec.boundary_options() if hasattr(rec, "boundary_options") else {}
    copt = dict(end_rate_tol=0.03, full_end_template=True) if getattr(rec, "native", False) else {}
    hint = rec.preview_start_t
    if hint is not None and not (t[0] - 5000 <= hint <= t[-1]):
        hint = None
    try:
        model, info = coarse_sync(t, v_coarse, seq, hint_t0=hint, **copt)
    except ValueError:
        if hint is None:
            raise
        model, info = coarse_sync(t, v_coarse, seq, **copt)
        info["warning"] = "sync not found near the app's previewStartT; searched the whole recording"
    if hint is not None:
        info["preview_start_hint_ms"] = float(hint)
    total = seq["total_ticks"]
    # fine fit: only frames with the final exposure (after the lock, and between the auto exposure lock
    # and the probe, see Recording.timing_frames)
    use = rec.timing_frames
    tl, vl, sl = t[use], v[use], rec.sat[use]
    if len(tl) < 100:
        tl, vl, sl = t, v, rec.sat
        info["warning"] = "too few frames after the exposure lock; timing uses all frames"
    # first tick with usable frames (the start sync, if the lock was during the preview)
    k_first = float(np.clip((tl[0] - model.c[0]) / model.c[1] * total, 0, 0.5 * total))
    # if the start side has no usable boundaries yet (a lock long after the start sync, e.g. without
    # the probe's aeLog entries), the coarse sync's start-sync times anchor it
    ks0, ks1 = _block_range(seq, "sync-start")
    anchor_k = np.array([s["start_tick"] for s in seq["steps"] if ks0 < s["start_tick"] <= ks1], dtype=float)
    anchor_t = model.t(anchor_k)
    def observe(m):
        lo, hi, _ = step_windows(seq, m)
        stats = window_stats(tl, vl, lo, hi, sl)
        sd = stats["std"][np.isfinite(stats["std"])]
        noise = float(np.median(sd)) if len(sd) else 0.1
        return boundary_observations(tl, vl, seq, m, stats, noise, with_sat=True, **bopt)

    def score(m):
        """boundaries over the whole sequence that this model predicts within 20 ms (without the
        heavily saturated ones): the better model finds more"""
        k, tt, sb = observe(m)
        ok = np.abs(sb) <= SAT_BOUNDARY_MAX
        return int(np.sum(ok & (np.abs(tt - m.t(k)) < 20.0)))

    # grow the fitted region from both ends (start and end are pinned by the syncs; in the middle a
    # drifting clock can be off by many ticks before the quadratic term is known). Each step fits a
    # straight line and (with enough boundaries) a quadratic, and keeps the one that predicts more
    # boundaries of the whole sequence (a quadratic from few boundaries at both ends can be far off
    # in the middle, a line cannot follow a drifting clock).
    reach = [0.15, 0.3] + [0.5] * iterations
    for it, f in enumerate(reach):
        k, tt, sb = observe(model)
        fs = f      # the start side needs a few boundaries (after a late lock: comparison blocks)
        while np.sum((k >= k_first) & (k <= k_first + fs * (total - k_first))) < 8 and fs < 0.6:
            fs += 0.05
        near = (k <= k_first + fs * (total - k_first)) | (k >= (1 - f) * total)
        k, tt, sb = k[near], tt[near], sb[near]
        if np.sum(k < 0.5 * total) < 4 and len(anchor_k):
            k, tt, sb = (np.concatenate([anchor_k, k]), np.concatenate([anchor_t, tt]),
                         np.concatenate([np.zeros(len(anchor_k)), sb]))
            info["start_anchored_by_sync"] = True
        if len(k) < 4:
            info["warning"] = "too few step boundaries for the fine timing fit; using the sync only"
            break
        # boundaries next to a heavily saturated step are biased by up to half an exposure (see
        # boundary_observations): left out if enough others remain on both sides
        clean = np.abs(sb) <= SAT_BOUNDARY_MAX
        if clean.sum() >= 12 and np.sum(clean & (k < 0.5 * total)) >= 3 and np.sum(clean & (k >= 0.5 * total)) >= 3:
            k, tt, sb = k[clean], tt[clean], sb[clean]
        cands = [fit_quadratic(k, tt, total, False)]
        if quadratic and len(k) >= 8:
            cands.append(fit_quadratic(k, tt, total, True))
        scored = [(score(TimeModel(c[0], total)), -j, c) for j, c in enumerate(cands)]
        _, _, (c, res, keep, beta) = max(scored, key=lambda x: (x[0], x[1] if it < 2 else -x[1]))
        model = TimeModel(c, total)
    else:
        info.update(n_boundaries=int(len(k)), n_used=int(keep.sum()), first_locked_tick=k_first,
                    model_degree=int(np.count_nonzero(c[1:]) + 0),
                    residual_rms_ms=float(np.sqrt(np.mean(res[keep] ** 2))),
                    boundary_ticks=k.tolist(), boundary_residual_ms=res.tolist())
    info.update(model.summary())
    if hint is not None:
        info["preview_start_minus_hint_ms"] = float(model.t(0) - hint)
    return model, info
