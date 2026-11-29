"""
Unit tests for collisions.py: bitmask selection, the same-vehicle owner test,
and the handlers (subsystem pushback, munition hits on shields and
destructibles, sensor contacts). Handlers run on a CollisionSystem built
without __init__, fed mocked collision entries, so no ShowBase is needed.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import numpy as np
import pytest
from panda3d.core import (
    BitMask32,
    CollisionBox,
    CollisionHandlerQueue,
    CollisionNode,
    CollisionSegment,
    CollisionSphere,
    CollisionTraverser,
    CollisionTube,
    NodePath,
    Point3,
    Vec3,
)

from space_flight.fx import spark_fx
from space_flight.game.collisions import (
    COLLISION_DAMAGE_FACTOR,
    CollisionLayers,
    CollisionSystem,
    owners_share_vehicle,
)
from space_flight.game.render_origin import RenderOrigin
from space_flight.weapons import ION, PHYSICAL

if TYPE_CHECKING:
    from space_flight.actors.major_ship.shield import Shield
    from space_flight.actors.major_ship.sub_system import SubSystem
    from space_flight.actors.ship import Ship
    from space_flight.weapons.laser_cannon import LaserShot

# ---------------------------
# define_collision_masks
# ---------------------------


def test_subsystem_masks_are_into_only():
    """
    A "subsystem" collider is into-only (like terrain): it never initiates
    collisions and is not added to the collision handler, but it is hit by
    munitions, sensors and destructibles.
    """
    from_mask, into_mask, add_to_handler = CollisionLayers.define_collision_masks(
        "subsystem"
    )

    assert from_mask == BitMask32.allOff()
    assert into_mask == (
        CollisionLayers.MUNITION | CollisionLayers.SENSOR | CollisionLayers.DESTRUCTIBLE
    )
    assert add_to_handler is False


def test_unknown_collider_type_raises():
    """
    An unrecognised collider type is rejected.
    """
    with pytest.raises(ValueError):
        CollisionLayers.define_collision_masks("not_a_type")


# ---------------------------
# owners_share_vehicle
# ---------------------------


def test_same_object_shares_vehicle():
    """
    An owner always shares a vehicle with itself.
    """
    owner = SimpleNamespace(mounted_on=None)

    assert owners_share_vehicle(owner, owner) is True


def test_subsystem_shares_vehicle_with_its_ship_both_orders():
    """
    A subsystem and the ship it is mounted on are the same vehicle, whichever
    way round the collision is reported.
    """
    ship = SimpleNamespace(mounted_on=None)
    subsystem = SimpleNamespace(mounted_on=ship)

    assert owners_share_vehicle(subsystem, ship) is True
    assert owners_share_vehicle(ship, subsystem) is True


def test_sibling_subsystems_share_vehicle():
    """
    Two subsystems bolted onto the same ship are the same vehicle.
    """
    ship = SimpleNamespace(mounted_on=None)
    generator = SimpleNamespace(mounted_on=ship)
    turret = SimpleNamespace(mounted_on=ship)

    assert owners_share_vehicle(generator, turret) is True


def test_unrelated_ships_do_not_share_vehicle():
    """
    Two independent ships (and a subsystem vs a foreign ship) are not exempt.
    """
    ship_a = SimpleNamespace(mounted_on=None)
    ship_b = SimpleNamespace(mounted_on=None)
    subsystem_a = SimpleNamespace(mounted_on=ship_a)

    assert owners_share_vehicle(ship_a, ship_b) is False
    assert owners_share_vehicle(subsystem_a, ship_b) is False


def test_standalone_mountables_do_not_share_vehicle():
    """
    Two owners that are mounted on nothing (mounted_on=None) are not exempt just
    because they both stand alone.
    """
    standalone_a = SimpleNamespace(mounted_on=None)
    standalone_b = SimpleNamespace(mounted_on=None)

    assert owners_share_vehicle(standalone_a, standalone_b) is False


def test_none_owner_never_shares_vehicle():
    """
    A missing owner (mid-removal) never shares a vehicle.
    """
    owner = SimpleNamespace(mounted_on=None)

    assert owners_share_vehicle(None, owner) is False
    assert owners_share_vehicle(owner, None) is False


def test_owner_without_mounted_on_attribute_is_safe():
    """
    Owners that predate the mounted_on convention are treated as unmounted.
    """
    plain_a = object()
    plain_b = object()

    assert owners_share_vehicle(plain_a, plain_b) is False


# ---------------------------
# ship_into_subsystem pushback
# ---------------------------


class PassThroughOrigin:
    """
    A render origin at the world's origin, handing points through unchanged:
    the mocked collision entries' points may be mocks themselves. (The
    conversions are tested in test_render_origin.py.)
    """

    origin = np.zeros(3)

    @staticmethod
    def to_world(point):
        return point

    @staticmethod
    def to_local(point):
        return point


def make_collision_system_without_init() -> CollisionSystem:
    """
    Build a CollisionSystem that bypasses __init__ (no ShowBase/traverser) with
    just enough game state for the handlers under test.

    :return: A bare :class:`CollisionSystem` with a mocked game.
    """
    system = object.__new__(CollisionSystem)
    system.game = MagicMock()
    system.game.render_origin = PassThroughOrigin()
    system.game.game_time.get_average_frame_rate.return_value = 60.0
    system.player_collision_damage_multiplier = 1.0
    return system


def make_pushback_entry(
    ship: Ship, subsystem: SubSystem, surface_normal: Vec3
) -> MagicMock:
    """
    Fake a Panda3D collision entry for a ship-into-subsystem collision.

    :param ship: The incoming ship (from-owner)
    :param subsystem: The subsystem being hit (into-owner)
    :param surface_normal: The outward surface normal the entry reports
    :return: A mock collision entry wired with those owners and normal.
    """
    entry = MagicMock()
    entry.from_node_path.python_tags = {"owner": ship}
    entry.into_node_path.python_tags = {"owner": subsystem}
    entry.getSurfaceNormal.return_value = surface_normal
    return entry


def test_ship_into_subsystem_pushes_parent_not_subsystem():
    """
    A ship ramming a subsystem pushes the incoming ship and the subsystem's
    parent ship apart, damages the incoming ship and the subsystem, but never
    pushes the subsystem itself nor damages the parent ship.
    """
    system = make_collision_system_without_init()

    host = MagicMock()
    host.speed = np.zeros(3)
    host.mass_kg = 800.0
    host.mounted_on = None

    subsystem = MagicMock(health=100.0)
    subsystem.mounted_on = host

    ship = MagicMock()
    ship.speed = np.array([-10.0, 0.0, 0.0])  # closing on the subsystem
    ship.mass_kg = 100.0
    ship.mounted_on = None

    # Normal points out of the subsystem, towards the incoming ship (+x)
    entry = make_pushback_entry(ship, subsystem, Vec3(1.0, 0.0, 0.0))

    system.ship_into_subsystem_pushback(entry)

    # The incoming ship is pushed back (away from the subsystem, +x) and damaged
    ship.push.assert_called_once()
    ship_kwargs = ship.push.call_args.kwargs
    assert ship_kwargs["damage"] == pytest.approx(0.05 * 10.0**2)
    assert ship_kwargs["velocity_correction"][0] > 0.0

    # The parent ship recoils (-x) but takes no damage
    host.push.assert_called_once()
    host_kwargs = host.push.call_args.kwargs
    assert host_kwargs["damage"] == pytest.approx(0.0)
    assert host_kwargs["velocity_correction"][0] < 0.0

    # The subsystem takes the damage but is never pushed
    subsystem.apply_damage.assert_called_once_with(
        damage=pytest.approx(0.05 * 10.0**2), damage_type="physical"
    )
    subsystem.push.assert_not_called()

    # The heavy host barely moves compared to the light incoming ship
    assert abs(host_kwargs["velocity_correction"][0]) < abs(
        ship_kwargs["velocity_correction"][0]
    )


def test_ship_into_subsystem_ignores_own_ship():
    """
    A ship never collides with its own subsystems: the handler bails out with no
    pushback or damage.
    """
    system = make_collision_system_without_init()

    ship = MagicMock()
    ship.mounted_on = None
    subsystem = MagicMock()
    subsystem.mounted_on = ship  # bolted onto this very ship

    entry = make_pushback_entry(ship, subsystem, Vec3(1.0, 0.0, 0.0))

    system.ship_into_subsystem_pushback(entry)

    ship.push.assert_not_called()
    subsystem.apply_damage.assert_not_called()


def test_ship_into_subsystem_no_pushback_when_separating():
    """
    If the ship is already moving away from the subsystem, no impulse is
    applied to either body.
    """
    system = make_collision_system_without_init()

    host = MagicMock()
    host.speed = np.zeros(3)
    host.mass_kg = 800.0
    host.mounted_on = None

    subsystem = MagicMock(health=100.0)
    subsystem.mounted_on = host

    ship = MagicMock()
    ship.speed = np.array([10.0, 0.0, 0.0])  # moving away (+x), same as normal
    ship.mass_kg = 100.0
    ship.mounted_on = None

    entry = make_pushback_entry(ship, subsystem, Vec3(1.0, 0.0, 0.0))

    system.ship_into_subsystem_pushback(entry)

    # Separating: velocity corrections are zero for both bodies
    np.testing.assert_allclose(ship.push.call_args.kwargs["velocity_correction"], 0.0)
    np.testing.assert_allclose(host.push.call_args.kwargs["velocity_correction"], 0.0)


# ---------------------------
# collision damage — player multiplier
# ---------------------------


def test_init_reads_the_players_collision_damage_multiplier():
    """The player's collision damage multiplier is read once, at level load."""
    game = MagicMock()
    game.render_origin = RenderOrigin(NodePath("root"))
    game.app.gameplay_settings.config = {
        "player": {"collision_damage_multiplier": 0.25}
    }

    system = CollisionSystem(game=game)

    assert system.player_collision_damage_multiplier == 0.25


