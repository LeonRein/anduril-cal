"""Time-resolved level changes of the main LED (switch run, docs/RUNS.md): brightness dips.

The light's main LED visibly dips for a moment when the ramp goes up across certain levels (power path
switches 5 -> 6 and 50 -> 51, perhaps the Vref switches 3 -> 4 and 38 -> 39), not when it goes down.
The switch sections measure every such transition up and down, repeated, with four switching methods
(anduril, dac0, safe, kick), and continuous ramps (one level per tick) with every method.

Signal: approximately linear light per frame: raw sections as recorded (linear), hs sections (240 fps
video, gamma encoded, AE locked) through the sRGB decoding curve (Recording.light; the phone's video
tone curve is not known exactly, so relative values are uncertain by a few %), minus the dark level
of the sync's dark steps. Times from the section's timing fit (timing.find_timing); frame times are
the middle of each exposure, and every frame averages the light over its exposure.

Transitions (blocks switch-<a>-<b>-<method>, steps tagged up / down whose level differs from the
previous step's): settled levels `old` and `new` = median over 40..90 % of each step (200..450 ms of a
0.5 s step); the profile from -50 to +400 ms around the step boundary relative to `new`, and
- dip depth: 1 - min / min(old, new) over all frames whose exposure ends after the boundary (a frame
  straddling the boundary averages old and new, both >= min(old, new): it can only show a real dip);
  a dip if the depth is > DIP_MIN and > DIP_Z x the relative frame noise of the settled levels,
- dip duration: time from the boundary until the light (3-frame running median) stays >= 95 % of
  the new level going up, of min(old, new) going down (reported for dips; `below_ms` always),
- overshoot: max / new - 1 over the frames fully after the boundary,
- settling time: until the light stays within max(2 %, 3 sigma) of `new`,
- a fit of the dip shape new x (1 - D exp(-(t - t0) / tau)) (frame-averaged): D (fraction lost at the
  onset), the recovery time constant tau and the onset t0 (within +-4 ms of the boundary).
Aggregated per (pair, direction, method) with the spread over the repetitions.

Ramps (blocks ramp-<method>: settle, then 3x ramp-up / top / ramp-down / bottom, one level per tick):
per-level light from all ramp frames (robust, the staircase averaged over each frame's exposure, a
small smoothness penalty against the oscillation of a deconvolution with timing errors), made
non-decreasing (isotonic); then per frame the lowest / highest level its exposure can see: light below
the lowest is a dip, above the highest a spike, reported per level boundary and pass as signed
deviations; a dip spanning several boundaries is reported at its onset (see ramp_analysis).
"""

import numpy as np

from .io import DARK, LEVEL, is_probe
from .timing import find_timing

PROFILE_MS = (-50.0, 400.0)
SETTLED = (0.4, 0.9)          # part of a step used for its settled level
DIP_MIN = 0.05                # a dip: more than 5 % below min(old, new) ...
DIP_Z = 5.0                   # ... and more than 5 sigma of the frame noise
RECOVER = 0.95                # dip duration: until the light stays >= 95 % of the reference
SETTLE_BAND = 0.02            # settling time: until the light stays within +-2 % (or 3 sigma) of `new`
TAU_GRID_MS = np.geomspace(2.0, 400.0, 48)
RAMP_PASS_TAIL_MS = 300.0
RAMP_MIN = 0.10               # ramp dips / spikes are reported from 10 % (few-% wiggles at every level change)
ONSET_MS = 4.0                # the dip fit's onset may differ from the fitted step boundary by this much     # a ramp pass is scanned into the following hold by this much


def is_switch_section(seq):
    return any(s["block"].startswith(("switch-", "ramp-")) for s in seq["steps"])


def block_info(block):
    """'switch-50-51-kick' -> ('switch', (50, 51), 'kick'); 'ramp-dac0' -> ('ramp', None, 'dac0')"""
    parts = block.split("-")
    if parts[0] == "switch" and len(parts) >= 4:
        return "switch", (int(parts[1]), int(parts[2])), "-".join(parts[3:])
    if parts[0] == "ramp" and len(parts) >= 2:
        return "ramp", None, "-".join(parts[1:])
    return None, None, None


# ---------------- signal ----------------

def _windows(model, steps, idx, part=SETTLED):
    lo = np.array([model.t(steps[i]["start_tick"] + part[0] * steps[i]["ticks"]) for i in idx])
    hi = np.array([model.t(steps[i]["start_tick"] + part[1] * steps[i]["ticks"]) for i in idx])
    return lo, hi


def pick_channel(rec, seq, channel=None):
    """the camera channel for the main LED: the given one (r/g/b), else the brightest in the setup
    window (white LED: usually g)"""
    if channel in ("r", "g", "b"):
        return channel
    m = rec.measure_frames
    med = {c: float(np.nanmedian(rec.light(c)[m])) for c in "rgb"}
    return max(med, key=med.get)


