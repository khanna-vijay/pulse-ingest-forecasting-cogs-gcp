import pytest

from pulse.datagen import GenConfig, generate
from pulse.runner import build_tables

SMALL = GenConfig(seed=7, n_tenants=10, days=330, n_breaches=3, n_spikes=6, n_silences=4)


@pytest.fixture(scope="session")
def ds():
    return generate(SMALL)


@pytest.fixture(scope="session")
def tables(ds):
    return build_tables(ds)
