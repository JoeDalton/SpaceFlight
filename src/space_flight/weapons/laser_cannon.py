from __future__ import annotations

import contextlib
import uuid
from typing import TYPE_CHECKING, Tuple

import numpy as np
import quaternion
from panda3d.core import (
    BoundingSphere,
    CardMaker,
    ColorBlendAttrib,
    CullFaceAttrib,
    LPoint3,
    NodePath,
    Point3,
    PointLight,
    Quat,
    Vec3,
)
from world_builder.clouds.cover import no_cover
from world_builder.depth import depth_mode_input

from space_flight import DATAFILES_PATH
from space_flight.fx import load_glsl_shader
from space_flight.game.collisions import attach_collision_segment
from space_flight.utils import (
    build_axis_billboard_quat,
    build_orthogonal_basis,
    magnitude,
    sample_direction_in_cone,
)
from space_flight.weapons import ION, PHYSICAL, Munition, Weapon

if TYPE_CHECKING:
    from space_flight.actors.energy import EnergySystem
    from space_flight.actors.fighter import Fighter
    from space_flight.actors.major_ship.turret import Turret
    from space_flight.game.flight_state import FlightState

LASER_SPEED_MPS = 2000.0
SQT2_S = np.sqrt(2.0) / 2.0
LIGHT_ATTENUATION = (1, 0.05, 0)

# --- Capsule-impostor look -------------------------------------------------- #
#: Length of the glowing bolt core, world units.
LASER_LENGTH = 15.0
#: Radius of the white-hot core, world units.
CORE_RADIUS = 0.05
#: Radius of the soft coloured halo around the core, world units.
GLOW_RADIUS = 0.2

#: GLOBAL TOGGLE — whether each bolt carries its own dynamic PointLight.
#: The capsule impostor already looks self-lit, so the light only matters for
#: casting coloured light onto nearby hulls. Hundreds of live bolts means
#: hundreds of dynamic lights, which is the real cost here (far more than the
#: geometry), so flip this to False to drop them wholesale.
EMIT_LASER_LIGHT = False

#: Halo tint per configured laser colour (a touch off-primary reads better as a
#: glow than a pure primary). Ion cannons always fire ion bolts,
#: whatever the ship's laser_color.
GLOW_TINTS = {
    "red": Vec3(1.0, 0.05, 0.05),
    "green": Vec3(0.1, 1.0, 0.15),
    "blue": Vec3(0.2, 0.45, 1.0),
    "ion": Vec3(0.35, 0.75, 1.0),
}
#: Colour of each bolt's optional dynamic light (see EMIT_LASER_LIGHT), per
#: laser colour
LIGHT_COLORS = {
    "red": (1.0, 0.0, 0.0, 1.0),
    "green": (0.0, 1.0, 0.0, 1.0),
    "blue": (0.0, 0.0, 1.0, 1.0),
    "ion": (0.3, 0.6, 1.0, 1.0),
}


