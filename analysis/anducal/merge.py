"""Combine the results of several recordings of the same sequence (e.g. 1x and 8x exposure).

Scalar results: among the valid estimates (unsaturated, enough signal), take the most precise ones
(standard error within 3x of the best) and average them with inverse-variance weights.
Exp curve: every block with exponential PWM steps (green exp-curve, red exp-low-red, ...) of every
recording is one series. Series normalized by their anchors define the reference; series without
unsaturated anchors (long exposure) are scaled onto it in the overlap; then all are combined per p
like scalars. The curve is assumed to be the same for every LED (checked: red / green in the
overlap). Key values (p = 2, 6, 24, 75, 127, 150) are measured where possible, else extrapolated
with a model fitted on the measured range (see expmodel.py).
"""

import numpy as np

from .expmodel import fit_models
from .io import is_aux
from .measure import estimate, fit_gain_offset, ramp_fit_ratios

KEEP_FACTOR = 3.0


def combine(ests, labels):
    """ests: list of estimate dicts (value, sigma, valid)"""
    c = [(e["value"], e["sigma"], lab) for e, lab in zip(ests, labels)
         if e and e.get("valid") and e.get("sigma") and e["sigma"] > 0]
    if not c:
        return dict(value=None, sigma=None, valid=False, sources=[])
    smin = min(s for _, s, _ in c)
    c = [x for x in c if x[1] <= KEEP_FACTOR * smin]
    w = np.array([1 / s ** 2 for _, s, _ in c])
    v = np.array([x for x, _, _ in c])
    out = estimate(float(np.sum(w * v) / w.sum()), float(1 / np.sqrt(w.sum())))
    out["sources"] = [lab for _, _, lab in c]
    return out


KEY_P = (2, 6, 24, 75, 127, 150)      # loneoceans' standby rows (24: default "low"), breathing


def _stitch(series_pts, ref):
    """log scale of a series onto the reference curve in the overlap: (scale, sigma, n)"""
    lr, w = [], []
    for p, q in series_pts.items():
        r = ref.get(p)
        if r and r["valid"] and q["valid"]:
            s1, s2 = r["sigma"] / r["f"], q["sigma"] / q["f"]
            if s1 < 0.02 and s2 < 0.02:
                lr.append(np.log(r["f"] / q["f"])); w.append(1 / (s1 ** 2 + s2 ** 2))
    if len(lr) < 3:
        return None, None, len(lr)
    lr, w = np.array(lr), np.array(w)
    m = float(np.sum(w * lr) / w.sum())
    sd = float(np.sqrt(np.sum(w * (lr - m) ** 2) / w.sum() / max(len(lr) - 1, 1)))
    return float(np.exp(m)), max(sd, float(1 / np.sqrt(w.sum()))), len(lr)


def _combine_points(entries):
    """entries: list of (label, {p: point}, scale, scale_sigma, extra_corr_rel) -> {p: merged point}.
    The correlated part of the sources (normalization, response curve, and for scaled series the
    reference they were scaled onto) does not average out: the combined sigma keeps it,
    sigma^2 = sigma_combined^2 + corr^2 (1 - 1/n), corr = the smallest correlated part."""
    out = {}
    ps = sorted({p for e in entries for p in e[1]})
    for p in ps:
        ests, labs, corr = [], [], []
        for lab, pts, sc, ss, xc in entries:
            q = pts.get(p)
            if q is None or not q["valid"] or sc is None:
                continue
            f = q["f"] * sc
            c = np.sqrt((q.get("sigma_corr") or 0.0) ** 2 / q["f"] ** 2 + ss ** 2 + xc ** 2)
            ests.append(estimate(f, np.sqrt((q["sigma"] * sc) ** 2 + (f * ss) ** 2 + (f * xc) ** 2)))
            labs.append(lab)
            corr.append(c)
        e = combine(ests, labs)
        if e["valid"]:
            n = len(e["sources"])
            c = min(cc for cc, lab in zip(corr, labs) if lab in e["sources"])
            e["sigma"] = float(np.sqrt(e["sigma"] ** 2 + (c * e["value"]) ** 2 * (1 - 1 / n)))
            e["sigma_corr"] = float(c * e["value"])
        out[p] = dict(p=p, f=e["value"], sigma=e["sigma"], sigma_corr=e.get("sigma_corr"),
                      valid=e["valid"], sources=e["sources"])
    return out


