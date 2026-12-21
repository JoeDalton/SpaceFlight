"""
The in-flight comms prompt (see ``Mission.choose``): a question over the
radio and two to four numbered answers, picked with the comms_choice_N keys.

:class:`CommsPrompt` is the prompt's state, in plain Python, so missions and
tests use it without an engine; :class:`CommsPromptView` draws it on the HUD
and follows its changes.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from panda3d.core import TextNode

if TYPE_CHECKING:
    from panda3d.core import NodePath

    from space_flight.global_architecture.simulator import SpaceFlightSimulator

#: The most answers a prompt offers (one comms_choice_N binding each)
MAX_CHOICES = 4

# The answers' lines: below the chatter, left-aligned, in the chatter's yellow
COMMS_Z = -0.45
COMMS_X = -0.6
COMMS_SCALE = 0.06
COMMS_LINE_SPACING = 0.08
COMMS_COLOR = (252 / 255, 212 / 255, 10 / 255, 1)


class CommsPrompt:
    """
    A comms prompt's state: closed, or open on labels with maybe one picked.

    :ivar on_change: Called after every change (the view redraws on it)
    """

    def __init__(self):
        self.text = ""
        self.labels: list[str] = []
        self.speaker: str | None = None
        self.is_open = False
        #: The index of the label picked, None until one is
        self.picked: int | None = None
        self.on_change: Callable[[], None] | None = None

    def _changed(self):
        if self.on_change is not None:
            self.on_change()

    def open(self, text: str, labels: Sequence[str], speaker: str | None = None):
        """Ask text, offering labels (picked by their 0-based index)."""
        self.text = text
        self.labels = list(labels)
        self.speaker = speaker
        self.is_open = True
        self.picked = None
        self._changed()

    def pick(self, index: int):
        """Pick a label; ignored when closed, out of range, or already picked."""
        if not self.is_open or self.picked is not None:
            return
        if 0 <= index < len(self.labels):
            self.picked = index
            self._changed()

    def close(self):
        """Close the prompt and forget its answers."""
        self.text = ""
        self.labels = []
        self.speaker = None
        self.is_open = False
        self.picked = None
        self._changed()


class CommsPromptView:
    """
    Draws a :class:`CommsPrompt`'s answers on the HUD, one numbered line
    each with its bound key (e.g. "[F1] Let them go"), the picked one alone
    once picked.

    :param app: The simulator (for the keys' labels, see InputContext.key_label)
    :param parent: The HUD node the lines hang under
    :param prompt: The prompt to draw
    """

    def __init__(
        self, app: SpaceFlightSimulator, parent: NodePath, prompt: CommsPrompt
    ):
        self.app = app
        self.prompt = prompt
        self.node = TextNode("comms_prompt")
        self.node.setAlign(TextNode.ALeft)
        self.node.setTextColor(*COMMS_COLOR)
        self.node.setShadow(0.05, 0.05)
        self.node.setShadowColor(0, 0, 0, 0.75)
        self.node_path = parent.attachNewNode(self.node)
        self.node_path.setScale(COMMS_SCALE)
        self.node_path.setPos(COMMS_X, 0, COMMS_Z)
        prompt.on_change = self.redraw
        self.redraw()

    def lines(self) -> list[str]:
        """The lines shown: every answer with its key, or the picked one."""
        from space_flight.ui.input_context import InputContext

        prompt = self.prompt
        if not prompt.is_open:
            return []
        lines = []
        for index, label in enumerate(prompt.labels):
            if prompt.picked is not None and index != prompt.picked:
                continue
            key = InputContext.key_label(
                self.app, "flight", f"comms_choice_{index + 1}", fallback=str(index + 1)
            )
            lines.append(f"[{key}] {label}")
        return lines

    def redraw(self):
        self.node.setText("\n".join(self.lines()))

    def clean(self):
        self.prompt.on_change = None
        self.node_path.removeNode()
