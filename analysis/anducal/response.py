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

from .io import AUX, LEDS, LEVEL, MAIN, aux_led, is_aux, is_probe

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
        elif s["kind"] in (MAIN, LEVEL) and s["path"] in (1, 2) and s["dac"] > 0:   # path 3 has an offset
            # main: one group per path and Vref across all blocks (a single block does not span
            # enough range; the main LED at these low currents does not drift noticeably)
            groups.setdefault(("all", f"path{s['path']}", "2.5V" if s["vref"] else "1.024V"),
                              []).append((i, s["dac"]))
    groups = {k: v for k, v in groups.items() if len({x for _, x in v}) >= 2}
    primary = PRIMARY.get(seq["name"])
    if primary is None and is_aux(seq["name"]) and len(seq["name"]) == 5:      # aux-r / aux-g / aux-b
        primary = ("ruler-pwm", "5mA", f"{seq['name'][-1].upper()}15")
    if primary not in groups and groups:
        primary = max(groups, key=lambda k: (len(groups[k]), max(x for _, x in groups[k])))
    return groups, primary


def point_valid(stats, i, min_signal=MIN_SIGNAL):
    dy = stats["signal"][i]
    se = np.hypot(stats["sem"][i], stats["dark_sem"][i])
    return (stats["n"][i] >= 2 and not stats["saturated"][i] and np.isfinite(dy)
            and dy > min_signal and dy > MIN_SNR * se)


def build_response(seq, stats, fit_drift=None, step_mask=None, extra_groups=None, linear=False):
    """fit the camera response; returns (Curve, info with the ruler points per group).
    fit_drift (default: main LED sequences only, where ruler groups span several blocks): fit a common
    linear LED drift over the sequence; light values then refer to the sequence start.
    step_mask: use only these steps (one camera channel). extra_groups: more ruler groups
    {key: [(step index, x), ...]} (main: path 3 with x = DAC - fitted offset).
    linear: raw sensor values (native app): the response is the identity, only the units (scale of
    the primary ruler) and the other groups' scales are fitted; the ruler residuals are a linearity
    check (see build_linear_response)."""
    if fit_drift is None:
        fit_drift = not is_aux(seq["name"])
    if linear:
        return build_linear_response(seq, stats, fit_drift, step_mask, extra_groups)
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


def linearize(curve, stats, min_signal=None):
    """linear light, its standard error and flags for every step (min_signal: camera counts above
    dark; default MIN_SIGNAL, none for the identity response of raw recordings)"""
    if min_signal is None:
        min_signal = 0.0 if getattr(curve, "linear", False) else MIN_SIGNAL
    dy = stats["signal"]
    se = np.hypot(stats["sem"], stats["dark_sem"])
    s = curve(dy)
    sig = s * np.abs(curve.dlog_s_dy(dy)) * se          # camera noise of this step
    sig_curve = s * curve.sigma_log(dy)                 # uncertainty of the response curve
    valid = ((stats["n"] >= 2) & ~stats["saturated"] & np.isfinite(dy)
             & (dy > min_signal) & (dy > MIN_SNR * se))
    below = dy < curve.dy_min * np.exp(-RANGE_MARGIN)
    above = dy > curve.dy_max * np.exp(RANGE_MARGIN)
    # valid: usable for comparisons (near equality the curve only has to be locally monotone);
    # valid_abs: also usable as an absolute light value (inside the ruler range)
    return dict(s=s, sigma=sig, sigma_curve=sig_curve, valid=valid, valid_abs=valid & ~below & ~above,
                below_ruler=below, above_ruler=above)


# ---------------- raw (linear) recordings: identity response ----------------

class LinearCurve:
    """the identity response of a raw sensor: s = exp(c) dy (c: the units of the primary ruler group,
    0 without rulers: camera linear units). Same interface as Curve; valid at any level (no ruler
    range: dy_min 0, dy_max inf)."""
    linear = True

    def __init__(self, c=0.0, sigma_c=0.0):
        self.beta = np.array([float(c)])
        self.cov = np.array([[float(sigma_c) ** 2]])
        self.dy_min, self.dy_max = 0.0, np.inf

    def rows(self, u):
        return np.ones((len(np.atleast_1d(u)), 1))

    def drows(self, u):
        return np.zeros((len(np.atleast_1d(u)), 1))

    def log_s(self, dy):
        dy = np.asarray(dy, dtype=float)
        return np.log(np.where(dy > 0, dy, np.nan)) + self.beta[0]

    def sigma_log(self, dy):
        dy = np.asarray(dy, dtype=float)
        return np.where(dy > 0, np.sqrt(self.cov[0, 0]), np.nan)

    def __call__(self, dy):
        return np.exp(self.log_s(dy))

    def dlog_s_dy(self, dy):
        dy = np.asarray(dy, dtype=float)
        return 1.0 / np.where(dy > 0, dy, np.nan)

    def slope(self, u):
        return np.ones(len(np.atleast_1d(u)))


