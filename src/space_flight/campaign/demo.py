"""
The demo campaign: missions 1 to 3, then a fork on the choice made at the
end of mission 3 (see mission3_level.FORK_OPTIONS), each side with its own
short fourth mission. Also, for developers, its saves in any state (see
:func:`build_slot`, used by the tests' ``make_slot`` fixture).

Story state it uses:

- ``loyalty["rebels"]``: raised by bringing every wingman home (mission 2);
  shapes mission 3 (extra Imperial hunters when below 0, who speaks at the fork)
- ``flags["side"]``: "hero" or "villain", the fork's choice (mission 3)
- ``npcs``: Blue flight (mission 2) and Red squadron (mission 3) by call sign
"""

from __future__ import annotations

from typing import Any

from space_flight.campaign.rules import (
    Campaign,
    CampaignMission,
    commit_victory,
    new_slot,
)
from space_flight.campaign.state import (
    CampaignState,
    Difficulty,
    FlagValue,
    SaveSlot,
)

# ---------------------------------------------------------------------------
# The campaign
# ---------------------------------------------------------------------------

#: The ship each side of the fork unlocks
SIDE_SHIPS = {"hero": "y-wing", "villain": "tie-interceptor"}


def _unlock(*ships: str):
    def unlock(state: CampaignState) -> None:
        state.unlock(*ships)

    return unlock


def _on_side(side: str):
    """Availability of a mission exclusive to one side of the fork."""

    def available(state: CampaignState) -> bool:
        return state.flags.get("side") == side

    return available


def _after_the_fork(state: CampaignState) -> None:
    """The side picked unlocks its ship (the rebels', if none was)."""
    state.unlock(SIDE_SHIPS[state.flags.get("side", "hero")])


DEMO = Campaign(
    id="demo",
    title="Demo campaign",
    missions=(
        CampaignMission("m1", "Mission 1: Rookies", "Rookies", ("x-wing",)),
        CampaignMission(
            "m2",
            "Mission 2: Smugglers",
            "Smugglers",
            ("x-wing",),
            on_success=_unlock("a-wing"),
        ),
        CampaignMission(
            "m3",
            "Mission 3: Escort",
            "Escort",
            ("a-wing", "x-wing"),
            on_success=_after_the_fork,
        ),
        CampaignMission(
            "m4_hero",
            "Mission 4: Counterstrike",
            "Counterstrike",
            ("x-wing", "a-wing", "y-wing"),
            available=_on_side("hero"),
        ),
        CampaignMission(
            "m4_villain",
            "Mission 4: Turncoat",
            "Turncoat",
            ("tie-interceptor",),
            available=_on_side("villain"),
        ),
    ),
    starting_ships=("x-wing",),
)


# ---------------------------------------------------------------------------
# Saves in a chosen state, for developers
# ---------------------------------------------------------------------------

#: Named starting points: build_slot arguments
PRESETS: dict[str, dict[str, Any]] = {
    "fresh": {},
    "before_fork_loyal": {"at": "m3", "loyalty": {"rebels": 3}},
    "before_fork_bitter": {
        "at": "m3",
        "loyalty": {"rebels": -2},
        "npcs": {"Red Two": False},
    },
    "after_fork_hero": {"at": "m4_hero", "flags": {"side": "hero"}},
    "after_fork_villain": {"at": "m4_villain", "flags": {"side": "villain"}},
}


def build_slot(
    preset: str = "fresh",
    at: str | None = None,
    flags: dict[str, FlagValue] | None = None,
    loyalty: dict[str, int] | None = None,
    npcs: dict[str, bool] | None = None,
    difficulty: Difficulty | None = None,
    name: str | None = None,
) -> SaveSlot:
    """
    A demo-campaign save: a preset, then these overrides, then every mission
    before ``at`` won in story order (real checkpoints, no choices logged).

    The story state is set before the missions are won, so it also steers the
    fork (e.g. flags={"side": "villain"} with at="m4_villain").

    :param preset: A PRESETS name; its arguments come first
    :param at: The mission the save is about to play; None for the preset's
        (or the first mission)
    :param flags: Story flags to set
    :param loyalty: Loyalty scores to set
    :param npcs: Whether each named character is alive
    :param difficulty: easy, normal or hard (normal by default)
    :param name: The save's display name (the preset's name by default)
    :raises KeyError: unknown preset
    :raises ValueError: at is never reached with that state
    """
    base = PRESETS[preset]
    at = at if at is not None else base.get("at")
    slot = new_slot(
        DEMO, name or preset, difficulty or base.get("difficulty", "normal")
    )
    state = slot.current
    state.flags.update({**base.get("flags", {}), **(flags or {})})
    state.loyalty.update({**base.get("loyalty", {}), **(loyalty or {})})
    state.npcs.update({**base.get("npcs", {}), **(npcs or {})})

    while at is not None:
        upcoming = DEMO.next_missions(slot.current)
        if not upcoming:
            raise ValueError(f"mission {at!r} is never reached from this state")
        if upcoming[0].id == at:
            break
        commit_victory(slot, DEMO, upcoming[0].id, slot.current.copy(), [])
    return slot
