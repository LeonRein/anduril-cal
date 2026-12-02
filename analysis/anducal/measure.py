"""Results of one recording: everything in linearized light units (see response.py)."""

import re

import numpy as np

from .io import DARK
from .response import build_response, linearize
from .segment import segment
from .timing import find_timing

NOMINAL_VREF = 2.5 / 1.024
ZC_HALF_WINDOW = 6       # candidates on each side of the zero crossing used for the line fit


def _val(x):
    return None if x is None or not np.isfinite(x) else float(x)


def estimate(value, sigma, valid=True, **extra):
    ok = bool(valid and value is not None and np.isfinite(value) and sigma is not None and np.isfinite(sigma))
    return dict(value=_val(value), sigma=_val(sigma), valid=ok, **extra)


# ---------------- comparisons (alternating reference / candidate) ----------------

def zero_crossing(seq, lin, block, xkey):
    """candidate setting x* where candidate == reference.

    For every candidate: rel = s(cand) / mean(s(previous ref), s(next ref)) - 1 (adjacent references
    cancel slow drift). A weighted straight line rel(x) through the candidates nearest to the sign
    change gives x* = -a / b."""
    steps = seq["steps"]
    idx = [i for i, s in enumerate(steps) if s["block"] == block]
    refs = [i for i in idx if steps[i]["tag"] == "ref"]
    rows = []
    s, sg, ok = lin["s"], lin["sigma"], lin["valid"]
    for i in idx:
        if steps[i]["tag"] != "cand":
            continue
        before = [r for r in refs if r < i]
        after = [r for r in refs if r > i]
        if not before or not after:
            continue
        r0, r1 = before[-1], after[0]
        ref = 0.5 * (s[r0] + s[r1])
        rel = s[i] / ref - 1
        srel = (s[i] / ref) * np.sqrt((sg[i] / s[i]) ** 2 + (sg[r0] ** 2 + sg[r1] ** 2) / (4 * ref ** 2))
        rows.append(dict(cand=i, refs=[r0, r1], x=steps[i][xkey], rel=_val(rel), sigma=_val(srel),
                         valid=bool(ok[i] and ok[r0] and ok[r1] and np.isfinite(rel))))
    res = dict(block=block, points=rows)
    v = [r for r in rows if r["valid"]]
    if len(v) < 3:
        res.update(estimate(np.nan, np.nan, False), note="too few valid comparison points")
        return res
    x = np.array([r["x"] for r in v], dtype=float)
    y = np.array([r["rel"] for r in v])
    e = np.array([max(r["sigma"], 1e-5) for r in v])
    o = np.argsort(x)
    x, y, e = x[o], y[o], e[o]
    # sign change (rel rises with x); if none, the end closest to zero
    ch = np.nonzero((y[:-1] < 0) & (y[1:] >= 0))[0]
    if len(ch):
        c = int(ch[np.argmin(np.abs(ch - len(x) / 2))])
        bracketed = True
    else:
        c = 0 if abs(y[0]) < abs(y[-1]) else len(x) - 2
        bracketed = False
    lo, hi = max(0, c - ZC_HALF_WINDOW + 1), min(len(x), c + ZC_HALF_WINDOW + 1)
    xs, ys, es = x[lo:hi], y[lo:hi], e[lo:hi]
    xm = xs.mean()
    A = np.vstack([np.ones_like(xs), xs - xm]).T / es[:, None]
    coef, *_ = np.linalg.lstsq(A, ys / es, rcond=None)
    cov = np.linalg.inv(A.T @ A)
    resid = ys - (coef[0] + coef[1] * (xs - xm))
    dof = max(len(xs) - 2, 1)
    chi2 = float(np.sum((resid / es) ** 2) / dof)
    cov = cov * max(chi2, 1.0)
    a, b = coef
    if b <= 0:
        res.update(estimate(np.nan, np.nan, False), note="comparison slope is not positive")
        return res
    xstar = xm - a / b
    d = xstar - xm
    var = (cov[0, 0] + d * d * cov[1, 1] + 2 * d * cov[0, 1]) / (b * b)
    step = np.median(np.diff(x)) if len(x) > 1 else 1.0
    inside = x[0] - 2 * step <= xstar <= x[-1] + 2 * step
    res.update(estimate(xstar, np.sqrt(var), inside), bracketed=bracketed,
               fit=dict(a=float(a), b=float(b), x_mean=float(xm), chi2=chi2, n=int(len(xs)),
                        x_from=float(xs[0]), x_to=float(xs[-1])))
    if not bracketed:
        res["note"] = "zero crossing not bracketed by the candidates (extrapolated)"
    return res


