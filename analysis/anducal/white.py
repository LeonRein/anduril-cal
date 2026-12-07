"""Aux white (native white run, 3C): the sections after `aux-balance` (anducal/balance.py).

white-current
    Each LED alone, against its current: the 30 mA range with CUR 1 up to the limit (red 30, green 12,
    blue 10 mA) and the lower ranges at the fork's CUR. Every candidate alternates with the reference
    (the LED at the fork's full current), so slow drift cancels: light (Y) relative to the reference,
    light per mA (efficiency), chromaticity and its shift. The lower ranges at the fork's CUR give each
    colour's range factors directly (PWM 255), compared with the fork's AW2016_RANGE_UNITS_*.
white-table
    `table-full`: the fork's white table rows at full aux brightness, and the three LEDs alone at full
    (30 mA range, fork CUR, PWM 255). Each row is predicted from the three LEDs scaled by its PWM; the
    measured and predicted chromaticity (CCT, Duv) against the row's target CCT.
    `table-levels`: some rows down the aux ramp (top level of each current range and the level above):
    brightness and colour against the same row at full brightness.
white-drift-<K>
    One row: low level (cold), about 2 minutes at full brightness in 1 s steps with the LEDs alone
    (probes) every 15 s, low again: the change of light and colour while the LEDs warm up.

Decomposition (no colour matrix needed): with the camera RGB of the three LEDs alone (S, 3 x 3), any mix
W is W = S a; a = S^-1 W is the light of each LED in the mix, relative to how it was in S. For a table
row a_i should be PWM_i / 255; down the ramp a_i(level) / a_i(top) should be units_i(level) /
units_i(top) (the fork's range factors per colour); in the drift a_i(t) shows which LED changes.
This assumes each LED's colour does not change between S and W (it changes a little with current and
temperature: white-current measures how much).

Chromaticity (x, y, CCT, Duv) needs the camera's colour matrices (cameraFacts), as in balance.py, with
the same caveat: for narrowband LEDs a phone camera's absolute chromaticity can be off by several
0.01 in x, y. Differences (shifts with current, level, temperature) are much more reliable than the
absolute values.
"""

import numpy as np

from .balance import (camera_sets, camera_to_xyz, cct_duv, choose_set, uv1976, XYZ_to_xy)
from .segment import segment
from .timing import find_timing

LEDS = ("red", "green", "blue")


def is_white_section(seq):
    return str(seq.get("name", "")).startswith("white-")


def _setup(rec, seq, facts, quadratic):
    model, timing = find_timing(rec, seq, quadratic=quadratic)
    stats = {c: segment(rec, seq, model, c) for c in "rgb"}
    rgb = np.array([stats[c]["signal"] for c in "rgb"], dtype=float).T
    sem = np.array([stats[c]["sem"] for c in "rgb"], dtype=float).T
    sat = np.any([np.asarray(stats[c]["saturated"], bool) for c in "rgb"], axis=0)
    t = np.asarray(stats["g"]["t_mid"], dtype=float) / 1000.0      # s (recording time)
    facts = facts if facts is not None else rec.raw.get("cameraFacts")
    sets = camera_sets(facts)
    i_use, _ = choose_set(sets)
    M = camera_to_xyz(sets[i_use]) if sets else None
    warnings, notes = list(rec.warnings), list(rec.notes)
    if "warning" in timing:
        warnings.append(timing["warning"])
    if M is None:
        notes.append("no cameraFacts (colour matrices): camera RGB and the decomposition only, no chromaticity")
    ill = sets[i_use]["illuminant"] if sets else None
    return dict(timing=timing, rgb=rgb, sem=sem, sat=sat, t=t, M=M, warnings=warnings, notes=notes,
                matrix=dict(illuminant=ill[0] if ill else None, cct=ill[1] if ill else None) if M is not None else None)


