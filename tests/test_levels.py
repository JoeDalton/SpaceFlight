"""
Tests for the shipped levels' mission bodies, run end-to-end against the
fakes in mission_fakes.py. "Combat" (ships dying, a convoy or leader reaching
a waypoint, the player flying somewhere) is simulated by the test reaching
into the fake world directly.
"""

from types import SimpleNamespace

import numpy as np
import pytest
from mission_fakes import FakeGame, advance, depart_all, kill_all, live, patch_engine

import space_flight.game.levels.common as common
from space_flight.campaign.session import CampaignSession, LaunchContext
from space_flight.campaign.state import CampaignState
from space_flight.game.kills import DamageSource
from space_flight.game.levels import LEVELS
from space_flight.game.levels import mission1_level as mission1
from space_flight.game.levels import mission2_level as mission2
from space_flight.game.levels import mission3_level as mission3
from space_flight.game.levels import mission4_level as mission4
from space_flight.game.levels.dev_level import dev_mission
from space_flight.game.levels.mission3_level import mission3_mission
from space_flight.game.scenario import Mission
from space_flight.game.scenario.mission import LEVEL_END_DELAY_S


@pytest.fixture
def game():
    return FakeGame()


@pytest.fixture
def spawned(monkeypatch):
    return patch_engine(monkeypatch)


def start(game, body):
    mission = Mission(game)
    game.mission = mission
    mission.run(body)
    return mission


def objective_states(m):
    """Each objective's state, by its text."""
    return {objective.text: objective.state for objective in m.objectives}


def test_every_level_has_an_upfront_and_a_mission():
    for name, entry in LEVELS.items():
        assert callable(entry.upfront), name
        assert callable(entry.mission), name
        assert entry.description, name


# ---------------------------------------------------------------------------
# Dev
# ---------------------------------------------------------------------------


def test_dev_mission_spawns_the_frigate(game, spawned):
    m = start(game, dev_mission)
    advance(game, m, 3)
    assert len(live(game, spawned, "allied_frigate")) == 1


def test_dev_mission_gives_the_player_a_squadron_it_leads(game, spawned):
    """The player leads a squadron of its own team, which so follows it through
    its local warps (see WarpEscort)."""
    m = start(game, dev_mission)
    advance(game, m, 1)
    squadron = live(game, spawned, "player_squadron")
    assert len(squadron) == 4
    formation = game.player.pawn.formation
    assert formation is not None
    assert formation.ship_ids[0] == game.player.pawn.id
    assert set(formation.ship_ids[1:]) == {pawn.id for pawn in squadron}
    assert all(pawn.team == game.player.pawn.team for pawn in squadron)


def test_dev_mission_launches_no_tie(game, spawned):
    m = start(game, dev_mission)
    advance(game, m, 40)
    assert {bot.name.rsplit("_", 1)[0] for bot in spawned} == {
        "player_squadron",
        "enemy_isd",
        "allied_frigate",
    }


# ---------------------------------------------------------------------------
# mission3
# ---------------------------------------------------------------------------


def test_mission3_victory(game, spawned):
    m = start(game, mission3_mission)

    # Transports at 1s, escort at 3s, first wave at 17s.
    advance(game, m, 19)
    assert len(live(game, spawned, "transports")) == 3
    assert len(live(game, spawned, "escort")) == 8
    first_wave = live(game, spawned, "first_wave")
    assert len(first_wave) == 5
    transport_ids = {p.id for p in live(game, spawned, "transports")}
    assert set(first_wave[0].parent.tactician.primary_target_ids) == transport_ids

    # Wiping the first wave brings the third wave ~3s later (well before the
    # 200s fallback); the second wave arrives on its own at 37s.
    kill_all(game, first_wave)
    advance(game, m, 20)  # t ~= 39s
    assert len(live(game, spawned, "third_wave")) == 8
    assert len(live(game, spawned, "second_wave")) == 5

    # Second wave gone + convoy past its last waypoint -> victory 3s later.
    kill_all(game, live(game, spawned, "second_wave"))
    for pawn in live(game, spawned, "transports"):
        pawn.parent.navigator.next_waypoint_idx = 9
    advance(game, m, 1)
    assert game.end_level_calls == []
    advance(game, m, 3 + LEVEL_END_DELAY_S)
    assert game.end_level_calls[-1][0] == "victory"
    assert game.objectives_at_end == {
        "Escort the convoy to the fleet": "complete",
        "Bonus: lose no transport": "complete",
        "Shoot down the bombers": "complete",
        "Clear the TIE-Fighters": "complete",
        "Stop the second bomber wave": "active",
    }


def test_mission3_objectives_count_the_waves_down(game, spawned):
    m = start(game, mission3_mission)
    advance(game, m, 19)
    kill_all(game, live(game, spawned, "first_wave")[:2])
    labels = [objective.label() for objective in m.objectives]
    assert "Shoot down the bombers (2/5)" in labels


