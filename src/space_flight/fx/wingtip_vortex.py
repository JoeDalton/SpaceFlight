"""
Wingtip vortices: a translucent white trail from each wingtip of a ship pulling
hard in the air.

A ship declares its tips in its configuration, body frame (X right, Y forward,
Z up), metres, like its cannons::

    wingtip_vortex_positions: [[-5, 0, 0], [5, 0, 0]]

A ship without the key has none. Each tip leaves a
:class:`~space_flight.fx.ribbon_trail.RibbonTrail` that is lit, not glowing: its
white takes the light at the ship (WorldBuilder's ``World.light_at``), so it is
dim at dusk and dark at night, and it is hidden by the clouds in front of it.

The opacity at emission is the turn intensity (the ship's angle of attack, from
:data:`AOA_MIN_DEG` to :data:`AOA_FULL_DEG`) times the air density (WorldBuilder's
``World.air_density_at``): none in space, none in a straight flight. What the
tips already left behind fades on its own.

The trails exist while there is something to show: a tip's trail is made when it
first emits, and let go once it has not emitted for a whole trail's duration.
When the ship is cleaned up (its model is gone) they are let go too, and fade
out where they are.

Every look number is a header constant.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from space_flight.fx.ribbon_trail import RibbonStyle, RibbonTrail
from space_flight.utils import smooth_step_up

if TYPE_CHECKING:
    from space_flight.game.flight_state import FlightState

# ---------------------------------------------------------------------------
# Tuning knobs
# ---------------------------------------------------------------------------

#: The key of a ship's configuration listing its wingtips (body frame, metres)
CONF_KEY = "wingtip_vortex_positions"
#: Angle of attack (absolute, degrees) below which a tip emits nothing...
AOA_MIN_DEG = 1.0
#: ... and from which it emits at full intensity
AOA_FULL_DEG = 3
#: The trail's opacity at emission, at full turn intensity in full air density
MAX_OPACITY = 0.6
#: RGB of the vortex before the light
COLOR = (1.0, 1.0, 1.0)
#: The ribbon's half-width at the head, metres
HALF_WIDTH_M = 0.35
#: How long a point of the trail lasts, seconds
TRAIL_DURATION_S = 2.5
#: How the width shrinks along the trail: width * (1 - age / duration) ** power
TRAIL_TAPER_POWER = 0.5
#: How the opacity drops along the trail: (1 - age / duration) ** power
TRAIL_FADE_POWER = 1.0
#: Cylinder shading: the softness across the ribbon (1 = a plain cylinder, more =
#: a thinner, sharper core, less = flatter)
TRAIL_CYLINDER_POWER = 1.0
#: Draw order in the "fixed" bin
TRAIL_BIN_ORDER = 20
#: How much of the world's direct (sun) light the vapour takes: the world's sun is
#: about 2.6 over the air, its colours are not clipped here
LIGHT_DIRECT_GAIN = 0.35
#: How much of the world's ambient (sky) light it takes
LIGHT_AMBIENT_GAIN = 0.6
#: Time between two reads of the light at the ship, seconds
LIGHT_INTERVAL_S = 0.25

TRAIL_STYLE = RibbonStyle(
    duration_s=TRAIL_DURATION_S,
    taper_power=TRAIL_TAPER_POWER,
    fade_power=TRAIL_FADE_POWER,
    cylinder_power=TRAIL_CYLINDER_POWER,
    core_white_mix=0.0,
    bin_order=TRAIL_BIN_ORDER,
    glowing=False,
)


def turn_intensity(angle_of_attack_deg: float) -> float:
    """
    :param angle_of_attack_deg: The ship's angle of attack, degrees
    :return: 0 (a gentle turn) to 1 (a hard one)
    """
    return smooth_step_up(
        x=abs(angle_of_attack_deg),
        x_step=(AOA_MIN_DEG + AOA_FULL_DEG) / 2,
        width=AOA_FULL_DEG - AOA_MIN_DEG,
    )


class _WingtipTarget:
    """
    A wingtip, as a trail's target: it has a world ``position`` and a
    ``forward``.
    """

    def __init__(self, ship, local_position: np.ndarray):
        """
        :param ship: The ship (``position``, ``right``, ``forward``, ``up``)
        :param local_position: The tip in the ship's body frame (right, forward, up)
        """
        self.ship = ship
        self.local_position = local_position

    @property
    def position(self) -> np.ndarray:
        x, y, z = self.local_position
        ship = self.ship
        return ship.position + x * ship.right + y * ship.forward + z * ship.up

    @property
    def forward(self) -> np.ndarray:
        return self.ship.forward


def load_wingtip_positions(conf: dict) -> list[np.ndarray]:
    """
    :param conf: A ship's configuration
    :return: Its wingtips (body frame, metres), none without the key
    :raises ValueError: if an entry is not a 3-vector
    """
    positions = []
    for entry in conf.get(CONF_KEY) or []:
        position = np.asarray(entry, dtype=float)
        if position.shape != (3,):
            raise ValueError(f"{CONF_KEY}: expected [x, y, z] entries, got {entry!r}")
        positions.append(position)
    return positions


class WingtipVortexFX:
    """
    The vortices of one ship. Register :meth:`update` as a per-frame task.
    """

    def __init__(self, game: FlightState, owner, positions: list[np.ndarray]):
        """
        :param game: The game/flight state
        :param owner: The ship (``position``, ``right``, ``forward``, ``up``,
            ``angle_of_attack_deg``)
        :param positions: The wingtips, body frame
        """
        self.game = game
        self.owner = owner
        self.targets = [_WingtipTarget(owner, p) for p in positions]
        self.trails: list[RibbonTrail | None] = [None] * len(self.targets)
        self.idle_since_s: float | None = None
        self.last_light_s = -np.inf

    def emission(self) -> float:
        """
        :return: The opacity factor at emission now: the turn intensity times the
            air density
        """
        intensity = turn_intensity(self.owner.angle_of_attack_deg)
        if intensity <= 0.0:
            return 0.0
        scene = getattr(self.game, "scene", None)
        if scene is None:
            return 0.0
        return intensity * scene.air_density(self.owner.position)

    def update(self) -> None:
        """
        Set the tips' emission, make or let go of their trails and keep their
        light.
        """
        if self.game is None or self.owner is None:
            return
        now = self.game.game_time.get_current_time()
        emission = self.emission()
        if emission > 0.0:
            self.idle_since_s = None
            if self.trails and self.trails[0] is None:
                self._make_trails()
        elif self.idle_since_s is None:
            self.idle_since_s = now
        elif now - self.idle_since_s >= TRAIL_DURATION_S:
            self._let_go()
        for trail in self.trails:
            if trail is not None:
                trail.emission = emission
        if any(trail is not None for trail in self.trails):
            self._update_light(now)

    def _make_trails(self) -> None:
        for i, target in enumerate(self.targets):
            trail = RibbonTrail(
                game=self.game,
                target=target,
                color=COLOR,
                half_width_m=HALF_WIDTH_M,
                opacity=MAX_OPACITY,
                style=TRAIL_STYLE,
            )
            trail.emission = 0.0
            self.trails[i] = trail
        # Read the light at once, not after a quarter of a second
        self.last_light_s = -np.inf

    def _let_go(self) -> None:
        """
        Stop following the tips: what they left fades out and removes itself.
        """
        for i, trail in enumerate(self.trails):
            if trail is not None:
                trail.detach()
                self.trails[i] = None

    def _update_light(self, now: float) -> None:
        if now - self.last_light_s < LIGHT_INTERVAL_S:
            return
        self.last_light_s = now
        direct, ambient = self.game.scene.light_at(self.owner.position)
        light = np.clip(
            LIGHT_DIRECT_GAIN * np.asarray(direct)
            + LIGHT_AMBIENT_GAIN * np.asarray(ambient),
            0.0,
            None,
        )
        for trail in self.trails:
            if trail is not None:
                trail.set_light(tuple(float(c) for c in light))

    def clean(self) -> None:
        """
        The ship is gone: the trails fade out where they are.
        """
        if self.game is None:
            return
        self._let_go()
        self.game = None
        self.owner = None
        self.targets = []
