"""Camera response from the ruler steps of the same recording.

Ruler steps have light proportional to a known setting x (aux: linear PWM; main: DAC within one power
path and Vref). Steps are grouped by (block, setting); within a group light = scale * x. The primary
group sets the units (scale 1):
  aux:  block ruler-pwm, 5 mA, CUR 15, x = q  -> units: linear PWM q at 5 mA CUR 15
  main: block ramp, path 2, 1.024 V, x = DAC  -> units: DAC counts of path 2 at 1.024 V
Other groups are added one by one if they overlap the range covered so far (most overlap first);
groups from different blocks get separate scales, so slow LED drift between blocks does not bend
the curve.

The curve maps the dark-subtracted camera value dy = y - dark to linear light s. One weighted least
squares fit gives both the curve and the group scales: log s = h(log dy) with h a cubic B-spline
(knots every 0.2 in log dy, small second-difference penalty so that noisy, closely spaced ruler points
do not make it wiggle), h(log dy_i) = log x_i + log scale_group. Outside the ruler range h is
continued linearly (flagged). The fit covariance gives the curve's own uncertainty.
"""

import numpy as np

from .io import AUX, LEDS, MAIN, aux_led, is_probe

MIN_SIGNAL = 0.3        # camera counts above dark
MIN_SNR = 4.0
OVERLAP_MARGIN = 0.03   # in log(dy)
RANGE_MARGIN = 0.05     # absolute results are valid only within the ruler range +- this (log dy)
DRIFT_PRIOR = 0.05      # LED drift over the whole sequence (main: groups span several blocks)


# ---------------- smooth monotone curve: penalized cubic B-spline in log-log ----------------

KNOT_SPACING = 0.2       # in log(dy)
PENALTY_SIGMA = 0.05     # allowed second difference of the spline coefficients


def _bspline_rows(t, n_int):
    """uniform cubic B-spline basis rows and derivative rows (per unit t) at t in [0, n_int]"""
    t = np.clip(t, 0, n_int)
    i = np.minimum(np.floor(t).astype(int), n_int - 1)
    f = t - i
    b = np.stack([(1 - f) ** 3, 3 * f ** 3 - 6 * f ** 2 + 4, -3 * f ** 3 + 3 * f ** 2 + 3 * f + 1, f ** 3], 1) / 6
    db = np.stack([-3 * (1 - f) ** 2, 9 * f ** 2 - 12 * f, -9 * f ** 2 + 6 * f + 3, 3 * f ** 2], 1) / 6
    B = np.zeros((len(t), n_int + 3))
    D = np.zeros((len(t), n_int + 3))
    for k in range(4):
        B[np.arange(len(t)), i + k] = b[:, k]
        D[np.arange(len(t)), i + k] = db[:, k]
    return B, D


class Curve:
    """dy (camera counts above dark) -> s (linear light): log s = h(log dy), h a cubic B-spline
    on [u_lo, u_hi], continued linearly outside. Keeps the coefficient covariance."""

    def __init__(self, u_lo, u_hi, du=KNOT_SPACING):
        self.u_lo, self.u_hi = float(u_lo), float(u_hi)
        self.n_int = max(1, int(np.ceil((self.u_hi - self.u_lo) / du)))
        self.du = (self.u_hi - self.u_lo) / self.n_int
        self.beta = None
        self.cov = None
        self.dy_min, self.dy_max = float(np.exp(self.u_lo)), float(np.exp(self.u_hi))

    @property
    def n_coef(self):
        return self.n_int + 3

    def rows(self, u):
        """basis rows (h(u) = rows @ beta), with linear continuation outside the knots"""
        u = np.atleast_1d(np.asarray(u, dtype=float))
        t = (u - self.u_lo) / self.du
        B, D = _bspline_rows(t, self.n_int)
        tc = np.clip(t, 0, self.n_int)
        return B + (t - tc)[:, None] * D

    def drows(self, u):
        u = np.atleast_1d(np.asarray(u, dtype=float))
        _, D = _bspline_rows((u - self.u_lo) / self.du, self.n_int)
        return D / self.du

    def log_s(self, dy):
        dy = np.asarray(dy, dtype=float)
        u = np.log(np.where(dy > 0, dy, np.nan)).ravel()
        out = np.full(u.shape, np.nan)
        ok = np.isfinite(u)
        if ok.any():
            out[ok] = self.rows(u[ok]) @ self.beta
        return out.reshape(dy.shape)

    def sigma_log(self, dy):
        """standard error of log s from the curve fit itself"""
        dy = np.asarray(dy, dtype=float)
        u = np.log(np.where(dy > 0, dy, np.nan)).ravel()
        out = np.full(u.shape, np.nan)
        ok = np.isfinite(u)
        if ok.any():
            R = self.rows(u[ok])
            out[ok] = np.sqrt(np.einsum("ij,jk,ik->i", R, self.cov, R))
        return out.reshape(dy.shape)

    def __call__(self, dy):
        return np.exp(self.log_s(dy))

    def dlog_s_dy(self, dy):
        dy = np.asarray(dy, dtype=float)
        u = np.log(np.where(dy > 0, dy, np.nan)).ravel()
        out = np.full(u.shape, np.nan)
        ok = np.isfinite(u)
        if ok.any():
            out[ok] = (self.drows(u[ok]) @ self.beta) / np.exp(u[ok])
        return out.reshape(dy.shape)

    def slope(self, u):
        """d log s / d log dy"""
        return self.drows(u) @ self.beta