def test_mission3_defeat(game, spawned):
    m = start(game, mission3_mission)
    advance(game, m, 4)  # transports and escort spawned
    kill_all(game, live(game, spawned, "transports"))
    advance(game, m, 1)
    assert any("All transports" in text for text, _ in game.hud.chatter)
    advance(game, m, 3 + LEVEL_END_DELAY_S)
    assert game.end_level_calls[-1] == ("defeat", "The convoy has been destroyed.")
    assert game.objectives_at_end["Escort the convoy to the fleet"] == "failed"
    assert game.objectives_at_end["Bonus: lose no transport"] == "failed"


def test_mission3_mourns_each_escort_pilot_by_name(game, spawned):
    m = start(game, mission3_mission)
    advance(game, m, 4)
    escort = live(game, spawned, "escort")

    kill_all(game, escort[:1])  # Red Leader
    advance(game, m, 0.1)
    assert game.hud.chatter[-1][0] == (
        "Red Two: " + mission3.ESCORT_LOSS_LINES[0].format(name="Red Leader")
    )

    kill_all(game, escort[3:4])  # Red Four
    advance(game, m, 0.1)
    assert game.hud.chatter[-1][0] == (
        "Red Two: " + mission3.ESCORT_LOSS_LINES[1].format(name="Red Four")
    )

    kill_all(game, live(game, spawned, "escort"))
    advance(game, m, 0.1)
    assert "all on you" in game.hud.chatter[-1][0]


def play_mission3_to_every_wave(game, m, spawned):
    """Up to every enemy wave flying (the third and fourth ~3s after the first
    is wiped, the second at 30s)."""
    advance(game, m, 19)
    kill_all(game, live(game, spawned, "first_wave"))
    advance(game, m, 20)


def test_mission3_wave_cleared_chatter_knows_what_is_left(game, spawned):
    """The fourth wave of TIE-Fighters downed while the second still flies."""
    m = start(game, mission3_mission)
    play_mission3_to_every_wave(game, m, spawned)

    kill_all(game, live(game, spawned, "fourth_wave"))
    advance(game, m, 0.1)
    speaker, line = mission3.FIGHTER_CLEAR_LINES["more_flying"]
    assert game.hud.chatter[-1][0] == f"{speaker}: {line}"

    kill_all(game, live(game, spawned, "second_wave"))
    advance(game, m, 0.1)
    speaker, line = mission3.FIGHTER_CLEAR_LINES["last"]
    assert game.hud.chatter[-1][0] == f"{speaker}: {line}"


def test_mission3_first_bombers_down_announce_no_all_clear(game, spawned):
    m = start(game, mission3_mission)
    advance(game, m, 19)
    kill_all(game, live(game, spawned, "first_wave"))
    advance(game, m, 0.1)
    speaker, line = mission3.BOMBER_CLEAR_LINES["more_to_come"]
    assert game.hud.chatter[-1][0] == f"{speaker}: {line}"


def test_mission3_every_wave_down_wins_before_the_convoy_arrives(game, spawned):
    m = start(game, mission3_mission)
    play_mission3_to_every_wave(game, m, spawned)
    for wave in ("second_wave", "third_wave", "fourth_wave"):
        kill_all(game, live(game, spawned, wave))
    advance(game, m, 0.1)

    assert set(objective_states(m).values()) == {"complete"}
    assert game.end_level_calls == []

    advance(game, m, mission3.ALL_CLEAR_VICTORY_DELAY_S + LEVEL_END_DELAY_S)
    assert game.end_level_calls == [
        (
            "victory",
            "Every enemy wave destroyed. The convoy is safe. Mission accomplished.",
        )
    ]


def test_mission3_cheers_when_every_wave_is_down(game, spawned):
    m = start(game, mission3_mission)
    advance(game, m, 19)
    kill_all(game, live(game, spawned, "first_wave"))
    advance(game, m, 20)  # the second wave at 37s, the third and fourth ~3s in
    for wave in ("second_wave", "third_wave"):
        kill_all(game, live(game, spawned, wave))
    advance(game, m, 0.1)
    kill_all(game, live(game, spawned, "fourth_wave"))
    advance(game, m, 0.1)

    spoken = [text for text, _ in game.hud.chatter]
    assert any("Our six is clear" in text for text in spoken)
    assert "every last one" in spoken[-1]


# ---------------------------------------------------------------------------
# Mission 1: Rookies
# ---------------------------------------------------------------------------


def reach_formation(game, m, spawned):
    """Play up to the formation spawning; return its live pawns."""
    advance(game, m, 1)
    game.player.pawn.position = np.array(mission1.WAYPOINT_1, dtype=float)
    advance(game, m, 5)  # the 3s intro wait, then 4 ships, one per frame
    return live(game, spawned, "blue")


def finish_circuit(game, m, spawned):
    """Catch up with the formation and fast-forward its circuit."""
    blue = reach_formation(game, m, spawned)
    game.player.pawn.position = blue[0].position.copy()
    advance(game, m, 1)
    blue[0].parent.navigator.next_waypoint_idx = len(mission1.CIRCUIT_WAYPOINTS)
    advance(game, m, 1)
    return blue


