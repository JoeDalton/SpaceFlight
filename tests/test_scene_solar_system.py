"""
Unit tests for the planet scene of Mission 3 and Free Flight
(space_flight.scenes.scenes: SceneSolarSystem).

The scene's wiring runs on stand-ins; the ground heights
under Mission 3 are queried from WorldBuilder's terrain (no window, no
workers). One end-to-end test builds the real planet terrain through
WorldBuilder's World, loads its ground and traverses it.
"""

import re
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from panda3d.core import (
    BitMask32,
    CollisionHandlerQueue,
    CollisionNode,
    CollisionSegment,
    CollisionTraverser,
)
from world_builder import parse_world
from world_builder.settings import WorldSettings
from world_builder.terrain.biomes import BIOMES
from world_builder.terrain.planet import Planet
from world_builder.terrain.query import TerrainQuery
from world_builder.world import BodyLook, World

from space_flight.game.collisions import CollisionLayers
from space_flight.game.levels import mission3_level as mission3
from space_flight.scenes import scenes
from space_flight.scenes.scenes import (
    Scene,
    SceneSolarSystem,
    scene_factory,
)

# ---------------------------------------------------------------------------
# Scene
# ---------------------------------------------------------------------------


def test_scene_factory_knows_the_solar_system():
    assert isinstance(
        scene_factory(game=None, scene_name="solar_system"), SceneSolarSystem
    )


# ---------------------------------------------------------------------------
# The world file
# ---------------------------------------------------------------------------


def test_the_world_file_is_the_solar_system():
    """The home planet with its air, clouds and sea, its airless moon, an ice
    planet and its ring, a lava planet and the Sun (a body without terrain, with a star
    block): all defined by the file."""
    world = parse_world(SceneSolarSystem.WORLD_PATH)
    planet, moon, ice, volcanic, sun = world.bodies
    assert [planet.name, moon.name, ice.name, volcanic.name, sun.name] == [
        "planet",
        "moon",
        "ice",
        "volcanic",
        "sun",
    ]
    assert sun.spec is None and sun.star is not None
    assert [field.name for field in world.fields] == ["ring"]
    assert planet.atmosphere is not None
    clouds = planet.climate.weather.clouds
    assert clouds is not None and clouds.cirrus_family is not None
    assert planet.ocean is not None and planet.spec.has_ocean
    assert moon.atmosphere is None
    assert world.sky is not None


def test_the_world_file_brings_every_file_it_needs():
    """The linked body files and the stamps and paints images are all in the
    world's folder (it moves as a whole)."""
    folder = SceneSolarSystem.WORLD_PATH.parent
    text = "".join(path.read_text() for path in folder.glob("*.yaml"))
    linked = set(re.findall(r"file:\s*([\w.]+\.yaml)", text))
    images = set(re.findall(r"(?:heightmap|mask):\s*(\S+\.png)", text))
    assert linked >= {
        "planet.yaml",
        "moon.yaml",
        "ice.yaml",
        "sun.yaml",
        "ring.yaml",
        "sky.yaml",
    }
    assert images
    for name in linked | images:
        assert (folder / name).is_file(), name


def test_the_level_frame_is_the_planets():
    """Chart positions are placed around the planet's centre, wherever the
    file puts it."""
    planet = parse_world(SceneSolarSystem.WORLD_PATH).bodies[0]
    frame = SceneSolarSystem.level_frame()
    assert frame.radius == planet.spec.radius_m
    assert frame.centre == pytest.approx(planet.position_m)
    reference = frame.position(0, 0, 0)
    assert np.linalg.norm(reference - frame.centre) == pytest.approx(frame.radius)
    assert SceneSolarSystem(game=None).default_up_direction == pytest.approx(frame.up)


# ---------------------------------------------------------------------------
# Scene
# ---------------------------------------------------------------------------


