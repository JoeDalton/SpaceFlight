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

Two generators, each behind a button at the bottom left, work from the first
ship's configuration:

- "Wingtip vortices" (``wingtip_vortex_positions``) flies the ship round a
  circle, banked, at the angle of attack and air density of the fields, so its
  tips leave their trails as in game. Zoom out to see the circle. Switching it
  off puts the ship back at the origin.
- "Laser fire" (``cannon_positions``, ``laser_fire_rate``, ``laser_color``,
  ``laser_base_range_m``) fires the ship's bolts forward, cannon after cannon.

A button is disabled when the ship's configuration has nothing for it.

Usage:
    poetry run python scripts/ship_viewer.py x-wing
    poetry run python scripts/ship_viewer.py tie-fighter --cockpit
    poetry run python scripts/ship_viewer.py a-wing --radius 0.2 --position 5 0 0
    poetry run python scripts/ship_viewer.py x-wing --second tie-fighter --offset 0 60 0
    poetry run python scripts/ship_viewer.py x-wing --second x-wing --second-cockpit
"""

from __future__ import annotations

import argparse
import dataclasses
import math
from types import SimpleNamespace

import numpy as np
from direct.gui.DirectGui import DGG, DirectButton, DirectCheckButton, DirectEntry
from direct.gui.OnscreenText import OnscreenText
from direct.showbase.ShowBase import ShowBase
from panda3d.core import (
    AmbientLight,
    CardMaker,
    ClockObject,
    DirectionalLight,
    LineSegs,
    NodePath,
    OrthographicLens,
    TextNode,
    TransparencyAttrib,
    Vec3,
)
from world_builder.world import World
from world_builder.world_file import parse_world

from space_flight.actors.model_configuration import load_ship_configuration
from space_flight.actors.ship_model import ShipModel
from space_flight.fx.wingtip_vortex import (
    AOA_FULL_DEG,
    WingtipVortexFX,
    load_wingtip_positions,
)
from space_flight.game.render_origin import RenderOrigin
from space_flight.global_architecture.asset_manager import AssetManager
from space_flight.global_architecture.graphics_settings import GraphicsSettings
from space_flight.scenes.scenes import Scene, SceneSolarSystem
from space_flight.weapons.laser_cannon import (
    GLOW_TINTS,
    LASER_SPEED_MPS,
    build_laser_visual,
)

#: Panda's own unit sphere
SPHERE_MODEL = "models/misc/sphere"
SPHERE_COLOR = (1.0, 0.0, 0.0, 0.6)
DEFAULT_RADIUS_M = 0.2
DEFAULT_POSITION_M = (5.0, 0.0, 0.0)
DEFAULT_SECOND_OFFSET_M = (0.0, 0.0, 0.0)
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
#: The light the viewer's lights stand for, as the world's ``light_at`` gives it
#: (direct sun, ambient sky): the vortices' trails take it
SUN_LIGHT = (2.6, 2.55, 2.4)
SKY_LIGHT = (0.45, 0.45, 0.5)
#: The WorldBuilder world the ships are shown in (see build_world): the game's
#: home planet's air, its sky and a sun, nothing else. The ship floats this high
#: above the ground, the sun this far above the horizon
WORLD_FILE = SceneSolarSystem.WORLD_PATH
WORLD_BODY = SceneSolarSystem.PLANET
WORLD_ALTITUDE_M = 3000.0
WORLD_SUN_DIRECTION = (0.5, -0.4, 0.75)
#: The vortex generator: the ship flies a banked circle, from the origin and
#: heading +Y, turning right. The defaults of its fields: the angle of attack
#: and the air density the vortices emit by, the speed and the circle's radius
DEFAULT_AOA_DEG = AOA_FULL_DEG
DEFAULT_AIR_DENSITY = 1.0
DEFAULT_FLIGHT_SPEED_MPS = 40.0
DEFAULT_TURN_RADIUS_M = 30.0
BANK_DEG = 60.0
#: Fields whose value must be above (strict) or at least a minimum
FIELD_MINIMUMS = {
    "radius": (0.0, True),
    "speed": (0.0, True),
    "turn_r": (0.0, True),
    "density": (0.0, False),
}
TRIHEDRON_TEXTURE_SIZE = 256
TRIHEDRON_SIZE = 0.4
TRIHEDRON_MARGIN = 0.05


class ViewerScene:
    """
    What the effects ask of a game's scene: the same air everywhere and the
    viewer's own light, and nothing to track.
    """

    def __init__(self):
        self.density = DEFAULT_AIR_DENSITY
        #: WorldBuilder's world, when the ships are lit by it (see build_world)
        self.world: World | None = None

    def air_density(self, position) -> float:
        return self.density

    def light_at(self, position) -> tuple[np.ndarray, np.ndarray]:
        return np.array(SUN_LIGHT), np.array(SKY_LIGHT)

    def track_model(self, node) -> None:
        """Light the model as the game does (see Scene.track_model)."""
        if self.world is not None:
            self.world.track_light(
                node,
                cast=Scene.MODELS_CAST_SHADOWS,
                shader=Scene.MODELS_USE_WORLD_SHADER,
            )

    def track_translucent(self, node) -> None:
        pass

    def untrack_translucent(self, node) -> None:
        pass


class FlyingShip:
    """
    The viewer's ship as the effects read a ship in game (``position``, ``speed``,
    ``right``, ``forward``, ``up``, ``angle_of_attack_deg``), flying a banked
    circle on request.
    """

    def __init__(self, node: NodePath, game: SimpleNamespace):
        """
        :param node: The ship's node
        :param game: The viewer's game (root node, render origin)
        """
        self.node = node
        self.game = game
        self.angle_of_attack_deg = 0.0
        self.reset()

    def fly(self, elapsed_s: float, speed_mps: float, turn_radius_m: float) -> None:
        """
        Put the ship where a right turn of the given radius, flown at that speed
        from the origin heading +Y, has taken it after some time. Banked into the
        turn.

        :param elapsed_s: The time since it started
        :param speed_mps: Its speed
        :param turn_radius_m: The circle's radius
        """
        angle = speed_mps * elapsed_s / turn_radius_m
        self.node.setPos(
            turn_radius_m * (1.0 - math.cos(angle)), turn_radius_m * math.sin(angle), 0
        )
        self.node.setHpr(-math.degrees(angle), 0, BANK_DEG)
        self._read()
        self.speed = speed_mps * self.forward

    def reset(self) -> None:
        """
        Back at the origin, at rest and level.
        """
        self.node.setPos(0, 0, 0)
        self.node.setHpr(0, 0, 0)
        self._read()
        self.speed = np.zeros(3)

    def _read(self) -> None:
        root = self.game.root_node
        self.position = self.game.render_origin.to_world(self.node.getPos(root))
        self.right = np.array(root.getRelativeVector(self.node, Vec3(1, 0, 0)))
        self.forward = np.array(root.getRelativeVector(self.node, Vec3(0, 1, 0)))
        self.up = np.array(root.getRelativeVector(self.node, Vec3(0, 0, 1)))


class LaserGenerator:
    """
    Fires a ship's laser bolts as its configuration says: from each of its
    ``cannon_positions`` in turn, forward, at its ``laser_fire_rate``, in its
    ``laser_color``, each lasting ``laser_base_range_m`` of travel. The bolts are
    the game's (:func:`build_laser_visual`), coasting in a straight line.
    """

    def __init__(self, game: SimpleNamespace, ship_node: NodePath, conf: dict):
        """
        :param game: The viewer's game
        :param ship_node: The ship's node
        :param conf: The ship's configuration
        """
        self.game = game
        self.ship_node = ship_node
        self.cannon_nodes = []
        for position in conf["cannon_positions"]:
            node = ship_node.attachNewNode("cannon")
            node.setPos(*position)
            self.cannon_nodes.append(node)
        self.fire_delay_s = 1.0 / conf["laser_fire_rate"]
        self.life_time_s = conf["laser_base_range_m"] / LASER_SPEED_MPS
        self.color = GLOW_TINTS[conf["laser_color"]]
        self.next_cannon = 0
        self.last_fire_s = -math.inf
        #: (node, start position, velocity, launch time) of the bolts in flight
        self.bolts: list[tuple[NodePath, np.ndarray, np.ndarray, float]] = []

    def update(self, now_s: float, ship_speed_mps: np.ndarray) -> None:
        """
        Fire what the rate asks for, move the bolts and remove those that have
        reached the end of their range.

        :param now_s: The current time
        :param ship_speed_mps: The ship's velocity, which its bolts add to theirs
        """
        if now_s - self.last_fire_s >= self.fire_delay_s:
            self.last_fire_s = now_s
            self._fire(now_s, ship_speed_mps)
        origin = self.game.render_origin
        alive = []
        for node, start, velocity, launch_s in self.bolts:
            elapsed_s = now_s - launch_s
            if elapsed_s > self.life_time_s:
                node.removeNode()
                continue
            node.setPos(*origin.to_local(start + velocity * elapsed_s))
            alive.append((node, start, velocity, launch_s))
        self.bolts = alive

    def _fire(self, now_s: float, ship_speed_mps: np.ndarray) -> None:
        root = self.game.root_node
        origin = self.game.render_origin
        cannon = self.cannon_nodes[self.next_cannon]
        self.next_cannon = (self.next_cannon + 1) % len(self.cannon_nodes)
        start = origin.to_world(cannon.getPos(root))
        forward = np.array(root.getRelativeVector(self.ship_node, Vec3(0, 1, 0)))
        velocity = LASER_SPEED_MPS * forward + ship_speed_mps
        node = build_laser_visual(self.game, start, velocity, self.color)
        node.setPos(*origin.to_local(start))
        self.bolts.append((node, start, velocity, now_s))

    def clean(self) -> None:
        """
        Remove the bolts and the cannon nodes.
        """
        for node, *_ in self.bolts:
            node.removeNode()
        self.bolts = []
        for node in self.cannon_nodes:
            node.removeNode()
        self.cannon_nodes = []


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
        use_world: bool = True,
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
        :param use_world: Light the ships with WorldBuilder's model shader, in
            the game's atmosphere and sun (build_world), not Panda3D's lights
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
        # What the models and the effects ask of the game
        root_node = self.render.attachNewNode("world")
        self.scene = ViewerScene()
        self.game = SimpleNamespace(
            app=self,
            root_node=root_node,
            render_origin=RenderOrigin(root_node),
            game_time=SimpleNamespace(
                get_current_time=ClockObject.getGlobalClock().getFrameTime
            ),
            method_lists={},
            scene=self.scene,
        )
        if use_world:
            self.scene.world = self._build_world()
        else:
            self._add_lights()

        self.ship_conf = load_ship_configuration(ship_type)
        self.wingtips = load_wingtip_positions(self.ship_conf)
        self.ship_node = self.game.root_node.attachNewNode("ship")
        self.ship_node.setPos(0, 0, 0)
        self.ship_model = ShipModel(
            game=self.game,
            parent_node=self.ship_node,
            ship_type=ship_type,
            is_cockpit=is_cockpit,
            conf=self.ship_conf,
        )
        self.flyer = FlyingShip(self.ship_node, self.game)
        self.vortex_fx: WingtipVortexFX | None = None
        self.laser: LaserGenerator | None = None
        self.flight_start_s = 0.0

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
        #: The fields' values, as last applied
        self.values: dict[str, float] = {}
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
        if self.wingtips:
            self._add_fields(
                {
                    "aoa": ("AoA (deg)", DEFAULT_AOA_DEG),
                    "density": ("air density", DEFAULT_AIR_DENSITY),
                    "speed": ("speed (m/s)", DEFAULT_FLIGHT_SPEED_MPS),
                    "turn_r": ("turn radius (m)", DEFAULT_TURN_RADIUS_M),
                }
            )
        self.apply_fields()
        self._add_toggles()
        self._add_camera_button()
        self._frame_ship()
        self._build_trihedron()
        self.taskMgr.add(self._update, "viewer-update", sort=10)

    def _build_world(self) -> World:
        """
        The simplest WorldBuilder world that shades the ships as in game: the
        game's home planet with its air and sky and a sun, and no clouds, no
        sea; its ground is hidden. The planet's centre is below the ship so
        that it floats WORLD_ALTITUDE_M above the ground, up being +Z.

        :return: The world, updated every frame (see _update)
        """
        spec = parse_world(WORLD_FILE)
        planet = next(body for body in spec.bodies if body.name == WORLD_BODY)
        planet = dataclasses.replace(
            planet,
            climate=dataclasses.replace(planet.climate, weather=None),
            ocean=None,
            position_m=(0.0, 0.0, -(planet.spec.radius_m + WORLD_ALTITUDE_M)),
        )
        # The world's star, as far from the planet as in the file, toward
        # WORLD_SUN_DIRECTION
        star = next(body for body in spec.bodies if body.star is not None)
        home = next(body for body in spec.bodies if body.name == WORLD_BODY)
        distance = float(np.linalg.norm(np.subtract(star.position_m, home.position_m)))
        toward = np.asarray(WORLD_SUN_DIRECTION, dtype=np.float64)
        toward /= np.linalg.norm(toward)
        star = dataclasses.replace(
            star, position_m=tuple(np.asarray(planet.position_m) + toward * distance)
        )
        world = World(
            self,
            [planet, star],
            sky=spec.sky,
            settings=self.graphics_settings.world_settings(),
            light_scale=SceneSolarSystem.LIGHT_SCALE,
            clock=ClockObject.getGlobalClock().getFrameTime,
            backend="thread",
            collision_mask=None,
        )
        world.bodies[0].terrain.root.hide()
        return world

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
            self.values[name] = value

    def _read_field(self, name: str) -> float:
        """
        :param name: A field's name
        :return: The field's value; the field is rewritten with it. What the field
            had before is kept if it is not a number (or not above its minimum)
        """
        entry = self.entries[name]
        try:
            value = float(entry.get())
        except ValueError:
            value = self.values[name]
        if name in FIELD_MINIMUMS:
            minimum, strict = FIELD_MINIMUMS[name]
            if value < minimum or (strict and value == minimum):
                value = self.values[name]
        entry.enterText(f"{value:g}")
        return value

    def apply_fields(self, _text: str | None = None) -> None:
        """
        Read the fields into the sphere, the second ship and the generators. A
        field that is not a number (or not above its minimum) is put back to what
        it was.
        """
        self.values = {name: self._read_field(name) for name in self.entries}
        values = self.values
        self.sphere.setScale(values["radius"])
        self.sphere.setPos(values["x"], values["y"], values["z"])
        if self.second_ship_node is not None:
            self.second_ship_node.setPos(values["dx"], values["dy"], values["dz"])

    def _add_toggles(self) -> None:
        """
        The buttons that switch the generators on and off, bottom left. A
        generator the ship's configuration has nothing for is disabled.
        """
        has_cannons = "cannon_positions" in self.ship_conf
        toggles = (
            ("Wingtip vortices", self._toggle_vortices, bool(self.wingtips)),
            ("Laser fire", self._toggle_laser, has_cannons),
        )
        for row, (label, command, available) in enumerate(toggles):
            DirectCheckButton(
                parent=self.a2dBottomLeft,
                text=label if available else f"{label} (not in the config)",
                text_fg=(1, 1, 1, 1) if available else (0.5, 0.5, 0.5, 1),
                text_align=TextNode.ALeft,
                pos=(0.12, 0, 0.1 + row * 0.1),
                scale=0.05,
                command=command,
                state=DGG.NORMAL if available else DGG.DISABLED,
                frameColor=(0.2, 0.2, 0.25, 1),
                boxPlacement="left",
            )

    def _add_camera_button(self) -> None:
        """
        A button that puts the camera at the world's origin (the ship's), above
        the generators' ones.
        """
        DirectButton(
            parent=self.a2dBottomLeft,
            text="Camera to 0,0,0",
            text_fg=(1, 1, 1, 1),
            pos=(0.3, 0, 0.3),
            scale=0.05,
            command=self._camera_to_origin,
            # A raised, padded frame that darkens when pressed and lightens under
            # the mouse: (normal, pressed, rollover, disabled)
            relief=DGG.RAISED,
            borderWidth=(0.12, 0.12),
            pad=(0.6, 0.35),
            frameColor=(
                (0.28, 0.3, 0.38, 1),
                (0.15, 0.16, 0.22, 1),
                (0.38, 0.4, 0.5, 1),
                (0.2, 0.2, 0.2, 1),
            ),
        )

    def _camera_to_origin(self) -> None:
        """
        Put the camera at the origin, looking along +Y (the ship's forward, Z up).
        Dragging the mouse then turns it about there.
        """
        trackball = self.trackball.node()
        trackball.setPos(0, 0, 0)
        trackball.setHpr(0, 0, 0)
        # Turn about the camera itself, not about the ship's centre
        trackball.setOrigin(Vec3(0, 0, 0))

    def _toggle_vortices(self, on: bool) -> None:
        """
        Start flying the ship round its circle with its wingtip vortices on, or
        stop and put it back at the origin (what its trails left fades out).
        """
        if on:
            self.flight_start_s = self.game.game_time.get_current_time()
            self.vortex_fx = WingtipVortexFX(
                game=self.game, owner=self.flyer, positions=self.wingtips
            )
        else:
            self.vortex_fx.clean()
            self.vortex_fx = None
            self.flyer.reset()

    def _toggle_laser(self, on: bool) -> None:
        """
        Start or stop firing the ship's lasers.
        """
        if on:
            self.laser = LaserGenerator(self.game, self.ship_node, self.ship_conf)
        else:
            self.laser.clean()
            self.laser = None

    def _update(self, task):
        """
        Every frame: fly the ship, run the generators and the effects' own tasks.
        """
        now_s = self.game.game_time.get_current_time()
        if self.scene.world is not None:
            self.scene.world.update((0.0, 0.0, 0.0))
        if self.vortex_fx is not None:
            self.scene.density = self.values["density"]
            self.flyer.angle_of_attack_deg = self.values["aoa"]
            self.flyer.fly(
                now_s - self.flight_start_s,
                self.values["speed"],
                self.values["turn_r"],
            )
            self.vortex_fx.update()
        if self.laser is not None:
            self.laser.update(now_s, self.flyer.speed)
        for methods in list(self.game.method_lists.values()):
            for method in methods:
                method()
        return task.cont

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
    parser.add_argument(
        "--world",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Light the ships with WorldBuilder's model shader in the game's "
        "atmosphere and sun (default), or with plain Panda3D lights (--no-world)",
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
        use_world=args.world,
    ).run()


if __name__ == "__main__":
    main()