class LaserCannon(Weapon):
    """
    A rate-limited multi-cannon gun. Cycles through its cannon nodes, aims each
    shot via the parent's auto-aim (falling back to nose-forward), deviates it
    randomly within the deviation cone, spawns a :class:`LaserShot` and plays
    the fire sound.

    A gun powered by an energy system (a fighter's) spends laser energy on each
    bolt, cannot fire without enough, and hits harder on a well-charged gauge.

    Ion cannons fire blue ion bolts, which drain shields and energy instead of
    damaging hulls (see :mod:`space_flight.weapons`).
    """

    def __init__(
        self,
        game: FlightState,
        parent: Fighter | Turret,
        parent_node: NodePath | None = None,
        energy: EnergySystem | None = None,
        deviation_cone_deg: float = 0.0,
        damage_multiplier: float = 1.0,
        damage_type: str = PHYSICAL,
    ):
        """
        :param game: The game/flight state
        :param parent: The emitter pawn
        :param parent_node: Node the cannons are attached to; defaults to the
            parent's node
        :param energy: The energy system powering the gun, None for unlimited
            power
        :param deviation_cone_deg: Half-angle of the cone within which each
            shot deviates randomly from its aimed direction (0 = no deviation)
        :param damage_multiplier: Scales the damage of every bolt
        :param damage_type: The bolts' damage type, PHYSICAL or ION
        """
        fire_delay = 1.0 / parent.conf["laser_fire_rate"]
        super().__init__(
            game,
            parent,
            parent_node,
            fire_delay=fire_delay,
            damage_multiplier=damage_multiplier,
        )
        self.energy = energy
        self.damage_type = damage_type
        self.deviation_cone_rad = np.deg2rad(deviation_cone_deg)

        # Cannon configuration
        cannon_positions = self.parent.conf["cannon_positions"]
        self.n_cannon = len(cannon_positions)
        self.cannon_nodes = []
        for cannon_idx in range(self.n_cannon):
            # Create a dummy node to attach models
            node = NodePath("player_node")
            node.reparentTo(self.parent_node)
            node.set_pos(*cannon_positions[cannon_idx])
            self.cannon_nodes.append(node)

        # Laser configuration
        self.shot_power = self.parent.conf["shot_power"]
        self.laser_base_range_m = self.parent.conf["laser_base_range_m"]
        self.life_time_s = self.laser_base_range_m / LASER_SPEED_MPS
        color = "ion" if damage_type == ION else self.parent.conf["laser_color"]

        # Sound initialization
        sound_file = DATAFILES_PATH / self.parent.conf["laser_sound"]
        self.sound_pool = self.game.app.asset_manager.get_asset(
            asset_type="3d_sound",
            path=sound_file,
        )

        # Prepare laser look
        if color not in LIGHT_COLORS:
            raise ValueError(f"Unknown laser colour {color!r}")
        self.light_color = LIGHT_COLORS[color]
        # Halo tint fed to the capsule shader (self-lit; no sprite texture).
        self.laser_color_rgb = GLOW_TINTS[color]

        # Initialize cannon cycling
        self.current_next_cannon_idx = 0

    def fire(self):
        # No bolt without enough laser energy (checked first so a refused shot
        # does not consume the reload gate)
        if self.energy is not None and not self.energy.can_fire_laser():
            return
        # Fire at the prescribed rate (reload gate on the Weapon base)
        if not self._ready_to_fire():
            return

        # Damage bonus from the laser gauge, read before the bolt drains it
        shot_power = self.shot_power
        if self.energy is not None:
            shot_power *= self.energy.laser_damage_factor()
            self.energy.consume_laser_shot()

        # Compute start position (world frame, float64, see RenderOrigin)
        start_position = self.game.render_origin.to_world(
            self.cannon_nodes[self.current_next_cannon_idx].get_pos(self.game.root_node)
        )
        # Get shot direction from auto-aim, if any
        try:
            shot_dir = self.parent.auto_aim.compute_shot_direction(
                start_position=start_position
            )
        except AttributeError:
            shot_dir = np.array(self.parent.forward, dtype=float)
        if self.deviation_cone_rad > 0.0:
            shot_dir = sample_direction_in_cone(
                *build_orthogonal_basis(shot_dir),
                half_angle_rad=self.deviation_cone_rad,
            )
        # Non relativistic projectiles: they are emitted from a possibly moving gun
        shot_speed = LASER_SPEED_MPS * shot_dir + self.parent.speed

        # Spawn laser shot
        self._spawn_munition(
            LaserShot,
            start_position,
            shot_speed,
            shot_power,
            self.life_time_s,
            damage_type=self.damage_type,
            color=self.laser_color_rgb,
            light_color=self.light_color,
        )

        # Attach sound to the cannon currently firing
        self.game.app.sfx.cannon_fire(
            game=self.game,
            sound_pool=self.sound_pool,
            node=self.cannon_nodes[self.current_next_cannon_idx],
            velocity_source=self.parent,
            is_player=(
                self.game.player is not None and self.parent is self.game.player.pawn
            ),
        )

        # Prepare next laser shot
        self.current_next_cannon_idx = (
            self.current_next_cannon_idx + 1
        ) % self.n_cannon

    def clean(self):
        for node in self.cannon_nodes:
            node.remove_node()
        self.cannon_nodes = []
        self.sound_pool = []
        self.laser_color_rgb = None
        self.energy = None
        super().clean()