def _scene(monkeypatch):
    """A SceneSolarSystem over a stand-in game, its loaded world a mock."""
    game_world = SimpleNamespace(
        world=MagicMock(),
        depth=MagicMock(),
        update=MagicMock(),
        load_steps=MagicMock(side_effect=lambda *a, **k: iter([None, None])),
    )
    load = MagicMock(return_value=game_world)
    monkeypatch.setattr(scenes, "load_world", load)
    position = np.array([10.0, 20.0, 30.0])
    game = SimpleNamespace(
        app=SimpleNamespace(
            graphics_settings=SimpleNamespace(world_settings=lambda: "settings")
        ),
        game_time=SimpleNamespace(get_current_time=lambda: 4.0),
        player=SimpleNamespace(pawn=SimpleNamespace(position=position)),
    )
    return SceneSolarSystem(game=game), load, position


def test_the_world_is_loaded_from_its_file_as_the_game_runs_it(monkeypatch):
    scene, load, _ = _scene(monkeypatch)
    scene.build_upfront()

    args, kwargs = load.call_args
    assert args == (scene.game.app, SceneSolarSystem.WORLD_PATH)
    assert kwargs["settings"] == "settings"
    assert kwargs["clock"]() == 4.0  # the game's clock
    assert kwargs["light_scale"] == SceneSolarSystem.LIGHT_SCALE
    # The light at the ships is reckoned every few frames
    assert kwargs["light_period"] == scenes.LIGHT_PERIOD_FRAMES
    assert scene.world is scene.game_world.world
    assert scene.depth is scene.game_world.depth
    # Every terrain is solid (the moon and the ring too), WorldBuilder's doing
    assert load.call_args.kwargs["collision_mask"] == CollisionLayers.TERRAIN_INTO
    scene.world.enable_collision.assert_not_called()


def test_the_world_follows_the_player(monkeypatch):
    """Render's origin is the player: the world (and its depth camera) is
    updated around it."""
    scene, _, position = _scene(monkeypatch)
    scene.build_upfront()

    scene.update_after_recenter()

    scene.game_world.update.assert_called_once_with(position)


def test_the_scene_uses_the_worlds_depth_camera_as_it_is(monkeypatch):
    """One reversed camera (WorldBuilder #57): nothing of the game's to add
    to its update (no split to keep clear of the shield bubbles any more)."""
    scene, load, _ = _scene(monkeypatch)
    update = load.return_value.depth.update
    scene.build_upfront()

    assert scene.depth.update is update


def test_the_mirror_takes_the_depth_cameras_convention(monkeypatch):
    """The rear-view mirror draws the scene with its own camera: it takes
    the world's camera's depth mode, and the standard one back when the
    camera goes."""
    from world_builder.depth import DEPTH_STANDARD

    scene, load, _ = _scene(monkeypatch)
    mirror = MagicMock()
    scene.game.player.rear_view_mirror = mirror
    scene.build_upfront()

    mirror.set_depth_mode.assert_called_once_with(load.return_value.depth.mode)
    scene.release_depth()
    mirror.set_depth_mode.assert_called_with(DEPTH_STANDARD)


def test_shields_and_effects_behind_clouds_and_the_mirror(monkeypatch):
    """Translucent surfaces (shields, fire, smoke, sparks) are tracked by the
    world (the clouds in front of them hide them); the mirror's view has no
    cover (the clouds are marched for the main view)."""
    scene, load, _ = _scene(monkeypatch)
    mirror = MagicMock()
    scene.game.player.rear_view_mirror = mirror
    from panda3d.core import NodePath

    nodes = [NodePath(name) for name in ("fire", "smoke", "sparks")]
    fire, smoke, sparks = (SimpleNamespace(node_path=node) for node in nodes)
    scene.game.fire_smoke_pool = SimpleNamespace(fire=fire, smoke=smoke)
    scene.game.spark_fx_pool = sparks
    scene.build_upfront()
    world = load.return_value.world
    world.cover_off_in.assert_called_once_with(mirror.mirror_np)
    # The game's effects, made before the scene, are hidden by clouds too
    tracked = [call.args[0] for call in world.track_translucent.call_args_list]
    assert tracked == nodes
    world.track_translucent.reset_mock()

    bubble = NodePath("bubble")
    scene.track_translucent(bubble)
    world.track_translucent.assert_called_once_with(bubble)
    scene.untrack_translucent(bubble)
    world.untrack_translucent.assert_called_once_with(bubble)


