"""
The single registry of shipped levels.

Each level contributes an ``upfront`` builder (the player and the scene's
heavy objects, built synchronously before the hyperspace animation) and a
``mission`` body (its scripted events, run by a
:class:`~space_flight.game.scenario.Mission` once the rest of the scene has
been built during the animation).

Both :mod:`space_flight.game.flight_state` (which builds a level) and
:mod:`space_flight.menus.level_selection_menu_state` (which lets the player
pick one) read it, so they never get out of sync.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from space_flight.game.levels.dev_level import build_dev_upfront, dev_mission
from space_flight.game.levels.free_flight_level import (
    build_free_flight_upfront,
    free_flight_mission,
)
from space_flight.game.levels.mission1_level import (
    build_mission1_upfront,
    mission1_mission,
)
from space_flight.game.levels.mission2_level import (
    build_mission2_upfront,
    mission2_mission,
)
from space_flight.game.levels.mission3_level import (
    build_mission3_upfront,
    mission3_mission,
)
from space_flight.game.levels.mission4_level import (
    build_mission4_hero_upfront,
    build_mission4_villain_upfront,
    mission4_hero_mission,
    mission4_villain_mission,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from space_flight.game.flight_state import FlightState
    from space_flight.game.scenario import Mission


@dataclass(frozen=True)
class LevelEntry:
    """
    One shipped level's callbacks plus its menu description.

    :param upfront: Creates the player and the scene, on a black screen
    :param mission: The mission body, a generator function taking the Mission
    :param description: Shown in the level selection menu
    :param allow_warp: Whether the player may warp (see WarpDrive); a mission
        can change it on the way (see Mission.allow_warp)
    """

    upfront: Callable[["FlightState"], None]
    mission: Callable[["Mission"], "Iterator[None]"]
    description: str
    allow_warp: bool = False


#: Every shipped level, keyed by its name (``LaunchContext.level_key``).
LEVELS: dict[str, LevelEntry] = {
    "Mission 1: Rookies": LevelEntry(
        upfront=build_mission1_upfront,
        mission=mission1_mission,
        description="A tutorial mission: learn the target-filter radial "
        "menu, follow a formation through the asteroid field, then race it "
        "to the marker.",
    ),
    "Mission 2: Smugglers": LevelEntry(
        upfront=build_mission2_upfront,
        mission=mission2_mission,
        description="Patrol the asteroid field with Blue flight: scan the "
        "passing transports without firing on them, and stop the one "
        "running guns.",
    ),
    "Mission 3: Escort": LevelEntry(
        upfront=build_mission3_upfront,
        mission=mission3_mission,
        description="Escort rebellion transports and protect them "
        "from an imerial ambush.",
    ),
    "Mission 4: Counterstrike": LevelEntry(
        upfront=build_mission4_hero_upfront,
        mission=mission4_hero_mission,
        description="Campaign, after siding with the rebels: hunt down the TIEs "
        "that ambushed the convoy, with what is left of Red squadron.",
    ),
    "Mission 4: Turncoat": LevelEntry(
        upfront=build_mission4_villain_upfront,
        mission=mission4_villain_mission,
        description="Campaign, after siding with the Empire: fly an interceptor "
        "against the rebel pilots you escorted.",
    ),
    "Free Flight": LevelEntry(
        upfront=build_free_flight_upfront,
        mission=free_flight_mission,
        description="Explore freely the solar system. No enemies, no mission, "
        "just you and your ship.",
        allow_warp=True,
    ),
    "Dev": LevelEntry(
        upfront=build_dev_upfront,
        mission=dev_mission,
        description="A development level, not player-intended",
        allow_warp=True,
    ),
}
