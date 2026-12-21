"""
The campaign's saved state and its files: what a playthrough remembers between
missions, the save slot holding it with its history of checkpoints, and one
JSON file per slot in ``user_data/saves/``.

Files are written atomically (temporary file, then rename), so a crash while
saving leaves the previous save intact. A file from another
:data:`SCHEMA_VERSION`, or one that does not parse, is reported as
incompatible and never migrated.

Every file function works in :data:`SAVES_PATH`, read when it is called: tests
point it at their own folder (the ``saves`` fixture).
"""

from __future__ import annotations

import copy
import json
import os
import re
import secrets
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

from space_flight import SAVES_PATH

#: Bumped on any change to the saved format; older saves become incompatible
SCHEMA_VERSION = 1

Difficulty = Literal["easy", "normal", "hard"]
Status = Literal["active", "failed", "finished"]
FlagValue = bool | int | str


# ---------------------------------------------------------------------------
# The state
# ---------------------------------------------------------------------------


@dataclass
class CampaignState:
    """
    Everything a playthrough carries from one mission to the next; as JSON,
    ``dataclasses.asdict`` of it.

    :param campaign_id: The campaign's id (see space_flight.campaign.CAMPAIGNS)
    :param difficulty: Sets the rewind and failure rules (see rules)
    :param flags: Story flags set by the missions
    :param loyalty: Loyalty scores, keyed by faction or teammate name
    :param npcs: Whether each named character is alive (False once killed in
        a mission that was won); a name missing is alive
    :param unlocked_ships: Ship types the player may fly, sorted (see unlock)
    :param completed_missions: Mission ids won, in order
    :param status: active, failed (Hard campaign lost) or finished
    """

    campaign_id: str
    difficulty: Difficulty
    flags: dict[str, FlagValue] = field(default_factory=dict)
    loyalty: dict[str, int] = field(default_factory=dict)
    npcs: dict[str, bool] = field(default_factory=dict)
    unlocked_ships: list[str] = field(default_factory=list)
    completed_missions: list[str] = field(default_factory=list)
    status: Status = "active"

    def copy(self) -> CampaignState:
        """A deep copy: writes to it never reach this state."""
        return copy.deepcopy(self)

    def unlock(self, *ships: str) -> None:
        """Let the player fly these ships too (kept sorted, each once)."""
        self.unlocked_ships = sorted({*self.unlocked_ships, *ships})


@dataclass
class ChoiceRecord:
    """
    One logged choice, for the campaign menu's recap.

    :param mission_id: The mission it was made in
    :param key: What changed, e.g. "flag:spared" or "choice:fork"
    :param value: Its new value
    :param label: Readable text, e.g. "Spared the convoy"
    """

    mission_id: str
    key: str
    value: FlagValue
    label: str


@dataclass
class Checkpoint:
    """
    A won mission: the state before it was played, and the choices made in it.

    :param mission_id: The mission won
    :param state_before: The campaign state it started from (replays and
        rewinds start from it)
    :param choices: The choices logged during the winning attempt
    """

    mission_id: str
    state_before: CampaignState
    choices: list[ChoiceRecord] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> Checkpoint:
        return cls(
            mission_id=data["mission_id"],
            state_before=CampaignState(**data["state_before"]),
            choices=[ChoiceRecord(**choice) for choice in data["choices"]],
        )


@dataclass
class SaveSlot:
    """
    One playthrough, saved as one file.

    :param slot_id: File name stem (see new_slot_id)
    :param display_name: Name of the save (e.g. "Pilot 2")
    :param created_utc: ISO timestamp of its creation
    :param updated_utc: ISO timestamp of its last change
    :param current: The state the next mission starts from
    :param history: One checkpoint per mission won, in order
    :param schema_version: The format it was saved in
    """

    slot_id: str
    display_name: str
    created_utc: str
    updated_utc: str
    current: CampaignState
    history: list[Checkpoint] = field(default_factory=list)
    schema_version: int = SCHEMA_VERSION

    @classmethod
    def from_dict(cls, data: dict) -> SaveSlot:
        return cls(
            **{
                **data,
                "current": CampaignState(**data["current"]),
                "history": [Checkpoint.from_dict(c) for c in data["history"]],
            }
        )


# ---------------------------------------------------------------------------
# The save files
# ---------------------------------------------------------------------------


class IncompatibleSaveError(Exception):
    """A save file this version cannot read (other schema, or corrupt)."""


def new_slot_id(display_name: str) -> str:
    """
    A fresh, file-name-safe slot id.

    :param display_name: The save's name
    :return: The name slugified (lowercase, dashes), a dash and 6 random hex digits
    """
    slug = re.sub(r"[^a-z0-9]+", "-", display_name.lower()).strip("-") or "slot"
    return f"{slug}-{secrets.token_hex(3)}"


def _path(slot_id: str) -> Path:
    return SAVES_PATH / f"{slot_id}.json"


def save_slot(slot: SaveSlot) -> Path:
    """
    Write a slot atomically, creating the saves folder if needed.

    :return: The file written
    """
    SAVES_PATH.mkdir(parents=True, exist_ok=True)
    path = _path(slot.slot_id)
    with tempfile.NamedTemporaryFile(
        "w", dir=SAVES_PATH, suffix=".tmp", delete=False, encoding="utf-8"
    ) as tmp:
        json.dump(asdict(slot), tmp, indent=2)
    os.replace(tmp.name, path)
    return path


def load_slot(slot_id: str) -> SaveSlot:
    """
    Read a slot.

    :raises IncompatibleSaveError: another schema version, or a corrupt file
    """
    path = _path(slot_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise IncompatibleSaveError(f"{path.name}: unreadable ({error})") from error
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise IncompatibleSaveError(f"{path.name}: not schema {SCHEMA_VERSION}")
    try:
        return SaveSlot.from_dict(data)
    except (KeyError, TypeError, ValueError) as error:
        raise IncompatibleSaveError(f"{path.name}: malformed ({error})") from error


def list_slots() -> list[tuple[str, SaveSlot | None]]:
    """
    Every save file, as (slot id, its slot): the readable ones most recently
    updated first, then the incompatible ones (slot None), by id.
    """
    if not SAVES_PATH.is_dir():
        return []
    readable, incompatible = [], []
    for path in SAVES_PATH.glob("*.json"):
        try:
            readable.append((path.stem, load_slot(path.stem)))
        except IncompatibleSaveError:
            incompatible.append((path.stem, None))
    readable.sort(key=lambda item: item[1].updated_utc, reverse=True)
    return readable + sorted(incompatible)


def delete_slot(slot_id: str) -> None:
    """Delete a slot's file (no-op if it is already gone)."""
    _path(slot_id).unlink(missing_ok=True)
