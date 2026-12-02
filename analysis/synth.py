#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=1.26"]
# ///
"""
Synthetic anduril-cal recordings with known parameters (for testing the analysis).

Model:
  light    piecewise constant per step (from the sequence timeline and the true parameters below),
           slow multiplicative LED drift over the run
  clock    MCU ticks at `tick_hz` with a linear rate drift; the sequence starts `lead_s` seconds after
           the recording (the recording starts before the preview), dark before and after
  camera   frames at ~`fps` with time stamp jitter and dropped frames; each frame integrates the light
           over its exposure window; aux LEDs mix into the camera channels (aux_mix); per work pixel:
           fixed gain (uneven spot), stray light, exposure and channel gain, photon shot noise and
           read noise (electrons per count from the scenario's ISO), the phone's tone curve (default
           "toe": fitted to the real first session, a log-like curve with a crushed black end; or the
           older "srgb" model) with a different exponent per channel, rounding to 8 bit, clipping;
           frame value = mean over the pixels plus frame-wide noise, `sat` = fraction of pixels with
           any channel >= 250. See CAMERA and SCENARIOS (conservative choices are marked).
  app      like app v7: fixed exposure while waiting, auto exposure on the preview (mean ~200/255,
           < 0.1 % saturated; logged in aeLog and settingChanges), then locked; 8x pass: exposure
           time x 8 up to one frame, the rest by ISO; in the 1x pass of a sequence with a probe
           section, 8x exposure for the probe-dim steps and back (aeLog phase "probe"), then
           exposureLockedT; pass metadata and sequenceInfo

Usage:
  synth.py SEQUENCE.json OUT.json [--exposure 1x|8x] [--scenario card|diffuser|wall|diffuser-main] [--seed N]
"""

import argparse
import json
import pathlib

import numpy as np

DARK, MAIN, AUX = 1, 2, 3


# ---------------- true parameters ----------------

def exp_curve_aw2016(p):
    """datasheet-like aw2016 exponential PWM: 2^(12 (p/255 - 1)), on a 12-bit grid with a floor of
    one LSB, p = 0 is off (steep: f(24) = 5e-4)"""
    p = np.asarray(p, dtype=float)
    f = np.round(4096 * 2.0 ** (12 * (p / 255 - 1))) / 4096
    return np.where(p > 0, np.maximum(f, 1 / 4096), 0.0)


def exp_curve_measured(p):
    """the curve measured in the real first session (results/aux.md, data/aux-*): piecewise linear,
    p / 510 up to p = 128, (p - 64) / 254 up to 192, (p - 128) / 127 up to 255 (within ~0.5 %; f(2) =
    0.0039, f(24) = 0.047, f(150) = 0.34)"""
    p = np.asarray(p, dtype=float)
    return np.where(p <= 128, p / 510, np.where(p <= 192, (p - 64) / 254, (p - 128) / 127))


def exp_curve_true(p, truth=None):
    """the synthetic chip's exponential PWM curve: TRUTH['exp_model'] 'measured' or 'aw2016'"""
    model = (truth or TRUTH).get("exp_model", "measured")
    return exp_curve_measured(p) if model == "measured" else exp_curve_aw2016(p)


TRUTH = dict(
    # aux: exponential PWM curve, "measured" (the real chip, first session) or "aw2016" (datasheet-like
    # 2^(12 (p/255 - 1)), much steeper: the unit tests use it for the extrapolation models)
    exp_model="measured",
    # aux: IMAX range currents (mA): ratios 2.03 / 1.48 / 2.01 (5 -> 30: 6.039)
    imax_ma={5: 5.0, 10: 10.15, 15: 15.0222, 30: 30.1946},
    # main: light in units of path 2 at 1.024 V per DAC count
    vref_ratio=2.441,      # true 2.5 V / 1.024 V reference ratio
    r23=123.0,             # path 3 per DAC count / path 2 per DAC count (same vref)
    d0_path3=0.4,          # path 3 offset (DAC counts)
    r12=120.0,             # path 2 per DAC count / path 1 per DAC count (same vref); second session:
                           # about 107 (DAC 4) .. 136 (DAC 7)
    led_drift=-0.01,       # relative LED output change over the run
)


