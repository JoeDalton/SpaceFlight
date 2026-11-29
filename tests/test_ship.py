from unittest.mock import MagicMock

import numpy as np
import pytest
import quaternion
from panda3d.core import AudioSound

from space_flight import RIGHT_BODY, UP_BODY
from space_flight.actors.ship import (
    ENGINE_OFFLINE_PLAY_RATE,
    ENGINE_OFFLINE_VOLUME_FACTOR,
    JUMP_ENGINE_SOUND_THROTTLE,
    Ship,
    turn_rate_scale,
)
from space_flight.utils import cross3, magnitude, rotate_single_vector
from space_flight.weapons import ION, PHYSICAL


def make_ship_without_init():
    """
    Build a Ship instance that bypasses __init__ so tests can exercise
    individual methods without requiring Panda3D or YAML assets.
    """
    ship = object.__new__(Ship)
    ship.impact_force_n = np.zeros(3)
    ship.external_force_n = np.zeros(3)
    return ship


# ---------------------------
# external forces (tractor beam and friends)
# ---------------------------


def test_apply_external_force_accumulates():
    """
    apply_external_force sums the forces applied this frame, so several sources
    (e.g. two tractor beams) add up.
    """
    ship = make_ship_without_init()

    ship.apply_external_force(np.array([10.0, 0.0, 0.0]))
    ship.apply_external_force(np.array([0.0, -5.0, 2.0]))

    np.testing.assert_allclose(ship.external_force_n, [10.0, -5.0, 2.0])


def test_compute_derivatives_consumes_and_zeroes_external_force():
    """
    compute_derivatives feeds the external force into the acceleration (F / m)
    and then clears it, so the force disappears the moment nothing re-applies it.
    """

    class ConcreteShip(Ship):
        def apply_damage(self, damage, damage_type):
            pass

        def ship_handle_health(self):
            pass

    ship = object.__new__(ConcreteShip)
    ship.state = np.zeros(10)
    ship.state[3:7] = np.array([1.0, 0.0, 0.0, 0.0])
    ship.state_dot = np.zeros(10)
    ship.state_dot_previous = np.zeros(10)
    ship.speed = np.zeros(3)  # no drag/lift at rest, whatever the flight model
    ship.orientation = np.array([1.0, 0.0, 0.0, 0.0])
    ship.pqr = np.zeros(3)
    ship.scalar_thrust_n = 0.0
    ship.mass_kg = 2.0
    ship.additional_force_n = np.zeros(3)
    ship.impact_force_n = np.zeros(3)
    ship.external_force_n = np.array([10.0, 0.0, 0.0])
    ship.drag_factor = 0.0
    ship.lift_factor = 0.0
    ship.lateral_lift_factor = 0.0
    ship.max_thrust_n = 1000.0

    ship.compute_derivatives()

    # F / m ended up in the linear acceleration slots of the state derivative...
    np.testing.assert_allclose(ship.state_dot[7:10], [5.0, 0.0, 0.0])
    # ... and the external force was consumed so it does not persist.
    np.testing.assert_array_equal(ship.external_force_n, np.zeros(3))


# ---------------------------
# remove_hit_force
# ---------------------------


def test_remove_hit_force_subtracts_force_from_impact():
    """
    remove_hit_force subtracts the given force vector from impact_force_n.
    """
    ship = make_ship_without_init()
    ship.impact_force_n = np.array([10.0, 5.0, -3.0])
    applied_force = np.array([3.0, 2.0, -1.0])

    ship.remove_hit_force(applied_force)

    np.testing.assert_array_almost_equal(
        ship.impact_force_n, np.array([7.0, 3.0, -2.0])
    )


def test_remove_hit_force_accumulates_multiple_removals():
    """
    Calling remove_hit_force twice correctly removes both contributions.
    """
    ship = make_ship_without_init()
    ship.impact_force_n = np.array([20.0, 0.0, 0.0])
    force_a = np.array([5.0, 0.0, 0.0])
    force_b = np.array([3.0, 0.0, 0.0])

    ship.remove_hit_force(force_a)
    ship.remove_hit_force(force_b)

    np.testing.assert_array_almost_equal(
        ship.impact_force_n, np.array([12.0, 0.0, 0.0])
    )


