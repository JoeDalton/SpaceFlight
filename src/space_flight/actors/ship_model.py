from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import quaternion  # noqa: F401 - registers np.quaternion; needed before any use below
from panda3d.core import NodePath, Quat

from space_flight import DATAFILES_PATH
from space_flight.actors.model_configuration import load_ship_configuration
from space_flight.global_architecture.asset_manager import gltf_model_tilt_quaternion

if TYPE_CHECKING:
    from pathlib import Path

    from space_flight.game.flight_state import FlightState


@dataclass(frozen=True)
class ModelPlacement:
    """
    How a ship's 3D model is placed on its ship node: the ``model_placement``
    section of the ship's configuration, one entry per model ("cockpit",
    "exterior").

    :param offset: Model position on the ship node
    :param orientation: Model orientation on the ship node
    :param scale: Model scale, or None to leave the model's own
    :param tilt: Whether to compose the orientation with the glTF tilt (see
        gltf_model_tilt_quaternion)
    """

    offset: tuple[float, float, float]
    orientation: np.quaternion
    scale: float | None = None
    tilt: bool = True

    @classmethod
    def from_conf(cls, conf: dict, ship_type: str, is_cockpit: bool) -> ModelPlacement:
        """
        :param conf: A ship's configuration
        :param ship_type: The ship's type (for the error message)
        :param is_cockpit: Whether the cockpit model is placed, not the exterior
        :return: The model's placement
        :raises ValueError: if the configuration does not place that model
        """
        kind = "cockpit" if is_cockpit else "exterior"
        entry = (conf.get("model_placement") or {}).get(kind)
        if entry is None:
            raise ValueError(
                f"{ship_type}'s configuration has no model_placement.{kind}"
            )
        scale = entry.get("scale")
        return cls(
            offset=tuple(float(c) for c in entry.get("offset", (0.0, 0.0, 0.0))),
            orientation=np.quaternion(*entry.get("orientation", (1.0, 0.0, 0.0, 0.0))),
            scale=None if scale is None else float(scale),
            tilt=bool(entry.get("tilt", True)),
        )


_TIE_COCKPIT = "ships/tie_common/cockpit/scene.gltf"

#: (ship type, is_cockpit) -> the glTF file of its model, relative to
#: datafiles/models. Where it sits on the ship is in the ship's configuration
#: (``model_placement``).
_MODELS = {
    ("a-wing", True): "ships/a-wing/cockpit/scene.gltf",
    ("a-wing", False): "ships/a-wing/exterior/scene.gltf",
    ("tie-interceptor", True): _TIE_COCKPIT,
    ("tie-interceptor", False): "ships/tie-interceptor/exterior/scene.gltf",
    ("tie-bomber", True): _TIE_COCKPIT,
    ("tie-bomber", False): "ships/tie-bomber/exterior/scene.gltf",
    ("y-wing", True): "ships/y-wing/cockpit/scene.gltf",
    ("y-wing", False): "ships/y-wing/exterior/scene.gltf",
    ("x-wing", True): "ships/x-wing/cockpit/scene.gltf",
    ("x-wing", False): "ships/x-wing/exterior/scene.gltf",
    ("tie-fighter", True): _TIE_COCKPIT,
    ("tie-fighter", False): "ships/tie-fighter/exterior/scene.gltf",
    ("gr-75", False): "ships/gr-75/exterior/scene.gltf",
    ("cr-90", False): "ships/cr-90/exterior/scene.gltf",
    ("isd", False): "ships/isd/exterior/scene.gltf",
}


def exterior_model_path(ship_type: str) -> Path | None:
    """
    :param ship_type: A ship model's name (e.g. "x-wing")
    :return: The file of its exterior model (what bots fly), None if unknown
    """
    path = _MODELS.get((ship_type, False))
    return None if path is None else DATAFILES_PATH / "models" / path


class AnchoredModel:
    """
    A 3D model placed on a parent node at its offset and orientation.

    :ivar model: The model's node
    :ivar offset: Its position on the parent node
    :ivar orientation: Its orientation on the parent node
    """

    model: NodePath
    offset: np.ndarray
    orientation: np.quaternion

    def anchor_model(self, node: NodePath):
        """
        Anchors the 3D model to its parent node
        """
        self.model.reparent_to(node)
        # The scene lights what is anchored by its position and has it cast
        # shadows (a no-op without a world)
        scene = getattr(self.game, "scene", None)
        if scene is not None:
            scene.track_model(node)
        self.model.setPos(*self.offset)
        self.model.setQuat(
            Quat(
                self.orientation.w,
                self.orientation.x,
                self.orientation.y,
                self.orientation.z,
            )
        )

    def clean(self):
        """
        Cleans the model
        """
        self.model.removeNode()
        self.model = None
        self.game = None


class ShipModel(AnchoredModel):
    def __init__(
        self,
        game: FlightState,
        parent_node: NodePath,
        ship_type: str = "a-wing",
        is_cockpit: bool = True,
        conf: dict | None = None,
    ):
        """
        :param game: The game/flight state
        :param parent_node: The ship node the model is anchored to
        :param ship_type: The ship type
        :param is_cockpit: Whether to show the cockpit rather than the exterior
        :param conf: The ship's configuration, which says where the model sits
            (``model_placement``); loaded from the ship type if None
        :raises NotImplementedError: if the ship type has no such model
        """
        self.game = game
        self.ship_type = ship_type
        path = _MODELS.get((ship_type, is_cockpit))
        if path is None:
            raise NotImplementedError(f"{ship_type=} {is_cockpit=}")
        if conf is None:
            conf = load_ship_configuration(ship_type)
        placement = ModelPlacement.from_conf(conf, ship_type, is_cockpit)
        # Instantiate already-loaded models to a new node
        self.model = self.game.root_node.attachNewNode("ship_model_instance")
        self.game.app.asset_manager.instantiate_3d_model_to_node(
            path=DATAFILES_PATH / "models" / path, parent_node=self.model
        )
        self.offset = np.array(placement.offset)
        self.orientation = placement.orientation
        if placement.tilt:
            self.orientation = self.orientation * gltf_model_tilt_quaternion(self.game)
        if placement.scale is not None:
            self.model.setScale(placement.scale)

        self.anchor_model(parent_node)
