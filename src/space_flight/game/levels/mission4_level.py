"""
Mission 4, the demo campaign's two endings after the fork of mission 3: a
short skirmish in the asteroid field, flown for the side the player chose.

- Counterstrike (hero): with what is left of Red squadron, hunt the TIEs
  that ambushed the convoy.
- Turncoat (villain): in an Imperial interceptor, with an Imperial wing,
  against the Rebel pilots who escorted the convoy.

Red Leader flies in both, if they survived mission 3: as a wingman, or as
the enemy's leader. A pilot killed earlier in the campaign is replaced by an
unnamed one (see Mission.bind_npcs).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterator

from space_flight.game.levels.common import build_upfront, route_keep_outs
from space_flight.game.scenario import WaveSpec

if TYPE_CHECKING:
    from space_flight.game.flight_state import FlightState
    from space_flight.game.scenario import Mission

PLAYER_SPAWN_POINT = [0, -3000, 500]
WINGMEN_SPAWN_POINT = [150, -2800, 500]
ENEMY_SPAWN_POINT = [0, 3000, 600]
BATTLE_POINT = [0, 0, 500]
ROUTE_CLEARANCE_M = 400
KEEP_OUTS = route_keep_outs(
    [PLAYER_SPAWN_POINT, BATTLE_POINT, ENEMY_SPAWN_POINT], ROUTE_CLEARANCE_M
)
VICTORY_DELAY_S = 3

# The two Red squadron pilots flying in mission 4, in spawn order
RED_WING_NAMES = ["Red Leader", "Red Two"]

# Hero: Red squadron's survivors against the TIEs
RED_WING = WaveSpec(
    name="red_wing",
    ship_model="x-wing",
    size=2,
    team=1,
    spawn_point=WINGMEN_SPAWN_POINT,
    formation="arrowhead",
    waypoints=[BATTLE_POINT],
    hyperspace=False,
)
TIE_HUNTERS = WaveSpec(
    name="tie_hunters",
    ship_model="tie-fighter",
    size=4,
    spawn_point=ENEMY_SPAWN_POINT,
    formation="diamond",
    waypoints=[BATTLE_POINT],
)

# Villain: an Imperial wing against Red squadron
IMPERIAL_WING = WaveSpec(
    name="imperial_wing",
    ship_model="tie-fighter",
    size=2,
    team=1,
    spawn_point=WINGMEN_SPAWN_POINT,
    formation="arrowhead",
    waypoints=[BATTLE_POINT],
    hyperspace=False,
)
RED_SQUADRON = WaveSpec(
    name="red_squadron",
    ship_model="x-wing",
    size=3,
    spawn_point=ENEMY_SPAWN_POINT,
    formation="arrowhead",
    waypoints=[BATTLE_POINT],
)
# Red squadron's pilots in the villain ending, in spawn order
RED_SQUADRON_NAMES = ["Red Leader", "Red Two", "Red Three"]


def build_mission4_hero_upfront(game: FlightState):
    build_upfront(
        game,
        scene_name="asteroids",
        player_ship_type="x-wing",
        player_position=PLAYER_SPAWN_POINT,
        keep_outs=KEEP_OUTS,
    )


def build_mission4_villain_upfront(game: FlightState):
    build_upfront(
        game,
        scene_name="asteroids",
        player_ship_type="tie-interceptor",
        player_position=PLAYER_SPAWN_POINT,
        keep_outs=KEEP_OUTS,
    )


def mission4_hero_mission(m: Mission) -> Iterator[None]:
    """Counterstrike: with Red squadron, destroy the TIE hunters."""
    wingmen = m.wave(RED_WING)
    enemies = m.wave(TIE_HUNTERS)
    m.bind_npcs(wingmen, m.campaign.alive_or_none(RED_WING_NAMES))
    leader = m.campaign.first_alive(RED_WING_NAMES, "Rogue Leader")

    wingmen.spawn()
    m.say(
        "Seven, you turned that transmission down cold. Let's pay those\n"
        "TIEs back for the convoy.",
        speaker=leader,
    )
    yield from m.wait(5)
    enemies.spawn(target=[wingmen, m.game.player])
    m.objective(
        "Destroy the TIE hunters",
        progress=enemies.destroyed_count,
        goal=TIE_HUNTERS.size,
    )
    yield from m.wait_until(m.delay(enemies.all_destroyed, VICTORY_DELAY_S))
    m.victory("The ambushers are gone. Red squadron flies on.")


def mission4_villain_mission(m: Mission) -> Iterator[None]:
    """Turncoat: with an Imperial wing, destroy Red squadron."""
    wingmen = m.wave(IMPERIAL_WING)
    enemies = m.wave(RED_SQUADRON)
    m.bind_npcs(enemies, m.campaign.alive_or_none(RED_SQUADRON_NAMES))
    rebel = m.campaign.first_alive(RED_SQUADRON_NAMES, "Rebel Leader")

    wingmen.spawn()
    m.say(
        "Your coordinates were good, pilot. Now prove you're one of us.",
        speaker="Commander Varr",
    )
    yield from m.wait(5)
    enemies.spawn(target=[wingmen, m.game.player])
    m.say("Seven... how could you?", speaker=rebel)
    m.objective(
        "Destroy Red squadron", progress=enemies.destroyed_count, goal=RED_SQUADRON.size
    )
    yield from m.wait_until(m.delay(enemies.all_destroyed, VICTORY_DELAY_S))
    m.victory("Red squadron is no more. The Empire has a new ace.")
