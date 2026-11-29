"""
View a ship, loaded by name through ShipModel, with a red sphere whose radius
and position you set by typing in the fields at the top left (press Enter or
click out of a field to apply). Handy for finding where a point of a ship is,
e.g. a wingtip vortex position (``wingtip_vortex_positions`` in the ship's
configuration.yaml), in the ship's frame: X right, Y forward, Z up, metres.

The ship's node is at the world's origin. A second ship (``--second``, its
cockpit or exterior) can be loaded too, with its offset from the first one in
fields as well. Drag the mouse to orbit (left), pan (middle) and zoom (right or
wheel).

Usage:
    poetry run python scripts/ship_viewer.py x-wing
    poetry run python scripts/ship_viewer.py tie-fighter --cockpit
    poetry run python scripts/ship_viewer.py a-wing --radius 0.2 --position 5 0 0
    poetry run python scripts/ship_viewer.py x-wing --second tie-fighter --offset 0 60 0
    poetry run python scripts/ship_viewer.py x-wing --second x-wing --second-cockpit
"""

from __future__ import annotations

import argparse
from types import SimpleNamespace

from direct.gui.DirectGui import DirectEntry
from direct.gui.OnscreenText import OnscreenText
from direct.showbase.ShowBase import ShowBase
from panda3d.core import (
    AmbientLight,
    CardMaker,
    DirectionalLight,
    LineSegs,
    NodePath,
    OrthographicLens,
    TextNode,
    TransparencyAttrib,
)

from space_flight.actors.ship_model import ShipModel
from space_flight.global_architecture.asset_manager import AssetManager
from space_flight.global_architecture.graphics_settings import GraphicsSettings

#: Panda's own unit sphere
SPHERE_MODEL = "models/misc/sphere"
SPHERE_COLOR = (1.0, 0.0, 0.0, 0.6)
DEFAULT_RADIUS_M = 0.2
DEFAULT_POSITION_M = (5.0, 0.0, 0.0)
#: Where a second ship starts, relative to the first: to its right, clear of it
DEFAULT_SECOND_OFFSET_M = (30.0, 0.0, 0.0)
#: How far the camera starts, in radii of the ship's bounding sphere
START_DISTANCE_IN_RADII = 2.5
BACKGROUND_COLOR = (0.08, 0.08, 0.1, 1.0)
#: The axes' trihedron, top right: the axes' colours (X, Y, Z), the texture it is
#: drawn on (pixels) and its card's size on screen (in aspect2d units, the
#: screen being 2 high)
AXES = (
    ("X", (1.0, 0.2, 0.2), (1.0, 0.0, 0.0)),
    ("Y", (0.2, 1.0, 0.2), (0.0, 1.0, 0.0)),
    ("Z", (0.3, 0.5, 1.0), (0.0, 0.0, 1.0)),
)
TRIHEDRON_TEXTURE_SIZE = 256
TRIHEDRON_SIZE = 0.4
TRIHEDRON_MARGIN = 0.05


