"""Output: results JSON, Markdown report and PNG plots."""

import json
import pathlib

import numpy as np

from .measure import step_table


def clean(x):
    """JSON-serializable copy (numpy types, NaN -> None, private keys dropped)"""
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items() if not str(k).startswith("_")}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, np.ndarray):
        return clean(x.tolist())
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return None if not np.isfinite(x) else float(x)
    return x


def results_json(seq, analyses, files, merged):
    recs = []
    for a, f in zip(analyses, files):
        timing = {k: v for k, v in a["timing"].items() if k not in ("boundary_ticks", "boundary_residual_ms")}
        recs.append(dict(file=str(f), label=a["label"], channel=a["channel"], timing=timing,
                         warnings=a["warnings"], notes=a["notes"], dark=a["dark"], n_saturated_steps=a["n_saturated_steps"],
                         pass_kind=a.get("pass_kind"), exposure_factor=a.get("exposure_factor"),
                         responses=a["responses"], results=a["results"], steps=step_table(seq, a)))
    return clean(dict(format="anduril-cal-results", version=1, sequence=seq["name"],
                      recordings=recs, merged=merged))


# ---------------- Markdown ----------------

def fmt(e, digits=4, pct=False):
    if not e or not e.get("valid") or e.get("value") is None:
        return "–"
    v, s = e["value"], e["sigma"]
    if pct:
        return f"{100 * v:.{digits}f} % ± {100 * s:.{digits}f}"
    return f"{v:.{digits}g} ± {s:.2g}"


def key_values_md(ec):
    L = ["## Key values: linear equivalents of exponential PWM p", "",
         "f(p) = light of exponential PWM p / light of linear PWM 255 at the same IMAX / CUR; "
         "q = 255 · f(p) is the linear PWM with the same light.", "",
         "| p | f(p) | ± | linear q | ± | status | model values (loglinear / quant12) |",
         "|---|---|---|---|---|---|---|"]
    for r in ec["key_values"]:
        mv = " / ".join(f"{v['f']:.4g}" for v in r["models"].values()) if r["models"] else ""
        if r["f"] is None:
            L.append(f"| {r['p']} | – | | – | | {r['status']} | {mv} |")
            continue
        st = r["status"] if r["status"] == "measured" else f"**{r['status']}**"
        L.append(f"| {r['p']} | {r['f']:.5g} | {r['sigma']:.2g} | {r['q']:.4g} | {r['q_sigma']:.2g} | {st} | {mv} |")
    if any(r["status"] != "measured" for r in ec["key_values"]):
        L += ["", "Extrapolated values rely on the model fitted on the measured range: their ± combines the "
                  "statistical uncertainty of the chosen model with its difference to the other model. "
                  "See the model fit below."]
    L.append("")
    return L