def test_mission1_waypoint_to_formation_handoff(game, spawned):
    m = start(game, mission1.mission1_mission)
    advance(game, m, 1)
    intro_route = game.player_waypoints
    assert intro_route.waypoints == [mission1.WAYPOINT_1]
    assert live(game, spawned, "blue") == []

    game.player.pawn.position = np.array(mission1.WAYPOINT_1, dtype=float)
    advance(game, m, 5)

    blue = live(game, spawned, "blue")
    assert len(blue) == 4
    # The leader spawns 1km ahead (+forward) and to the left (-right).
    expected = (
        np.array(mission1.WAYPOINT_1, dtype=float)
        + np.array([0.0, 1.0, 0.0]) * mission1.FORMATION_AHEAD_M
        - np.array([1.0, 0.0, 0.0]) * mission1.FORMATION_LEFT_M
    )
    assert np.allclose(blue[0].position, expected)
    assert intro_route.cleaned is True
    assert any("[R]" in text and "[,]" in text for text, _ in game.hud.hints)
    assert objective_states(m) == {
        "Reach the nav point": "complete",
        "Form up with Blue squadron": "active",
    }


def test_mission1_catch_up_deadline_defeat(game, spawned):
    m = start(game, mission1.mission1_mission)
    reach_formation(game, m, spawned)
    advance(game, m, mission1.CATCH_UP_DEADLINE_S + 2)
    assert game.end_level_calls[-1][0] == "defeat"
    assert "catch up" in game.end_level_calls[-1][1]
    assert game.objectives_at_end["Form up with Blue squadron"] == "failed"


def test_mission1_sustained_separation_defeat(game, spawned):
    m = start(game, mission1.mission1_mission)
    blue = reach_formation(game, m, spawned)
    game.player.pawn.position = blue[0].position.copy()
    advance(game, m, 1)
    assert game.end_level_calls == []

    game.player.pawn.position = blue[0].position + np.array(
        [mission1.FOLLOW_RADIUS_M * 5, 0.0, 0.0]
    )
    advance(game, m, mission1.SUSTAINED_SEPARATION_S + 1 + LEVEL_END_DELAY_S)
    assert game.end_level_calls[-1][0] == "defeat"
    assert "fell too far behind" in game.end_level_calls[-1][1]
    assert game.objectives_at_end["Fly the circuit with Blue squadron"] == "failed"


def test_mission1_any_formation_member_counts(game, spawned):
    """Staying close to a wingman that drifted away from the leader is enough."""
    m = start(game, mission1.mission1_mission)
    blue = reach_formation(game, m, spawned)
    leader, wingman = blue[0], blue[1]
    wingman.position = leader.position + np.array(
        [0.0, mission1.FOLLOW_RADIUS_M * 5, 0.0]
    )
    game.player.pawn.position = wingman.position.copy()
    advance(game, m, mission1.CATCH_UP_DEADLINE_S + mission1.SUSTAINED_SEPARATION_S)
    assert game.end_level_calls == []


def test_mission1_separation_rule_stops_once_the_race_starts(game, spawned):
    m = start(game, mission1.mission1_mission)
    finish_circuit(game, m, spawned)
    game.player.pawn.position = np.array([1e5, 0.0, 0.0])  # far from everyone
    advance(game, m, mission1.SUSTAINED_SEPARATION_S + 1)
    assert game.end_level_calls == []
    assert game.player_waypoints.waypoints == mission1.RACE_WAYPOINTS


def test_mission1_first_place_is_special(game, spawned):
    m = start(game, mission1.mission1_mission)
    blue = finish_circuit(game, m, spawned)
    finish = np.array(mission1.RACE_WAYPOINTS[-1], dtype=float)
    game.player.pawn.position = finish.copy()
    advance(game, m, 1)
    for pawn in blue:
        pawn.position = finish.copy()
    advance(game, m, 1)
    assert game.end_level_calls[-1] == (
        "victory",
        "First across the line! Outstanding flying, rookie!",
    )
    assert set(game.objectives_at_end.values()) == {"complete"}


def test_mission1_middle_place_is_a_plain_victory(game, spawned):
    m = start(game, mission1.mission1_mission)
    blue = finish_circuit(game, m, spawned)
    finish = np.array(mission1.RACE_WAYPOINTS[-1], dtype=float)
    blue[0].position = finish.copy()
    advance(game, m, 1)
    game.player.pawn.position = finish.copy()
    advance(game, m, 1)
    for pawn in blue[1:]:
        pawn.position = finish.copy()
    advance(game, m, 1)
    assert game.end_level_calls[-1][0] == "victory"
    assert "First" not in game.end_level_calls[-1][1]
    assert game.objectives_at_end["Race to the finish marker"] == "complete"
    assert game.objectives_at_end["Bonus: cross the line first"] == "failed"


