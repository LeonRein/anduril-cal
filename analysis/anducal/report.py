"""Output: results JSON, Markdown report and PNG plots."""

import json
import pathlib

import numpy as np

from . import dips as dips_mod
from .io import is_aux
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
                      timeline=seq.get("_path"), total_ticks=seq["total_ticks"], recordings=recs, merged=merged))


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
        st = r["status"] if r["status"] == "measured" or r["status"].startswith("interpolated") else f"**{r['status']}**"
        L.append(f"| {r['p']} | {r['f']:.5g} | {r['sigma']:.2g} | {r['q']:.4g} | {r['q_sigma']:.2g} | {st} | {mv} |")
    if any(r["status"] != "measured" and not r["status"].startswith("interpolated") for r in ec["key_values"]):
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
    if seq.get("_path"):
        L += [f"Timeline: `{seq['_path']}` ({seq['total_ticks']} ticks, {len(seq['steps'])} steps)", ""]
    if is_aux(seq["name"]) and "exp_curve" in merged:
        L += key_values_md(merged["exp_curve"])
    L += ["## Recordings", "",
          "| label | exposure factor | frames | tick rate (Hz) | rate drift | timing rms (ms) | dark | "
          "noise/frame | saturated steps |",
          "|---|---|---|---|---|---|---|---|---|"]
    for a, f in zip(analyses, files):
        t = a["timing"]
        drift = (t["rate_end_hz"] / t["rate_start_hz"] - 1) * 100
        if a.get("linear"):
            dark = ", ".join(f"{c.upper()} {d['mean']:.3g}" for c, d in a["dark"].items())
            noise = ", ".join(f"{c.upper()} {d['noise_per_frame']:.3g}" for c, d in a["dark"].items())
        else:
            dark = ", ".join(f"{c.upper()} {d['mean']:.2f}" for c, d in a["dark"].items())
            noise = ", ".join(f"{c.upper()} {d['noise_per_frame']:.3f}" for c, d in a["dark"].items())
        ef = f"{a['exposure_factor']:g}×" if a.get("exposure_factor") else "–"
        L.append(f"| {a['label']} | {ef} | {len(a['_rec_t'])} | {t['rate_hz']:.4f} | {drift:+.3f} % | "
                 f"{t.get('residual_rms_ms', float('nan')):.1f} | {dark} | {noise} | {a['n_saturated_steps']} |")
    L.append("")
    for a in analyses:
        L.append(f"- **{a['label']}**")
        if a.get("camera"):
            cam = a["camera"]
            L.append(f"  - native app: camera mode {cam.get('mode')}, {cam.get('fps')} fps"
                     + (", raw sensor values (linear, divided by exposure × ISO / 100)" if a.get("linear") else ""))
        for c, dm in (a.get("dark_model") or {}).items():
            L.append(f"  - dark level, channel {c.upper()}: {dm['a']:.4g} + {dm['b_dn']:.3g} DN / (exposure × ISO / 100) "
                     f"(black level error), rms {dm['rms_dn']:.3g} DN")
        for c, r in a["responses"].items():
            if r.get("linear"):
                lin = "; ".join(f"{'/'.join(map(str, g['key']))}: slope {g['slope']:.4f} ± {g['slope_sigma']:.4f}"
                                for g in r.get("linearity", []) if "slope" in g)
                if not r["groups"]:
                    L.append(f"  - camera response, channel {c.upper()}: identity (raw), {r.get('units')}")
                    continue
                L.append(f"  - camera response, channel {c.upper()}: identity (raw, linear); units of "
                         f"{'/'.join(map(str, r['primary_used']))}; {len(r['groups'])} ruler groups; linearity check: "
                         f"ruler rms {100 * r['ruler_rms_rel']:.2f} %, reduced chi² {r['chi2_reduced']:.2f}"
                         + (f"; log-log slopes (1 = linear): {lin}" if lin else "")
                         + (f", LED drift over the sequence {100 * r['led_drift']['value']:+.2f} ± "
                            f"{100 * r['led_drift']['sigma']:.2f} %" if r.get("led_drift") else ""))
                continue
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
    for a in analyses:
        links = a["results"].get("group_links")
        if not links:
            continue
        L += [f"## Exposure groups: {a['label']}", "",
              "Light of the same setting on both sides of an exposure group change (exposure and ISO may "
              "change there; values are divided by exposure × ISO / 100): 1 if the camera gain steps are "
              "exactly linear. Results are taken within one exposure group (ramp: the repeated level, exp "
              "curve: the group's own anchors, comparisons: alternating steps), so a mismatch here does "
              "not enter them; ruler groups spanning exposure groups are split.", "",
              "| groups | exposure × ISO / 100 | via | n | ratio | deviation | z | |", "|---|---|---|---|---|---|---|---|"]
        for x in links:
            pe = x["exposure_iso"]
            pe = f"{pe[0]:.3g} → {pe[1]:.3g}" if pe and None not in pe else "–"
            dev = 100 * (x["ratio"]["value"] - 1) if x["ratio"]["value"] is not None else float("nan")
            L.append(f"| g{x['groups'][0]} → g{x['groups'][1]} | {pe} | {x['via']} | {x['n']} | {fmt(x['ratio'], 5)} | "
                     f"{dev:+.2f} % | {x['z']:+.1f} | {'ok' if x['ok'] else '**inconsistent**'} |")
        L.append("")

    if is_aux(seq["name"]):
        L += ["## Current range ratios", "",
              "| ranges | nominal | ratio (merged) | q match | " + " | ".join(a["label"] for a in analyses) + " |",
              "|---|---|---|---|" + "---|" * len(analyses)]
        for k, v in merged["ranges"].items():
            per = [fmt(a["results"]["ranges"][k]["ratio"], 5) for a in analyses]
            L.append(f"| {k} mA | {v['nominal']:.3g} | {fmt(v['ratio'], 5)} | {fmt(v['q_match'], 5)} | "
                     + " | ".join(per) + " |")
        L += exp_curve_md(merged["exp_curve"])
        L += ["", "Ruler consistency: linear PWM ruler vs CUR ruler (block ruler-cur, linearized with the PWM "
                  "ruler; s(c)/s(15) / (c/15), or where CUR 15 is saturated s(c) / (255 c/15) in the PWM "
                  "ruler's units; 1 if both are linear):", ""]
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
            if not m["per_dac"]:
                continue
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
        L += ramp_md(merged["ramp"])
    L += ["", "## Plots", ""]
    for p in plots:
        L.append(f"![{p.stem}]({p.name})")
    L.append("")
    return "\n".join(L)


