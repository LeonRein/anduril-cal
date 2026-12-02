"""Per-step statistics: map steps to time windows, robust means, dark level."""

import numpy as np

from .io import DARK, is_probe

WINDOW_FRACTION = 0.6    # use the middle 60 % of each step
TRIM = 0.2               # trimmed mean: drop 20 % on each side (with >= 5 frames)
SAT_MAX = 0.001          # a step is saturated above 0.1 % saturated pixels


def robust_mean(x):
    """trimmed mean and its standard error"""
    n = len(x)
    if n == 0:
        return np.nan, np.nan
    if n == 1:
        return float(x[0]), np.nan
    xs = np.sort(x)
    k = int(np.floor(TRIM * n)) if n >= 5 else 0
    core = xs[k:n - k]
    m = float(core.mean())
    # standard error from the full-sample spread (robust: MAD, but never below the plain std of the core)
    mad = 1.4826 * np.median(np.abs(x - np.median(x)))
    sd = max(mad, float(core.std(ddof=1)) if len(core) > 1 else 0.0)
    eff = 1.0 if k == 0 else 1.1     # a 20 % trimmed mean is ~10 % less efficient for Gaussian noise
    return m, eff * sd / np.sqrt(n)


# Main LED steps that switch from power path 1 to path 2 settle slowly: the calibration
# firmware sets the DAC to 0 between steps, and at low DAC values on the new path the regulator
# needs up to ~180 ms to come back (measured: path 2 DAC 4 is dark for ~100 ms after path 1,
# DAC 17 for ~30 ms).  Those steps use only the time after SETTLE_MS, up to 90 % of the step
# (the usual end margin, for timing errors and frames that straddle the next step).
SETTLE_MS = 190.0
SETTLE_END = 0.9


def settles_slowly(steps, i):
    """main LED step i is on path 2 right after a main LED step on path 1"""
    if i == 0:
        return False
    a, b = steps[i - 1], steps[i]
    # (only path 1 -> 2 showed this; path 3 settles within the usual margin)
    return a.get("kind") == 2 and b.get("kind") == 2 and a.get("path") == 1 and b.get("path") == 2


def step_windows(seq, model, fraction=WINDOW_FRACTION):
    """time windows (ms) of the middle `fraction` of every step (later for slowly settling steps)"""
    steps = seq["steps"]
    st = np.array([s["start_tick"] for s in steps], dtype=float)
    n = np.array([s["ticks"] for s in steps], dtype=float)
    margin = 0.5 * (1 - fraction) * n
    lo, hi, mid = model.t(st + margin), model.t(st + n - margin), model.t(st + 0.5 * n)
    for i in range(len(steps)):
        if settles_slowly(steps, i):
            t0 = model.t(st[i])
            lo[i] = max(lo[i], t0 + SETTLE_MS)
            hi[i] = model.t(st[i] + SETTLE_END * n[i])
            mid[i] = 0.5 * (lo[i] + hi[i])
    return lo, hi, mid


def window_stats(t, v, lo, hi, sat=None):
    """robust mean, standard error, frame count and mean saturated fraction per window"""
    i0 = np.searchsorted(t, lo, side="left")
    i1 = np.searchsorted(t, hi, side="right")
    m = np.full(len(lo), np.nan)
    se = np.full(len(lo), np.nan)
    sd = np.full(len(lo), np.nan)
    sa = np.full(len(lo), np.nan)
    n = (i1 - i0).astype(int)
    for j, (a, b) in enumerate(zip(i0, i1)):
        if b > a:
            m[j], se[j] = robust_mean(v[a:b])
            if b - a > 1:
                sd[j] = float(np.std(v[a:b], ddof=1))
            if sat is not None:
                sa[j] = float(np.max(sat[a:b]))
    return dict(mean=m, sem=se, std=sd, n=n, sat=sa)


def noise_floor(stats):
    """typical frame-to-frame standard deviation (for steps without enough frames)"""
    sd = stats["std"][np.isfinite(stats["std"])]
    return float(np.median(sd)) if len(sd) else 0.1