def test_remove_hit_force_with_zero_vector_leaves_impact_unchanged():
    """
    Removing a zero-force vector leaves impact_force_n unchanged.
    """
    ship = make_ship_without_init()
    initial_force = np.array([4.0, -2.0, 1.0])
    ship.impact_force_n = initial_force.copy()

    ship.remove_hit_force(np.zeros(3))

    np.testing.assert_array_almost_equal(ship.impact_force_n, initial_force)


# ---------------------------
# push (pure-state fields)
# ---------------------------


def test_push_stores_velocity_and_position_corrections():
    """
    push() writes the given correction vectors into the ship's correction fields
    without modifying any other attribute.

    apply_damage is abstract in Ship, so we supply a concrete override.
    """

    class ConcreteShip(Ship):
        def apply_damage(self, damage, damage_type):
            self.last_damage = damage

        def ship_handle_health(self):
            pass

    concrete = object.__new__(ConcreteShip)
    concrete.impact_force_n = np.zeros(3)
    concrete.velocity_correction = np.zeros(3)
    concrete.position_correction = np.zeros(3)
    concrete.last_damage = 0.0

    velocity_correction = np.array([1.0, 2.0, 3.0])
    position_correction = np.array([-1.0, 0.5, 0.0])

    concrete.push(
        damage=10.0,
        velocity_correction=velocity_correction,
        position_correction=position_correction,
    )

    np.testing.assert_array_equal(concrete.velocity_correction, velocity_correction)
    np.testing.assert_array_equal(concrete.position_correction, position_correction)
    assert concrete.last_damage == 10.0


def make_pushable_ship():
    """A Ship (bypassing __init__) with no stored collision corrections."""

    class ConcreteShip(Ship):
        def apply_damage(self, damage, damage_type):
            self.damage_taken = getattr(self, "damage_taken", 0.0) + damage

        def ship_handle_health(self):
            pass

    ship = object.__new__(ConcreteShip)
    ship.velocity_correction = np.zeros(3)
    ship.position_correction = np.zeros(3)
    return ship


def test_push_keeps_every_contact_of_a_frame():
    """
    A ship squeezed between two others in one frame gets both pushes, not only
    the last one, and takes both damages.
    """
    ship = make_pushable_ship()

    ship.push(
        damage=1.0,
        velocity_correction=np.array([3.0, 0.0, 0.0]),
        position_correction=np.array([0.5, 0.0, 0.0]),
    )
    ship.push(
        damage=2.0,
        velocity_correction=np.array([-1.0, 0.0, 0.0]),
        position_correction=np.array([0.0, 0.2, 0.0]),
    )

    np.testing.assert_allclose(ship.velocity_correction, [2.0, 0.0, 0.0])
    np.testing.assert_allclose(ship.position_correction, [0.5, 0.2, 0.0])
    assert ship.damage_taken == 3.0


def test_push_does_not_double_parallel_contacts():
    """
    Two contacts pushing the same way in one frame (a subsystem and its host's
    hull) keep the larger push instead of adding up into a double bounce.
    """
    ship = make_pushable_ship()

    for velocity_correction in ([0.0, 0.0, 2.0], [0.0, 0.0, 3.0], [0.0, 0.0, 1.0]):
        ship.push(
            damage=0.0,
            velocity_correction=np.array(velocity_correction),
            position_correction=np.zeros(3),
        )

    np.testing.assert_allclose(ship.velocity_correction, [0.0, 0.0, 3.0])
    np.testing.assert_allclose(ship.position_correction, np.zeros(3))


# ---------------------------
# compute_derivatives: rotation matrix vs the original per-vector rotations
# ---------------------------


class _DerivativesShip(Ship):
    def apply_damage(self, damage, damage_type):
        pass

    def ship_handle_health(self):
        pass


