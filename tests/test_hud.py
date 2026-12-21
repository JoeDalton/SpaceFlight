"""
Unit tests for the HUD (space_flight.ui.hud): the screen projection, the target
box tint while a missile is locked, the aiming cues (crosshair and lead
indicator), the incoming missile warning, the ordnance HUD (secondary weapons
drum and flares left) and the energy gauges.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from energy_fakes import make_energy_system
from panda3d.core import NodePath, PerspectiveLens, Point3, Vec3

from space_flight import WARP_REFUSED_BLINK_PERIOD_S, WARP_REFUSED_BLINKS
from space_flight.actors.energy import ENGINES, LASERS, SHIELDS
from space_flight.ai.missile.incoming_missile import IncomingMissile
from space_flight.game.render_origin import RenderOrigin
from space_flight.game.scenario import Mission
from space_flight.ui.comms_choice import CommsPrompt
from space_flight.ui.hud import (
    BOMB_ASSIST_CUE_OFFSET_Z,
    CHATTER,
    CHATTER_DISPLAY_S,
    CROSSHAIR_COLOR,
    CROSSHAIR_LOCKED_COLOR,
    DISABLED_TEXT,
    EDGE_HORIZONTAL,
    EDGE_VERTICAL,
    ENGINES_OFFLINE_TEXT,
    EVENT,
    EVENT_DISPLAY_S,
    FAVOURED_GAUGE_BRIGHTNESS,
    FAVOURED_GAUGE_SCALE,
    GAUGE_BRIGHTNESS,
    HINT,
    HINT_DISPLAY_S,
    HUD,
    KMPS_FROM_MPS,
    MIN_PROJECTION_DEPTH,
    MISSILE_WARNING_MAX_BLINK_PERIOD_S,
    MISSILE_WARNING_MIN_BLINK_PERIOD_S,
    OBJECTIVE_COLORS,
    OBJECTIVE_FLASH_DIM_ALPHA,
    OBJECTIVE_FLASH_PERIOD_S,
    OBJECTIVE_FLASH_S,
    TARGET_BOX_COLOR,
    TARGET_BOX_MISSILE_LOCKED_COLOR,
    AimHUD,
    EnergyHUD,
    ObjectivesHUD,
    OrdnanceHUD,
    ScenarioText,
    format_speed,
    gauge_brightness,
    is_on_screen,
    missile_warning_blink_period_s,
    missile_warning_text,
    pin_to_screen_edge,
    project_to_screen,
    refused_warp_gauge_shown,
)

# ---------------------------
# screen projection
# ---------------------------


def test_project_to_screen_centre_ahead():
    """A point straight ahead projects to the screen centre, not behind."""
    x, z, behind = project_to_screen(PerspectiveLens(), Point3(0, 100, 0))

    assert (x, z) == pytest.approx((0.0, 0.0))
    assert behind is False


def test_project_to_screen_flags_points_behind():
    """A point behind the camera is flagged, its projection mirrored."""
    x, _, behind = project_to_screen(PerspectiveLens(), Point3(10, -100, 0))

    assert behind is True
    assert x < 0.0  # mirrored through the centre: true bearing is to the right


def test_project_to_screen_ignores_the_lens_depth_range():
    """The markers project through the app's lens, whatever its depth range
    (the depth camera draws with a lens of its own): a marker 50 km away lands
    where it would on any range."""
    near_only, whole = PerspectiveLens(), PerspectiveLens()
    near_only.set_near_far(1.0, 2000.0)
    whole.set_near_far(1.0, 600000.0)
    far_point = Point3(8000.0, 50000.0, -3000.0)

    assert project_to_screen(near_only, Point3(far_point)) == pytest.approx(
        project_to_screen(whole, Point3(far_point))
    )


def test_project_to_screen_clamps_a_null_depth():
    """A point in the camera's XZ plane gets a non-zero depth: finite result."""
    cam_space_pos = Point3(1, 0, 0)

    x, z, behind = project_to_screen(PerspectiveLens(), cam_space_pos)

    assert cam_space_pos.y == pytest.approx(MIN_PROJECTION_DEPTH)
    assert np.isfinite(x) and np.isfinite(z)
    assert behind is False


@pytest.mark.parametrize(
    "x, z, behind, expected",
    [
        (0.0, 0.0, False, True),
        (1.0, -1.0, False, True),  # on the border
        (1.2, 0.0, False, False),
        (0.0, -1.2, False, False),
        (0.0, 0.0, True, False),  # behind the camera
    ],
)
def test_is_on_screen(x, z, behind, expected):
    """On screen means ahead of the camera and inside [-1, 1] on both axes."""
    assert is_on_screen(x, z, behind) is expected


@pytest.mark.parametrize(
    "x, z, behind, expected",
    [
        # Inside the edge rectangle: the projection itself
        (0.3, -0.2, False, (0.3, -0.2)),
        # Off to the right: pinned to the right border, same direction
        (
            2.0 * EDGE_HORIZONTAL,
            0.5 * EDGE_VERTICAL,
            False,
            (EDGE_HORIZONTAL, 0.25 * EDGE_VERTICAL),
        ),
        # Off the top: pinned to the top border
        (0.0, 3.0, False, (0.0, EDGE_VERTICAL)),
        # Behind, mirrored projection to the left: really to the right
        (-0.5, 0.0, True, (EDGE_HORIZONTAL, 0.0)),
        # Dead centre behind: parked on the right border
        (0.0, 0.0, True, (EDGE_HORIZONTAL, 0.0)),
    ],
)
def test_pin_to_screen_edge(x, z, behind, expected):
    """
    A point inside the edge rectangle stays where it projects; otherwise it is
    pinned to the rectangle's border, along its true direction.
    """
    assert pin_to_screen_edge(x, z, behind) == pytest.approx(expected)


