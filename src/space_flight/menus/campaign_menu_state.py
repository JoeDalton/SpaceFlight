"""
One campaign's hub, between missions: play the next mission, replay one
already won, rewind (Easy only), read the choices made so far, or delete it.

Playing or replaying a mission first asks for the ship, in the hub's second
view, unless only one ship may fly it: campaign missions offer the ships they
allow among those unlocked, replays every unlocked ship.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from space_flight.campaign import CAMPAIGNS
from space_flight.campaign.rules import (
    CampaignMission,
    replayable_missions,
    rewind,
    rewind_targets,
)
from space_flight.campaign.session import Mode, allowed_ships, mission_launch
from space_flight.campaign.state import delete_slot, load_slot, save_slot
from space_flight.menus.list_menu_state import ListMenuState, MenuRow

if TYPE_CHECKING:
    from direct.showbase.ShowBase import ShowBase

#: The choices recapped, the most recent ones
RECAP_LINES = 6

_STATUS = {
    "active": "",
    "failed": "Campaign failed: its missions can still be replayed.",
    "finished": "Campaign complete.",
}


class CampaignMenuState(ListMenuState):
    """
    :param app: The ShowBase application
    :param slot_id: The campaign save shown
    """

    def __init__(self, app: ShowBase, slot_id: str):
        super().__init__(app)
        self.slot = load_slot(slot_id)
        self.campaign = CAMPAIGNS[self.slot.current.campaign_id]
        #: The mission and mode the player picks a ship for (the ship view),
        #: None on the hub itself
        self.picking: tuple[CampaignMission, Mode] | None = None

    def _title_of(self, mission_id: str) -> str:
        return self.campaign.mission(mission_id).title

    def title(self) -> str:
        if self.picking:
            mission, mode = self.picking
            return f"{'Replay' if mode == 'replay' else 'Fly'}: {mission.title}"
        return f"{self.slot.display_name} - {self.campaign.title}"

    def info(self) -> str:
        if self.picking:
            return "Choose your ship."
        state = self.slot.current
        lines = [f"Difficulty: {state.difficulty}"]
        if _STATUS[state.status]:
            lines.append(_STATUS[state.status])
        choices = [
            c.label for checkpoint in self.slot.history for c in checkpoint.choices
        ]
        if choices:
            lines.append("Choices so far: " + "; ".join(choices[-RECAP_LINES:]))
        return "\n".join(lines)

    def rows(self) -> list[MenuRow]:
        if self.picking:
            mission, mode = self.picking
            return [
                MenuRow(ship, lambda s=ship: self.fly(s))
                for ship in allowed_ships(mode, self.slot, mission)
            ]
        rows = [
            MenuRow(f"Next: {mission.title}", self.launch_next)
            for mission in self.campaign.next_missions(self.slot.current)
        ]
        rows += [
            MenuRow(f"Replay: {self._title_of(m)}", lambda m=m: self.replay(m))
            for m in replayable_missions(self.slot)
        ]
        for index in rewind_targets(self.slot):
            title = self._title_of(self.slot.history[index].mission_id)
            rows.append(
                self.confirm_row(
                    ("rewind", index),
                    f"Rewind to: {title}",
                    f"Confirm rewind to {title}? Later progress is lost",
                    lambda i=index: self.rewind_to(i),
                )
            )
        rows.append(
            self.confirm_row(
                "delete", "Delete this campaign", "Confirm delete", self.delete
            )
        )
        return rows

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _pick_ship(self, mission_id: str, mode: Mode):
        """Show the ship view for that mission, or fly its only ship."""
        mission = self.campaign.mission(mission_id)
        self.picking = (mission, mode)
        ships = allowed_ships(mode, self.slot, mission)
        if len(ships) == 1:
            self.fly(ships[0])
        else:
            self.refresh()

    def fly(self, ship_type: str):
        """Launch the mission being picked for, with that ship."""
        mission, mode = self.picking
        self.app.launch_context = mission_launch(
            self.slot, self.campaign, mission.id, ship_type, mode
        )
        self.app.state_manager.clear()
        self.app.state_manager.replace(self.app.state_manager.GAME_STATE)

    def launch_next(self):
        [mission] = self.campaign.next_missions(self.slot.current)
        self._pick_ship(mission.id, "campaign")

    def replay(self, mission_id: str):
        self._pick_ship(mission_id, "replay")

    def rewind_to(self, index: int):
        """Rewind to checkpoint index, and save."""
        rewind(self.slot, index)
        save_slot(self.slot)
        self.refresh()

    def delete(self):
        """Delete this campaign, and leave."""
        delete_slot(self.slot.slot_id)
        self.back()

    def back(self):
        """From the ship view, back to the hub; from the hub, to the saves."""
        if self.picking:
            self.picking = None
            self.refresh()
            return
        self.app.state_manager.replace(self.app.state_manager.CAMPAIGN_SLOTS_MENU_STATE)