def section_signal(rec, seq, model, channel):
    """(t, v, E, sat, dark, dark_noise): frames used for measurements, approximately linear light minus
    the dark level (median of the DARK steps' frames, not the probe's), exposure (ms) per frame"""
    m = rec.measure_frames
    t = rec.t[m]
    v = rec.light(channel)[m]
    E = rec.frame_exposure()
    E = E[m] if E is not None else np.zeros(len(t))
    sat = rec.sat[m]
    steps = seq["steps"]
    dark_idx = [i for i, s in enumerate(steps) if s["kind"] == DARK and not is_probe(s)]
    lo, hi = _windows(model, steps, dark_idx, (0.2, 0.8))
    sel = np.zeros(len(t), bool)
    for a, b in zip(lo, hi):
        sel |= (t >= a) & (t <= b)
    if sel.sum() >= 3:
        dark = float(np.median(v[sel]))
        dn = float(1.4826 * np.median(np.abs(v[sel] - dark)))
    else:
        dark, dn = 0.0, 0.0
    return t, v - dark, E, sat, dark, dn


def running_median3(x):
    if len(x) < 3:
        return x.copy()
    y = x.copy()
    y[1:-1] = np.median(np.vstack([x[:-2], x[1:-1], x[2:]]), axis=0)
    return y


def exp_avg(t, E, t0, tau):
    """mean of exp(-(s - t0) / tau) [s >= t0] over each frame's exposure [t - E/2, t + E/2]"""
    lo = t - E / 2
    hi = t + E / 2
    out = np.zeros(len(t))
    pt = E <= 1e-9
    if pt.any():
        x = t[pt] - t0
        out[pt] = np.where(x >= 0, np.exp(-np.clip(x, 0, None) / tau), 0.0)
    w = ~pt
    if w.any():
        a = np.maximum(lo[w], t0)
        b = hi[w]
        val = tau / E[w] * (np.exp(-(a - t0) / tau) - np.exp(-(b - t0) / tau))
        out[w] = np.where(b > t0, val, 0.0)
    return out


def fit_dip(t, E, v, m, scale, t0, sigma):
    """v ~ m - D scale g(t; t0, tau), g the frame-averaged exp(-(t - t0) / tau) after t0: the dip as a
    fraction D of `scale` lost at t0, recovering with tau. Grid over tau, D by least squares.
    Returns dict(D, tau_ms, chi2) or None"""
    best = None
    w = 1.0 / np.maximum(sigma, 1e-12) ** 2
    y = m - v
    for tau in TAU_GRID_MS:
        g = exp_avg(t, E, t0, tau) * scale
        den = float(np.sum(w * g * g))
        if den <= 0:
            continue
        D = float(np.sum(w * g * y) / den)
        chi2 = float(np.sum(w * (y - D * g) ** 2))
        if best is None or chi2 < best["chi2"]:
            best = dict(D=D, tau_ms=float(tau), chi2=chi2, sigma_D=float(1 / np.sqrt(den)))
    if best is not None:
        best["chi2_reduced"] = best["chi2"] / max(len(t) - 2, 1)
    return best


# ---------------- transitions of the switch blocks ----------------

def _settled(t, v, lo, hi):
    """median and robust frame noise (MAD, at least half the standard deviation: quantized values can
    have a MAD of 0)"""
    sel = (t >= lo) & (t <= hi)
    if sel.sum() < 2:
        return np.nan, np.nan, int(sel.sum())
    x = v[sel]
    med = float(np.median(x))
    sd = max(1.4826 * float(np.median(np.abs(x - med))), 0.5 * float(np.std(x, ddof=1)))
    return med, sd, int(sel.sum())


