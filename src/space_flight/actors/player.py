from __future__ import annotations

import contextlib
import uuid
from operator import attrgetter
from typing import TYPE_CHECKING, Callable

import numpy as np

from space_flight import CAMERA_FAR_M, RECORD_GAME
from space_flight.actors.fighter import Fighter
from space_flight.actors.major_ship.turret import Turret
from space_flight.actors.warp_drive import WarpDrive
from space_flight.actors.warp_escort import WarpEscort
from space_flight.ai.fighter.fighter_navigator import FighterNavigator
from space_flight.ai.fighter.fighter_pilot import FighterPilot
from space_flight.ai.fighter.fighter_tactician import FighterTactician
from space_flight.fx.cockpit_fx import CockpitFX, screen_direction_from_incoming
from space_flight.fx.hyperspace_overlay import WARP_LOOK, HyperspaceOverlay
from space_flight.fx.hyperspace_sound import HyperspaceSound
from space_flight.ui.rear_view_mirror import RearViewMirror
from space_flight.utils import rotate_single_vector, smooth_step_down
from space_flight.utils.state_machine import DyingPhase

if TYPE_CHECKING:
    from panda3d.core import Vec3

    from space_flight.actors.major_ship.sub_system import SubSystem
    from space_flight.actors.pawn import Pawn
    from space_flight.game.flight_state import FlightState
    from space_flight.weapons.loadout import Loadout

# Fallback flash tint for a hit with no colour of its own (e.g. a bomb).
_DEFAULT_HIT_COLOR = (1.0, 0.5, 0.2)

# Camera movement parameters
CAMERA_ANGLE_INCREMENT = 2.0

COCKPIT_ANTI_GRAVITY_MODULE_INV_STRENGTH = 0.001
HEAD_SPRING_COEFFICIENT_NPM = 17
HEAD_DAMPING_RATIO = 0.8  # Slightly suboptimal damping
HEAD_ROTATION_SHIP_ROTATION_RATE_FACTOR_DEGSPRAD = 1.0

IMPACT_FEELING_FACTOR = 1000

TARGET_FILTERS = [
    "All",
    "Enemies",
    "Capital ships",
    "Subsystems",
    "Turrets",
    "Fighters",
    "Waypoints",
    "",
]


def _category_is(category: str) -> Callable[[object], bool]:
    """:return: Whether an actor is of the category"""
    return lambda actor: getattr(actor, "category", None) == category


_is_waypoint = _category_is("waypoint")

#: Target filter -> whether a live actor passes it. The "Enemies" filter reads
#: the interaction matrix instead.
_TARGET_FILTER_TESTS = {
    # Everything except waypoint markers (those are Waypoints-mode only).
    "All": lambda actor: not _is_waypoint(actor),
    "": lambda actor: not _is_waypoint(actor),
    # Only waypoint markers.
    "Waypoints": _is_waypoint,
    "Capital ships": _category_is("capital_ship"),
    # Includes turrets: a turret is a subsystem too, and it also matches the
    # dedicated "Turrets" filter.
    "Subsystems": _category_is("sub_system"),
    "Turrets": lambda actor: isinstance(actor, Turret),
    "Fighters": _category_is("fighter"),
}

#: The player's recorded state: (variable name, attribute of the player)
_RECORDED_STATE = [
    ("player_throttle", attrgetter("throttle")),
    ("player_yaw_rate_radps", attrgetter("yaw_rate")),
    ("player_pitch_rate_radps", attrgetter("pitch_rate")),
    ("player_roll_rate_radps", attrgetter("roll_rate")),
    ("player_impact_force_n", attrgetter("pawn.impact_force_n")),
    ("player_additional_force_n", attrgetter("pawn.additional_force_n")),
    ("player_lift_n", attrgetter("pawn.lift_n")),
    ("player_lift_body_n", attrgetter("pawn.lift_body_n")),
    ("player_drag_n", attrgetter("pawn.drag_n")),
    ("player_thrust_n", attrgetter("pawn.thrust_n")),
    ("player_position_m", attrgetter("pawn.position")),
    ("player_orientation_quat", attrgetter("pawn.orientation")),
    ("player_speed_mps", attrgetter("pawn.speed")),
    ("player_acceleration_mps2", attrgetter("pawn.acceleration_mps2")),
]