def pooled_noise(stats, floor, window=31):
    """frame noise as a function of the level: rolling median of the per-step standard deviations
    of steps with similar mean"""
    m, sd = stats["mean"], stats["std"]
    ok = np.isfinite(m) & np.isfinite(sd)
    out = np.full(len(m), floor)
    if ok.sum() < window:
        return out
    order = np.argsort(m[ok])
    ms, sds = m[ok][order], sd[ok][order]
    h = window // 2
    roll = np.array([np.median(sds[max(0, j - h):j + h + 1]) for j in range(len(sds))])
    fin = np.isfinite(m)
    out[fin] = np.interp(m[fin], ms, roll)
    return out


def shrink_sem(stats, floor, prior_dof=4.0):
    """standard error of the step mean: the step's own spread, shrunk towards the pooled noise at the
    same level (a handful of frames alone can give a far too small spread)"""
    n = stats["n"].astype(float)
    pool = pooled_noise(stats, floor)
    sd = np.where(np.isfinite(stats["std"]), stats["std"], pool)
    dof = np.maximum(n - 1, 0)
    sd_eff = np.sqrt((sd ** 2 * dof + pool ** 2 * prior_dof) / (dof + prior_dof))
    # the robust (trimmed) mean is a little less efficient than the plain mean
    sem = 1.1 * sd_eff / np.sqrt(np.maximum(n, 1))
    return np.where(n >= 1, np.maximum(sem, 0.005), np.nan)


def dark_level(seq, stats, t_mid):
    """dark level as a function of time from the DARK steps.
    A smooth weighted fit (polynomial in time, degree up to 2) averages over all dark steps (not the
    probe section's); if the
    dark level varies more than that (stray light changing), the dark steps are interpolated instead.
    Returns (dark(t), sigma(t), dark step indices used)."""
    # not the probe's dark gaps: in the 1x pass the app switches the exposure around them
    idx = [i for i, s in enumerate(seq["steps"]) if s["kind"] == DARK and stats["n"][i] >= 2
           and not is_probe(s)]
    if not idx:
        raise ValueError("no usable DARK steps")
    idx = np.array(idx)
    d = stats["mean"][idx]
    med = np.median(d)
    mad = 1.4826 * np.median(np.abs(d - med)) + 1e-3
    good = np.abs(d - med) < 6 * mad + 0.5
    idx = idx[good]
    td, dd, se = t_mid[idx], stats["mean"][idx], stats["sem"][idx]
    t0, ts = td.mean(), max(np.ptp(td), 1.0)
    best = None
    for deg in range(0, min(2, len(idx) - 2) + 1):
        A = np.vander((td - t0) / ts, deg + 1, increasing=True) / se[:, None]
        coef, *_ = np.linalg.lstsq(A, dd / se, rcond=None)
        chi2 = float(np.sum((A @ coef - dd / se) ** 2) / max(len(idx) - deg - 1, 1))
        if best is None or chi2 < best[2] - 0.5:      # a higher degree only if clearly better
            best = (deg, coef, chi2, np.linalg.inv(A.T @ A))
    deg, coef, chi2, cov = best
    if chi2 <= 3.0:
        cov = cov * max(chi2, 1.0)

        def dark(t):
            V = np.vander((np.asarray(t, dtype=float) - t0) / ts, deg + 1, increasing=True)
            return V @ coef

        def sigma(t):
            V = np.vander((np.asarray(t, dtype=float) - t0) / ts, deg + 1, increasing=True)
            return np.sqrt(np.einsum("ij,jk,ik->i", V, cov, V))
    else:
        def dark(t):
            return np.interp(t, td, dd)

        def sigma(t):
            return np.interp(t, td, se)
    return dark, sigma, idx


def segment(rec, seq, model, channel):
    """per-step table: frame statistics for one camera channel and its dark level.
    Frames before the app's exposure lock are not used."""
    lo, hi, mid = step_windows(seq, model)
    m = rec.locked
    v = rec.channel(channel)[m]
    st = window_stats(rec.t[m], v, lo, hi, rec.sat[m])
    floor = noise_floor(st)
    st["sem"] = shrink_sem(st, floor)
    dark, dark_sigma, dark_idx = dark_level(seq, st, mid)
    st["dark"] = dark(mid)
    st["dark_sem"] = dark_sigma(mid)          # per step
    st["signal"] = st["mean"] - st["dark"]
    st["t_lo"], st["t_hi"], st["t_mid"] = lo, hi, mid
    st["saturated"] = st["sat"] > SAT_MAX
    st["dark_steps"] = dark_idx
    st["noise"] = floor
    return st