def transitions(seq, model, t, v, E, sat, frame_ms):
    steps = seq["steps"]
    out = []
    for i in range(1, len(steps)):
        a, b = steps[i - 1], steps[i]
        if b["tag"] not in ("up", "down") or b["kind"] != LEVEL or a["kind"] != LEVEL:
            continue
        if a.get("level") == b.get("level"):
            continue
        _, pair, method = block_info(b["block"])
        tb = float(model.t(b["start_tick"]))
        lo_a, hi_a = _windows(model, steps, [i - 1])
        lo_b, hi_b = _windows(model, steps, [i])
        old, sd_old, n_old = _settled(t, v, lo_a[0], hi_a[0])
        new, sd_new, n_new = _settled(t, v, lo_b[0], hi_b[0])
        t_end = float(model.t(b["start_tick"] + b["ticks"]))
        direction = "up" if b["level"] > a["level"] else "down"
        row = dict(step=i, block=b["block"], method=method or b.get("method"),
                   pair=list(pair) if pair else sorted([a["level"], b["level"]]), rep=int(b.get("rep", 0)),
                   direction=direction, from_level=a["level"], to_level=b["level"],
                   path=[a.get("path"), b.get("path")], vref=[a.get("vref"), b.get("vref")],
                   dac=[a.get("dac"), b.get("dac")], t_ms=tb, old=old, new=new,
                   ratio=new / old if old and np.isfinite(old) and old > 0 else np.nan,
                   expected_ratio=(b.get("expect") or np.nan) / (a.get("expect") or np.nan),
                   n_settled=[n_old, n_new])
        if not (np.isfinite(old) and np.isfinite(new) and old > 0 and new > 0):
            row.update(valid=False, note="no settled level")
            out.append(row)
            continue
        noise_rel = float(np.nanmax([sd_old / old, sd_new / new]))
        ref = min(old, new)
        win = (t - tb >= PROFILE_MS[0]) & (t - tb <= min(PROFILE_MS[1], t_end - tb))
        tt, vv, EE = t[win], v[win], E[win]
        after = tt + EE / 2 > tb                          # exposure ends after the boundary
        full = tt - EE / 2 >= tb + 1.0 + 0.1 * EE         # exposure starts after the boundary
        row["clipped"] = bool(np.max(sat[win], initial=0.0) > 0.01)
        if after.sum() < 2 or full.sum() < 2:
            row.update(valid=False, note="too few frames after the boundary")
            out.append(row)
            continue
        vmin = float(np.min(vv[after]))
        depth = max(1.0 - vmin / ref, 0.0)
        dip = bool(depth > DIP_MIN and depth > DIP_Z * noise_rel)
        # duration: until the 3-frame running median stays >= RECOVER x the reference level
        thr_ref = new if direction == "up" else ref
        vs = running_median3(vv)
        below = np.nonzero(after & (vs < RECOVER * thr_ref))[0]
        dt = frame_ms
        duration = float(max(tt[below[-1]] + 0.5 * dt - tb, 0.0)) if len(below) else 0.0
        over = float(np.max(vv[full]) / new - 1)
        band = max(SETTLE_BAND, 3 * noise_rel)
        off = np.nonzero(full & (np.abs(vs / new - 1) > band))[0]
        settle = float(max(tt[off[-1]] + 0.5 * dt - tb, 0.0)) if len(off) else 0.0
        row.update(valid=True, noise_rel=noise_rel, min_rel_ref=vmin / ref, min_rel_new=vmin / new,
                   depth=depth, dip=dip, duration_ms=duration if dip else 0.0, below_ms=duration,
                   overshoot=over, overshoot_significant=bool(over > max(DIP_MIN, DIP_Z * noise_rel)),
                   settling_ms=settle, t_min_ms=float(tt[after][np.argmin(vv[after])] - tb))
        if dip:
            # staircase old -> new averaged over the exposure, minus the dip on the new level; the onset
            # is fitted within +-ONSET_MS of the boundary (timing uncertainty, a delayed dip)
            sel = tt + EE / 2 > tb - dt - ONSET_MS
            best = None
            for d0 in np.arange(-ONSET_MS, ONSET_MS + 1e-9, 0.25):
                t0 = tb + d0
                frac_after = np.clip((tt + EE / 2 - t0) / np.maximum(EE, 1e-9), 0, 1)
                frac_after = np.where(EE > 1e-9, frac_after, (tt >= t0).astype(float))
                m_ = old * (1 - frac_after) + new * frac_after
                sig = np.hypot(noise_rel * m_[sel], 1e-9)
                fd = fit_dip(tt[sel], EE[sel], vv[sel], m_[sel], new, t0, sig)
                if fd and (best is None or fd["chi2"] < best[1]["chi2"]):
                    best = (d0, fd)
            if best:
                d0, fd = best
                row["dip_fit"] = dict(D=fd["D"], remaining=1 - fd["D"], tau_ms=fd["tau_ms"], onset_ms=float(d0),
                                      chi2_reduced=fd["chi2_reduced"])
        row["_profile"] = (tt - tb, vv / new)
        out.append(row)
    return out


def _stats(x):
    x = np.asarray([v for v in x if v is not None and np.isfinite(v)], dtype=float)
    if not len(x):
        return None
    return dict(median=float(np.median(x)), min=float(x.min()), max=float(x.max()),
                std=float(x.std(ddof=1)) if len(x) > 1 else 0.0, n=int(len(x)))


