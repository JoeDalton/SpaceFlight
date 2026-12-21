"""Campaign graph and difficulty rules (commit, failure, rewind, replay)."""

import pytest

from space_flight.campaign.rules import (
    Campaign,
    CampaignMission,
    RewindNotAllowed,
    commit_victory,
    new_slot,
    record_failure,
    replay_state,
    replayable_missions,
    rewind,
    rewind_targets,
)
from space_flight.campaign.state import ChoiceRecord


def _unlock_y_wing(state):
    state.unlock("y-wing")


CAMPAIGN = Campaign(
    id="test",
    title="Test campaign",
    missions=(
        CampaignMission("a", "Level A", "A", ("x-wing",)),
        CampaignMission("b", "Level B", "B", ("x-wing",), on_success=_unlock_y_wing),
        CampaignMission(
            "c_hero",
            "Level C hero",
            "C hero",
            ("x-wing", "y-wing"),
            available=lambda s: s.flags.get("side") == "hero",
        ),
        CampaignMission(
            "c_villain",
            "Level C villain",
            "C villain",
            ("x-wing",),
            available=lambda s: s.flags.get("side") == "villain",
        ),
    ),
    starting_ships=("x-wing",),
)


def play(slot, mission_id, **flags):
    """Win mission_id with flags set during it."""
    result = slot.current.copy()
    result.flags.update(flags)
    choices = [ChoiceRecord(mission_id, f"flag:{k}", v, k) for k, v in flags.items()]
    commit_victory(slot, CAMPAIGN, mission_id, result, choices)


def slot_after(*won, difficulty="normal"):
    """A new slot with these missions won, in order."""
    slot = new_slot(CAMPAIGN, "Pilot", difficulty)
    for mission_id in won:
        play(slot, mission_id)
    return slot


def next_ids(slot):
    return [m.id for m in CAMPAIGN.next_missions(slot.current)]


def test_new_slot_starts_fresh():
    slot = slot_after()
    assert slot.display_name == "Pilot"
    assert slot.current.campaign_id == "test"
    assert slot.current.difficulty == "normal"
    assert slot.current.unlocked_ships == ["x-wing"]
    assert slot.history == []
    assert slot.slot_id.startswith("pilot-")


def test_mission_lookup():
    assert CAMPAIGN.mission("b").title == "B"
    with pytest.raises(KeyError):
        CAMPAIGN.mission("nope")


@pytest.mark.parametrize("side", ["hero", "villain"])
def test_next_missions_follows_fork(side):
    slot = slot_after()
    assert next_ids(slot) == ["a"]
    play(slot, "a")
    assert next_ids(slot) == ["b"]  # neither side yet
    play(slot, "b", side=side)
    assert next_ids(slot) == [f"c_{side}"]
    assert slot.current.status == "active"
    play(slot, f"c_{side}")
    assert slot.current.status == "finished"


def test_commit_victory_appends_checkpoint_and_unlocks():
    slot = slot_after("a")
    slot.updated_utc = "2000-01-01T00:00:00+00:00"
    play(slot, "b", spared=True)
    assert slot.updated_utc > "2000-01-01T00:00:00+00:00"
    assert [c.mission_id for c in slot.history] == ["a", "b"]
    assert "y-wing" in slot.current.unlocked_ships
    assert "y-wing" not in slot.history[1].state_before.unlocked_ships
    assert slot.history[1].state_before.completed_missions == ["a"]
    assert slot.history[1].choices == [ChoiceRecord("b", "flag:spared", True, "spared")]
    assert slot.current.completed_missions == ["a", "b"]
    assert slot.current.flags["spared"] is True


def test_commit_victory_refuses_a_mission_already_won():
    slot = slot_after("a")
    with pytest.raises(ValueError):
        play(slot, "a")
    assert slot.current.completed_missions == ["a"]
    assert len(slot.history) == 1


def test_rewind_easy_truncates():
    slot = slot_after("a", "b", difficulty="easy")
    assert rewind_targets(slot) == [0, 1]
    rewind(slot, 0)
    assert slot.history == []
    assert slot.current.completed_missions == []
    assert "y-wing" not in slot.current.unlocked_ships


def test_rewind_easy_to_middle_keeps_earlier_history():
    slot = slot_after("a", difficulty="easy")
    play(slot, "b", side="hero")
    before_b = slot.history[1].state_before
    rewind(slot, 1)
    assert [c.mission_id for c in slot.history] == ["a"]
    assert slot.current.completed_missions == ["a"]
    assert "side" not in slot.current.flags
    slot.current.flags["later"] = 1  # the result is independent of history
    assert "later" not in before_b.flags


@pytest.mark.parametrize(
    "difficulty, index, targets",
    [("normal", 0, []), ("hard", 0, []), ("easy", 5, [0])],
)
def test_rewind_refused_below_easy_or_out_of_range(difficulty, index, targets):
    slot = slot_after("a", difficulty=difficulty)
    assert rewind_targets(slot) == targets
    with pytest.raises(RewindNotAllowed):
        rewind(slot, index)


@pytest.mark.parametrize("difficulty", ["easy", "normal", "hard"])
def test_failure_fails_the_campaign_only_on_hard(difficulty):
    slot = slot_after("a", difficulty=difficulty)
    before = slot.current.copy()
    record_failure(slot)
    if difficulty == "hard":
        assert slot.current.status == "failed"
        assert slot.current.completed_missions == ["a"]
        assert next_ids(slot) == []
    else:
        assert slot.current == before


def test_replay_state_is_state_before_first_play():
    slot = slot_after("a", difficulty="easy")
    play(slot, "b", side="hero")
    assert replayable_missions(slot) == ["a", "b"]
    state = replay_state(slot, "b")
    assert state == slot.history[1].state_before
    state.flags["x"] = 1
    assert "x" not in slot.history[1].state_before.flags
    assert replay_state(slot, "c_hero") == slot.current  # never won