def _ratio(est, fn, dfn):
    """propagate an estimate through fn (dfn: derivative)"""
    if not est["valid"]:
        return estimate(np.nan, np.nan, False)
    v = est["value"]
    return estimate(fn(v), abs(dfn(v)) * est["sigma"])


def fit_gain_offset(d, L, sL):
    """L = G (d - d0), weighted; returns G, d0 with standard errors"""
    d, L, sL = map(lambda a: np.asarray(a, dtype=float), (d, L, sL))
    if len(d) < 2:
        return None
    w = 1 / np.maximum(sL, 1e-9)
    A = np.vstack([d, -np.ones_like(d)]).T * w[:, None]
    coef, *_ = np.linalg.lstsq(A, L * w, rcond=None)
    cov = np.linalg.inv(A.T @ A)
    if len(d) > 2:
        resid = (L - (coef[0] * d - coef[1])) * w
        cov = cov * max(float(np.sum(resid ** 2) / (len(d) - 2)), 1.0)
    G, c = coef           # L = G d - c, d0 = c / G
    d0 = c / G
    J = np.array([-c / G ** 2, 1 / G])
    sd0 = float(np.sqrt(J @ cov @ J))
    return dict(gain=estimate(G, np.sqrt(cov[0, 0])), offset=estimate(d0, sd0))


# ---------------- aux results ----------------

def curve_diff_sigma(curve, dy, dy_ref=None):
    """standard error of log s(dy) - log s(dy_ref) from the response curve fit
    (dy_ref None: of log s(dy) alone, i.e. relative to the units of the primary ruler)"""
    if not (np.isfinite(dy) and dy > 0):
        return np.nan
    r = curve.rows(np.log([dy]))[0]
    if dy_ref is not None and np.isfinite(dy_ref) and dy_ref > 0:
        r = r - curve.rows(np.log([dy_ref]))[0]
    return float(np.sqrt(max(r @ curve.cov @ r, 0.0)))


