import pathlib

import pytest

import synth
from anducal.io import Recording, load_sequence
from anducal.measure import analyze_recording
from anducal.merge import merge

ROOT = pathlib.Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def seq_aux():
    return load_sequence(ROOT / "sequences/aux.json")


@pytest.fixture(scope="session")
def seq_main():
    return load_sequence(ROOT / "sequences/main.json")


def _recordings(seq, seed):
    # different seeds, start offsets and clock behaviour per exposure
    short = synth.make_recording(seq, exposure="short", seed=seed, tick_hz=62.8, lead_s=3.7)
    long = synth.make_recording(seq, exposure="long", seed=seed + 1, tick_hz=62.9, lead_s=5.3,
                                rate_drift=-0.002, t_origin_ms=987.0)
    return short, long


@pytest.fixture(scope="session")
def aux_recs(seq_aux):
    return _recordings(seq_aux, 11)


@pytest.fixture(scope="session")
def main_recs(seq_main):
    return _recordings(seq_main, 21)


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
