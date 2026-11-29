"""
Tests for the wingtip vortices (space_flight.fx.wingtip_vortex): the tips from a
ship's configuration, the opacity at emission (turn intensity times air
density), and the trails' life.

The headless app is only used to load the shaders.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from panda3d.core import NodePath

from space_flight.fx import wingtip_vortex as vortex
from space_flight.fx.wingtip_vortex import (
    AOA_FULL_DEG,
    AOA_MIN_DEG,
    TRAIL_DURATION_S,
    WingtipVortexFX,
    load_wingtip_positions,
    turn_intensity,
)
from space_flight.game.render_origin import RenderOrigin

DT_S = 1 / 60
TIPS = [[-5.0, 0.0, 0.0], [5.0, 0.0, 0.0]]


class FakeGameTime:
    def __init__(self):
        self.time_s = 0.0

    def get_current_time(self) -> float:
        return self.time_s


@pytest.fixture
def game(spaceflight_app):
    game = MagicMock()
    game.app = spaceflight_app
    game.root_node = NodePath("root")
    game.render_origin = RenderOrigin(game.root_node)
    game.game_time = FakeGameTime()
    game.method_lists = {}
    game.scene.air_density = lambda position: 1.0
    game.scene.light_at = lambda position: (np.ones(3), np.full(3, 0.5))
    return game


@pytest.fixture
def ship():
    return SimpleNamespace(
        position=np.zeros(3),
        right=np.array([1.0, 0.0, 0.0]),
        forward=np.array([0.0, 1.0, 0.0]),
        up=np.array([0.0, 0.0, 1.0]),
        angle_of_attack_deg=0.0,
    )


def make_fx(game, ship, positions=TIPS):
    return WingtipVortexFX(
        game=game, owner=ship, positions=[np.array(p) for p in positions]
    )


def step(game, fx, n_frames=1):
    """One frame: the clock, the ship's vortices, then the trails' own tasks."""
    for _ in range(n_frames):
        game.game_time.time_s += DT_S
        fx.update()
        for methods in list(game.method_lists.values()):
            for method in methods:
                method()


def live_trails(fx):
    return [t for t in fx.trails if t is not None]


# ---------------------------
# configuration
# ---------------------------


def test_a_ship_without_the_key_has_no_wingtips():
    assert load_wingtip_positions({}) == []
    assert load_wingtip_positions({vortex.CONF_KEY: None}) == []


def test_wingtips_are_read_from_the_configuration():
    positions = load_wingtip_positions({vortex.CONF_KEY: TIPS})

    assert len(positions) == 2
    np.testing.assert_array_equal(positions[1], [5.0, 0.0, 0.0])


def test_a_malformed_wingtip_is_refused():
    with pytest.raises(ValueError):
        load_wingtip_positions({vortex.CONF_KEY: [[1.0, 2.0]]})


@pytest.mark.parametrize("name", ["a-wing", "x-wing", "y-wing"])
def test_the_rebel_fighters_have_wingtips(name):
    from space_flight.actors.model_configuration import load_ship_configuration

    assert len(load_wingtip_positions(load_ship_configuration(name))) == 2


@pytest.mark.parametrize("name", ["tie-fighter", "tie-interceptor", "tie-bomber"])
def test_the_tie_fighters_have_wingtips(name):
    from space_flight.actors.model_configuration import load_ship_configuration

    assert len(load_wingtip_positions(load_ship_configuration(name))) == 2


# ---------------------------
# turn intensity
# ---------------------------


def test_turn_intensity_ramps_from_the_minimum_to_the_full_angle_of_attack():
    assert turn_intensity(0.0) == 0.0
    assert turn_intensity(AOA_MIN_DEG) == 0.0
    assert turn_intensity(AOA_FULL_DEG) == 1.0
    assert turn_intensity(3 * AOA_FULL_DEG) == 1.0
    middle = turn_intensity((AOA_MIN_DEG + AOA_FULL_DEG) / 2)
    assert middle == pytest.approx(0.5)


def test_turn_intensity_ignores_the_sign_of_the_angle_of_attack():
    assert turn_intensity(-AOA_FULL_DEG) == turn_intensity(AOA_FULL_DEG)


# ---------------------------
# opacity at emission
# ---------------------------


def test_emission_is_turn_intensity_times_air_density(game, ship):
    fx = make_fx(game, ship)
    ship.angle_of_attack_deg = (AOA_MIN_DEG + AOA_FULL_DEG) / 2
    game.scene.air_density = lambda position: 0.4

    assert fx.emission() == pytest.approx(0.5 * 0.4)


def test_there_is_no_emission_without_air(game, ship):
    fx = make_fx(game, ship)
    ship.angle_of_attack_deg = AOA_FULL_DEG
    game.scene.air_density = lambda position: 0.0

    assert fx.emission() == 0.0


def test_there_is_no_emission_in_a_gentle_turn(game, ship):
    fx = make_fx(game, ship)
    ship.angle_of_attack_deg = AOA_MIN_DEG / 2

    assert fx.emission() == 0.0


def test_trails_are_made_when_a_tip_first_emits_and_not_before(game, ship):
    fx = make_fx(game, ship)
    step(game, fx, 5)
    assert live_trails(fx) == []
    assert game.method_lists == {}

    ship.angle_of_attack_deg = AOA_FULL_DEG
    step(game, fx)

    assert len(live_trails(fx)) == 2


def test_trails_emit_with_the_current_turn_and_density(game, ship):
    fx = make_fx(game, ship)
    ship.angle_of_attack_deg = AOA_FULL_DEG
    game.scene.air_density = lambda position: 0.5
    step(game, fx, 5)
    game.scene.air_density = lambda position: 0.25
    step(game, fx, 5)

    emissions = [p.emission for p in live_trails(fx)[0].points]
    assert emissions[0] == pytest.approx(0.5)
    assert emissions[-1] == pytest.approx(0.25)


def test_the_trails_are_lit_and_not_glowing(game, ship):
    fx = make_fx(game, ship)
    ship.angle_of_attack_deg = AOA_FULL_DEG
    step(game, fx)

    assert vortex.TRAIL_STYLE.glowing is False
    assert live_trails(fx)[0].style is vortex.TRAIL_STYLE


def test_the_light_follows_the_world_at_the_ship(game, ship):
    fx = make_fx(game, ship)
    ship.angle_of_attack_deg = AOA_FULL_DEG
    game.scene.light_at = lambda position: (np.array([1.0, 0.5, 0.0]), np.zeros(3))
    step(game, fx)

    expected = vortex.LIGHT_DIRECT_GAIN * np.array([1.0, 0.5, 0.0])
    np.testing.assert_allclose(live_trails(fx)[0].light, expected, atol=1e-9)


# ---------------------------
# the tips
# ---------------------------


def test_tips_follow_the_ships_attitude(game, ship):
    fx = make_fx(game, ship)
    ship.position = np.array([100.0, 200.0, 300.0])
    # Rolled a quarter turn: right is down
    ship.right = np.array([0.0, 0.0, -1.0])
    ship.up = np.array([1.0, 0.0, 0.0])

    tips = [target.position for target in fx.targets]

    np.testing.assert_allclose(tips[0], [100.0, 200.0, 305.0])
    np.testing.assert_allclose(tips[1], [100.0, 200.0, 295.0])


# ---------------------------
# the trails' life
# ---------------------------


def test_trails_are_let_go_after_a_whole_duration_without_emission(game, ship):
    fx = make_fx(game, ship)
    ship.angle_of_attack_deg = AOA_FULL_DEG
    step(game, fx, 10)
    trails = live_trails(fx)
    ship.angle_of_attack_deg = 0.0

    step(game, fx, int(TRAIL_DURATION_S / DT_S) // 2)
    assert len(live_trails(fx)) == 2

    step(game, fx, int(TRAIL_DURATION_S / DT_S))
    assert live_trails(fx) == []
    # What is left fades out and removes itself
    step(game, fx, int(TRAIL_DURATION_S / DT_S) + 5)
    assert all(t.is_done for t in trails)
    assert game.method_lists == {}


def test_trails_are_made_again_on_the_next_turn(game, ship):
    fx = make_fx(game, ship)
    ship.angle_of_attack_deg = AOA_FULL_DEG
    step(game, fx)
    ship.angle_of_attack_deg = 0.0
    step(game, fx, int(1.5 * TRAIL_DURATION_S / DT_S))
    assert live_trails(fx) == []

    ship.angle_of_attack_deg = AOA_FULL_DEG
    step(game, fx)

    assert len(live_trails(fx)) == 2


def test_cleaning_the_ship_lets_the_trails_fade_out_where_they_are(game, ship):
    fx = make_fx(game, ship)
    ship.angle_of_attack_deg = AOA_FULL_DEG
    step(game, fx, 10)
    trails = live_trails(fx)

    fx.clean()
    # The ship is gone: its own task no longer runs, the trails' do
    for _ in range(5):
        game.game_time.time_s += DT_S
        for methods in list(game.method_lists.values()):
            for method in methods:
                method()

    assert all(not t.following and not t.is_done for t in trails)
    for _ in range(int(TRAIL_DURATION_S / DT_S) + 5):
        game.game_time.time_s += DT_S
        for methods in list(game.method_lists.values()):
            for method in methods:
                method()
    assert all(t.is_done for t in trails)


def test_update_after_clean_does_nothing(game, ship):
    fx = make_fx(game, ship)
    fx.clean()

    fx.update()  # no error
    fx.clean()  # twice, no error