def test_collision_damage_scales_only_the_players_ship():
    """
    The player's ship takes the scaled collision damage, any other ship the
    base damage.
    """
    system = make_collision_system_without_init()
    system.player_collision_damage_multiplier = 0.5
    player_ship, bot_ship = MagicMock(), MagicMock()
    system.game.player.pawn = player_ship

    assert system.collision_damage(player_ship, 10.0) == pytest.approx(
        0.5 * COLLISION_DAMAGE_FACTOR * 10.0**2
    )
    assert system.collision_damage(bot_ship, 10.0) == pytest.approx(
        COLLISION_DAMAGE_FACTOR * 10.0**2
    )


def test_collision_damage_without_a_player_is_unscaled():
    """With no player (e.g. a bots-only run), no ship is scaled."""
    system = make_collision_system_without_init()
    system.player_collision_damage_multiplier = 0.5
    system.game.player = None

    assert system.collision_damage(MagicMock(), 10.0) == pytest.approx(
        COLLISION_DAMAGE_FACTOR * 10.0**2
    )


def test_player_ramming_a_subsystem_scales_only_the_players_damage():
    """
    When the player rams a subsystem, the player's ship takes the scaled damage
    and the subsystem the base damage.
    """
    system = make_collision_system_without_init()
    system.player_collision_damage_multiplier = 2.0

    host = MagicMock(speed=np.zeros(3), mass_kg=800.0, mounted_on=None)
    subsystem = MagicMock(mounted_on=host, health=100.0)
    ship = MagicMock(speed=np.array([-10.0, 0.0, 0.0]), mass_kg=100.0)
    ship.mounted_on = None
    system.game.player.pawn = ship
    entry = make_pushback_entry(ship, subsystem, Vec3(1.0, 0.0, 0.0))

    system.ship_into_subsystem_pushback(entry)

    base_damage = COLLISION_DAMAGE_FACTOR * 10.0**2
    assert ship.push.call_args.kwargs["damage"] == pytest.approx(2.0 * base_damage)
    subsystem.apply_damage.assert_called_once_with(
        damage=pytest.approx(base_damage), damage_type="physical"
    )


# ---------------------------
# shield masks
# ---------------------------


def test_shield_masks_are_laser_only_into():
    """
    A "shield" collider is into-only and only munitions hit it: its into-mask is
    the SHIELD bit alone, so ships/sensors (whose from-masks lack SHIELD) pass
    through.
    """
    from_mask, into_mask, add_to_handler = CollisionLayers.define_collision_masks(
        "shield"
    )

    assert from_mask == BitMask32.allOff()
    assert into_mask == CollisionLayers.SHIELD
    assert add_to_handler is False


def test_lasers_test_against_shields_but_ships_do_not():
    """
    Only munitions interact with a shield: the munition from-mask carries SHIELD
    while the ship/sensor from-masks do not.
    """
    assert bool(CollisionLayers.MUNITION_FROM & CollisionLayers.SHIELD)
    assert not bool(CollisionLayers.DESTRUCTIBLE_FROM & CollisionLayers.SHIELD)
    assert not bool(CollisionLayers.SENSOR_FROM & CollisionLayers.SHIELD)


# ---------------------------
# ordnance and flare masks
# ---------------------------


def _collide(from_type: str, into_type: str) -> bool:
    """Whether a from_type collider tests against an into_type collider."""
    from_mask, _, _ = CollisionLayers.define_collision_masks(from_type)
    _, into_mask, _ = CollisionLayers.define_collision_masks(into_type)
    return bool(from_mask & into_mask)


def test_ordnance_hits_what_munitions_hit_plus_flares():
    """
    Ordnance hits ships, terrain, subsystems and shields like a laser, and also
    flares; nothing hits ordnance.
    """
    for into_type in ("destructible", "terrain", "subsystem", "shield", "flare"):
        assert _collide("ordnance", into_type), into_type
    for from_type in ("laser", "ordnance", "destructible", "sensor"):
        assert not _collide(from_type, "ordnance"), from_type


