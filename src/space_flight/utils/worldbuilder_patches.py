"""
Features SpaceFlight needs that WorldBuilder does not have (yet), added to its
classes at import. Each is installed only if WorldBuilder does not define it, and
is written with the signature it should have there: once WorldBuilder has the
real thing, the patch is deleted and nothing else changes.

Import this module before using the patched API (``space_flight.scenes.scenes``
does).
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import ArrayLike
from world_builder.world import World


def air_density(self: World, point_world: ArrayLike) -> float:
    """
    The air density at a point, relative to the ground's: an exponential fall-off
    with the altitude, over the air's scale height (the Rayleigh one), down to 0
    at the top of the atmosphere.

    :param point_world: world frame, metres
    :returns: 1 at the ground of a body with an atmosphere, falling to 0 at its
        top; 0 in open space and above airless bodies
    """
    if not self.bodies:
        return 0.0
    point = np.asarray(point_world, dtype=np.float64)
    body = self.nearest(point)
    if body.atmosphere is None:
        return 0.0
    params = self.atmospheres.params(body.atmosphere)
    altitude_m = self.altitude_at(point, generate=False)
    if altitude_m >= params.height_m:
        return 0.0
    return math.exp(-altitude_m / params.rayleigh_height_m)


def apply() -> None:
    """
    Install the patches WorldBuilder does not already have.
    """
    if not hasattr(World, "air_density"):
        World.air_density = air_density


apply()
