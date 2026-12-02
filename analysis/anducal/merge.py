"""Combine the results of several recordings of the same sequence (e.g. short and long exposure).

Scalar results: among the valid estimates (unsaturated, enough signal), take the most precise ones
(standard error within 3x of the best) and average them with inverse-variance weights.
Exp curve: recordings without unsaturated anchors (long exposure) are scaled onto the reference
recording (the one normalized by its anchors) in the overlap, then combined per p like scalars.
"""

import numpy as np

from .measure import estimate, fit_gain_offset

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


def _exp_points(a):
    pts = a["results"]["exp_curve"]["points"]
    return {p["p"]: p for p in pts}


def merge_exp_curve(analyses, labels):
    curves = [_exp_points(a) for a in analyses]
    anchored = [a["results"]["exp_curve"]["normalization"] == "anchors" for a in analyses]
    nvalid = [sum(1 for p in c.values() if p["valid"]) for c in curves]
    ref = max(range(len(curves)), key=lambda i: (anchored[i], nvalid[i]))
    scales, notes = [], []
    for i, c in enumerate(curves):
        if i == ref:
            scales.append(dict(label=labels[i], scale=1.0, sigma=0.0, n_overlap=None, reference=True))
            continue
        lr, w = [], []
        for p, q in c.items():
            r = curves[ref].get(p)
            if r and r["valid"] and q["valid"]:
                s1, s2 = r["sigma"] / r["f"], q["sigma"] / q["f"]
                if s1 < 0.02 and s2 < 0.02:
                    lr.append(np.log(r["f"] / q["f"])); w.append(1 / (s1 ** 2 + s2 ** 2))
        if len(lr) >= 3:
            lr, w = np.array(lr), np.array(w)
            m = float(np.sum(w * lr) / w.sum())
            sd = float(np.sqrt(np.sum(w * (lr - m) ** 2) / w.sum() / max(len(lr) - 1, 1)))
            scales.append(dict(label=labels[i], scale=float(np.exp(m)), sigma=max(sd, 1 / np.sqrt(w.sum())),
                               n_overlap=len(lr), reference=False))
        else:
            if anchored[i]:
                scales.append(dict(label=labels[i], scale=1.0, sigma=0.0, n_overlap=len(lr), reference=False))
            else:
                scales.append(dict(label=labels[i], scale=None, sigma=None, n_overlap=len(lr), reference=False))
                notes.append(f"{labels[i]}: no overlap with the reference exp curve, not used")
    merged = []
    for p in range(256):
        ests, labs = [], []
        for i, c in enumerate(curves):
            q = c.get(p)
            sc = scales[i]["scale"]
            if q is None or sc is None or not q["valid"]:
                continue
            ests.append(estimate(q["f"] * sc, np.hypot(q["sigma"] * sc, q["f"] * sc * scales[i]["sigma"])))
            labs.append(labels[i])
        e = combine(ests, labs)
        merged.append(dict(p=p, f=e["value"], sigma=e["sigma"], valid=e["valid"], sources=e["sources"]))
    return dict(reference=labels[ref], scales=scales, points=merged, notes=notes)


def merge_aux(analyses, labels):
    R = [a["results"] for a in analyses]
    out = dict(exp_curve=merge_exp_curve(analyses, labels))
    out["ranges"] = {k: dict(ratio=combine([r["ranges"][k]["ratio"] for r in R], labels),
                             q_match=combine([r["ranges"][k]["q_match"] for r in R], labels),
                             nominal=R[0]["ranges"][k]["nominal"])
                     for k in R[0]["ranges"]}
    rows = []
    for j, row in enumerate(R[0]["lone_rows"]["rows"]):
        p = row["p"]
        per = [next(x for x in r["lone_rows"]["rows"] if x["p"] == p) for r in R]
        frac = combine([x.get("fraction", x) for x in per], labels)
        qe = combine([x.get("q_equivalent", x) for x in per], labels)
        e = next((pt for pt in out["exp_curve"]["points"] if pt["p"] == p), None)
        rows.append(dict(p=p, fraction=frac, q_equivalent=qe,
                         exp_curve_f=e["f"] if e else None, exp_curve_sigma=e["sigma"] if e else None))
    out["lone_rows"] = rows
    return out


def merge_main(analyses, labels):
    R = [a["results"] for a in analyses]
    out = {}
    for name in ("path23", "path12"):
        per = []
        for j, row in enumerate(R[0][name]["per_dac"]):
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
        m = dict(level=row["level"], path=row["path"], vref=row["vref"], dac=row["dac"])
        if "ratio_to_previous" in row:
            m["ratio_to_previous"] = combine([x["ratio_to_previous"] for x in rows], labels)
        if "ratio_nominal" in row:
            m["ratio_nominal"] = row["ratio_nominal"]
        ramp.append(m)
    # relative brightness of every level (product of the merged ratios), level 1 = 1
    rel, srel = 1.0, 0.0
    for m in ramp:
        r = m.get("ratio_to_previous")
        if r is None:
            m["relative"] = estimate(1.0, 0.0)
            continue
        if not r["valid"] or rel is None:
            rel = None
            m["relative"] = estimate(np.nan, np.nan, False)
            continue
        srel = np.hypot(srel, r["sigma"] / r["value"])
        rel *= r["value"]
        m["relative"] = estimate(rel, rel * srel)
    out["ramp"] = ramp
    return out


def merge(seq, analyses):
    labels = [a["label"] for a in analyses]
    if len(set(labels)) < len(labels):
        labels = [f"{a['label']} [{i}]" for i, a in enumerate(analyses)]
    res = merge_aux(analyses, labels) if seq["name"] == "aux" else merge_main(analyses, labels)
    res["recordings"] = labels
    return res