def aux_results(seq, stats, lin, curve):
    steps = seq["steps"]
    s, sg, ok = lin["s"], lin["sigma"], lin["valid_abs"]
    tm = stats["t_mid"]
    out = {}

    # exponential PWM curve, normalized to the linear-255 anchors (interpolated in time: drift)
    exp_idx = [i for i, st in enumerate(steps) if st["tag"] == "exp"]
    anc = [i for i, st in enumerate(steps) if st["tag"] == "anchor" and ok[i]]
    points = []
    if len(anc) >= 2:
        ta, sa, sa_sig = tm[anc], s[anc], sg[anc] / s[anc]
        norm = "anchors"
        dy_anchor = float(np.median(stats["signal"][anc]))
    else:
        norm = "ruler (no unsaturated anchors)"
        dy_anchor = None
    for i in exp_idx:
        p = steps[i]["p"]
        if len(anc) >= 2:
            a = float(np.interp(tm[i], ta, sa))
            arel = float(np.interp(tm[i], ta, sa_sig))
        else:
            a, arel = 255.0, 0.0
        f = s[i] / a
        # camera noise of the step and the anchor, plus the response curve between the two
        crel = curve_diff_sigma(curve, stats["signal"][i], dy_anchor)
        sf = abs(f) * np.sqrt((sg[i] / s[i]) ** 2 + arel ** 2 + crel ** 2) if s[i] > 0 else np.nan
        points.append(dict(p=p, step=i, f=_val(f), sigma=_val(sf),
                          valid=bool(ok[i] and np.isfinite(f) and f > 0),
                          below_ruler=bool(lin["below_ruler"][i]), above_ruler=bool(lin["above_ruler"][i])))
    out["exp_curve"] = dict(normalization=norm, anchors=[dict(step=i, t_ms=float(tm[i]), s=float(s[i]))
                                                         for i in anc], points=points)
    if len(anc) >= 2:
        out["exp_curve"]["anchor_drift"] = float(s[anc[-1]] / s[anc[0]] - 1)

    # loneoceans' rows (5 mA, CUR green 1): linear equivalent q via the linear rows of the same block
    rr = [i for i, st in enumerate(steps) if st["tag"] == "ruler-row" and ok[i]]
    rows = []
    if rr:
        q = np.array([steps[i]["q"] for i in rr], dtype=float)
        ratio = s[rr] / q
        w = 1 / np.maximum(sg[rr] / q, 1e-12) ** 2
        k = float(np.average(ratio, weights=w))           # light per linear q at CUR 1
        krel = float(1 / np.sqrt(w.sum())) / k
        if len(rr) > 1:
            krel = max(krel, float(np.std(ratio / k, ddof=1) / np.sqrt(len(rr))))
    for i, st in enumerate(steps):
        if st["tag"] != "exp-row":
            continue
        if not rr:
            rows.append(dict(p=st["p"], step=i, **estimate(np.nan, np.nan, False)))
            continue
        qe = s[i] / k
        crel = curve_diff_sigma(curve, stats["signal"][i], float(np.median(stats["signal"][rr])))
        sq = abs(qe) * np.sqrt((sg[i] / s[i]) ** 2 + krel ** 2 + crel ** 2) if s[i] > 0 else np.nan
        rows.append(dict(p=st["p"], step=i, q_equivalent=estimate(qe, sq, ok[i]),
                         fraction=estimate(qe / 255, sq / 255, ok[i]),
                         **estimate(qe / 255, sq / 255, ok[i])))
    out["lone_rows"] = dict(reference="linear PWM at 5 mA, CUR green 1 (block lone-rows)", rows=rows)

    # current range ratios: candidate PWM q* matching the full-PWM reference of the lower range
    ranges = {}
    for blk in sorted({st["block"] for st in steps if st["block"].startswith("range-")}):
        m = re.match(r"range-(\d+)-(\d+)", blk)
        zc = zero_crossing(seq, lin, blk, "q")
        ranges[f"{m.group(1)}-{m.group(2)}"] = dict(
            q_match=zc, ratio=_ratio(zc, lambda q: 255.0 / q, lambda q: -255.0 / q ** 2),
            nominal=int(m.group(2)) / int(m.group(1)))
    out["ranges"] = ranges

    # CUR linearity check: s(c) / s(15) vs c / 15 at linear PWM 255
    rc = [i for i, st in enumerate(steps) if st["tag"] == "ruler-cur"]
    full = [i for i in rc if steps[i]["c"] == 15 and ok[i]]
    chk = []
    if full:
        f15 = s[full[0]]
        for i in rc:
            c = steps[i]["c"]
            chk.append(dict(c=c, **estimate(s[i] / f15 / (c / 15), sg[i] / f15 / (c / 15), ok[i])))
    out["cur_linearity"] = chk
    return out


# ---------------- main LED results ----------------