def test_flares_only_stop_ordnance():
    """
    A flare is into-only and only ordnance hits it: two flares never collide,
    and lasers, ships and sensors pass through.
    """
    from_mask, _, add_to_handler = CollisionLayers.define_collision_masks("flare")

    assert from_mask == BitMask32.allOff()
    assert add_to_handler is False
    assert _collide("ordnance", "flare")
    for from_type in ("flare", "laser", "destructible", "sensor"):
        assert not _collide(from_type, "flare"), from_type


# ---------------------------
# ordnance_into_flare
# ---------------------------


def make_flare_entry(ordnance, flare) -> MagicMock:
    entry = MagicMock()
    entry.from_node_path.python_tags = {"owner": ordnance}
    entry.into_node_path.python_tags = {"owner": flare}
    return entry


def test_enemy_ordnance_and_flare_are_both_spent():
    """
    Ordnance hitting an enemy flare is stopped, and the flare is spent too.
    """
    system = make_collision_system_without_init()
    ordnance, flare = MagicMock(team=2), MagicMock(team=1)

    system.ordnance_into_flare(make_flare_entry(ordnance, flare))

    ordnance.on_impact.assert_called_once()
    flare.on_impact.assert_called_once()


def test_own_team_flares_do_not_stop_ordnance():
    """
    A team's own flares never stop its ordnance.
    """
    system = make_collision_system_without_init()
    ordnance, flare = MagicMock(team=1), MagicMock(team=1)

    system.ordnance_into_flare(make_flare_entry(ordnance, flare))

    ordnance.on_impact.assert_not_called()
    flare.on_impact.assert_not_called()


@pytest.mark.parametrize("spent", ["ordnance", "flare"])
def test_ordnance_into_flare_ignores_an_already_spent_one(spent):
    """
    An ordnance or flare already spent this frame (its owner tag cleared) takes
    no part in further contacts.
    """
    system = make_collision_system_without_init()
    ordnance, flare = MagicMock(team=2), MagicMock(team=1)
    entry = make_flare_entry(
        None if spent == "ordnance" else ordnance, None if spent == "flare" else flare
    )

    system.ordnance_into_flare(entry)

    ordnance.on_impact.assert_not_called()
    flare.on_impact.assert_not_called()


# ---------------------------
# munition_into_terrain
# ---------------------------


def test_munition_into_terrain_spends_it_at_its_own_position_without_contact_point():
    """
    On a terrain collider that reports no contact point or normal (an infinite
    plane), the sparks fall back to the munition's own position, and it is spent.
    """
    system = make_collision_system_without_init()
    munition = MagicMock(speed=np.array([0.0, 100.0, -50.0]))
    munition.impact_position.return_value = Vec3(1.0, 2.0, 3.0)
    entry = MagicMock()
    entry.from_node_path.python_tags = {"owner": munition}
    entry.into_node_path.python_tags = {"owner": SimpleNamespace(material="rock")}
    entry.hasSurfaceNormal.return_value = False
    entry.hasSurfacePoint.return_value = False

    system.munition_into_terrain(entry)

    spark_kwargs = system.game.spark_fx_pool.spawn.call_args.kwargs
    assert spark_kwargs["position"] == Vec3(1.0, 2.0, 3.0)
    munition.on_impact.assert_called_once()


def make_terrain_hit(terrain) -> MagicMock:
    """
    :param terrain: The terrain collider's owner
    :return: A munition's contact with it, at a reported surface point
    """
    entry = MagicMock()
    entry.from_node_path.python_tags = {"owner": MagicMock(speed=np.ones(3))}
    entry.into_node_path.python_tags = {"owner": terrain}
    entry.hasSurfaceNormal.return_value = True
    entry.getSurfaceNormal.return_value = Vec3(0.0, 0.0, 1.0)
    entry.hasSurfacePoint.return_value = True
    entry.getSurfacePoint.return_value = Vec3(10.0, 20.0, 0.0)
    return entry


def test_terrain_hit_sound_is_played_at_the_impact_point():
    """
    The terrain impact sound is placed at the surface point of the contact, not
    at its collider's parent node (whose origin can be anywhere on a body).
    """
    system = make_collision_system_without_init()
    entry = make_terrain_hit(SimpleNamespace(material="rock"))

    system.munition_into_terrain(entry)

    kwargs = system.game.app.sfx.distant_impact_hit.call_args.kwargs
    assert kwargs["impact_type"] == "terrain"
    assert tuple(kwargs["hit_pos"]) == (10.0, 20.0, 0.0)


def test_terrain_hit_sound_falls_back_to_the_munition_position():
    system = make_collision_system_without_init()
    munition = MagicMock(speed=np.array([0.0, 100.0, -50.0]))
    munition.impact_position.return_value = Vec3(1.0, 2.0, 3.0)
    entry = MagicMock()
    entry.from_node_path.python_tags = {"owner": munition}
    entry.into_node_path.python_tags = {"owner": SimpleNamespace(material="rock")}
    entry.hasSurfaceNormal.return_value = False
    entry.hasSurfacePoint.return_value = False

    system.munition_into_terrain(entry)

    kwargs = system.game.app.sfx.distant_impact_hit.call_args.kwargs
    assert kwargs["hit_pos"] == Vec3(1.0, 2.0, 3.0)


@pytest.mark.parametrize(
    "material,preset",
    [
        ("water", spark_fx.ICE),
        ("rock", spark_fx.ROCK),
        ("metal", spark_fx.METAL),
        (None, spark_fx.ROCK),
        ("lava", spark_fx.ROCK),
    ],
)
def test_terrain_sparks_by_its_material(material, preset):
    """A terrain of one material (ocean, asteroid field) sparks by it."""
    system = make_collision_system_without_init()
    system.munition_into_terrain(make_terrain_hit(SimpleNamespace(material=material)))
    assert spawned_spark_preset(system) is preset


def test_sparks_leave_a_turning_rock_with_its_surface():
    system = make_collision_system_without_init()
    rock = turning_rock([1.0, 2.0, 3.0])
    system.munition_into_terrain(make_terrain_hit(rock))
    spark_kwargs = system.game.spark_fx_pool.spawn.call_args.kwargs
    np.testing.assert_allclose(spark_kwargs["base_velocity"], [1.0, 2.0, 3.0])
    rock.velocity_at.assert_called_once_with(
        Vec3(10.0, 20.0, 0.0), system.game.root_node
    )


def test_sparks_leave_still_terrain_at_rest():
    system = make_collision_system_without_init()
    system.munition_into_terrain(make_terrain_hit(SimpleNamespace(material="rock")))
    spark_kwargs = system.game.spark_fx_pool.spawn.call_args.kwargs
    np.testing.assert_allclose(spark_kwargs["base_velocity"], 0.0)


