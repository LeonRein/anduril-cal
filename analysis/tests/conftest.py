import pathlib

import pytest

import synth
from anducal.io import Recording, load_sequence
from anducal.measure import analyze_recording
from anducal.merge import merge

ROOT = pathlib.Path(__file__).resolve().parents[2]
LEGACY_RUNS = ROOT / "analysis/legacy_runs"


def run_file(name):
    """runs/<name>.json, or the archived run file of that name in analysis/legacy_runs/ (switch, high,
    kick: the run files of the 2026-12-03 recordings, no longer in runs/)"""
    p = ROOT / f"runs/{name}.json"
    if p.is_file():
        return p
    found = sorted(LEGACY_RUNS.glob(f"{name}_*.json"))
    if not found:
        raise FileNotFoundError(f"no run file {name!r} in runs/ or analysis/legacy_runs/")
    return found[-1]

# the aux method tests use the steep datasheet-like exp curve (2^(12 (p/255 - 1)), 12-bit floor) and
# the earlier sRGB camera model, under which that curve is measurable down to the floor: they test the
# exp-curve machinery (dim ruler, stitching, extrapolation models). tests/test_requirements.py uses the
# realistic models (the curve and the camera tone curve of the real first session).
AUX_TRUTH = dict(synth.TRUTH, exp_model="aw2016")
AUX_CAMERA = dict(tone_model="srgb", long_gain_eff=8.0, led_vs_green=(0.7, 1.0, 0.7))


@pytest.fixture(scope="session")
def seq_aux():
    return load_sequence(ROOT / "sequences/aux.json")


@pytest.fixture(scope="session")
def seq_main():
    return load_sequence(ROOT / "sequences/main.json")


@pytest.fixture(scope="session")
def seq_mainlow():
    return load_sequence(ROOT / "sequences/mainlow.json")


def _recordings(seq, seed, **kw):
    # different seeds, start offsets and clock behaviour per exposure
    short = synth.make_recording(seq, exposure="1x", seed=seed, tick_hz=62.8, lead_s=3.7, **kw)
    long = synth.make_recording(seq, exposure="8x", seed=seed + 1, tick_hz=62.9, lead_s=5.3,
                                rate_drift=-0.002, t_origin_ms=987.0, **kw)
    return short, long


@pytest.fixture(scope="session")
def aux_recs(seq_aux):
    return _recordings(seq_aux, 11, truth=AUX_TRUTH, camera=AUX_CAMERA)


@pytest.fixture(scope="session")
def main_recs(seq_main):
    return _recordings(seq_main, 21)


@pytest.fixture(scope="session")
def mainlow_recs(seq_mainlow):
    return _recordings(seq_mainlow, 31)


@pytest.fixture(scope="session")
def aux_analyses(seq_aux, aux_recs):
    return [analyze_recording(Recording(r), seq_aux) for r in aux_recs]


@pytest.fixture(scope="session")
def main_analyses(seq_main, main_recs):
    return [analyze_recording(Recording(r), seq_main) for r in main_recs]


@pytest.fixture(scope="session")
def aux_merged(seq_aux, aux_analyses):
    return merge(seq_aux, aux_analyses)


@pytest.fixture(scope="session")
def main_merged(seq_main, main_analyses):
    return merge(seq_main, main_analyses)



@pytest.fixture(scope="session")
def mainlow_analyses(seq_mainlow, mainlow_recs):
    return [analyze_recording(Recording(r), seq_mainlow) for r in mainlow_recs]


@pytest.fixture(scope="session")
def mainlow_merged(seq_mainlow, mainlow_analyses):
    return merge(seq_mainlow, mainlow_analyses)