def exp_curve_md(ec):
    L = ["", "## Exponential PWM curve f(p)", "",
         "Series (blocks × recordings); series without unsaturated anchors are scaled onto the anchored "
         "series of the same LED where they overlap:", "",
         "| series | LED | normalization | scale | overlap points |", "|---|---|---|---|---|"]
    for s in ec["series"]:
        sc = f"{s['scale']:.4f} ± {s['scale_sigma']:.2g}" if s.get("stitched") else "1 (not scaled)"
        L.append(f"| {s['label']} | {s['led']} | {s.get('normalization', '')} | {sc} | {s.get('n_overlap') or ''} |")
    L.append("")
    for n in ec["notes"]:
        L.append(f"- {n}")
    for lc in ec.get("led_checks") or []:
        L += ["", f"Same curve for all LEDs? f_{lc['leds'].split('/')[0]}(p) / f_g(p) over p "
                  f"{lc['p_range'][0]}–{lc['p_range'][1]} ({lc['n']} points): mean "
                  f"{lc['mean_ratio']:.4f} ± {lc['sigma']:.4f}, reduced chi² {lc['chi2_reduced']:.2f}"]
    m = ec.get("model")
    if m:
        L += ["", f"Models fitted on the measured range p {m['fit_range'][0]}–{m['fit_range'][1]} "
                  f"({m['n_points']} points, relative sigma < 5 %); used for extrapolation: **{m['chosen']}**", "",
              "| model | formula | parameters | reduced chi² | residual rms | residual max |",
              "|---|---|---|---|---|---|"]
        for x in m["models"]:
            par = ", ".join(f"{k} = {v:.5g}" for k, v in x["params"].items())
            L.append(f"| {x['name']} | `{x['formula']}` | {par} | {x['chi2_reduced']:.2f} | "
                     f"{100 * x['residual_rms']:.2f} % | {100 * x['residual_max']:.2f} % |")
    L += ["", "| p | f(p) | ± (rel.) | 2^(12(p/255−1)) | sources |", "|---|---|---|---|---|"]
    for pt in ec["points"]:
        if pt["p"] % 8 == 0 or pt["p"] in (1, 2, 3, 6, 24, 75, 127, 150, 255):
            nom = 2.0 ** (12 * (pt["p"] / 255 - 1))
            if pt["valid"]:
                L.append(f"| {pt['p']} | {pt['f']:.5g} | {100 * pt['sigma'] / pt['f']:.2f} % | {nom:.5g} | "
                         f"{', '.join(pt['sources'])} |")
            else:
                L.append(f"| {pt['p']} | – | – | {nom:.5g} | |")
    L += ["", "Full table: `merged.exp_curve.points` in the JSON file."]
    return L


