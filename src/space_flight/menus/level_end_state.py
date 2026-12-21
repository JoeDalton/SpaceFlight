"""
The terminal screen shown when a level ends, for any outcome (victory, defeat or
death).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from direct.gui.DirectGui import DirectFrame, DirectLabel

from space_flight.global_architecture.base_state import BaseState
from space_flight.menus.menu_utils import (
    MenuNavigator,
    make_button_column,
    quit_game,
    return_to_main_menu,
    save_game_record,
)

if TYPE_CHECKING:
    from direct.showbase.ShowBase import ShowBase

    from space_flight.campaign.session import LaunchContext

# TODO: Overlay transparent-grey image between game and menu buttons

# Title shown for each level-ending outcome, plus a tint for the title text.
_OUTCOMES = {
    "victory": {"title": "Victory!", "color": (0.6, 1.0, 0.6, 1.0)},
    "defeat": {"title": "Defeat", "color": (1.0, 0.7, 0.4, 1.0)},
    "death": {"title": "You died", "color": (1.0, 0.5, 0.5, 1.0)},
}
_DEFAULT_COLOR = (1.0, 1.0, 1.0, 1.0)

# How each kill category reads in the stats, singular and plural.
_CATEGORY_NAMES = {
    "fighter": ("fighter", "fighters"),
    "capital_ship": ("capital ship", "capital ships"),
    "sub_system": ("subsystem", "subsystems"),
}


def stats_lines(stats: dict | None) -> list[str]:
    """
    The level's tally, as the level-end screen shows it.

    :param stats: The level's stats (see FlightState.compute_level_stats), or
        None for none
    :return: Its lines: the player's kills by category, friendly fire if
        any, and the objectives completed if the level had any
    """
    if not stats:
        return []
    by_category = []
    for category, count in stats["by_category"].items():
        singular, plural = _CATEGORY_NAMES.get(category, (category, category))
        by_category.append(f"{count} {singular if count == 1 else plural}")
    kills = f"Kills: {stats['kills']}"
    if by_category:
        kills += f" ({', '.join(by_category)})"
    lines = [kills]
    if stats["friendly"]:
        lines.append(f"Friendly fire: {stats['friendly']}")
    objectives = stats["objectives"]
    if objectives["total"]:
        line = f"Objectives: {objectives['complete']}/{objectives['total']}"
        if objectives["failed"]:
            line += f", {objectives['failed']} failed"
        lines.append(line)
    return lines


class LevelEndState(BaseState):
    """
    Terminal screen shown when a level ends, for any outcome.

    The outcome (victory, defeat or death) selects the title and its
    tint; an optional text gives the level-specific explanation beneath it,
    and the level's stats (kills, objectives) come under that.

    :param app: The ShowBase application
    :param outcome: One of victory, defeat or death
    :param text: Explanatory text shown beneath the title
    :param stats: The level's stats (see FlightState.compute_level_stats)
    :param launch: How the level was launched (see FlightState.launch)
    """

    def __init__(
        self,
        app: ShowBase,
        outcome: str = "victory",
        text: str = "",
        stats: dict | None = None,
        launch: LaunchContext | None = None,
    ):
        super().__init__(app)
        self.outcome = outcome
        self.text = text
        self.stats = stats
        self.launch = launch

    def enter(self):
        """
        Build the end-of-level overlay: title, explanation, and the menu buttons.
        """
        outcome = _OUTCOMES.get(self.outcome, {})
        title = outcome.get("title", self.outcome.capitalize())
        title_color = outcome.get("color", _DEFAULT_COLOR)
        if self.campaign_failed():
            title, title_color = "Campaign failed", _OUTCOMES["death"]["color"]

        self.frame = DirectFrame(
            frameSize=(self.app.a2dLeft + 0.5, self.app.a2dRight - 0.5, -0.8, 0.8),
            frameColor=(0, 0, 0, 0.6),
            pos=(0, 0, 0),
        )
        self.frame.setTransparency(True)
        self.text_label = DirectLabel(
            text=title,
            scale=0.12,
            pos=(0.0, 0.0, 0.4),
            frameColor=(0, 0, 0, 0),
            text_fg=title_color,
            text_shadow=(0, 0, 0, 0.75),
            text_shadowOffset=(0.05, 0.05),
        )
        self.subtitle_label = DirectLabel(
            text=self.text,
            scale=0.06,
            pos=(0.0, 0.0, 0.2),
            frameColor=(0, 0, 0, 0),
            text_fg=(1, 1, 1, 1),
            text_wordwrap=20,
            text_shadow=(0, 0, 0, 0.75),
            text_shadowOffset=(0.05, 0.05),
        )
        self.stats_label = DirectLabel(
            text="\n".join(stats_lines(self.stats)),
            scale=0.05,
            pos=(0.0, 0.0, 0.02),
            frameColor=(0, 0, 0, 0),
            text_fg=(0.85, 0.85, 0.85, 1),
            text_shadow=(0, 0, 0, 0.75),
            text_shadowOffset=(0.05, 0.05),
        )
        actions = [("Retry", self.retry)]
        if self.launch is not None and self.launch.mode != "standalone":
            actions.append(("Back to campaign", self.back_to_campaign))
        actions += [
            ("Return to main menu", self.return_to_main),
            ("Quit Game", self.quit_game),
        ]
        self.buttons = make_button_column(self.app, actions, top_z=-0.15, step=0.2)
        # Also blocks the flight inputs below
        self.menu_navigator = MenuNavigator(
            self.app, [[button] for button in self.buttons]
        )

    def campaign_failed(self) -> bool:
        """Whether this ending lost a Hard campaign."""
        return (
            self.launch is not None
            and self.launch.mode == "campaign"
            and self.outcome != "victory"
            and self.launch.slot.current.status == "failed"
        )

    def retry(self):
        """
        Fly the same level again, with the same ship, from the same state
        (after a lost Hard campaign, as a replay).
        """
        launch = self.launch or self.app.launch_context
        self.app.launch_context = launch.retry()
        save_game_record(self.app)
        self.app.state_manager.clear()
        self.app.state_manager.replace(self.app.state_manager.GAME_STATE)

    def back_to_campaign(self):
        """
        Leave the level for its campaign's menu.
        """
        save_game_record(self.app)
        self.app.state_manager.clear()
        self.app.state_manager.replace(
            self.app.state_manager.CAMPAIGN_MENU_STATE,
            slot_id=self.launch.slot.slot_id,
        )

    def return_to_main(self):
        """
        Clear the state stack and return to the main menu.
        """
        return_to_main_menu(self.app)

    def quit_game(self):
        """
        Quit the application.
        """
        quit_game(self.app)

    def exit(self):
        """
        Destroy the overlay's widgets.
        """
        self.menu_navigator.remove()
        self.text_label.destroy()
        self.subtitle_label.destroy()
        self.stats_label.destroy()
        for button in self.buttons:
            button.destroy()
        self.frame.destroy()