def test_mission1_last_place_is_still_a_victory(game, spawned):
    """
    The race ends as soon as the player crosses the line, ranked by whoever
    already finished by then -- there is no waiting for stragglers, so
    finishing after every other racer is a plain victory, not a defeat.
    """
    m = start(game, mission1.mission1_mission)
    blue = finish_circuit(game, m, spawned)
    finish = np.array(mission1.RACE_WAYPOINTS[-1], dtype=float)
    for pawn in blue:
        pawn.position = finish.copy()
    advance(game, m, 1)
    game.player.pawn.position = finish.copy()
    advance(game, m, 1 + LEVEL_END_DELAY_S)
    assert game.end_level_calls[-1][0] == "victory"
    assert "First" not in game.end_level_calls[-1][1]


def test_mission1_race_timeout_is_defeat(game, spawned):
    m = start(game, mission1.mission1_mission)
    finish_circuit(game, m, spawned)
    # The player never reaches the finish line.
    advance(game, m, mission1.RACE_TIMEOUT_S + 1)
    assert game.end_level_calls[-1] == (
        "defeat",
        "You didn't reach the finish line in time. Mission failed.",
    )
    assert game.objectives_at_end["Race to the finish marker"] == "failed"


def test_mission1_race_starts_with_the_engine_power_hint(game, spawned):
    m = start(game, mission1.mission1_mission)
    finish_circuit(game, m, spawned)
    assert any("engines" in text for text, _ in game.hud.hints)


def test_mission1_race_banter_runs_while_racing(game, spawned):
    m = start(game, mission1.mission1_mission)
    finish_circuit(game, m, spawned)
    advance(game, m, sum(delay for delay, _, _ in mission1.RACE_CHATTER) + 1)
    spoken = [text for text, _ in game.hud.chatter]
    assert all(
        any(line in text for text in spoken) for _, _, line in mission1.RACE_CHATTER
    )


def friendly_hit(game, m, pawn):
    """One hit on a teammate, let through the forgiveness of the previous one."""
    advance(game, m, mission1.FRIENDLY_FIRE_GRACE_S + 0.2)
    player_hits(game, pawn)
    advance(game, m, 0.1)


def spoken(game):
    return [text for text, _ in game.hud.chatter]


def test_mission1_friendly_fire_warns_then_grounds_before_the_race(game, spawned):
    m = start(game, mission1.mission1_mission)
    blue = reach_formation(game, m, spawned)
    advance(game, m, 0.1)
    for stage in mission1.PRE_RACE_WARNINGS[:-1]:
        friendly_hit(game, m, blue[1])
        assert stage[0][1] in " ".join(spoken(game))
        assert m.ending is None
    friendly_hit(game, m, blue[1])
    assert mission1.PRE_RACE_WARNINGS[-1][0][1] in " ".join(spoken(game))
    assert m.ending == "defeat"


def test_mission1_friendly_fire_shots_in_flight_are_forgiven(game, spawned):
    m = start(game, mission1.mission1_mission)
    blue = reach_formation(game, m, spawned)
    advance(game, m, 0.1)
    player_hits(game, blue[1])
    advance(game, m, 0.1)
    player_hits(game, blue[1])
    advance(game, m, mission1.FRIENDLY_FIRE_GRACE_S)
    assert not any(mission1.PRE_RACE_WARNINGS[1][0][1] in text for text in spoken(game))


def test_mission1_friendly_fire_count_resets_when_the_race_starts(game, spawned):
    m = start(game, mission1.mission1_mission)
    blue = reach_formation(game, m, spawned)
    advance(game, m, 0.1)
    friendly_hit(game, m, blue[1])
    friendly_hit(game, m, blue[1])
    game.player.pawn.position = blue[0].position.copy()
    advance(game, m, 1)
    blue[0].parent.navigator.next_waypoint_idx = len(mission1.CIRCUIT_WAYPOINTS)
    advance(game, m, 1)
    assert m.ending is None

    # Four hits ground the player in the race; the earlier two do not count
    for _ in range(3):
        friendly_hit(game, m, blue[1])
        assert m.ending is None
    friendly_hit(game, m, blue[1])
    assert m.ending == "defeat"


def test_mission1_race_nagging_comes_from_the_ship_shot_and_a_teammate(game, spawned):
    m = start(game, mission1.mission1_mission)
    blue = finish_circuit(game, m, spawned)
    friendly_hit(game, m, blue[3])
    texts = spoken(game)
    assert any("Blue Four" in t and "Did Five just shoot me" in t for t in texts)
    # Not the leader, not the ship shot
    assert any(
        t.startswith(("Blue Two", "Blue Three")) and "without cheating" in t
        for t in texts
    )


@pytest.mark.parametrize("player_leads", [True, False])
def test_mission1_comments_on_who_leads_the_race(game, spawned, player_leads):
    m = start(game, mission1.mission1_mission)
    blue = finish_circuit(game, m, spawned)
    if player_leads:
        game.player.pawn.position = np.array(mission1.RACE_WAYPOINTS[1], dtype=float)
    else:
        blue[2].parent.navigator.next_waypoint_idx = 2  # past race waypoint 1
    advance(game, m, 0.1)

    player_line, (speaker, line) = mission1.RACE_GATE_LINES[1]
    if player_leads:
        speaker, line = player_line
    else:
        speaker = mission1.BLUE_NAMES[2]
    assert any(text == f"{speaker}: {line}" for text, _ in game.hud.chatter)