# ---------------------------
# AimHUD: target box, crosshair, lead indicator
# ---------------------------


def make_aim_hud() -> AimHUD:
    """
    An AimHUD bypassing __init__, its cards and labels mocked. The camera sits at the
    world origin looking down +Y (camera space = world space), through a real
    lens. The player has a live target ahead, its predicted position straight
    ahead.
    """
    aim_hud = object.__new__(AimHUD)
    aim_hud.game = MagicMock()
    aim_hud.game.render_origin = RenderOrigin(NodePath("root"))
    aim_hud.show_lead_indicator = True
    app = aim_hud.game.app
    app.camLens = PerspectiveLens()
    app.cam.getRelativeVector.side_effect = lambda _, vector: Vec3(vector)
    app.cam.getRelativePoint.side_effect = lambda _, point: Point3(point)
    pawn = aim_hud.game.player.pawn
    pawn.forward = np.array([0.0, 1.0, 0.0])
    pawn.auto_aim.is_target_acquired = False
    pawn.is_bomb_assist_cue = False
    pawn.target.is_dead = False
    pawn.auto_aim.predict_target_position.return_value = np.array([0.0, 100.0, 0.0])
    for node in (
        "target_anchor",
        "target_aspect",
        "square",
        "scan_bar",
        "name_label",
        "distance_label",
        "crosshair",
        "bomb_assist_cue",
        "lead_indicator",
        "missile_warning_line",
        "missile_marker",
    ):
        setattr(aim_hud, node, MagicMock())
    aim_hud.missile_blink_phase = 0.0
    pawn.incoming_missiles = {}
    return aim_hud


@pytest.mark.parametrize("cue, shown", [(True, True), (False, False)])
def test_bomb_assist_cue_is_a_v_under_the_crosshair_while_a_bomb_would_be_aided(
    cue, shown
):
    aim_hud = make_aim_hud()
    aim_hud.game.player.pawn.is_bomb_assist_cue = cue

    aim_hud.update_crosshair()

    if shown:
        x, _, z = aim_hud.bomb_assist_cue.setPos.call_args.args
        assert x == pytest.approx(0.0)
        assert z == pytest.approx(-BOMB_ASSIST_CUE_OFFSET_Z)
        aim_hud.bomb_assist_cue.show.assert_called_once()
    else:
        aim_hud.bomb_assist_cue.hide.assert_called_once()
        aim_hud.bomb_assist_cue.show.assert_not_called()


def test_bomb_assist_cue_is_hidden_when_the_crosshair_is_off_screen():
    aim_hud = make_aim_hud()
    aim_hud.game.player.pawn.is_bomb_assist_cue = True
    aim_hud.game.player.pawn.forward = np.array([0.0, -1.0, 0.0])

    aim_hud.update_crosshair()

    aim_hud.bomb_assist_cue.hide.assert_called_once()
    aim_hud.bomb_assist_cue.show.assert_not_called()


@pytest.mark.parametrize("auto_aim_locked", [True, False])
@pytest.mark.parametrize(
    "missile_locked, color",
    [(True, TARGET_BOX_MISSILE_LOCKED_COLOR), (False, TARGET_BOX_COLOR)],
)
def test_target_box_is_red_only_while_missile_locked(
    missile_locked, color, auto_aim_locked
):
    """
    The target box turns red while the armed missile is locked (and reloaded:
    see Fighter.is_missile_lock_cue), white otherwise, whatever the laser
    auto-aim lock.
    """
    aim_hud = make_aim_hud()
    aim_hud.game.player.pawn.is_missile_lock_cue = missile_locked
    aim_hud.game.player.pawn.auto_aim.is_target_acquired = auto_aim_locked

    aim_hud.update_lock_tint()

    aim_hud.square.setColorScale.assert_called_once_with(*color)


@pytest.mark.parametrize("dead", [False, True])
def test_target_box_is_hidden_and_target_dropped_without_a_live_target(dead):
    """
    Without a target, or with a target that has just died, the target box is
    hidden and the player's target is dropped.
    """
    aim_hud = make_aim_hud()
    pawn = aim_hud.game.player.pawn
    if dead:
        pawn.target.is_dead = True
    else:
        pawn.target = None

    aim_hud.update_target_box()

    aim_hud.target_anchor.hide.assert_called_once()
    aim_hud.target_anchor.show.assert_not_called()
    assert (pawn.target, pawn.target_id, pawn.target_idx) == (None, None, None)


@pytest.mark.parametrize("disabled", [False, True])
def test_target_box_flags_a_disabled_target(disabled):
    """
    A target knocked out by ion hits is labelled as disabled.
    """
    aim_hud = make_aim_hud()
    target = aim_hud.game.player.pawn.target
    target.position = np.array([0.0, 250.0, 0.0])
    target.scan = None
    target.parent = None
    target.name = "turret_3"
    target.is_disabled = disabled
    aim_hud.game.app.camera.getPos.return_value = Point3(0, 0, 0)

    aim_hud.update_target_box()

    expected = f"turret_3 - {DISABLED_TEXT}" if disabled else "turret_3"
    aim_hud.name_label.__setitem__.assert_called_once_with("text", expected)