@pytest.mark.parametrize(
    "material,preset",
    [
        ("water", spark_fx.ICE),
        ("snow", spark_fx.ICE),
        ("rock", spark_fx.ROCK),
        ("grass", spark_fx.ROCK),
        ("forest", spark_fx.ROCK),
        ("desert", spark_fx.ROCK),
        ("beach", spark_fx.ROCK),
        (None, spark_fx.ROCK),  # no collision chunk registered there
    ],
)
def test_planet_terrain_sparks_by_the_material_at_the_hit_point(material, preset):
    """
    A planet's terrain (WorldBuilder's TerrainSurface) has no single material:
    it is asked for the one at the hit point, in the game root's frame.
    """
    system = make_collision_system_without_init()
    terrain = SimpleNamespace(
        material=None, material_at=MagicMock(return_value=material)
    )

    system.munition_into_terrain(make_terrain_hit(terrain))

    terrain.material_at.assert_called_once_with(
        Vec3(10.0, 20.0, 0.0), system.game.root_node
    )
    assert spawned_spark_preset(system) is preset


# ---------------------------
# munition_into_shield
# ---------------------------


def make_laser_and_shield(
    velocity: list[float], enabled: bool = True, power: float = 60.0
) -> tuple[MagicMock, MagicMock]:
    """
    Build mock laser (from-owner) and shield (into-owner) for the handler.

    :param velocity: The laser's world velocity
    :param enabled: Whether the shield is currently up
    :param power: The laser's damage
    :return: A (laser, shield) pair of mocks.
    """
    laser = MagicMock()
    laser.speed = np.asarray(velocity, dtype=float)
    laser.power = power
    laser.damage_type = PHYSICAL
    laser.launch_position = np.array([1000.0, 0.0, 0.0])

    shield = MagicMock()
    shield.is_enabled = enabled
    # The laser was fired from outside the bubble, unless a test says otherwise
    shield.contains.return_value = False
    # A shield has no velocity of its own; it rides the ship it is mounted on.
    # Sparks spawned on a blocked hit read that velocity via _hit_velocity.
    shield.speed = None
    shield.mounted_on = SimpleNamespace(speed=np.zeros(3))
    return laser, shield


def make_shield_entry(
    laser: LaserShot, shield: Shield, surface_normal: Vec3
) -> MagicMock:
    """
    Fake a Panda3D collision entry for a laser-into-shield collision.

    :param laser: The laser (from-owner).
    :param shield: The shield being hit (into-owner).
    :param surface_normal: The outward surface normal the entry reports.
    :return: A mock collision entry wired with those owners and normal.
    """
    entry = MagicMock()
    entry.from_node_path.python_tags = {"owner": laser}
    entry.into_node_path.python_tags = {"owner": shield}
    entry.getSurfaceNormal.return_value = surface_normal
    return entry


def test_laser_from_outside_is_blocked():
    """
    A laser fired from outside the bubble is absorbed by the shield and
    removed.
    """
    system = make_collision_system_without_init()
    laser, shield = make_laser_and_shield(velocity=[-10.0, 0.0, 0.0])
    entry = make_shield_entry(laser, shield, Vec3(1.0, 0.0, 0.0))

    system.munition_into_shield(entry)

    shield.take_hit.assert_called_once()
    assert shield.take_hit.call_args.kwargs["damage"] == pytest.approx(60.0)
    assert shield.take_hit.call_args.kwargs["damage_type"] == laser.damage_type
    laser.on_impact.assert_called_once()


@pytest.mark.parametrize(
    "damage_type, preset", [(PHYSICAL, spark_fx.ICE), (ION, spark_fx.ION)]
)
def test_shield_hit_sparks_by_damage_type(damage_type, preset):
    """
    A blocked hit throws ice sparks off the bubble, electric ones for an ion
    hit, and passes the damage type on.
    """
    system = make_collision_system_without_init()
    laser, shield = make_laser_and_shield(velocity=[-10.0, 0.0, 0.0])
    laser.damage_type = damage_type
    entry = make_shield_entry(laser, shield, Vec3(1.0, 0.0, 0.0))

    system.munition_into_shield(entry)

    assert shield.take_hit.call_args.kwargs["damage_type"] == damage_type
    assert spawned_spark_preset(system) is preset


def test_laser_from_inside_passes_through():
    """
    A laser fired from inside the bubble is not blocked.
    """
    system = make_collision_system_without_init()
    laser, shield = make_laser_and_shield(velocity=[10.0, 0.0, 0.0])
    shield.contains.return_value = True
    entry = make_shield_entry(laser, shield, Vec3(1.0, 0.0, 0.0))

    system.munition_into_shield(entry)

    shield.take_hit.assert_not_called()
    laser.on_impact.assert_not_called()


def test_shield_checks_the_launch_point():
    """
    Whether the laser passes is decided on its launch point.
    """
    system = make_collision_system_without_init()
    laser, shield = make_laser_and_shield(velocity=[-10.0, 0.0, 0.0])
    entry = make_shield_entry(laser, shield, Vec3(1.0, 0.0, 0.0))

    system.munition_into_shield(entry)

    shield.contains.assert_called_once_with(laser.launch_position)


def test_disabled_shield_lets_lasers_through():
    """
    A downed (disabled) shield stops nothing, even a laser crossing inward.
    """
    system = make_collision_system_without_init()
    laser, shield = make_laser_and_shield(velocity=[-10.0, 0.0, 0.0], enabled=False)
    entry = make_shield_entry(laser, shield, Vec3(1.0, 0.0, 0.0))

    system.munition_into_shield(entry)

    shield.take_hit.assert_not_called()
    laser.on_impact.assert_not_called()


def test_munition_into_shield_ignores_missing_owners():
    """
    A laser or shield removed mid-frame (owner None) is handled without error.
    """
    system = make_collision_system_without_init()
    laser, shield = make_laser_and_shield(velocity=[-10.0, 0.0, 0.0])

    entry_no_laser = make_shield_entry(None, shield, Vec3(1.0, 0.0, 0.0))
    entry_no_shield = make_shield_entry(laser, None, Vec3(1.0, 0.0, 0.0))

    system.munition_into_shield(entry_no_laser)
    system.munition_into_shield(entry_no_shield)

    shield.take_hit.assert_not_called()


def test_laser_does_not_hit_its_own_ships_shield():
    """
    A laser fired by a turret mounted on a ship passes through that ship's own
    shield, even crossing inward (which would otherwise be blocked).
    """
    system = make_collision_system_without_init()
    ship = SimpleNamespace(mounted_on=None)
    turret = SimpleNamespace(mounted_on=ship)
    # Inward crossing (dot < 0) -> normally blocked; the owner check must win.
    laser, shield = make_laser_and_shield(velocity=[-10.0, 0.0, 0.0])
    laser.origin_ship = turret
    shield.mounted_on = ship
    entry = make_shield_entry(laser, shield, Vec3(1.0, 0.0, 0.0))

    system.munition_into_shield(entry)

    shield.take_hit.assert_not_called()
    laser.on_impact.assert_not_called()


# A capital ship's bubble: a capsule along y, like the star destroyer's
BIG_SHIELD_TUBE = ((0.0, -550.0, 0.0), (0.0, 450.0, 0.0), 480.0)