# ---------------------------------------------------------------------------
# Mission 2: Smugglers
# ---------------------------------------------------------------------------

AHEAD_OF_PLAYER = np.array([0.0, 500.0, 0.0])


def scan_now(game, m, pawn):
    """Hold pawn ahead of the player, targeted, until its scan completes."""
    pawn.position = game.player.pawn.position + AHEAD_OF_PLAYER
    game.player.pawn.target = pawn
    advance(game, m, 16)
    game.player.pawn.target = None


def reach_the_reveal(game, m, spawned):
    """Play mission 2 up to the smuggler's reveal; return its pawn."""
    advance(game, m, mission2.INTRO_DELAY_S + 2 * mission2.CONVOY_INTERVAL_S + 1)
    for spec in mission2.CONVOY:
        scan_now(game, m, live(game, spawned, spec.name)[0])
    advance(game, m, 15)
    dorn = live(game, spawned, "Dorn")[0]
    scan_now(game, m, dorn)
    advance(game, m, 0.5)
    return dorn


def test_mission2_is_registered():
    assert LEVELS["Mission 2: Smugglers"].mission is mission2.mission2_mission
    assert "Mission 3: Escort" in LEVELS


def test_mission2_player_takes_point_when_ordered_to_scan(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 5)
    assert any("take point" in text for text, _ in game.hud.chatter)
    blue = live(game, spawned, "blue")
    formation = blue[0].formation
    assert formation.ship_ids == [game.player.pawn.id, *(p.id for p in blue)]
    assert all(p.parent.navigator.waypoints == [] for p in blue)


def test_mission2_convoy_is_neutral_and_smuggler_waits_for_clear_scans(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 2 * mission2.CONVOY_INTERVAL_S + 1)
    transports = [live(game, spawned, spec.name)[0] for spec in mission2.CONVOY]
    assert all(t.team == 0 for t in transports)
    assert len(live(game, spawned, "blue")) == 2

    for pawn in transports[:2]:
        scan_now(game, m, pawn)
    advance(game, m, 30)
    assert not live(game, spawned, "Dorn")

    scan_now(game, m, transports[2])
    assert all(t.scan.result == "clear" for t in transports)
    advance(game, m, 15)
    assert len(live(game, spawned, "Dorn")) == 1


def test_mission2_reveal_turns_the_smuggler_and_spawns_ties_behind(game, spawned):
    m = start(game, mission2.mission2_mission)
    game.player.pawn.orientation = np.array([0.0, 0.0, 0.0, 1.0])
    dorn = reach_the_reveal(game, m, spawned)

    assert dorn.scan.result == "contraband"
    assert dorn.team == 2
    ties = live(game, spawned, "tie")
    assert len(ties) == 4
    expected = game.player.pawn.position - game.player.pawn.forward * 1000
    assert np.allclose(ties[0].position, expected)
    tie_bots = [b for b in spawned if b.name.startswith("tie_")]
    assert all(list(b.ini_orientation) == [0.0, 0.0, 0.0, 1.0] for b in tie_bots)
    blue_ids = {p.id for p in live(game, spawned, "blue")}
    assert all(blue_ids <= set(b.tactician.primary_target_ids) for b in tie_bots)
    assert game.end_level_calls == []


def test_mission2_victory_without_losses(game, spawned):
    m = start(game, mission2.mission2_mission)
    dorn = reach_the_reveal(game, m, spawned)
    kill_all(game, [dorn, *live(game, spawned, "tie")])
    advance(game, m, mission2.VICTORY_DELAY_S + 1 + LEVEL_END_DELAY_S)
    assert len(game.end_level_calls) == 1
    outcome, text = game.end_level_calls[0]
    assert outcome == "victory" and "no losses" in text
    assert game.objectives_at_end == {
        "Stay with Blue Leader on patrol": "complete",
        "Scan the transports": "complete",
        "Hold fire on civilians": "complete",
        "Keep Blue flight alive": "complete",
        "Scan the straggler": "complete",
        "Stop the gun-runner": "complete",
        "Destroy the TIEs": "complete",
    }


def test_mission2_victory_with_one_ally_lost(game, spawned):
    m = start(game, mission2.mission2_mission)
    dorn = reach_the_reveal(game, m, spawned)
    kill_all(game, live(game, spawned, "blue")[:1])
    kill_all(game, [dorn, *live(game, spawned, "tie")])
    advance(game, m, mission2.VICTORY_DELAY_S + 1 + LEVEL_END_DELAY_S)
    assert len(game.end_level_calls) == 1
    outcome, text = game.end_level_calls[0]
    assert outcome == "victory" and "lost a pilot" in text


