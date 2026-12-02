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


def check(seq, rec, tol_ms=8.0):
    model, info = find_timing(Recording(rec), seq, "g")
    T = true_times(seq, rec)
    # frame time stamps mark the end of the exposure: the fitted times lag by half an exposure
    err = model.t(np.arange(len(T))) - T - synth.CAMERA["exposure_ms"] / 2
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
    rec = synth.make_recording(seq_main, exposure="short", tick_hz=tick_hz, rate_drift=drift,
                               lead_s=9.1, seed=5)
    model, _ = check(seq_main, rec)
    assert model.rate_hz(seq_main["total_ticks"]) / model.rate_hz(0) - 1 == pytest.approx(drift, abs=5e-4)


def test_recording_starts_during_start_wait(seq_aux):
    rec = synth.make_recording(seq_aux, exposure="long", lead_s=0.6, seed=8)
    check(seq_aux, rec)
