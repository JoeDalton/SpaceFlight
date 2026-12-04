"""
The Scene's physics helpers, which ask WorldBuilder's World
(air_density_at, in_atmosphere_at, gravity_at, temperature_at, wind_at).
"""

from types import SimpleNamespace

import numpy as np
import pytest

from space_flight.scenes.scenes import Scene

POSITION = [1.0, 2.0, 3.0]
GRAVITY = np.array([0.0, 0.0, -9.81])
WIND = np.array([1.0, 0.0, 0.0])


def _scene_with_world():
    scene = Scene(game=None)
    scene.world = SimpleNamespace(
        air_density_at=lambda position: 0.37,
        in_atmosphere_at=lambda position: True,
        gravity_at=lambda position, g_constant: GRAVITY * g_constant,
        temperature_at=lambda position: -12.5,
        wind_at=lambda position: WIND,
    )
    return scene


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (lambda scene: scene.air_density(POSITION), 0.0),
        (lambda scene: scene.in_atmosphere(POSITION), False),
        (lambda scene: scene.gravity_at(POSITION), np.zeros(3)),
        (lambda scene: scene.temperature_at(POSITION), 0.0),
        (lambda scene: scene.wind_at(POSITION), np.zeros(3)),
    ],
    ids=["air_density", "in_atmosphere", "gravity", "temperature", "wind"],
)
def test_a_scene_without_a_world_has_nothing(call, expected):
    np.testing.assert_array_equal(call(Scene(game=None)), expected)


def test_a_scene_asks_its_world_for_the_air_density():
    assert _scene_with_world().air_density(POSITION) == 0.37


def test_a_scene_asks_its_world_whether_a_point_is_in_the_air():
    assert _scene_with_world().in_atmosphere(POSITION) is True


def test_a_scene_asks_its_world_for_the_gravity():
    np.testing.assert_array_equal(_scene_with_world().gravity_at(POSITION), GRAVITY)


def test_the_gravity_constant_is_passed_to_the_world():
    np.testing.assert_array_equal(
        _scene_with_world().gravity_at(POSITION, g_constant=2.0), 2.0 * GRAVITY
    )


def test_a_scene_asks_its_world_for_the_temperature():
    assert _scene_with_world().temperature_at(POSITION) == -12.5


def test_a_scene_asks_its_world_for_the_wind():
    np.testing.assert_array_equal(_scene_with_world().wind_at(POSITION), WIND)