def rel_fmt(e):
    if not e or not e.get("valid"):
        return "–"
    if e["value"] == 1.0 and e["sigma"] == 0.0:
        return f"1 (level {e.get('to')})"
    return f"{fmt(e, 5)} (to {e.get('to')})"


def ramp_md(ramp, title="## Ramp", sources=False):
    L = ["", title, "",
         "Ratio to the previous level: measured directly; 'from comparison fit' is predicted by the power "
         "path comparison fit (G, d0) where the step crosses a path or stays on path 3. The used ratio is "
         "the direct one if valid, else the fit's.", "",
         "| level | path | Vref | DAC | ratio to previous (direct) | from comparison fit | nominal (DAC ratio) | "
         "used | relative (to level) |" + (" per sequence |" if sources else ""),
         "|---|---|---|---|---|---|---|---|---|" + ("---|" if sources else "")]
    for r in ramp:
        nom = f"{r['ratio_nominal']:.4f}" if "ratio_nominal" in r else ""
        ff = r.get("ratio_from_fit")
        fit = f"{fmt(ff, 5)} ({ff['fit']})" if ff and ff.get("valid") else ""
        used = fmt(r.get("ratio"), 5)
        if r.get("ratio_source") and r["ratio_source"] != "direct":
            used += f" ({r['ratio_source']})"
        row = (f"| {r['level']} | {r['path']} | {'2.5 V' if r['vref'] else '1.024 V'} | {r['dac']} | "
               f"{fmt(r.get('ratio_to_previous'), 5)} | {fit} | {nom} | {used} | {rel_fmt(r.get('relative'))} |")
        if sources:
            per = "; ".join(f"{k}: {fmt(v, 5)}" + (f" ({v['source']})" if v.get("source") not in (None, "direct") else "")
                            for k, v in r.get("sources", {}).items())
            ag = r.get("agreement")
            if ag and ag.get("z") is not None:
                per += f"; z = {ag['z']:+.2f}"
            row += f" {per} |"
        L.append(row)
    fits = [r for r in ramp if r.get("ratio_from_fit") and r["ratio_from_fit"].get("valid")]
    if fits:
        L.append("")
    prev = {r["level"]: r for r in ramp}
    for r in fits:
        d = r.get("ratio_to_previous")
        f = r["ratio_from_fit"]
        sat = []
        for lv in (r["level"] - 1, r["level"]):
            for lab, x in (prev.get(lv, {}).get("saturated") or {}).items():
                sat.append(f"level {lv}: {100 * x:.1f} % saturated pixels in {lab}")
        direct = (f"direct {fmt(d, 5)}" + (f", fit − direct = {r['fit_vs_direct_z']:+.2f} σ" if "fit_vs_direct_z" in r else "")
                  if d and d.get("valid") else "direct step invalid" + (f": {'; '.join(sat)}" if sat else ""))
        L.append(f"- step {r['level'] - 1}→{r['level']} from {f['fit']} fit: {fmt(f, 5)} ({direct})")
    return L


def combined_ramp_md(comb):
    L = [f"# anduril-cal results: main LED ramp, combined ({', '.join(comb['parts'])})", "",
         "Each level-to-level ratio from every sequence that has both levels (mainlow: levels 1–12 through "
         "the diffuser; main: levels 6–53), combined with inverse-variance weights; z: agreement between "
         "two sequences (should be within ±2–3)."]
    L += ramp_md(comb["ramp"], title="## Ramp", sources=True)
    zs = [r["agreement"]["z"] for r in comb["ramp"] if r.get("agreement") and r["agreement"].get("z") is not None]
    if zs:
        L += ["", f"Overlap: {len(zs)} ratios measured in two sequences, |z| max {max(abs(z) for z in zs):.2f}, "
                  f"rms {float(np.sqrt(np.mean(np.square(zs)))):.2f}."]
    L.append("")
    return "\n".join(L)