def aggregate(trans):
    """per (pair, direction, method): repetitions, dips, depth, duration, overshoot, settling"""
    groups = {}
    for r in trans:
        if not r.get("valid"):
            continue
        k = (tuple(r["pair"]), r["direction"], r["method"])
        groups.setdefault(k, []).append(r)
    rows = []
    for (pair, direction, method), rs in sorted(groups.items(), key=lambda x: (x[0][0], x[0][1] != "up", x[0][2])):
        dips = [r for r in rs if r["dip"]]
        a, b = rs[0]["from_level"], rs[0]["to_level"]
        rows.append(dict(
            pair=list(pair), direction=direction, method=method, n=len(rs), n_dip=len(dips),
            transition=f"{a}→{b}", path=rs[0]["path"], vref=rs[0]["vref"],
            depth=_stats([r["depth"] for r in rs]), min_rel_new=_stats([r["min_rel_new"] for r in rs]),
            duration_ms=_stats([r["duration_ms"] for r in dips]) if dips else None,
            below_ms=_stats([r["below_ms"] for r in rs]),
            overshoot=_stats([r["overshoot"] for r in rs]),
            n_overshoot=int(sum(r["overshoot_significant"] for r in rs)),
            settling_ms=_stats([r["settling_ms"] for r in rs]),
            tau_ms=_stats([r["dip_fit"]["tau_ms"] for r in dips if r.get("dip_fit")]),
            remaining=_stats([r["dip_fit"]["remaining"] for r in dips if r.get("dip_fit")]),
            ratio=_stats([r["ratio"] for r in rs]), expected_ratio=rs[0]["expected_ratio"],
            noise_rel=_stats([r["noise_rel"] for r in rs]),
            clipped=int(sum(r.get("clipped", False) for r in rs))))
    return rows


def verdict(summary):
    """per pair: which direction / method dips, and which methods avoid it"""
    pairs = {}
    for r in summary:
        pairs.setdefault(tuple(r["pair"]), []).append(r)
    out = []
    for pair, rs in pairs.items():
        row = dict(pair=list(pair))
        for d in ("up", "down"):
            ds = [r for r in rs if r["direction"] == d]
            dipping = [r for r in ds if r["n_dip"] > 0]
            row[d] = dict(methods=[r["method"] for r in ds],
                          dips={r["method"]: dict(n_dip=r["n_dip"], n=r["n"],
                                                  depth=r["depth"]["median"] if r["depth"] else None,
                                                  duration_ms=(r["duration_ms"] or {}).get("median"))
                                for r in dipping})
        dip_any = any(row[d]["dips"] for d in ("up", "down"))
        row["dips"] = dip_any
        row["only_up"] = bool(row["up"]["dips"]) and not row["down"]["dips"]
        clean = [m for m in row["up"]["methods"] if m not in row["up"]["dips"]
                 and m not in row["down"]["dips"] and m in row["down"]["methods"]]
        row["avoided_by"] = clean if dip_any else []
        out.append(row)
    return out


# ---------------- continuous ramps ----------------

def _overlap_rows(t, E, edges, n_steps):
    """fraction of each frame's exposure in each step (edges: step start times + end), as a dense
    matrix frames x steps"""
    lo = t - E / 2
    hi = t + E / 2
    W = np.zeros((len(t), n_steps))
    j0 = np.clip(np.searchsorted(edges, lo, side="right") - 1, 0, n_steps - 1)
    j1 = np.clip(np.searchsorted(edges, hi, side="right") - 1, 0, n_steps - 1)
    for f in range(len(t)):
        if E[f] <= 1e-9:
            W[f, j0[f]] = 1.0
            continue
        for j in range(j0[f], j1[f] + 1):
            ov = min(hi[f], edges[j + 1]) - max(lo[f], edges[j])
            if ov > 0:
                W[f, j] = ov / E[f]
    s = W.sum(axis=1)
    return W / np.where(s > 0, s, 1)[:, None]