def build_laser_visual(
    game: FlightState, start_position: Point3, velocity: np.ndarray, color: Vec3
) -> NodePath:
    """
    The visual of a laser bolt: a camera-facing card with the capsule-impostor
    shader, oriented along its travel direction. Its position is left to the
    caller.

    :param game: The game/flight state (root node, render origin, scene)
    :param start_position: Where the bolt starts, world frame (float64)
    :param velocity: The bolt's world velocity (its direction orients the card)
    :param color: The halo's tint, linear RGB
    :return: The bolt's node, a child of the game's root node
    """
    # Camera-facing card; the shader expands it and draws the capsule.
    cm = CardMaker("laser")
    cm.set_frame(-1.0, 1.0, -1.0, 1.0)
    shot = game.root_node.attach_new_node(cm.generate())

    # Orient the node so its local +Z runs along the bolt's travel direction.
    # This is what the swept collision segment (built along local Z in
    # _attach_collider) relies on; the capsule core is likewise placed along
    # local Z below. The roll about that axis is irrelevant (the capsule is
    # axially symmetric and the shader re-faces the card every frame), so the
    # preset up_hint from the spawn-time camera is only there to pin one.
    # Headless runs have no camera (no window ever opened); the billboard
    # orientation is then irrelevant since nothing gets rendered, so any
    # non-degenerate up_hint works.
    camera = game.app.camera
    if camera is not None:
        to_camera_vector = Vec3(
            *(
                game.render_origin.to_world(camera.get_pos(game.root_node))
                - np.asarray(start_position, dtype=float)
            )
        )
    else:
        to_camera_vector = Vec3(0, 0, 1)
    orientation_quat = build_axis_billboard_quat(
        forward=velocity, up_hint=to_camera_vector
    ) * np.quaternion(SQT2_S, SQT2_S, 0, 0)
    shot.set_quat(Quat(*quaternion.as_float_array(orientation_quat)))

    # Capsule core: the fixed model-space segment along local Z.
    half_len = LASER_LENGTH * 0.5
    shot.set_shader(load_glsl_shader("laser.vert", "laser.frag"))
    shot.set_shader_input("uA", Vec3(0.0, 0.0, -half_len))
    shot.set_shader_input("uB", Vec3(0.0, 0.0, half_len))
    shot.set_shader_input("uColor", color)
    shot.set_shader_input("uCoreRadius", CORE_RADIUS)
    shot.set_shader_input("uGlowRadius", GLOW_RADIUS)
    # The view's depth convention, for the depth the shader writes
    # (world_builder.depth: the world's reversed camera sets it)
    shot.set_shader_input("uDepthMode", depth_mode_input())
    # Hidden by the clouds in front of it (cloud_cover.glsl): the scene's
    # world sets their inputs, none without one (a removed shot drops out)
    no_cover(shot)
    scene = getattr(game, "scene", None)
    if scene is not None:
        scene.track_translucent(shot)

    # Additive glow (ONE, ONE): order-independent w.r.t. other bolts and the
    # translucent shields it flies through, so no sorting needed; a cloud
    # in front hides it through the shader (cloud_cover.glsl).
    shot.set_attrib(
        ColorBlendAttrib.make(
            ColorBlendAttrib.MAdd, ColorBlendAttrib.OOne, ColorBlendAttrib.OOne
        )
    )
    # Seen from any side; self-lit; no depth write (test only, via the
    # shader's gl_FragDepth) so it never occludes other transparent geometry.
    shot.set_attrib(CullFaceAttrib.make(CullFaceAttrib.MCullNone))
    shot.set_light_off()
    shot.set_depth_write(False)
    # After the sorted "transparent" bin, and so also after the clouds,
    # which hide it through the shader where they are in front.
    shot.set_bin("fixed", 20)

    # The vertex shader expands the unit card to half_size, so give the node
    # matching bounds or the frustum culler (which only sees the card's own
    # extent) would clip the bolt at the screen edge.
    half_size = half_len + 3.0 * GLOW_RADIUS
    shot.node().set_bounds(BoundingSphere(LPoint3(0, 0, 0), half_size))
    shot.node().set_final(True)

    return shot


class LaserShot(Munition):
    """
    A class for laser shot objects.

    The render is an analytic *capsule impostor*: a single camera-facing quad
    whose fragment shader measures each pixel's distance to the bolt's core line
    segment and turns it into a glowing capsule (see ``shaders/laser.frag``). It
    reads as a solid 3D glowing tube from any angle, including looking straight
    down its own axis (as when the player fires forward), where it shows as a
    bright disc rather than collapsing to a sliver.
    """

    def __init__(
        self,
        game: FlightState,
        origin_ship_id: uuid.UUID,
        color: Vec3,
        power: float,
        life_time_s: float,
        light_color: Tuple,
        speed: np.ndarray,
        start_position: Point3,
        origin_ship: Fighter | Turret | None = None,
        damage_type: str = PHYSICAL,
    ):
        # Store the visual parameters before the base __init__ calls _build_visual.
        self.color = color
        self.light_color = light_color
        super().__init__(
            game=game,
            origin_ship_id=origin_ship_id,
            power=power,
            life_time_s=life_time_s,
            speed=speed,
            start_position=start_position,
            origin_ship=origin_ship,
            damage_type=damage_type,
        )

    def _build_visual(self, start_position: Point3) -> NodePath:
        shot = build_laser_visual(self.game, start_position, self.speed, self.color)

        # Optional self-cast dynamic light (see EMIT_LASER_LIGHT).
        if EMIT_LASER_LIGHT:
            self.plight = PointLight("laser_light")
            self.plight.set_color(self.light_color)
            self.plight.set_attenuation(LIGHT_ATTENUATION)
            self.plnp = shot.attach_new_node(self.plight)
            self.plnp.set_pos(0, 0, 0)
            self.game.app.render.set_light(self.plnp)
        else:
            self.plnp = None

        return shot

    def _attach_collider(self) -> NodePath:
        # Initialize collision segment
        # The length of the segment is the typical frame time
        # multiplied by the laser speed to cover the space spanned by the laser
        # between two frames
        dt = 1 / self.game.game_time.get_average_frame_rate()
        relative_start_position = np.zeros(3)
        length = magnitude(self.speed) * dt * np.array([0.0, 0.0, 1.0])
        relative_end_position = relative_start_position + length
        return attach_collision_segment(
            game=self.game,
            name="laser",
            collider_type="laser",
            parent_node=self.shot,
            parent_object=self,
            relative_start_position=LPoint3(*relative_start_position),
            relative_end_position=LPoint3(*relative_end_position),
        )

    def _clean_extra(self):
        # Clear the laser's own light (if any) before the shared teardown removes
        # the node.
        if self.plnp is not None:
            with contextlib.suppress(AttributeError):
                self.game.app.render.clear_light(self.plnp)
            self.plnp.removeNode()
            self.plnp = None
