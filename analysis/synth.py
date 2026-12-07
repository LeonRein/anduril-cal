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

Native app (docs/RUNS.md): make_section_recording / make_run_folder play a run file's sections
(raw: linear 12-bit sensor, exposure plan per exposure group; hs: 240 fps sRGB video) with the
regulator dips of DIP_TRUTH.

Usage:
  synth.py SEQUENCE.json OUT.json [--exposure 1x|8x] [--scenario card|diffuser|wall|diffuser-main] [--seed N]
  synth.py RUN.json OUT_FOLDER [--seed N]        (runs/*.json: a run result folder)
"""

import argparse
import json
import pathlib

import numpy as np

DARK, MAIN, AUX, LEVEL = 1, 2, 3, 4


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
    if st["kind"] in (MAIN, LEVEL):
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
    if seq["name"] == "aux" or str(seq["name"]).startswith("aux-"):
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


# ---------------- native app: run files, one recording per section (docs/RUNS.md) ----------------

# The regulator dip of the main LED (switch run): when a ramp level change goes up to a higher power
# path, the output drops to `remaining` x the new level and recovers exponentially (tau_ms); never
# when going down or within a path / at a Vref switch. Per switching method (the method of the step
# being entered; LEVEL steps only); None: no dip. "kick" (DAC x 2 for 8 ms when the path goes up)
# avoids the dip and overshoots instead.
DIP_TRUTH = dict(remaining={"anduril": 0.3, "dac0": 0.3, "safe": 0.6, "kick": None}, tau_ms=40.0,
                 kick_overshoot=0.3, kick_ms=8.0)

NATIVE_CAMERA = dict(
    # raw: 12-bit sensor, the app averages the ROI, subtracts its black level estimate and divides by
    # exposure (ms) x ISO / 100
    white=4095.0, black=64.0,
    black_error_dn=0.5,          # (c) the app's black level estimate is off by this (DN)
    black_jitter_dn=0.2,         # (c) per-frame black level noise of the ROI mean (DN)
    frame_noise_rel=0.002,       # (c) light / readout fluctuation common to the frame, 0.2 % rms
    e_per_dn=1.5,                # electrons per DN at ISO 100
    roi_pixels=300_000,          # sensor pixels in the ROI (shot noise of the mean)
    pix_gain_spread=0.2,         # uneven spot: +-20 % over the ROI
    n_pix=128,                   # pixel gain quantiles simulated (clipping, saturated fraction)
    sat_level=0.98,              # a pixel counts as saturated above this fraction of white
    ae_target=0.4,               # raw AE: the setup window's brightest channel at 40 % of white
    headroom=0.5,                # exposure plan: a group's brightest expected step at 0.5 x the setup window
    iso_range=(100.0, 3200.0), min_exposure_ms=0.2,
    iso_gain_error=0.004,        # (c) the real sensor gain at each ISO differs from ISO / 100 by this (rms,
                                 #     one random value per ISO setting): gain steps are not exactly linear
    drop_prob=0.01, jitter_ms=0.02,
    # hs: 240 fps video, AE locked during the setup window, sRGB-like tone curve, 8-bit
    hs_ae_target=200.0, hs_noise=0.4, hs_exposure_ms=4.0, hs_lock_s=3.0, hs_drop_prob=0.002,
    sub_samples=8,               # light integration points per exposure
)
NATIVE_SCENARIO = {"aux": "card", "aux-r": "card", "aux-g": "card", "aux-b": "card", "aux-balance": "card",
                   "white-current": "card", "white-table": "card", "white-drift-1800": "card",
                   "white-drift-6500": "card", "main": "wall", "mainlow": "diffuser-main", "switch-bright": "wall",
                   "switch-dim": "diffuser-main", "selftest-raw": "wall", "selftest-hs": "wall"}


# Colour balance (section aux-balance): the aux LEDs as CIE XYZ (chromaticity x, y and luminance per mA,
# relative), seen by a camera with XYZ -> camera RGB = BALANCE_TRUTH["camera_from_xyz"] (a positive
# matrix: every light gives positive camera values). The camera's cameraFacts (DNG-style forward /
# colour matrices for standard A and D65) are derived from that matrix, so a colorimetric camera:
# the analysis must recover x, y and Y. white_droop: the white step gives (1 - droop) x the sum of the
# three LEDs (additivity check).
BALANCE_TRUTH = dict(
    xy={"r": (0.690, 0.305), "g": (0.170, 0.720), "b": (0.135, 0.065)},
    Y_per_mA={"r": 0.22, "g": 1.0, "b": 0.10},
    camera_from_xyz=((0.55, 0.30, 0.00), (0.05, 0.85, 0.05), (0.00, 0.05, 0.90)),
    white_droop=0.0,
    # warm-up (white run, balance model only): per LED (light lost at a steady 30 mA, time constant s);
    # the loss follows the LED's mean current (mA x PWM / 255) as a first-order lag. None: no warm-up.
    thermal=None,
)
_BRADFORD = np.array([[0.8951, 0.2664, -0.1614], [-0.7502, 1.7135, 0.0367], [0.0389, -0.0685, 1.0296]])
_WHITES = {17: (0.44757, 0.40745), 21: (0.31271, 0.32902)}
_D50 = (0.34567, 0.35850)


def _xyz(x, y, Y=1.0):
    return np.array([x * Y / y, Y, (1 - x - y) * Y / y])


def balance_camera_facts(bt=BALANCE_TRUTH):
    """cameraFacts like the app writes them (Camera2 / DNG): colour matrix XYZ -> camera normalized to a
    maximum of 1 for the illuminant's white, forward matrix white-balanced camera -> XYZ(D50)"""
    A = np.array(bt["camera_from_xyz"], dtype=float)
    facts = {}
    for i, code in ((1, 17), (2, 21)):
        w = _xyz(*_WHITES[code])
        n = A @ w
        cm = A / n.max()
        ws, wd = _BRADFORD @ w, _BRADFORD @ _xyz(*_D50)
        brad = np.linalg.inv(_BRADFORD) @ np.diag(wd / ws) @ _BRADFORD
        fm = brad @ np.linalg.inv(A) @ np.diag(n)
        facts[f"SENSOR_COLOR_TRANSFORM{i}"] = np.round(cm, 6).ravel().tolist()
        facts[f"SENSOR_FORWARD_MATRIX{i}"] = np.round(fm, 6).ravel().tolist()
        facts[f"SENSOR_CALIBRATION_TRANSFORM{i}"] = np.eye(3).ravel().tolist()
        facts[f"SENSOR_REFERENCE_ILLUMINANT{i}"] = code
    return facts


def balance_light(st, truth=TRUTH, bt=BALANCE_TRUTH, thermal=(1.0, 1.0, 1.0)):
    """camera RGB of an aux step in the balance model (units: green 1 mA -> Y 1); thermal: light factor
    per LED (thermal_factors)"""
    if st["kind"] != AUX:
        return np.zeros(3)
    A = np.array(bt["camera_from_xyz"], dtype=float)
    X = np.zeros(3)
    on = 0
    for k, led in enumerate("rgb"):
        ma = truth["imax_ma"][st["imax"]] * st["cur"][k] / 15 * st["pwm"][k] / 255
        if ma > 0:
            on += 1
            X += _xyz(*bt["xy"][led], bt["Y_per_mA"][led] * ma * thermal[k])
    return A @ X * (1 - bt["white_droop"] if on == 3 else 1.0)


def thermal_factors(steps, truth=TRUTH, bt=BALANCE_TRUTH, tick_hz=62.8):
    """per step and LED (r, g, b): the light factor of the warm-up model bt["thermal"] (1 = cold), at
    the middle of each step, with the heat following each LED's mean current"""
    th = bt.get("thermal") or {}
    f = np.ones((len(steps), 3))
    h = np.zeros(3)
    for i, st in enumerate(steps):
        dt = st["ticks"] / tick_hz
        target = np.zeros(3)
        if st["kind"] == AUX:
            for k in range(3):
                target[k] = truth["imax_ma"][st["imax"]] * st["cur"][k] / 15 * st["pwm"][k] / 255 / 30.0
        for half in (0, 1):
            for k, led in enumerate("rgb"):
                if led in th:
                    h[k] += (target[k] - h[k]) * (1 - np.exp(-dt / 2 / th[led][1]))
            if half == 0:
                f[i] = [1 - th[led][0] * h[k] if led in th else 1.0 for k, led in enumerate("rgb")]
    return f


def header_segments(section, protocol):
    """(tick offset from the section's tick 0, ticks, on) of the header code before the setup window"""
    pr = protocol
    seg = [(pr["lead_dark"], False), (pr["start_on"], True), (pr["start_dark"], False)]
    for b in section["header"]["bits"]:
        seg += [(pr["bit1_on"] if b else pr["bit0_on"], True), (pr["bit_dark"], False)]
    seg.append((pr["tail_dark"], False))
    total = sum(n for n, _ in seg)
    if total != section["header"]["ticks"]:
        raise ValueError(f"header of {section['name']}: {total} ticks, run file says {section['header']['ticks']}")
    out, k = [], -total
    for n, on in seg:
        out.append((k, n, on))
        k += n
    return out


def dip_events(steps, t_start, dip):
    """(time s, depth, kick) of every regulator dip (see DIP_TRUTH)"""
    ev = []
    for i in range(1, len(steps)):
        a, b = steps[i - 1], steps[i]
        if b["kind"] != LEVEL or a["kind"] not in (MAIN, LEVEL):
            continue
        if b["path"] <= a["path"]:
            continue
        rem = dip["remaining"].get(b.get("method", "anduril"))
        ev.append((t_start[i], None if rem is None else 1.0 - rem, rem is None))
    return ev


def dip_factor(t, events, dip):
    f = np.ones_like(t)
    tau = dip["tau_ms"] / 1000.0
    for tk, depth, kick in events:
        m = (t >= tk) & (t < tk + 12 * tau)
        if kick:
            f[(t >= tk) & (t < tk + dip["kick_ms"] / 1000)] *= 1 + dip["kick_overshoot"]
        elif depth:
            f[m] *= 1 - depth * np.exp(-(t[m] - tk) / tau)
    return f


def _plan_exposure(P, cam, fps, pwm_ms=None):
    """exposure (ms) and ISO for an exposure x ISO / 100 product P"""
    emax = 0.95 * 1000.0 / fps
    if pwm_ms:
        e = max(pwm_ms, np.floor(min(P, emax) / pwm_ms) * pwm_ms)
    else:
        e = float(np.clip(P, cam["min_exposure_ms"], emax))
    iso = float(np.clip(100.0 * P / e, *cam["iso_range"]))
    return float(e), round(iso)


def make_section_recording(run, index, scenario=None, tick_hz=62.8, rate_drift=0.003, lead_s=0.1,
                           tail_s=1.5, t_origin_ms=0.0, truth=TRUTH, dip=DIP_TRUTH, camera=None,
                           native=None, seed=0, fps=None, plan_from="measured", balance_truth=None):
    """one section recording of the native app (docs/RUNS.md, "Section recording") for run file
    `run`, section `index`: raw (linear: 12-bit sensor values with clipping and black level errors,
    divided by exposure x ISO / 100, exposure planned per exposure group and switched in the gaps) or
    hs (240 fps, sRGB-encoded 8-bit video, AE locked in the setup window). The light: synth.TRUTH
    plus the regulator dips of DIP_TRUTH; the clock as in make_recording; the recording starts
    lead_s after the end of the header (like the app, which starts the section's recording when it has
    decoded the header; times are ms from the first frame, so headerEndT is negative). ISO per exposure
    group (exposurePlan.isoPerGroup), body exposure changes in exposureChanges, the setup window's
    auto exposure in aeLog; the sensor gain deviates from ISO / 100 by iso_gain_error. plan_from: "measured" (the app's exposure plan puts every group's
    brightest step at `headroom` x the setup window: it corrects the run file's nominal `expect` with
    what it measures) or "expect" (the plan from the run file's groups[].max_expect alone; the aux
    exp-curve groups are then up to 14x brighter than planned and clip)."""
    rng = np.random.default_rng(seed)
    sec = run["sections"][index]
    seq = sec["timeline"]
    steps = seq["steps"]
    mode = sec["camera"]["mode"]
    fps = float(fps or sec["camera"]["fps"])
    pwm_ms = sec["camera"].get("pwm_ms")
    cam = dict(CAMERA, **(camera or {}))
    nc = dict(NATIVE_CAMERA, **(native or {}))
    scenario = scenario or NATIVE_SCENARIO.get(sec["name"], "wall")
    sc = SCENARIOS[scenario]

    # clock (ticks relative to the setup window; the header before it)
    hdr = header_segments(sec, run["protocol"])
    k0 = hdr[0][0]
    total = seq["total_ticks"]
    k = np.arange(k0, total + sec.get("trailer_ticks", 128) + 1)
    span = k[-1] - k0
    rate = tick_hz * (1 + rate_drift * (k - k0) / span)
    T = np.concatenate([[0.0], np.cumsum(1.0 / rate[:-1])])
    T = T - T[-k0]                          # T(tick 0) = 0

    def Tk(tick):
        return np.interp(tick, k, T)

    # light segments: header (reference light on / off), the timeline, dark after it
    aux = sec["name"] == "aux" or sec["name"].startswith("aux-")
    balance = any(s_["block"].startswith("balance-") for s_ in steps) or sec["name"].startswith("white-")
    if balance:
        bt = balance_truth or BALANCE_TRUTH
        th = thermal_factors(steps, truth, bt, tick_hz)
        Lsteps = np.array([balance_light(s_, truth, bt, th[i]) for i, s_ in enumerate(steps)])
        Lref = balance_light(sec["ref"], truth, bt)
    else:
        Lsteps = camera_light(dict(seq, name="aux" if aux else "main"), truth, cam)
        Lref = camera_light(dict(name="aux" if aux else "main", steps=[sec["ref"]]), truth, cam)[0]
    seg_t, seg_L = [], []
    for kk, n, on in hdr:
        seg_t.append(Tk(kk)); seg_L.append(Lref if on else np.zeros(3))
    t_start = np.array([Tk(s["start_tick"]) for s in steps])
    drift = 1 + truth["led_drift"] * t_start / max(t_start[-1], 1e-9)
    for i in range(len(steps)):
        seg_t.append(t_start[i]); seg_L.append(Lsteps[i] * drift[i])
    seg_t.append(Tk(total)); seg_L.append(np.zeros(3))
    seg_t, seg_L = np.array(seg_t), np.array(seg_L)
    events = dip_events(steps, t_start, dip)

    def light_at(ts):
        j = np.searchsorted(seg_t, ts, side="right") - 1
        L = np.where((j >= 0)[:, None], seg_L[np.clip(j, 0, len(seg_L) - 1)], 0.0)
        return L * dip_factor(ts, events, dip)[:, None]

    # frames (sensor time stamps = start of exposure)
    t_first = Tk(-run["protocol"]["tail_dark"]) + lead_s
    t_last = Tk(total) + tail_s
    n = int((t_last - t_first) * fps)
    ts = t_first + np.arange(n) / fps + rng.normal(0, nc["jitter_ms"] / 1000, n)
    keep = rng.random(n) > (nc["hs_drop_prob"] if mode == "hs" else nc["drop_prob"])
    keep[n // 2:n // 2 + 3] = False
    ts = np.sort(ts[keep])

    ae_ch = 1 if sec["name"] == "aux" else int(np.argmax(Lref))     # (aux-r/g/b: that LED's channel)
    P_scn = sc["exposure_ms"] * sc["iso_gain"]           # exposure x ISO / 100 that puts the preview at the AE target
    events_t = []
    if mode == "hs":
        E = np.full(len(ts), nc["hs_exposure_ms"])
        gain_lock = srgb_inv(nc["hs_ae_target"] / 255) / Lref[ae_ch]
        t_lock = nc["hs_lock_s"] + rng.uniform(-0.3, 0.3)
        mult = np.where(ts < t_lock, np.where(ts < 0.5 * t_lock, 1.6, 1.15), 1.0)
        gain = gain_lock * mult
        iso_f = np.round(100 * mult * 2).astype(float)
    else:
        white_dn = nc["white"] - nc["black"]
        sens = nc["ae_target"] * white_dn / (Lref[ae_ch] * P_scn)     # DN per light unit per (ms x ISO/100)
        ref_e = sec["ref"].get("expect") or 1.0
        plan = [(-np.inf, 1.6 * P_scn), (0.5, 1.2 * P_scn), (1.2, P_scn)]   # AE in the setup window
        nxt = {}
        for i, s_ in enumerate(steps):
            if s_.get("group", -1) >= 0 and s_["tag"] != "gap":
                g = s_["group"]
                nxt.setdefault(g, i)
        gmax = {g["group"]: g["max_expect"] for g in sec["groups"]}
        # switch points: the last dark step of the start sync (to group 0), every gap (to the next group
        # or back to the setup exposure for the end sync)
        sw = []
        sync_dark = [i for i, s_ in enumerate(steps) if s_["block"] == "sync-start" and s_["tag"] == "sync-dark"]
        first_body = min(nxt.values()) if nxt else None
        if sync_dark and first_body is not None:
            sw.append((sync_dark[-1], steps[first_body]["group"]))
        for i, s_ in enumerate(steps):
            if s_["tag"] == "gap":
                later = [j for j in range(i + 1, len(steps)) if steps[j]["tag"] != "gap"]
                g = steps[later[0]].get("group", -1) if later else -1
                sw.append((i, g))
        if plan_from == "expect":
            rel = {g: gmax[g] / ref_e for g in gmax if gmax[g]}
        else:
            # the app corrects its plan with what it measures: the group's real brightest step
            Lmax = Lsteps.max(axis=1)
            rel = {}
            for g in gmax:
                idx = [i for i, s_ in enumerate(steps) if s_.get("group") == g]
                if idx and Lmax[idx].max() > 0:
                    rel[g] = Lmax[idx].max() / Lref[ae_ch]
        for i, g in sw:
            P = P_scn / rel[g] * nc["headroom"] if g >= 0 and rel.get(g) else P_scn
            tsw = t_start[i] + rng.uniform(0.15, 0.45) * min(1.0, steps[i]["ticks"] / 64)
            plan.append((tsw, P))
        plan.sort(key=lambda x: x[0])
        pt = np.array([x[0] for x in plan])
        jp = np.searchsorted(pt, ts, side="right") - 1
        EI = [_plan_exposure(P, nc, fps, pwm_ms) for _, P in plan]
        E = np.array([EI[j][0] for j in jp])
        iso_f = np.array([EI[j][1] for j in jp], dtype=float)
        t_lock = None
        plan_groups = {}
        sw_sorted = sorted(((t_start[i] , g) for i, g in sw))
        changes = []
        for (tsw, P), (e_, i_) in zip(plan, EI):
            if not np.isfinite(tsw) or tsw <= 1.2:
                continue
            g = next((gg for ti, gg in reversed(sw_sorted) if ti <= tsw), -1)
            changes.append(dict(t=tsw, exposureMs=e_, iso=i_, reason="plan" if g == steps[first_body]["group"]
                                and not changes else "gap", group=int(g)))
            if g >= 0:
                plan_groups[g] = dict(group=int(g), maxExpect=gmax.get(g), exposureMs=e_, iso=i_,
                                      headroom=nc["headroom"], limited=bool(i_ >= nc["iso_range"][1]))

    # light integral over each exposure
    m = nc["sub_samples"]
    frac = (np.arange(m) + 0.5) / m
    tt = ts[:, None] + (E / 1000)[:, None] * frac[None, :]
    light = light_at(tt.ravel()).reshape(len(ts), m, 3).mean(axis=1)
    light = light * (1 + rng.normal(0, nc["frame_noise_rel"], (len(ts), 1)))
    pg = 1 + nc["pix_gain_spread"] * ((np.arange(nc["n_pix"]) + 0.5) / nc["n_pix"] * 2 - 1)
    amb = cam["ambient"] * Lref[ae_ch]
    nf = len(ts)
    sat = np.zeros(nf)
    if mode == "hs":
        out = np.zeros((nf, 3))
        for j0 in range(0, nf, 2048):
            sl = slice(j0, j0 + 2048)
            x = (light[sl] + amb)[:, None, :] * pg[None, :, None] * gain[sl, None, None]
            y = np.clip(255 * srgb(np.clip(x, 0, 1)), 0, 255)
            sat[sl] = (y >= 250).any(axis=2).mean(axis=1)
            out[sl] = y.mean(axis=1)
        out = np.clip(out + rng.normal(0, nc["hs_noise"], (nf, 3)), 0, 255)
        lin = False
    else:
        P = E * iso_f / 100
        gerr = {v: rng.normal(0, nc["iso_gain_error"]) for v in np.unique(iso_f)}
        P_true = P * np.array([1 + gerr[v] for v in iso_f])     # the sensor's real gain
        S = (light + amb) * sens * P_true[:, None]               # DN above black (ROI mean)
        mean_dn = np.zeros((nf, 3))
        for j0 in range(0, nf, 2048):
            sl = slice(j0, j0 + 2048)
            px = nc["black"] + S[sl, None, :] * pg[None, :, None]
            mean_dn[sl] = np.minimum(px, nc["white"]).mean(axis=1)
            sat[sl] = (px >= nc["sat_level"] * nc["white"]).any(axis=2).mean(axis=1)
        epd = nc["e_per_dn"] * 100 / iso_f[:, None]
        shot = np.sqrt(np.maximum(S, 0) / (epd * nc["roi_pixels"]))
        mean_dn = mean_dn + rng.normal(0, 1, S.shape) * shot
        mean_dn = mean_dn + rng.normal(0, nc["black_jitter_dn"], (len(ts), 1))
        out = (mean_dn - (nc["black"] + nc["black_error_dn"])) / P[:, None]
        lin = True

    base = ts[0]                                             # times: ms from the first frame

    def ms(x):
        return round(float(t_origin_ms + 1000 * (x - base)), 3)

    t_ms = t_origin_ms + (ts - base) * 1000
    header_end = Tk(-run["protocol"]["tail_dark"]) + rng.uniform(0.0, 0.02)
    body = [i for i, s_ in enumerate(steps) if s_.get("group", -1) >= 0]
    locked_t = ts[np.searchsorted(ts, t_lock)] if mode == "hs" else t_start[body[0]]
    rate_app = (Tk(total) - Tk(0)) and total / (Tk(total) - Tk(0))
    sync_end = [i for i, s_ in enumerate(steps) if s_["block"] == "sync-end"]
    extra = dict(aeLog=[dict(t=ms(tt_), phase="setup", exposureMs=float(e_), iso=int(i_))
                        for tt_, (e_, i_) in zip([0.0, 0.5, 1.2], [_plan_exposure(f * P_scn, nc, fps, pwm_ms)
                                                                   for f in (1.6, 1.2, 1.0)])])
    if mode == "hs":
        extra.update(aeLog=[dict(t=ms(t_lock), phase="lock", exposureMs=float(E[0]), iso=int(iso_f[-1]))],
                     video=f"{index}-{sec['name']}.mp4")
    else:
        extra.update(
            exposurePlan=dict(target=nc["ae_target"], isoPerGroup=True, minIso=nc["iso_range"][0],
                              maxIso=nc["iso_range"][1], pwmMs=pwm_ms, refExpect=sec["ref"].get("expect"),
                              groups=[plan_groups[g] for g in sorted(plan_groups)]),
            exposureChanges=[dict(c, t=ms(c["t"])) for c in changes],
            gaps=[dict(group=s_.get("group"), t=ms(t_start[i]), tick=s_["start_tick"], how="timeline")
                  for i, s_ in enumerate(steps) if s_["tag"] == "gap"])
    nd = 6
    return {
        "format": "anduril-cal-recording", "version": 1, "source": "native", "appVersion": "synth",
        "device": "synth.py", "label": f"{run['name']}-{index}-{sec['name']}", "sequence": sec["name"],
        "run": {"name": run["name"], "run": run.get("run"), "hash": run["hash"], "hash8": run.get("hash8")},
        "section": index, "startedAt": "2026-01-01T00:00:00.000Z", "timeUnit": "ms",
        "channel": sec["camera"]["channel"], "linear": lin,
        "camera": dict({"mode": mode, "fps": sec["camera"]["fps"], "pwmMs": pwm_ms, "samplesFrom":
                        "video" if mode == "hs" else "live"}, **({"isoPerGroup": True} if lin else {})),
        "sequenceInfo": {"name": sec["name"], "total_ticks": total,
                         "tick_hz_nominal": seq.get("tick_hz_nominal", 64)},
        "t0Ns": 123456789000 + int(1e9 * (base - t_first)),
        "headerEndT": ms(header_end), "setupStartT": ms(Tk(0) + rng.normal(0, 0.005)),
        "tickHz": float(rate_app * (1 + rng.normal(0, 0.002))), "headerTickHz": float(rate_app),
        "exposureLockedT": ms(locked_t),
        "endSyncT": ms(t_start[sync_end[0]]) if sync_end else None,
        "anchors": {"used": 0, "rejected": 0}, "stopReason": "complete", "notes": [],
        **({"cameraFacts": balance_camera_facts(bt)} if balance else {}),
        **extra,
        "samples": {"t": np.round(t_ms, 3).tolist(), "frame": list(range(len(ts))),
                    "r": [float(f"{v:.{nd}g}") for v in out[:, 0]], "g": [float(f"{v:.{nd}g}") for v in out[:, 1]],
                    "b": [float(f"{v:.{nd}g}") for v in out[:, 2]], "sat": np.round(sat, 5).tolist(),
                    "exposureMs": np.round(E, 4).tolist(), "iso": iso_f.astype(int).tolist()},
        "synth": {"tick_hz": tick_hz, "rate_drift": rate_drift, "t0_ms": float(t_origin_ms - 1000 * base),
                  "scenario": scenario, "plan_from": plan_from, "lead_s": lead_s,
                  "fps": fps, "seed": seed, "dip": dip, "n_dips": len(events),
                  "iso_gain_error": ({str(int(k)): float(v) for k, v in gerr.items()} if lin else None),
                  "exposures": sorted({float(e) for e in E})[:50]},
    }


def true_tick_times(run, index, rec, ticks):
    """true times (ms, the recording's time base) of section ticks in a make_section_recording result"""
    s = rec["synth"]
    sec = run["sections"][index]
    k0 = header_segments(sec, run["protocol"])[0][0]
    total = sec["timeline"]["total_ticks"]
    k = np.arange(k0, total + sec.get("trailer_ticks", 128) + 1)
    rate = s["tick_hz"] * (1 + s["rate_drift"] * (k - k0) / (k[-1] - k0))
    T = np.concatenate([[0.0], np.cumsum(1.0 / rate[:-1])])
    T = T - T[-k0]
    return s["t0_ms"] + 1000 * np.interp(ticks, k, T)


def make_run_folder(run, out, sections=None, seed=0, rng_clock=True, **kw):
    """a run result folder like the app's: run.json and <index>-<name>.json per section"""
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    tick_hz = 64 * (1 + rng.uniform(-0.05, 0.05)) if rng_clock else 62.8
    drift = rng.uniform(-0.004, 0.004) if rng_clock else 0.003
    entries = []
    for i, sec in enumerate(run["sections"]):
        if sections is not None and i not in sections and sec["name"] not in sections:
            continue
        rec = make_section_recording(run, i, tick_hz=tick_hz, rate_drift=drift, seed=seed * 100 + i,
                                     lead_s=rng.uniform(0.02, 0.3), **kw)
        f = f"{i}-{sec['name']}.json"
        (out / f).write_text(json.dumps(rec))
        entries.append(dict(index=i, name=sec["name"], file=f, video=None, status="complete", notes=[]))
    res = {"format": "anduril-cal-run-result", "version": 1, "run": run["name"], "hash": run["hash"],
           "appVersion": "synth", "device": "synth.py", "camera": {}, "sections": entries, "headers": []}
    (out / "run.json").write_text(json.dumps(res, indent=1))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sequence", help="sequence timeline (sequences/*.json), or a run file (runs/*.json): then "
                                     "OUT is a run result folder with one native recording per section")
    ap.add_argument("out")
    ap.add_argument("--exposure", choices=["1x", "8x", "short", "long"], default="1x")
    ap.add_argument("--scenario", choices=sorted(SCENARIOS), help="light / camera geometry "
                    "(default: card for aux, wall for main)")
    ap.add_argument("--tick-hz", type=float, default=62.8)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    seq = json.loads(pathlib.Path(a.sequence).read_text())
    if seq.get("format") == "anduril-cal-run":
        out = make_run_folder(seq, a.out, seed=a.seed)
        print(f"{out}: run {seq['name']}, {len(seq['sections'])} sections")
        return
    rec = make_recording(seq, exposure=a.exposure, scenario=a.scenario, tick_hz=a.tick_hz, seed=a.seed)
    pathlib.Path(a.out).write_text(json.dumps(rec))
    print(f"{a.out}: {len(rec['samples']['t'])} frames")


if __name__ == "__main__":
    main()