def test_without_a_window_the_scene_has_no_depth_camera(monkeypatch):
    """Headless (no window), load_world builds no depth camera: the scene
    keeps none, leaves the mirror alone, and releases nothing."""
    scene, load, _ = _scene(monkeypatch)
    load.return_value.depth = None
    mirror = MagicMock()
    scene.game.player.rear_view_mirror = mirror
    scene.build_upfront()

    assert scene.depth is None
    mirror.set_depth_mode.assert_not_called()
    scene.release_depth()
    mirror.set_depth_mode.assert_not_called()


def test_cleaning_removes_the_depth_camera_once_before_the_world(monkeypatch):
    scene, _, _ = _scene(monkeypatch)
    scene.build_upfront()
    scene.speed_dust_cloud = MagicMock()
    order = []
    depth, world = scene.depth, scene.world
    depth.destroy.side_effect = lambda: order.append("depth")
    world.destroy.side_effect = lambda: order.append("world")

    scene.release_depth()  # FlightState.exit, before the render pipeline goes
    scene.clean()

    assert order == ["depth", "world"]
    assert scene.world is None and scene.game_world is None


def test_the_graphics_settings_light_the_world_with_every_shadow():
    """The saved quality (high by default) draws the mountains', the clouds'
    and the objects' shadows: a model tracked as the scene does receives
    the terrain's, the clouds' and the bodies' shadows and casts its own."""
    import yaml

    from space_flight.global_architecture.graphics_settings import (
        DEFAULT_GRAPHICS_FILE,
    )

    config = yaml.safe_load(DEFAULT_GRAPHICS_FILE.read_text())
    settings = WorldSettings.from_dict(config["world"])
    shadows = settings.shadows
    assert shadows.terrain_map_size > 0
    assert shadows.cloud_map_size > 0
    assert shadows.cloud_shadow_steps > 0
    assert shadows.object_shadows
    assert SceneSolarSystem.MODELS_CAST_SHADOWS
    assert SceneSolarSystem.MODELS_USE_WORLD_SHADER


# ---------------------------------------------------------------------------
# Mission 3 over the planet
# ---------------------------------------------------------------------------

# Clearance kept between Mission 3's ships and the ground or sea
MISSION3_CLEARANCE_M = 150.0