def test_target_box_sits_on_a_target_ahead():
    """A target ahead is boxed where it projects, labelled with its distance."""
    aim_hud = make_aim_hud()
    pawn = aim_hud.game.player.pawn
    pawn.target.position = np.array([0.0, 250.0, 0.0])
    pawn.target.scan = None
    aim_hud.game.app.camera.getPos.return_value = Point3(0, 0, 0)

    aim_hud.update_target_box()

    aim_hud.target_anchor.show.assert_called_once()
    x, _, z = aim_hud.target_anchor.setPos.call_args.args
    assert (x, z) == pytest.approx((0.0, 0.0))
    aim_hud.distance_label.__setitem__.assert_called_once_with("text", "250 m")


@pytest.mark.parametrize(
    "locked, color", [(True, CROSSHAIR_LOCKED_COLOR), (False, CROSSHAIR_COLOR)]
)
def test_crosshair_sits_on_the_nose_red_while_auto_aim_locked(locked, color):
    """
    The crosshair sits where the nose points (the centre, when looking ahead),
    red while auto-aim is locked, white otherwise.
    """
    aim_hud = make_aim_hud()
    aim_hud.game.player.pawn.auto_aim.is_target_acquired = locked

    aim_hud.update_crosshair()

    x, _, z = aim_hud.crosshair.setPos.call_args.args
    assert (x, z) == pytest.approx((0.0, 0.0))
    aim_hud.crosshair.setColorScale.assert_called_once_with(*color)
    aim_hud.crosshair.show.assert_called_once()


def test_crosshair_follows_the_nose_off_centre():
    """
    With the nose away from the camera axis (head turned or jolted), the
    crosshair leaves the centre, toward the nose.
    """
    aim_hud = make_aim_hud()
    aim_hud.game.player.pawn.forward = np.array([0.1, 1.0, 0.0])

    aim_hud.update_crosshair()

    x, _, z = aim_hud.crosshair.setPos.call_args.args
    assert x > 0.0
    assert z == pytest.approx(0.0)


@pytest.mark.parametrize(
    "forward", [np.array([0.0, -1.0, 0.0]), np.array([1.0, 0.1, 0.0])]
)
def test_crosshair_is_hidden_when_the_nose_is_off_screen(forward):
    """Looking far away from the nose (behind or aside) hides the crosshair."""
    aim_hud = make_aim_hud()
    aim_hud.game.player.pawn.forward = forward

    aim_hud.update_crosshair()

    aim_hud.crosshair.hide.assert_called_once()
    aim_hud.crosshair.show.assert_not_called()


def test_lead_indicator_shows_the_projected_prediction():
    """
    With a live target whose prediction is ahead and on screen, the lead
    indicator is shown at its projection.
    """
    aim_hud = make_aim_hud()
    aim_hud.game.player.pawn.auto_aim.predict_target_position.return_value = np.array(
        [5.0, 100.0, -3.0]
    )

    aim_hud.update_lead_indicator()

    x, _, z = aim_hud.lead_indicator.setPos.call_args.args
    assert x > 0.0 and z < 0.0
    aim_hud.lead_indicator.show.assert_called_once()


def test_disabled_lead_indicator_is_never_shown():
    """
    With the lead indicator disabled in the gameplay settings, it is never
    shown, even with a live target on screen.
    """
    aim_hud = make_aim_hud()
    aim_hud.show_lead_indicator = False

    aim_hud.update_lead_indicator()

    aim_hud.lead_indicator.show.assert_not_called()
    aim_hud.game.player.pawn.auto_aim.predict_target_position.assert_not_called()


@pytest.mark.parametrize("enabled", [True, False])
def test_aim_hud_reads_the_lead_indicator_setting(enabled):
    """The AimHUD reads whether to show the lead indicator once, when built."""
    game = MagicMock()
    game.render_origin = RenderOrigin(NodePath("root"))
    game.app.gameplay_settings.config = {"player": {"lead_indicator": enabled}}

    with (
        # A distinct card each, to tell which one is hidden
        patch(
            "space_flight.ui.hud.make_hud_card",
            side_effect=lambda *_, **__: MagicMock(),
        ),
        patch("space_flight.ui.hud.DirectLabel"),
    ):
        aim_hud = AimHUD(game=game)

    assert aim_hud.show_lead_indicator is enabled
    aim_hud.lead_indicator.hide.assert_called_once()  # Hidden at startup


def _no_target(pawn):
    pawn.target = None


def _no_prediction(pawn):
    pawn.auto_aim.predict_target_position.return_value = None


def _prediction_behind(pawn):
    pawn.auto_aim.predict_target_position.return_value = np.array([0.0, -100.0, 0])


def _prediction_off_screen(pawn):
    pawn.auto_aim.predict_target_position.return_value = np.array([500.0, 100.0, 0])


@pytest.mark.parametrize(
    "setup",
    [
        _no_target,
        _no_prediction,
        _prediction_behind,
        _prediction_off_screen,
    ],
)
def test_lead_indicator_is_hidden(setup):
    """
    The lead indicator is hidden without a target, without a prediction, or
    when the prediction is behind the camera or off screen.
    """
    aim_hud = make_aim_hud()
    setup(aim_hud.game.player.pawn)

    aim_hud.update_lead_indicator()

    aim_hud.lead_indicator.hide.assert_called_once()
    aim_hud.lead_indicator.show.assert_not_called()


def test_lead_indicator_is_hidden_on_a_dead_target():
    """
    A target that has just died is dropped by the target box, updated first,
    so the lead indicator is hidden.
    """
    aim_hud = make_aim_hud()
    aim_hud.game.player.pawn.target.is_dead = True

    aim_hud.aim_hud_update_task()

    aim_hud.lead_indicator.hide.assert_called_once()
    aim_hud.lead_indicator.show.assert_not_called()


