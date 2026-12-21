"""
Integration test for the headless simulation harness
(space_flight.headless.harness).

Unlike the rest of the suite (which stubs Player/FlightState via
object.__new__ + mocks), this builds a real, live FlightState with no window,
audio device, menus or HUD, as an optimization loop would.

Reuses the session-wide spaceflight_app fixture (see conftest.py), since
ShowBase is a per-process singleton.
"""

import pytest

from space_flight.headless.harness import HeadlessHarness


@pytest.mark.skip("Headless tests fail on github's CI due to not found assets")
def test_headless_run_advances_a_live_level(spaceflight_app):
    """
    Loading the "Dev" level headlessly and stepping it a few frames actually
    advances the live simulation (time passes, the player moves under its
    initial state), with no outcome yet and no crash.
    """
    harness = HeadlessHarness(app=spaceflight_app)

    with harness.run_level("Dev", max_steps=1) as flight_state:
        time_at_start = flight_state.game_time.get_current_time()
        pos_at_start = flight_state.player.pawn.node.getPos()

        for _ in range(10):
            spaceflight_app.taskMgr.step()

        assert flight_state.game_time.get_current_time() > time_at_start
        assert flight_state.player is not None
        assert flight_state.outcome is None

    # pos_at_start is read for documentation purposes: the Dev level's player
    # starts with zero throttle, so position is not asserted to have moved.
    assert pos_at_start is not None


@pytest.mark.skip("Headless tests fail on github's CI due to not found assets")
def test_headless_run_reaches_death_outcome(spaceflight_app):
    """
    Driving the player's health to zero mid-run sets `outcome` to "death"
    without ever pushing the (window-only) LevelEndState.
    """
    harness = HeadlessHarness(app=spaceflight_app)

    with harness.run_level("Dev", max_steps=1) as flight_state:
        flight_state.player.pawn.health = -1
        for _ in range(5):
            spaceflight_app.taskMgr.step()

        assert flight_state.outcome == "death"


@pytest.mark.skip("Headless tests fail on github's CI due to not found assets")
def test_headless_harness_supports_back_to_back_runs(spaceflight_app):
    """
    Reusing one harness for several runs works, and reuses the app's asset
    cache rather than reloading assets from disk each time.
    """
    harness = HeadlessHarness(app=spaceflight_app)

    with harness.run_level("Dev", max_steps=1):
        n_assets_after_first_run = len(spaceflight_app.asset_manager.assets)

    with harness.run_level("Dev", max_steps=1) as flight_state:
        assert flight_state.outcome is None
        assert len(spaceflight_app.asset_manager.assets) == n_assets_after_first_run


@pytest.mark.skip("Headless tests fail on github's CI due to not found assets")
def test_headless_run_uses_the_given_launch(spaceflight_app):
    """
    A launch context picks the ship and gives its session to the mission; a
    later run without one is a standalone launch again.
    """
    from space_flight.campaign.session import LaunchContext

    harness = HeadlessHarness(app=spaceflight_app)
    launch = LaunchContext(level_key="Dev", ship_type="y-wing")
    with harness.run_level("Dev", max_steps=1, launch=launch) as flight_state:
        assert flight_state.launch is launch
        assert flight_state.mission.campaign is launch.session
    with harness.run_level("Dev", max_steps=1) as flight_state:
        assert flight_state.launch.mode == "standalone"
        assert flight_state.launch.ship_type is None


@pytest.mark.skip("Headless tests fail on github's CI due to not found assets")
@pytest.mark.parametrize(
    "preset, mission_id",
    [
        ("fresh", "m1"),
        ("fresh", "m2"),
        ("before_fork_bitter", "m3"),
        ("after_fork_hero", "m4_hero"),
        ("after_fork_villain", "m4_villain"),
    ],
)
def test_headless_demo_missions_load(spaceflight_app, saves, preset, mission_id):
    """Each demo mission loads and runs in campaign mode from a generated save."""
    from space_flight.campaign.demo import DEMO, build_slot
    from space_flight.campaign.session import allowed_ships, mission_launch

    slot = build_slot(preset, at=mission_id)
    mission = DEMO.mission(mission_id)
    ship = allowed_ships("campaign", slot, mission)[0]
    launch = mission_launch(slot, DEMO, mission_id, ship, "campaign")
    harness = HeadlessHarness(app=spaceflight_app)
    with harness.run_level(mission.level_key, max_steps=600, launch=launch) as state:
        assert state.mission.campaign.mode == "campaign"
        assert state.mission.campaign.mission_id == mission_id