def fit_curve(u, logx, sig_dy_rel, gid, n_groups, tau=None, du=KNOT_SPACING, pen=PENALTY_SIGMA):
    """joint fit of h and the log scales c_g of groups 1.. (group 0 fixes the units):
    h(u_i) = log x_i + c_g(i) [+ delta * tau_i]. Weighted by the camera noise, translated to log s with
    the local slope. With tau (time, 0..1 over the sequence) a common linear LED drift delta is fitted
    (prior: |delta| ~ DRIFT_PRIOR)."""
    curve = Curve(u.min() - 1e-6, u.max() + 1e-6, du)
    K = curve.n_coef
    B = curve.rows(u)
    G = np.zeros((len(u), max(n_groups - 1, 0)))
    for j, g in enumerate(gid):
        if g > 0:
            G[j, g - 1] = 1.0
    if tau is not None:     # drift: log s = log x + c + delta tau  ->  column -tau like a group scale
        G = np.hstack([G, np.asarray(tau, dtype=float)[:, None]])
    n_prior = 1 if tau is not None else 0
    P = np.zeros((K - 2, K))
    for k in range(K - 2):
        P[k, k:k + 3] = [1, -2, 1]
    slope = np.full(len(u), 1.5)
    for attempt in range(4):
        for _ in range(3):
            sig = np.maximum(slope * sig_dy_rel, 2e-4)
            prior = np.zeros((n_prior, K + G.shape[1]))
            if n_prior:
                prior[0, -1] = 1 / DRIFT_PRIOR
            M = np.vstack([np.hstack([B, -G]) / sig[:, None],
                           np.hstack([P / pen, np.zeros((K - 2, G.shape[1]))]), prior])
            rhs = np.concatenate([logx / sig, np.zeros(K - 2 + n_prior)])
            coef, *_ = np.linalg.lstsq(M, rhs, rcond=None)
            curve.beta = coef[:K]
            slope = np.clip(curve.slope(u), 0.3, 5.0)
        resid = (B @ coef[:K] - G @ coef[K:] - logx) / sig
        chi2 = float(np.sum(resid ** 2) / max(len(u) - K - G.shape[1] + (K - 2) * 0.5, 1))
        cov = np.linalg.pinv(M.T @ M) * max(chi2, 1.0)
        grid = np.linspace(curve.u_lo, curve.u_hi, 400)
        if curve.slope(grid).min() > 0.05:
            break
        pen /= 3      # not monotone: smoother
    curve.cov = cov[:K, :K]
    ng = K + max(n_groups - 1, 0)
    scales = np.concatenate([[0.0], coef[K:ng]])
    scale_sig = np.concatenate([[0.0], np.sqrt(np.diag(cov)[K:ng])])
    drift = (float(coef[-1]), float(np.sqrt(cov[-1, -1]))) if n_prior else None
    return curve, scales, scale_sig, chi2, drift


# ---------------- ruler groups ----------------

PRIMARY = {"aux": ("ruler-pwm", "5mA", "G15"), "main": ("all", "path2", "1.024V"),
           "mainlow": ("all", "path2", "1.024V")}


def ruler_groups(seq, step_mask=None):
    """{group key: [(step index, x), ...]}, and the preferred primary group key.
    step_mask: only these steps (the steps measured with one camera channel)."""
    groups = {}
    for i, s in enumerate(seq["steps"]):
        if step_mask is not None and not step_mask[i]:
            continue
        if s["block"] in ("preview",) or s["block"].startswith("sync") or s["tag"] == "anchor" or is_probe(s):
            continue
        if s["kind"] == AUX and s["linear"]:
            if s["block"] == "ruler-cur":      # CUR linearity is checked, not assumed
                continue
            led = aux_led(s)
            if led is None:
                continue
            q, c = s["pwm"][led], s["cur"][led]
            if q > 0:
                groups.setdefault((s["block"], f"{s['imax']}mA", f"{LEDS[led].upper()}{c}"), []).append((i, q))
        elif s["kind"] == MAIN and s["path"] in (1, 2) and s["dac"] > 0:   # path 3 has an offset
            # main: one group per path and Vref across all blocks (a single block does not span
            # enough range; the main LED at these low currents does not drift noticeably)
            groups.setdefault(("all", f"path{s['path']}", "2.5V" if s["vref"] else "1.024V"),
                              []).append((i, s["dac"]))
    groups = {k: v for k, v in groups.items() if len({x for _, x in v}) >= 2}
    primary = PRIMARY.get(seq["name"])
    if primary not in groups and groups:
        primary = max(groups, key=lambda k: (len(groups[k]), max(x for _, x in groups[k])))
    return groups, primary


