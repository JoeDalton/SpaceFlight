"""The per-mission campaign session: a working copy plus a choice log."""

from space_flight.campaign.session import CampaignSession
from space_flight.campaign.state import CampaignState, ChoiceRecord


def make_state():
    return CampaignState(
        campaign_id="demo",
        difficulty="normal",
        flags={"side": "hero"},
        loyalty={"rebels": 2},
        npcs={"Red 2": True},
        unlocked_ships=["x-wing"],
    )


def test_writes_do_not_touch_source_state():
    state = make_state()
    session = CampaignSession(state, "m2", "campaign")
    session.set_flag("spared", True)
    session.add_loyalty("rebels", 3)
    session.kill_npc("Red 2")
    assert state == make_state()
    assert session.working.flags["spared"] is True
    assert session.loyalty("rebels") == 5
    assert session.working.npcs["Red 2"] is False


def test_reads():
    session = CampaignSession(make_state(), "m2", "campaign")
    assert session.flag("side") == "hero"
    assert session.flag("missing") is None
    assert session.flag("missing", 7) == 7
    assert session.loyalty("empire") == 0


def test_labelled_writes_are_logged():
    session = CampaignSession(make_state(), "m2", "campaign")
    session.set_flag("spared", True, "Spared the convoy")
    session.set_flag("quiet", 1)
    session.add_loyalty("rebels", -1, "Shot a rebel")
    session.kill_npc("Red 2", "Red 2 was killed")
    session.record_choice("choice:fork", "hero", "Stood with the rebels")
    assert session.choices == [
        ChoiceRecord("m2", "flag:spared", True, "Spared the convoy"),
        ChoiceRecord("m2", "loyalty:rebels", -1, "Shot a rebel"),
        ChoiceRecord("m2", "npc:Red 2", "dead", "Red 2 was killed"),
        ChoiceRecord("m2", "choice:fork", "hero", "Stood with the rebels"),
    ]


def test_unknown_npc_defaults_alive_without_insert():
    session = CampaignSession(make_state(), "m2", "campaign")
    assert session.alive("Ghost") is True
    assert "Ghost" not in session.working.npcs
    session.kill_npc("Ghost")
    assert session.working.npcs["Ghost"] is False
    assert session.alive("Ghost") is False


def test_result_returns_working_state_and_choices():
    session = CampaignSession(make_state(), "m2", "campaign")
    session.set_flag("spared", True, "Spared")
    state, choices = session.result()
    assert state.flags["spared"] is True
    assert choices == [ChoiceRecord("m2", "flag:spared", True, "Spared")]


def test_standalone_session_is_neutral():
    session = CampaignSession.standalone()
    assert session.mode == "standalone"
    assert session.mission_id is None
    assert session.working.campaign_id == ""
    assert session.working.difficulty == "normal"
    assert session.flag("side") is None
    session.set_flag("x", 1, "logged")
    assert session.choices == [ChoiceRecord("", "flag:x", 1, "logged")]


def test_dead_npcs_are_skipped_by_name():
    """alive_or_none leaves the dead unnamed; first_alive falls back."""
    session = CampaignSession(make_state(), "m3", "campaign")
    session.kill_npc("Red 1")
    assert session.alive_or_none(["Red 1", "Red 2"]) == [None, "Red 2"]
    assert session.first_alive(["Red 1", "Red 2"], "Convoy Lead") == "Red 2"
    session.kill_npc("Red 2")
    assert session.first_alive(["Red 1", "Red 2"], "Convoy Lead") == "Convoy Lead"
