"""
Unit tests for SFX 3D sound placement and Doppler velocities
(space_flight.fx.sfx).

SFX.__init__ needs a live ShowBase (audio managers, camera), so the SFX tests
bypass it via object.__new__() and mock the Audio3DManager. The
PhysicsAudio3DManager tests build a real one on a mock audio manager and
window-less NodePaths.
"""

import gc
from unittest.mock import MagicMock

import numpy as np
import pytest
from direct.task.TaskManagerGlobal import taskMgr
from panda3d.core import LPoint3f, LVector3f, NodePath

from space_flight.fx import sfx as sfx_mod
from space_flight.fx.impact_gain import MAX_DISTANCE_M, REFERENCE_DISTANCE_M
from space_flight.fx.sfx import SFX, PhysicsAudio3DManager


class _Body:
    """Stands in for a ship: anything with a world-frame speed."""

    def __init__(self, speed):
        self.speed = np.array(speed, dtype=float)


@pytest.fixture
def manager():
    root = NodePath("render")
    listener = root.attachNewNode("camera")
    audio3d = PhysicsAudio3DManager(MagicMock(), listener, root=root)
    yield audio3d
    taskMgr.remove("Audio3DManager-updateTask")


def test_sound_velocity_follows_its_source_live(manager):
    sound, body = MagicMock(), _Body([10.0, -150.0, 2.5])
    manager.set_sound_velocity_source(sound, body)
    assert tuple(manager.getSoundVelocity(sound)) == (10.0, -150.0, 2.5)
    body.speed = np.array([0.0, 80.0, 0.0])
    assert tuple(manager.getSoundVelocity(sound)) == (0.0, 80.0, 0.0)


def test_sound_without_source_is_static(manager):
    sound = MagicMock()
    assert tuple(manager.getSoundVelocity(sound)) == (0.0, 0.0, 0.0)
    manager.set_sound_velocity_source(sound, _Body([1.0, 2.0, 3.0]))
    manager.set_sound_velocity_source(sound, None)
    assert tuple(manager.getSoundVelocity(sound)) == (0.0, 0.0, 0.0)


def test_detach_sound_drops_its_velocity_source(manager):
    sound, body = MagicMock(), _Body([5.0, 0.0, 0.0])
    manager.attachSoundToObject(sound, manager.root.attachNewNode("ship"))
    manager.set_sound_velocity_source(sound, body)
    manager.detachSound(sound)
    assert tuple(manager.getSoundVelocity(sound)) == (0.0, 0.0, 0.0)


def test_destroyed_source_falls_back_to_zero_and_is_not_kept_alive(manager):
    sound = MagicMock()
    manager.set_sound_velocity_source(sound, _Body([5.0, 0.0, 0.0]))
    gc.collect()
    assert tuple(manager.getSoundVelocity(sound)) == (0.0, 0.0, 0.0)


def test_listener_velocity_follows_its_source(manager):
    assert tuple(manager.getListenerVelocity()) == (0.0, 0.0, 0.0)
    player = _Body([0.0, 120.0, 0.0])
    manager.set_listener_velocity_source(player)
    assert tuple(manager.getListenerVelocity()) == (0.0, 120.0, 0.0)
    manager.set_listener_velocity_source(None)
    assert tuple(manager.getListenerVelocity()) == (0.0, 0.0, 0.0)


def test_update_feeds_physics_velocities_to_the_audio_backend(manager):
    sound, ship = MagicMock(), _Body([0.0, -100.0, 0.0])
    node = manager.root.attachNewNode("ship")
    node.setPos(0.0, 300.0, 0.0)
    manager.attachSoundToObject(sound, node)
    manager.set_sound_velocity_source(sound, ship)
    player = _Body([0.0, 50.0, 0.0])  # held: sources are weak references
    manager.set_listener_velocity_source(player)

    manager.update()

    sound.set3dAttributes.assert_called_with(0.0, 300.0, 0.0, 0.0, -100.0, 0.0)
    listener_args = manager.audio_manager.audio3dSetListenerAttributes.call_args[0]
    assert tuple(listener_args[3:6]) == (0.0, 50.0, 0.0)


def _make_sfx() -> SFX:
    sfx = object.__new__(SFX)
    sfx.audio3d = MagicMock()
    sfx.audio3d.getSoundVelocity.return_value = LVector3f(0, 0, 0)
    return sfx