def write_combined_ramp(comb, out, name="ramp_combined"):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.json").write_text(json.dumps(clean(dict(format="anduril-cal-ramp", version=1, **comb)), indent=1))
    (out / f"{name}.md").write_text(combined_ramp_md(comb))
    return [out / f"{name}.json", out / f"{name}.md"]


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
    cols = [(a, c) for a in analyses for c in a["responses"] if a["responses"][c].get("groups")]
    fig, axs = plt.subplots(2, max(len(cols), 1), figsize=(6 * max(len(cols), 1), 8), squeeze=False,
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
        ax.set_title(f"{a['label']}: camera response, channel {c.upper()}"
                     + (" (identity: raw)" if r.get("linear") else ""), fontsize=9)
        ax.set_xlabel("camera value above dark")
        ax.set_ylabel("linear light (ruler units)")
        ax.legend(fontsize=7)
        axr.axhline(0, color="k", lw=0.5)
        axr.set_ylabel("ruler residual (%)")
        axr.set_xlabel("camera value above dark")
    fig.tight_layout()
    save(fig, "response")

    if is_aux(seq["name"]):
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
    if is_aux(seq["name"]):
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

    if not is_aux(seq["name"]):
        rr = [r for r in merged["ramp"] if r.get("ratio_to_previous") and r["ratio_to_previous"]["valid"]]
        fig, ax = plt.subplots(figsize=(11, 4.5))
        lv = np.array([r["level"] for r in rr])
        v = np.array([r["ratio_to_previous"]["value"] for r in rr])
        s = np.array([r["ratio_to_previous"]["sigma"] for r in rr])
        ax.errorbar(lv, v, yerr=s, fmt="o", ms=3, label="measured (merged)")
        ff = [r for r in merged["ramp"] if r.get("ratio_from_fit") and r["ratio_from_fit"]["valid"]]
        if ff:
            ax.errorbar([r["level"] for r in ff], [r["ratio_from_fit"]["value"] for r in ff],
                        yerr=[r["ratio_from_fit"]["sigma"] for r in ff], fmt="s", mfc="none", ms=6,
                        label="from the power path comparison fit")
        nl = [r for r in rr if "ratio_nominal" in r]
        ax.plot([r["level"] for r in nl], [r["ratio_nominal"] for r in nl], "x", color="0.5",
                label="DAC ratio (same path and Vref)")
        ax.set_xlabel("ramp level")
        ax.set_ylabel("light(level) / light(level − 1)")
        ax.set_title(f"main LED ramp ({seq['name']}): level-to-level ratios")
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


# ---------------- switch run: dips (anducal/dips.py) ----------------

def _pct(x, d=1):
    return "–" if x is None or not np.isfinite(x) else f"{100 * x:.{d}f} %"


def _st(s, scale=1.0, fmt="{:.0f}", unit=""):
    """median (min – max) of a _stats dict"""
    if not s:
        return "–"
    m, lo, hi = (scale * s[k] for k in ("median", "min", "max"))
    if s["n"] == 1 or abs(hi - lo) < 1e-12:
        return fmt.format(m) + unit
    return f"{fmt.format(m)}{unit} ({fmt.format(lo)}–{fmt.format(hi)})"


def _path(p, v):
    def one(a, b):
        return f"{a}" if a == b else f"{a}→{b}"
    pv = [f"P{x}/{'2.5' if y else '1.0'}" if x is not None else "?" for x, y in zip(p, v)]
    return one(*pv)


def kick_md(a):
    """the kick variants (run file `kicks`: DAC factor and duration when the path goes up) side by side,
    for every pair / direction they were tested at"""
    kicks = a["kicks"]
    rows = [r for r in a["summary"] if r["method"] in kicks or r["method"] == "anduril"]
    pairs = sorted({(tuple(r["pair"]), r["direction"]) for r in rows if r["method"] in kicks},
                   key=lambda x: (x[0], x[1] != "up"))
    if not pairs:
        return []
    L = ["", "### Kick variants", "",
         "Kick = after the change to a higher power path, DAC × factor for a few ms, then the level's DAC.", "",
         "| transition | method | kick | dips | depth | min / new | duration (ms) | overshoot | settling (ms) |",
         "|---|---|---|---|---|---|---|---|---|"]
    for pair, d in pairs:
        for r in sorted([r for r in rows if tuple(r["pair"]) == pair and r["direction"] == d],
                        key=lambda r: (r["method"] != "anduril", r["method"])):
            k = kicks.get(r["method"])
            kk = f"×{k['factor']:g}, {k['ms']:g} ms" if k else "none"
            dip = f"**{r['n_dip']}/{r['n']}**" if r["n_dip"] else f"0/{r['n']}"
            L.append(f"| {r['transition']} {d} | {r['method']} | {kk} | {dip} | {_st(r['depth'], 100, '{:.1f}', ' %')} | "
                     f"{_st(r['min_rel_new'], fmt='{:.3f}')} | {_st(r['duration_ms'])} | "
                     f"{_st(r['overshoot'], 100, '{:.1f}', ' %')} | {_st(r['settling_ms'])} |")
    return L


def switch_md(run_name, sections, plots=()):
    L = [f"# anduril-cal results: {run_name} (main LED level changes, time resolved)", "",
         "Every transition of the switch blocks (a level pair a ↔ b, repeated, per switching method) and "
         "the continuous ramps (one level per tick), measured with the section's camera mode. Light "
         "values are relative to the new level's settled value (median over 40–90 % of the step). "
         "**Dip**: the light falls more than "
         f"{100 * dips_mod.DIP_MIN:.0f} % (and {dips_mod.DIP_Z:.0f} σ of the frame noise) below min(old, new); "
         "depth = 1 − min / min(old, new); duration = until the light stays ≥ 95 % of the new level (up) / "
         "of min(old, new) (down); recovery τ and the remaining fraction from a fit of "
         "new · (1 − D e^(−t/τ)), averaged over each frame's exposure; settling = until within ±2 % (or 3 σ) "
         "of the new level. Each frame averages the light over its exposure, so short dips look shallower "
         "than they are (see the exposure below).", ""]
    for a in sections:
        t = a["timing"]
        ex = a.get("exposure_ms")
        L += [f"## {a['section']}: {a['mode']} at {a['fps']:.0f} fps, channel {a['channel'].upper()}", "",
              f"- signal: {a['signal']}; exposure {_st(ex, fmt='{:.2f}', unit=' ms') if ex else 'unknown'}; "
              f"frame noise {_pct(a['noise_rel'], 2)} of the level",
              f"- timing: tick rate {t['rate_hz']:.4f} Hz, {t.get('n_used', 0)} step boundaries, "
              f"rms {t.get('residual_rms_ms', float('nan')):.2f} ms"]
        for w in a["warnings"]:
            L.append(f"- **warning:** {w}")
        for n in a["notes"]:
            L.append(f"- note: {n}")
        L += ["", "### Which transitions dip?", "",
              "| pair | power path / Vref | dips going up | dips going down | only up? | methods without a dip |",
              "|---|---|---|---|---|---|"]
        summ = {(tuple(r["pair"]), r["direction"], r["method"]): r for r in a["summary"]}
        for v in a["verdict"]:
            pair = tuple(v["pair"])
            ex_up = next((r for r in a["summary"] if tuple(r["pair"]) == pair and r["direction"] == "up"), None)
            pp = _path(ex_up["path"], ex_up["vref"]) if ex_up else ""

            def dd(d):
                if not v[d]["methods"]:
                    return "–"
                if not v[d]["dips"]:
                    return f"no ({', '.join(v[d]['methods'])})"
                return "; ".join(f"**{m}** {x['n_dip']}/{x['n']}, depth {_pct(x['depth'], 0)}, "
                                 f"{x['duration_ms']:.0f} ms" for m, x in v[d]["dips"].items())
            only = "yes" if v["only_up"] else ("–" if not v["dips"] else "no")
            avoid = ", ".join(v["avoided_by"]) if v["dips"] else "(no dip)"
            if v["dips"] and not v["avoided_by"]:
                avoid = "none"
            L.append(f"| {pair[0]}↔{pair[1]} | {pp} | {dd('up')} | {dd('down')} | {only} | {avoid} |")
        L += ["", "### Transitions", "",
              "Median over the repetitions (range in brackets).", "",
              "| transition | method | dips | depth | min / new | duration (ms) | recovery τ (ms) | remaining | "
              "overshoot | settling (ms) | new / old (nominal) |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in a["summary"]:
            dip = f"**{r['n_dip']}/{r['n']}**" if r["n_dip"] else f"0/{r['n']}"
            ratio = _st(r["ratio"], fmt="{:.3f}") + (f" ({r['expected_ratio']:.3f})"
                                                       if np.isfinite(r["expected_ratio"] or np.nan) else "")
            L.append(f"| {r['transition']} {r['direction']} | {r['method']} | {dip} | "
                     f"{_st(r['depth'], 100, '{:.1f}', ' %')} | {_st(r['min_rel_new'], fmt='{:.3f}')} | "
                     f"{_st(r['duration_ms'])} | {_st(r['tau_ms'])} | {_st(r['remaining'], fmt='{:.2f}')} | "
                     f"{_st(r['overshoot'], 100, '{:.1f}', ' %')} | {_st(r['settling_ms'])} | {ratio} |")
        if a.get("kicks"):
            L += kick_md(a)
        rp = a.get("ramps")
        if rp:
            npas = rp.get("n_passes") or {}
            ty = rp.get("typical") or {}
            L += ["", "### Continuous ramps", "",
                  f"Blocks {', '.join(rp['blocks'])}; passes per method and direction: "
                  + ", ".join(f"{k} {n}" for k, n in npas.items()) + ". Per level boundary and pass: dip = "
                  "1 − light / the lowest level the frame's exposure can see (± "
                  f"{rp['margin_ms']:.1f} ms timing margin), spike = light / the highest − 1. Levels: the "
                  "non-decreasing staircase fitted to all passes (median of the frames inside a level; at 60 fps, "
                  "where a frame is as long as a level, a deconvolution), per direction (a robust line of the ratio up or down / all over the levels). "
                  "Reported from "
                  f"{100 * rp['threshold']:.0f} %; a dip over several boundaries at its onset (at 60 fps "
                  "the onset can be one of two boundaries: \"or\")."
                  + (f" Up passes vs down passes, same level: {_st(rp['up_vs_down'], 100, '{:+.1f}', ' %')}."
                     if rp.get("up_vs_down") else "")
                  + (f" Typical (median / 90 %) of all boundaries: dip {_pct(ty.get('dip_median'))} / "
                     f"{_pct(ty.get('dip_p90'))}, spike {_pct(ty.get('spike_median'))} / {_pct(ty.get('spike_p90'))}."
                     if ty.get("dip_median") is not None else ""), ""]
            if rp["summary"]:
                L += ["| method | direction | at transition | path / Vref | dips | depth | duration (ms) | "
                      "levels | spikes | overshoot |", "|---|---|---|---|---|---|---|---|---|---|"]
                for r in rp["summary"]:
                    po = [o for o in r.get("possible_onsets") or [] if o != r["transition"]]
                    tr = r["transition"] + (f" (or {', '.join(po)})" if po else "")
                    L.append(f"| {r['method']} | {r['direction']} | {tr} | {_path(r['path'], r['vref'])} | "
                             f"{r['n_dip']}/{r['n_seen']} | {_st(r['depth'], 100, '{:.1f}', ' %')} | "
                             f"{_st(r['duration_ms'])} | {_st(r['levels_spanned'])} | {r['n_spike']}/{r['n_seen']} | "
                             f"{_st(r['overshoot'], 100, '{:.1f}', ' %')} |")
            else:
                L.append(f"No dips or spikes in {len(rp['passes'])} ramp passes.")
            if rp["non_monotone"]:
                L += ["", "Levels not brighter than the level below (unconstrained fit; the staircase used is "
                          "made non-decreasing): " + ", ".join(f"{x['level']} (×{x['ratio_to_below']:.3f})"
                                                               for x in rp["non_monotone"])]
        L.append("")
        for p in plots:
            if f"_{a['section']}_" in p.name:
                L.append(f"![{p.stem}]({p.name})")
        L.append("")
    L += ["## Assumptions", "",
          "- hs (240 fps video): camera values are decoded with the sRGB curve; the phone's real video tone "
          "curve is unknown, so depths and ratios are approximate (a few %); timing is not affected.",
          "- raw: values are linear (black-level corrected, divided by exposure × ISO / 100).",
          "- A frame averages the light over its exposure: dips shorter than the exposure are smoothed; the "
          "fitted τ / remaining fraction account for it, the raw depth does not.",
          "- Times: the middle of each frame's exposure (sensor time stamp + exposure / 2), the step "
          "boundaries from the section's own timing fit.", ""]
    return "\n".join(L)


def switch_plots(run_name, sections, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    files = []
    base_colors = {"anduril": "tab:blue", "dac0": "tab:orange", "safe": "tab:green", "kick": "tab:red"}
    extra = ["tab:purple", "tab:brown", "tab:pink", "tab:olive", "tab:cyan", "tab:gray"]
    for a in sections:
        names = []
        for r in a["transitions"]:
            if r.get("method") and r["method"] not in names:
                names.append(r["method"])
        colors = {m: base_colors.get(m) for m in names}
        k = 0
        for m in names:
            if colors[m] is None:
                colors[m] = extra[k % len(extra)]
                k += 1
        pairs = sorted({tuple(r["pair"]) for r in a["transitions"] if r.get("valid")})
        if pairs:
            fig, axs = plt.subplots(len(pairs), 2, figsize=(12, 2.6 * len(pairs)), squeeze=False, sharex=True)
            for row, pair in zip(axs, pairs):
                for ax, d in zip(row, ("up", "down")):
                    for m in colors:
                        rs = [r for r in a["transitions"] if r.get("valid") and tuple(r["pair"]) == pair
                              and r["direction"] == d and r["method"] == m]
                        for k, r in enumerate(rs):
                            x, y = r["_profile"]
                            ax.plot(x, y, "-", lw=0.6, color=colors[m], alpha=0.6,
                                    label=f"{m} ({len(rs)})" if k == 0 else None)
                    ax.axhline(1, color="k", lw=0.5)
                    ax.axhline(dips_mod.RECOVER, color="0.6", lw=0.5, ls=":")
                    ax.axvline(0, color="k", lw=0.5, ls="--")
                    a0, b0 = (pair if d == "up" else pair[::-1])
                    ax.set_title(f"{a['section']}: {a0}→{b0} ({d})", fontsize=9)
                    ax.set_ylabel("light / new level")
                    if ax.get_legend_handles_labels()[0]:
                        ax.legend(fontsize=7, loc="lower right")
            for ax in axs[-1]:
                ax.set_xlabel("ms after the level change")
            fig.tight_layout()
            p = out / f"{run_name}_{a['section']}_profiles.png"
            fig.savefig(p, dpi=100)
            plt.close(fig)
            files.append(p)
        rp = a.get("ramps")
        if rp and rp.get("_rows"):
            rows_ = rp["_rows"]
            fig, axs = plt.subplots(len(rows_), 1, figsize=(16, 2.8 * len(rows_)), squeeze=False)
            for ax, rw in zip(axs[:, 0], rows_):
                t0 = rw["edges"][0]
                x = (rw["t"] - t0) / 1000
                ax.semilogy(x, np.maximum(rw["v"], 1e-9), ".", ms=1.5, color="tab:blue", label="light")
                ax.semilogy(x, np.maximum(rw["model"], 1e-9), "-", lw=0.6, color="k", label="staircase")
                for e in rw["edges"]:
                    ax.axvline((e - t0) / 1000, color="0.85", lw=0.3, zorder=0)
                blk = rw["block"]
                for p in rp["passes"]:
                    if p["block"] != blk:
                        continue
                    for d in p["dips"]:
                        ax.annotate(f"{d['transition']} −{100 * d['depth']:.0f}%", ((d["t_ms"] - t0) / 1000, ax.get_ylim()[0]),
                                    fontsize=6, color="tab:red", rotation=90, va="bottom")
                    for d in p["spikes"]:
                        ax.annotate(f"{d['transition']} +{100 * d['overshoot']:.0f}%", ((d["t_ms"] - t0) / 1000, ax.get_ylim()[1]),
                                    fontsize=6, color="tab:green", rotation=90, va="top")
                ax.set_title(f"{a['section']}: {blk} (gray: level boundaries; red: dips, green: spikes)", fontsize=9)
                ax.set_ylabel("light")
                ax.legend(fontsize=7, loc="lower right")
            axs[-1, 0].set_xlabel("s after the block start")
            fig.tight_layout()
            p = out / f"{run_name}_{a['section']}_ramps.png"
            fig.savefig(p, dpi=100)
            plt.close(fig)
            files.append(p)
    return files


def write_switch(run_name, sections, out, files=None, run_info=None):
    """<out>/<run>.json, <run>.md and the profile / ramp plots of the switch sections"""
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    plots = switch_plots(run_name, sections, out)
    data = dict(format="anduril-cal-switch-results", version=1, run=run_name, run_info=run_info,
                sections=[dict(a, file=str(f) if f else None) for a, f in zip(sections, files or [None] * len(sections))])
    (out / f"{run_name}.json").write_text(json.dumps(clean(data), indent=1))
    (out / f"{run_name}.md").write_text(switch_md(run_name, sections, plots))
    return [out / f"{run_name}.json", out / f"{run_name}.md"] + plots


def aux_run_md(comb):
    L = [f"# anduril-cal results: aux LEDs, all colors ({', '.join(comb['sections'])})", "",
         "Each LED was measured in its own section (rulers, exp curve, low end, current ranges). Here: the "
         "exponential PWM curve from all of them, the same-curve check across colors, the current range "
         "ratios per color (global in the chip: they must agree) and the linearity checks per color.", ""]
    L += key_values_md(comb["exp_curve"])
    L += ["## Current range ratios per color", "",
          "| ranges | nominal | combined | " + " | ".join(comb["per_led"]) + " | agreement |",
          "|---|---|---|" + "---|" * len(comb["per_led"]) + "---|"]
    for k, v in comb["ranges"].items():
        ag = v.get("agreement")
        ags = f"χ²/dof {ag['chi2_reduced']:.2f}, max \\|z\\| {ag['max_z']:.2f}" if ag else "–"
        per = " | ".join(fmt(v["per_led"].get(led), 5) for led in comb["per_led"])
        nom = f"{v['nominal']:.3g}" if v.get("nominal") else ""
        L.append(f"| {k} mA | {nom} | {fmt(v['ratio'], 5)} | {per} | {ags} |")
    L += ["", "## Linearity per color", "",
          "| LED | PWM ruler log-log slope (1 = linear) | CUR ruler: max deviation from c / 15 |", "|---|---|---|"]
    for led, v in comb["per_led"].items():
        sl = "; ".join(f"{'/'.join(map(str, g['key']))}: {g['slope']:.4f} ± {g['slope_sigma']:.4f}"
                       for g in v["ruler_linearity"])
        dev = f"{100 * v['cur_max_deviation']:.2f} %" if v["cur_max_deviation"] is not None else "–"
        L.append(f"| {led} | {sl or '–'} | {dev} |")
    L += exp_curve_md(comb["exp_curve"])
    L.append("")
    return "\n".join(L)


def write_aux_run(comb, out, name="aux_combined"):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.json").write_text(json.dumps(clean(dict(format="anduril-cal-aux-run", version=1, **comb)), indent=1))
    (out / f"{name}.md").write_text(aux_run_md(comb))
    return [out / f"{name}.json", out / f"{name}.md"]


# ---------------- aux colour balance (anducal/balance.py) ----------------

def _xy(r):
    return f"{r['x']:.4f}, {r['y']:.4f}" if r and r.get("x") is not None else "–"


def balance_md(an):
    L = ["# anduril-cal results: aux LED colour balance", "",
         "Red, green, blue alone and white (all three), 6 repetitions each, in two blocks: `balance-max` "
         "(30 mA range, CUR 15 : 4 : 5, the stock white balance and the stock per-colour current limits "
         "red 30 mA, green 8 mA, blue 10 mA) and `balance-5ma` (5 mA range, CUR 15 each: equal currents). "
         "Raw camera values (linear), dark level subtracted.", "",
         "**Caveats.** A phone camera is not colorimetric (its spectral sensitivities are not a linear "
         "combination of the CIE colour matching functions), so the chromaticities of narrowband LEDs "
         "can be off by several 0.01 in x, y, and luminance ratios by several %. White paper with optical "
         "brighteners fluoresces under blue light (blue reads too bright, white too cool): use a card "
         "without brighteners. The card's colour and stray light enter the result. Treat the "
         "recommendations as a starting point to check by eye.", ""]
    for w in an["warnings"]:
        L.append(f"- **warning:** {w}")
    for n in an["notes"]:
        L.append(f"- note: {n}")
    mt = an.get("matrix")
    if mt:
        L += ["", f"Camera RGB → XYZ: the camera's DNG forward / colour matrix for **{mt['illuminant']}** "
                  f"({mt['cct']} K; the set closest to D65), adapted from D50 to D65 (Bradford). "
                  + "'Matrix spread': the largest Δxy to the chromaticity from the inverse colour matrices "
                    f"(XYZ → camera, unadapted) of both calibration sets ({mt['illuminant']}"
                  + (f", {mt['other']}" if mt.get("other") else "") + "): an indication of the matrix error for "
                    "these narrowband lights (0 for a colorimetric camera).",
              "Y is relative: 1 = the stock white (balance-max)."]
    L += ["", "## Camera RGB (per LED and white)", "",
          "| block | light | CUR | R | G | B | white / (R+G+B) |", "|---|---|---|---|---|---|---|"]
    for blk, leds in an["blocks"].items():
        add = leds.get("_additivity_rgb")
        for led in ("r", "g", "b", "white"):
            b = leds.get(led)
            if not b:
                continue
            rgb = " | ".join(f"{v:.4g} ± {s:.2g}" for v, s in zip(b["rgb"], b["sigma"]))
            ad = (", ".join(f"{v:.3f}" for v in add["ratio"]) if add and led == "white" else "")
            L.append(f"| {blk} | {led} | {'/'.join(map(str, b['cur']))} @ {b['imax']} mA | {rgb} | {ad} |")
    col = an.get("colour")
    if col:
        L += ["", "## Chromaticity and luminance", "",
              "| block | light | x, y | ± (x, y) | Y (rel.) | matrix spread Δxy | CCT / Duv |",
              "|---|---|---|---|---|---|---|"]
        for blk, leds in col.items():
            for led in ("r", "g", "b", "white"):
                r = leds.get(led)
                if not r:
                    continue
                om = f"{r['other_matrix']['dxy']:.4f}" if r.get("other_matrix") else "–"
                cc = f"{r['cct']:.0f} K / {r['duv']:+.4f}" if "cct" in r else ""
                L.append(f"| {blk} | {led} | {_xy(r)} | {r['sigma_x']:.4f}, {r['sigma_y']:.4f} | "
                         f"{r['Y']:.4f} ± {r['sigma_Y']:.2g} | {om} | {cc} |")
        L += ["", "Additivity (white vs red + green + blue, same block):", ""]
        for blk, leds in col.items():
            a = leds.get("_additivity")
            if a:
                L.append(f"- {blk}: Y(white) / ΣY = {a['Y_white_over_sum']:.4f}; chromaticity of the sum "
                         f"{a['sum_x']:.4f}, {a['sum_y']:.4f} (Δxy to the white {a['dxy']:.4f})")
        if "balance-5ma" in col and all(k in col["balance-5ma"] for k in "rgb"):
            y5 = {k: col["balance-5ma"][k]["Y"] for k in "rgb"}
            L += ["", "Luminance at equal current (5 mA range, CUR 15 each): "
                      + ", ".join(f"{k} {v / y5['g']:.3f}" for k, v in y5.items()) + " (relative to green)."]
    rec = an.get("recommendation")
    if rec:
        st = rec.get("stock")
        L += ["", "## Recommendations (30 mA range, CUR within the stock current limits)", "",
              f"CUR limits {'/'.join(map(str, rec['limits_cur']))} (red {rec['limits_ma'][0]:g} mA, green "
              f"{rec['limits_ma'][1]:g} mA, blue {rec['limits_ma'][2]:g} mA); light ∝ CUR (checked by the CUR "
              "rulers, A5). Chromaticity error Δu'v' (CIE 1976)."]
        if st:
            L += ["", f"**Stock {'/'.join(map(str, st['cur']))}**: x, y = {st['x']:.4f}, {st['y']:.4f}; "
                      f"CCT {st['cct']:.0f} K, Duv {st['duv']:+.4f}; Δu'v' to D65 {st['duv_to_d65']:.4f}."]
        L += ["", "| target | x, y | closest CUR r/g/b | Δu'v' | Y | brightest with Δu'v' ≤ "
                  f"{list(rec['targets'].values())[0]['tolerance_duv']:g} | Δu'v' | Y | exact (fraction of the limits) |",
              "|---|---|---|---|---|---|---|---|---|"]
        for name, t in rec["targets"].items():
            c, b = t["closest"], t["brightest_ok"]
            ex = ("/".join(f"{w:.3f}" for w in t["exact"]["fraction_of_limit"]) + f" (Y {t['exact']['Y']:.3f})"
                  if t.get("exact") else "not reachable")
            L.append(f"| {name} | {t['target']['x']:.4f}, {t['target']['y']:.4f} | {'/'.join(map(str, c['cur']))} | "
                     f"{c['duv']:.4f} | {c['Y']:.3f} | {'/'.join(map(str, b['cur']))} | {b['duv']:.4f} | {b['Y']:.3f} | {ex} |")
        eq = rec.get("equal_luminance")
        if eq:
            L += ["", "**Equal luminance of the colours** (so that the hues have the same Y): factors on the "
                      "limits " + ", ".join(f"{k} {v:.3f}" for k, v in zip("rgb", eq["factor"]))
                  + f"; as CUR {'/'.join(map(str, eq['cur']))} (exact {', '.join(f'{v:.2f}' for v in eq['cur_exact'])}), "
                    f"remaining spread {100 * eq['spread']:.0f} %; or PWM at the limits "
                  + "/".join(f"{v:.0f}" for v in eq["pwm_at_limits"]) + "."]
        L += ["", "The exact weights can be reached with PWM at the CUR limits (fine balance); integer CUR alone "
                  "gives the steps above."]
    L.append("")
    return "\n".join(L)


def write_balance(an, out, name="aux_balance", file=None):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.json").write_text(json.dumps(clean(dict(format="anduril-cal-aux-balance", version=1,
                                                            file=str(file) if file else None, **an)), indent=1))
    (out / f"{name}.md").write_text(balance_md(an))
    return [out / f"{name}.json", out / f"{name}.md"]