def traverse_munition_into_shield(system: CollisionSystem, munition, from_solid):
    """
    Run a real panda3d traversal of a munition collider against a real tube
    shield collider (BIG_SHIELD_TUBE) owned by a stand-in shield whose
    contains() is the real Shield.contains, then move the munition on by one
    frame of travel: the game handles collision events on the next frame.

    :param system: The collision system whose handler will read the entries
    :param munition: The munition (from-owner), with its world speed
    :param from_solid: The munition's collision solid (segment or sphere)
    :return: The shield, and the collision entries panda3d reported
    """
    from space_flight.actors.major_ship.shield import Shield as RealShield

    root = NodePath("root")
    point_a, point_b, radius = BIG_SHIELD_TUBE
    shield = MagicMock()
    shield.is_enabled = True
    shield.speed = None
    shield.mounted_on = SimpleNamespace(speed=np.zeros(3))
    shield.game = SimpleNamespace(root_node=root, render_origin=RenderOrigin(root))
    shield.node = root.attachNewNode("shield_node")
    shield.model = SimpleNamespace(
        shape_type="tube", point_a=point_a, point_b=point_b, radius_m=radius
    )
    shield.contains.side_effect = lambda point: RealShield.contains(shield, point)

    into_node = CollisionNode("shield")
    into_node.addSolid(CollisionTube(*point_a, *point_b, radius))
    into_node.setIntoCollideMask(BitMask32.bit(1))
    into_node.setFromCollideMask(BitMask32.allOff())
    shield.node.attachNewNode(into_node).setPythonTag("owner", shield)

    from_node = CollisionNode("munition")
    from_node.addSolid(from_solid)
    from_node.setFromCollideMask(BitMask32.bit(1))
    from_node.setIntoCollideMask(BitMask32.allOff())
    from_np = root.attachNewNode(from_node)
    from_np.setPythonTag("owner", munition)

    traverser = CollisionTraverser()
    queue = CollisionHandlerQueue()
    traverser.addCollider(from_np, queue)
    traverser.traverse(root)
    entries = list(queue.entries)

    # Handled next frame: the munition has moved on meanwhile
    from_np.setPos(Vec3(*(np.asarray(munition.speed) / 60.0)))
    system.game.root_node = root
    return shield, entries


@pytest.mark.parametrize(
    "launch, start, end, blocked",
    [
        ((0, 0, 900), (0, 0, 500), (0, 0, 450), True),  # outside, crossing in
        ((0, 0, 900), (0, 0, 470), (0, 0, 440), True),  # outside, missed the cross
        ((0, 0, 400), (0, 0, 300), (0, 0, 250), False),  # inside, to the axis
        ((0, 0, 60), (0, 0, 20), (0, 0, -30), False),  # inside, across the axis
        ((0, 0, 479), (0, 0, 470), (0, 0, 440), False),  # inside, by the wall
        ((0, 0, 400), (0, 0, 460), (0, 0, 510), False),  # inside, crossing out
    ],
    ids=[
        "outside_in",
        "outside_missed_crossing",
        "inside_to_axis",
        "inside_across",
        "inside_by_the_wall",
        "exiting",
    ],
)
def test_laser_against_a_real_shield_tube(launch, start, end, blocked):
    """
    A laser fired from outside the bubble is blocked, even when first reported
    wholly inside it (a frame longer than its segment); one fired inside passes,
    whichever way it flies. The handler runs a frame late, once the laser has
    moved on (regression: shots fired inside a star destroyer's bubble toward
    its axis hit the bubble, then shots from outside were let through).
    """
    system = make_collision_system_without_init()
    velocity = np.subtract(end, start) * 60.0  # the segment spans one 60 Hz frame
    laser, _ = make_laser_and_shield(velocity=velocity)
    laser.launch_position = np.array(launch, dtype=float)
    shield, entries = traverse_munition_into_shield(
        system, laser, CollisionSegment(*start, *end)
    )
    assert entries  # panda3d reports every case, inside ones included

    for entry in entries:
        system.munition_into_shield(entry)

    assert shield.take_hit.called is blocked
    assert laser.on_impact.called is blocked


@pytest.mark.parametrize(
    "launch, position, blocked",
    [
        ((0, 0, 900), (0, 0, 480.5), True),  # outside, straddling the surface
        ((0, 0, 900), (0, 0, 470), True),  # outside, jumped in within a frame
        ((0, 0, 400), (0, 0, 300), False),  # launched inside
    ],
    ids=["straddling", "tunnelled_in", "launched_inside"],
)
def test_ordnance_against_a_real_shield_tube(launch, position, blocked):
    """
    An ordnance follows the same launch-point rule as a laser.
    """
    system = make_collision_system_without_init()
    ordnance, _ = make_laser_and_shield(velocity=[0.0, 0.0, -1200.0])
    ordnance.launch_position = np.array(launch, dtype=float)
    shield, entries = traverse_munition_into_shield(
        system, ordnance, CollisionSphere(*position, 1.0)
    )
    assert entries

    for entry in entries:
        system.munition_into_shield(entry)

    assert shield.take_hit.called is blocked
    assert ordnance.on_impact.called is blocked


# ---------------------------
# munition_into_destructible — friendly fire
# ---------------------------


def make_destructible_entry(
    laser: LaserShot,
    destructible: Ship | SubSystem,
    surface_normal: Vec3 = Vec3(1.0, 0.0, 0.0),
) -> MagicMock:
    """
    Fake a Panda3D collision entry for a laser-into-destructible collision.

    :param laser: The laser (from-owner).
    :param destructible: The ship or subsystem being hit (into-owner).
    :param surface_normal: The outward surface normal the entry reports.
    :return: A mock collision entry wired with those owners and normal.
    """
    entry = MagicMock()
    entry.from_node_path.python_tags = {"owner": laser}
    entry.into_node_path.python_tags = {"owner": destructible}
    entry.getSurfaceNormal.return_value = surface_normal
    return entry


def test_laser_does_not_hit_the_ship_it_was_fired_from():
    """
    A turret's laser passes through the very ship it is mounted on.
    """
    system = make_collision_system_without_init()
    ship = MagicMock()
    ship.mounted_on = None
    turret = SimpleNamespace(mounted_on=ship, id="turret-id")
    laser = MagicMock()
    laser.origin_ship = turret
    laser.origin_ship_id = turret.id
    entry = make_destructible_entry(laser, ship)

    system.munition_into_destructible(entry)

    ship.take_hit.assert_not_called()
    laser.on_impact.assert_not_called()


def test_laser_does_not_hit_a_sibling_subsystem():
    """
    A turret's laser passes through another subsystem bolted onto the same ship
    (e.g. a shield generator or a second turret).
    """
    system = make_collision_system_without_init()
    ship = SimpleNamespace(mounted_on=None)
    turret = SimpleNamespace(mounted_on=ship, id="turret-id")
    sibling = MagicMock()
    sibling.mounted_on = ship
    sibling.id = "sibling-id"
    laser = MagicMock()
    laser.origin_ship = turret
    laser.origin_ship_id = turret.id
    entry = make_destructible_entry(laser, sibling)

    system.munition_into_destructible(entry)

    sibling.take_hit.assert_not_called()
    laser.on_impact.assert_not_called()


