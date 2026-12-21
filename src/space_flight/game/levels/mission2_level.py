"""
Mission 2: Smugglers -- a patrol mission in the asteroid field of Mission 1.

Blue flight (Blue Leader, Blue Two and the player as Blue Three) patrols the
field for gun-runners. Three neutral GR-75 transports pass through and must
be scanned, not shot (the scan: lock the transport, close within 1000m and
hold it ahead for 15s). All three are clean; a fourth, late straggler is
not. Its scan reveals weapons: it turns hostile and flees for a jump point
while four TIEs jump Blue flight from behind. Won once the smuggler and the
TIEs are destroyed with at most one wingman lost -- with a bonus line when
nobody was lost.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterator, Sequence

import numpy as np
from world_builder.asteroids.spec import KeepOut

from space_flight.game.levels.common import (
    build_upfront,
    clear_position,
    police_fire,
    relative_position,
    route_keep_outs,
)
from space_flight.game.levels.hints import (
    laser_power_hint,
    scan_hint,
    subsystem_hint,
)
from space_flight.game.scenario import WaveSpec
from space_flight.game.scenario.conditions import (
    all_of,
    any_of,
    near,
)

if TYPE_CHECKING:
    from space_flight.game.flight_state import FlightState
    from space_flight.game.scenario import Mission, WaveHandle
    from space_flight.game.scenario.conditions import Condition

# --- tunable numbers -------------------------------------------------------
# Sized to fit inside the "asteroids" scene's field (field_size=15000, so
# +/-7500m around the origin) -- easy to retune after a playtest.
PLAYER_SPAWN_POINT = [0, -5000, 500]

# Blue flight's patrol loop, around the middle of the field.
PATROL_WAYPOINTS = [
    [0, -2500, 500],
    [1200, 0, 600],
    [0, 2500, 550],
    [-1200, 0, 450],
]

# The clean convoy crosses the field from its north-east corner. Its route
# ends far outside the field, so it never runs out during the mission (a
# bot whose route ends regroups with its "friends" instead).
CONVOY_SPAWN_POINT = [8000, 5200, 700]
EXIT_GATE = [-6500, -3800, 500]
CONVOY_ROUTE = [
    [6000, 4000, 700],
    [2000, 1500, 600],
    [-2000, -1000, 550],
    EXIT_GATE,
    [-14000, -8000, 500],
]
EXIT_GATE_RADIUS_M = 800

# The smuggler spawns relative to the player once the convoy is cleared,
# crossing in front of them.
SMUGGLER_AHEAD_M = 4000
SMUGGLER_LEFT_M = 2500
SMUGGLER_CROSSING_AHEAD_M = 1500
SMUGGLER_EXIT_GATE_M = 6000  # past the crossing point: "left unscanned"
SMUGGLER_ROUTE_END_M = 20000  # past the crossing point: never reached

# Once revealed, the smuggler flees this far along its nose to jump out.
ESCAPE_DISTANCE_M = 6000
JUMP_POINT_RADIUS_M = 400

TIES_BEHIND_M = 1000

# Room the asteroid field leaves clear: the start, Blue flight's patrol loop
# and the convoy's route (rocks stand close to them, not on them). The
# smuggler and the TIEs, spawned relative to the player, find their own room
# (clear_position).
ROUTE_CLEARANCE_M = 300
CONVOY_CLEARANCE_M = 500  # GR-75s, 30 m across, and room to avoid each other
SMUGGLER_CLEARANCE_M = 150
TIES_CLEARANCE_M = 200  # a diamond of four
BLUE_SPAWN_POINT = [0, -4600, 500]
KEEP_OUTS = [
    *route_keep_outs(
        [PLAYER_SPAWN_POINT, BLUE_SPAWN_POINT, PATROL_WAYPOINTS[0]], ROUTE_CLEARANCE_M
    ),
    *route_keep_outs(PATROL_WAYPOINTS, ROUTE_CLEARANCE_M, loop=True),
    *route_keep_outs([CONVOY_SPAWN_POINT, *CONVOY_ROUTE], CONVOY_CLEARANCE_M),
    KeepOut(tuple(EXIT_GATE), EXIT_GATE_RADIUS_M),
]

INTRO_DELAY_S = 40  # patrol chatter before the convoy shows up
CONVOY_INTERVAL_S = 20  # between two convoy transports
DEFEAT_DELAY_S = 3
# After Blue Leader's cease fire order, shots already on their way: any hit
# on a civilian after this is defiance
CEASE_FIRE_GRACE_S = 3
VICTORY_DELAY_S = 3


def yaw_towards(start: Sequence[float], end: Sequence[float]) -> tuple:
    """
    The level-flight orientation, as a (w, x, y, z) quaternion about z,
    facing from start towards end (ships fly along their +y axis).

    :param start: World position
    :param end: World position
    :return: The quaternion
    """
    dx, dy = end[0] - start[0], end[1] - start[1]
    half_yaw = 0.5 * np.arctan2(-dx, dy)
    return (float(np.cos(half_yaw)), 0.0, 0.0, float(np.sin(half_yaw)))


# Blue flight's call signs, in spawn order (the player flies as Blue Three)
BLUE_NAMES = ["Blue Leader", "Blue Two"]

BLUE_FLIGHT = WaveSpec(
    name="blue",
    ship_model="x-wing",
    size=2,
    team=1,
    spawn_point=BLUE_SPAWN_POINT,
    spawn_orientation=(1, 0, 0, 0),  # north, as the player
    formation="arrowhead",
    waypoints=PATROL_WAYPOINTS,
    loop=True,
    hyperspace=False,  # already on patrol when the level starts
)


def _transport(name: str) -> WaveSpec:
    """One neutral convoy GR-75 on the convoy route."""
    return WaveSpec(
        name=name,
        ship_model="gr-75",
        size=1,
        bot_type="major_ship",
        team=0,
        spawn_point=CONVOY_SPAWN_POINT,
        spawn_orientation=yaw_towards(CONVOY_SPAWN_POINT, CONVOY_ROUTE[0]),
        waypoints=CONVOY_ROUTE,
        loop=False,
    )


CONVOY = [_transport("Aurek"), _transport("Besh"), _transport("Cresh")]

# Spawn point, orientation and route depend on the player, given at spawn time.
SMUGGLER = WaveSpec(
    name="Dorn", ship_model="gr-75", size=1, bot_type="major_ship", team=0
)

TIE_FLIGHT = WaveSpec(
    name="tie",
    ship_model="tie-fighter",
    size=4,
    team=2,
    formation="diamond",
)

CLEAR_LINES = [
    "Clean. Ration packs and hydrospanners.",
    "Second one's clean too. Medical supplies",
    "Third one's clean. Guess the intel was bad.",
]


class _Civilians:
    """The still-neutral live pawns of some waves, usable as a ``who``."""

    def __init__(self, waves: Sequence[WaveHandle]):
        self.waves = waves

    def pawns(self) -> list:
        return [p for w in self.waves for p in w.pawns() if p.team == 0]


def build_mission2_upfront(game: FlightState):
    """
    Build the heavy, up-front part of the level — run synchronously on a black
    screen BEFORE the hyperspace animation starts.

    :param game: The game/flight state
    """
    build_upfront(
        game,
        scene_name="asteroids",
        player_ship_type="x-wing",
        player_position=PLAYER_SPAWN_POINT,
        keep_outs=KEEP_OUTS,
    )


def mission2_mission(m: Mission) -> Iterator[None]:
    """
    Mission 2: Smugglers' mission body.

    :param m: The level's :class:`Mission`
    """
    game = m.game

    # Handles first, so the rules below can refer to waves not spawned yet.
    blue = m.wave(BLUE_FLIGHT)
    # Blue flight's pilots, as the campaign knows them (see Mission.bind_npcs)
    m.bind_npcs(blue, BLUE_NAMES)
    convoy = [m.wave(spec) for spec in CONVOY]
    smuggler = m.wave(SMUGGLER)
    ties = m.wave(TIE_FLIGHT)
    convoy_scans = [m.scan(transport) for transport in convoy]

    # Every rule that can end the level, cancelled together once it has
    # ended, so there is only ever one ending.
    endings = []
    # Objectives that hold until the end (rules of engagement, ...): ticked
    # by a victory
    standing_orders = []

    def end(outcome: str, text: str):
        if m.ending is not None:
            return
        for rule in endings:
            rule.cancel()
        if outcome == "victory":
            for objective in standing_orders:
                objective.complete()
        m.end_level(outcome, text)

    def lose_later(condition: Condition, speaker: str, line: str, text: str):
        """A defeat DEFEAT_DELAY_S after condition, announced at once."""
        endings.append(m.say_when(condition, line, speaker=speaker))
        endings.append(
            m.on(m.delay(condition, DEFEAT_DELAY_S), lambda: end("defeat", text))
        )

    # --- rules of engagement: a warning, then grounded --------------------------
    civilians = _Civilians([*convoy, smuggler])
    fired_again = []

    def on_fired_again():
        fired_again.append(True)
        end(
            "defeat",
            "You kept firing on civilians after Blue Leader's order.\n"
            "Your wings are grounded.",
        )

    # Only the player's fire counts: a civilian grazing an asteroid is no one's
    # fault
    endings.append(
        police_fire(
            m,
            civilians,
            [
                [("Blue Leader", "Blue Three, cease fire! Those are civilians!")],
                [
                    (
                        "Blue Leader",
                        "Three, I said cease fire! That's it, you're grounded.",
                    )
                ],
            ],
            on_fired_again,
            grace_s=CEASE_FIRE_GRACE_S,
        )
    )
    revealed = []
    convoy_killed_by_player = m.kills(convoy, by_player=True)
    smuggler_killed_by_player = m.kills(smuggler, by_player=True)

    def civilian_destroyed() -> bool:
        return convoy_killed_by_player() > 0 or (
            smuggler_killed_by_player() > 0 and not revealed
        )

    def fired_on_civilians() -> bool:
        return bool(fired_again) or civilian_destroyed()

    endings.append(
        m.on(
            civilian_destroyed,
            lambda: end(
                "defeat",
                "You destroyed a civilian transport. Your wings are grounded.",
            ),
        )
    )
    unscanned_exits = [
        all_of(
            near(transport, EXIT_GATE, EXIT_GATE_RADIUS_M),
            lambda s=scan: not s.complete(),
        )
        for transport, scan in zip(convoy, convoy_scans)
    ]
    for unscanned_exit in unscanned_exits:
        lose_later(
            unscanned_exit,
            "Blue Leader",
            "It's leaving the field unscanned!",
            "An unscanned transport slipped through the patrol.",
        )
    endings.append(
        m.on(
            blue.all_destroyed,
            lambda: end("defeat", "Blue flight has been wiped out."),
        )
    )

    # --- scanning chatter ------------------------------------------------------
    m.say_when(
        any_of(*(scan.started for scan in convoy_scans)),
        "That's it, steady... keep it in your sights.",
        speaker="Blue Leader",
    )
    cleared = []

    def on_clear():
        m.say(CLEAR_LINES[len(cleared)], speaker="Blue Two")
        cleared.append(True)

    for scan in convoy_scans:
        m.on(scan.complete, on_clear)

    # ==================================================================
    # 1. Patrol chatter
    # ==================================================================
    blue.spawn()
    yield from m.wait_until(lambda: len(blue.ids) == BLUE_FLIGHT.size)
    # Spawned first, so the formation leader.
    leader = blue.pawns()[0]

    def on_first_ally_lost():
        if leader in blue.pawns():
            m.say("Blue Two is down! Stay sharp, Three.", speaker="Blue Leader")
        else:
            m.say("Lead's hit! I'm on my own out here!", speaker="Blue Two")

    m.on(blue.any_destroyed, on_first_ally_lost)

    yield from m.wait(2)
    m.say(
        "Blue Three, you're on my wing. Blue Two, take the high side.",
        speaker="Blue Leader",
    )
    yield from m.wait(4)
    m.say("Copy, Lead. Quiet out here... too quiet.", speaker="Blue Two")
    yield from m.wait(4)
    m.say(
        "Intel says gun-runners use this field to supply the Tarsus pirates.\n"
        "Every hull that comes through gets scanned.",
        speaker="Blue Leader",
    )
    yield from m.wait(6)
    patrol = m.objective("Stay with Blue Leader on patrol")

    # ==================================================================
    # 2. The convoy: three clean transports to scan
    # ==================================================================
    yield from m.wait(INTRO_DELAY_S - 16)
    convoy[0].spawn()
    patrol.complete()
    m.objective(
        "Scan the transports",
        progress=lambda: len(cleared),
        goal=len(convoy),
        failed=any_of(*unscanned_exits),
    )
    standing_orders.append(
        m.objective("Hold fire on civilians", failed=fired_on_civilians)
    )
    standing_orders.append(
        m.objective("Keep Blue flight alive", failed=blue.all_destroyed)
    )
    m.say(
        "Contact! GR-75 transports coming in from the far side of the field.",
        speaker="Blue Two",
    )
    yield from m.wait(4)
    m.say(
        "Their transponders say civilian freight. Weapons cold, nobody fires on them.\n"
        "Three, you've got the scanner, so take point. We'll follow your lead.",
        speaker="Blue Leader",
    )
    blue.follow(game.player)
    yield from m.wait(4)
    m.hint("You have the lead: Blue flight now follows you. " + scan_hint(game.app))
    yield from m.wait(CONVOY_INTERVAL_S - 8)
    convoy[1].spawn()
    yield from m.wait(CONVOY_INTERVAL_S)
    convoy[2].spawn()

    yield from m.wait_until(lambda: len(cleared) == len(convoy))

    # ==================================================================
    # 3. The straggler
    # ==================================================================
    yield from m.wait(4)
    m.say("That's the lot. Heading home, Lead?", speaker="Blue Two")
    yield from m.wait(4)
    m.say(
        "Not yet. Something about this doesn't sit right. Hold position.",
        speaker="Blue Leader",
    )
    yield from m.wait(6)

    player_pawn = game.player.pawn
    spawn_point = clear_position(
        game,
        relative_position(
            player_pawn, right_m=-SMUGGLER_LEFT_M, forward_m=SMUGGLER_AHEAD_M
        ),
        SMUGGLER_CLEARANCE_M,
    )
    crossing = relative_position(player_pawn, forward_m=SMUGGLER_CROSSING_AHEAD_M)
    heading = (crossing - spawn_point) / np.linalg.norm(crossing - spawn_point)
    smuggler_exit = crossing + heading * SMUGGLER_EXIT_GATE_M
    smuggler.spawn(
        spawn_point=spawn_point, orientation=yaw_towards(spawn_point, crossing)
    )
    yield from m.wait_until(smuggler.alive)
    smuggler.set_waypoints(
        [crossing, smuggler_exit, crossing + heading * SMUGGLER_ROUTE_END_M],
        loop=False,
    )
    smuggler_scan = m.scan(smuggler, contraband=True)
    smuggler_leaving = near(smuggler, smuggler_exit, EXIT_GATE_RADIUS_M)
    m.objective(
        "Scan the straggler", done=smuggler_scan.complete, failed=smuggler_leaving
    )
    smuggler_unscanned_exit = m.on(
        smuggler_leaving,
        lambda: end("defeat", "An unscanned transport slipped through the patrol."),
    )
    endings.append(smuggler_unscanned_exit)
    m.say(
        "Another one! Late, alone, and running without a transponder.",
        speaker="Blue Two",
    )
    yield from m.wait(4)
    m.say("Stragglers make me nervous. Scan it, Three.", speaker="Blue Leader")
    m.say_when(
        smuggler_scan.progress_at_least(0.5),
        "It's picking up speed... it knows we're looking.",
        speaker="Blue Two",
    )

    yield from m.wait_until(smuggler_scan.complete)

    # ==================================================================
    # 4. The reveal: the smuggler runs, TIEs jump Blue flight
    # ==================================================================
    revealed.append(True)
    smuggler_unscanned_exit.cancel()
    m.say("Weapons crates! It's a gun-runner!", speaker="Blue Leader")
    m.hint(laser_power_hint(game.app))
    smuggler.set_team(2)

    dorn = smuggler.pawns()[0]
    jump_point = relative_position(dorn, forward_m=ESCAPE_DISTANCE_M)
    smuggler.set_waypoints(
        [jump_point, jump_point + dorn.forward * SMUGGLER_ROUTE_END_M], loop=False
    )
    m.say_when(
        near(smuggler, jump_point, ESCAPE_DISTANCE_M / 2),
        "It's spinning up its hyperdrive! Hurry, Three!",
        speaker="Blue Leader",
    )
    # At its jump point, the gun-runner spools up its hyperdrive and jumps
    # out: Blue Three's last chance
    m.on(near(smuggler, jump_point, JUMP_POINT_RADIUS_M), smuggler.jump_out)
    jumped = smuggler.any_jumped_out
    lose_later(
        jumped,
        "Blue Two",
        "It jumped to lightspeed...",
        "The gun-runner escaped with its cargo.",
    )
    m.objective("Stop the gun-runner", done=smuggler.all_destroyed, failed=jumped)

    ties.spawn(
        spawn_point=clear_position(
            game,
            relative_position(player_pawn, forward_m=-TIES_BEHIND_M),
            TIES_CLEARANCE_M,
        ),
        orientation=player_pawn.orientation,
        target=blue,
    )
    m.objective("Destroy the TIEs", progress=ties.destroyed_count, goal=TIE_FLIGHT.size)

    m.say_when(
        smuggler.all_destroyed,
        "Transport's down! Good shooting!",
        speaker="Blue Leader",
    )
    m.say_when(ties.all_destroyed, "That's the last TIE!", speaker="Blue Two")

    # The reveal's chatter runs alongside the ending, so a quick kill is not
    # held back by it.
    def reveal_chatter() -> Iterator[None]:
        yield from m.wait(1.5)
        m.say("Blast! Escort, get them off me!", speaker="Dorn")
        yield from m.wait(1.5)
        m.say("TIEs! Four of them, right on our six!", speaker="Blue Two")
        yield from m.wait(3)
        m.say(
            "Two, with me on the fighters. Three, stop that transport\n"
            "before it jumps. Knock out its shield generators!",
            speaker="Blue Leader",
        )
        yield from m.wait(4)
        m.hint(subsystem_hint(game.app, "target the shield generators"))

    m.schedule(reveal_chatter())

    # ==================================================================
    # 5. The ending
    # ==================================================================
    won = m.delay(all_of(smuggler.all_destroyed, ties.all_destroyed), VICTORY_DELAY_S)
    yield from m.wait_until(lambda: m.ending is not None or won())
    if m.ending is not None:
        return
    if len(blue.pawns()) == BLUE_FLIGHT.size:
        m.campaign.add_loyalty("rebels", 1, "Brought all of Blue flight home")
        end(
            "victory",
            "Gun-runner stopped with no losses. Outstanding flying, Blue Three.\n"
            "Drinks are on Blue Leader.",
        )
    else:
        end(
            "victory",
            "Mission complete. The weapons never reached the pirates,\n"
            "but Blue flight lost a pilot.",
        )