def test_mission2_defeat_when_blue_flight_is_wiped(game, spawned):
    m = start(game, mission2.mission2_mission)
    reach_the_reveal(game, m, spawned)
    kill_all(game, live(game, spawned, "blue"))
    advance(game, m, 1 + LEVEL_END_DELAY_S)
    assert game.end_level_calls == [("defeat", "Blue flight has been wiped out.")]
    # Failed in the tally, though its rule comes after the ending's
    assert game.objectives_at_end["Keep Blue flight alive"] == "failed"


def test_mission2_defeat_when_a_civilian_is_destroyed(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 1)
    kill_all(
        game,
        live(game, spawned, "Aurek"),
        by=DamageSource.of(game.player.pawn, game),
    )
    advance(game, m, 1 + LEVEL_END_DELAY_S)
    assert [c[0] for c in game.end_level_calls] == ["defeat"]
    assert "civilian" in game.end_level_calls[0][1]
    assert game.objectives_at_end["Hold fire on civilians"] == "failed"


def test_mission2_warns_when_a_civilian_is_hit(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 1)
    player_hits(game, live(game, spawned, "Aurek")[0])
    advance(game, m, 0.1)
    assert any("cease fire" in text for text, _ in game.hud.chatter)
    assert game.end_level_calls == []


def crashes(pawn, damage=10.0):
    """pawn scraping an asteroid: no one's hit (see ship_into_terrain_pushback)."""
    pawn.last_hit_by = None
    pawn.last_hit_cause = "crash"
    pawn.health -= damage


def test_mission2_a_civilian_crashing_is_no_cease_fire(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 1)
    crashes(live(game, spawned, "Aurek")[0])
    advance(game, m, 1)
    assert not any("cease fire" in text for text, _ in game.hud.chatter)
    assert m.ending is None


def test_mission2_a_crash_after_the_warning_is_not_firing_again(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 1)
    aurek = live(game, spawned, "Aurek")[0]
    player_hits(game, aurek)
    advance(game, m, mission2.CEASE_FIRE_GRACE_S + 0.2)

    crashes(aurek)
    advance(game, m, 1 + LEVEL_END_DELAY_S)

    assert game.end_level_calls == []


def test_mission2_a_civilian_crashing_to_death_is_no_defeat(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 1)
    kill_all(game, live(game, spawned, "Aurek"))  # no one's kill: a crash
    advance(game, m, 1 + LEVEL_END_DELAY_S)
    assert game.end_level_calls == []


def test_mission2_defeat_when_an_unscanned_transport_exits(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 1)
    live(game, spawned, "Aurek")[0].position = np.array(mission2.EXIT_GATE, float)
    advance(game, m, mission2.DEFEAT_DELAY_S + 1 + LEVEL_END_DELAY_S)
    assert game.end_level_calls == [
        ("defeat", "An unscanned transport slipped through the patrol.")
    ]
    assert game.objectives_at_end["Scan the transports"] == "failed"


def player_hits(game, pawn, damage=10.0):
    """The player's shot landing on pawn."""
    pawn.last_hit_by = DamageSource.of(game.player.pawn, game)
    pawn.health -= damage


def test_mission2_patrol_is_an_objective_until_contact(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, 17)
    assert objective_states(m) == {"Stay with Blue Leader on patrol": "active"}
    assert not any("patrol" in text for text, _ in game.hud.messages + game.hud.hints)

    advance(game, m, mission2.INTRO_DELAY_S - 17 + 0.1)
    assert objective_states(m)["Stay with Blue Leader on patrol"] == "complete"


def test_mission2_firing_again_after_the_warning_grounds_the_player(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 1)
    aurek = live(game, spawned, "Aurek")[0]
    player_hits(game, aurek)
    advance(game, m, 0.1)
    assert any("cease fire" in text for text, _ in game.hud.chatter)

    # Shots still on their way when the order comes are forgiven...
    player_hits(game, aurek)
    advance(game, m, mission2.CEASE_FIRE_GRACE_S + 0.1)
    assert m.ending is None

    # ...but not a hit after that.
    player_hits(game, aurek)
    advance(game, m, 0.1 + LEVEL_END_DELAY_S)
    assert game.end_level_calls[-1][0] == "defeat"
    assert "kept firing on civilians" in game.end_level_calls[-1][1]
    assert game.objectives_at_end["Hold fire on civilians"] == "failed"


def test_mission2_someone_elses_hit_on_a_civilian_is_not_the_players(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 1)
    aurek = live(game, spawned, "Aurek")[0]
    player_hits(game, aurek)
    advance(game, m, mission2.CEASE_FIRE_GRACE_S + 0.2)

    aurek.last_hit_by = DamageSource.of(live(game, spawned, "blue")[0], game)
    aurek.health -= 10
    advance(game, m, 1)

    assert m.ending is None


def test_mission2_reveal_hints_at_laser_power(game, spawned):
    m = start(game, mission2.mission2_mission)
    reach_the_reveal(game, m, spawned)
    assert any("lasers" in text for text, _ in game.hud.hints)