def point_valid(stats, i):
    dy = stats["signal"][i]
    se = np.hypot(stats["sem"][i], stats["dark_sem"][i])
    return (stats["n"][i] >= 2 and not stats["saturated"][i] and np.isfinite(dy)
            and dy > MIN_SIGNAL and dy > MIN_SNR * se)


def build_response(seq, stats, fit_drift=None, step_mask=None, extra_groups=None):
    """fit the camera response; returns (Curve, info with the ruler points per group).
    fit_drift (default: main LED sequences only, where ruler groups span several blocks): fit a common
    linear LED drift over the sequence; light values then refer to the sequence start.
    step_mask: use only these steps (one camera channel). extra_groups: more ruler groups
    {key: [(step index, x), ...]} (main: path 3 with x = DAC - fitted offset)."""
    if fit_drift is None:
        fit_drift = seq["name"] != "aux"
    groups, primary = ruler_groups(seq, step_mask)
    groups.update(extra_groups or {})
    if not groups:
        raise ValueError("no ruler steps for this camera channel")
    pts = {}
    for key, members in groups.items():
        ok = [(i, x) for i, x in members if point_valid(stats, i)]
        if len({x for _, x in ok}) >= 2:
            pts[key] = ok
    if primary in pts:
        primary_used = primary
    elif pts:
        primary_used = max(pts, key=lambda k: (len(pts[k]), np.ptp([x for _, x in pts[k]])))
    else:
        raise ValueError("no usable ruler steps (all saturated or too dark?)")

    def u_of(key):
        return np.log(stats["signal"][[i for i, _ in pts[key]]])

    # add groups that overlap the range covered so far (points inside it, with a margin of 3 % in
    # camera value), most overlap first
    order = [primary_used]
    lo, hi = u_of(primary_used).min(), u_of(primary_used).max()
    remaining = [k for k in pts if k != primary_used]
    while remaining:
        n_in = {k: int(((u_of(k) >= lo - OVERLAP_MARGIN) & (u_of(k) <= hi + OVERLAP_MARGIN)).sum())
                for k in remaining}
        best = max(remaining, key=lambda k: n_in[k])
        if n_in[best] < 1:
            break
        order.append(best)
        remaining.remove(best)
        lo, hi = min(lo, u_of(best).min()), max(hi, u_of(best).max())

    idx, x, gid = [], [], []
    for g, key in enumerate(order):
        for i, xx in pts[key]:
            idx.append(i); x.append(xx); gid.append(g)
    idx = np.array(idx)
    dy = stats["signal"][idx]
    se = np.hypot(stats["sem"][idx], stats["dark_sem"][idx])
    tm = stats["t_mid"]
    tau = (tm[idx] - tm[0]) / (tm[-1] - tm[0]) if fit_drift else None
    curve, logc, logc_sig, chi2, drift = fit_curve(np.log(dy), np.log(np.array(x, dtype=float)), se / dy,
                                                   np.array(gid), len(order), tau)
    pred = curve.log_s(dy)
    res = pred - (np.log(np.array(x, dtype=float)) + logc[np.array(gid)]
                  + (drift[0] * tau if drift else 0.0))
    info = dict(
        primary=list(primary), primary_used=list(primary_used),
        units_absolute=primary_used == primary,
        groups=[dict(key=list(k), scale=float(np.exp(logc[g])), scale_rel_sigma=float(logc_sig[g]),
                     steps=[int(i) for i, _ in pts[k]], x=[float(v) for _, v in pts[k]],
                     dy=[float(stats["signal"][i]) for i, _ in pts[k]],
                     residual=[float(r) for r, gg in zip(res, gid) if gg == g])
                for g, k in enumerate(order)],
        skipped=[list(k) for k in remaining],
        dy_range=[curve.dy_min, curve.dy_max],
        chi2_reduced=chi2,
        led_drift=dict(value=drift[0], sigma=drift[1]) if drift else None,
        ruler_rms_rel=float(np.sqrt(np.mean(res ** 2))),
        knots=dict(u_lo=curve.u_lo, du=curve.du, n=curve.n_int),
    )
    return curve, info


def linearize(curve, stats):
    """linear light, its standard error and flags for every step"""
    dy = stats["signal"]
    se = np.hypot(stats["sem"], stats["dark_sem"])
    s = curve(dy)
    sig = s * np.abs(curve.dlog_s_dy(dy)) * se          # camera noise of this step
    sig_curve = s * curve.sigma_log(dy)                 # uncertainty of the response curve
    valid = ((stats["n"] >= 2) & ~stats["saturated"] & np.isfinite(dy)
             & (dy > MIN_SIGNAL) & (dy > MIN_SNR * se))
    below = dy < curve.dy_min * np.exp(-RANGE_MARGIN)
    above = dy > curve.dy_max * np.exp(RANGE_MARGIN)
    # valid: usable for comparisons (near equality the curve only has to be locally monotone);
    # valid_abs: also usable as an absolute light value (inside the ruler range)
    return dict(s=s, sigma=sig, sigma_curve=sig_curve, valid=valid, valid_abs=valid & ~below & ~above,
                below_ruler=below, above_ruler=above)