def test_aim_hud_clean_unregisters_its_update_task():
    """clean() removes the update task, the labels, the cards and the missile
    warning line, and drops the game."""
    aim_hud = make_aim_hud()
    aim_hud.id = "aim"
    game = aim_hud.game
    game.method_lists = {"aim": [aim_hud.aim_hud_update_task]}
    aim_hud.root = MagicMock()
    missile_warning_line = aim_hud.missile_warning_line

    aim_hud.clean()

    assert "aim" not in game.method_lists
    aim_hud.root.removeNode.assert_called_once()
    aim_hud.name_label.destroy.assert_called_once()
    aim_hud.distance_label.destroy.assert_called_once()
    missile_warning_line.removeNode.assert_called_once()
    assert aim_hud.game is None


def test_aim_hud_builds_hidden_and_cleans_up(spaceflight_app):
    """
    The real AimHUD starts with every cue hidden, the missile marker a ring
    1.5 times the lead indicator's size, and clean() removes its nodes.
    """
    game = MagicMock()
    game.render_origin = RenderOrigin(NodePath("root"))
    game.app.loader = spaceflight_app.loader
    aim_hud = AimHUD(game=game)
    missile_warning_line = aim_hud.missile_warning_line
    root = aim_hud.root

    for node in (missile_warning_line, aim_hud.missile_marker, aim_hud.lead_indicator):
        assert node.isHidden()
    lead_low, lead_high = aim_hud.lead_indicator.getTightBounds()
    marker_low, marker_high = aim_hud.missile_marker.getTightBounds()
    np.testing.assert_allclose(
        np.array(marker_high - marker_low), 1.5 * np.array(lead_high - lead_low)
    )
    assert aim_hud.missile_marker.getTexture() == aim_hud.lead_indicator.getTexture()

    aim_hud.clean()

    assert missile_warning_line.isEmpty()
    assert root.isEmpty()


# ---------------------------
# AimHUD: missile warning
# ---------------------------


@pytest.mark.parametrize(
    "count, distance_m, text",
    [(1, 420.4, "MISSILE 420 m"), (3, 99.6, "3 MISSILES 100 m")],
)
def test_missile_warning_text(count, distance_m, text):
    """The nearest missile's distance, and how many when several."""
    assert missile_warning_text(count, distance_m) == text


def test_missile_warning_blinks_faster_as_the_missile_closes_in():
    """
    The blink period shrinks with the time to impact, within its bounds.
    """
    periods = [missile_warning_blink_period_s(t) for t in (np.inf, 2.0, 1.0, 0.0)]

    assert periods[0] == MISSILE_WARNING_MAX_BLINK_PERIOD_S
    assert periods[1] > periods[2]
    assert periods[-1] == MISSILE_WARNING_MIN_BLINK_PERIOD_S


def make_aim_hud_under_fire(*distances_m: float) -> AimHUD:
    """
    An AimHUD as in make_aim_hud, with missiles straight ahead at these
    distances, closing in at 400 m/s, homing on the player, at 60 fps.
    """
    aim_hud = make_aim_hud()
    aim_hud.game.game_time.get_time_step.return_value = 1 / 60
    aim_hud.game.player.pawn.incoming_missiles = {
        index: IncomingMissile(
            controller=MagicMock(),
            position=np.array([0.0, distance_m, 0.0]),
            distance_m=distance_m,
            closing_speed_mps=400.0,
        )
        for index, distance_m in enumerate(distances_m)
    }
    return aim_hud


def test_missile_warning_is_hidden_without_incoming_missiles():
    """Nothing homes on the player: no line, no marker."""
    aim_hud = make_aim_hud_under_fire()

    aim_hud.update_missile_warning()

    aim_hud.missile_warning_line.hide.assert_called_once()
    aim_hud.missile_marker.hide.assert_called_once()
    aim_hud.missile_warning_line.show.assert_not_called()
    aim_hud.missile_marker.show.assert_not_called()


def test_missile_warning_shows_the_nearest_missile():
    """
    The line gives the count and the nearest distance; the marker sits on the
    nearest missile.
    """
    aim_hud = make_aim_hud_under_fire(900.0, 300.0)

    aim_hud.update_missile_warning()

    aim_hud.missile_warning_line.node().setText.assert_called_once_with(
        "2 MISSILES 300 m"
    )
    aim_hud.missile_warning_line.show.assert_called_once()
    x, _, z = aim_hud.missile_marker.setPos.call_args.args
    assert (x, z) == pytest.approx((0.0, 0.0))
    aim_hud.missile_marker.show.assert_called_once()


def test_missile_marker_is_pinned_to_the_edge_when_behind():
    """A missile coming from behind is marked on the screen border."""
    aim_hud = make_aim_hud_under_fire(300.0)
    (incoming,) = aim_hud.game.player.pawn.incoming_missiles.values()
    incoming.position = np.array([10.0, -300.0, 0.0])

    aim_hud.update_missile_warning()

    x, _, z = aim_hud.missile_marker.setPos.call_args.args
    assert (x, z) == pytest.approx((EDGE_HORIZONTAL, 0.0))


