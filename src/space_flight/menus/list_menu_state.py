"""
A menu screen made of a title, a block of information and a scrolling list
of buttons, with a Back button: the campaign menus (save slots, campaign
hub, ship select) are all one.

Subclasses say what to show (:meth:`ListMenuState.title`,
:meth:`~ListMenuState.info`, :meth:`~ListMenuState.rows`) and call
:meth:`~ListMenuState.refresh` after a change, which rebuilds the widgets. A
row whose action cannot be undone asks for a second press
(:meth:`~ListMenuState.confirm_row`).
"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass

from direct.gui.DirectGui import DirectLabel
from panda3d.core import TextNode

from space_flight.global_architecture.base_state import BaseState
from space_flight.menus.menu_utils import (
    CustomButton,
    MenuNavigator,
    ScrollableList,
    make_action_buttons,
)

ROW_HEIGHT = 0.13
LIST_TOP = 0.35
LIST_BOTTOM = -0.8
TITLE_SCALE = 0.1
INFO_SCALE = 0.05
TEXT_COLOR = (1, 1, 1, 1)
SHADOW = {"text_shadow": (0, 0, 0, 0.75), "text_shadowOffset": (0.05, 0.05)}


@dataclass
class MenuRow:
    """
    One button of the list.

    :param text: Its label
    :param command: Run when it is pressed
    """

    text: str
    command: Callable[[], None]


class ListMenuState(BaseState):
    """A title, information, a list of buttons and a Back button."""

    #: The key of the confirm_row waiting for its second press, None if none
    armed: Hashable | None = None

    def title(self) -> str:
        raise NotImplementedError

    def info(self) -> str:
        """Text shown under the title (may be several lines)."""
        return ""

    def rows(self) -> list[MenuRow]:
        raise NotImplementedError

    def back(self):
        """The Back button and the back key."""
        raise NotImplementedError

    def confirm_row(
        self, key: Hashable, text: str, confirm_text: str, action: Callable[[], None]
    ) -> MenuRow:
        """
        A row that runs action only on a second press: the first one arms it,
        and it then reads confirm_text. Arming another row disarms it.

        :param key: Tells the row apart from the screen's other confirm rows
        :param text: Its label
        :param confirm_text: Its label once armed, asking to press again
        :param action: Run on the second press; it refreshes the screen or
            leaves it
        """

        def press():
            if self.armed == key:
                self.armed = None
                action()
            else:
                self.armed = key
                self.refresh()

        return MenuRow(confirm_text if self.armed == key else text, press)

    # ------------------------------------------------------------------
    # Widgets
    # ------------------------------------------------------------------

    def enter(self):
        self.menu_navigator = None
        self.widgets: list = []
        self.row_buttons: list[CustomButton] = []
        self.scroll_list = ScrollableList(
            self.app,
            row_height=ROW_HEIGHT,
            frame_top=LIST_TOP,
            frame_bottom=LIST_BOTTOM,
        )
        self._build()

    def refresh(self):
        """
        Rebuild the screen from the subclass's current title, info and rows,
        keeping the keyboard/pad focus on the same row (a row armed for a
        second press stays focused).
        """
        old = self.menu_navigator
        position = (old.row, old.column, old.focus_shown) if old else None
        self._destroy()
        self._build()
        if position is not None:
            row, column, focus_shown = position
            navigator = self.menu_navigator
            navigator.row = min(row, len(navigator.rows) - 1)
            navigator.column = min(column, len(navigator.rows[navigator.row]) - 1)
            if focus_shown:
                navigator.show_focus()

    def _build(self):
        self.title_label = DirectLabel(
            text=self.title(),
            scale=TITLE_SCALE,
            pos=(self.app.a2dLeft + 0.08, 0, self.app.a2dTop - 0.15),
            frameColor=(0, 0, 0, 0),
            text_align=TextNode.ALeft,
            text_fg=TEXT_COLOR,
            **SHADOW,
        )
        self.info_label = DirectLabel(
            text=self.info(),
            scale=INFO_SCALE,
            pos=(self.app.a2dLeft + 0.1, 0, self.app.a2dTop - 0.3),
            frameColor=(0, 0, 0, 0),
            text_align=TextNode.ALeft,
            text_fg=(0.85, 0.85, 0.85, 1),
            text_wordwrap=40,
            **SHADOW,
        )
        rows = self.rows()
        content = self.scroll_list.rebuild(len(rows))
        self.row_buttons = [
            CustomButton(
                app=self.app,
                pos=(self.app.a2dLeft + 0.6, 0, self.scroll_list.row_y(index)),
                command=row.command,
                text=row.text,
                scale=0.2,
                width_scale=4.0,
                parent=content,
            )
            for index, row in enumerate(rows)
        ]
        [self.back_button] = make_action_buttons(self.app, [("Back", self.back)])
        self.menu_navigator = MenuNavigator(
            self.app,
            [[button] for button in self.row_buttons] + [[self.back_button]],
            on_back=self.back,
            scroll_list=self.scroll_list,
            scroll_rows=list(range(len(rows))) + [None],
        )

    def _destroy(self):
        if self.menu_navigator is not None:
            self.menu_navigator.remove()
            self.menu_navigator = None
        for button in self.row_buttons:
            button.destroy()
        self.row_buttons = []
        self.back_button.destroy()
        self.title_label.destroy()
        self.info_label.destroy()
        self.scroll_list.destroy()

    def exit(self):
        self._destroy()
        self.force_render()