def range_ratios_true(t=TRUTH):
    i = t["imax_ma"]
    return {"5-10": i[10] / i[5], "10-15": i[15] / i[10], "15-30": i[30] / i[15], "5-30": i[30] / i[5]}


def main_true(t=TRUTH):
    """expected analysis results (R defined with the nominal 2.5 / 1.024 V)"""
    nom = 2.5 / 1.024
    return dict(vref_ratio=t["vref_ratio"],
                path23_gain=t["r23"] * nom / t["vref_ratio"], path23_offset=t["d0_path3"],
                path12_gain=t["r12"] * nom / t["vref_ratio"], path12_offset=0.0,
                r23=lambda d: t["r23"] * (d - t["d0_path3"]) / d * nom / t["vref_ratio"],
                r12=lambda d: t["r12"] * nom / t["vref_ratio"])


def step_light(st, t=TRUTH):
    """(r, g, b) light of a step: aux in units of green at 5 mA CUR 15 linear PWM 255,
    main in units of path 2, 1.024 V, per DAC count"""
    if st["kind"] == AUX:
        scale = t["imax_ma"][st["imax"]] / 5.0
        def ch(c, p):
            duty = p / 255 if st["linear"] else float(exp_curve_true(p, t))
            return scale * c / 15 * duty
        return np.array([ch(c, p) for c, p in zip(st["cur"], st["pwm"])])
    if st["kind"] == MAIN:
        vr = t["vref_ratio"] if st["vref"] == 1 else 1.0
        d = st["dac"]
        if st["path"] == 1:
            L = d * vr / t["r12"]
        elif st["path"] == 2:
            L = d * vr
        else:
            L = t["r23"] * max(d - t["d0_path3"], 0.0) * vr
        return np.array([0.9, 1.0, 0.8]) * L   # white LED seen by the R, G, B channels
    return np.zeros(3)


# ---------------- camera ----------------

def srgb(x):
    x = np.clip(x, 0, None)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def srgb_inv(y):
    y = np.asarray(y, dtype=float)
    return np.where(y <= 0.04045, y / 12.92, ((y + 0.055) / 1.055) ** 2.4)