def _make_flying_ship(
    rng,
    quaternion_norm=1.0,
    speed_mps=200.0,
    lift_factor=0.01,
    lateral_lift_factor=None,
    drag_factor=0.02,
    lift_inefficiency=0.0,
    max_thrust_n=20000.0,
    speed=None,
    orientation=None,
    pqr=None,
    zero_forces=False,
):
    """A ship with a random attitude, rates, speed and forces. Pass explicit
    `speed`/`orientation`/`pqr` and `zero_forces=True` for a deterministic
    ship whose drag_n can be checked against a hand-computed formula."""
    ship = object.__new__(_DerivativesShip)
    if orientation is None:
        orientation = rng.normal(size=4)
        orientation *= quaternion_norm / np.linalg.norm(orientation)
    ship.state = np.zeros(10)
    ship.state_dot = rng.normal(size=10)
    ship.state_dot_previous = np.zeros(10)
    ship.orientation = orientation
    ship.speed = (
        np.array(speed, dtype=float)
        if speed is not None
        else speed_mps * rng.normal(size=3) / np.sqrt(3.0)
    )
    ship.pqr = pqr if pqr is not None else rng.uniform(-2.0, 2.0, size=3)
    ship.scalar_thrust_n = 0.0 if zero_forces else 5000.0
    ship.mass_kg = 1000.0
    zeros = np.zeros(3)
    ship.additional_force_n = zeros if zero_forces else rng.normal(size=3)
    ship.impact_force_n = zeros if zero_forces else rng.normal(size=3)
    ship.external_force_n = zeros if zero_forces else rng.normal(size=3)
    ship.drag_factor = drag_factor
    ship.lift_factor = lift_factor
    ship.lateral_lift_factor = (
        lateral_lift_factor if lateral_lift_factor is not None else 0.5 * lift_factor
    )
    ship.max_thrust_n = max_thrust_n
    ship.lift_inefficiency = lift_inefficiency
    return ship


def _reference_compute_derivatives(ship):
    """The original implementation (one rotate_single_vector per vector)."""
    ship.state_dot_previous = ship.state_dot.copy()
    ship.state_dot[0:3] = ship.speed.copy()
    quat = np.quaternion(*ship.orientation)
    quat_pqr = np.quaternion(0, *ship.pqr)
    ship.state_dot[3:7] = quaternion.as_float_array(0.5 * quat * quat_pqr)
    ship.forward = rotate_single_vector(quat, np.array([0.0, 1.0, 0.0]))
    ship.right = rotate_single_vector(quat, RIGHT_BODY)
    ship.up = rotate_single_vector(quat, UP_BODY)
    ship.thrust_n = ship.scalar_thrust_n * ship.forward
    speed_norm = magnitude(ship.speed)
    if np.isnan(speed_norm) or (speed_norm <= 1e-4):
        ship.drag_n = np.zeros(3)
        ship.lift_n = np.zeros(3)
        ship.lift_body_n = np.zeros(3)
    else:
        ship.drag_n = -ship.drag_factor * speed_norm * ship.speed
        airflow_speed_body = -rotate_single_vector(quat.conjugate(), ship.speed)
        airflow_direction_body = airflow_speed_body / speed_norm
        angle_of_attack_deg = -np.rad2deg(
            np.arctan2(-airflow_speed_body[2], -airflow_speed_body[1])
        )
        side_slip_angle_deg = np.rad2deg(
            np.arcsin(np.clip(airflow_speed_body[0] / speed_norm, -1.0, 1.0))
        )
        ship.lift_body_n = ship.lift_factor * speed_norm**2 * angle_of_attack_deg * (
            cross3(airflow_direction_body, RIGHT_BODY)
        ) + ship.lateral_lift_factor * speed_norm**2 * side_slip_angle_deg * cross3(
            UP_BODY, airflow_direction_body
        )
        ship.lift_n = rotate_single_vector(quat, ship.lift_body_n)
        lift_norm_n = magnitude(ship.lift_n)
        if lift_norm_n > ship.max_thrust_n:
            ship.lift_n /= lift_norm_n
            ship.lift_n *= ship.max_thrust_n
    ship.acceleration_mps2 = (
        ship.thrust_n
        + ship.drag_n
        + ship.lift_n
        + ship.additional_force_n
        + ship.impact_force_n
        + ship.external_force_n
    ) / ship.mass_kg
    ship.state_dot[7:10] = ship.acceleration_mps2
    ship.external_force_n = np.zeros(3)


@pytest.mark.parametrize("seed", range(10))
@pytest.mark.parametrize(
    "case",
    [
        {},  # typical flight
        {"quaternion_norm": 0.99},  # orientation drifted off unit norm
        {"speed_mps": 0.0},  # at rest: no lift nor drag
        {"lift_factor": 10.0},  # lift clipped to max thrust
    ],
)
def test_compute_derivatives_matches_per_vector_rotations(seed, case):
    reference = _make_flying_ship(np.random.default_rng(seed), **case)
    ship = _make_flying_ship(np.random.default_rng(seed), **case)

    _reference_compute_derivatives(reference)
    ship.compute_derivatives()

    for name in (
        "state_dot",
        "state_dot_previous",
        "forward",
        "right",
        "up",
        "thrust_n",
        "drag_n",
        "lift_body_n",
        "lift_n",
        "acceleration_mps2",
        "external_force_n",
    ):
        np.testing.assert_allclose(
            getattr(ship, name), getattr(reference, name), rtol=1e-10, atol=1e-9
        )