def isotonic(y, w):
    """weighted least squares non-decreasing fit (pool adjacent violators)"""
    blocks = []
    for yi, wi in zip(y, w):
        blocks.append([yi * wi, wi, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            a = blocks.pop()
            blocks[-1] = [blocks[-1][0] + a[0], blocks[-1][1] + a[1], blocks[-1][2] + a[2]]
    out = []
    for s_, w_, n_ in blocks:
        out += [s_ / w_] * n_
    return np.array(out)


MONOTONE_TOL = 0.03          # level inversions up to 3 % are estimation noise (pooled); larger ones are kept


def monotone(L, w, tol=MONOTONE_TOL):
    """non-decreasing where the unconstrained values invert by less than tol (pooled, as isotonic
    regression); larger inversions are real (a level darker than the one below) and kept"""
    out = np.array(L, dtype=float)
    seg = [[k] for k in range(len(out))]
    changed = True
    while changed:
        changed = False
        for k in range(len(seg) - 1):
            a, b = seg[k], seg[k + 1]
            va = np.average(out[a], weights=w[a])
            vb = np.average(out[b], weights=w[b])
            if vb < va and vb >= va * (1 - tol):
                m = a + b
                out[m] = np.average(out[m], weights=w[m])
                seg[k:k + 2] = [m]
                changed = True
                break
    return out


def ramp_analysis(seq, model, t, v, E, frame_ms, noise_abs, noise_rel, sigma_t=None):
    """dips and spikes in the continuous ramps (blocks ramp-<method>), see the module doc.

    1. Per-level light L(level), one value per level for the whole section, from all ramp frames
       (passes and holds): the median of the frames whose exposure lies inside a level (with the timing
       margin) where there are >= 5, else a robust (Tukey) deconvolution of the staircase averaged over
       each frame's exposure with a small second-difference penalty (60 fps: a frame is as long as a
       level); made non-decreasing where it inverts by < 3 % (estimation noise, pooled); larger
       inversions are kept and reported (`non_monotone`).
    2. Fast ramps read differently going up and down (the real light at 240 fps: up passes ~10-20 %
       above down passes at the same level). Per direction, the ratio of that direction's levels to L as a
       robust line over the levels (Theil-Sen: dips at a few levels, even in most passes, do not enter
       it) gives the staircase of up and of down passes.
    3. Signed deviations, per frame: the lowest and highest level its exposure (widened by the timing
       margin) sees; light below the lowest is a dip, above the highest a spike (only if > DIP_Z sigma).
       Per level boundary and pass the deepest dip (1 - light / min) and highest spike (light / max - 1);
       a dip over several boundaries is reported at its onset (at 60 fps one of two boundaries)."""
    steps = seq["steps"]
    if sigma_t is None:
        sigma_t = 0.3 + 0.1 * frame_ms
    margin = max(1.0, 1.5 * sigma_t)
    blocks = []
    for s in steps:
        k, _, m = block_info(s["block"])
        if k == "ramp" and s["block"] not in blocks:
            blocks.append(s["block"])
    if not blocks:
        return None
    idx = [i for i, s in enumerate(steps) if s["block"] in blocks and s["kind"] == LEVEL]
    levels = sorted({steps[i]["level"] for i in idx})
    lpos = {lv: j for j, lv in enumerate(levels)}
    nl = len(levels)
    tick_ms = 1000.0 / model.rate_hz()

    seg_list, rows = [], []
    for blk in blocks:
        bi = [i for i in idx if steps[i]["block"] == blk]
        edges = np.array([model.t(steps[i]["start_tick"]) for i in bi]
                         + [model.t(steps[bi[-1]]["start_tick"] + steps[bi[-1]]["ticks"])])
        sel = (t - E / 2 >= edges[0] + margin) & (t + E / 2 <= edges[-1] - margin)
        tt, vv, EE = t[sel], v[sel], E[sel]
        dirs = np.array(["up" if steps[i]["tag"] == "ramp-up" else "down" if steps[i]["tag"] == "ramp-down"
                         else "hold" for i in bi])
        Ws = _overlap_rows(tt, EE, edges, len(bi))
        fd = []
        for f in range(len(tt)):
            ds = set(dirs[Ws[f] > 0])
            fd.append(ds.pop() if len(ds) == 1 else "mixed")
        rows.append(dict(t=tt, v=vv, E=EE, lv=np.array([lpos[steps[i]["level"]] for i in bi]), dirs=dirs,
                         fdir=np.array(fd)))
        seg_list.append((blk, bi, edges))
    vv = np.concatenate([r["v"] for r in rows])
    if len(vv) < nl + 5:
        return None
    fdir = np.concatenate([r["fdir"] for r in rows])

    def design(shift):
        """W (frames x levels), Ws per block, inner-step index per frame; frame times minus shift[dir]"""
        Wl, inner = [], []
        for (blk, bi, edges), rw in zip(seg_list, rows):
            ts = rw["t"] - np.array([shift.get(d, 0.0) for d in rw["fdir"]])
            Ws = _overlap_rows(ts, rw["E"], edges, len(bi))
            W = np.zeros((len(ts), nl))
            for j in range(len(bi)):
                W[:, rw["lv"][j]] += Ws[:, j]
            inn = np.full(len(ts), -1)
            for j in range(len(bi)):
                inn[(ts - rw["E"] / 2 >= edges[j] + margin) & (ts + rw["E"] / 2 <= edges[j + 1] - margin)] = j
            rw["ts"], rw["Ws"], rw["inner_step"] = ts, Ws, inn
            Wl.append(W)
            inner.append(np.where(inn >= 0, rw["lv"][np.maximum(inn, 0)], -1))
        return np.vstack(Wl), np.concatenate(inner)

    def fit_levels(W, inner_lv):
        fixed = np.full(nl, np.nan)
        for j in range(nl):
            if (inner_lv == j).sum() >= 5:
                fixed[j] = float(np.median(vv[inner_lv == j]))
        seen = W.sum(axis=0) > 0.5
        free = np.isnan(fixed) & seen
        L = np.where(np.isnan(fixed), 0.0, fixed)
        known = ~np.isnan(fixed)
        if free.any():
            Wf = W[:, free]
            rest = vv - W[:, known] @ fixed[known]
            use = Wf.sum(axis=1) > 0.05
            L[free] = np.linalg.lstsq(Wf[use], rest[use], rcond=None)[0]
            L = np.maximum(L, 1e-6 * np.max(np.abs(L)))
            lam = 10.0                     # second-difference penalty: a 10 % kink costs lam sigmas
            for _ in range(15):
                m = W @ L
                sg = np.sqrt(noise_abs ** 2 + (max(noise_rel, 0.002) * np.abs(m)) ** 2) + 1e-12
                z = (vv - m) / sg
                sc = max(1.4826 * np.median(np.abs(z[use])), 1.0)
                u = z / (4.685 * sc)
                w = np.sqrt(np.where(np.abs(u) < 1, (1 - u ** 2) ** 2, 0.0)) / sg
                ref = np.maximum(np.abs(L), 1e-12)
                pr = [k for k in range(nl - 2) if free[k:k + 3].any()]
                P = np.zeros((len(pr), nl))
                for r_, k in enumerate(pr):
                    P[r_, k:k + 3] = np.array([1.0, -2.0, 1.0]) / (ref[k + 1] * 0.1)
                A = np.vstack([Wf[use] * w[use, None], lam * P[:, free]])
                b = np.concatenate([rest[use] * w[use], -lam * (P[:, known] @ fixed[known])])
                Lf = np.linalg.lstsq(A, b, rcond=None)[0]
                Lnew = L.copy()
                Lnew[free] = np.maximum(Lf, 1e-6 * np.max(np.abs(L)))
                done = np.allclose(Lnew, L, rtol=1e-5, atol=0)
                L = Lnew
                if done:
                    break
        L = np.where(seen & (L > 0), L, np.nan)
        good = np.isfinite(L)
        if not good.all() and good.any():
            L[~good] = np.interp(np.nonzero(~good)[0], np.nonzero(good)[0], L[good])
        return L, known

    def fit_levels_masked(W, inner_lv, msk):
        nonlocal vv
        keep = vv
        try:
            vv = keep[msk]
            return fit_levels(W[msk], inner_lv[msk])
        finally:
            vv = keep

    W, inner = design({})
    L, known = fit_levels(W, inner)
    nonmono = [dict(level=levels[j], ratio_to_below=float(L[j] / L[j - 1])) for j in range(1, nl) if L[j] <= L[j - 1]]
    wts = np.maximum(W.sum(axis=0), 1e-3)
    Lm = monotone(L, wts)
    # per direction: fast ramps read differently going up and down (real light at 240 fps: up passes
    # ~10-20 % above down passes); the ratio to L as a robust (Theil-Sen) line over the levels: dips at a
    # few levels, even in most passes, do not enter it
    Ld = {}
    for d in ("up", "down"):
        msk = fdir == d
        r = np.ones(nl)
        if msk.sum() > nl:
            x, _ = fit_levels_masked(W, inner, msk)
            r = np.where(np.isfinite(x), np.log(x / Lm), np.nan)
            ok_ = np.isfinite(r)
            if ok_.sum() >= 3:      # Theil-Sen line over the levels (robust: a few dipping levels do not count)
                xi, yi = np.nonzero(ok_)[0].astype(float), r[ok_]
                sl = [(yi[b] - yi[a]) / (xi[b] - xi[a]) for a in range(len(xi)) for b in range(a + 1, len(xi))]
                slope = float(np.median(sl))
                icp = float(np.median(yi - slope * xi))
                r = np.exp(icp + slope * np.arange(nl))
            else:
                r = np.ones(nl)
        Ld[d] = monotone(Lm * r, wts)
    level_values = [dict(level=lv, L=float(L[j]), L_monotone=float(Lm[j]), L_up=float(Ld["up"][j]),
                         L_down=float(Ld["down"][j]), frames=float(wts[j]),
                         source="inner frames" if known[j] else "deconvolution") for j, lv in enumerate(levels)]
    thr = max(RAMP_MIN, DIP_Z * noise_rel)

    passes, events, bounds = [], [], []
    for (blk, bi, edges), rw in zip(seg_list, rows):
        _, _, method = block_info(blk)
        tt, ts, vb, EE, lv_of = rw["t"], rw["ts"], rw["v"], rw["E"], rw["lv"]
        plat = np.array([(Ld[d_] if d_ in Ld else Lm)[k] for d_, k in zip(rw["dirs"], lv_of)])
        mb = rw["Ws"] @ plat
        j0 = np.clip(np.searchsorted(edges, ts - EE / 2 - margin, side="right") - 1, 0, len(bi) - 1)
        j1 = np.clip(np.searchsorted(edges, ts + EE / 2 + margin, side="right") - 1, 0, len(bi) - 1)
        lo = np.array([plat[a:b + 1].min() for a, b in zip(j0, j1)])
        hi = np.array([plat[a:b + 1].max() for a, b in zip(j0, j1)])
        sgf = np.sqrt(noise_abs ** 2 + (noise_rel * np.abs(mb)) ** 2) + 1e-12
        # only significant deviations count (dim levels: the dark noise)
        dn = np.where((vb - lo) / sgf < -DIP_Z, vb / lo - 1, np.maximum(vb / lo - 1, 0.0))
        up = np.where((vb - hi) / sgf > DIP_Z, vb / hi - 1, np.minimum(vb / hi - 1, 0.0))
        owner = np.searchsorted(edges, ts + EE / 2 + margin, side="right") - 1
        runs = []
        for j, i in enumerate(bi):
            tag = steps[i]["tag"]
            if tag not in ("ramp-up", "ramp-down"):
                continue
            if runs and runs[-1]["tag"] == tag and runs[-1]["js"][-1] == j - 1:
                runs[-1]["js"].append(j)
            else:
                runs.append(dict(tag=tag, js=[j], rep=int(steps[i].get("rep", 0))))
        for run in runs:
            js = run["js"]
            direction = "up" if run["tag"] == "ramp-up" else "down"
            jb = list(js) + ([js[-1] + 1] if js[-1] + 1 < len(bi) else [])
            t0 = edges[js[0]] - tick_ms
            t1 = edges[min(js[-1] + 2, len(edges) - 1)] + RAMP_PASS_TAIL_MS
            selp = (ts >= t0) & (ts <= t1)
            p = dict(block=blk, method=method, direction=direction, rep=run["rep"],
                     levels=[steps[bi[js[0]]]["level"], steps[bi[js[-1]]]["level"]], n_frames=int(selp.sum()),
                     boundaries=[], dips=[], spikes=[])
            prev_dip = None
            for j in jb:
                if j == 0:
                    continue
                a_, b_ = steps[bi[j - 1]], steps[bi[j]]
                if a_["level"] == b_["level"]:
                    continue
                f = np.nonzero(selp & (owner == j))[0]
                row = dict(transition=f"{a_['level']}→{b_['level']}", from_level=a_["level"], level=b_["level"],
                           path=[a_.get("path"), b_.get("path")], vref=[a_.get("vref"), b_.get("vref")],
                           t_ms=float(edges[j]), n_frames=int(len(f)),
                           dip=float(max(-dn[f].min(), 0.0)) if len(f) else None,
                           spike=float(max(up[f].max(), 0.0)) if len(f) else None)
                p["boundaries"].append(row)
                bounds.append(dict(row, method=method, direction=direction, rep=run["rep"], block=blk))
                if not len(f):              # (60 fps: a boundary may own no frame; a dip goes on)
                    continue
                low = f[dn[f] < -thr]
                if row["dip"] >= thr and len(low):
                    if prev_dip is not None:          # the dip of an earlier boundary goes on
                        prev_dip["levels_spanned"] += 1
                        prev_dip["duration_ms"] = float(ts[low[-1]] + 0.5 * frame_ms - prev_dip["t_ms"])
                        prev_dip["depth"] = max(prev_dip["depth"], row["dip"])
                    else:
                        # onset: a boundary after the exposure start of the last frame without the dip and
                        # before the end of the first frame with it (one at 240 fps, up to two at 60 fps)
                        f0 = low[0]
                        ws = ts[f0 - 1] - EE[f0 - 1] / 2 - margin if f0 > 0 else edges[j] - margin
                        cand = [k for k in range(max(js[0], 1), j + 1)
                                if ws <= edges[k] <= ts[f0] + EE[f0] / 2 + margin
                                and steps[bi[k - 1]]["level"] != steps[bi[k]]["level"]] or [j]
                        k0 = cand[0]
                        a0, b0 = steps[bi[k0 - 1]], steps[bi[k0]]
                        d = dict(kind="dip", block=blk, method=method, direction=direction, rep=run["rep"],
                                 transition=f"{a0['level']}→{b0['level']}", from_level=a0["level"], level=b0["level"],
                                 path=[a0.get("path"), b0.get("path")], vref=[a0.get("vref"), b0.get("vref")],
                                 t_ms=float(edges[k0]), depth=row["dip"],
                                 possible_onsets=[f"{steps[bi[k - 1]]['level']}→{steps[bi[k]]['level']}" for k in cand],
                                 duration_ms=float(max(ts[low[-1]] + 0.5 * frame_ms - edges[k0], 0.0)),
                                 levels_spanned=1)
                        p["dips"].append(d)
                        events.append(d)
                        prev_dip = d
                else:
                    prev_dip = None
                if row["spike"] >= thr:
                    sp = dict(kind="spike", block=blk, method=method, direction=direction, rep=run["rep"],
                              transition=row["transition"], from_level=row["from_level"], level=row["level"],
                              path=row["path"], vref=row["vref"], t_ms=row["t_ms"], overshoot=row["spike"])
                    p["spikes"].append(sp)
                    events.append(sp)
            own = selp & np.isin(owner, [j for j in jb if j > 0 and steps[bi[j - 1]]["level"] != steps[bi[j]]["level"]])
            p["min_deviation"] = float(np.min(dn[own])) if own.any() else None
            p["max_deviation"] = float(np.max(up[own])) if own.any() else None
            passes.append(p)
        rw["model"] = mb
    npass = {}
    for p in passes:
        npass[(p["method"], p["direction"])] = npass.get((p["method"], p["direction"]), 0) + 1
    agg = {}
    for e in events:
        agg.setdefault((e["method"], e["direction"], e["transition"]), []).append(e)
    summary = []
    for (method, direction, tr), es in sorted(agg.items(), key=lambda x: (x[0][1] != "up", x[0][0], x[0][2])):
        ds = [e for e in es if e["kind"] == "dip"]
        ss = [e for e in es if e["kind"] == "spike"]
        bd = [b for b in bounds if b["method"] == method and b["direction"] == direction and b["transition"] == tr]
        summary.append(dict(method=method, direction=direction, transition=tr, level=es[0]["level"],
                            path=es[0]["path"], vref=es[0]["vref"], n_passes=npass.get((method, direction), 0),
                            n_seen=max(len(bd), 1), n_dip=len(ds), n_spike=len(ss),
                            depth=_stats([x["depth"] for x in ds]), duration_ms=_stats([x["duration_ms"] for x in ds]),
                            levels_spanned=_stats([x["levels_spanned"] for x in ds]),
                            possible_onsets=sorted({o for x in ds for o in x.get("possible_onsets", [])}),
                            overshoot=_stats([x["overshoot"] for x in ss])))
    dev_dn = [b["dip"] for b in bounds if b["dip"] is not None]
    dev_up = [b["spike"] for b in bounds if b["spike"] is not None]
    return dict(blocks=blocks, levels=level_values, non_monotone=nonmono, threshold=thr, margin_ms=margin,
                up_vs_down=_stats(Ld["up"] / Ld["down"] - 1), passes=passes, dips=[e for e in events if e["kind"] == "dip"],
                spikes=[e for e in events if e["kind"] == "spike"], summary=summary, boundaries=bounds,
                typical=dict(dip_median=float(np.median(dev_dn)) if dev_dn else None,
                             spike_median=float(np.median(dev_up)) if dev_up else None,
                             dip_p90=float(np.percentile(dev_dn, 90)) if dev_dn else None,
                             spike_p90=float(np.percentile(dev_up, 90)) if dev_up else None),
                n_passes={f"{m} {d}": n for (m, d), n in npass.items()},
                _rows=[dict(block=blk, edges=edges, levels=[steps[i]["level"] for i in bi], t=rw["ts"], v=rw["v"],
                            model=rw["model"]) for (blk, bi, edges), rw in zip(seg_list, rows)])


# ---------------- one section ----------------

def analyze_switch_section(rec, seq, channel=None, quadratic=True):
    """timing, transitions, their summary and the ramp dips of one switch section"""
    model, timing = find_timing(rec, seq, quadratic=quadratic)
    warnings, notes = list(rec.warnings), list(rec.notes)
    if "warning" in timing:
        warnings.append(timing["warning"])
    # (the app starts after the header and stops after the end sync: a cut setup window or end is normal)
    if model.t(0) < rec.t[0]:
        notes.append(f"the recording starts {(rec.t[0] - model.t(0)) / 1000:.1f} s into the setup window")
    if model.t(seq["total_ticks"]) > rec.t[-1]:
        notes.append("the recording ends before the end of the end sync")
    ch = pick_channel(rec, seq, channel)
    t, v, E, sat, dark, dark_noise = section_signal(rec, seq, model, ch)
    frame_ms = float(np.median(np.diff(t))) if len(t) > 1 else rec.frame_ms
    trans = transitions(seq, model, t, v, E, sat, frame_ms)
    summary = aggregate(trans)
    nr = [r["noise_rel"] for r in trans if r.get("valid")]
    noise_rel = float(np.median(nr)) if nr else 0.01
    ramps = ramp_analysis(seq, model, t, v, E, frame_ms, max(dark_noise, 1e-12), noise_rel)
    n_clip = sum(r.get("clipped", False) for r in trans)
    if n_clip:
        warnings.append(f"{n_clip} transitions with clipped frames (> 1 % saturated pixels): their levels and "
                        "dips are not reliable")
    mode = rec.mode or ("raw" if rec.linear else "?")
    signal = ("linear (raw)" if rec.linear else
              "sRGB-decoded camera values (hs video; approximately linear, a few % uncertain)" if mode == "hs"
              else "camera values")
    used = {r["method"] for r in trans}
    kicks = {k: v for k, v in (seq.get("_kicks") or {}).items() if k in used}
    return dict(label=rec.label, name=rec.name, section=seq["name"], mode=mode, channel=ch, signal=signal,
                kicks=kicks,
                fps=float(1000.0 / frame_ms), exposure_ms=_stats(E[E > 0]) if (E > 0).any() else None,
                timing=timing, warnings=warnings, notes=notes, dark=dark, dark_noise=dark_noise,
                noise_rel=noise_rel, transitions=trans, summary=summary, verdict=verdict(summary),
                ramps=ramps, _t=t, _v=v, _model=model, _rec=rec)
