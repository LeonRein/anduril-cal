"""The camera response fit recovers a known monotone curve and group scales."""

import numpy as np

import synth
from anducal.response import fit_curve


def test_curve_and_scales():
    rng = np.random.default_rng(1)
    cam = lambda L: 255 * synth.srgb(0.002 + L) ** 1.04 - 255 * synth.srgb(0.002) ** 1.04
    x1 = np.geomspace(1, 255, 24)                   # primary group: light = x / 1000
    x2 = np.linspace(100, 240, 20)                  # second group: light = 2.03 x / 1000
    L = np.concatenate([x1, 2.03 * x2]) / 1000
    dy = cam(L) + rng.normal(0, 0.03, len(L))
    gid = np.array([0] * len(x1) + [1] * len(x2))
    curve, logc, _, chi2, _ = fit_curve(np.log(dy), np.log(np.concatenate([x1, x2])),
                                        0.03 / dy, gid, 2)
    assert abs(np.exp(logc[1]) / 2.03 - 1) < 0.002
    test = np.geomspace(3e-3, 0.45, 50)
    rel = curve(cam(test)) / (1000 * test) - 1
    assert np.abs(rel).max() < 0.005, np.abs(rel).max()