# Phone camera seen through the app (Chrome, fixed exposure). All "linear" values are camera linear
# units: 1.0 = white clipping of the sRGB output. Conservative choices are marked (c).
CAMERA = dict(
    fps=30.0, jitter_ms=1.5, drop_prob=0.01,
    max_exposure_ms=33.0,        # one frame at 30 fps; the 8x pass gets the rest from ISO
    min_exposure_ms=4.0,         # aux PWM is 250 Hz: exposure times are multiples of 4 ms
    # sensor and noise
    e_full=3000.0,               # photo-electrons per sensor pixel at linear 1.0 and base ISO (small phone pixel)
    read_e=3.0,                  # read noise, electrons per sensor pixel
    binning=20,                  # sensor pixels averaged into one 128 x 128 work pixel of the app
    n_pix=256,                   # (c) simulated work pixels per frame (the app averages 16384):
                                 #     per-frame noise of the region mean is 8x higher than in the app
    pix_gain_spread=0.2,         # uneven spot / vignetting over the region: +-20 % (uniform)
    frame_noise_rel=0.002,       # (c) light / ISP fluctuation common to the whole frame, 0.2 % rms
    frame_noise_abs=0.03,        # (c) black level jitter of the region mean, counts rms
    # tone curve. "toe" (default): fitted to the real first session (main-1x / main-8x ramp levels,
    # G channel, data/): y = c/n ln(1 + ((x - x0)/xa)^n) counts, x camera linear (1.0 ~ 255), i.e.
    # log-like at the top (~52 counts per doubling of light) and a steep toe at the bottom; light below
    # x0 (0.4 % of the clipping level, ~1/130 of the preview) is crushed to 0. Much darker at the dim end
    # than sRGB: e.g. 1/50 of the preview gives ~1.7 counts instead of ~26.
    # "srgb": the earlier model, sRGB with a small black offset (black_offset).
    tone_model="toe",
    toe=dict(x0=0.0039, xa=0.0454, n=1.82, c=82.5),
    black_offset=3e-4,           # "srgb" only: linear values below this clip to 0
    long_gain_eff=4.0,           # (real session) the 8x pass gave only ~4x the signal of the 1x pass at
                                 # the same light (fit of the toe model to both passes), although its
                                 # settings were 7-8x (higher ISO: more black crushed); the noise model
                                 # uses the nominal settings
    ambient=2e-4,                # dark room: stray light, relative to the preview light
    tone=(1.12, 1.04, 1.0),      # tone curve per channel: curve ** tone (channels differ)
    channel_gain=(0.85, 1.0, 0.9),
    # aux LEDs (columns r, g, b) seen by the camera channels (rows R, G, B)
    aux_mix=((1.0, 0.03, 0.0), (0.06, 1.0, 0.02), (0.02, 0.25, 1.0)),
    led_vs_green=(0.4, 1.0, 0.7),  # (c) camera signal per mA of the red / green / blue LED in its own
                                   #     channel, relative to green (red: real first session ~0.45 at
                                   #     30 mA CUR 15, ~0.25 for the dim ruler at CUR 1; was 0.7)
    # the app
    ae_target=200.0,             # auto exposure on the preview: channel mean ~200/255 ...
    ae_sat_max=0.001,            # ... with < 0.1 % saturated pixels
    long_factor=8.0,             # 8x pass
    ae_s=3.0,                    # auto exposure during the preview, then locked
    ae_steps=(3.0, 2.0, 1.4, 1.1),   # exposure multipliers before the lock (waiting, then AE steps)
)

# Light levels: the app's auto exposure normalizes the signal (preview at ~200/255), so the geometry
# mainly decides which exposure time and ISO that takes, i.e. how many photo-electrons stand behind
# one count (shot noise), and whether the 8x pass is possible.
SCENARIOS = {
    "card": dict(
        description="aux LED shining on a white card from ~3 cm, phone ~15 cm away: about 100 cd/m2; "
                    "the 1x pass needs ISO ~400 at 8 ms",
        iso_gain=4.0, exposure_ms=8.0),
    "diffuser": dict(
        description="paper diffuser directly on the light head, filmed from the front: tens of times "
                    "more luminance; the 1x pass runs at base ISO and the shortest exposure (4 ms)",
        iso_gain=1.0, exposure_ms=4.0),
    "wall": dict(
        description="main LED (ramp level 51 preview) on a white card / wall ~0.5-1 m away: "
                    "base ISO at 16 ms (real first session: 17.6 ms, 8x pass 33 ms at 3.7x ISO)",
        iso_gain=1.0, exposure_ms=16.0),
    "diffuser-main": dict(
        description="main LED through a paper diffuser on the light head (mainlow: preview at ramp "
                    "level 12): ~50-100x the luminance of the wall at the same level, so level 12 "
                    "needs about the exposure of level 51 on the wall: base ISO at 12 ms",
        iso_gain=1.0, exposure_ms=12.0),
}
DEFAULT_SCENARIO = {"aux": "card", "main": "wall", "mainlow": "diffuser-main"}

PASS_NAMES = {"short": "1x", "long": "8x", "1x": "1x", "8x": "8x"}


def camera_light(seq, truth, cam):
    """per step: light seen by the camera channels R, G, B (before exposure)"""
    L = np.array([step_light(s, truth) for s in seq["steps"]])
    if seq["name"] == "aux":
        L = L * np.array(cam["led_vs_green"])[None, :]
        L = L @ np.array(cam["aux_mix"]).T
    return L * np.array(cam["channel_gain"])[None, :]


