"""
Mission 3: Escort -- escort a convoy of transports past an
enemy blockade.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from space_flight.game.levels import mission3_level as mission3
from space_flight.game.levels.common import build_upfront
from space_flight.game.scenario import WaveSpec
from space_flight.scenes.scenes import SceneSolarSystem

if TYPE_CHECKING:
    from collections.abc import Iterator

    from space_flight.game.flight_state import FlightState
    from space_flight.game.scenario import Mission


# Mission 3's start point over the home planet, flying level to the north
PLAYER_POSITION = mission3.PLAYER_POSITION
PLAYER_ORIENTATION = mission3.PLAYER_ORIENTATION


# The player's squadron: it drops in behind the player, then follows its lead,
# through its local warps too (see WarpEscort)
PLAYER_SQUADRON = WaveSpec(
    name="player_squadron",
    ship_model="nubian_n1",
    size=4,
    bot_type="fighter",
    team=1,
    spawn_point=PLAYER_POSITION,
    spawn_orientation=PLAYER_ORIENTATION,
    formation="arrowhead",
)


# The player's one-time tour, in order: (body, latitude, longitude, altitude
# above sea level in metres), well above the relief, then a point of the ice
# planet's ring (radius from its axis, angle around it, height above its plane).
TOUR_BODIES = [
    ("planet", 0.0, 0.0, 10_000.0),
    ("moon", 0.0, 0.0, 10_000.0),
    ("volcanic", -6.4, 33.4, 15_000.0),
    ("ice", 0.0, 0.0, 20_000.0),
]
TOUR_RING = ("ring", 7_500_000.0, 0.0, 0.0)
TOUR = [SceneSolarSystem.body_position(*p) for p in TOUR_BODIES] + [
    SceneSolarSystem.field_position(*TOUR_RING)
]
# The bodies are millions of metres apart: generous arrival and marker sizes.
TOUR_ARRIVAL_RADIUS_M = 3_000.0
TOUR_MARKER_RADIUS_M = 1_000.0


def build_free_flight_upfront(game: FlightState):
    """
    Build the heavy, up-front part of the level — run synchronously on a black
    screen BEFORE the hyperspace animation starts.

    This is the player plus the scene's terrain (shaders, textures, worker
    processes); its ground is loaded during the animation. The whole mission
    flies over the shallow sea of the home planet of the three-planets world.

    :param game: The game/flight state
    """
    build_upfront(
        game,
        scene_name="solar_system",
        player_ship_type="nubian_n1",
        player_position=PLAYER_POSITION,
        player_orientation=PLAYER_ORIENTATION,
    )


def free_flight_mission(m: Mission) -> Iterator[None]:
    """
    The mission3 level's mission body.

    Two timed waves, plus reactive rules registered up front (they must hold
    wherever the timed sequence currently is): a third wave at 200s or once
    the first wave is wiped, and the win/lose conditions on the convoy.

    :param m: The level's :class:`Mission`
    """
    yield from m.wait(2.5)
    m.hint("Explore the world freely!")
    m.player_waypoints(
        TOUR,
        arrival_radius_m=TOUR_ARRIVAL_RADIUS_M,
        marker_radius_m=TOUR_MARKER_RADIUS_M,
    )

    squadron = m.spawn(PLAYER_SQUADRON)
    yield from m.wait_until(lambda: len(squadron.pawns()) == PLAYER_SQUADRON.size)
    squadron.follow(m.game.player)
    m.hud("Your squadron is with you: it follows you, even through hyperspace")