def main_results(seq, stats, lin):
    steps = seq["steps"]
    s, sg, ok = lin["s"], lin["sigma"], lin["valid"]
    out = {}
    for prefix, name in (("path23-d", "path23"), ("path12-d", "path12")):
        per = []
        for blk in sorted({st["block"] for st in steps if st["block"].startswith(prefix)},
                          key=lambda b: int(b[len(prefix):])):
            d = int(blk[len(prefix):])
            zc = zero_crossing(seq, lin, blk, "a")
            # light of the reference in candidate-path DAC counts at 1.024 V (nominal Vref ratio)
            Lref = _ratio(zc, lambda a: a * NOMINAL_VREF, lambda a: NOMINAL_VREF)
            R = _ratio(zc, lambda a: a * NOMINAL_VREF / d, lambda a: NOMINAL_VREF / d)
            per.append(dict(block=blk, d=d, a_match=zc, L_ref=Lref, ratio=R))
        good = [p for p in per if p["L_ref"]["valid"]]
        fit = fit_gain_offset([p["d"] for p in good], [p["L_ref"]["value"] for p in good],
                              [p["L_ref"]["sigma"] for p in good]) if len(good) >= 2 else None
        out[name] = dict(per_dac=per, fit=fit)

    if any(st["block"] == "vref" for st in steps):
        zc = zero_crossing(seq, lin, "vref", "a")
        ref_dac = next(st["dac"] for st in steps if st["block"] == "vref" and st["tag"] == "ref")
        vr = _ratio(zc, lambda a: a / ref_dac, lambda a: 1 / ref_dac)
        out["vref"] = dict(a_match=zc, ref_dac=ref_dac, ratio=vr,
                           ratio_vs_nominal=_ratio(vr, lambda r: r / NOMINAL_VREF, lambda r: 1 / NOMINAL_VREF),
                           nominal=NOMINAL_VREF)

    levels = []
    prev = None
    ok = lin["valid_abs"]
    for i, st in enumerate(steps):
        if st["tag"] != "level":
            continue
        row = dict(level=st["level"], step=i, path=st["path"], vref=st["vref"], dac=st["dac"],
                   s=estimate(s[i], sg[i], ok[i]))
        if prev is not None:
            j = prev["step"]
            r = s[i] / s[j]
            sr = abs(r) * np.hypot(sg[i] / s[i], sg[j] / s[j])
            row["ratio_to_previous"] = estimate(r, sr, ok[i] and ok[j])
            if (prev["path"], prev["vref"]) == (st["path"], st["vref"]) and st["path"] != 3:
                row["ratio_nominal"] = st["dac"] / prev["dac"]
        levels.append(row)
        prev = row
    out["ramp"] = levels
    return out


# ---------------- one recording ----------------

def analyze_recording(rec, seq, channel="g", quadratic=True):
    model, timing = find_timing(rec, seq, channel, quadratic=quadratic)
    warnings = list(rec.warnings)
    if "warning" in timing:
        warnings.append(timing["warning"])
    warnings += rec.check_settings(model.t(0), model.t(seq["total_ticks"]))
    if model.t(0) < rec.t[0]:
        warnings.append("the recording starts after the sequence start (preview cut)")
    if model.t(seq["total_ticks"]) > rec.t[-1]:
        warnings.append("the recording ends before the sequence end")
    stats = segment(rec, seq, model, channel)
    curve, rinfo = build_response(seq, stats)
    lin = linearize(curve, stats)
    if not rinfo["units_absolute"]:
        warnings.append(f"primary ruler group {rinfo['primary']} unusable; units are relative to "
                        f"{rinfo['primary_used']}")
    notes = list(rec.notes)
    if rinfo["skipped"]:
        notes.append(f"ruler groups without overlap with the ruler range, not used for the camera "
                     f"response: {rinfo['skipped']}")
    n_sat = int(np.sum(stats["saturated"] & np.array([st["kind"] != DARK and not st["block"].startswith(("sync", "preview"))
                                                       for st in seq["steps"]])))
    results = aux_results(seq, stats, lin, curve) if seq["name"] == "aux" else main_results(seq, stats, lin)
    return dict(label=rec.label, name=rec.name, channel=channel, timing=timing, warnings=warnings,
                notes=notes,
                dark=dict(mean=float(np.nanmean(stats["dark"])), sem=float(stats["dark_sem"]),
                          noise_per_frame=float(stats["noise"])),
                n_saturated_steps=n_sat, response=rinfo, results=results,
                _curve=curve, _stats=stats, _lin=lin, _rec_t=rec.t, _rec_v=rec.channel(channel))


def step_table(seq, a):
    st, lin = a["_stats"], a["_lin"]
    rows = []
    keys = ("q", "p", "c", "a", "ref", "level", "flash", "path", "vref", "dac", "imax", "linear", "cur", "pwm")
    for i, s in enumerate(seq["steps"]):
        r = dict(index=i, block=s["block"], tag=s["tag"], kind=s["kind"],
                 **{k: s[k] for k in keys if k in s},
                 t_lo_ms=_val(st["t_lo"][i]), t_hi_ms=_val(st["t_hi"][i]), n=int(st["n"][i]),
                 y=_val(st["mean"][i]), sem=_val(st["sem"][i]), sat=_val(st["sat"][i]),
                 dark=_val(st["dark"][i]), signal=_val(st["signal"][i]),
                 s=_val(lin["s"][i]), sigma=_val(lin["sigma"][i]), valid=bool(lin["valid"][i]))
        rows.append(r)
    return rows