# ---------------------------
# compute_derivatives: lift-induced drag
# ---------------------------


def _make_simple_flying_ship(speed, lift_inefficiency, **kwargs):
    """A deterministic, non-rotating ship with a fixed speed vector (see
    `_make_flying_ship`)."""
    return _make_flying_ship(
        rng=np.random.default_rng(0),
        speed=speed,
        orientation=np.array([1.0, 0.0, 0.0, 0.0]),
        pqr=np.zeros(3),
        zero_forces=True,
        lift_inefficiency=lift_inefficiency,
        max_thrust_n=kwargs.pop("max_thrust_n", 1.0e9),
        **kwargs,
    )


def test_lift_induced_drag_matches_formula():
    """
    drag_n = drag_factor term + lift_norm_n**2 * lift_inefficiency / speed_norm**2.
    """
    speed = np.array([0.0, 200.0, 20.0])  # forward with some AoA
    ship = _make_simple_flying_ship(speed, lift_inefficiency=0.05)

    ship.compute_derivatives()

    speed_norm = magnitude(speed)
    lift_norm_n = magnitude(ship.lift_n)
    assert lift_norm_n > 0.0  # sanity: this case does produce lift
    expected_drag_n = (
        -speed_norm
        * speed
        * (ship.drag_factor + lift_norm_n**2 * ship.lift_inefficiency / speed_norm**2)
    )
    np.testing.assert_allclose(ship.drag_n, expected_drag_n, rtol=1e-10)


def test_lift_induced_drag_is_zero_when_lift_inefficiency_is_zero():
    """lift_inefficiency == 0.0 (the conf.get default) drops the induced term."""
    speed = np.array([0.0, 200.0, 20.0])
    ship = _make_simple_flying_ship(speed, lift_inefficiency=0.0)

    ship.compute_derivatives()

    expected_drag_n = -magnitude(speed) * speed * ship.drag_factor
    np.testing.assert_allclose(ship.drag_n, expected_drag_n, rtol=1e-10)


def test_lift_induced_drag_adds_to_baseline_drag():
    """Nonzero lift_inefficiency strictly increases drag over the baseline."""
    speed = np.array([0.0, 200.0, 20.0])
    baseline = _make_simple_flying_ship(speed, lift_inefficiency=0.0)
    induced = _make_simple_flying_ship(speed, lift_inefficiency=0.05)

    baseline.compute_derivatives()
    induced.compute_derivatives()

    assert magnitude(induced.drag_n) > magnitude(baseline.drag_n)


def test_lift_induced_drag_scales_with_lift_inefficiency():
    """
    Lower aspect-ratio/Oswald-efficiency wings (higher lift_inefficiency)
    mean more induced drag.
    """
    speed = np.array([0.0, 200.0, 20.0])
    low = _make_simple_flying_ship(speed, lift_inefficiency=0.03)
    high = _make_simple_flying_ship(speed, lift_inefficiency=0.08)

    low.compute_derivatives()
    high.compute_derivatives()

    assert magnitude(high.drag_n) > magnitude(low.drag_n)


def test_lift_induced_drag_absent_at_rest():
    """No lift nor drag at zero speed, regardless of lift_inefficiency."""
    ship = _make_simple_flying_ship(np.zeros(3), lift_inefficiency=0.05)

    ship.compute_derivatives()

    np.testing.assert_array_equal(ship.drag_n, np.zeros(3))