def merge_exp_curve(analyses, labels):
    """one f(p) from all exp series (blocks, LEDs) of all recordings; the curve is assumed to be the
    same for every LED and setting (checked in the overlap: ratio red / green)"""
    series = []
    for a, lab in zip(analyses, labels):
        for s in a["results"]["exp_series"]:
            series.append(dict(label=f"{lab}: {s['block']} ({s['led']})", rec=lab, block=s["block"],
                               led=s["led"], anchored=s["normalization"].startswith("anchors"),
                               normalization=s["normalization"],
                               pts={q["p"]: q for q in s["points"]}))
    notes = []
    # series without anchors are scaled onto the anchored series of the same LED (slow drift);
    # never across LEDs, so that the red / green comparison below stays independent
    refs = {}
    for led in {s["led"] for s in series}:
        anchored = [s for s in series if s["anchored"] and s["led"] == led]
        if anchored:
            refs[led] = _combine_points([(s["label"], s["pts"], 1.0, 0.0, 0.0) for s in anchored])
    for s in series:
        if s["anchored"]:
            s.update(scale=1.0, scale_sigma=0.0, n_overlap=None, stitched=False, inherited_corr=0.0)
            continue
        sc, ss, n = _stitch(s["pts"], refs[s["led"]]) if s["led"] in refs else (None, None, 0)
        if sc is not None:
            # a scaled series inherits the reference's correlated error (in the overlap)
            rc = [q["sigma_corr"] / q["f"] for p, q in refs[s["led"]].items()
                  if q["valid"] and q.get("sigma_corr") and s["pts"].get(p, {}).get("valid")]
            s["inherited_corr"] = float(np.median(rc)) if rc else 0.0
        if sc is None:
            # still normalized by its own linear ruler: usable, but slow drift is not corrected
            s.update(scale=1.0, scale_sigma=0.0, n_overlap=n, stitched=False, inherited_corr=0.0)
            if any(q["valid"] for q in s["pts"].values()):
                notes.append(f"{s['label']}: normalized by its own linear ruler (no anchored series of this "
                             "LED to scale it onto; slow drift between ruler and exp steps not corrected)")
        else:
            s.update(scale=sc, scale_sigma=ss, n_overlap=n, stitched=True)
    merged = _combine_points([(s["label"], s["pts"], s["scale"], s["scale_sigma"], s["inherited_corr"])
                              for s in series])
    points = [merged[p] for p in sorted(merged)]

    # same curve for all LEDs? per-LED curves and their ratio in the overlap
    leds = sorted({s["led"] for s in series})
    per_led = {led: _combine_points([(s["label"], s["pts"], s["scale"], s["scale_sigma"], s["inherited_corr"])
                                     for s in series if s["led"] == led]) for led in leds}
    led_checks = []
    for other in [x for x in leds if x != "g"] if "g" in leds else []:
        rows = []
        for p in sorted(per_led[other]):
            a_, b_ = per_led[other][p], per_led["g"].get(p)
            if a_["valid"] and b_ and b_["valid"]:
                r = a_["f"] / b_["f"]
                sr = r * np.hypot(a_["sigma"] / a_["f"], b_["sigma"] / b_["f"])
                rows.append(dict(p=p, ratio=float(r), sigma=float(sr)))
        if not rows:
            notes.append(f"no overlap between the {other} and g exp curves: the same-curve assumption "
                         "could not be checked")
            continue
        r = np.array([x["ratio"] for x in rows])
        sr = np.array([x["sigma"] for x in rows])
        w = 1 / sr ** 2
        m = float(np.sum(w * r) / w.sum())
        chi2 = float(np.sum(((r - m) / sr) ** 2) / max(len(r) - 1, 1))
        stat = float(1 / np.sqrt(w.sum()) * np.sqrt(max(chi2, 1)))
        # the correlated parts (normalization, response curve) do not average over the points
        corr = [float(np.median([per_led[x][q["p"]]["sigma_corr"] / per_led[x][q["p"]]["f"] for q in rows
                                 if per_led[x][q["p"]].get("sigma_corr") is not None] or [0.0]))
                for x in (other, "g")]
        led_checks.append(dict(leds=f"{other}/g", n=len(rows), p_range=[rows[0]["p"], rows[-1]["p"]],
                               mean_ratio=m, sigma=float(np.sqrt(stat ** 2 + corr[0] ** 2 + corr[1] ** 2)),
                               sigma_statistical=stat, chi2_reduced=chi2, points=rows))
    led_check = next((c for c in led_checks if c["leds"] == "r/g"), led_checks[0] if led_checks else None)
    model_info, preds, chosen = fit_models(points)
    key = key_values(merged, model_info, preds, chosen)
    return dict(series=[{k: v for k, v in s.items() if k != "pts"} for s in series], points=points,
                led_check=led_check, led_checks=led_checks, model=model_info, key_values=key, notes=notes)