def tone_curve(x, cam):
    """camera linear -> 0..255 per channel (last axis: R, G, B)"""
    if cam.get("tone_model", "srgb") == "srgb":
        bo = cam["black_offset"]
        xx = np.clip((x - bo) / (1 - bo), 0, 1)
        return 255 * np.power(srgb(xx), np.array(cam["tone"]))
    t = cam["toe"]
    xe = np.clip(np.asarray(x, dtype=float) - t["x0"], 0, None)
    y = np.minimum(t["c"] / t["n"] * np.log1p((xe / t["xa"]) ** t["n"]), 255.0)
    return 255 * np.power(y / 255, np.array(cam["tone"]))


def tone_inverse(y, cam, ch):
    """camera linear value that gives y counts in channel ch"""
    grid = np.geomspace(1e-6, 1.5, 4000)
    v = np.zeros((len(grid), 3))
    v[:, ch] = grid
    out = tone_curve(v, cam)[:, ch]
    return float(np.interp(y, out, grid))


def auto_exposure(seq, L, pix_gain, cam):
    """gain (camera linear per light unit) the app's auto exposure settles on: preview mean at the
    target in the AE channel (aux: G, main: the brightest), lowered until < 0.1 % pixels saturate"""
    prev = [i for i, s in enumerate(seq["steps"]) if s["block"] == "preview"]
    Lp = L[prev[0]]
    ch = 1 if seq["name"] == "aux" else int(np.argmax(Lp))
    amb = cam["ambient"] * Lp[ch]
    gain = tone_inverse(cam["ae_target"], cam, ch) / Lp[ch]
    for _ in range(60):
        x = (Lp[None, :] + amb) * pix_gain[:, None] * gain
        if (tone_curve(x, cam) >= 250).any(axis=1).mean() <= cam["ae_sat_max"]:
            break
        gain *= 0.97
    return gain, amb, ch