def _mean(ctx, idx):
    """mean camera RGB of these steps (unsaturated, finite), its standard error, and the count"""
    idx = [i for i in idx if not ctx["sat"][i] and np.all(np.isfinite(ctx["rgb"][i]))]
    if not idx:
        return np.full(3, np.nan), np.full(3, np.nan), 0
    v = ctx["rgb"][idx]
    sig = v.std(axis=0, ddof=1) / np.sqrt(len(v)) if len(v) > 1 else np.sqrt(np.sum(ctx["sem"][idx] ** 2, axis=0))
    return v.mean(axis=0), sig, len(idx)


def _colour(M, rgb):
    """x, y, Y (camera-relative), CCT, Duv, u', v' of a camera RGB (None without a matrix)"""
    if M is None or not np.all(np.isfinite(rgb)):
        return None
    X = M @ rgb
    if X[1] <= 0:
        return None
    x, y = XYZ_to_xy(X)
    u, v = uv1976(x, y)
    cct, duv = cct_duv(x, y)
    return dict(x=float(x), y=float(y), Y=float(X[1]), u=float(u), v=float(v), cct=float(cct), duv=float(duv))


def _duv_between(a, b):
    if a is None or b is None:
        return None
    return float(np.hypot(a["u"] - b["u"], a["v"] - b["v"]))


def _light(M, rgb, ch=None):
    """a scalar for light ratios: Y with a matrix, else the camera channel ch (or the sum)"""
    if M is not None:
        return float((M @ rgb)[1])
    return float(rgb[ch]) if ch is not None else float(np.sum(rgb))


def _decompose(S, W):
    """light of each LED in the mix W (camera RGB), relative to the single-LED camera RGB S (columns)"""
    try:
        return np.linalg.solve(S, W)
    except np.linalg.LinAlgError:
        return np.full(3, np.nan)


def _led_index(st):
    name = st.get("led_name")
    if name in LEDS:
        return LEDS.index(name)
    on = [i for i in range(3) if (st.get("pwm") or [0, 0, 0])[i] and (st.get("cur") or [0, 0, 0])[i]]
    return on[0] if len(on) == 1 else None


# ---------------- white-current ----------------

def analyze_current(ctx, seq):
    steps = seq["steps"]
    M = ctx["M"]
    out = dict(leds={}, ranges={})
    for i_led, name in enumerate(LEDS):
        blk = f"current-{'rgb'[i_led]}"
        idx = [i for i, s in enumerate(steps) if s["block"] == blk]
        if not idx:
            continue
        refs = [i for i in idx if steps[i]["tag"] == "ref"]
        ref_rgb, ref_sig, _ = _mean(ctx, refs)
        ref_col = _colour(M, ref_rgb)
        ch = int(np.nanargmax(ref_rgb)) if np.any(np.isfinite(ref_rgb)) else i_led
        ref_ma = steps[refs[0]].get("ma")
        rows = {}
        for i in idx:
            st = steps[i]
            if st["tag"] != "cand":
                continue
            # the references right before and after (drift cancels in the ratio)
            nb = [j for j in (i - 1, i + 1) if 0 <= j < len(steps) and steps[j]["block"] == blk
                  and steps[j]["tag"] == "ref" and not ctx["sat"][j]]
            if ctx["sat"][i] or not nb:
                continue
            r_rgb = ctx["rgb"][nb].mean(axis=0)
            key = (st["imax"], st["cur"][i_led])
            d = rows.setdefault(key, dict(ratio=[], ratio_ch=[], rgb=[], st=st))
            d["ratio"].append(_light(M, ctx["rgb"][i], ch) / _light(M, r_rgb, ch))
            d["ratio_ch"].append(ctx["rgb"][i][ch] / r_rgb[ch])
            d["rgb"].append(ctx["rgb"][i] / _light(M, r_rgb, ch))   # in units of the reference's light
        table = []
        for (imax, cur), d in sorted(rows.items(), key=lambda kv: kv[1]["st"]["ma"]):
            st = d["st"]
            r = np.array(d["ratio"])
            col = _colour(M, np.mean(d["rgb"], axis=0) * _light(M, ref_rgb, ch))
            # light: the LED's own (strongest) camera channel (one LED: every channel scales the same,
            # this one has the least noise); light_Y: Y through the colour matrix (adds the other
            # channels' noise, but follows a colour shift as the eye would)
            rc = np.array(d["ratio_ch"])
            row = dict(imax=imax, cur=cur, ma=st["ma"], n=len(rc), light=float(rc.mean()),
                       light_sigma=float(rc.std(ddof=1) / np.sqrt(len(rc))) if len(rc) > 1 else None,
                       light_Y=float(r.mean()) if M is not None else None,
                       per_ma=float(rc.mean() / (st["ma"] / ref_ma)) if ref_ma else None)
            if col:
                row.update(x=col["x"], y=col["y"], duv_to_ref=_duv_between(col, ref_col))
            table.append(row)
            if "fork_ratio" in st:
                out["ranges"].setdefault(name, []).append(dict(
                    range_ma=imax, measured=row["light"], measured_Y=row["light_Y"],
                    fork=st["fork_ratio"], deviation=row["light"] / st["fork_ratio"] - 1,
                    duv_to_30ma=row.get("duv_to_ref")))
        out["leds"][name] = dict(ref_ma=ref_ma, ref=ref_col, channel="rgb"[ch], rows=table)
    return out


