"""
The campaign menus (save slots, campaign hub, ship select) and the level-end
screen's campaign buttons, on the session app's real widgets. Navigation
between states goes to a stand-in state manager.
"""

from unittest.mock import MagicMock

import pytest

from space_flight.campaign.demo import DEMO
from space_flight.campaign.session import (
    mission_launch,
    settle_launch,
    standalone_launch,
)
from space_flight.campaign.state import list_slots, load_slot
from space_flight.menus.campaign_menu_state import CampaignMenuState
from space_flight.menus.campaign_slots_menu_state import CampaignSlotsMenuState
from space_flight.menus.level_end_state import LevelEndState
from space_flight.menus.main_menu_state import MainMenuState


@pytest.fixture
def app(spaceflight_app, monkeypatch):
    """The session app, its state manager replaced by a recording stand-in."""
    manager = MagicMock()
    for name in (
        "GAME_STATE",
        "MAIN_MENU_STATE",
        "CAMPAIGN_SLOTS_MENU_STATE",
        "CAMPAIGN_MENU_STATE",
    ):
        setattr(manager, name, name)
    monkeypatch.setattr(spaceflight_app, "state_manager", manager)
    monkeypatch.setattr(spaceflight_app, "launch_context", None, raising=False)
    return spaceflight_app


@pytest.fixture
def screen():
    """Enter a screen; exit it after the test."""
    entered = []

    def enter(state):
        state.enter()
        entered.append(state)
        return state

    yield enter
    for state in entered:
        state.exit()


def texts(state):
    return [row.text for row in state.rows()]


def press(state, prefix):
    """Run the command of the one row whose text starts with prefix."""
    [row] = [row for row in state.rows() if row.text.startswith(prefix)]
    row.command()


# ---------------------------------------------------------------------------
# Main menu
# ---------------------------------------------------------------------------


def test_main_menu_starts_with_the_campaign(app, screen, saves):
    menu = screen(MainMenuState(app))
    labels = [button.button["text"] for button in menu.buttons]
    assert labels == ["Campaign", "Levels", "Settings", "Quit Game"]


# ---------------------------------------------------------------------------
# Save slots
# ---------------------------------------------------------------------------


def test_slots_create_continue_delete(app, screen, saves):
    menu = screen(CampaignSlotsMenuState(app))
    assert any(text.startswith("New campaign") for text in texts(menu))

    slot_id = menu.create("Red Seven", "easy")
    [(listed_id, slot)] = list_slots()
    assert listed_id == slot_id and slot.current.difficulty == "easy"
    app.state_manager.replace.assert_called_with("CAMPAIGN_MENU_STATE", slot_id=slot_id)
    menu.refresh()
    assert any("Red Seven" in text for text in texts(menu))

    menu.continue_slot(slot_id)
    app.state_manager.replace.assert_called_with("CAMPAIGN_MENU_STATE", slot_id=slot_id)

    menu.delete(slot_id)
    assert list_slots() == []


def test_slots_new_campaign_asks_the_difficulty(app, screen, saves):
    menu = screen(CampaignSlotsMenuState(app))
    press(menu, "New campaign")
    assert [t.split(" ")[0] for t in texts(menu)] == ["Easy", "Normal", "Hard"]
    press(menu, "Hard")
    [(_, slot)] = list_slots()
    assert slot.current.difficulty == "hard"


def test_incompatible_slot_only_deletable(app, screen, saves):
    saves.mkdir()
    (saves / "old-000000.json").write_text("{not json")
    menu = screen(CampaignSlotsMenuState(app))
    [row] = [row for row in menu.rows() if "incompatible" in row.text]
    row.command()  # arms the delete
    assert (saves / "old-000000.json").exists()
    app.state_manager.replace.assert_not_called()
    [row] = [row for row in menu.rows() if "incompatible" in row.text]
    assert row.text.startswith("Delete")
    row.command()  # confirms it
    assert not (saves / "old-000000.json").exists()


# ---------------------------------------------------------------------------
# Campaign hub, and its ship view
# ---------------------------------------------------------------------------


