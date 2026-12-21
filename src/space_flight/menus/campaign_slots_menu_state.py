"""
The campaign saves: continue one, start a new one (pick its difficulty; it is
named "Pilot N"), or delete one that this version cannot read.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from space_flight.campaign import CAMPAIGNS
from space_flight.campaign.rules import new_slot
from space_flight.campaign.state import Difficulty, delete_slot, list_slots, save_slot
from space_flight.menus.list_menu_state import ListMenuState, MenuRow

if TYPE_CHECKING:
    from direct.showbase.ShowBase import ShowBase

#: Each difficulty and what it means for the player
DIFFICULTIES: list[tuple[Difficulty, str]] = [
    ("easy", "Easy - go back to any earlier mission"),
    ("normal", "Normal - retry the current mission only"),
    ("hard", "Hard - a lost mission ends the campaign"),
]


class CampaignSlotsMenuState(ListMenuState):
    """
    The list of campaign saves, and the new-campaign screen.

    :param app: The ShowBase application
    """

    def __init__(self, app: ShowBase):
        super().__init__(app)
        #: Whether the new-campaign screen (the difficulty) is shown
        self.creating = False

    def title(self) -> str:
        return "New campaign" if self.creating else "Campaign"

    def info(self) -> str:
        if self.creating:
            return f"{self._default_name()}: choose the difficulty."
        return "Continue a campaign, or start a new one."

    def rows(self) -> list[MenuRow]:
        if self.creating:
            return [
                MenuRow(text, lambda d=difficulty: self.create(self._default_name(), d))
                for difficulty, text in DIFFICULTIES
            ]
        rows = [MenuRow("New campaign", self.start_creating)]
        for slot_id, slot in list_slots():
            if slot is None:
                rows.append(
                    self.confirm_row(
                        slot_id,
                        f"{slot_id} - incompatible save",
                        f"Delete incompatible save {slot_id}? (press again)",
                        lambda s=slot_id: self.delete(s),
                    )
                )
                continue
            state = slot.current
            status = {"failed": ", failed", "finished": ", complete"}.get(
                state.status, ""
            )
            text = f"{slot.display_name} ({state.difficulty}{status})"
            rows.append(MenuRow(text, lambda s=slot_id: self.continue_slot(s)))
        return rows

    def _default_name(self) -> str:
        """The new save's name: "Pilot N", N counting the saves already there."""
        return f"Pilot {len(list_slots()) + 1}"

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def start_creating(self):
        self.creating = True
        self.refresh()

    def create(
        self, name: str, difficulty: Difficulty, campaign_id: str = "demo"
    ) -> str:
        """
        Start a new campaign, save it and open it.

        :return: The new save's slot id
        """
        slot = new_slot(CAMPAIGNS[campaign_id], name, difficulty)
        save_slot(slot)
        self.creating = False
        self.continue_slot(slot.slot_id)
        return slot.slot_id

    def continue_slot(self, slot_id: str):
        self.app.state_manager.replace(
            self.app.state_manager.CAMPAIGN_MENU_STATE,
            slot_id=slot_id,
        )

    def delete(self, slot_id: str):
        delete_slot(slot_id)
        self.refresh()

    def back(self):
        if self.creating:
            self.creating = False
            self.refresh()
            return
        self.app.state_manager.replace(self.app.state_manager.MAIN_MENU_STATE)