def key_values(merged, model_info, preds, chosen, key_p=KEY_P):
    """f(p) and the linear PWM equivalent q = 255 f(p) for the key p values: measured where the merged
    curve has a valid value, otherwise extrapolated with the chosen model (marked)"""
    rows = []
    for p in key_p:
        m = merged.get(p)
        row = dict(p=p)
        model_vals = {}
        for name, pred in preds.items():
            v, s = pred([p])
            model_vals[name] = dict(f=float(v[0]), sigma=float(s[0]))
        row["models"] = model_vals
        lo_, hi_ = merged.get(p - 1), merged.get(p + 1)
        if m and m["valid"]:
            row.update(status="measured", f=m["f"], sigma=m["sigma"], sources=m["sources"])
        elif m is None and lo_ and hi_ and lo_["valid"] and hi_["valid"]:
            # not in the sequence (run files: every 2nd PWM value), both neighbours measured: their
            # geometric mean (the curve is smooth on this scale); sigma: the mean relative sigma
            f = float(np.sqrt(lo_["f"] * hi_["f"]))
            rel = 0.5 * (lo_["sigma"] / lo_["f"] + hi_["sigma"] / hi_["f"])
            row.update(status=f"interpolated (p {p - 1}, {p + 1})", f=f, sigma=f * rel,
                       sources=sorted(set(lo_["sources"]) | set(hi_["sources"])))
        elif chosen:
            mv = model_vals[chosen]
            alt = [v["f"] for n, v in model_vals.items() if n != chosen]
            diff = float(abs(alt[0] - mv["f"])) if alt else 0.0
            # sigma: statistical (model assumed) and the difference to the other model, combined
            row.update(status=f"extrapolated ({chosen}, fitted on p {model_info['fit_range'][0]}–"
                              f"{model_info['fit_range'][1]})",
                       f=mv["f"], sigma=float(np.hypot(mv["sigma"], diff)),
                       sigma_statistical=mv["sigma"], model_difference=diff)
        else:
            row.update(status="not measured", f=None, sigma=None)
        if row["f"] is not None:
            row["q"] = 255 * row["f"]
            row["q_sigma"] = 255 * row["sigma"]
        rows.append(row)
    return rows


def merge_aux(analyses, labels):
    R = [a["results"] for a in analyses]
    out = dict(exp_curve=merge_exp_curve(analyses, labels))
    out["ranges"] = {k: dict(ratio=combine([r["ranges"][k]["ratio"] for r in R], labels),
                             q_match=combine([r["ranges"][k]["q_match"] for r in R], labels),
                             nominal=R[0]["ranges"][k]["nominal"])
                     for k in R[0]["ranges"]}
    # PWM ruler vs CUR ruler: s(c)/s(15) / (c/15) per CUR value, best recordings combined
    cs = sorted({c["c"] for r in R for c in r["cur_linearity"]})
    out["cur_linearity"] = [dict(c=c, **combine([next((x for x in r["cur_linearity"] if x["c"] == c), None)
                                                  for r in R], labels)) for c in cs]
    return out