def test_attach_sound_places_the_sound_at_the_node_immediately():
    sfx = _make_sfx()
    sound, node = MagicMock(), MagicMock()
    node.getPos.return_value = LPoint3f(12.0, 270.0, -3.0)

    sfx.attach_sound(sound, node)

    sfx.audio3d.attachSoundToObject.assert_called_once_with(sound, node)
    sfx.audio3d.set_sound_velocity_source.assert_called_once_with(sound, None)
    node.getPos.assert_called_once_with(sfx.audio3d.root)
    sound.set3dAttributes.assert_called_once_with(12.0, 270.0, -3.0, 0.0, 0.0, 0.0)


def test_cannon_fire_places_the_sound_before_playing_it():
    sfx = _make_sfx()
    game = MagicMock(headless=False)
    sound = MagicMock()
    sound_pool = MagicMock()
    sound_pool.get_sound.return_value = sound
    node = MagicMock()
    node.getPos.return_value = LPoint3f(0.0, 250.0, 0.0)

    sfx.cannon_fire(game=game, sound_pool=sound_pool, node=node)

    calls = [name for name, _, _ in sound.method_calls]
    assert calls.index("set3dAttributes") < calls.index("play")


def test_attach_sound_places_the_sound_with_its_source_velocity():
    sfx = _make_sfx()
    sfx.audio3d.getSoundVelocity.return_value = LVector3f(0.0, -120.0, 0.0)
    sound, node, ship = MagicMock(), MagicMock(), MagicMock()
    node.getPos.return_value = LPoint3f(0.0, 250.0, 0.0)

    sfx.attach_sound(sound, node, velocity_source=ship)

    sfx.audio3d.set_sound_velocity_source.assert_called_once_with(sound, ship)
    sound.set3dAttributes.assert_called_once_with(0.0, 250.0, 0.0, 0.0, -120.0, 0.0)


def test_cannon_fire_gives_the_shot_the_firing_actors_velocity():
    sfx = _make_sfx()
    sound, node, shooter = MagicMock(), MagicMock(), MagicMock()
    sound_pool = MagicMock()
    sound_pool.get_sound.return_value = sound
    node.getPos.return_value = LPoint3f(0.0, 0.0, 0.0)

    sfx.cannon_fire(
        game=MagicMock(headless=False),
        sound_pool=sound_pool,
        node=node,
        velocity_source=shooter,
    )

    sfx.audio3d.set_sound_velocity_source.assert_called_once_with(sound, shooter)


def _distant_impact(sfx, impact_type, hit_pos, player_pos=(0.0, 0.0, 0.0), **kwargs):
    """
    :return: The sound drawn from the impact type's pool, after an impact
    """
    pool = MagicMock()
    sound = MagicMock()
    pool.get_sound.return_value = sound
    if impact_type == "target":
        sfx.distant_target_hit_sound_pool = pool
    else:
        sfx.terrain_hit_sound_pool = pool
    render = NodePath("render")
    sfx.app = MagicMock(render=render, camera=render.attachNewNode("camera"))
    sfx.audio3d.root = render
    sfx.distant_impact_hit(
        game=MagicMock(headless=False),
        player_ship_pos=np.array(player_pos),
        hit_pos=np.array(hit_pos, dtype=float),
        impact_type=impact_type,
        **kwargs,
    )
    return sound


def test_distant_impact_hit_uses_the_player_volume_for_the_players_own_shot():
    sfx = _make_sfx()

    # Within the reference distance the gain is 1: only the multipliers remain
    sound = _distant_impact(sfx, "target", [10.0, 0.0, 0.0], is_player=True)

    sound.setVolume.assert_called_once_with(
        sfx_mod.TARGET_HIT_SOUND_MULTIPLIER * sfx_mod.PLAYER_DISTANT_IMPACT_VOLUME
    )


def test_distant_impact_hit_uses_the_npc_volume_for_an_npcs_shot():
    sfx = _make_sfx()

    sound = _distant_impact(sfx, "terrain", [10.0, 0.0, 0.0], is_player=False)

    sound.setVolume.assert_called_once_with(
        sfx_mod.TERRAIN_HIT_SOUND_MULTIPLIER * sfx_mod.NPC_DISTANT_IMPACT_VOLUME
    )


def test_distant_impact_hit_defaults_to_the_npc_volume():
    sfx = _make_sfx()

    sound = _distant_impact(sfx, "target", [10.0, 0.0, 0.0])

    sound.setVolume.assert_called_once_with(
        sfx_mod.TARGET_HIT_SOUND_MULTIPLIER * sfx_mod.NPC_DISTANT_IMPACT_VOLUME
    )