def report_md(seq, analyses, files, merged, plots):
    L = [f"# anduril-cal results: {seq['name']}", ""]
    if seq["name"] == "aux" and "exp_curve" in merged:
        L += key_values_md(merged["exp_curve"])
    L += ["## Recordings", "",
          "| label | exposure factor | frames | tick rate (Hz) | rate drift | timing rms (ms) | dark | "
          "noise/frame | saturated steps |",
          "|---|---|---|---|---|---|---|---|---|"]
    for a, f in zip(analyses, files):
        t = a["timing"]
        drift = (t["rate_end_hz"] / t["rate_start_hz"] - 1) * 100
        dark = ", ".join(f"{c.upper()} {d['mean']:.2f}" for c, d in a["dark"].items())
        noise = ", ".join(f"{c.upper()} {d['noise_per_frame']:.3f}" for c, d in a["dark"].items())
        ef = f"{a['exposure_factor']:g}×" if a.get("exposure_factor") else "–"
        L.append(f"| {a['label']} | {ef} | {len(a['_rec_t'])} | {t['rate_hz']:.4f} | {drift:+.3f} % | "
                 f"{t.get('residual_rms_ms', float('nan')):.1f} | {dark} | {noise} | {a['n_saturated_steps']} |")
    L.append("")
    for a in analyses:
        L.append(f"- **{a['label']}**")
        for c, r in a["responses"].items():
            L.append(f"  - camera response, channel {c.upper()}: {len(r['groups'])} ruler groups "
                     f"({', '.join('/'.join(map(str, g['key'])) for g in r['groups'])}), "
                     f"camera range {r['dy_range'][0]:.2f} … {r['dy_range'][1]:.1f} above dark, "
                     f"ruler rms {100 * r['ruler_rms_rel']:.2f} %, reduced chi² {r['chi2_reduced']:.2f}"
                     + (f", LED drift over the sequence {100 * r['led_drift']['value']:+.2f} ± "
                        f"{100 * r['led_drift']['sigma']:.2f} %" if r.get("led_drift") else ""))
        for w in a["warnings"]:
            L.append(f"  - **warning:** {w}")
        for w in a["notes"]:
            L.append(f"  - note: {w}")
    L.append("")

    if seq["name"] == "aux":
        L += ["## Current range ratios", "",
              "| ranges | nominal | ratio (merged) | q match | " + " | ".join(a["label"] for a in analyses) + " |",
              "|---|---|---|---|" + "---|" * len(analyses)]
        for k, v in merged["ranges"].items():
            per = [fmt(a["results"]["ranges"][k]["ratio"], 5) for a in analyses]
            L.append(f"| {k} mA | {v['nominal']:.3g} | {fmt(v['ratio'], 5)} | {fmt(v['q_match'], 5)} | "
                     + " | ".join(per) + " |")
        L += exp_curve_md(merged["exp_curve"])
        L += ["", "Ruler consistency: linear PWM ruler vs CUR ruler (block ruler-cur, linearized with the PWM "
                  "ruler; s(c)/s(15) / (c/15) is 1 if both are linear):", ""]
        for a in analyses:
            cl = [c for c in a["results"]["cur_linearity"] if c["valid"]]
            if cl:
                dev = max(abs(c["value"] - 1) for c in cl)
                L.append(f"- {a['label']}: max deviation {100 * dev:.2f} % over CUR "
                         f"{min(c['c'] for c in cl)}…{max(c['c'] for c in cl)}")
    else:
        for name, title, ref, cand in (("path23", "Power path 2 → 3", "path 3 at 1.024 V, DAC d",
                                        "path 2 at 2.5 V, DAC a"),
                                       ("path12", "Power path 1 → 2", "path 2 at 1.024 V, DAC d",
                                        "path 1 at 2.5 V, DAC a")):
            m = merged[name]
            L += ["", f"## {title}", "",
                  f"Reference {ref}; candidates {cand}. a* = candidate DAC where both are equal, "
                  "R(d) = a* · 2.5 / (d · 1.024) (nominal Vref ratio).", "",
                  "| d | a* | R(d) | sources |", "|---|---|---|---|"]
            for p in m["per_dac"]:
                L.append(f"| {p['d']} | {fmt(p['a_match'], 6)} | {fmt(p['ratio'], 5)} | "
                         f"{', '.join(p['ratio'].get('sources', []))} |")
            if m["fit"]:
                L += ["", f"Fit L(d) = G · (d − d0) in candidate-path DAC counts at 1.024 V: "
                          f"G = {fmt(m['fit']['gain'], 5)}, d0 = {fmt(m['fit']['offset'], 3)} DAC counts"]
        if "vref" in merged:
            v = merged["vref"]
            L += ["", "## Vref ratio", "",
                  f"2.5 V / 1.024 V reference (path 2): measured {fmt(v['ratio'], 6)}, nominal "
                  f"{v['nominal']:.6f}, measured / nominal {fmt(v['ratio_vs_nominal'], 6)}"]
        L += ["", "## Ramp", "",
              "| level | path | Vref | DAC | ratio to previous | nominal (DAC ratio) | relative to level 1 |",
              "|---|---|---|---|---|---|---|"]
        for r in merged["ramp"]:
            nom = f"{r['ratio_nominal']:.4f}" if "ratio_nominal" in r else ""
            L.append(f"| {r['level']} | {r['path']} | {'2.5 V' if r['vref'] else '1.024 V'} | {r['dac']} | "
                     f"{fmt(r.get('ratio_to_previous'), 5)} | {nom} | {fmt(r.get('relative'), 5)} |")
    L += ["", "## Plots", ""]
    for p in plots:
        L.append(f"![{p.stem}]({p.name})")
    L.append("")
    return "\n".join(L)


# ---------------- plots ----------------

