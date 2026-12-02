"""
The World.air_density patch of WorldBuilder (space_flight.worldbuilder_patches)
and Scene.air_density.
"""

import math
from types import SimpleNamespace

import numpy as np
import pytest
from world_builder.world import World

from space_flight.scenes.scenes import Scene
from space_flight.utils import worldbuilder_patches

TOP_M = 60e3
SCALE_M = 8000.0


def _world(atmosphere, altitude_m):
    """A stand-in for a World with one body, at a fixed altitude."""
    world = SimpleNamespace()
    body = SimpleNamespace(atmosphere=atmosphere)
    world.bodies = [body]
    world.nearest = lambda point: body
    world.atmospheres = SimpleNamespace(
        params=lambda index: SimpleNamespace(height_m=TOP_M, rayleigh_height_m=SCALE_M)
    )
    world.altitude_at = lambda point, generate=False: altitude_m
    return world


def _density(world):
    return worldbuilder_patches.air_density(world, np.zeros(3))


def test_the_patch_is_installed_on_world():
    assert hasattr(World, "air_density")


def test_the_patch_does_not_replace_an_existing_air_density(monkeypatch):
    def theirs(self, point_world):
        return 42.0

    monkeypatch.setattr(World, "air_density", theirs, raising=False)

    worldbuilder_patches.apply()

    assert World.air_density is theirs


def test_density_is_one_at_the_ground():
    assert _density(_world(atmosphere=0, altitude_m=0.0)) == pytest.approx(1.0)


def test_density_falls_exponentially_with_altitude():
    assert _density(_world(0, SCALE_M)) == pytest.approx(math.exp(-1.0))
    assert _density(_world(0, 2 * SCALE_M)) == pytest.approx(math.exp(-2.0))


def test_density_is_zero_at_and_above_the_top_of_the_atmosphere():
    assert _density(_world(0, TOP_M)) == 0.0
    assert _density(_world(0, TOP_M * 3)) == 0.0


def test_density_is_zero_above_an_airless_body():
    assert _density(_world(atmosphere=None, altitude_m=10.0)) == 0.0


def test_density_is_zero_in_open_space():
    world = _world(0, math.inf)
    world.bodies = []

    assert _density(world) == 0.0


def test_a_scene_without_a_world_has_no_air():
    assert Scene(game=None).air_density([0.0, 0.0, 0.0]) == 0.0


def test_a_scene_asks_its_world():
    scene = Scene(game=None)
    scene.world = SimpleNamespace(air_density=lambda position: 0.37)

    assert scene.air_density([1.0, 2.0, 3.0]) == 0.37