def test_lift_induced_drag_uses_clipped_lift_magnitude():
    """The induced-drag term uses the post-clip lift magnitude, so it stays
    bounded along with lift_n once max_thrust_n clipping kicks in."""
    speed = np.array([0.0, 200.0, 20.0])
    unclipped = _make_simple_flying_ship(
        speed, lift_inefficiency=0.05, lift_factor=10.0, max_thrust_n=1.0e9
    )
    clipped = _make_simple_flying_ship(
        speed, lift_inefficiency=0.05, lift_factor=10.0, max_thrust_n=100.0
    )

    unclipped.compute_derivatives()
    clipped.compute_derivatives()

    # The applied lift force is capped...
    assert magnitude(clipped.lift_n) == pytest.approx(clipped.max_thrust_n)
    assert magnitude(unclipped.lift_n) > clipped.max_thrust_n
    # ...and so is the induced-drag contribution.
    assert magnitude(clipped.drag_n) < magnitude(unclipped.drag_n)

    speed_norm = magnitude(speed)
    expected_drag_n = (
        -speed_norm
        * speed
        * (
            clipped.drag_factor
            + clipped.max_thrust_n**2 * clipped.lift_inefficiency / speed_norm**2
        )
    )
    np.testing.assert_allclose(clipped.drag_n, expected_drag_n, rtol=1e-10)


# ---------------------------
# turn rate profile
# ---------------------------


def test_turn_rate_scale_anchor_points():
    """
    The profile hits its anchors: 50% at idle, 100% at 60% throttle, 70% at
    full thrust and 10% at max boost.
    """
    assert turn_rate_scale(0.0) == pytest.approx(0.5)
    assert turn_rate_scale(0.6) == pytest.approx(1.0)
    assert turn_rate_scale(1.0) == pytest.approx(0.7)
    assert turn_rate_scale(2.0) == pytest.approx(0.1)


def test_turn_rate_scale_boost_is_linear():
    """
    Between full thrust and max boost the scale falls linearly.
    """
    assert turn_rate_scale(1.5) == pytest.approx(0.4)


def test_turn_rate_scale_bounded_and_clamped():
    """
    The scale never exceeds 1 (the parabola peak is clipped) and the throttle
    is clamped to [0, boost max].
    """
    throttles = np.linspace(0.0, 2.0, 201)
    assert max(turn_rate_scale(t) for t in throttles) == pytest.approx(1.0)
    assert turn_rate_scale(-1.0) == pytest.approx(0.5)
    assert turn_rate_scale(5.0) == pytest.approx(0.1)


def test_set_inputs_scales_turn_rates_with_throttle():
    """
    set_inputs applies the throttle-dependent scale to the commanded rates.
    """

    class ConcreteShip(Ship):
        def apply_damage(self, damage, damage_type):
            pass

        def ship_handle_health(self):
            pass

    class FakeTime:
        def get_time_step(self):
            return 1.0

    class FakeGame:
        game_time = FakeTime()

    ship = object.__new__(ConcreteShip)
    ship.game = FakeGame()
    ship.max_pitch_rate_radps = 1.0
    ship.max_roll_rate_radps = 1.0
    ship.max_yaw_rate_radps = 1.0
    ship.max_thrust_n = 1.0
    ship.inputs_filter_time_s = 1e-6  # effectively no filtering
    ship.scalar_thrust_n = 0.0
    ship.pqr = np.zeros(3)

    ship.set_inputs(throttle=1.0, yaw_rate=1.0, pitch_rate=1.0, roll_rate=1.0)

    np.testing.assert_allclose(ship.pqr, [0.7, 0.7, 0.7], atol=1e-3)


class EngineShip(Ship):
    """A ship whose engines can be cut, flying straight ahead at 100 m/s."""

    online = True

    def apply_damage(self, damage, damage_type):
        pass

    def ship_handle_health(self):
        pass

    def engines_online(self):
        return self.online


def make_engine_ship(online: bool) -> EngineShip:
    """
    :param online: Whether its engines run
    :return: An EngineShip, rolling at 0.5 rad/s, with unfiltered inputs
    """

    class FakeTime:
        def get_time_step(self):
            return 1.0

    class FakeGame:
        game_time = FakeTime()

    ship = object.__new__(EngineShip)
    ship.online = online
    ship.game = FakeGame()
    ship.max_pitch_rate_radps = 1.0
    ship.max_roll_rate_radps = 1.0
    ship.max_yaw_rate_radps = 1.0
    ship.max_thrust_n = 1.0
    ship.brake_factor_nspm = 10.0
    ship.speed = np.array([0.0, 100.0, 0.0])
    ship.forward = np.array([0.0, 1.0, 0.0])
    ship.inputs_filter_time_s = 1e-6  # effectively no filtering
    ship.scalar_thrust_n = 0.0
    ship.pqr = np.array([0.0, 0.5, 0.0])
    return ship