def build_linear_response(seq, stats, fit_drift=False, step_mask=None, extra_groups=None):
    """raw recordings: log s = log dy + c with the primary ruler group's scale 1 (units as in
    build_response), every other ruler group's scale and (fit_drift) a common linear LED drift fitted
    by weighted least squares. The residuals of the ruler points are the deviation from linearity;
    `linearity` gives per group the slope of log dy over log x (1 = linear) and the largest residual.
    Without usable rulers: c = 0 (camera linear units, units_absolute false).
    Run files with exposure groups: a ruler group spanning several exposure groups is split (key + the
    exposure group "gN"), so that no camera gain ratio between exposure groups is assumed (they are
    checked by measure.group_links); the units are those of the largest part of the primary group."""
    groups, primary = ruler_groups(seq, step_mask)
    groups.update(extra_groups or {})
    split = {}
    for key, members in groups.items():
        eg = {seq["steps"][i].get("group") for i, _ in members}
        if len(eg) > 1 and None not in eg:
            for i, x in members:
                split.setdefault(tuple(key) + (f"g{seq['steps'][i]['group']}",), []).append((i, x))
        else:
            split[key] = members
    if len(split) != len(groups) and primary is not None:
        parts = [k for k in split if tuple(k[:len(primary)]) == tuple(primary)]
        if parts:
            primary = max(parts, key=lambda k: (len({x for _, x in split[k]}), len(split[k])))
    groups = split
    pts = {}
    for key, members in groups.items():
        ok = [(i, x) for i, x in members if point_valid(stats, i, min_signal=0.0)]
        if len({x for _, x in ok}) >= 2:
            pts[key] = ok
    base = dict(primary=list(primary) if primary else None, linear=True, knots=None, skipped=[])
    if not pts:
        return LinearCurve(), dict(base, primary_used=None, units_absolute=False, groups=[],
                                   dy_range=None, chi2_reduced=None, led_drift=None, ruler_rms_rel=None,
                                   linearity=[], units="camera linear units (no usable ruler steps)")
    primary_used = primary if primary in pts else max(pts, key=lambda k: (len(pts[k]), np.ptp([x for _, x in pts[k]])))
    if primary is not None and tuple(primary_used[:3]) == tuple(primary[:3]):
        primary = primary_used
    order = [primary_used] + [k for k in pts if k != primary_used]
    idx, x, gid = [], [], []
    for g, key in enumerate(order):
        for i, xx in pts[key]:
            idx.append(i); x.append(xx); gid.append(g)
    idx, x, gid = np.array(idx), np.array(x, dtype=float), np.array(gid)
    dy = stats["signal"][idx]
    se = np.hypot(stats["sem"][idx], stats["dark_sem"][idx])
    sig = np.maximum(se / dy, 2e-4)
    tm = stats["t_mid"]
    tau = (tm[idx] - tm[0]) / (tm[-1] - tm[0]) if fit_drift else None
    # unknowns: c, c_1 .. c_{G-1}, (delta);  c - c_g - delta tau = log x - log dy
    G = len(order)
    A = np.zeros((len(idx), G + (1 if fit_drift else 0)))
    A[:, 0] = 1.0
    for j, g in enumerate(gid):
        if g > 0:
            A[j, g] = -1.0
    if fit_drift:
        A[:, -1] = -tau
    y = np.log(x) - np.log(dy)
    M = A / sig[:, None]
    rhs = y / sig
    if fit_drift:
        prior = np.zeros((1, A.shape[1]))
        prior[0, -1] = 1 / DRIFT_PRIOR
        M = np.vstack([M, prior])
        rhs = np.concatenate([rhs, [0.0]])
    coef, *_ = np.linalg.lstsq(M, rhs, rcond=None)
    res = A @ coef - y                      # log s - log(light of the ruler setting)
    dof = max(len(idx) - A.shape[1], 1)
    chi2 = float(np.sum((res / sig) ** 2) / dof)
    cov = np.linalg.pinv(M.T @ M) * max(chi2, 1.0)
    c, c_sig = float(coef[0]), float(np.sqrt(cov[0, 0]))
    scales = np.concatenate([[0.0], coef[1:G]])
    scale_sig = np.concatenate([[0.0], np.sqrt(np.diag(cov)[1:G])])
    drift = (float(coef[-1]), float(np.sqrt(cov[-1, -1]))) if fit_drift else None
    lin_rows = []
    for g, key in enumerate(order):
        sel = gid == g
        lx, ly, ls = np.log(x[sel]), np.log(dy[sel]), sig[sel]
        row = dict(key=list(key), n=int(sel.sum()), x_range=[float(x[sel].min()), float(x[sel].max())],
                   max_residual=float(np.max(np.abs(res[sel]))), rms_residual=float(np.sqrt(np.mean(res[sel] ** 2))))
        if sel.sum() >= 3 and np.ptp(lx) > np.log(2):
            W = 1 / ls ** 2
            Ad = np.vstack([np.ones_like(lx), lx]).T
            cv = np.linalg.inv(Ad.T @ (Ad * W[:, None]))
            cf = cv @ Ad.T @ (W * ly)
            rr = ly - Ad @ cf
            ch = float(np.sum(W * rr ** 2) / max(len(lx) - 2, 1))
            row.update(slope=float(cf[1]), slope_sigma=float(np.sqrt(cv[1, 1] * max(ch, 1.0))))
        lin_rows.append(row)
    info = dict(
        base, primary=list(primary) if primary else None, primary_used=list(primary_used),
        units_absolute=primary_used == primary,
        groups=[dict(key=list(k), scale=float(np.exp(scales[g])),
                     scale_rel_sigma=float(scale_sig[g]),
                     steps=[int(i) for i, _ in pts[k]], x=[float(v) for _, v in pts[k]],
                     dy=[float(stats["signal"][i]) for i, _ in pts[k]],
                     residual=[float(r) for r, gg in zip(res, gid) if gg == g])
                for g, k in enumerate(order)],
        dy_range=[float(dy.min()), float(dy.max())], chi2_reduced=chi2,
        led_drift=dict(value=drift[0], sigma=drift[1]) if drift else None,
        ruler_rms_rel=float(np.sqrt(np.mean(res ** 2))), linearity=lin_rows,
        scale=float(np.exp(c)), scale_rel_sigma=c_sig)
    return LinearCurve(c, c_sig), info
