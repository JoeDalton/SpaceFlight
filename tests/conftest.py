"""
Session-level Panda3D configuration shared by all tests.

Setting window-type none and audio-library-name null before any
ShowBase is ever constructed keeps the test suite headless (no window,
no audio device) while still giving full access to the scene-graph API,
loaders, and math types from panda3d.core.
"""

import re
import shutil
from pathlib import Path

import pytest
from panda3d.core import loadPrcFileData

# Must be applied before the first ShowBase construction.
loadPrcFileData("", "window-type none")
loadPrcFileData("", "audio-library-name null")


@pytest.fixture(scope="session")
def spaceflight_app():
    """
    The one headless :class:`SpaceFlightSimulator` for the whole test session.

    ShowBase is a per-process singleton (constructing a second instance
    raises), so every test that needs a live app — whether a full headless
    :class:`~space_flight.game.flight_state.FlightState` run or a lighter
    scene/asset test like test_clouds.py — must share this one fixture
    rather than building its own.
    """
    from space_flight.global_architecture.simulator import SpaceFlightSimulator

    return SpaceFlightSimulator(headless=True)


@pytest.fixture
def fake_overlay_factory(monkeypatch):
    """
    Make HyperspaceOverlays drawing on FakeQuads, with no shader compiled (see
    hyperspace_fakes.py). Call the returned function with an optional look and
    window.
    """
    from hyperspace_fakes import make_fake_overlay, patch_overlay_building

    patch_overlay_building(monkeypatch)
    return make_fake_overlay


#: Where tests write the files worth looking at after the run (gitignored)
TEST_OUTPUT_PATH = Path(__file__).resolve().parent.parent / "target" / "tests"


@pytest.fixture
def output_dir(request) -> Path:
    """
    The test's own folder under target/tests/, named after its node id:
    emptied when the test starts, kept after it for inspection.
    """
    folder = TEST_OUTPUT_PATH / re.sub(r"[^\w.-]+", "_", request.node.nodeid)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def saves(output_dir, monkeypatch):
    """
    Point the campaign saves at the test's output_dir/saves (not created yet).

    :return: That folder
    """
    from space_flight.campaign import state

    folder = output_dir / "saves"
    monkeypatch.setattr(state, "SAVES_PATH", folder)
    return folder


@pytest.fixture
def make_slot(saves):
    """
    Build a demo-campaign save (see space_flight.campaign.demo.build_slot)
    and save it in the ``saves`` folder.

    :return: A callable taking build_slot's arguments, returning the slot
    """
    from space_flight.campaign.demo import build_slot
    from space_flight.campaign.state import save_slot

    def make(*args, **kwargs):
        slot = build_slot(*args, **kwargs)
        save_slot(slot)
        return slot

    return make