@pytest.mark.parametrize("online", [True, False])
def test_set_inputs_brakes_only_with_engines_online(online):
    """
    Below the zero thrust position, an airplane-model ship brakes, unless its
    engines are offline (a fighter out of engine energy): it then just coasts.
    """
    ship = make_engine_ship(online)

    ship.set_inputs(throttle=0.0, yaw_rate=0.0, pitch_rate=0.0, roll_rate=0.0)

    if online:
        assert ship.scalar_thrust_n < 0.0
    else:
        assert ship.scalar_thrust_n == pytest.approx(0.0)


def test_set_inputs_keeps_the_rotation_with_engines_offline():
    """
    Offline engines cannot change the rotation: the ship keeps spinning as it
    was, whatever the commands.
    """
    ship = make_engine_ship(online=False)

    ship.set_inputs(throttle=0.5, yaw_rate=1.0, pitch_rate=-1.0, roll_rate=0.0)

    np.testing.assert_allclose(ship.pqr, [0.0, 0.5, 0.0])


def test_engine_sound_switches_as_the_engines_stop_and_restart():
    """
    Offline engines muffle and slow down the engine loop, which stops following
    the throttle; it comes back as the engines restart.
    """
    ship = make_engine_ship(online=True)
    ship.parent = None  # no cockpit: no sputter
    ship.sound = MagicMock()
    ship.engine_sound_volume = 10.0
    ship.is_engine_sound_online = True

    ship.online = False
    ship.adjust_engine_pitch(throttle=1.0)
    ship.sound.setVolume.assert_called_once_with(10.0 * ENGINE_OFFLINE_VOLUME_FACTOR)
    ship.sound.setPlayRate.assert_called_once_with(ENGINE_OFFLINE_PLAY_RATE)

    ship.adjust_engine_pitch(throttle=2.0)
    ship.sound.setPlayRate.assert_called_once()

    ship.online = True
    ship.adjust_engine_pitch(throttle=1.0)
    ship.sound.setVolume.assert_called_with(10.0)
    assert ship.sound.setPlayRate.call_args.args[0] != ENGINE_OFFLINE_PLAY_RATE


def make_roaring_ship():
    ship = make_engine_ship(online=True)
    ship.parent = None  # no cockpit: no sputter
    ship.sound = MagicMock()
    ship.sound.status.return_value = AudioSound.READY
    ship.engine_sound_volume = 10.0
    ship.is_engine_sound_online = True
    return ship


def test_a_roaring_engine_sound_follows_full_thrust_not_the_throttle():
    """Through a hyperspace jump, the engine sounds at full thrust, whatever
    the imposed throttle; it follows the throttle again afterwards."""
    ship = make_roaring_ship()
    ship.adjust_engine_pitch(throttle=JUMP_ENGINE_SOUND_THROTTLE)
    full_thrust_rate = ship.sound.setPlayRate.call_args.args[0]
    ship.adjust_engine_pitch(throttle=0.5)
    cruise_rate = ship.sound.setPlayRate.call_args.args[0]

    ship.roar_engine_sound(True)
    assert ship.sound.setPlayRate.call_args.args[0] == full_thrust_rate
    ship.adjust_engine_pitch(throttle=0.5)
    assert ship.sound.setPlayRate.call_args.args[0] == full_thrust_rate

    ship.roar_engine_sound(False)
    ship.adjust_engine_pitch(throttle=0.5)
    assert ship.sound.setPlayRate.call_args.args[0] == cruise_rate


def test_roaring_starts_a_silent_engine_loop_once():
    """The loading screen's jump plays before the engine loop's delayed start:
    roaring starts it, and the delayed start does not restart it."""
    ship = make_roaring_ship()

    ship.roar_engine_sound(True)
    ship.sound.play.assert_called_once()

    ship.sound.status.return_value = AudioSound.PLAYING
    ship._play_engine_sound()
    ship.sound.play.assert_called_once()


def test_roaring_without_an_engine_sound_is_a_no_op():
    ship = make_ship_without_init()
    ship.sound = None

    ship.roar_engine_sound(True)
    ship.roar_engine_sound(False)