# ---------------------------
# munition_into_destructible — shielded vs bare-hull spark colour
# ---------------------------


def make_target_fighter(shield_level: float) -> SimpleNamespace:
    """
    A minimal enemy fighter for the destructible handler's spark-colour branch.

    Its take_hit depletes the shield, so a test that still expects ICE proves the
    handler samples the shield state BEFORE applying the hit.

    :param shield_level: Shield strength at the moment of impact.
    :return: A fighter stand-in with id, speed, shield_level and take_hit.
    """
    fighter = SimpleNamespace(
        id="target-id",
        mounted_on=None,
        speed=np.zeros(3),
        shield_level=shield_level,
        health=100.0,
    )
    fighter.take_hit = lambda damage, normal_world_vector, damage_type: setattr(
        fighter, "shield_level", max(0.0, fighter.shield_level - damage)
    )
    return fighter


def make_enemy_laser() -> MagicMock:
    """A laser fired by some other ship (so it is a genuine hit on the target)."""
    laser = MagicMock()
    laser.origin_ship = SimpleNamespace(mounted_on=None)
    laser.origin_ship_id = "shooter-id"
    laser.power = 10.0
    laser.damage_type = PHYSICAL
    return laser


def spawned_spark_preset(system: CollisionSystem) -> object:
    """Return the preset passed to the single expected spark spawn."""
    system.game.spark_fx_pool.spawn.assert_called_once()
    return system.game.spark_fx_pool.spawn.call_args.kwargs["preset"]


def test_hit_on_shielded_fighter_sparks_ice():
    """
    A laser hitting an enemy fighter whose shield is still up throws blue ICE
    sparks -- even though take_hit then drains that shield (state read first).
    """
    system = make_collision_system_without_init()
    system.game.player.pawn.id = "player-id"
    fighter = make_target_fighter(shield_level=50.0)
    entry = make_destructible_entry(make_enemy_laser(), fighter)

    system.munition_into_destructible(entry)

    assert spawned_spark_preset(system) is spark_fx.ICE


@pytest.mark.parametrize("damage_type", [PHYSICAL, ION])
def test_hit_passes_the_munitions_damage_type(damage_type):
    """
    The target takes the hit with the munition's damage type.
    """
    system = make_collision_system_without_init()
    system.game.player.pawn.id = "player-id"
    fighter = make_target_fighter(shield_level=50.0)
    fighter.take_hit = MagicMock()
    laser = make_enemy_laser()
    laser.damage_type = damage_type

    system.munition_into_destructible(make_destructible_entry(laser, fighter))

    assert fighter.take_hit.call_args.kwargs["damage_type"] == damage_type


@pytest.mark.parametrize("shield_level", [50.0, 0.0])
def test_ion_hit_sparks_ion_and_never_explodes(monkeypatch, shield_level):
    """
    An ion hit throws electric ION sparks, shield up or not, and no secondary
    explosion (it harms no hull).
    """
    monkeypatch.setattr("space_flight.game.collisions.random.random", lambda: 0.0)
    system = make_collision_system_without_init()
    system.game.player.pawn.id = "player-id"
    fighter = make_target_fighter(shield_level=shield_level)
    laser = make_enemy_laser()
    laser.damage_type = ION

    system.munition_into_destructible(make_destructible_entry(laser, fighter))

    assert spawned_spark_preset(system) is spark_fx.ION
    system.game.fire_smoke_pool.hit_burst.assert_not_called()


def test_hull_hit_on_a_shielded_major_ship_sparks_metal():
    """
    A laser reaching a major ship's hull throws metal sparks even while its
    bubble is up: its shield_level is the bubble's strength, which the shot got
    past (regression: shots fired inside a star destroyer's bubble at its hull,
    or at a hangar the hull collider overlaps, sparked blue).
    """
    system = make_collision_system_without_init()
    system.game.player.pawn.id = "player-id"
    major_ship = make_target_fighter(shield_level=40000.0)
    major_ship.category = "capital_ship"
    entry = make_destructible_entry(make_enemy_laser(), major_ship)

    system.munition_into_destructible(entry)

    assert spawned_spark_preset(system) is spark_fx.METAL


def test_hit_on_bare_hull_sparks_metal():
    """
    A laser hitting an enemy fighter with no shield left throws metal sparks.
    """
    system = make_collision_system_without_init()
    system.game.player.pawn.id = "player-id"
    fighter = make_target_fighter(shield_level=0.0)
    entry = make_destructible_entry(make_enemy_laser(), fighter)

    system.munition_into_destructible(entry)

    assert spawned_spark_preset(system) is spark_fx.METAL


# ---------------------------
# munition_into_destructible / munition_into_shield — player vs NPC impact sound
# ---------------------------


def test_npc_hit_on_a_target_is_not_marked_as_the_players():
    """
    A bot's shot landing on another (non-player) ship is reported to SFX as not
    the player's own shot.
    """
    system = make_collision_system_without_init()
    system.game.player.pawn.id = "player-id"
    fighter = make_target_fighter(shield_level=0.0)
    entry = make_destructible_entry(make_enemy_laser(), fighter)

    system.munition_into_destructible(entry)

    kwargs = system.game.app.sfx.distant_impact_hit.call_args.kwargs
    assert kwargs["is_player"] is False


def test_player_hit_on_a_target_is_marked_as_the_players():
    """
    The player's own shot landing on another ship is reported to SFX as the
    player's shot.
    """
    system = make_collision_system_without_init()
    system.game.player.pawn.id = "player-id"
    laser = make_enemy_laser()
    laser.origin_ship_id = "player-id"
    fighter = make_target_fighter(shield_level=0.0)
    entry = make_destructible_entry(laser, fighter)

    system.munition_into_destructible(entry)

    kwargs = system.game.app.sfx.distant_impact_hit.call_args.kwargs
    assert kwargs["is_player"] is True


def test_npc_hit_on_a_shield_is_not_marked_as_the_players():
    """
    A bot's shot absorbed by a shield is reported to SFX as not the player's
    own shot.
    """
    system = make_collision_system_without_init()
    system.game.player.pawn.id = "player-id"
    laser, shield = make_laser_and_shield(velocity=[-10.0, 0.0, 0.0])
    laser.origin_ship_id = "shooter-id"
    entry = make_shield_entry(laser, shield, Vec3(1.0, 0.0, 0.0))

    system.munition_into_shield(entry)

    kwargs = system.game.app.sfx.distant_impact_hit.call_args.kwargs
    assert kwargs["is_player"] is False


def test_player_hit_on_a_shield_is_marked_as_the_players():
    """
    The player's own shot absorbed by a shield is reported to SFX as the
    player's shot.
    """
    system = make_collision_system_without_init()
    system.game.player.pawn.id = "player-id"
    laser, shield = make_laser_and_shield(velocity=[-10.0, 0.0, 0.0])
    laser.origin_ship_id = "player-id"
    entry = make_shield_entry(laser, shield, Vec3(1.0, 0.0, 0.0))

    system.munition_into_shield(entry)

    kwargs = system.game.app.sfx.distant_impact_hit.call_args.kwargs
    assert kwargs["is_player"] is True


