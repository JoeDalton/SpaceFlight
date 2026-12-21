"""
What a mission reads and writes of the campaign (``Mission.campaign``), and
how a level is launched (standalone, campaign or replay).

A session works on a copy of the campaign state, and logs the choices the
mission labels. The copy only reaches the save if the mission is won in
campaign mode (see :func:`settle_launch`, the one place an outcome reaches the
save): replays, standalone play, lost and abandoned missions change nothing.

Menus (and the headless harness) build a :class:`LaunchContext` and store it
as ``app.launch_context``; :class:`~space_flight.game.flight_state.FlightState`
reads it, gives its session to the mission and hands the outcome to
:func:`settle_launch`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from space_flight.campaign.rules import (
    Campaign,
    CampaignMission,
    commit_victory,
    record_failure,
    replay_state,
)
from space_flight.campaign.state import (
    CampaignState,
    ChoiceRecord,
    FlagValue,
    SaveSlot,
    save_slot,
)

#: standalone: a level played outside any campaign (neutral state);
#: campaign: the playthrough's next mission; replay: a mission already won
Mode = Literal["standalone", "campaign", "replay"]


# ---------------------------------------------------------------------------
# The session
# ---------------------------------------------------------------------------


class CampaignSession:
    """
    A mission's working copy of the campaign state, and its choice log.

    :param state: The state the mission starts from (copied, never written)
    :param mission_id: The campaign mission played, None outside a campaign
    :param mode: standalone, campaign or replay
    """

    def __init__(self, state: CampaignState, mission_id: str | None, mode: Mode):
        self.working = state.copy()
        self.mission_id = mission_id
        self.mode = mode
        self.choices: list[ChoiceRecord] = []

    @classmethod
    def standalone(cls) -> CampaignSession:
        """A session for a level played outside a campaign: neutral state."""
        return cls(
            CampaignState(campaign_id="", difficulty="normal"), None, "standalone"
        )

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def flag(self, key: str, default: FlagValue | None = None) -> FlagValue | None:
        """A story flag, or default if never set."""
        return self.working.flags.get(key, default)

    def loyalty(self, who: str) -> int:
        """A loyalty score (faction or teammate), 0 if never changed."""
        return self.working.loyalty.get(who, 0)

    def alive(self, name: str) -> bool:
        """Whether a named character is alive (an unknown name is)."""
        return self.working.npcs.get(name, True)

    def alive_or_none(self, names: Sequence[str]) -> list[str | None]:
        """
        The names, each character already dead replaced by None: what
        ``Mission.bind_npcs`` takes for a wave whose dead pilots are replaced
        by unnamed ones.
        """
        return [name if self.alive(name) else None for name in names]

    def first_alive(self, names: Sequence[str], fallback: str) -> str:
        """The first of names still alive, else fallback (e.g. who speaks)."""
        return next((name for name in names if self.alive(name)), fallback)

    # ------------------------------------------------------------------
    # Writes (logged when given a label)
    # ------------------------------------------------------------------

    def record_choice(self, key: str, value: FlagValue, label: str) -> None:
        """Log a choice for the campaign menu's recap."""
        self.choices.append(ChoiceRecord(self.mission_id or "", key, value, label))

    def _log(self, key: str, value: FlagValue, label: str | None) -> None:
        if label is not None:
            self.record_choice(key, value, label)

    def set_flag(self, key: str, value: FlagValue, label: str | None = None) -> None:
        """Set a story flag."""
        self.working.flags[key] = value
        self._log(f"flag:{key}", value, label)

    def add_loyalty(self, who: str, amount: int, label: str | None = None) -> None:
        """Change a loyalty score by amount (negative to lower it)."""
        self.working.loyalty[who] = self.loyalty(who) + amount
        self._log(f"loyalty:{who}", amount, label)

    def kill_npc(self, name: str, label: str | None = None) -> None:
        """Mark a named character dead."""
        self.working.npcs[name] = False
        self._log(f"npc:{name}", "dead", label)

    def result(self) -> tuple[CampaignState, list[ChoiceRecord]]:
        """The working state and the choices logged, for committing a win."""
        return self.working, list(self.choices)


# ---------------------------------------------------------------------------
# The launch
# ---------------------------------------------------------------------------


@dataclass
class LaunchContext:
    """
    Which level to fly, with which ship, and for which playthrough.

    :param level_key: The level, in space_flight.game.levels.LEVELS
    :param ship_type: The player's ship, None for the level's own
    :param session: What the mission reads and writes of the campaign; its
        mode and mission are the launch's
    :param slot: The playthrough (campaign and replay modes)
    :param campaign: Its campaign (campaign and replay modes)
    """

    level_key: str
    ship_type: str | None = None
    session: CampaignSession = field(default_factory=CampaignSession.standalone)
    slot: SaveSlot | None = None
    campaign: Campaign | None = None

    @property
    def mode(self) -> Mode:
        """standalone, campaign or replay."""
        return self.session.mode

    @property
    def mission_id(self) -> str | None:
        """The campaign mission flown (campaign and replay modes)."""
        return self.session.mission_id

    def retry(self) -> LaunchContext:
        """
        The same mission and ship again, with a fresh session. The retry is a
        campaign launch only while the mission is still the campaign's next
        one; otherwise (already won, or a Hard campaign lost) it is a replay,
        which cannot change the save.
        """
        if self.mode == "standalone":
            return replace(self, session=CampaignSession.standalone())
        next_ids = [m.id for m in self.campaign.next_missions(self.slot.current)]
        still_next = self.mode == "campaign" and self.mission_id in next_ids
        return mission_launch(
            self.slot,
            self.campaign,
            self.mission_id,
            self.ship_type,
            "campaign" if still_next else "replay",
        )


def standalone_launch(level_key: str) -> LaunchContext:
    """A level flown outside any campaign, with the level's own ship."""
    return LaunchContext(level_key=level_key)


def mission_launch(
    slot: SaveSlot,
    campaign: Campaign,
    mission_id: str,
    ship_type: str,
    mode: Mode,
) -> LaunchContext:
    """
    A campaign mission. In campaign mode, the playthrough's next one, from its
    current state. In replay mode, one flown again from the state it was first
    played from (see replay_state); nothing it does is saved.

    :param mode: campaign or replay
    """
    state = replay_state(slot, mission_id) if mode == "replay" else slot.current
    return LaunchContext(
        level_key=campaign.mission(mission_id).level_key,
        ship_type=ship_type,
        session=CampaignSession(state, mission_id, mode),
        slot=slot,
        campaign=campaign,
    )


def allowed_ships(mode: Mode, slot: SaveSlot, mission: CampaignMission) -> list[str]:
    """
    The ships the player may pick: in campaign mode those the mission allows
    among those unlocked, in replay mode any unlocked ship. Sorted.
    """
    unlocked = slot.current.unlocked_ships
    if mode == "replay":
        return list(unlocked)
    return [ship for ship in unlocked if ship in mission.allowed_ships]


def settle_launch(launch: LaunchContext, outcome: str) -> None:
    """
    Apply a finished mission's outcome to its playthrough, and save it. Only
    campaign mode counts: a win commits the session's state, a loss fails a
    Hard campaign. Replays and standalone levels change nothing.

    :param outcome: victory, defeat or death
    """
    if launch.mode != "campaign":
        return
    slot = launch.slot
    if outcome == "victory":
        state, choices = launch.session.result()
        commit_victory(slot, launch.campaign, launch.mission_id, state, choices)
        save_slot(slot)
        return
    status = slot.current.status
    record_failure(slot)
    if slot.current.status != status:
        save_slot(slot)