# ---------------- aux white (white run: white-current, white-table, white-drift-<K>) ----------------

def _wf(v, fmt="{:.3f}", none="–"):
    return none if v is None or (isinstance(v, float) and not np.isfinite(v)) else fmt.format(v)


def _wpct(v):
    return _wf(None if v is None else 100 * v, "{:+.1f} %")


def white_md(an):
    sec = an["section"]
    L = [f"# anduril-cal results: aux white, section `{sec}`", ""]
    L.append("Raw camera values (linear), dark level subtracted. Chromaticities from the camera's colour "
             "matrices: for narrowband LEDs a phone camera's absolute x, y can be off by several 0.01; "
             "shifts (with current, level, warm-up) are much more reliable than absolute values. "
             "'LED light' columns come from decomposing each mix into the three LEDs alone (camera RGB, "
             "no colour matrix).")
    L.append("")
    for w in an["warnings"]:
        L.append(f"- **warning:** {w}")
    for n in an["notes"]:
        L.append(f"- note: {n}")
    if "current" in an:
        c = an["current"]
        for led, d in c["leds"].items():
            L += ["", f"## {led}: light and colour vs current", "",
                  f"Reference: {led} at {_wf(d['ref_ma'], '{:g}')} mA (the fork's full current), every candidate "
                  f"between two references. Light: relative to the reference, in the LED's camera channel "
                  f"{d['channel']} (Y through the colour matrix in brackets); per mA: light / (current / "
                  f"reference current).", "",
                  "| range | CUR | mA | light | ± | per mA | x, y | Δu'v' to ref |", "|---|---|---|---|---|---|---|---|"]
            for r in d["rows"]:
                L.append(f"| {r['imax']} mA | {r['cur']} | {_wf(r['ma'], '{:.2f}')} | {_wf(r['light'], '{:.4f}')} "
                         f"({_wf(r['light_Y'], '{:.4f}')}) | {_wf(r['light_sigma'], '{:.4f}')} | "
                         f"{_wf(r['per_ma'])} | {_wf(r.get('x'), '{:.4f}')}, {_wf(r.get('y'), '{:.4f}')} | "
                         f"{_wf(r.get('duv_to_ref'), '{:.4f}')} |")
        if c["ranges"]:
            L += ["", "## Range factors at the fork's colour balance (PWM 255)", "",
                  "Light of each range relative to the 30 mA range, measured and the fork's "
                  "AW2016_RANGE_UNITS_* (units of the range / AW2016_UNITS_MAX).", "",
                  "| LED | range | measured | (Y) | fork | deviation | Δu'v' to 30 mA |",
                  "|---|---|---|---|---|---|---|"]
            for led, rows in c["ranges"].items():
                for r in rows:
                    L.append(f"| {led} | {r['range_ma']} mA | {_wf(r['measured'], '{:.4f}')} | "
                             f"{_wf(r['measured_Y'], '{:.4f}')} | {_wf(r['fork'], '{:.4f}')} | "
                             f"{_wpct(r['deviation'])} | {_wf(r.get('duv_to_30ma'), '{:.4f}')} |")
    if "table" in an:
        tb = an["table"]
        L += ["", "## White table at full aux brightness", "",
              "Measured: the row as the light shows it. Predicted: the three LEDs alone at full, scaled by "
              "the row's PWM (light ∝ PWM). LED light: the decomposition (expected: PWM / 255).", "",
              "| target | CCT measured | Duv | CCT predicted | Duv | Δu'v' meas./pred. | light | "
              "LED light r / g / b (expected) |", "|---|---|---|---|---|---|---|---|"]
        for d in tb["full"]:
            m, p = d.get("measured") or {}, d.get("predicted") or {}
            led = d.get("led_light")
            exp = d.get("led_light_expected")
            L.append(f"| {d['cct_target']} K | {_wf(m.get('cct'), '{:.0f} K')} | {_wf(m.get('duv'), '{:+.4f}')} | "
                     f"{_wf(p.get('cct'), '{:.0f} K')} | {_wf(p.get('duv'), '{:+.4f}')} | "
                     f"{_wf(d.get('duv_measured_vs_predicted'), '{:.4f}')} | {_wf(d.get('light_rel'))} | "
                     + (" / ".join(_wf(v) for v in led) + " (" + " / ".join(_wf(v) for v in exp) + ")" if led else "–")
                     + " |")
        if tb["levels"]:
            L += ["", "## Down the aux ramp", "",
                  "Each row at the top level of every current range and the level above, against the same "
                  "row at full brightness. LED ratio error: each LED's light (decomposition) relative to "
                  "full, divided by what the fork's units say (0 = the range factors are right for it).", "",
                  "| target | level | range | light | expected | Δu'v' to full | CCT shift | "
                  "LED ratio error r / g / b |", "|---|---|---|---|---|---|---|---|"]
            for d in tb["levels"]:
                e = d.get("led_ratio_error")
                L.append(f"| {d['cct_target']} K | {d['level']} | {d.get('range_ma')} mA | {_wf(d['light_rel'], '{:.4f}')} | "
                         f"{_wf(d.get('light_rel_expected'), '{:.4f}')} | {_wf(d.get('duv_to_full'), '{:.4f}')} | "
                         f"{_wf(d.get('cct_shift'), '{:+.0f} K')} | "
                         + (" / ".join(_wpct(v) for v in e) if e else "–") + " |")
        if tb.get("range_switches"):
            L += ["", "Range switches (top level of a range → the next level): the light step (expected from "
                      "the units) and the colour jump.", "",
                  "| target | level | range | light step | expected | Δu'v' |", "|---|---|---|---|---|---|"]
            for j in tb["range_switches"]:
                L.append(f"| {j['cct_target']} K | {j['level']} → {j['level'] + 1} | {j['from_ma']} → {j['to_ma']} mA | "
                         f"{_wf(j['light_step'], '{:.4f}')} | {_wf(j.get('light_step_expected'), '{:.4f}')} | "
                         f"{_wf(j.get('duv'), '{:.4f}')} |")
    if "drift" in an:
        for blk, d in an["drift"].items():
            L += ["", f"## Warm-up: {d['cct_target']} K row (`{blk}`)", "",
                  "Full aux brightness after a low level; light relative to the first second at full "
                  f"(Y, or camera channel {d['channel']} without a matrix); LED light from the decomposition "
                  "with the first probes as the basis, relative to the start of the full phase (1 = at the start).", "",
                  "| time | light | CCT | Δu'v' to start | LED light |", "|---|---|---|---|---|"]
            for m in d["marks"]:
                led = m.get("led")
                L.append(f"| {m['t']:.0f} s | {_wf(m['light'], '{:.4f}')} | {_wf(m.get('cct'), '{:.0f} K')} | "
                         f"{_wf(m.get('duv_to_start'), '{:.4f}')} | "
                         + (", ".join(f"{k} {_wf(v, '{:.4f}')}" for k, v in led.items()) if led else "–") + " |")
            if d["probes"]:
                L += ["", "LEDs alone (probes, every ~15 s, each in its own camera channel), relative to their first probe: "
                      + "; ".join(f"{k} {_wf(v[-1]['light'], '{:.4f}')} after {v[-1]['t']:.0f} s"
                                  for k, v in d["probes"].items() if v)]
            lo = d.get("low") or {}
            if "after_first_over_before_last" in lo:
                L += ["", f"Low level right after the full phase / before it: "
                          f"{_wf(lo['after_first_over_before_last'], '{:.4f}')}; after cooling 20 s: "
                          f"{_wf(lo['after_last_over_before_last'], '{:.4f}')}."]
    return "\n".join(L) + "\n"


def write_white(an, out, name=None, file=None):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    name = name or an["section"]
    (out / f"{name}.json").write_text(json.dumps(clean(dict(format="anduril-cal-aux-white", version=1,
                                                            file=str(file) if file else None, **an)), indent=1))
    (out / f"{name}.md").write_text(white_md(an))
    return [out / f"{name}.json", out / f"{name}.md"]
