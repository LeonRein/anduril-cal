"""Results of one recording: everything in linearized light units (see response.py)."""

import re

import numpy as np

from .io import DARK, LEDS, MAIN, aux_led, step_channel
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
                         valid=bool(ok[i] and ok[r0] and ok[r1] and np.isfinite(rel)),
                         _dref=float(-0.5 * s[i] / ref ** 2)))       # d rel / d s(each ref)
    res = dict(block=block, points=rows)          # (keys starting with _ are not written)
    v = [r for r in rows if r["valid"]]
    if len(v) < 3:
        res.update(estimate(np.nan, np.nan, False), note="too few valid comparison points")
        return res
    v.sort(key=lambda r: r["x"])
    x = np.array([r["x"] for r in v], dtype=float)
    y = np.array([r["rel"] for r in v])
    e = np.array([max(r["sigma"], 1e-5) for r in v])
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
    vs = v[lo:hi]
    # covariance: neighbouring candidates share a reference step
    C = np.diag(es ** 2)
    for j in range(len(vs)):
        for k in range(j + 1, len(vs)):
            for r in set(vs[j]["refs"]) & set(vs[k]["refs"]):
                C[j, k] = C[k, j] = vs[j]["_dref"] * vs[k]["_dref"] * sg[r] ** 2
    W = np.linalg.inv(C)
    xm = xs.mean()
    A = np.vstack([np.ones_like(xs), xs - xm]).T
    cov = np.linalg.inv(A.T @ W @ A)
    coef = cov @ A.T @ W @ ys
    resid = ys - A @ coef
    dof = max(len(xs) - 2, 1)
    chi2 = float(resid @ W @ resid / dof)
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


def _setting_key(st):
    led = aux_led(st)
    return (f"{st['imax']}mA", f"{LEDS[led].upper()}{st['cur'][led]}") if led is not None else None


def exp_series(seq, stats, lin, curves, chans, rinfos, block):
    """f(p) of the exponential PWM steps of one block: light / light of linear PWM 255 at the same
    IMAX / CUR / LED. Normalized by the block's anchors (interpolated in time: corrects slow drift);
    without unsaturated anchors by the linear ruler of the same setting (f = s / (255 * scale))."""
    steps = seq["steps"]
    s, sg, ok = lin["s"], lin["sigma"], lin["valid_abs"]
    tm = stats["t_mid"]
    exp_idx = [i for i, st in enumerate(steps) if st["block"] == block and st["tag"] == "exp"]
    st0 = steps[exp_idx[0]]
    led = aux_led(st0)
    ch = chans[exp_idx[0]]
    curve = curves.get(ch)
    setting = _setting_key(st0)
    anc = [i for i, st in enumerate(steps) if st["block"] == block and st["tag"] == "anchor" and ok[i]]
    out = dict(block=block, led=LEDS[led] if led is not None else None, channel=ch,
               imax=st0["imax"], cur=st0["cur"][led] if led is not None else None)
    full, full_rel, dy_ref = None, 0.0, None
    if len(anc) >= 2:
        ta, sa, sa_sig = tm[anc], s[anc], sg[anc] / s[anc]
        out["normalization"] = "anchors"
        dy_ref = float(np.median(stats["signal"][anc]))
        out["anchor_drift"] = float(s[anc[-1]] / s[anc[0]] - 1)
    else:
        # the ruler group of the same setting (same block preferred) in this channel's response
        groups = (rinfos.get(ch) or {}).get("groups", [])
        match = [g for g in groups if tuple(g["key"][1:]) == setting]
        match.sort(key=lambda g: g["key"][0] != block)
        if match:
            g = match[0]
            full, full_rel = 255.0 * g["scale"], g.get("scale_rel_sigma", 0.0)
            out["normalization"] = f"ruler {'/'.join(g['key'])} (no unsaturated anchors)"
        else:
            out["normalization"] = "none (no unsaturated anchors and no ruler of the same setting)"
    out["anchors"] = [dict(step=i, t_ms=float(tm[i]), s=float(s[i])) for i in anc]
    points = []
    for i in exp_idx:
        p = steps[i]["p"]
        if len(anc) >= 2:
            a = float(np.interp(tm[i], ta, sa))
            arel = float(np.interp(tm[i], ta, sa_sig))
        elif full is not None:
            a, arel = full, full_rel
        else:
            points.append(dict(p=p, step=i, f=None, sigma=None, valid=False))
            continue
        f = s[i] / a
        # camera noise of the step and the anchor, plus the response curve between the two
        crel = curve_diff_sigma(curve, stats["signal"][i], dy_ref) if curve is not None else np.nan
        sf = abs(f) * np.sqrt((sg[i] / s[i]) ** 2 + arel ** 2 + crel ** 2) if s[i] > 0 else np.nan
        # the part common to many points (normalization, response curve): it does not average out
        scorr = abs(f) * np.sqrt(arel ** 2 + crel ** 2) if np.isfinite(crel) else np.nan
        points.append(dict(p=p, step=i, f=_val(f), sigma=_val(sf), sigma_corr=_val(scorr),
                           valid=bool(ok[i] and np.isfinite(f) and f > 0 and np.isfinite(sf)),
                           below_ruler=bool(lin["below_ruler"][i]), above_ruler=bool(lin["above_ruler"][i])))
    out["points"] = points
    return out