def test_missile_warning_line_blinks():
    """
    The line shows for the first half of each blink period, then hides: with a
    missile 300 m away closing at 400 m/s, the period is 0.15 s (9 frames at
    60 fps).
    """
    aim_hud = make_aim_hud_under_fire(300.0)
    shown = []
    for _ in range(10):
        aim_hud.missile_warning_line.reset_mock()
        aim_hud.update_missile_warning()
        shown.append(aim_hud.missile_warning_line.show.called)

    assert shown == [True] * 4 + [False] * 4 + [True] * 2


# ---------------------------
# ordnance
# ---------------------------


class FakeClock:
    def __init__(self):
        self.time_s = 0.0

    def get_current_time(self) -> float:
        return self.time_s


class FakePawn:
    """A fighter's ordnance, as the ordnance HUD reads it."""

    def __init__(self, launchers, flare_launcher=None):
        self.launchers = list(launchers)
        self.selected_secondary = self.launchers[0] if self.launchers else None
        self.flare_launcher = flare_launcher

    def secondary_cycle(self):
        return list(self.launchers)

    def cycle_secondary(self, step: int = 1):
        cycle = self.secondary_cycle()
        index = cycle.index(self.selected_secondary)
        self.selected_secondary = cycle[(index + step) % len(cycle)]


def launcher(name: str, stock: int = 4) -> SimpleNamespace:
    return SimpleNamespace(display_name=name, stock=stock)


def make_ordnance_hud(pawn: FakePawn) -> OrdnanceHUD:
    game = SimpleNamespace(game_time=FakeClock(), player=SimpleNamespace(pawn=pawn))
    return OrdnanceHUD(game=game, parent_node=NodePath("corner"))


def drum_texts(ordnance_hud: OrdnanceHUD) -> dict:
    """The visible drum lines' text, by slot offset from the selection."""
    return {
        offset: line.node().getText()
        for offset, line in ordnance_hud.drum.slots.items()
    }


def test_drum_shows_the_secondary_weapons_with_their_stock():
    """
    The secondary weapons are on the drum, the selected one in the middle,
    each with the number left.
    """
    pawn = FakePawn([launcher("A", 1), launcher("B", 2), launcher("C", 3)])
    ordnance_hud = make_ordnance_hud(pawn)

    ordnance_hud.update()

    assert drum_texts(ordnance_hud) == {-1: "C 3", 0: "A 1", 1: "B 2"}


def test_spent_secondary_weapons_keep_their_line():
    """
    A spent secondary weapon stays on the drum, at x0.
    """
    pawn = FakePawn([launcher("A", 0), launcher("B", 2)])
    ordnance_hud = make_ordnance_hud(pawn)

    ordnance_hud.update()

    assert drum_texts(ordnance_hud)[0] == "A 0"


def test_drum_rolls_when_the_selection_changes():
    """
    Cycling the secondary weapon rolls the drum.
    """
    pawn = FakePawn([launcher("A"), launcher("B"), launcher("C")])
    ordnance_hud = make_ordnance_hud(pawn)
    ordnance_hud.update()

    pawn.cycle_secondary()
    ordnance_hud.update()

    assert ordnance_hud.drum.roll_rad() > 0.0


@pytest.mark.parametrize(
    "flare_launcher, text", [(launcher("FLARE", 7), "FLARE 7"), (None, "FLARE 0")]
)
def test_flare_line_always_shows_the_flares_left(flare_launcher, text):
    """
    The flares line is always shown, in the secondary weapons' format, even
    for a ship without flares.
    """
    ordnance_hud = make_ordnance_hud(FakePawn([], flare_launcher=flare_launcher))

    ordnance_hud.update()

    assert ordnance_hud.flare_line.node().getText() == text
    assert not ordnance_hud.flare_line.isHidden()


# ---------------------------
# Energy HUD
# ---------------------------


def make_energy_hud(has_shields: bool = True) -> tuple[EnergyHUD, SimpleNamespace]:
    """An energy HUD on a fake player pawn, with that pawn."""
    pawn = SimpleNamespace(
        health=600.0,
        max_health=1200.0,
        shield=200.0,
        max_shield=800.0 if has_shields else 0.0,
        speed=np.array([0.0, 120.4, 0.0]),
        energy=make_energy_system(has_shields=has_shields),
    )
    game = SimpleNamespace(
        player=SimpleNamespace(
            pawn=pawn, warp_drive=SimpleNamespace(refused_at_s=None)
        ),
        game_time=SimpleNamespace(get_current_time=lambda: 10.0),
    )
    return EnergyHUD(game=game, parent_node=NodePath("corner")), pawn


def test_energy_hud_is_hidden_until_its_first_update():
    """
    Like the rest of the HUD, the gauges show nothing before the game runs
    (e.g. during the hyperspace loading state).
    """
    energy_hud, _ = make_energy_hud()
    assert energy_hud.root.isHidden()

    energy_hud.update()

    assert not energy_hud.root.isHidden()


def test_energy_hud_shows_hp_speed_and_shield():
    """
    The half-ring gauges show the health left, the laser charge, the speed and
    the shield strength, filled to their share of the maximum.
    """
    energy_hud, pawn = make_energy_hud()
    pawn.energy.engines = 0.5
    pawn.energy.lasers = 0.25

    energy_hud.update()

    assert energy_hud.hp_gauge.text.node().getText() == "600"
    assert energy_hud.hp_gauge.fill_steps == energy_hud.hp_gauge.n_segments // 2
    assert energy_hud.engine_gauge.text.node().getText() == "120 m/s"
    assert energy_hud.engine_gauge.fill_steps == energy_hud.engine_gauge.n_segments // 2
    assert energy_hud.shield_gauge.text.node().getText() == "200"
    assert energy_hud.shield_gauge.fill_steps == energy_hud.shield_gauge.n_segments // 4
    assert energy_hud.laser_gauge.text.node().getText() == "25%"
    assert energy_hud.laser_gauge.fill_steps == energy_hud.laser_gauge.n_segments // 4


