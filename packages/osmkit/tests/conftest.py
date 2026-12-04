import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fakeosm import Clock, FakeOSM  # noqa: E402

from osmkit import OSM, Settings  # noqa: E402


@pytest.fixture
def fake():
    return FakeOSM()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make_osm(fake, clock):
    def make(**settings):
        return OSM(Settings(**settings), transport=fake, clock=clock, sleep=clock.sleep)

    return make


@pytest.fixture
def osm(make_osm):
    return make_osm()
