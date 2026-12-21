"""Campaign state dataclasses and save files."""

import json
import os
from dataclasses import asdict

import pytest

from space_flight.campaign.state import (
    SCHEMA_VERSION,
    CampaignState,
    Checkpoint,
    ChoiceRecord,
    IncompatibleSaveError,
    SaveSlot,
    delete_slot,
    list_slots,
    load_slot,
    new_slot_id,
    save_slot,
)


def make_state() -> CampaignState:
    return CampaignState(
        campaign_id="demo",
        difficulty="easy",
        flags={"spared": True, "count": 2, "side": "hero"},
        loyalty={"rebels": 3},
        npcs={"Red 2": False, "Red 3": True},
        unlocked_ships=["a-wing", "x-wing"],
        completed_missions=["m1"],
    )


def make_slot(slot_id="pilot-abc123", updated="2026-12-10T10:00:00+00:00"):
    before = make_state()
    before.completed_missions = []
    return SaveSlot(
        slot_id=slot_id,
        display_name="Pilot",
        created_utc="2026-12-10T09:00:00+00:00",
        updated_utc=updated,
        current=make_state(),
        history=[
            Checkpoint(
                mission_id="m1",
                state_before=before,
                choices=[ChoiceRecord("m1", "flag:spared", True, "Spared the convoy")],
            )
        ],
    )


def test_state_round_trip():
    state = make_state()
    assert CampaignState(**asdict(state)) == state


def test_asdict_is_json():
    data = asdict(make_state())
    assert json.loads(json.dumps(data)) == data


def test_unlock_keeps_ships_sorted_and_once():
    state = make_state()
    state.unlock("y-wing", "a-wing", "b-wing")
    assert state.unlocked_ships == ["a-wing", "b-wing", "x-wing", "y-wing"]


def test_copy_is_deep():
    state = make_state()
    clone = state.copy()
    clone.npcs["Red 2"] = True
    clone.flags["new"] = 1
    clone.unlocked_ships.append("y-wing")
    assert state.npcs["Red 2"] is False
    assert "new" not in state.flags
    assert "y-wing" not in state.unlocked_ships


def test_slot_dict_round_trip():
    slot = make_slot()
    assert SaveSlot.from_dict(asdict(slot)) == slot


def test_save_load_round_trip(saves):
    """Saving makes the folder, and saving again leaves one file."""
    slot = make_slot()
    assert not saves.exists()
    path = save_slot(slot)
    assert path == saves / f"{slot.slot_id}.json"
    assert load_slot(slot.slot_id) == slot
    save_slot(slot)
    assert sorted(os.listdir(saves)) == [path.name]


def test_version_mismatch_is_incompatible(saves):
    slot = make_slot()
    path = save_slot(slot)
    data = json.loads(path.read_text())
    data["schema_version"] = SCHEMA_VERSION - 1
    path.write_text(json.dumps(data))
    with pytest.raises(IncompatibleSaveError):
        load_slot(slot.slot_id)
    assert list_slots() == [(slot.slot_id, None)]


def test_corrupt_json_is_incompatible(saves):
    saves.mkdir()
    (saves / "broken-000000.json").write_text("{not json")
    with pytest.raises(IncompatibleSaveError):
        load_slot("broken-000000")
    assert list_slots() == [("broken-000000", None)]


def test_list_slots_most_recent_first_then_delete(saves):
    assert list_slots() == []  # no folder yet
    old = make_slot("old-000001", "2026-12-01T00:00:00+00:00")
    new = make_slot("new-000002", "2026-12-09T00:00:00+00:00")
    save_slot(old)
    save_slot(new)
    assert list_slots() == [(new.slot_id, new), (old.slot_id, old)]
    delete_slot(new.slot_id)
    assert list_slots() == [(old.slot_id, old)]


def test_new_slot_id_is_slug_plus_hex():
    slot_id = new_slot_id("Red Seven's run!")
    slug, suffix = slot_id.rsplit("-", 1)
    assert slug == "red-seven-s-run"
    assert len(suffix) == 6 and int(suffix, 16) >= 0
    assert new_slot_id("x") != new_slot_id("x")