def test_energy_hud_shows_dead_engines_offline():
    """
    While the engines are dead, the engine gauge says so instead of the speed.
    """
    energy_hud, pawn = make_energy_hud()
    pawn.energy.drain(ENGINES, 1e6)

    energy_hud.update()

    assert energy_hud.engine_gauge.text.node().getText() == ENGINES_OFFLINE_TEXT


def test_energy_hud_hides_the_shield_gauge_without_shields():
    """
    An unshielded ship (a TIE) has no shield gauge, and updating does not trip
    over its zero max shield.
    """
    energy_hud, _ = make_energy_hud(has_shields=False)

    energy_hud.update()

    assert energy_hud.shield_gauge.root.isHidden()
    assert not energy_hud.engine_gauge.root.isHidden()


def test_energy_hud_gauge_order():
    """
    Left to right: HP, shields, engines, lasers, evenly spaced.
    """
    energy_hud, _ = make_energy_hud()
    xs = [
        gauge.root.getX()
        for gauge in (
            energy_hud.hp_gauge,
            energy_hud.shield_gauge,
            energy_hud.engine_gauge,
            energy_hud.laser_gauge,
        )
    ]
    assert xs == sorted(xs)
    assert np.diff(xs) == pytest.approx([xs[1] - xs[0]] * 3)


def test_energy_hud_closes_the_shield_gauge_gap_without_shields():
    """
    Without shields, the engine and laser gauges follow the HP gauge directly.
    """
    shielded_hud, _ = make_energy_hud()
    unshielded_hud, _ = make_energy_hud(has_shields=False)
    assert unshielded_hud.engine_gauge.root.getX() == pytest.approx(
        shielded_hud.shield_gauge.root.getX()
    )
    assert unshielded_hud.laser_gauge.root.getX() == pytest.approx(
        shielded_hud.engine_gauge.root.getX()
    )


def test_energy_hud_clamps_negative_health():
    """
    A dead ship's negative health reads as 0.
    """
    energy_hud, pawn = make_energy_hud()
    pawn.health = -35.0

    energy_hud.update()

    assert energy_hud.hp_gauge.text.node().getText() == "0"
    assert energy_hud.hp_gauge.fill_steps == 0


@pytest.mark.parametrize("favoured", [ENGINES, LASERS, SHIELDS])
def test_favoured_system_gauge_is_brighter_and_highlighted(favoured):
    """
    The gauge of the system power is redirected to is brighter and bigger than
    the others, and its outline highlighted.
    """
    energy_hud, pawn = make_energy_hud()
    pawn.energy.set_mode(favoured)

    energy_hud.update()

    gauges = {
        ENGINES: energy_hud.engine_gauge,
        LASERS: energy_hud.laser_gauge,
        SHIELDS: energy_hud.shield_gauge,
    }
    for system, gauge in gauges.items():
        expected = FAVOURED_GAUGE_BRIGHTNESS if system == favoured else GAUGE_BRIGHTNESS
        assert gauge.brightness == expected
        assert gauge.highlighted == (system == favoured)
        expected_scale = FAVOURED_GAUGE_SCALE if system == favoured else 1.0
        assert gauge.root.getScale()[0] == pytest.approx(expected_scale)
    assert not energy_hud.hp_gauge.highlighted


def test_balanced_power_brightens_no_gauge():
    """
    With balanced power, every gauge has the normal brightness.
    """
    energy = make_energy_system(has_shields=True)
    for system in (ENGINES, LASERS, SHIELDS):
        assert gauge_brightness(energy, system) == GAUGE_BRIGHTNESS


# ---------------------------
# Objectives HUD
# ---------------------------


def make_objectives_hud() -> tuple[ObjectivesHUD, Mission, FakeClock]:
    """An objectives HUD on a real mission, its clock driven by the test."""
    clock = FakeClock()
    game = SimpleNamespace(game_time=clock)
    mission = Mission(game)
    game.mission = mission
    return ObjectivesHUD(game=game, parent_node=NodePath("corner")), mission, clock


def visible_lines(objectives_hud: ObjectivesHUD) -> list:
    return [line for line in objectives_hud.lines if not line.root.isHidden()]


def test_objectives_hud_is_hidden_without_objectives():
    objectives_hud, _, _ = make_objectives_hud()

    objectives_hud.update()

    assert objectives_hud.root.isHidden()


def test_objectives_hud_lists_the_objectives_in_order():
    objectives_hud, mission, _ = make_objectives_hud()
    mission.objective("Reach the nav point")
    mission.objective("Destroy the TIEs", progress=lambda: 2, goal=4)

    objectives_hud.update()

    assert not objectives_hud.root.isHidden()
    assert [line.text.node().getText() for line in visible_lines(objectives_hud)] == [
        "Reach the nav point",
        "Destroy the TIEs (2/4)",
    ]


@pytest.mark.parametrize(
    "settle, state, tick, cross",
    [
        (None, "active", False, False),
        ("complete", "complete", True, False),
        ("fail", "failed", False, True),
    ],
)
def test_objective_checkbox_shows_its_state(settle, state, tick, cross):
    objectives_hud, mission, _ = make_objectives_hud()
    objective = mission.objective("Scan the convoy")
    if settle is not None:
        getattr(objective, settle)()

    objectives_hud.update()

    line = objectives_hud.lines[0]
    assert line.tick.isHidden() is not tick
    assert line.cross.isHidden() is not cross
    assert tuple(line.root.getColorScale()) == pytest.approx(
        OBJECTIVE_COLORS[state], abs=1e-3
    )


