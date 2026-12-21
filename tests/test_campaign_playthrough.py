"""
A whole demo campaign, both branches, through the real launch / settle /
save path (no engine): each mission is "won" by settling its launch.
"""

import pytest

from space_flight.campaign.demo import DEMO
from space_flight.campaign.rules import new_slot
from space_flight.campaign.session import allowed_ships, mission_launch, settle_launch
from space_flight.campaign.state import load_slot, save_slot


@pytest.mark.parametrize("side", ["hero", "villain"])
def test_full_playthrough_both_branches(saves, side):
    slot = new_slot(DEMO, "Pilot", "normal")
    save_slot(slot)
    played = []
    while True:
        slot = load_slot(slot.slot_id)
        upcoming = DEMO.next_missions(slot.current)
        if not upcoming:
            break
        [mission] = upcoming
        ship = allowed_ships("campaign", slot, mission)[0]
        launch = mission_launch(slot, DEMO, mission.id, ship, "campaign")
        if mission.id == "m3":
            launch.session.record_choice("choice:fork", side, side)
            launch.session.set_flag("side", side)
        settle_launch(launch, "victory")
        played.append(mission.id)
        assert load_slot(slot.slot_id).current.completed_missions == played

    other = "villain" if side == "hero" else "hero"
    assert played == ["m1", "m2", "m3", f"m4_{side}"]
    assert f"m4_{other}" not in played
    final = load_slot(slot.slot_id)
    assert final.current.status == "finished"
    assert [c.mission_id for c in final.history] == played


def test_a_lost_mission_is_retried_until_won(saves):
    slot = new_slot(DEMO, "Pilot", "normal")
    save_slot(slot)
    launch = mission_launch(slot, DEMO, "m1", "x-wing", "campaign")
    settle_launch(launch, "death")
    retry = launch.retry()
    settle_launch(retry, "defeat")
    settle_launch(retry.retry(), "victory")
    assert load_slot(slot.slot_id).current.completed_missions == ["m1"]