class Player:
    def __init__(
        self,
        game: FlightState,
        ship_type: str,
        ini_position: np.ndarray = np.zeros(3),
        ini_orientation: np.ndarray = np.array([1.0, 0.0, 0.0, 0.0]),
        is_neutral: bool = False,
        has_ai: bool = False,
        record: bool = False,
        loadout: Loadout | None = None,
    ):
        """
        :param game: The game/flight state
        :param ship_type: The player's fighter model
        :param ini_position: Initial world position
        :param ini_orientation: Initial orientation quaternion (w, x, y, z)
        :param is_neutral: Team 0 instead of 1
        :param has_ai: Whether an AI pilot flies the player's ship
        :param record: Step-by-step-record the player
        :param loadout: The fighter's weapons; None for its default loadout
        """
        self.game = game
        self.name = "player"
        self.id = uuid.uuid4()
        self.record = record
        if is_neutral:
            team = 0
        else:
            team = 1

        # Add update methods to the game's update methods list
        self.game.method_lists[self.id] = []
        self.add_task(method=self.move_player)

        self.pawn = Fighter(
            game=self.game,
            parent=self,
            ship_type=ship_type,
            ini_position=ini_position,
            ini_orientation=ini_orientation,
            is_cockpit=True,
            team=team,
            loadout=loadout,
        )

        # Flight state written by FlightInputContext (or AI pilot) each frame
        self.throttle = 0.0
        self.yaw_rate = 0.0
        self.pitch_rate = 0.0
        self.roll_rate = 0.0
        self.view_offset = np.zeros(2)
        # Whether the warp key is held, also written by FlightInputContext
        self.warp_key_held = False

        # Death timer. The player is not a Destructible: FlightState calls
        # begin_death, then shows the level-end screen once death_spin_finished.
        self._dying = DyingPhase(clock=self.game.game_time.get_current_time)

        self.has_ai = has_ai
        if self.has_ai:
            self.pilot = FighterPilot(game=self.game, pawn=self.pawn)
            self.navigator = FighterNavigator(
                game=self.game, pawn=self.pawn, debug=True
            )
            self.tactician = FighterTactician(
                game=self.game, pawn=self.pawn, debug=True
            )

        # Display-only parts, skipped headless (no window nor camera): the rear
        # view mirror, the camera anchored to the player ship node, and the
        # first-person low-health feedback.
        self.rear_view_mirror = None
        self.cockpit_fx = None
        if not self.game.headless:
            self.rear_view_mirror = RearViewMirror(
                game=self.game, player_node=self.pawn.node
            )
            self.initialize_camera()
            self.cockpit_fx = CockpitFX(game=self.game, player=self)

        # Local warp, allowed or not by the level (see LevelEntry.allow_warp).
        # Its effect is drawn over the scene, and heard; neither headless.
        overlay = sound = None
        if not self.game.headless:
            overlay = HyperspaceOverlay(
                self.game.app.render2d, self.game.app.win, look=WARP_LOOK
            )
            sound = HyperspaceSound(self.game.app.asset_manager)
        self.warp_drive = WarpDrive(ship=self.pawn, overlay=overlay, sound=sound)
        # The wingmen of a formation the player leads follow it through its
        # warps
        self.warp_escort = WarpEscort(player=self)

        # Add self to the interacting actors
        self.game.interactions.add_actor(self.pawn)

        # Prepare targeting filters
        self.target_filter: str = "All"

    def move_player(self):
        """
        Per-frame update: fly the pawn from the flight inputs (or the optional
        AI), move the camera, and record the state if enabled. While dying, only
        the tumble and the camera run.
        """
        # While dying, the controls are dead: the ship tumbles out of control and
        # the camera tumbles with it until the level-end screen takes over.
        if self.is_dying:
            self.pawn.tumble_step(elapsed_s=self._dying.elapsed_s())
            if not self.game.headless:
                self.move_camera()
            return
        if self.has_ai:
            intent, target_dict = self.tactician.think()
            target_direction, desired_speed_mps = self.navigator.navigate(
                intent=intent, target_dict=target_dict
            )
            (
                self.throttle,
                self.yaw_rate,
                self.pitch_rate,
                self.roll_rate,
            ) = self.pilot.pilot(
                target_direction=target_direction, desired_speed_mps=desired_speed_mps
            )
        # Before the ship moves: the drive sets its flight model
        self.warp_drive.update(
            key_held=self.warp_key_held, dt=self.game.game_time.get_time_step()
        )
        self.warp_escort.update(self.warp_drive.state)
        throttle, yaw_rate, pitch_rate, roll_rate = self.flight_commands()
        self.pawn.move(
            throttle=throttle,
            yaw_rate=yaw_rate,
            pitch_rate=pitch_rate,
            roll_rate=roll_rate,
        )

        # Move camera relative to the ship node (there is no camera headless)
        if not self.game.headless:
            self.move_camera()

        # Record state if needed
        if RECORD_GAME and self.record:
            self.record_state()

    def flight_commands(self) -> tuple[float, float, float, float]:
        """
        The flight commands for the ship: the player's, within the warp
        drive's limits while it jumps (cruise throttle, capped turn rates).

        :return: Throttle, yaw, pitch and roll rate commands
        """
        drive = self.warp_drive
        throttle = self.throttle if drive.throttle is None else drive.throttle
        factor = drive.turn_rate_factor
        return (
            throttle,
            factor * self.yaw_rate,
            factor * self.pitch_rate,
            factor * self.roll_rate,
        )

    def add_task(self, method: Callable):
        """
        Add a task linked to this object

        :param method: the method to be called by the task
        """
        self.game.method_lists[self.id].append(method)

    @property
    def is_dying(self) -> bool:
        """Whether the player is playing out its death spin."""
        return self._dying.is_dying

    def begin_death(self):
        """
        Start the player's death: make the wreck untargetable and send it into an
        out-of-control tumble. Called once by FlightState when the player is killed.

        The pawn keeps its collider and integrator slot (it is not cleaned mid-level),
        so it stays collidable and coasts while it spins; :meth:`move_player` drives
        the tumble each frame.
        """
        if not self._dying.begin():
            return
        self.warp_drive.stop()
        self.warp_escort.player_lost()
        with contextlib.suppress(KeyError, AttributeError):
            self.game.interactions.remove_actor(self.pawn)
        self.pawn.begin_tumble()

    def death_spin_finished(self) -> bool:
        """Whether the death spin has run its course and the level may end."""
        return self._dying.finished(self.pawn.death_spin_duration_s)

    def initialize_camera(self):
        """
        Initialize the node structure to hold the camera
        """
        # The camera is the audio listener: it moves with the ship (Doppler)
        self.game.app.sfx.set_listener_velocity_source(self.pawn)
        # Get jolted by hits, ship acceleration, etc.
        self.head_jolt = self.pawn.node.attachNewNode("head_jolt")
        self.head_acceleration_mps2 = np.zeros(3)
        self.head_velocity_mps = np.zeros(3)
        self.head_position_m = np.zeros(3)
        self.head_spring_coefficient_npm = HEAD_SPRING_COEFFICIENT_NPM
        self.head_damping_ratio = HEAD_DAMPING_RATIO
        self.head_inv_mass_pkg = 0.2
        self.head_damping_coefficient_nspm = (
            2
            * self.head_damping_ratio
            * np.sqrt(self.head_spring_coefficient_npm / self.head_inv_mass_pkg)
        )

        # Turn head voluntarily
        self.head_pivot = self.head_jolt.attachNewNode("head_pivot")
        # Attach camera to head
        self.game.app.camera.reparentTo(self.head_pivot)
        # Set BEFORE the scene is built: the ocean's reflection camera copies this
        # lens, and the levels create the player first for exactly that reason.
        self.game.app.camLens.setFar(CAMERA_FAR_M)

    def move_camera(self):
        """
        Animate camera with:
        - Ship accelerations and taking hits
        - Ship having rotational speed
        - Pilot resisting accelerations
        - Pilot turning their head
        """

        # Ship accelerating and taking hits
        self.compute_head_acceleration()
        self.compute_head_position()

        # Battle-damage cockpit rattle, layered on top of the neck-spring pose.
        if self.cockpit_fx is not None:
            rattle_offset, rattle_roll = self.cockpit_fx.rattle_offset()
        else:
            rattle_offset, rattle_roll = np.zeros(3), 0.0
        self.head_jolt.setPos(*(self.head_position_m + rattle_offset))

        # Set head angular position proportional and opposite to ship roll rate
        roll_rate_radps = self.pawn.pqr[1]
        self.head_jolt.setR(
            roll_rate_radps * HEAD_ROTATION_SHIP_ROTATION_RATE_FACTOR_DEGSPRAD
            + rattle_roll
        )

        # Pilot turning their head TODO smoother system, independent of framerate
        self.head_pivot.setP(self.view_offset[0] * CAMERA_ANGLE_INCREMENT)
        self.head_pivot.setH(self.view_offset[1] * CAMERA_ANGLE_INCREMENT)

    def compute_head_acceleration(self):
        """
        Compute head acceleration given ship movements and pilot neck strength
        with a simple damped spring system
        """
        # Take ship acceleration into account, but while warping: the cockpit's
        # anti-gravity module takes it all (millions of m/s² would throw the
        # head out of the cockpit)
        if self.pawn.warp_target_speed_mps is None:
            ship_acceleration_world_mps2 = self.pawn.state_dot[7:10].copy()
        else:
            ship_acceleration_world_mps2 = np.zeros(3)
        # Special treatment for impacts that should be more sensible
        ship_acceleration_world_mps2 += (
            (IMPACT_FEELING_FACTOR - 1) * self.pawn.impact_force_n / self.pawn.mass_kg
        )

        quat = np.quaternion(*self.pawn.state[3:7])
        ship_acceleration_body_mps2 = rotate_single_vector(
            quat.conjugate(), ship_acceleration_world_mps2
        )
        # Scale down, because real world accelerations are biiiig
        ship_acceleration_body_mps2 *= COCKPIT_ANTI_GRAVITY_MODULE_INV_STRENGTH

        # Compute the pilot's neck spring force
        spring_force_n = -self.head_spring_coefficient_npm * self.head_position_m
        # Compute the pilot's neck damping force
        damping_force_n = -self.head_damping_coefficient_nspm * self.head_velocity_mps

        # Assemble head acceleration
        self.head_acceleration_mps2 = (
            -ship_acceleration_body_mps2  # inertial pseudo force
            + (spring_force_n + damping_force_n) * self.head_inv_mass_pkg
        )

    def compute_head_position(self):
        """
        A simple explicit first order Euler scheme to integrate the head's trajectory
        """
        previous_state = np.zeros(6)
        state_derivative = np.zeros(6)
        previous_state[0:3] = self.head_position_m.copy()
        previous_state[3:6] = self.head_velocity_mps.copy()
        state_derivative[0:3] = self.head_velocity_mps.copy()
        state_derivative[3:6] = self.head_acceleration_mps2.copy()

        new_state = self.game.integrator.first_order_euler_step(
            state_derivative=state_derivative, state=previous_state
        )
        self.head_position_m = new_state[0:3]
        self.head_velocity_mps = new_state[3:6]

    def play_impact_sound(self, relative_hit_point: np.ndarray, kind: str):
        """
        Plays a sound when impacting something

        :param relative_hit_point: The position of the hit relative to the player node
        :param kind: The kind of impact
        """
        if kind == "laser":
            self.game.app.sfx.laser_impact_hit_on_player(
                game=self.game,
                relative_hit_point=relative_hit_point,
                is_shield=self.pawn.shield > 0,
            )
        else:
            raise NotImplementedError

    def on_laser_hit(self, incoming_world_dir: np.ndarray, color: Vec3 | None):
        """
        React to a laser hitting the player with a directional, laser-coloured
        cockpit flash (called from the collision handler). No-op headless or
        before the cockpit FX exist.

        :param incoming_world_dir: the shot's world-space travel direction
        :param color: the laser's RGB tint, or None (e.g. a bomb) for the default
        """
        if self.cockpit_fx is None:
            return
        screen_dir = screen_direction_from_incoming(
            incoming_world_dir, self.pawn.right, self.pawn.up
        )
        self.cockpit_fx.flash(
            color=color if color is not None else _DEFAULT_HIT_COLOR,
            screen_dir=screen_dir,
        )

    def loop_target(self, increment: int = 1):
        """
        Loops over available targets

        :param increment: Target list loop increment
        """
        my_actor_index = self.game.interactions.get_actor_index_from_id(self.pawn.id)
        self.update_target_mask(player_actor_index=my_actor_index)
        # Case of no available targets
        if np.sum(self.target_mask) == 0:
            self._clear_target()
            return

        # available_indices are positions in the compacted live_actors list,
        # while self.pawn.target_idx is a stable interactions-grid slot index
        # -- translate to slot indices before comparing the two.
        available_indices = np.where(self.target_mask)[0]
        live_slot_indices = np.where(self.game.interactions.alive)[0]
        available_slot_indices = live_slot_indices[available_indices]
        # Find current target in available targets
        target_available_index = np.where(
            available_slot_indices == self.pawn.target_idx
        )[0]
        # Reset index if current target is not in the available targets
        # (Filter might have changed, for example)
        if len(target_available_index) == 0:
            target_available_index = -1
        else:
            target_available_index = target_available_index[0]
        # Loop over target list
        next_available_target_idx = available_indices[
            (target_available_index + increment) % len(available_indices)
        ]
        self.set_target_from_actor_index(target_idx=next_available_target_idx)

    def point_target(self):
        """
        Finds the closest and most forward available target
        """
        my_actor_index = self.game.interactions.get_actor_index_from_id(self.pawn.id)
        self.update_target_mask(player_actor_index=my_actor_index)
        # Case of no available targets
        if np.sum(self.target_mask) == 0:
            self._clear_target()
            return
        # Find the best prey
        distances = self.game.interactions.distances[
            my_actor_index, self.game.interactions.alive
        ]
        alignments = self.game.interactions.alignments[
            my_actor_index, self.game.interactions.alive
        ]
        # Distance contribution
        distance_scores = smooth_step_down(
            x=distances,
            x_step=3000,
            width=710.0,
        )
        # Forwardness contribution
        forward_scores = (0.5 + 0.5 * alignments) ** 2
        # Assemble all contributions
        prey_scores = self.target_mask * distance_scores * forward_scores
        # Select highest scoring prey
        max_prey_score_idx = np.nanargmax(prey_scores)
        # Case of no interesting target
        if prey_scores[max_prey_score_idx] < 1e-4:
            self._clear_target()
            return
        self.set_target_from_actor_index(target_idx=max_prey_score_idx)

    def set_target_from_actor_index(self, target_idx: int):
        """
        Sets the target of the player

        :param target_idx: The target's position in interactions.live_actors
            (not its grid slot)
        """
        self.pawn.target = self.game.interactions.live_actors[target_idx]
        self.pawn.target_id = self.pawn.target.id
        self.pawn.target_idx = self.game.interactions.get_actor_index_from_id(
            self.pawn.target_id
        )

    def remove_target(self, target_to_remove: Pawn | SubSystem):
        """
        Clears the current target if it is target_to_remove.

        Called by Bot.begin_death/clean so a dying or cleaned-up actor is
        dropped as the player's target instead of being left dangling.

        :param target_to_remove: The actor to clear if it is the current target
        """
        if self.pawn.target is target_to_remove:
            self._clear_target()

    def _clear_target(self):
        """Clear the player's current target."""
        self.pawn.target = None
        self.pawn.target_id = None
        self.pawn.target_idx = None

    def update_target_mask(self, player_actor_index: int):
        """
        Updates ``self.target_mask`` (one entry per actor in
        ``interactions.live_actors``) depending on the player's filter choice

        :param player_actor_index: Index of the player in the interactions class
        """
        live_actors = self.game.interactions.live_actors
        if self.target_filter == "Enemies":
            self.target_mask = self.game.interactions.interact[
                player_actor_index, self.game.interactions.alive
            ]
        elif self.target_filter in _TARGET_FILTER_TESTS:
            passes = _TARGET_FILTER_TESTS[self.target_filter]
            self.target_mask = np.array(
                [1.0 if passes(actor) else 0.0 for actor in live_actors]
            )
        else:
            # Fail safe for unrecognised filters
            self.target_mask = np.zeros(len(live_actors))
        # Whatever the filter, an actor in a hyperspace transit cannot be targeted
        in_hyperspace = np.array(
            [
                getattr(actor, "in_hyperspace", False)
                for actor in self.game.interactions.live_actors
            ],
            dtype=bool,
        )
        self.target_mask = np.where(in_hyperspace, 0, self.target_mask)
        # The mask is indexed by position in live_actors, not by grid slot:
        # translate the player's slot so it can never target itself.
        player_live_position = np.count_nonzero(
            self.game.interactions.alive[:player_actor_index]
        )
        self.target_mask[player_live_position] = 0

    def open_radial_target_menu(self):
        """
        Prepare the radial target menu
        """

        def set_player_filter(idx: int | None):
            if idx is None:
                self.target_filter = ""
            else:
                self.target_filter = TARGET_FILTERS[idx]

        self.game.app.state_manager.push(
            state_class=self.game.app.state_manager.RADIAL_MENU_STATE,
            on_select=lambda idx: set_player_filter(idx),
            slice_labels=TARGET_FILTERS,
        )

    def record_state(self):
        """
        Records the player's state
        """
        for variable_name, attribute in _RECORDED_STATE:
            self.game.record.record(
                variable_name=variable_name, variable=attribute(self)
            )

    def clean(self):
        """
        Cleans the player object before it is deleted
        """
        if not self.game.headless:
            self.game.app.sfx.set_listener_velocity_source(None)
            self.game.app.camera.reparentTo(self.game.app.render)
            self.head_pivot.removeNode()
            self.head_jolt.removeNode()

        if self.has_ai:
            self.pilot.clean()
            self.navigator.clean()
            self.tactician.clean()
            self.pilot = None
            self.navigator = None
            self.tactician = None

        if self.rear_view_mirror is not None:
            self.rear_view_mirror.clean()
        self.rear_view_mirror = None

        if self.cockpit_fx is not None:
            self.cockpit_fx.clean()
        self.cockpit_fx = None

        self.warp_drive.clean()
        self.warp_drive = None
        self.warp_escort.clean()
        self.warp_escort = None

        self.game = None

        # No need to clean the ship:
        # It has already been done when all actors were cleaned