def merge_main(analyses, labels):
    R = [a["results"] for a in analyses]
    out = {}
    for name in ("path23", "path12"):
        per = []
        for j, row in enumerate(R[0].get(name, {}).get("per_dac", [])):
            rows = [r[name]["per_dac"][j] for r in R]
            per.append(dict(d=row["d"], a_match=combine([x["a_match"] for x in rows], labels),
                            L_ref=combine([x["L_ref"] for x in rows], labels),
                            ratio=combine([x["ratio"] for x in rows], labels)))
        good = [p for p in per if p["L_ref"]["valid"]]
        fit = fit_gain_offset([p["d"] for p in good], [p["L_ref"]["value"] for p in good],
                              [p["L_ref"]["sigma"] for p in good]) if len(good) >= 2 else None
        out[name] = dict(per_dac=per, fit=fit)
    if "vref" in R[0]:
        out["vref"] = dict(ratio=combine([r["vref"]["ratio"] for r in R], labels),
                           ratio_vs_nominal=combine([r["vref"]["ratio_vs_nominal"] for r in R], labels),
                           nominal=R[0]["vref"]["nominal"])
    ramp = []
    for j, row in enumerate(R[0]["ramp"]):
        rows = [r["ramp"][j] for r in R]
        m = dict(level=row["level"], path=row["path"], vref=row["vref"], dac=row["dac"],
                 saturated={lab: x["sat"] for lab, x in zip(labels, rows) if (x.get("sat") or 0) > 0.001})
        if "ratio_to_previous" in row:
            m["ratio_to_previous"] = combine([x["ratio_to_previous"] for x in rows], labels)
        if "ratio_nominal" in row:
            m["ratio_nominal"] = row["ratio_nominal"]
        ramp.append(m)
    # ratios predicted by the merged power path comparison fits (where the step crosses a path or
    # stays on path 3); used where the direct ratio is invalid
    ramp_fit_ratios(ramp, {k: out[k]["fit"] for k in ("path12", "path23")})
    for m in ramp:
        best_ratio(m)
    relative_levels(ramp)
    out["ramp"] = ramp
    return out


def best_ratio(m):
    """m['ratio']: the direct ratio to the previous level if valid, else the one from the comparison
    fit; m['ratio_source'] says which. With both: m['fit_vs_direct_z']."""
    d, f = m.get("ratio_to_previous"), m.get("ratio_from_fit")
    if d and d.get("valid"):
        m["ratio"], m["ratio_source"] = d, "direct"
    elif f and f.get("valid"):
        m["ratio"], m["ratio_source"] = f, f"{f['fit']} fit"
    if d and d.get("valid") and f and f.get("valid"):
        m["fit_vs_direct_z"] = float((f["value"] - d["value"]) / np.hypot(f["sigma"], d["sigma"]))
    return m


def relative_levels(ramp, key="ratio"):
    """relative brightness of every level (product of the ratios) relative to the first level, or,
    after a level without a valid ratio, relative to that level (m['relative']['to'])"""
    rel, srel, anchor = 1.0, 0.0, None
    for k, m in enumerate(ramp):
        r = m.get(key)
        if k == 0 or r is None or not r["valid"]:
            rel, srel, anchor = 1.0, 0.0, m["level"]
            m["relative"] = estimate(1.0, 0.0, to=anchor)
            continue
        srel = np.hypot(srel, r["sigma"] / r["value"])
        rel *= r["value"]
        m["relative"] = estimate(rel, rel * srel, to=anchor)
    return ramp


def combine_ramps(parts):
    """one ramp table from several main LED sequences (mainlow: levels 1-12 through the diffuser,
    main: levels 6-53; older main sequences: 1-53). parts: {name: merged results}. Per level the
    ratio to the previous level from every sequence that has both levels (direct, or from the
    comparison fit where the direct one is invalid), combined with inverse-variance weights; where
    several sequences have the level, their agreement (z) is reported."""
    levels = {}
    for name, m in parts.items():
        for r in m.get("ramp", []):
            e = levels.setdefault(r["level"], dict(level=r["level"], path=r["path"], vref=r["vref"],
                                                   dac=r["dac"], sources={}))
            if r.get("ratio") and r["ratio"]["valid"]:
                e["sources"][name] = dict(r["ratio"], source=r.get("ratio_source"))
            if "ratio_nominal" in r:
                e["ratio_nominal"] = r["ratio_nominal"]
    rows = [levels[k] for k in sorted(levels)]
    for e in rows:
        src = e["sources"]
        e["ratio"] = combine(list(src.values()), list(src))
        if len(src) >= 2:
            v = [x["value"] for x in src.values()]
            sg = [x["sigma"] for x in src.values()]
            w = 1 / np.array(sg) ** 2
            mean = float(np.sum(w * v) / w.sum())
            chi2 = float(np.sum(((np.array(v) - mean) / np.array(sg)) ** 2) / (len(v) - 1))
            e["agreement"] = dict(chi2_reduced=chi2,
                                  z=float((v[0] - v[1]) / np.hypot(sg[0], sg[1])) if len(v) == 2 else None,
                                  between=list(src))
    relative_levels(rows)
    return dict(parts=list(parts), ramp=rows)