@pytest.fixture
def hub(app, screen, make_slot, saves):
    """Open the campaign hub on a new save made by make_slot(**kwargs)."""

    def open_hub(**kwargs):
        slot = make_slot(**kwargs)
        return slot, screen(CampaignMenuState(app, slot_id=slot.slot_id))

    return open_hub


def launched(app):
    launch = app.launch_context
    return launch.mode, launch.mission_id, launch.ship_type, launch.level_key


@pytest.mark.parametrize(
    "at, presses, expected",
    [
        # only the x-wing may fly m2: no ship view
        (
            "m2",
            ["Next: Smugglers"],
            ("campaign", "m2", "x-wing", "Mission 2: Smugglers"),
        ),
        (
            "m3",
            ["Next: Escort", "a-wing"],
            ("campaign", "m3", "a-wing", "Mission 3: Escort"),
        ),
    ],
)
def test_campaign_menu_launches_the_next_mission(app, hub, at, presses, expected):
    _, menu = hub(at=at, difficulty="normal")
    assert "Replay: Rookies" in texts(menu)
    for prefix in presses:
        press(menu, prefix)
    assert launched(app) == expected
    app.state_manager.clear.assert_called_once()
    app.state_manager.replace.assert_called_with("GAME_STATE")


def test_campaign_menu_hides_rewind_on_normal(hub):
    _, menu = hub(at="m3", difficulty="normal")
    assert not any(text.startswith("Rewind") for text in texts(menu))


def test_campaign_menu_rewind_easy_truncates_and_saves(hub):
    slot, menu = hub(at="m3", difficulty="easy")
    assert [t for t in texts(menu) if t.startswith("Rewind")] == [
        "Rewind to: Rookies",
        "Rewind to: Smugglers",
    ]
    press(menu, "Rewind to: Smugglers")  # arms
    assert load_slot(slot.slot_id).current.completed_missions == ["m1", "m2"]
    assert "Rewind to: Rookies" in texts(menu)  # only the pressed row is armed
    press(menu, "Confirm rewind to Smugglers")  # confirms
    assert load_slot(slot.slot_id).current.completed_missions == ["m1"]
    assert "Next: Smugglers" in texts(menu)


def test_arming_another_confirm_row_disarms_the_first(hub):
    slot, menu = hub(at="m3", difficulty="easy")
    press(menu, "Rewind to: Smugglers")
    press(menu, "Delete this campaign")
    assert "Rewind to: Smugglers" in texts(menu)
    assert "Confirm delete" in texts(menu)
    press(menu, "Rewind to: Smugglers")  # arms again, does not rewind
    assert load_slot(slot.slot_id).current.completed_missions == ["m1", "m2"]
    assert "Delete this campaign" in texts(menu)


def test_campaign_menu_recaps_the_choices(app, screen, make_slot, saves):
    slot = make_slot(at="m3")
    launch = mission_launch(slot, DEMO, "m3", "a-wing", "campaign")
    launch.session.record_choice("choice:fork", "hero", "Cut the transmission")
    settle_launch(launch, "victory")
    menu = screen(CampaignMenuState(app, slot_id=slot.slot_id))
    assert "Cut the transmission" in menu.info()


def test_campaign_menu_failed_campaign(app, screen, make_slot, saves):
    slot = make_slot(at="m2", difficulty="hard")
    settle_launch(mission_launch(slot, DEMO, "m2", "x-wing", "campaign"), "death")
    menu = screen(CampaignMenuState(app, slot_id=slot.slot_id))
    assert not any(text.startswith("Next") for text in texts(menu))
    assert "Replay: Rookies" in texts(menu)
    assert "failed" in menu.info().lower()


def test_campaign_menu_delete_needs_confirming(app, hub):
    _, menu = hub()
    press(menu, "Delete this campaign")
    assert list_slots()
    press(menu, "Confirm delete")
    assert list_slots() == []
    app.state_manager.replace.assert_called_with("CAMPAIGN_SLOTS_MENU_STATE")


