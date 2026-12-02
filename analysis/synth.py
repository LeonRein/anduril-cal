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
           over its exposure window; per pixel: fixed gain (vignetting / uneven spot), ambient light,
           exposure gain, sRGB-like transfer, pixel noise, rounding to 8 bit, clipping at 255;
           the frame value is the mean over the pixels, `sat` the fraction of pixels with any
           channel >= 250

Usage:
  synth.py SEQUENCE.json OUT.json [--exposure short|long] [--seed N]
"""

import argparse
import json
import pathlib

import numpy as np

DARK, MAIN, AUX = 1, 2, 3


# ---------------- true parameters ----------------

def exp_curve_true(p):
    """aw2016 exponential PWM: 2^(12 (p/255 - 1)), on a 12-bit grid with a floor of one LSB,
    p = 0 is off"""
    p = np.asarray(p, dtype=float)
    f = np.round(4096 * 2.0 ** (12 * (p / 255 - 1))) / 4096
    return np.where(p > 0, np.maximum(f, 1 / 4096), 0.0)


TRUTH = dict(
    # aux: IMAX range currents (mA): ratios 2.03 / 1.48 / 2.01 (5 -> 30: 6.039)
    imax_ma={5: 5.0, 10: 10.15, 15: 15.0222, 30: 30.1946},
    # main: light in units of path 2 at 1.024 V per DAC count
    vref_ratio=2.441,      # true 2.5 V / 1.024 V reference ratio
    r23=123.0,             # path 3 per DAC count / path 2 per DAC count (same vref)
    d0_path3=0.4,          # path 3 offset (DAC counts)
    r12=230.0,             # path 2 per DAC count / path 1 per DAC count (same vref)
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
            duty = p / 255 if st["linear"] else float(exp_curve_true(p))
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


CAMERA = dict(
    fps=30.0, jitter_ms=1.5, drop_prob=0.01, exposure_ms=8.0,
    n_pix=256, pix_noise=1.2, pix_gain_spread=0.2, frame_noise=0.001,
    ambient=3e-4,            # ambient light in camera linear units at the short exposure
    tone=1.04,               # extra tone curve exponent on top of sRGB
    crosstalk_aux=(0.03, 1.0, 0.25),   # green aux LED seen by R, G, B
)

# camera linear value of 1 light unit at the short exposure
GAIN = {"aux": 0.18, "main": 0.7 / (123.0 * 19.6)}


def make_recording(seq, exposure_gain=None, exposure="short", tick_hz=62.8, rate_drift=0.003,
                   lead_s=3.7, tail_s=2.0, t_origin_ms=123456.789, truth=TRUTH, camera=CAMERA,
                   seed=0, label=None):
    rng = np.random.default_rng(seed)
    cam = dict(camera)
    if exposure_gain is None:
        exposure_gain = GAIN[seq["name"]] * (32.0 if exposure == "long" else 1.0)
    ambient = cam["ambient"] * exposure_gain / GAIN[seq["name"]]

    # clock: tick k starts at time T[k] (s, relative to tick 0), rate drifts linearly.
    # Before tick 0 the firmware waits start_wait_ticks in the dark; the recording starts lead_s
    # before tick 0 (possibly during that wait; the light is dark all that time).
    total = seq["total_ticks"]
    k = np.arange(total + 1)
    rate = tick_hz * (1 + rate_drift * k / total)
    T = np.concatenate([[0.0], np.cumsum(1.0 / rate[:-1])])

    # light per step, with slow LED drift; light before and after the sequence: dark
    steps = seq["steps"]
    L = np.array([step_light(s, truth) for s in steps])
    if seq["name"] == "aux":    # only the green LED is used; the camera channels see it like this
        L = L[:, [1]] * np.array(cam["crosstalk_aux"])[None, :]
    t_start = np.array([T[s["start_tick"]] for s in steps])
    t_end = np.array([T[s["start_tick"] + s["ticks"]] for s in steps])
    drift = 1 + truth["led_drift"] * (0.5 * (t_start + t_end)) / T[-1]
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
    te = cam["exposure_ms"] / 1000
    light = (integral(tf) - integral(tf - te)) / te      # mean light over the exposure window

    light = light * (1 + rng.normal(0, cam["frame_noise"], (len(tf), 1)))
    pix_gain = 1 + cam["pix_gain_spread"] * (rng.random(cam["n_pix"]) * 2 - 1)
    out = np.zeros((len(tf), 3))
    sat = np.zeros(len(tf))
    for j0 in range(0, len(tf), 512):
        lin = light[j0:j0 + 512, None, :] * pix_gain[None, :, None] * exposure_gain + ambient
        y = 255 * np.power(srgb(np.minimum(lin, 1.0)), cam["tone"])
        y = np.clip(np.round(y + rng.normal(0, cam["pix_noise"], y.shape)), 0, 255)
        out[j0:j0 + 512] = y.mean(axis=1)
        sat[j0:j0 + 512] = (y >= 250).any(axis=2).mean(axis=1)

    t_ms = t_origin_ms + tf * 1000
    return {
        "format": "anduril-cal-recording", "version": 1,
        "label": label or f"synth-{seq['name']}-{exposure}",
        "startedAt": "2026-01-01T00:00:00.000Z", "userAgent": "synth.py",
        "video": {"width": 1920, "height": 1080}, "roi": {"x": 660, "y": 240, "w": 600, "h": 600},
        "workSize": 128, "timeUnit": "ms", "capabilities": {},
        "settingsStart": {"exposureMode": "manual", "exposureTime": cam["exposure_ms"] * 10,
                          "iso": 100 if exposure == "short" else 3200},
        "settingsEnd": {"exposureMode": "manual", "exposureTime": cam["exposure_ms"] * 10,
                        "iso": 100 if exposure == "short" else 3200},
        "settingChanges": [],
        "samples": {"t": np.round(t_ms, 3).tolist(), "frame": list(range(len(tf))),
                    "r": np.round(out[:, 0], 3).tolist(), "g": np.round(out[:, 1], 3).tolist(),
                    "b": np.round(out[:, 2], 3).tolist(), "sat": np.round(sat, 4).tolist()},
        "synth": {"tick_hz": tick_hz, "rate_drift": rate_drift, "lead_s": lead_s,
                  "t0_ms": t_origin_ms + 0.0, "exposure_gain": exposure_gain, "seed": seed},
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sequence")
    ap.add_argument("out")
    ap.add_argument("--exposure", choices=["short", "long"], default="short")
    ap.add_argument("--tick-hz", type=float, default=62.8)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    seq = json.loads(pathlib.Path(a.sequence).read_text())
    rec = make_recording(seq, exposure=a.exposure, tick_hz=a.tick_hz, seed=a.seed)
    pathlib.Path(a.out).write_text(json.dumps(rec))
    print(f"{a.out}: {len(rec['samples']['t'])} frames")


if __name__ == "__main__":
    main()