def test_a_removed_objective_hides_its_line():
    objectives_hud, mission, _ = make_objectives_hud()
    first = mission.objective("First")
    mission.objective("Second")
    objectives_hud.update()

    first.remove()
    objectives_hud.update()

    assert [line.text.node().getText() for line in visible_lines(objectives_hud)] == [
        "Second"
    ]


def test_a_changed_objective_blinks_then_holds_steady():
    objectives_hud, mission, clock = make_objectives_hud()
    objective = mission.objective("Scan the convoy")
    clock.time_s = 10.0
    objective.complete()
    line = objectives_hud.lines

    clock.time_s = 10.0 + 1.5 * OBJECTIVE_FLASH_PERIOD_S
    objectives_hud.update()
    assert line[0].root.getColorScale()[3] == pytest.approx(
        OBJECTIVE_FLASH_DIM_ALPHA, abs=1e-3
    )

    clock.time_s = 10.0 + OBJECTIVE_FLASH_S
    objectives_hud.update()
    assert line[0].root.getColorScale()[3] == pytest.approx(1.0)


def test_objectives_hud_cleans_up():
    objectives_hud, mission, _ = make_objectives_hud()
    mission.objective("Reach the nav point")
    objectives_hud.update()
    corner = objectives_hud.root.getParent()

    objectives_hud.clean()

    assert corner.getNumChildren() == 0
    assert objectives_hud.game is None


# ---------------------------
# Scenario text: chatter, hints and events taking turns
# ---------------------------


def make_scenario_text() -> tuple[ScenarioText, FakeClock]:
    clock = FakeClock()
    return ScenarioText(clock=clock.get_current_time), clock


def shown(scenario_text: ScenarioText) -> dict:
    """The texts on screen, by kind."""
    return {
        kind: scenario_text.text(kind)
        for kind in (CHATTER, HINT, EVENT)
        if scenario_text.text(kind)
    }


# Each kind's up time, as the HUD posts them
DISPLAY_S = {
    CHATTER: CHATTER_DISPLAY_S,
    HINT: HINT_DISPLAY_S,
    EVENT: EVENT_DISPLAY_S,
}


def post(scenario_text: ScenarioText, kind: str, text: str):
    """Post text for its kind's up time."""
    scenario_text.post(kind, text, DISPLAY_S[kind])


def show_at(scenario_text: ScenarioText, clock: FakeClock, time_s: float) -> dict:
    """What is on screen at time_s."""
    clock.time_s = time_s
    scenario_text.update()
    return shown(scenario_text)


@pytest.mark.parametrize("kind", [CHATTER, HINT, EVENT])
def test_a_message_shows_for_its_time(kind):
    scenario_text, clock = make_scenario_text()
    post(scenario_text, kind, "Press [1].")
    assert shown(scenario_text) == {kind: "Press [1]."}

    assert show_at(scenario_text, clock, DISPLAY_S[kind] - 0.1) == {kind: "Press [1]."}
    assert show_at(scenario_text, clock, DISPLAY_S[kind]) == {}


@pytest.mark.parametrize(
    "first, second", [(CHATTER, CHATTER), (HINT, EVENT), (EVENT, HINT)]
)
def test_a_message_replaces_one_of_its_side_at_once(first, second):
    scenario_text, clock = make_scenario_text()
    post(scenario_text, first, "one")
    replaced_at_s = 1.0
    clock.time_s = replaced_at_s
    post(scenario_text, second, "two")
    assert shown(scenario_text) == {second: "two"}

    # The replacement gets its full time, from when it was posted
    ends_s = replaced_at_s + DISPLAY_S[second]
    assert show_at(scenario_text, clock, ends_s - 0.1) == {second: "two"}
    assert show_at(scenario_text, clock, ends_s) == {}


@pytest.mark.parametrize(
    "first, second",
    [(CHATTER, HINT), (CHATTER, EVENT), (HINT, CHATTER), (EVENT, CHATTER)],
)
def test_chatter_and_hints_or_events_take_turns(first, second):
    scenario_text, clock = make_scenario_text()
    post(scenario_text, first, "one")
    clock.time_s = 1.0
    post(scenario_text, second, "two")
    assert shown(scenario_text) == {first: "one"}

    # The second waits for the first to time out, then gets its full time
    first_ends_s = DISPLAY_S[first]
    second_ends_s = first_ends_s + DISPLAY_S[second]
    assert show_at(scenario_text, clock, first_ends_s - 0.1) == {first: "one"}
    assert show_at(scenario_text, clock, first_ends_s) == {second: "two"}
    assert show_at(scenario_text, clock, second_ends_s - 0.1) == {second: "two"}
    assert show_at(scenario_text, clock, second_ends_s) == {}


def test_waiting_messages_keep_their_order():
    """A line of chatter posted behind a waiting hint doesn't jump ahead of it,
    even though chatter is on screen."""
    scenario_text, clock = make_scenario_text()
    post(scenario_text, CHATTER, "one")
    post(scenario_text, HINT, "two")
    post(scenario_text, CHATTER, "three")

    hint_s = CHATTER_DISPLAY_S
    second_chatter_s = hint_s + HINT_DISPLAY_S
    over_s = second_chatter_s + CHATTER_DISPLAY_S
    assert show_at(scenario_text, clock, hint_s - 0.1) == {CHATTER: "one"}
    assert show_at(scenario_text, clock, hint_s) == {HINT: "two"}
    assert show_at(scenario_text, clock, second_chatter_s) == {CHATTER: "three"}
    assert show_at(scenario_text, clock, over_s) == {}