def test_mission2_scanned_transport_may_exit(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 1)
    aurek = live(game, spawned, "Aurek")[0]
    scan_now(game, m, aurek)
    aurek.position = np.array(mission2.EXIT_GATE, float)
    advance(game, m, mission2.DEFEAT_DELAY_S + 1)
    assert game.end_level_calls == []


def test_mission2_defeat_when_the_smuggler_jumps_out(game, spawned):
    m = start(game, mission2.mission2_mission)
    dorn = reach_the_reveal(game, m, spawned)
    dorn.position = dorn.position + dorn.forward * mission2.ESCAPE_DISTANCE_M
    advance(game, m, 0.1)
    # At its jump point, it jumps out...
    assert dorn.parent.jump_outs == [None]
    assert game.end_level_calls == []
    # ...and only its departure loses the mission
    depart_all(game, [dorn])
    advance(game, m, mission2.DEFEAT_DELAY_S + 1 + LEVEL_END_DELAY_S)
    assert game.end_level_calls == [
        ("defeat", "The gun-runner escaped with its cargo.")
    ]
    assert game.objectives_at_end["Stop the gun-runner"] == "failed"


def test_mission2_killing_the_unscanned_smuggler_is_a_civilian_loss(game, spawned):
    m = start(game, mission2.mission2_mission)
    advance(game, m, mission2.INTRO_DELAY_S + 2 * mission2.CONVOY_INTERVAL_S + 1)
    for spec in mission2.CONVOY:
        scan_now(game, m, live(game, spawned, spec.name)[0])
    advance(game, m, 15)
    dorn = live(game, spawned, "Dorn")[0]

    kill_all(game, [dorn], by=DamageSource.of(game.player.pawn, game))
    advance(game, m, 1 + LEVEL_END_DELAY_S)

    assert game.end_level_calls == [
        ("defeat", "You destroyed a civilian transport. Your wings are grounded.")
    ]


def test_mission2_killing_the_revealed_smuggler_is_not_a_civilian_loss(game, spawned):
    m = start(game, mission2.mission2_mission)
    dorn = reach_the_reveal(game, m, spawned)
    kill_all(game, [dorn])
    advance(game, m, 1)
    assert game.end_level_calls == []


def test_free_flight_tour_goes_planet_moon_volcanic_ice_then_ring():
    from space_flight.game.levels import free_flight_level as ff
    from space_flight.scenes.scenes import SceneSolarSystem

    assert [b[0] for b in ff.TOUR_BODIES] == ["planet", "moon", "volcanic", "ice"]
    assert len(ff.TOUR) == 5
    assert ff.TOUR[4] == SceneSolarSystem.field_position(*ff.TOUR_RING)


@pytest.mark.parametrize("launch_ship, flown", [(None, "x-wing"), ("a-wing", "a-wing")])
def test_build_upfront_flies_the_launch_ship(monkeypatch, launch_ship, flown):
    built = {}
    monkeypatch.setattr(
        common, "Player", lambda **kwargs: built.setdefault("ship", kwargs["ship_type"])
    )
    monkeypatch.setattr(
        common,
        "scene_factory",
        lambda **kwargs: SimpleNamespace(build_upfront=lambda: None),
    )
    game = SimpleNamespace(launch=LaunchContext("Dev", ship_type=launch_ship))
    common.build_upfront(
        game, scene_name="debug", player_ship_type="x-wing", player_position=(0, 0, 0)
    )
    assert built["ship"] == flown


# ---------------------------------------------------------------------------
# Campaign hooks: missions 2 to 4 in the demo campaign
# ---------------------------------------------------------------------------


def start_campaign(game, body, mission_id, **state):
    """Start body as a demo-campaign mission, from a state with these fields."""
    session = CampaignSession(
        CampaignState(campaign_id="demo", difficulty="normal", **state),
        mission_id,
        "campaign",
    )
    mission = Mission(game, campaign=session)
    game.mission = mission
    mission.run(body)
    return mission


@pytest.mark.parametrize("lost", [0, 1])
def test_mission2_loyalty_needs_every_wingman_home(game, spawned, lost):
    m = start_campaign(game, mission2.mission2_mission, "m2")
    dorn = reach_the_reveal(game, m, spawned)
    kill_all(game, live(game, spawned, "blue")[:lost])
    kill_all(game, [dorn, *live(game, spawned, "tie")])
    advance(game, m, mission2.VICTORY_DELAY_S + 1 + LEVEL_END_DELAY_S)
    assert game.end_level_calls[0][0] == "victory"
    assert m.campaign.loyalty("rebels") == 1 - lost
    assert m.campaign.alive("Blue Leader") is not lost
    labels = [c.label for c in m.campaign.choices]
    assert ("Brought all of Blue flight home" in labels) is not lost


MISSION3_WAVES = ["second_wave", "third_wave", "fourth_wave", "hunters"]


def clear_mission3(game, m, spawned, waves=MISSION3_WAVES):
    """Play mission 3 until these enemy waves are down, the convoy alive."""
    advance(game, m, 19)
    kill_all(game, live(game, spawned, "first_wave"))
    advance(game, m, 20)
    for name in waves:
        kill_all(game, live(game, spawned, name))
    advance(game, m, mission3.ALL_CLEAR_VICTORY_DELAY_S + 1)


