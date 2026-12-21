"""
A campaign's rules: its missions and which one comes next, and what playing
them does to a save slot (starting, winning, losing, rewinding, replaying).

Campaigns are plain Python (see :mod:`space_flight.campaign.demo`): the rules
are functions of the :class:`~space_flight.campaign.state.CampaignState`, so a
fork is just two missions whose ``available`` exclude each other.

Difficulty:

- easy: rewind to the start of any mission already won
- normal: no rewind; a lost mission is simply retried
- hard: no rewind; losing a mission fails the campaign

Rewinding discards everything after the target point: there are no parallel
timelines.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from space_flight.campaign.state import (
    CampaignState,
    Checkpoint,
    ChoiceRecord,
    Difficulty,
    SaveSlot,
    new_slot_id,
)

# ---------------------------------------------------------------------------
# The campaign graph
# ---------------------------------------------------------------------------


def always(state: CampaignState) -> bool:
    """Default availability: as soon as the missions before it are won."""
    return True


def nothing(state: CampaignState) -> None:
    """Default reward: no change to the state."""


@dataclass(frozen=True)
class CampaignMission:
    """
    One mission of a campaign.

    :param id: Stable id, stored in saves
    :param level_key: Its level in space_flight.game.levels.LEVELS
    :param title: Shown in the campaign menus
    :param allowed_ships: Ship types it may be flown with in campaign mode
    :param available: Whether it may be played next, given the state
    :param on_success: Applies its rewards (e.g. ship unlocks) to the state
        once won
    """

    id: str
    level_key: str
    title: str
    allowed_ships: tuple[str, ...]
    available: Callable[[CampaignState], bool] = always
    on_success: Callable[[CampaignState], None] = nothing


@dataclass(frozen=True)
class Campaign:
    """
    A campaign: its missions in story order, and the ships it starts with.

    :param id: Stable id, stored in saves
    :param title: Shown in the menus
    :param missions: Every mission, in story order
    :param starting_ships: The ships unlocked in a new playthrough
    """

    id: str
    title: str
    missions: tuple[CampaignMission, ...]
    starting_ships: tuple[str, ...]

    def mission(self, mission_id: str) -> CampaignMission:
        """
        :raises KeyError: no mission has that id
        """
        for mission in self.missions:
            if mission.id == mission_id:
                return mission
        raise KeyError(mission_id)

    def next_missions(self, state: CampaignState) -> list[CampaignMission]:
        """
        The mission the player plays next: the first one, in story order,
        not yet won and available (so a fork is two missions in a row whose
        ``available`` exclude each other). Empty once the campaign failed or
        finished.
        """
        if state.status != "active":
            return []
        done = set(state.completed_missions)
        for mission in self.missions:
            if mission.id not in done and mission.available(state):
                return [mission]
        return []


# ---------------------------------------------------------------------------
# Playing it: what happens to a save slot
# ---------------------------------------------------------------------------


class RewindNotAllowed(Exception):
    """The difficulty (or the slot's status) forbids that rewind."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_slot(campaign: Campaign, display_name: str, difficulty: Difficulty) -> SaveSlot:
    """A fresh playthrough of campaign: starting ships, no history."""
    now = _now()
    return SaveSlot(
        slot_id=new_slot_id(display_name),
        display_name=display_name,
        created_utc=now,
        updated_utc=now,
        current=CampaignState(
            campaign_id=campaign.id,
            difficulty=difficulty,
            unlocked_ships=sorted(set(campaign.starting_ships)),
        ),
    )


def commit_victory(
    slot: SaveSlot,
    campaign: Campaign,
    mission_id: str,
    result: CampaignState,
    choices: list[ChoiceRecord],
) -> None:
    """
    Record a won mission: checkpoint the state it started from, apply its
    rewards to its result, and make that the slot's current state.

    :param result: The mission's working state at the end (see
        CampaignSession.result); taken over by the slot
    :param choices: The choices logged during the mission
    :raises ValueError: The mission was already won in this run
    """
    if mission_id in slot.current.completed_missions:
        raise ValueError(f"mission {mission_id!r} was already won")
    slot.history.append(Checkpoint(mission_id, slot.current.copy(), list(choices)))
    campaign.mission(mission_id).on_success(result)
    result.completed_missions.append(mission_id)
    if not campaign.next_missions(result):
        result.status = "finished"
    slot.current = result
    slot.updated_utc = _now()


def record_failure(slot: SaveSlot) -> None:
    """A lost mission: on Hard the campaign fails, otherwise nothing changes."""
    if slot.current.difficulty == "hard":
        slot.current.status = "failed"
        slot.updated_utc = _now()


def rewind_targets(slot: SaveSlot) -> list[int]:
    """The checkpoints the slot may rewind to (indices into its history)."""
    if slot.current.difficulty != "easy" or slot.current.status == "failed":
        return []
    return list(range(len(slot.history)))


def rewind(slot: SaveSlot, index: int) -> None:
    """
    Go back to the start of the mission of checkpoint index, discarding it
    and every checkpoint after it.

    :raises RewindNotAllowed: index is not in rewind_targets(slot)
    """
    if index not in rewind_targets(slot):
        raise RewindNotAllowed(
            f"{slot.current.difficulty} slot cannot rewind to checkpoint {index}"
        )
    slot.current = slot.history[index].state_before.copy()
    del slot.history[index:]
    slot.updated_utc = _now()


def replayable_missions(slot: SaveSlot) -> list[str]:
    """The missions won in this playthrough, in the order first won."""
    return list(dict.fromkeys(checkpoint.mission_id for checkpoint in slot.history))


def replay_state(slot: SaveSlot, mission_id: str) -> CampaignState:
    """
    A copy of the state a mission was first played from, to replay it; of the
    current state if it was never won (e.g. retrying a lost Hard mission).
    """
    for checkpoint in slot.history:
        if checkpoint.mission_id == mission_id:
            return checkpoint.state_before.copy()
    return slot.current.copy()