# ---------------------------
# Sensor contacts: read from a queue, only while the sensor is active
# ---------------------------


def _scene_with_sensor_and_obstacle():
    """
    A real traverser over a bare scene: a sensor sphere registered the way the
    game does it, overlapping a ship sphere. No ShowBase needed.
    """
    from panda3d.core import (
        CollisionHandlerEvent,
        CollisionHandlerQueue,
        CollisionTraverser,
        NodePath,
    )

    from space_flight.ai.collision_sensor import CollisionSensor
    from space_flight.game.collisions import attach_collision_sphere

    root = NodePath("render")
    system = make_collision_system_without_init()
    system.traverser = CollisionTraverser()
    system.sensor_queue = CollisionHandlerQueue()
    system.handler = CollisionHandlerEvent()
    system.game.app.render = root
    game = SimpleNamespace(collision_system=system)

    sensor = object.__new__(CollisionSensor)
    spheres = [
        attach_collision_sphere(
            game=game,
            name="sensor",
            radius=50.0,
            collider_type="sensor",
            parent_node=root,
            parent_object=sensor,
        )
        for _ in range(3)
    ]
    sensor.sphere_1, sensor.sphere_2, sensor.sphere_3 = spheres
    attach_collision_sphere(
        game=game,
        name="ship",
        radius=10.0,
        collider_type="destructible",
        parent_node=root,
        parent_object=MagicMock(),
        relative_position=[30.0, 0.0, 0.0],
    )
    system.sensor_into_obstacle = MagicMock()
    return system, sensor


def test_sensor_contacts_are_handled_right_after_the_traverse():
    """Each sensor contact goes to sensor_into_obstacle, without the messenger."""
    system, _ = _scene_with_sensor_and_obstacle()

    system.update_collisions()

    assert system.sensor_into_obstacle.call_count == 3  # one per sphere
    entry = system.sensor_into_obstacle.call_args.args[0]
    assert entry.from_node_path.name == "sensor"
    assert entry.into_node_path.name == "ship"


def test_inactive_sensor_is_left_out_of_the_traverse():
    system, sensor = _scene_with_sensor_and_obstacle()

    sensor.set_active(False)
    system.update_collisions()
    system.sensor_into_obstacle.assert_not_called()

    sensor.set_active(True)
    system.update_collisions()
    assert system.sensor_into_obstacle.call_count == 3


# ---------------------------
# attach_collision_box
# ---------------------------


def test_attach_collision_box_builds_a_tagged_box():
    """
    attach_collision_box attaches a box of the given centre and half-extents,
    masked as its collider type and tagged with its owner.
    """
    from space_flight.game.collisions import attach_collision_box

    game = MagicMock()

    game.render_origin = RenderOrigin(NodePath("root"))
    parent = NodePath("ship")
    owner = object()

    box_np = attach_collision_box(
        game=game,
        name="subsystem",
        center=[1.0, 2.0, 3.0],
        half_extents=[10.0, 20.0, 30.0],
        collider_type="subsystem",
        parent_node=parent,
        parent_object=owner,
    )

    solid = box_np.node().getSolid(0)
    assert isinstance(solid, CollisionBox)
    np.testing.assert_allclose(solid.getMin(), [-9.0, -18.0, -27.0])
    np.testing.assert_allclose(solid.getMax(), [11.0, 22.0, 33.0])
    _, into_mask, _ = CollisionLayers.define_collision_masks("subsystem")
    assert box_np.node().getIntoCollideMask() == into_mask
    assert box_np.getPythonTag("owner") is owner
    assert box_np.getParent() == parent


@pytest.mark.parametrize(
    "from_solid",
    [
        CollisionSphere(0, 0, -34, 6.0),  # a ship ramming the bay floor
        CollisionSegment(0, 0, -60, 0, 0, -10),  # a laser shot into the bay
        CollisionSphere(0, 0, -30.5, 1.0),  # an ordnance at the floor
    ],
    ids=["ship", "laser", "ordnance"],
)
def test_box_colliders_are_hit_by_ships_lasers_and_ordnance(from_solid):
    """
    Panda3d reports the game's from-solids (ship and ordnance spheres, laser
    segments) against a box subsystem collider, with the outward normal of the
    face hit: panda3d's own (for the ship pushback), or, when it reports a zero
    one (a laser on some faces), the face the hit point lies on.
    """
    root = NodePath("root")
    box = CollisionNode("bay")
    box.addSolid(CollisionBox((0.0, 0.0, 0.0), 90.0, 169.0, 30.0))
    box.setIntoCollideMask(BitMask32.bit(1))
    box.setFromCollideMask(BitMask32.allOff())
    root.attachNewNode(box)
    from_node = CollisionNode("from")
    from_node.addSolid(from_solid)
    from_node.setFromCollideMask(BitMask32.bit(1))
    from_node.setIntoCollideMask(BitMask32.allOff())
    from_np = root.attachNewNode(from_node)
    traverser = CollisionTraverser()
    queue = CollisionHandlerQueue()
    traverser.addCollider(from_np, queue)

    traverser.traverse(root)

    assert queue.getNumEntries() == 1
    entry = queue.getEntry(0)
    normal = entry.getSurfaceNormal(root)
    if normal.almostEqual(Vec3(0, 0, 0)):
        system = make_collision_system_without_init()
        system.game.root_node = root
        normal = system._box_face_normal(entry)
    np.testing.assert_allclose(normal, [0, 0, -1], atol=1e-6)


@pytest.mark.parametrize(
    "point, expected",
    [
        ((0.0, 6.0, -30.0), (0, 0, -1)),  # floor
        ((89.99, 0.0, 0.0), (1, 0, 0)),  # side
        ((0.0, -169.0, 10.0), (0, -1, 0)),  # aft wall
    ],
)
def test_box_face_normal_picks_the_face_of_the_hit_point(point, expected):
    """The fallback normal is the outward normal of the face hit, in world space."""
    root = NodePath("root")
    ship = root.attachNewNode("ship")
    ship.setH(90.0)  # turned: ship +x is world +y
    box = CollisionBox((0.0, 0.0, 0.0), 90.0, 169.0, 30.0)
    box_node = CollisionNode("bay")
    box_node.addSolid(box)
    box_np = ship.attachNewNode(box_node)
    entry = MagicMock()
    entry.getInto.return_value = box
    entry.getIntoNodePath.return_value = box_np
    entry.getSurfacePoint.return_value = Point3(*point)
    system = make_collision_system_without_init()
    system.game.root_node = root

    normal = system._box_face_normal(entry)

    np.testing.assert_allclose(
        normal, root.getRelativeVector(box_np, Vec3(*expected)), atol=1e-6
    )


# ---------------------------
# Kill credit: who hit whom
# ---------------------------