# ---------------- white-table ----------------

def _singles(ctx, steps, idx):
    """{led index: (mean RGB, its step)} of the single-LED steps among idx"""
    out = {}
    for i_led in range(3):
        sel = [i for i in idx if steps[i]["tag"] in ("single", "probe") and _led_index(steps[i]) == i_led]
        if sel:
            out[i_led] = (_mean(ctx, sel)[0], steps[sel[0]])
    return out


def analyze_table(ctx, seq):
    steps = seq["steps"]
    M = ctx["M"]
    out = dict(full=[], levels=[], singles={})
    idx = [i for i, s in enumerate(steps) if s["block"] == "table-full"]
    sg = _singles(ctx, steps, idx)
    S = np.array([sg[i][0] for i in range(3)]).T if len(sg) == 3 else None
    for i_led, (rgb, st) in sg.items():
        out["singles"][LEDS[i_led]] = dict(rgb=rgb, pwm=st["pwm"][i_led], cur=st["cur"][i_led], imax=st["imax"],
                                           colour=_colour(M, rgb))
    rows = sorted({steps[i]["row"] for i in idx if steps[i]["tag"] == "row"})
    full_by_row = {}
    for r in rows:
        sel = [i for i in idx if steps[i]["tag"] == "row" and steps[i]["row"] == r]
        W, Wsig, n = _mean(ctx, sel)
        st = steps[sel[0]]
        full_by_row[r] = W
        d = dict(row=r, cct_target=st["cct"], units=st.get("units"), pwm=st["pwm"], n=n, rgb=W)
        meas = _colour(M, W)
        if meas:
            d.update(measured=meas, cct_error=meas["cct"] - st["cct"])
        if S is not None:
            P = S @ (np.array(st["pwm"], float) / 255.0)
            d["predicted_rgb"] = P
            d["measured_over_predicted"] = (W / P).tolist()
            pred = _colour(M, P)
            if pred:
                d["predicted"] = pred
                d["duv_measured_vs_predicted"] = _duv_between(meas, pred)
            a = _decompose(S, W)
            d["led_light"] = a.tolist()                                   # light of each LED (1 = full)
            d["led_light_expected"] = (np.array(st["pwm"], float) / 255).tolist()
        out["full"].append(d)
    if full_by_row:
        top = max(full_by_row)
        Ytop = _light(M, full_by_row[top], 1)
        for d in out["full"]:
            d["light_rel"] = _light(M, d["rgb"], 1) / Ytop

    idx = [i for i, s in enumerate(steps) if s["block"] == "table-levels" and s["tag"] == "row-level"]
    keys = sorted({(steps[i]["row"], steps[i]["level"]) for i in idx})
    by_key = {}
    for k in keys:
        sel = [i for i in idx if (steps[i]["row"], steps[i]["level"]) == k]
        W, _, n = _mean(ctx, sel)
        by_key[k] = (W, steps[sel[0]], n)
    for (r, lv), (W, st, n) in by_key.items():
        lv_top = max(l for (rr, l) in by_key if rr == r)
        Wt, st_top, _ = by_key[(r, lv_top)]
        u, ut = np.array(st["units"], float), np.array(st_top["units"], float)
        d = dict(row=r, cct_target=st["cct"], level=lv, range_ma=st.get("range_ma"), n=n, units=st["units"],
                 light_rel=_light(M, W, 1) / _light(M, Wt, 1),
                 light_rel_expected=float(np.sum(u) / np.sum(ut)) if np.sum(ut) else None)
        c, ct = _colour(M, W), _colour(M, Wt)
        if c:
            d.update(colour=c, duv_to_full=_duv_between(c, ct), cct_shift=c["cct"] - ct["cct"])
        if S is not None:
            a, at = _decompose(S, W), _decompose(S, Wt)
            with np.errstate(invalid="ignore", divide="ignore"):
                d["led_ratio"] = (a / at).tolist()                       # each LED: light at this level / full
                d["led_ratio_expected"] = (u / ut).tolist()
                d["led_ratio_error"] = ((a / at) / (u / ut) - 1).tolist()
        out["levels"].append(d)
    out["levels"].sort(key=lambda d: (d["row"], d["level"]))
    # colour jump at each range switch: the top level of a range against the level above it
    jumps = []
    for d in out["levels"]:
        nxt = next((e for e in out["levels"] if e["row"] == d["row"] and e["level"] == d["level"] + 1), None)
        if nxt and nxt.get("range_ma") != d.get("range_ma"):
            j = dict(row=d["row"], cct_target=d["cct_target"], level=d["level"], from_ma=d.get("range_ma"),
                     to_ma=nxt.get("range_ma"), light_step=nxt["light_rel"] / d["light_rel"],
                     light_step_expected=(nxt["light_rel_expected"] / d["light_rel_expected"]
                                          if d.get("light_rel_expected") else None))
            if d.get("colour") and nxt.get("colour"):
                j["duv"] = _duv_between(d["colour"], nxt["colour"])
            jumps.append(j)
    out["range_switches"] = jumps
    return out


