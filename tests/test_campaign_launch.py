"""Launch contexts and settling a mission's outcome into the save."""

import pytest

from space_flight.campaign.rules import (
    Campaign,
    CampaignMission,
    commit_victory,
    new_slot,
)
from space_flight.campaign.session import (
    allowed_ships,
    mission_launch,
    settle_launch,
    standalone_launch,
)
from space_flight.campaign.state import load_slot, save_slot

CAMPAIGN = Campaign(
    id="test",
    title="Test",
    missions=(
        CampaignMission("a", "Level A", "A", ("x-wing", "a-wing")),
        CampaignMission("b", "Level B", "B", ("x-wing",)),
        CampaignMission("c", "Level C", "C", ("x-wing",)),
    ),
    starting_ships=("x-wing", "y-wing"),
)


@pytest.fixture
def slot(saves):
    def make(difficulty="normal", won=()):
        slot = new_slot(CAMPAIGN, "Pilot", difficulty)
        for mission_id in won:
            commit_victory(slot, CAMPAIGN, mission_id, slot.current.copy(), [])
        save_slot(slot)
        return slot

    return make


def file_bytes(saves, slot):
    return (saves / f"{slot.slot_id}.json").read_bytes()


def test_campaign_launch_starts_from_current_state(slot, saves):
    s = slot(won=["a"])
    launch = mission_launch(s, CAMPAIGN, "b", "x-wing", "campaign")
    assert launch.level_key == "Level B"
    assert launch.ship_type == "x-wing"
    assert launch.mode == "campaign"
    assert launch.mission_id == "b"
    assert launch.session.mode == "campaign"
    assert launch.session.mission_id == "b"
    assert launch.session.working == s.current


def test_victory_commits_and_saves(slot, saves):
    s = slot()
    launch = mission_launch(s, CAMPAIGN, "a", "x-wing", "campaign")
    launch.session.set_flag("spared", True, "Spared")
    settle_launch(launch, "victory")
    on_disk = load_slot(s.slot_id)
    assert on_disk.current.completed_missions == ["a"]
    assert on_disk.current.flags["spared"] is True
    assert on_disk.history[0].choices[0].label == "Spared"


@pytest.mark.parametrize("outcome", ["defeat", "death", None])
def test_lost_or_abandoned_mission_leaves_file_unchanged(slot, saves, outcome):
    """Normal difficulty; None is a mission left before its end."""
    s = slot()
    before = file_bytes(saves, s)
    launch = mission_launch(s, CAMPAIGN, "a", "x-wing", "campaign")
    launch.session.set_flag("spared", True)
    launch.session.kill_npc("Red 2")
    if outcome:
        settle_launch(launch, outcome)
    assert file_bytes(saves, s) == before
    assert load_slot(s.slot_id).current == s.current


def test_replay_victory_changes_nothing(slot, saves):
    s = slot(difficulty="easy", won=["a", "b"])
    before = file_bytes(saves, s)
    launch = mission_launch(s, CAMPAIGN, "a", "a-wing", "replay")
    assert launch.mode == "replay"
    assert launch.session.working == s.history[0].state_before
    launch.session.set_flag("x", 1)
    settle_launch(launch, "victory")
    assert file_bytes(saves, s) == before


def test_standalone_settle_changes_nothing(slot, saves):
    s = slot()
    before = file_bytes(saves, s)
    settle_launch(standalone_launch("Free Flight"), "victory")
    assert file_bytes(saves, s) == before


def test_hard_death_marks_failed_and_retry_is_replay(slot, saves):
    s = slot(difficulty="hard", won=["a"])
    launch = mission_launch(s, CAMPAIGN, "b", "x-wing", "campaign")
    launch.session.set_flag("x", 1)
    settle_launch(launch, "death")
    assert load_slot(s.slot_id).current.status == "failed"
    retry = launch.retry()
    assert retry.mode == "replay"
    assert retry.session.mode == "replay"
    assert retry.session.working.flags == {}
    assert retry.session.working.completed_missions == ["a"]
    before = file_bytes(saves, s)
    settle_launch(retry, "victory")
    assert file_bytes(saves, s) == before


def test_retry_in_campaign_gets_fresh_session(slot, saves):
    s = slot()
    launch = mission_launch(s, CAMPAIGN, "a", "x-wing", "campaign")
    launch.session.set_flag("x", 1)
    settle_launch(launch, "defeat")
    retry = launch.retry()
    assert retry.mode == "campaign"
    assert retry.ship_type == "x-wing"
    assert retry.session is not launch.session
    assert "x" not in retry.session.working.flags


def test_retry_replay_and_standalone(slot, saves):
    s = slot(won=["a"])
    replay = mission_launch(s, CAMPAIGN, "a", "y-wing", "replay")
    replay.session.set_flag("x", 1)
    again = replay.retry()
    assert again.mode == "replay" and "x" not in again.session.working.flags
    alone = standalone_launch("Free Flight")
    assert alone.retry().level_key == "Free Flight"
    assert alone.retry().session is not alone.session


def test_allowed_ships_campaign_vs_replay(slot, saves):
    s = slot()
    mission = CAMPAIGN.mission("a")
    assert allowed_ships("campaign", s, mission) == ["x-wing"]
    assert allowed_ships("replay", s, mission) == ["x-wing", "y-wing"]


@pytest.mark.parametrize("difficulty", ["easy", "normal", "hard"])
def test_retry_after_victory_is_replay(slot, saves, difficulty):
    """Winning again must not commit twice; losing again must not fail a won
    mission (Hard)."""
    s = slot(difficulty=difficulty)
    launch = mission_launch(s, CAMPAIGN, "a", "x-wing", "campaign")
    settle_launch(launch, "victory")
    after_win = file_bytes(saves, s)
    retry = launch.retry()
    assert retry.mode == "replay"
    settle_launch(retry, "victory")
    settle_launch(retry.retry(), "death")
    assert file_bytes(saves, s) == after_win