def merge(seq, analyses):
    labels = [a["label"] for a in analyses]
    if len(set(labels)) < len(labels):
        labels = [f"{a['label']} [{i}]" for i, a in enumerate(analyses)]
    res = merge_aux(analyses, labels) if is_aux(seq["name"]) else merge_main(analyses, labels)
    res["recordings"] = labels
    return res


# ---------------- native aux run: one section per LED (aux-r, aux-g, aux-b) ----------------

def combine_aux_run(parts):
    """the per-LED aux sections of a native run combined: parts {section name: (analyses, merged)}.
    - exp curve: all exp series of all sections in one f(p) (merge_exp_curve), with the cross-color
      check f_r / f_g, f_b / f_g (A6) and the key values;
    - current range ratios per LED and combined (the ranges are global in the chip, so they must agree:
      reduced chi2 and the largest pairwise z);
    - CUR linearity per LED and combined per CUR value; the PWM ruler linearity (log-log slope) per LED.
    Same keys as merge_aux (exp_curve, ranges, cur_linearity) plus per_led."""
    analyses, labels = [], []
    for name, (ans, _) in parts.items():
        for a in ans:
            analyses.append(a)
            labels.append(f"{name}: {a['label']}" if len(ans) > 1 else name)
    out = dict(sections=list(parts), exp_curve=merge_exp_curve(analyses, labels))
    leds = {}
    for name, (ans, m) in parts.items():
        led = name[-1] if name.startswith("aux-") else name
        lin = []
        for a in ans:
            for c, r in (a.get("responses") or {}).items():
                for g in r.get("linearity") or []:
                    if "slope" in g:
                        lin.append(dict(channel=c, key=g["key"], slope=g["slope"], slope_sigma=g["slope_sigma"],
                                        max_residual=g["max_residual"]))
        cl = [c for c in m.get("cur_linearity", []) if c.get("valid")]
        leds[led] = dict(section=name, ranges={k: v["ratio"] for k, v in m.get("ranges", {}).items()},
                         cur_linearity=m.get("cur_linearity", []),
                         cur_max_deviation=float(max(abs(c["value"] - 1) for c in cl)) if cl else None,
                         ruler_linearity=lin)
    out["per_led"] = leds
    ranges = {}
    keys = sorted({k for v in leds.values() for k in v["ranges"]})
    for k in keys:
        ests = [v["ranges"].get(k) for v in leds.values()]
        labs = list(leds)
        comb = combine(ests, labs)
        good = [(lab, e) for lab, e in zip(labs, ests) if e and e.get("valid")]
        agree = None
        if len(good) >= 2:
            vals = np.array([e["value"] for _, e in good])
            sg = np.array([e["sigma"] for _, e in good])
            w = 1 / sg ** 2
            mean = float(np.sum(w * vals) / w.sum())
            zs = [abs(a["value"] - b["value"]) / np.hypot(a["sigma"], b["sigma"])
                  for i, (_, a) in enumerate(good) for _, b in good[i + 1:]]
            agree = dict(chi2_reduced=float(np.sum(((vals - mean) / sg) ** 2) / (len(vals) - 1)),
                         max_z=float(max(zs)), leds=[lab for lab, _ in good])
        nominal = next((parts[v["section"]][1]["ranges"][k]["nominal"] for v in leds.values()
                        if k in parts[v["section"]][1].get("ranges", {})), None)
        ranges[k] = dict(ratio=comb, per_led={lab: e for lab, e in zip(labs, ests)}, agreement=agree,
                         nominal=nominal)
    out["ranges"] = ranges
    cs = sorted({c["c"] for v in leds.values() for c in v["cur_linearity"]})
    out["cur_linearity"] = [dict(c=c, **combine([next((x for x in v["cur_linearity"] if x["c"] == c), None)
                                                 for v in leds.values()], list(leds))) for c in cs]
    return out
