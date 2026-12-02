"""Sync and clock: start time, tick rate and its drift are recovered from the recording."""

import numpy as np
import pytest

import synth
from anducal.io import Recording
from anducal.timing import find_timing


def true_times(seq, rec):
    s = rec["synth"]
    k = np.arange(seq["total_ticks"] + 1)
    rate = s["tick_hz"] * (1 + s["rate_drift"] * k / k[-1])
    return s["t0_ms"] + 1000 * np.concatenate([[0.0], np.cumsum(1.0 / rate[:-1])])


def check(seq, rec, tol_ms=None, from_tick=0):
    # the half-way crossings of saturated steps and of the strongly bent toe of the tone curve are
    # biased by up to half an exposure (rising early / falling late, not always balanced): with the
    # 8x pass's 33 ms exposure the fit may be off by ~16 ms (harmless: the step windows keep 20 % of
    # each step, >= 59 ms, away from its ends)
    if tol_ms is None:
        tol_ms = max(8.0, 0.6 * rec["synth"]["exposure_ms"])
    model, info = find_timing(Recording(rec), seq, "g")
    T = true_times(seq, rec)
    # frame time stamps mark the end of the exposure: the fitted times lag by half an exposure
    err = (model.t(np.arange(len(T))) - T - rec["synth"]["exposure_ms"] / 2)[int(from_tick):]
    assert np.abs(err).max() < tol_ms, (np.abs(err).max(), info)
    true_mean_rate = seq["total_ticks"] * 1000 / (T[-1] - T[0])
    assert model.rate_hz() == pytest.approx(true_mean_rate, rel=1e-4)
    return model, info


def test_short_and_long_exposure(seq_aux, seq_main, aux_recs, main_recs):
    for seq, recs in ((seq_aux, aux_recs), (seq_main, main_recs)):
        for rec in recs:
            check(seq, rec)


@pytest.mark.parametrize("tick_hz,drift", [(61.0, 0.0), (66.9, -0.004), (64.0, 0.01)])
def test_clock_range(seq_main, tick_hz, drift):
    """the MCU clock may be off by up to +-5 % and drift"""
    rec = synth.make_recording(seq_main, exposure="1x", tick_hz=tick_hz, rate_drift=drift,
                               lead_s=9.1, seed=5)
    model, _ = check(seq_main, rec)
    assert model.rate_hz(seq_main["total_ticks"]) / model.rate_hz(0) - 1 == pytest.approx(drift, abs=5e-4)


def test_recording_starts_during_start_wait(seq_aux):
    rec = synth.make_recording(seq_aux, exposure="8x", lead_s=0.6, seed=8)
    check(seq_aux, rec)


def test_probe_switch_and_lock(seq_mainlow):
    """newer sequences: the 1x pass switches to 8x for the probe-dim steps; frames between the auto
    exposure lock and the probe are used for timing, the probe and everything until exposureLockedT
    not. Without the probe's aeLog entries, only frames after exposureLockedT (and still exact)."""
    rec = synth.make_recording(seq_mainlow, exposure="1x", tick_hz=64.0, rate_drift=0.01, lead_s=4.0, seed=6)
    r = Recording(rec)
    assert r.timing_frames.sum() > r.locked.sum()
    probe_t = min(e["t"] for e in rec["aeLog"] if e["phase"] == "probe")
    assert not np.any(r.timing_frames & (r.t > probe_t - 1000) & (r.t < rec["exposureLockedT"]))
    check(seq_mainlow, rec)
    rec2 = dict(rec, aeLog=[e for e in rec["aeLog"] if e["phase"] != "probe"])
    r2 = Recording(rec2)
    assert np.array_equal(r2.timing_frames, r2.t > rec["exposureLockedT"])
    # (exact from the first step after the lock; before it the fit extrapolates)
    T = true_times(seq_mainlow, rec2)
    k_lock = np.searchsorted(T, rec["exposureLockedT"])
    check(seq_mainlow, rec2, from_tick=k_lock)