def test_mission3_standalone_asks_no_fork(game, spawned):
    m = start(game, mission3_mission)
    clear_mission3(game, m, spawned)
    advance(game, m, LEVEL_END_DELAY_S)
    assert not game.comms_prompt.is_open
    assert game.end_level_calls[-1][0] == "victory"


@pytest.mark.parametrize("pick, side", [(0, "hero"), (1, "villain"), (None, "hero")])
def test_mission3_fork_choice_sets_side(game, spawned, pick, side):
    """The picked answer sets the side; no answer in time stays hero."""
    m = start_campaign(game, mission3_mission, "m3")
    clear_mission3(game, m, spawned)
    assert game.comms_prompt.is_open
    assert game.end_level_calls == []
    if pick is None:
        advance(game, m, mission3.FORK_TIMEOUT_S)
    else:
        game.comms_prompt.pick(pick)
    advance(game, m, 1 + LEVEL_END_DELAY_S)
    assert m.campaign.flag("side") == side
    assert game.end_level_calls[-1][0] == "victory"
    assert any(c.key == "choice:fork" and c.value == side for c in m.campaign.choices)


def test_mission3_fork_reply_depends_on_loyalty_and_survivors(game, spawned):
    m = start_campaign(game, mission3_mission, "m3", loyalty={"rebels": 3})
    clear_mission3(game, m, spawned)
    assert any(t.startswith("Red Leader: ") for t in spoken(game)[-3:])

    bitter = FakeGame()
    m = start_campaign(bitter, mission3_mission, "m3", loyalty={"rebels": -2})
    advance(bitter, m, 4)
    kill_all(bitter, live(bitter, spawned, "escort")[:1])  # Red Leader
    clear_mission3(bitter, m, spawned)
    assert not any(t.startswith("Red Leader: ") for t in spoken(bitter)[-3:])
    assert any(t.startswith("Red Two: ") for t in spoken(bitter)[-3:])


@pytest.mark.parametrize("loyalty, hunters", [(-1, mission3.HUNTERS.size), (0, 0)])
def test_mission3_extra_wave_only_when_disloyal(game, spawned, loyalty, hunters):
    m = start_campaign(game, mission3_mission, "m3", loyalty={"rebels": loyalty})
    advance(game, m, 19)
    assert len(live(game, spawned, "hunters")) == hunters


def test_mission3_hunters_must_fall_before_the_all_clear(game, spawned):
    m = start_campaign(game, mission3_mission, "m3", loyalty={"rebels": -1})
    clear_mission3(game, m, spawned, MISSION3_WAVES[:-1])
    assert not game.comms_prompt.is_open
    kill_all(game, live(game, spawned, "hunters"))
    advance(game, m, mission3.ALL_CLEAR_VICTORY_DELAY_S + 1)
    assert game.comms_prompt.is_open


@pytest.mark.parametrize("already_dead", [False, True])
def test_mission3_escort_deaths_mark_npcs(game, spawned, already_dead):
    """A named wingman's death is logged once: a dead one flies unnamed."""
    npcs = {"Red Two": False} if already_dead else {}
    m = start_campaign(game, mission3_mission, "m3", npcs=npcs)
    advance(game, m, 4)
    kill_all(game, live(game, spawned, "escort")[1:2])
    advance(game, m, 0.1)
    assert m.campaign.alive("Red Two") is False
    logged = any(c.key == "npc:Red Two" for c in m.campaign.choices)
    assert logged is not already_dead


@pytest.mark.parametrize(
    "body, enemies, size",
    [
        ("mission4_hero_mission", "tie_hunters", 4),
        ("mission4_villain_mission", "red_squadron", 3),
    ],
)
def test_mission4_won_once_the_enemies_are_down(game, spawned, body, enemies, size):
    m = start_campaign(game, getattr(mission4, body), "m4")
    advance(game, m, 6)
    assert len(live(game, spawned, enemies)) == size
    kill_all(game, live(game, spawned, enemies))
    advance(game, m, mission4.VICTORY_DELAY_S + 1 + LEVEL_END_DELAY_S)
    assert game.end_level_calls[-1][0] == "victory"


def test_mission4_villain_red_leader_dies_for_good(game, spawned):
    m = start_campaign(game, mission4.mission4_villain_mission, "m4_villain")
    advance(game, m, 6)
    assert any(t.startswith("Red Leader: ") for t in spoken(game))
    kill_all(game, live(game, spawned, "red_squadron")[:1])
    advance(game, m, 0.1)
    assert m.campaign.alive("Red Leader") is False


def test_mission4_hero_dead_leader_hands_over_the_lead(game, spawned):
    m = start_campaign(
        game,
        mission4.mission4_hero_mission,
        "m4_hero",
        npcs={"Red Leader": False},
    )
    advance(game, m, 1)
    assert spoken(game)[0].startswith("Red Two: ")