def test_distant_impact_hit_leaves_the_physical_attenuation_to_openal():
    """
    Without boost, the volume does not change with the distance before the
    fade: OpenAL attenuates the sound, placed at its emission point.
    """
    sfx = _make_sfx()

    near = _distant_impact(sfx, "terrain", [REFERENCE_DISTANCE_M / 2, 0, 0])
    far = _distant_impact(sfx, "terrain", [0, 4 * REFERENCE_DISTANCE_M, 0])

    assert far.setVolume.call_args.args[0] == pytest.approx(
        near.setVolume.call_args.args[0]
    )


def test_distant_impact_hit_fades_out_before_the_maximum_distance():
    sfx = _make_sfx()

    near = _distant_impact(sfx, "terrain", [10.0, 0, 0])
    fading = _distant_impact(sfx, "terrain", [0, 0.9 * MAX_DISTANCE_M, 0])

    assert 0 < fading.setVolume.call_args.args[0] < near.setVolume.call_args.args[0]


def test_distant_impact_hit_boost_makes_far_impacts_louder(monkeypatch):
    sfx = _make_sfx()
    hit = [0, 4 * REFERENCE_DISTANCE_M, 0]
    physical = _distant_impact(sfx, "terrain", hit).setVolume.call_args.args[0]
    monkeypatch.setattr(sfx_mod, "DISTANT_IMPACT_BOOST", 1.0)

    boosted = _distant_impact(sfx, "terrain", hit).setVolume.call_args.args[0]

    # Total gain (1/4) ** 0.5 = 1/2, of which OpenAL applies 1/4
    assert boosted == pytest.approx(2.0 * physical)


def test_distant_impact_hit_is_silent_beyond_the_maximum_distance():
    sfx = _make_sfx()

    sound = _distant_impact(sfx, "terrain", [MAX_DISTANCE_M, 0.0, 0.0])

    sound.play.assert_not_called()
    sfx.terrain_hit_sound_pool.get_sound.assert_not_called()


def test_distant_impact_hit_on_the_player_position_does_not_crash():
    sfx = _make_sfx()

    sound = _distant_impact(sfx, "terrain", [3.0, 4.0, 5.0], player_pos=(3.0, 4.0, 5.0))

    sound.play.assert_called_once()


def test_distant_impact_hit_places_the_sound_at_its_emission_point():
    """
    The sound is at the impact, relative to the player (render's origin), and
    OpenAL attenuates it from the reference distance on.
    """
    sfx = _make_sfx()
    sound = _distant_impact(
        sfx, "terrain", [100.0, 500.0, 425.0], player_pos=(100.0, 200.0, 25.0)
    )

    attached_sound, node = sfx.audio3d.attachSoundToObject.call_args.args
    assert attached_sound is sound
    assert node.getParent() == sfx.app.render
    assert tuple(node.getPos()) == pytest.approx((0.0, 300.0, 400.0))
    sound.set3dMinDistance.assert_called_once_with(REFERENCE_DISTANCE_M)


def test_other_3d_sounds_get_the_default_min_distance_back():
    """
    Pools are shared (the player's crash into terrain draws from the terrain
    impact pool): a 3D sound played otherwise gets Panda's default min distance.
    """
    sfx = _make_sfx()
    pool, sound = MagicMock(), MagicMock()
    pool.get_sound.return_value = sound
    sfx.audio3d.root = NodePath("render")

    sfx._play_pooled(
        MagicMock(),
        pool,
        volume=1.0,
        release_name="test",
        randomize_pitch=True,
        node=sfx.audio3d.root.attachNewNode("node"),
    )

    sound.set3dMinDistance.assert_called_once_with(sfx_mod.DEFAULT_3D_MIN_DISTANCE_M)


def test_distant_impact_hit_skips_the_sound_when_its_pool_is_exhausted():
    sfx = _make_sfx()
    sfx.terrain_hit_sound_pool = MagicMock()
    sfx.terrain_hit_sound_pool.get_sound.side_effect = RuntimeError("empty")
    render = NodePath("render")
    sfx.app = MagicMock(render=render, camera=render.attachNewNode("camera"))

    sfx.distant_impact_hit(
        game=MagicMock(headless=False),
        player_ship_pos=np.zeros(3),
        hit_pos=np.array([10.0, 0.0, 0.0]),
        impact_type="terrain",
    )

    sfx.audio3d.attachSoundToObject.assert_not_called()