def test_a_repeated_waiting_message_queues_once():
    scenario_text, _ = make_scenario_text()
    post(scenario_text, CHATTER, "radio")
    for _ in range(100):  # a rule firing every frame
        post(scenario_text, EVENT, "Danger close!")

    assert list(scenario_text.pending) == [(EVENT, "Danger close!", EVENT_DISPLAY_S)]


def test_hud_shows_hints_smaller_and_never_with_chatter(spaceflight_app):
    clock = FakeClock()
    game = SimpleNamespace(
        app=spaceflight_app,
        game_time=clock,
        method_lists={},
        mission=Mission(SimpleNamespace(game_time=clock)),
        player=SimpleNamespace(
            pawn=SimpleNamespace(energy=make_energy_system(has_shields=True))
        ),
        comms_prompt=CommsPrompt(),
    )
    hud = HUD(game=game)
    try:
        hud.set_chatter_text("Blue Leader: Form up.")
        hud.set_hint_text("Press [1] to divert power to your engines.")
        assert hud.chatter.getText() == "Blue Leader: Form up."
        assert hud.hints.getText() == ""

        clock.time_s = CHATTER_DISPLAY_S
        hud.update_scenario_text()
        assert hud.chatter.getText() == ""
        assert hud.hints.getText() == "Press [1] to divert power to your engines."
        assert (
            hud.hints_textNodePath.getScale()[0] < hud.events_textNodePath.getScale()[0]
        )

        clock.time_s += HINT_DISPLAY_S
        hud.update_scenario_text()
        assert hud.hints.getText() == ""
    finally:
        hud.clean()


def test_flare_line_text_is_only_set_when_it_changes():
    """setText rebuilds the text's geometry: the same text is not set again."""
    flares = launcher("FLARE", 7)
    ordnance_hud = make_ordnance_hud(FakePawn([], flare_launcher=flares))
    ordnance_hud.update()
    line = MagicMock()
    line.node.return_value.getText.return_value = "FLARE 7"
    ordnance_hud.flare_line = line

    ordnance_hud.update()
    line.node.return_value.setText.assert_not_called()

    flares.stock = 6
    ordnance_hud.update()
    line.node.return_value.setText.assert_called_once_with("FLARE 6")


@pytest.mark.parametrize("shown, set_again", [("FPS = 60", False), ("FPS = 59", True)])
def test_fps_counter_text_is_only_set_when_it_changes(shown, set_again):
    hud = object.__new__(HUD)
    hud.fps_counter_enabled = True
    hud.fps_counter = MagicMock()
    hud.fps_counter.getText.return_value = shown
    hud.game = MagicMock()
    hud.game.render_origin = RenderOrigin(NodePath("root"))
    hud.game.game_time.get_average_frame_rate.return_value = 60.0

    hud.update_debug_hud()

    assert hud.fps_counter.setText.called is set_again


# ---------------------------
# Warp: speeds and refusals on the engine gauge
# ---------------------------


@pytest.mark.parametrize(
    "speed_mps, text",
    [(120.4, "120 m/s"), (KMPS_FROM_MPS - 1.0, "9999 m/s"), (88_564.0, "89 km/s")],
)
def test_engine_gauge_speed_turns_to_km_per_s_at_warp(speed_mps, text):
    assert format_speed(speed_mps) == text


def test_no_refusal_no_blink():
    assert refused_warp_gauge_shown(None)


def test_a_refused_warp_blinks_the_gauge_thrice():
    period = WARP_REFUSED_BLINK_PERIOD_S
    off_halves = [
        t
        for t in np.arange(0.0, (WARP_REFUSED_BLINKS + 2) * period, period / 4)
        if not refused_warp_gauge_shown(t + period / 8)
    ]
    # Two samples in each off half, and only during the blinks
    assert len(off_halves) == 2 * WARP_REFUSED_BLINKS
    assert max(off_halves) < WARP_REFUSED_BLINKS * period


def test_energy_hud_blinks_the_engine_gauge_on_a_refused_warp():
    """Off at once (instant feedback), back on half a period later."""
    hud, _ = make_energy_hud()
    hud.game.player.warp_drive.refused_at_s = 10.0 - WARP_REFUSED_BLINK_PERIOD_S * 0.25

    hud.update()
    assert hud.engine_gauge.root.isHidden()

    hud.game.player.warp_drive.refused_at_s = 10.0 - WARP_REFUSED_BLINK_PERIOD_S * 0.75
    hud.update()
    assert not hud.engine_gauge.root.isHidden()


def test_hud_draws_the_comms_prompt_with_its_keys(spaceflight_app):
    """The answers show with their bound keys, then only the one picked."""
    from space_flight.ui.comms_choice import CommsPromptView

    prompt = CommsPrompt()
    parent = NodePath("hud")
    view = CommsPromptView(app=spaceflight_app, parent=parent, prompt=prompt)
    try:
        assert view.node.getText() == ""
        prompt.open("Spare them?", ["Let them go", "Open fire"])
        assert view.node.getText() == "[F1] Let them go\n[F2] Open fire"
        prompt.pick(1)
        assert view.node.getText() == "[F2] Open fire"
        prompt.close()
        assert view.node.getText() == ""
    finally:
        view.clean()
    assert prompt.on_change is None