def test_a_munition_hit_credits_its_shooter():
    """The target is stamped with the shot's source before taking the hit."""
    system = make_collision_system_without_init()
    system.game.player.pawn.id = "player-id"
    fighter = make_target_fighter(shield_level=0.0)
    laser = make_enemy_laser()
    entry = make_destructible_entry(laser, fighter)

    system.munition_into_destructible(entry)

    assert fighter.last_hit_by is laser.source
    assert fighter.last_hit_cause == "weapon"


def test_ramming_a_subsystem_credits_the_rammer():
    system = make_collision_system_without_init()
    host = MagicMock(speed=np.zeros(3), mass_kg=800.0, mounted_on=None)
    subsystem = MagicMock(mounted_on=host, health=100.0)
    ship = MagicMock(speed=np.array([-10.0, 0.0, 0.0]), mass_kg=100.0)
    ship.mounted_on = None
    entry = make_pushback_entry(ship, subsystem, Vec3(1.0, 0.0, 0.0))

    system.ship_into_subsystem_pushback(entry)

    assert subsystem.last_hit_by.actor_id is ship.id
    assert subsystem.last_hit_cause == "ram"


def make_ship_at(position, speed, health=100.0) -> SimpleNamespace:
    """A ship for ship-into-ship pushback, recording the damage it takes."""
    ship = SimpleNamespace(
        id=object(),
        parent=SimpleNamespace(name="ship"),
        team=1,
        category="fighter",
        position=np.array(position, dtype=float),
        speed=np.array(speed, dtype=float),
        hit_box_radius_m=5.0,
        mass_kg=100.0,
        health=health,
    )
    ship.push = MagicMock()
    return ship


def make_ship_entry(ship_from, ship_into) -> MagicMock:
    entry = MagicMock()
    entry.from_node_path.python_tags = {"owner": ship_from}
    entry.into_node_path.python_tags = {"owner": ship_into}
    return entry


def test_ramming_a_ship_credits_the_rammer():
    system = make_collision_system_without_init()
    rammer = make_ship_at([8.0, 0.0, 0.0], [-10.0, 0.0, 0.0])
    victim = make_ship_at([0.0, 0.0, 0.0], [0.0, 0.0, 0.0])

    system.ship_into_ship_pushback(make_ship_entry(rammer, victim))

    victim.push.assert_called_once()
    assert victim.last_hit_by.actor_id is rammer.id
    assert victim.last_hit_cause == "ram"


def test_ramming_a_wreck_leaves_its_killer():
    system = make_collision_system_without_init()
    rammer = make_ship_at([8.0, 0.0, 0.0], [-10.0, 0.0, 0.0])
    wreck = make_ship_at([0.0, 0.0, 0.0], [0.0, 0.0, 0.0], health=0.0)
    wreck.last_hit_by = "the killer"

    system.ship_into_ship_pushback(make_ship_entry(rammer, wreck))

    assert wreck.last_hit_by == "the killer"


def make_terrain_entry(ship, terrain=None) -> MagicMock:
    """
    :param terrain: The terrain's owner; default a still one (no velocity_at)
    """
    entry = MagicMock()
    entry.from_node_path.python_tags = {"owner": ship}
    owner = terrain if terrain is not None else SimpleNamespace(material="rock")
    entry.into_node_path.python_tags = {"owner": owner}
    entry.getSurfaceNormal.return_value = Vec3(1.0, 0.0, 0.0)
    entry.getSurfacePoint.return_value = Vec3(5.0, 0.0, 0.0)
    return entry


def turning_rock(velocity) -> SimpleNamespace:
    """A terrain owner whose surface moves (an asteroid's AsteroidSurface)."""
    return SimpleNamespace(
        material="rock", velocity_at=MagicMock(return_value=np.array(velocity))
    )


def test_a_ship_matching_a_turning_rock_does_not_crash():
    """Moving with the rock's surface is no impact: no damage, no bounce."""
    system = make_collision_system_without_init()
    ship = make_ship_at([0.0, 0.0, 0.0], [-30.0, 0.0, 0.0], health=10.0)
    take_damage(ship)
    rock = turning_rock([-30.0, 0.0, 0.0])

    system.ship_into_terrain_pushback(make_terrain_entry(ship, rock))

    assert ship.health == 10.0
    np.testing.assert_allclose(ship.push.call_args.kwargs["velocity_correction"], 0.0)
    rock.velocity_at.assert_called_once_with(Vec3(5.0, 0.0, 0.0), system.game.root_node)


def test_a_turning_rock_hits_a_still_ship():
    """The rock's surface sweeping into a still ship hurts it and pushes it
    away as hard as the ship flying into a still rock would."""
    system = make_collision_system_without_init()
    still = make_ship_at([0.0, 0.0, 0.0], [0.0, 0.0, 0.0], health=10.0)
    take_damage(still)
    system.ship_into_terrain_pushback(
        make_terrain_entry(still, turning_rock([20, 0, 0]))
    )

    flying = make_ship_at([0.0, 0.0, 0.0], [-20.0, 0.0, 0.0], health=10.0)
    take_damage(flying)
    system.ship_into_terrain_pushback(make_terrain_entry(flying))

    assert still.health < 10.0
    assert still.health == pytest.approx(flying.health)
    np.testing.assert_allclose(
        still.push.call_args.kwargs["velocity_correction"],
        flying.push.call_args.kwargs["velocity_correction"],
    )


def take_damage(ship) -> None:
    """Make ship.push spend its damage from its health."""
    ship.push.side_effect = lambda damage, **kwargs: setattr(
        ship, "health", ship.health - damage
    )


def test_a_fatal_crash_credits_no_one():
    system = make_collision_system_without_init()
    ship = make_ship_at([0.0, 0.0, 0.0], [-100.0, 0.0, 0.0], health=10.0)
    ship.last_hit_by = "the player"
    take_damage(ship)

    system.ship_into_terrain_pushback(make_terrain_entry(ship))

    assert ship.health <= 0.0
    assert ship.last_hit_by is None
    assert ship.last_hit_cause == "crash"


def test_a_survived_crash_is_no_ones_hit():
    """A scrape is not put down to whoever last shot the ship (issue: a
    civilian grazing an asteroid read as the player firing on it)."""
    system = make_collision_system_without_init()
    ship = make_ship_at([0.0, 0.0, 0.0], [-1.0, 0.0, 0.0])
    ship.last_hit_by = "the player"
    take_damage(ship)

    system.ship_into_terrain_pushback(make_terrain_entry(ship))

    assert ship.health > 0.0
    assert ship.last_hit_by is None
    assert ship.last_hit_cause == "crash"


def test_crashing_a_wreck_leaves_its_killer():
    system = make_collision_system_without_init()
    wreck = make_ship_at([0.0, 0.0, 0.0], [-100.0, 0.0, 0.0], health=0.0)
    wreck.last_hit_by = "the killer"
    wreck.last_hit_cause = "weapon"
    take_damage(wreck)

    system.ship_into_terrain_pushback(make_terrain_entry(wreck))

    assert wreck.last_hit_by == "the killer"
    assert wreck.last_hit_cause == "weapon"