def test_campaign_menu_delete_confirms_with_the_pad(hub):
    """The second press lands on the armed row, not back on the first one."""
    _, menu = hub()
    navigator = menu.menu_navigator
    navigator.confirm()  # shows the focus on the first row
    for _ in range(texts(menu).index("Delete this campaign")):
        navigator.move(0, 1)
    navigator.confirm()
    assert list_slots()
    menu.menu_navigator.confirm()  # rebuilt by the refresh
    assert list_slots() == []


def test_ship_view_campaign_vs_replay_lists(app, hub):
    _, menu = hub(at="m3")  # x-wing and a-wing unlocked
    press(menu, "Next: Escort")  # allows both
    assert menu.title() == "Fly: Escort"
    assert texts(menu) == ["a-wing", "x-wing"]
    menu.back()
    press(menu, "Replay: Rookies")  # x-wing only in campaign, any unlocked ship here
    assert menu.title() == "Replay: Rookies"
    assert texts(menu) == ["a-wing", "x-wing"]
    app.state_manager.replace.assert_not_called()


def test_ship_view_back_returns_to_the_hub(app, hub):
    _, menu = hub(at="m3")
    press(menu, "Next: Escort")
    menu.back()
    assert "Next: Escort" in texts(menu)
    app.state_manager.replace.assert_not_called()
    menu.back()  # the hub's own back: to the saves
    app.state_manager.replace.assert_called_with("CAMPAIGN_SLOTS_MENU_STATE")


# ---------------------------------------------------------------------------
# Level end
# ---------------------------------------------------------------------------


def make_launch(mode, make_slot, difficulty="normal"):
    if mode == "standalone":
        return standalone_launch("Dev")
    slot = make_slot(at="m2", difficulty=difficulty)
    mission = "m2" if mode == "campaign" else "m1"
    return mission_launch(slot, DEMO, mission, "x-wing", mode)


def end_buttons(state):
    return [button.button["text"] for button in state.buttons]


@pytest.mark.parametrize("outcome", ["victory", "defeat", "death"])
@pytest.mark.parametrize("mode", ["standalone", "campaign", "replay"])
def test_level_end_always_offers_retry(app, screen, make_slot, saves, outcome, mode):
    launch = make_launch(mode, make_slot)
    end = screen(LevelEndState(app, outcome=outcome, launch=launch))
    assert end_buttons(end)[0] == "Retry"
    end.retry()
    assert app.launch_context.level_key == launch.level_key
    assert app.launch_context is not launch
    app.state_manager.clear.assert_called_once()
    app.state_manager.replace.assert_called_with("GAME_STATE")


@pytest.mark.parametrize("mode", ["standalone", "campaign", "replay"])
def test_level_end_back_to_campaign_only_in_campaign_modes(
    app, screen, make_slot, saves, mode
):
    launch = make_launch(mode, make_slot)
    end = screen(LevelEndState(app, outcome="victory", launch=launch))
    assert ("Back to campaign" in end_buttons(end)) == (mode != "standalone")
    if mode != "standalone":
        end.back_to_campaign()
        app.state_manager.replace.assert_called_with(
            "CAMPAIGN_MENU_STATE", slot_id=launch.slot.slot_id
        )


def test_level_end_without_launch_retries_the_current_one(app, screen, saves):
    current = standalone_launch("Dev")
    app.launch_context = current
    end = screen(LevelEndState(app, outcome="death"))
    end.retry()
    assert app.launch_context.level_key == "Dev"
    assert app.launch_context is not current


@pytest.mark.parametrize(
    "difficulty, outcome, title",
    [("hard", "death", "Campaign failed"), ("normal", "defeat", "Defeat")],
)
def test_level_end_title(app, screen, make_slot, saves, difficulty, outcome, title):
    """Losing on Hard fails the campaign; elsewhere the outcome is the title."""
    launch = make_launch("campaign", make_slot, difficulty=difficulty)
    settle_launch(launch, outcome)
    end = screen(LevelEndState(app, outcome=outcome, launch=launch))
    assert end.text_label["text"] == title