def _mission3_points() -> np.ndarray:
    """:return: Every spawn point and waypoint of Mission 3, the player's
    included, with points every 250 m along each route"""
    points = [np.array(mission3.PLAYER_POSITION, dtype=float)]
    for wave in (
        mission3.TRANSPORTS,
        mission3.ESCORT,
        mission3.FIRST_WAVE,
        mission3.SECOND_WAVE,
        mission3.THIRD_WAVE,
        mission3.FOURTH_WAVE,
    ):
        route = [np.array(p, dtype=float) for p in [wave.spawn_point, *wave.waypoints]]
        for a, b in zip(route, route[1:]):
            n = max(1, int(np.linalg.norm(b - a) // 250))
            points += [a + (b - a) * t for t in np.linspace(0, 1, n + 1)]
    return np.array(points)


def test_mission3_starts_clear_of_the_ground():
    """Every Mission 3 ship and route is above the ground and the sea, on the
    finest terrain level."""
    body = parse_world(SceneSolarSystem.WORLD_PATH).bodies[0]
    spec = body.spec
    scenes_frame = SceneSolarSystem.level_frame()
    planet = Planet(spec)
    query = TerrainQuery(planet, include_ocean=True, level=planet.grid.max_level)
    points = _mission3_points()
    # World frame -> planet frame
    planet_points = points - scenes_frame.centre
    altitude = np.linalg.norm(planet_points, axis=1) - spec.radius_m
    ground = query.height_at(planet_points)
    assert (altitude - ground).min() > MISSION3_CLEARANCE_M


# ---------------------------------------------------------------------------
# Collision, end to end
# ---------------------------------------------------------------------------

# Where the smoke test's player hovers (the sea under it is at z = 0)
# 1000 m above the sea north-east of the coast (chart metres)
_HOVER = SceneSolarSystem.level_frame().position(4000.0, 8000.0, 1000.0)


def test_planet_terrain_is_solid_to_a_laser(spaceflight_app):
    """
    The planet's terrain, built by World as the world file defines it, loaded around
    the player, stops a laser-masked segment fired straight down: one
    "terrain" entry, on the low ground or sea under the origin, facing up,
    whose owner knows its material.

    The drawn mesh, not the finest one, is solid: at this altitude its coarser
    triangles put the ground a few metres off the finest level's.
    """
    native = pytest.importorskip("world_builder.terrain.native")
    planet = parse_world(SceneSolarSystem.WORLD_PATH).bodies[0]
    bare = BodyLook(
        planet.name, planet.spec, position_m=planet.position_m, mass_kg=planet.mass_kg
    )
    try:
        world = World(
            spaceflight_app,
            [bare],
            lights=False,
            collision_mask=CollisionLayers.TERRAIN_INTO,
        )
    except native.NativeCollisionError as error:
        pytest.skip(f"No native terrain collision: {error}")
    try:
        quiet_since, deadline = None, time.monotonic() + 120.0
        while quiet_since is None or time.monotonic() - quiet_since < 0.5:
            assert time.monotonic() < deadline, "the ground did not load"
            world.update(_HOVER)
            time.sleep(0.005)
            if world.loading:
                quiet_since = None
            elif quiet_since is None:
                quiet_since = time.monotonic()

        # The player is at the render origin: the sea is 1000 m below it
        root = spaceflight_app.render.attach_new_node("smoke_root")
        segment = CollisionNode("laser")
        up = SceneSolarSystem.level_frame().up_at(_HOVER)
        segment.add_solid(CollisionSegment(*(-900 * up), *(-1100 * up)))
        segment.set_from_collide_mask(CollisionLayers.MUNITION_FROM)
        segment.set_into_collide_mask(BitMask32.all_off())
        segment_path = root.attach_new_node(segment)
        queue = CollisionHandlerQueue()
        traverser = CollisionTraverser()
        traverser.add_collider(segment_path, queue)
        traverser.traverse(spaceflight_app.render)

        entries = [queue.get_entry(i) for i in range(queue.get_num_entries())]
        assert [e.get_into_node().name for e in entries] == ["terrain"]
        entry = entries[0]
        point = entry.get_surface_point(spaceflight_app.render)
        # The ground there stands 236 m above the sea in the current planet.yaml
        assert np.dot(point, up) == pytest.approx(-764.0, abs=30.0)
        assert np.dot(entry.get_surface_normal(spaceflight_app.render), up) > 0.9
        owner = entry.get_into_node_path().get_python_tag("owner")
        assert owner.material_at(point, spaceflight_app.render) in {"water", *BIOMES}
        root.remove_node()
    finally:
        world.destroy()


def test_scene_up_follows_minus_gravity_or_defaults_to_world_z():
    from types import SimpleNamespace

    from space_flight.scenes.scenes import Scene

    scene = Scene(game=None)
    default = np.array([0, 0, 1])
    # No world, or no bodies: world +Z
    assert np.array_equal(scene.up_at([5.0, 5.0, 5.0]), default)
    unit = lambda p: np.asarray(p, dtype=float) / np.linalg.norm(p)  # noqa: E731
    scene.world = SimpleNamespace(bodies=[1], up_at=lambda p: unit(p))
    up = scene.up_at([3.0, 0.0, 4.0])
    assert np.allclose(up, [0.6, 0.0, 0.8])
    # Negligible gravity (the world gives no "up"): world +Z
    scene.world = SimpleNamespace(bodies=[1], up_at=lambda p: None)
    scene._up = None  # reckoned again
    assert np.array_equal(scene.up_at([3.0, 0.0, 4.0]), default)


def test_scene_up_is_reckoned_at_the_player_and_kept_a_while(monkeypatch):
    """Up is the player's for every position, reckoned again once
    UP_REFRESH_S has passed."""
    from types import SimpleNamespace

    from space_flight.scenes.scenes import UP_REFRESH_S, Scene

    now = [100.0]
    monkeypatch.setattr(scenes.time, "monotonic", lambda: now[0])
    pawn = SimpleNamespace(position=np.array([0.0, 0.0, 10.0]))
    scene = Scene(game=SimpleNamespace(player=SimpleNamespace(pawn=pawn)))
    calls = []

    def up_at(p):
        calls.append(np.array(p))
        return np.asarray(p, dtype=float) / np.linalg.norm(p)

    scene.world = SimpleNamespace(bodies=[1], up_at=up_at)
    # Anywhere: the player's up
    assert np.allclose(scene.up_at([10.0, 0.0, 0.0]), [0.0, 0.0, 1.0])
    assert np.allclose(scene.up_at([0.0, 10.0, 0.0]), [0.0, 0.0, 1.0])
    assert len(calls) == 1
    # A second later, where the player is now
    pawn.position = np.array([10.0, 0.0, 0.0])
    now[0] += UP_REFRESH_S
    assert np.allclose(scene.up_at([0.0, 0.0, 1.0]), [1.0, 0.0, 0.0])
    assert len(calls) == 2


def _node_scene(tracked_nodes=()):
    """A Scene over a stand-in world that records track_light calls."""
    from panda3d.core import NodePath

    scene = Scene(game=None)
    calls = []
    tracked = list(tracked_nodes)

    def track_light(node, cast, shader):
        calls.append((node, cast, shader))
        tracked.append(node)

    scene.world = SimpleNamespace(
        tracked=SimpleNamespace(nodes=tracked),
        track_light=track_light,
    )
    return scene, calls, NodePath


def test_scene_tracks_anchored_models_to_cast_shadows():
    scene, calls, NodePath = _node_scene()
    ship = NodePath("ship_node")
    scene.track_model(ship)
    assert calls == [(ship, True, True)]


def test_scene_tracks_a_hierarchy_once():
    """Turrets and props anchored below a tracked ship follow it."""
    scene, calls, NodePath = _node_scene()
    ship = NodePath("ship_node")
    mount = ship.attach_new_node("mount")
    scene.track_model(ship)
    scene.track_model(ship)
    scene.track_model(mount)
    assert [call[0] for call in calls] == [ship]


def test_scene_without_a_world_tracks_nothing():
    from panda3d.core import NodePath

    Scene(game=None).track_model(NodePath("ship_node"))  # no error


# ---------------------------------------------------------------------------
# Positions on the bodies and the ring
# ---------------------------------------------------------------------------


def test_body_position_is_lat_lon_alt_on_the_body():
    ice = next(
        b for b in parse_world(SceneSolarSystem.WORLD_PATH).bodies if b.name == "ice"
    )
    centre = np.asarray(ice.position_m)
    pole = np.asarray(SceneSolarSystem.body_position("ice", 90.0, 0.0, 1000.0))
    assert np.allclose(pole - centre, [0.0, 0.0, ice.radius_m + 1000.0])
    east = np.asarray(SceneSolarSystem.body_position("ice", 0.0, 90.0, 0.0))
    assert np.allclose(east - centre, [0.0, ice.radius_m, 0.0])
    with pytest.raises(KeyError):
        SceneSolarSystem.body_position("nowhere", 0.0, 0.0, 0.0)


def test_field_position_lies_in_the_rings_plane():
    ring = parse_world(SceneSolarSystem.WORLD_PATH).fields[0]
    offset = np.asarray(
        SceneSolarSystem.field_position("ring", 7.5e6, 40.0)
    ) - np.asarray(ring.position_m)
    axis = np.asarray([0.25, 0.1, 1.0]) / np.linalg.norm([0.25, 0.1, 1.0])
    assert np.linalg.norm(offset) == pytest.approx(7.5e6)
    assert abs(offset @ axis) < 1e-3
    with pytest.raises(KeyError):
        SceneSolarSystem.field_position("nowhere", 1.0, 0.0)