def make_recording(seq, exposure="1x", scenario=None, tick_hz=62.8, rate_drift=0.003,
                   lead_s=3.7, tail_s=2.0, t_origin_ms=123456.789, truth=TRUTH, camera=None,
                   seed=0, label=None):
    """one pass of the app. exposure: "1x" / "8x" (or "short" / "long")"""
    rng = np.random.default_rng(seed)
    kind = PASS_NAMES[exposure]
    scenario = scenario or DEFAULT_SCENARIO[seq["name"]]
    cam = dict(CAMERA, **(camera or {}))
    sc = SCENARIOS[scenario]
    factor = cam["long_factor"] if kind == "8x" else 1.0
    factor_eff = cam["long_gain_eff"] if kind == "8x" else 1.0     # signal, see CAMERA

    # exposure time and ISO of this pass (8x: exposure time first, up to one frame, then ISO)
    exp_ms = min(sc["exposure_ms"] * factor, cam["max_exposure_ms"])
    iso_gain = sc["iso_gain"] * sc["exposure_ms"] * factor / exp_ms

    # clock: tick k starts at time T[k] (s, relative to tick 0), rate drifts linearly.
    # Before tick 0 the firmware waits start_wait_ticks in the dark; the recording starts lead_s
    # before tick 0 (possibly during that wait; the light is dark all that time).
    total = seq["total_ticks"]
    k = np.arange(total + 1)
    rate = tick_hz * (1 + rate_drift * k / total)
    T = np.concatenate([[0.0], np.cumsum(1.0 / rate[:-1])])

    # light per step and camera channel, with slow LED drift; dark before and after the sequence
    steps = seq["steps"]
    L = camera_light(seq, truth, cam)
    t_start = np.array([T[s["start_tick"]] for s in steps])
    t_end = np.array([T[s["start_tick"] + s["ticks"]] for s in steps])
    drift = 1 + truth["led_drift"] * (0.5 * (t_start + t_end)) / T[-1]
    pix_gain = 1 + cam["pix_gain_spread"] * (rng.random(cam["n_pix"]) * 2 - 1)
    gain1, amb, ae_ch = auto_exposure(seq, L, pix_gain, cam)
    gain = gain1 * factor_eff
    L = L * drift[:, None]

    # cumulative light integral at step boundaries (piecewise linear in time)
    bt = np.concatenate([[-1e6], t_start, [t_end[-1], 1e6]])
    lv = np.vstack([np.zeros((1, 3)), L, np.zeros((1, 3))])     # level between bt[i] and bt[i + 1]
    cum = np.vstack([np.zeros((1, 3)), np.cumsum(lv * np.diff(bt)[:, None], axis=0)])

    def integral(tq):
        return np.stack([np.interp(tq, bt, cum[:, c]) for c in range(3)], axis=1)

    # frames
    dur = lead_s + T[-1] + tail_s
    n = int(dur * cam["fps"])
    tf = -lead_s + np.arange(n) / cam["fps"] + rng.normal(0, cam["jitter_ms"] / 1000, n)
    keep = rng.random(n) > cam["drop_prob"]
    keep[n // 3:n // 3 + 4] = False      # one burst of dropped frames
    tf = np.sort(tf[keep])
    te = exp_ms / 1000
    light = (integral(tf) - integral(tf - te)) / te      # mean light over the exposure window
    light = light * (1 + rng.normal(0, cam["frame_noise_rel"], (len(tf), 1)))

    # the app: fixed exposure while waiting, its own auto exposure from the preview start, then locked
    t_lock = cam["ae_s"]
    ae = cam["ae_steps"]
    n_ae = len(ae) - 1
    step_t = [0.0] + [t_lock * (j + 1) / (n_ae + 1) for j in range(n_ae)]
    mult = np.ones(len(tf))
    for t_from, m in zip([-1e9] + step_t[1:], ae):
        mult[(tf >= t_from) & (tf < t_lock)] = m
    i_lock = np.searchsorted(tf, t_lock)
    t_lock_ms = float(t_origin_ms + tf[min(i_lock + 3, len(tf) - 1)] * 1000)  # last AE measurement
    ae_log = [dict(t=round(float(t_origin_ms + (tt + 0.2) * 1000), 3), phase="ae",
                   exposureTime=round(sc["exposure_ms"] * 10 * m), iso=None, mean=None, sat=None,
                   channel="rgb"[ae_ch]) for tt, m in zip(step_t, ae[1:])]
    ae_log.append(dict(t=round(t_lock_ms, 3), phase="long" if kind == "8x" else "final",
                       exposureTime=exp_ms * 10, iso=round(100 * iso_gain), mean=None, sat=None,
                       channel="rgb"[ae_ch]))
    changes = [dict(t=round(float(t_origin_ms + tt * 1000), 3), settings={"exposureTime": m})
               for tt, m in zip(step_t + [t_lock], list(ae[1:]) + [1.0])]
    preview_start = float(t_origin_ms + tf[np.searchsorted(tf, 0.0)] * 1000)

    # probe section (newer sequences): in the 1x pass the app switches to 8x exposure for the
    # probe-dim steps and back (timed from its own estimate of the sequence: a few hundred ms off),
    # then locks again (exposureLockedT). The 8x pass keeps its exposure.
    probe_dim = [i for i, s in enumerate(steps) if s.get("tag") == "probe-dim"]
    exposure_locked = None
    if probe_dim:
        exposure_locked = t_lock_ms
        if kind == "1x":
            t_on = t_start[probe_dim[0]] + rng.uniform(-0.3, 0.5)
            t_off = t_end[probe_dim[-1]] + rng.uniform(-0.3, 0.5)
            mult[(tf >= t_on) & (tf < t_off)] = cam["long_gain_eff"]
            for tt, m, step in ((t_on, cam["long_factor"], "8x"), (t_off, 1.0, "1x")):
                # like app v8: t = first settled frame after the switch, requestT = the request
                ae_log.append(dict(t=round(float(t_origin_ms + (tt + 0.3) * 1000), 3), phase="probe", step=step,
                                   requestT=round(float(t_origin_ms + tt * 1000), 3),
                                   exposureTime=round(exp_ms * 10 * m), iso=round(100 * iso_gain), mean=None,
                                   sat=None, channel="rgb"[ae_ch]))
                changes.append(dict(t=round(float(t_origin_ms + tt * 1000), 3), settings={"exposureTime": m}))
            exposure_locked = round(float(t_origin_ms + (t_off + 0.3) * 1000), 3)

    # per work pixel: shot and read noise in camera linear units (electrons behind linear 1.0)
    e_lin = cam["e_full"] * cam["binning"] / iso_gain
    read_lin = cam["read_e"] * np.sqrt(cam["binning"]) / e_lin
    out = np.zeros((len(tf), 3))
    sat = np.zeros(len(tf))
    for j0 in range(0, len(tf), 512):
        g = (gain * mult[j0:j0 + 512])[:, None, None]
        x = (light[j0:j0 + 512, None, :] + amb) * pix_gain[None, :, None] * g
        x = x + rng.normal(0, 1, x.shape) * np.sqrt(np.maximum(x, 0) / e_lin + read_lin ** 2)
        y = np.clip(np.round(tone_curve(x, cam)), 0, 255)
        out[j0:j0 + 512] = y.mean(axis=1)
        sat[j0:j0 + 512] = (y >= 250).any(axis=2).mean(axis=1)
    out = np.clip(out + rng.normal(0, cam["frame_noise_abs"], out.shape), 0, 255)

    t_ms = t_origin_ms + tf * 1000
    return {
        "format": "anduril-cal-recording", "version": 1,
        "label": label or f"synth-{seq['name']}-{scenario}",
        "startedAt": "2026-01-01T00:00:00.000Z", "userAgent": "synth.py",
        "sequence": seq["name"], "pass": kind, "channel": "rgb"[ae_ch], "exposureFactor": factor,
        "sequenceInfo": {"name": seq["name"], "source": "synth", "total_ticks": seq["total_ticks"],
                         "tick_hz_nominal": seq.get("tick_hz_nominal", 64)},
        **({"exposureLockedT": exposure_locked} if exposure_locked is not None else {}),
        "previewStartT": round(preview_start, 3), "aeLog": ae_log, "aeConverged": True,
        "lockedSettings": {"exposureMode": "manual", "exposureTime": exp_ms * 10, "iso": round(100 * iso_gain)},
        "stopReason": "complete", "notes": [],
        "video": {"width": 1920, "height": 1080}, "roi": {"x": 660, "y": 240, "w": 600, "h": 600},
        "workSize": 128, "timeUnit": "ms", "capabilities": {},
        "settingsStart": {"exposureMode": "continuous"},
        "settingsEnd": {"exposureMode": "manual", "exposureTime": exp_ms * 10, "iso": round(100 * iso_gain)},
        "settingChanges": changes,
        "samples": {"t": np.round(t_ms, 3).tolist(), "frame": list(range(len(tf))),
                    "r": np.round(out[:, 0], 3).tolist(), "g": np.round(out[:, 1], 3).tolist(),
                    "b": np.round(out[:, 2], 3).tolist(), "sat": np.round(sat, 4).tolist()},
        "synth": {"tick_hz": tick_hz, "rate_drift": rate_drift, "lead_s": lead_s, "scenario": scenario,
                  "t0_ms": t_origin_ms + 0.0, "exposure_ms": exp_ms, "iso_gain": iso_gain,
                  "gain": gain, "seed": seed, "t_lock_ms": t_lock_ms},
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sequence")
    ap.add_argument("out")
    ap.add_argument("--exposure", choices=["1x", "8x", "short", "long"], default="1x")
    ap.add_argument("--scenario", choices=sorted(SCENARIOS), help="light / camera geometry "
                    "(default: card for aux, wall for main)")
    ap.add_argument("--tick-hz", type=float, default=62.8)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    seq = json.loads(pathlib.Path(a.sequence).read_text())
    rec = make_recording(seq, exposure=a.exposure, scenario=a.scenario, tick_hz=a.tick_hz, seed=a.seed)
    pathlib.Path(a.out).write_text(json.dumps(rec))
    print(f"{a.out}: {len(rec['samples']['t'])} frames")


if __name__ == "__main__":
    main()