def aux_results(seq, stats, lin, curves, chans, rinfos):
    steps = seq["steps"]
    s, sg, ok = lin["s"], lin["sigma"], lin["valid_abs"]
    out = {}
    blocks = []
    for st in steps:
        if st["tag"] == "exp" and st["block"] not in blocks:
            blocks.append(st["block"])
    out["exp_series"] = [exp_series(seq, stats, lin, curves, chans, rinfos, b) for b in blocks]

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

COMBINED_KEYS = ("mean", "sem", "std", "n", "sat", "dark", "signal", "saturated")
LIN_KEYS = ("s", "sigma", "sigma_curve", "valid", "valid_abs", "below_ruler", "above_ruler")


def _by_channel(per, chans, default, keys):
    """one per-step table taking every step's row from the camera channel that measures it"""
    out = {}
    for k in keys:
        out[k] = np.array([per[c or default][k][i] for i, c in enumerate(chans)])
    return out


def analyze_recording(rec, seq, channel=None, quadratic=True):
    """channel: camera channel for main LED steps (default: the app's channel if r/g/b, else g).
    Aux steps use the channel of their LED's color."""
    if rec.sequence and rec.sequence != seq["name"]:
        raise ValueError(f"{rec.name}: recorded for sequence {rec.sequence!r}, not {seq['name']!r}")
    if channel is None:
        channel = rec.app_channel if rec.app_channel in ("r", "g", "b") else "g"
    model, timing = find_timing(rec, seq, quadratic=quadratic)
    warnings = list(rec.warnings)
    notes = list(rec.notes)
    if "warning" in timing:
        warnings.append(timing["warning"])
    preview_end = sum(s["ticks"] for s in seq["steps"] if s["block"] == "preview")
    w, n = rec.check_settings(model.t(0), model.t(seq["total_ticks"]), model.t(preview_end))
    warnings += w
    notes += n
    if model.t(0) < rec.t[0]:
        warnings.append("the recording starts after the sequence start (preview cut)")
    if model.t(seq["total_ticks"]) > rec.t[-1]:
        warnings.append("the recording ends before the sequence end")

    chans = [step_channel(s, channel) for s in seq["steps"]]
    used = [c for c in "rgb" if c in chans] + [c for c in dict.fromkeys(chans) if c and c not in "rgb"]
    default = "g" if "g" in used else used[0]
    per, curves, rinfos, lins = {}, {}, {}, {}
    for c in used:
        per[c] = segment(rec, seq, model, c)
        mask = np.array([x == c for x in chans])
        try:
            curves[c], rinfos[c] = build_response(seq, per[c], step_mask=mask)
            lins[c] = linearize(curves[c], per[c])
        except ValueError as e:
            warnings.append(f"camera channel {c}: no camera response ({e}); its {int(mask.sum())} steps "
                            "are not used")
            nan = np.full(len(chans), np.nan)
            lins[c] = dict(s=nan, sigma=nan, sigma_curve=nan, valid=np.zeros(len(chans), bool),
                           valid_abs=np.zeros(len(chans), bool), below_ruler=np.zeros(len(chans), bool),
                           above_ruler=np.zeros(len(chans), bool))
            continue
        ri = rinfos[c]
        if not ri["units_absolute"]:
            warnings.append(f"channel {c}: primary ruler group {ri['primary']} unusable; units are relative "
                            f"to {ri['primary_used']}")
        if ri["skipped"]:
            notes.append(f"channel {c}: ruler groups without overlap with the ruler range, not used for the "
                         f"camera response: {ri['skipped']}")
    stats = _by_channel(per, chans, default, COMBINED_KEYS)
    stats["dark_sem"] = np.array([per[c or default]["dark_sem"][i] for i, c in enumerate(chans)])
    for k in ("t_lo", "t_hi", "t_mid"):
        stats[k] = per[default][k]
    stats["noise"] = per[default]["noise"]
    lin = _by_channel(lins, chans, default, LIN_KEYS)

    measured = np.array([st["kind"] != DARK and not st["block"].startswith(("sync", "preview"))
                         for st in seq["steps"]])
    n_sat = int(np.sum(stats["saturated"] & measured))
    n_empty = int(np.sum((stats["n"] == 0) & measured))
    if n_empty:
        warnings.append(f"{n_empty} measurement steps without usable frames")
    if seq["name"] == "aux":
        results = aux_results(seq, stats, lin, curves, chans, rinfos)
    else:
        results = main_results(seq, stats, lin)
        # second pass: path 3 becomes a ruler with the offset from the path 2 -> 3 comparison
        # (x = DAC - d0), so that the brightest ramp levels (above path 2 at 1023 / 2.5 V) are
        # inside the ruler range. The comparisons are kept from the first pass.
        fit = results["path23"]["fit"]
        c = channel
        if fit and fit["offset"]["valid"] and c in curves:
            d0 = fit["offset"]["value"]
            p3 = [(i, s["dac"] - d0) for i, s in enumerate(seq["steps"])
                  if s["kind"] == MAIN and s["path"] == 3 and chans[i] == c
                  and not s["block"].startswith(("sync", "preview")) and s["dac"] - d0 > 0]
            mask = np.array([x == c for x in chans])
            try:
                curve2, ri2 = build_response(seq, per[c], step_mask=mask,
                                             extra_groups={("all", "path3", "1.024V-d0"): p3})
            except ValueError:
                curve2 = None
            if curve2 is not None:
                curves[c], rinfos[c] = curve2, ri2
                rinfos[c]["path3_offset_used"] = d0
                lins[c] = linearize(curve2, per[c])
                lin = _by_channel(lins, chans, default, LIN_KEYS)
                results["ramp"] = main_results(seq, stats, lin)["ramp"]
    main_ch = default if seq["name"] == "aux" else channel
    return dict(label=rec.label, name=rec.name, channel=channel, pass_kind=rec.pass_kind,
                exposure_factor=rec.exposure_factor, timing=timing, warnings=warnings, notes=notes,
                step_channels=chans,
                dark={c: dict(mean=float(np.nanmean(per[c]["dark"])), sem=float(np.median(per[c]["dark_sem"])),
                              noise_per_frame=float(per[c]["noise"])) for c in used},
                n_saturated_steps=n_sat, response=rinfos.get(main_ch), responses=rinfos, results=results,
                _curve=curves.get(main_ch), _curves=curves, _stats=stats, _lin=lin, _rec_t=rec.t,
                _rec=rec, _used=used)


def step_table(seq, a):
    st, lin = a["_stats"], a["_lin"]
    rows = []
    keys = ("q", "p", "c", "a", "ref", "level", "flash", "path", "vref", "dac", "imax", "linear", "cur", "pwm")
    for i, s in enumerate(seq["steps"]):
        r = dict(index=i, block=s["block"], tag=s["tag"], kind=s["kind"], channel=a["step_channels"][i],
                 **{k: s[k] for k in keys if k in s},
                 t_lo_ms=_val(st["t_lo"][i]), t_hi_ms=_val(st["t_hi"][i]), n=int(st["n"][i]),
                 y=_val(st["mean"][i]), sem=_val(st["sem"][i]), sat=_val(st["sat"][i]),
                 dark=_val(st["dark"][i]), signal=_val(st["signal"][i]),
                 s=_val(lin["s"][i]), sigma=_val(lin["sigma"][i]), valid=bool(lin["valid"][i]))
        rows.append(r)
    return rows