@pytest.mark.parametrize("damage_type, jolts", [(PHYSICAL, True), (ION, False)])
def test_take_hit_applies_damage_and_jolts_only_physical_hits(damage_type, jolts):
    """
    A hit is applied with its damage type; only a physical one pushes the ship.
    """
    ship = make_ship_without_init()
    ship.apply_damage = MagicMock()
    ship.game = MagicMock()

    ship.take_hit(
        damage=50.0,
        normal_world_vector=np.array([1.0, 0.0, 0.0]),
        damage_type=damage_type,
    )

    ship.apply_damage.assert_called_once_with(damage=50.0, damage_type=damage_type)
    assert bool(np.any(ship.impact_force_n)) is jolts
    assert ship.game.delayed_methods.do_method_later.called is jolts


def test_adjust_engine_pitch_without_engine_sound_is_a_no_op():
    """
    A ship type without an engine sound (e.g. ordnance) is silent: adjusting the
    engine pitch does nothing.
    """
    ship = make_ship_without_init()
    ship.sound = None

    ship.adjust_engine_pitch(throttle=1.0)


# ---------------------------
# orientation renormalization (long time steps)
# ---------------------------


def _make_integrating_ship(integrated_state):
    """A ship whose integrator hands back `integrated_state`, with the rest of
    move_ship_physics (derivatives, re-registration) stubbed out."""
    ship = object.__new__(_DerivativesShip)
    ship.game = MagicMock()
    ship.game.integrator.get_state_variables.return_value = integrated_state
    ship.integrator_idx = 0
    ship.parent = MagicMock()
    ship.parent.record = False
    ship.position_correction = np.zeros(3)
    ship.velocity_correction = np.zeros(3)
    ship.warp_target_speed_mps = None
    ship.max_speed_mps = 1000.0
    ship.compute_derivatives = MagicMock()
    ship._register_integrator = MagicMock()
    return ship


@pytest.mark.parametrize("scale", [0.3, 1.0, 1.0001, 1.3, 25.0])
def test_move_ship_physics_renormalizes_the_orientation(scale):
    """
    The integrated quaternion drifts off unit norm after a long time step; it
    must be renormalized before use, so the physics frame matches the render
    node's (Panda normalizes the quaternion it is given).
    """
    direction = np.array([0.5, -0.5, 0.5, 0.5])  # unit
    state = np.concatenate((np.arange(3.0), direction * scale, [10.0, 0.0, 0.0]))
    ship = _make_integrating_ship(state)

    ship.move_ship_physics()

    np.testing.assert_allclose(magnitude(ship.orientation), 1.0)
    np.testing.assert_allclose(ship.orientation, direction)
    # the state registered for the next step carries the unit quaternion
    np.testing.assert_allclose(ship.state[3:7], direction)


def test_move_ship_physics_renormalization_leaves_the_rest_of_the_state():
    """
    Only the quaternion is rescaled: position and speed pass through untouched.
    """
    state = np.concatenate(([1.0, 2.0, 3.0], [2.0, 0.0, 0.0, 0.0], [4.0, 5.0, 6.0]))
    ship = _make_integrating_ship(state)

    ship.move_ship_physics()

    np.testing.assert_allclose(ship.position, [1.0, 2.0, 3.0])
    np.testing.assert_allclose(ship.speed, [4.0, 5.0, 6.0])
    np.testing.assert_allclose(ship.orientation, [1.0, 0.0, 0.0, 0.0])


def test_ship_keeps_its_angle_of_attack_and_side_slip():
    """The airflow angles of the last derivatives are readable on the ship."""
    speed = np.array([10.0, 200.0, 20.0])  # nose off the velocity, up and sideways
    ship = _make_simple_flying_ship(speed, lift_inefficiency=0.0)

    ship.compute_derivatives()

    assert abs(ship.angle_of_attack_deg) == pytest.approx(
        np.degrees(np.arctan2(20.0, 200.0))
    )
    assert abs(ship.side_slip_angle_deg) == pytest.approx(
        np.degrees(np.arcsin(10.0 / magnitude(speed)))
    )


def test_ship_without_airflow_has_no_angle_of_attack():
    ship = _make_simple_flying_ship(np.zeros(3), lift_inefficiency=0.0)
    ship.angle_of_attack_deg = ship.side_slip_angle_deg = 12.0

    ship.compute_derivatives()

    assert ship.angle_of_attack_deg == 0.0
    assert ship.side_slip_angle_deg == 0.0
