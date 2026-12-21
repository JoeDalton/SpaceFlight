"""The demo campaign and its presets."""

from dataclasses import asdict

import pytest

from space_flight.campaign import CAMPAIGNS
from space_flight.campaign.demo import DEMO, PRESETS, build_slot
from space_flight.campaign.rules import commit_victory, new_slot
from space_flight.campaign.session import allowed_ships
from space_flight.campaign.state import SaveSlot
from space_flight.game.levels import LEVELS


def test_demo_is_registered_and_its_levels_exist():
    assert CAMPAIGNS["demo"] is DEMO
    for mission in DEMO.missions:
        assert mission.level_key in LEVELS
        assert mission.allowed_ships


def win(slot, mission_id, **flags):
    result = slot.current.copy()
    result.flags.update(flags)
    commit_victory(slot, DEMO, mission_id, result, [])


@pytest.mark.parametrize("side", ["hero", "villain"])
def test_demo_fork_routes(side):
    slot = new_slot(DEMO, "Pilot", "normal")
    for mission_id in ["m1", "m2"]:
        assert [m.id for m in DEMO.next_missions(slot.current)] == [mission_id]
        win(slot, mission_id)
    assert [m.id for m in DEMO.next_missions(slot.current)] == ["m3"]
    win(slot, "m3", side=side)
    assert [m.id for m in DEMO.next_missions(slot.current)] == [f"m4_{side}"]
    win(slot, f"m4_{side}")
    assert slot.current.status == "finished"


def test_demo_unlocks():
    slot = new_slot(DEMO, "Pilot", "normal")
    assert slot.current.unlocked_ships == ["x-wing"]
    win(slot, "m1")
    win(slot, "m2")
    assert "a-wing" in slot.current.unlocked_ships
    hero = slot.current.copy()
    win(slot, "m3", side="villain")
    assert "tie-interceptor" in slot.current.unlocked_ships
    assert "y-wing" not in slot.current.unlocked_ships
    assert "tie-interceptor" not in hero.unlocked_ships


def test_each_mission_can_be_flown_when_reached():
    """Its allowed ships include one unlocked by the time it is next."""
    for side in ["hero", "villain"]:
        slot = new_slot(DEMO, "Pilot", "normal")
        while DEMO.next_missions(slot.current):
            [mission] = DEMO.next_missions(slot.current)
            assert allowed_ships("campaign", slot, mission), mission.id
            win(slot, mission.id, side=side)


@pytest.mark.parametrize("preset", sorted(PRESETS))
def test_every_preset_builds_and_round_trips(preset):
    slot = build_slot(preset)
    assert SaveSlot.from_dict(asdict(slot)) == slot
    assert slot.current.campaign_id == "demo"


def test_build_slot_at_m3_has_two_checkpoints():
    slot = build_slot(at="m3")
    assert [c.mission_id for c in slot.history] == ["m1", "m2"]
    assert [m.id for m in DEMO.next_missions(slot.current)] == ["m3"]


def test_build_slot_overrides():
    slot = build_slot(
        "before_fork_bitter",
        flags={"spared": True},
        loyalty={"rebels": 5},
        npcs={"Red Leader": False, "Red Two": True},
        difficulty="hard",
        name="Test pilot",
    )
    state = slot.current
    assert state.flags["spared"] is True
    assert state.loyalty["rebels"] == 5
    assert state.npcs == {"Red Leader": False, "Red Two": True}  # over the preset
    assert state.difficulty == "hard"
    assert slot.display_name == "Test pilot"


def test_build_slot_after_fork_follows_the_side():
    slot = build_slot("after_fork_villain")
    assert [m.id for m in DEMO.next_missions(slot.current)] == ["m4_villain"]
    assert "tie-interceptor" in slot.current.unlocked_ships


def test_build_slot_unreachable_mission_is_refused():
    with pytest.raises(ValueError):
        build_slot(at="m4_hero")  # no side flag: the fork never leads there


def test_make_slot_fixture_saves(make_slot, saves):
    slot = make_slot(at="m2")
    assert (saves / f"{slot.slot_id}.json").exists()