# ---------------- white-drift ----------------

DRIFT_MARKS_S = (1, 5, 10, 30, 60, 90)


def analyze_drift(ctx, seq):
    steps = seq["steps"]
    M = ctx["M"]
    out = {}
    for blk in sorted({s["block"] for s in steps if str(s["block"]).startswith("drift-")}):
        idx = [i for i, s in enumerate(steps) if s["block"] == blk]
        full = [i for i in idx if steps[i]["tag"] == "full" and not ctx["sat"][i]]
        probes = [i for i in idx if steps[i]["tag"] == "probe"]
        if not full:
            continue
        t0 = ctx["t"][full[0]] - steps[full[0]]["ticks"] / 64 / 2        # start of the full phase (about)
        W0 = ctx["rgb"][full[0]]
        ch = int(np.nanargmax(W0))
        L0 = _light(M, W0, ch)
        c0 = _colour(M, W0)
        series = []
        # probes: the first ones as the single-LED basis for the decomposition
        lit = sorted({_led_index(steps[i]) for i in probes})
        first = {k: next(i for i in probes if _led_index(steps[i]) == k) for k in lit}
        basis = None
        if len(lit) == 3:
            basis = np.array([ctx["rgb"][first[k]] for k in range(3)]).T
        elif len(lit) == 2:        # a row without one LED (e.g. no blue): decompose in the two lit LEDs
            basis = np.array([ctx["rgb"][first[k]] for k in lit]).T
        for i in full:
            W = ctx["rgb"][i]
            d = dict(t=float(ctx["t"][i] - t0), light=_light(M, W, ch) / L0)
            c = _colour(M, W)
            if c and c0:
                d.update(cct=c["cct"], duv_to_start=_duv_between(c, c0))
            if basis is not None:
                if basis.shape[1] == 3:
                    a = _decompose(basis, W)
                else:
                    a, *_ = np.linalg.lstsq(basis, W, rcond=None)
                d["led"] = dict(zip([LEDS[k] for k in lit], a.tolist()))
            series.append(d)
        # LED light relative to the start of the full phase (1 = as cold as it gets here)
        if series and "led" in series[0]:
            s0 = dict(series[0]["led"])
            for d in series:
                d["led"] = {k: v / s0[k] if s0[k] else np.nan for k, v in d["led"].items()}
        # per LED: the probes over time, relative to the first probe of that LED, in the LED's own camera
        # channel (its strongest: Y would add the noise of the other channels, a lot for blue)
        probe_series = {}
        for k in lit:
            sel = [i for i in probes if _led_index(steps[i]) == k and not ctx["sat"][i]]
            if not sel:
                continue
            pc = int(np.nanargmax(ctx["rgb"][sel[0]]))
            v0 = ctx["rgb"][sel[0]][pc]
            probe_series[LEDS[k]] = [dict(t=float(ctx["t"][i] - t0), light=float(ctx["rgb"][i][pc] / v0))
                                     for i in sel]
        # the full-phase light at some times after the start (nearest step), and at the end
        ts = np.array([d["t"] for d in series])
        marks = []
        for m in DRIFT_MARKS_S + (float(ts[-1]),):
            j = int(np.argmin(np.abs(ts - m)))
            e = dict(t=series[j]["t"], light=series[j]["light"])
            for k in ("cct", "duv_to_start", "led"):
                if k in series[j]:
                    e[k] = series[j][k]
            marks.append(e)
        # the low level before and after the full phase (cooling)
        low = {}
        for ph in ("before", "after"):
            sel = [i for i in idx if steps[i]["tag"] == "low" and steps[i].get("phase") == ph and not ctx["sat"][i]]
            if sel:
                low[ph] = dict(first=_light(M, ctx["rgb"][sel[0]], ch), last=_light(M, ctx["rgb"][sel[-1]], ch))
        if "before" in low and "after" in low:
            low["after_first_over_before_last"] = low["after"]["first"] / low["before"]["last"]
            low["after_last_over_before_last"] = low["after"]["last"] / low["before"]["last"]
        st = steps[full[0]]
        out[blk] = dict(row=st.get("row"), cct_target=st.get("cct"), start=c0, n=len(series), marks=marks,
                        series=series, probes=probe_series, low=low, channel="rgb"[ch])
    return out


# ---------------- the section ----------------

def analyze_white_section(rec, seq, facts=None, quadratic=True):
    ctx = _setup(rec, seq, facts, quadratic)
    name = seq["name"]
    out = dict(label=rec.label, name=rec.name, section=name, timing=ctx["timing"], warnings=ctx["warnings"],
               notes=ctx["notes"], matrix=ctx["matrix"], camera_facts=ctx["M"] is not None)
    n_sat = int(np.sum(ctx["sat"]))
    if n_sat:
        out["warnings"].append(f"{n_sat} saturated steps (not used)")
    if name == "white-current":
        out["current"] = analyze_current(ctx, seq)
    elif name == "white-table":
        out["table"] = analyze_table(ctx, seq)
    elif name.startswith("white-drift"):
        out["drift"] = analyze_drift(ctx, seq)
    else:
        raise ValueError(f"unknown white section {name!r}")
    return out