def make_plots(seq, analyses, merged, out, name):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    files = []

    def save(fig, suffix):
        p = out / f"{name}_{suffix}.png"
        fig.savefig(p, dpi=110)
        plt.close(fig)
        files.append(p)

    # timing / segmentation
    fig, axs = plt.subplots(len(analyses), 1, figsize=(14, 3.2 * len(analyses)), squeeze=False)
    for ax, a in zip(axs[:, 0], analyses):
        st = a["_stats"]
        rec, rec_t = a["_rec"], a["_rec_t"]
        t0 = a["timing"]["t0_ms"]
        colors = dict(r="tab:red", g="tab:green", b="tab:blue")
        for c in a["_used"]:
            ax.plot((rec_t - t0) / 1000, rec.channel(c), lw=0.4, color=colors.get(c, "0.5"), alpha=0.6)
        ok = np.isfinite(st["mean"])
        ax.hlines(st["mean"][ok], (st["t_lo"][ok] - t0) / 1000, (st["t_hi"][ok] - t0) / 1000,
                  color="k", lw=1.5)
        if rec.t_lock is not None:
            ax.axvline((rec.t_lock - t0) / 1000, color="tab:orange", lw=0.8, ls="--", label="exposure lock")
            ax.legend(fontsize=7, loc="upper right")
        ax.set_title(f"{a['label']}: signal ({', '.join(c.upper() for c in a['_used'])}) and step means "
                     "(middle 60 %, each step in its channel)")
        ax.set_xlabel("s after the sequence start")
        ax.set_xlim((rec_t[0] - t0) / 1000, (rec_t[-1] - t0) / 1000)
    fig.tight_layout()
    save(fig, "timing")

    # camera response: one column per recording and camera channel
    cols = [(a, c) for a in analyses for c in a["responses"]]
    fig, axs = plt.subplots(2, len(cols), figsize=(6 * len(cols), 8), squeeze=False,
                            gridspec_kw=dict(height_ratios=[3, 1]))
    for j, (a, c) in enumerate(cols):
        r, cv = a["responses"][c], a["_curves"][c]
        ax, axr = axs[0, j], axs[1, j]
        for g in r["groups"]:
            dy = np.array(g["dy"])
            ax.loglog(dy, np.array(g["x"]) * g["scale"], "o", ms=3, label="/".join(map(str, g["key"])))
            axr.semilogx(dy, 100 * np.array(g["residual"]), "o", ms=3)
        grid = np.geomspace(r["dy_range"][0] * 0.7, r["dy_range"][1] * 1.3, 300)
        ax.loglog(grid, cv(grid), "k-", lw=1)
        ax.set_title(f"{a['label']}: camera response, channel {c.upper()}", fontsize=9)
        ax.set_xlabel("camera value above dark")
        ax.set_ylabel("linear light (ruler units)")
        ax.legend(fontsize=7)
        axr.axhline(0, color="k", lw=0.5)
        axr.set_ylabel("ruler residual (%)")
        axr.set_xlabel("camera value above dark")
    fig.tight_layout()
    save(fig, "response")

    if seq["name"] == "aux":
        ec = merged["exp_curve"]
        p = np.arange(256)
        nom = 2.0 ** (12 * (p / 255 - 1))
        fig, (ax, axr) = plt.subplots(2, 1, figsize=(10, 9), gridspec_kw=dict(height_ratios=[3, 1.3]))
        for a, lab in zip(analyses, merged.get("recordings", [])):
            for s in a["results"]["exp_series"]:
                sc = next((x for x in ec["series"] if x["label"] == f"{lab}: {s['block']} ({s['led']})"), None)
                pts = [q for q in s["points"] if q["valid"]]
                if not pts or sc is None:
                    continue
                ax.semilogy([q["p"] for q in pts], [q["f"] * sc["scale"] for q in pts],
                            "." if s["led"] == "g" else "x", ms=4, label=f"{a['label']}: {s['block']} ({s['led']})")
        mp = [q for q in ec["points"] if q["valid"]]
        pm = np.array([q["p"] for q in mp])
        fm = np.array([q["f"] for q in mp])
        sm = np.array([q["sigma"] for q in mp])
        ax.semilogy(pm, fm, "k-", lw=0.8, label="merged")
        ax.semilogy(p, nom, "--", color="0.6", lw=0.8, label="2^(12 (p/255 − 1))")
        kv = ec["key_values"]
        for j, r in enumerate(kv):
            if r["f"] is None:
                continue
            meas = r["status"] == "measured"
            ax.plot(r["p"], r["f"], "o", ms=8, mfc="tab:red" if meas else "none", mec="tab:red")
            ax.annotate(f"p={r['p']}: q={r['q']:.3g}" + ("" if meas else " (extrap.)"), (r["p"], r["f"]),
                        textcoords="offset points", xytext=(6, -12 if j % 2 else 6), fontsize=7)
        ax.set_xlabel("exponential PWM p")
        ax.set_ylabel("fraction of linear PWM 255")
        ax.set_title("aw2016 exponential PWM curve (circles: key values, open = extrapolated)")
        ax.legend(fontsize=7)
        axr.errorbar(pm, fm / nom[pm], yerr=sm / nom[pm], fmt=".", ms=3, lw=0.5)
        axr.set_ylabel("merged / 2^(12 (p/255 − 1))")
        axr.set_xlabel("exponential PWM p")
        fig.tight_layout()
        save(fig, "exp_curve")

    # comparison zero crossings
    blocks = []
    if seq["name"] == "aux":
        for k in analyses[0]["results"]["ranges"]:
            blocks.append((f"range {k} mA", lambda a, k=k: a["results"]["ranges"][k]["q_match"], "q"))
    else:
        for nm in ("path23", "path12"):
            for j, pd in enumerate(analyses[0]["results"][nm]["per_dac"]):
                blocks.append((pd["block"], lambda a, nm=nm, j=j: a["results"][nm]["per_dac"][j]["a_match"], "a"))
        if "vref" in analyses[0]["results"]:
            blocks.append(("vref", lambda a: a["results"]["vref"]["a_match"], "a"))
    if blocks:
        nc = 3
        nr = int(np.ceil(len(blocks) / nc))
        fig, axs = plt.subplots(nr, nc, figsize=(5 * nc, 3.3 * nr), squeeze=False)
        for ax, (title, get, xl) in zip(axs.ravel(), blocks):
            for a in analyses:
                zc = get(a)
                pts = [q for q in zc["points"] if q["valid"]]
                if not pts:
                    continue
                x = np.array([q["x"] for q in pts])
                y = 100 * np.array([q["rel"] for q in pts])
                e = 100 * np.array([q["sigma"] for q in pts])
                l = ax.errorbar(x, y, yerr=e, fmt=".", ms=3, lw=0.5, label=a["label"])
                if zc.get("valid") and "fit" in zc:
                    f = zc["fit"]
                    xx = np.linspace(f["x_from"], f["x_to"], 10)      # the fitted window
                    ax.plot(xx, 100 * (f["a"] + f["b"] * (xx - f["x_mean"])), "-", lw=0.8, color=l[0].get_color())
                    ax.axvline(zc["value"], color=l[0].get_color(), lw=0.6, ls=":")
            ax.axhline(0, color="k", lw=0.5)
            ax.set_title(title, fontsize=9)
            ax.set_xlabel(f"candidate {xl}")
            ax.set_ylabel("cand / ref − 1 (%)")
            ax.legend(fontsize=6)
        for ax in axs.ravel()[len(blocks):]:
            ax.set_visible(False)
        fig.tight_layout()
        save(fig, "comparisons")

    if seq["name"] == "main":
        rr = [r for r in merged["ramp"] if r.get("ratio_to_previous") and r["ratio_to_previous"]["valid"]]
        fig, ax = plt.subplots(figsize=(11, 4.5))
        lv = np.array([r["level"] for r in rr])
        v = np.array([r["ratio_to_previous"]["value"] for r in rr])
        s = np.array([r["ratio_to_previous"]["sigma"] for r in rr])
        ax.errorbar(lv, v, yerr=s, fmt="o", ms=3, label="measured (merged)")
        nl = [r for r in rr if "ratio_nominal" in r]
        ax.plot([r["level"] for r in nl], [r["ratio_nominal"] for r in nl], "x", color="0.5",
                label="DAC ratio (same path and Vref)")
        ax.set_xlabel("ramp level")
        ax.set_ylabel("light(level) / light(level − 1)")
        ax.set_title("main LED ramp: level-to-level ratios")
        ax.legend()
        fig.tight_layout()
        save(fig, "ramp")
    return files


def write_all(seq, analyses, files, merged, out, name):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    plots = make_plots(seq, analyses, merged, out, name)
    data = results_json(seq, analyses, files, merged)
    (out / f"{name}.json").write_text(json.dumps(data, indent=1))
    (out / f"{name}.md").write_text(report_md(seq, analyses, files, merged, plots))
    return [out / f"{name}.json", out / f"{name}.md"] + plots