class ShipViewer(ShowBase):
    """
    A window with one ship at the origin and an editable red sphere.
    """

    def __init__(
        self,
        ship_type: str,
        is_cockpit: bool,
        radius_m: float,
        position_m: tuple[float, float, float],
        second_ship_type: str | None = None,
        second_is_cockpit: bool = False,
        second_offset_m: tuple[float, float, float] = DEFAULT_SECOND_OFFSET_M,
        alternate_model_orientation: bool | None = None,
    ):
        """
        :param ship_type: The ship's name, e.g. "x-wing"
        :param is_cockpit: Whether to show the cockpit model, not the exterior
        :param radius_m: The sphere's initial radius
        :param position_m: The sphere's initial position, in the ship's frame
        :param second_ship_type: The name of a second ship to load, if any
        :param second_is_cockpit: Whether to show its cockpit model
        :param second_offset_m: Its initial position, relative to the first ship
        :param alternate_model_orientation: The graphics setting of the same name
            (the models' tilt, see gltf_model_tilt_quaternion), or None to use
            the user's, as in game
        """
        ShowBase.__init__(self)
        self.setBackgroundColor(*BACKGROUND_COLOR)
        self.asset_manager = AssetManager(app=self)
        # The game's graphics settings: the models' tilt depends on them
        self.graphics_settings = GraphicsSettings()
        if alternate_model_orientation is not None:
            self.graphics_settings.config["compatibility"][
                "alternate_model_orientation"
            ] = alternate_model_orientation
        # What ShipModel asks of the game: the root node, the app, no scene
        self.game = SimpleNamespace(
            app=self, root_node=self.render.attachNewNode("world"), scene=None
        )
        self._add_lights()

        self.ship_node = self.game.root_node.attachNewNode("ship")
        self.ship_node.setPos(0, 0, 0)
        self.ship_model = ShipModel(
            game=self.game,
            parent_node=self.ship_node,
            ship_type=ship_type,
            is_cockpit=is_cockpit,
        )

        self.second_ship_node = None
        self.second_ship_model = None
        if second_ship_type is not None:
            self.second_ship_node = self.game.root_node.attachNewNode("second_ship")
            self.second_ship_model = ShipModel(
                game=self.game,
                parent_node=self.second_ship_node,
                ship_type=second_ship_type,
                is_cockpit=second_is_cockpit,
            )

        self.sphere = self.loader.loadModel(SPHERE_MODEL)
        self.sphere.reparentTo(self.ship_node)
        self.sphere.setColor(*SPHERE_COLOR)
        self.sphere.setTransparency(TransparencyAttrib.MAlpha)
        self.entries: dict[str, DirectEntry] = {}
        self.defaults: dict[str, float] = {}
        self._add_fields(
            {
                "radius": ("radius (m)", radius_m),
                "x": ("x (right)", position_m[0]),
                "y": ("y (forward)", position_m[1]),
                "z": ("z (up)", position_m[2]),
            }
        )
        if self.second_ship_node is not None:
            self._add_fields(
                {
                    "dx": ("ship 2 dx", second_offset_m[0]),
                    "dy": ("ship 2 dy", second_offset_m[1]),
                    "dz": ("ship 2 dz", second_offset_m[2]),
                }
            )
        self.apply_fields()
        self._frame_ship()
        self._build_trihedron()

    def _add_lights(self) -> None:
        ambient = AmbientLight("ambient")
        ambient.setColor((0.45, 0.45, 0.5, 1.0))
        sun = DirectionalLight("sun")
        sun.setColor((1.0, 0.97, 0.9, 1.0))
        sun_np = self.game.root_node.attachNewNode(sun)
        sun_np.setHpr(-35, -45, 0)
        self.game.root_node.setLight(self.game.root_node.attachNewNode(ambient))
        self.game.root_node.setLight(sun_np)

    def _add_fields(self, fields: dict[str, tuple[str, float]]) -> None:
        """
        One labelled entry per value, below the ones already there, top left.

        :param fields: name -> (label, initial value)
        """
        parent = self.a2dTopLeft
        for name, (label, value) in fields.items():
            z = -0.1 - len(self.entries) * 0.09
            OnscreenText(
                text=label,
                parent=parent,
                pos=(0.05, z),
                scale=0.045,
                fg=(1, 1, 1, 1),
                align=TextNode.ALeft,
            )
            self.entries[name] = DirectEntry(
                parent=parent,
                pos=(0.42, 0, z),
                scale=0.05,
                width=7,
                initialText=f"{value:g}",
                numLines=1,
                focus=0,
                command=self.apply_fields,
                focusOutCommand=self.apply_fields,
            )
            self.defaults[name] = value

    def _read_field(self, name: str, fallback: float) -> float:
        """
        :param name: A field's name
        :param fallback: What to keep if the field is not a number (or, for the
            radius, not positive)
        :return: The field's value; the field is rewritten with it
        """
        entry = self.entries[name]
        try:
            value = float(entry.get())
        except ValueError:
            value = fallback
        if name == "radius" and value <= 0.0:
            value = fallback
        entry.enterText(f"{value:g}")
        return value

    def apply_fields(self, _text: str | None = None) -> None:
        """
        Read the fields into the sphere and the second ship. A field that is not
        a number (or a radius that is not positive) is put back to what it was.
        """
        # What each field is now: the first read (before any apply) is the
        # initial value
        current = {
            "radius": self.sphere.getScale()[0],
            **dict(zip("xyz", self.sphere.getPos(), strict=True)),
        }
        if self.second_ship_node is not None:
            current.update(
                dict(
                    zip(("dx", "dy", "dz"), self.second_ship_node.getPos(), strict=True)
                )
            )
        values = {
            name: self._read_field(name, current.get(name, self.defaults[name]))
            for name in self.entries
        }
        self.sphere.setScale(values["radius"])
        self.sphere.setPos(values["x"], values["y"], values["z"])
        if self.second_ship_node is not None:
            self.second_ship_node.setPos(values["dx"], values["dy"], values["dz"])

    def _build_trihedron(self) -> None:
        """
        The world's axes (X right, Y forward, Z up), drawn on a texture by their
        own camera and shown on a card in the top right of the screen. They turn
        with the main camera's orientation only: not its position.
        """
        buffer = self.win.makeTextureBuffer(
            "trihedron", TRIHEDRON_TEXTURE_SIZE, TRIHEDRON_TEXTURE_SIZE
        )
        buffer.setClearColor((0.0, 0.0, 0.0, 0.0))
        # Its own scene graph, apart from the main one: only its camera sees it
        scene = NodePath("trihedron_scene")
        scene.setLightOff()
        lens = OrthographicLens()
        lens.setFilmSize(3.2, 3.2)
        camera = self.makeCamera(buffer, scene=scene, lens=lens)
        camera.reparentTo(scene)
        camera.setPos(0, -10, 0)
        # The axes turn about the origin: in the camera's frame they are where the
        # world's would be seen from the main camera
        self.trihedron = scene.attachNewNode("trihedron")
        for name, color, direction in AXES:
            lines = LineSegs()
            lines.setThickness(5.0)
            lines.setColor(*color, 1.0)
            lines.moveTo(0, 0, 0)
            lines.drawTo(*direction)
            self.trihedron.attachNewNode(lines.create())
            tip = self.loader.loadModel(SPHERE_MODEL)
            tip.reparentTo(self.trihedron)
            tip.setScale(0.09)
            tip.setPos(*direction)
            tip.setColor(*color, 1.0)
            label = TextNode(f"label_{name}")
            label.setText(name)
            label.setTextColor(*color, 1.0)
            label.setAlign(TextNode.ACenter)
            label_np = self.trihedron.attachNewNode(label)
            label_np.setScale(0.32)
            label_np.setPos(*(1.3 * c for c in direction))
            label_np.setBillboardPointEye()

        maker = CardMaker("trihedron_card")
        maker.setFrame(-1, 1, -1, 1)
        card = self.a2dTopRight.attachNewNode(maker.generate())
        half = TRIHEDRON_SIZE / 2
        card.setScale(half)
        card.setPos(-TRIHEDRON_MARGIN - half, 0, -TRIHEDRON_MARGIN - half)
        card.setTexture(buffer.getTexture())
        card.setTransparency(TransparencyAttrib.MAlpha)
        self.taskMgr.add(self._turn_trihedron, "turn-trihedron")

    def _turn_trihedron(self, task):
        """
        Give the trihedron the inverse of the main camera's orientation.
        """
        orientation = self.camera.getQuat(self.render)
        orientation.invertInPlace()
        self.trihedron.setQuat(orientation)
        return task.cont

    def _frame_ship(self) -> None:
        """
        Put the camera back far enough to see the whole ship, whatever its size.
        """
        bounds = self.game.root_node.getBounds()
        radius = bounds.getRadius() if not bounds.isEmpty() else 10.0
        distance = max(radius, 1.0) * START_DISTANCE_IN_RADII
        self.trackball.node().setPos(0, distance, 0)
        self.trackball.node().setOrigin(self.ship_node.getPos())
        self.camLens.setNearFar(distance / 500, distance * 50)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("ship", help='The ship\'s name, e.g. "x-wing"')
    parser.add_argument(
        "--cockpit", action="store_true", help="Show its cockpit, not its exterior"
    )
    parser.add_argument(
        "--second", metavar="SHIP", help="Load a second ship, by name, as well"
    )
    parser.add_argument(
        "--second-cockpit",
        action="store_true",
        help="Show the second ship's cockpit, not its exterior",
    )
    parser.add_argument(
        "--offset",
        type=float,
        nargs=3,
        default=DEFAULT_SECOND_OFFSET_M,
        metavar=("DX", "DY", "DZ"),
        help="The second ship's initial position relative to the first",
    )
    parser.add_argument(
        "--alternate-model-orientation",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Override the graphics setting of that name (the models' tilt); "
        "by default the game's, from the user's graphics.yaml",
    )
    parser.add_argument("--radius", type=float, default=DEFAULT_RADIUS_M)
    parser.add_argument(
        "--position",
        type=float,
        nargs=3,
        default=DEFAULT_POSITION_M,
        metavar=("X", "Y", "Z"),
    )
    args = parser.parse_args()
    ShipViewer(
        ship_type=args.ship,
        is_cockpit=args.cockpit,
        radius_m=args.radius,
        position_m=tuple(args.position),
        second_ship_type=args.second,
        second_is_cockpit=args.second_cockpit,
        second_offset_m=tuple(args.offset),
        alternate_model_orientation=args.alternate_model_orientation,
    ).run()


if __name__ == "__main__":
    main()
