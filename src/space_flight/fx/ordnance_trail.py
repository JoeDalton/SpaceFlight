"""
The engine trail of a missile or rocket: a long, translucent ribbon of the
ordnance's colour through its past positions, tapering and fading with age. The
ribbon itself is the generic :class:`~space_flight.fx.ribbon_trail.RibbonTrail`;
this module gives it the ordnance's look.

The trail outlives its ordnance: once the ordnance is gone (:meth:`detach`),
the ribbon keeps fading and removes itself when its last point has expired.

Every look number is a header constant.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from space_flight.fx.ribbon_trail import RibbonStyle, RibbonTrail

if TYPE_CHECKING:
    from space_flight.game.flight_state import FlightState

# ---------------------------------------------------------------------------
# Tuning knobs
# ---------------------------------------------------------------------------

#: The ordnance types that leave a trail
TRAIL_CATEGORIES = ("missile", "rocket")
#: How long a point of the trail lasts, seconds: the trail's length is this
#: times the ordnance's speed
TRAIL_DURATION_S = 2.0
#: Time between two recorded points, seconds (the live head point is added on
#: top, every frame)
TRAIL_SAMPLE_INTERVAL_S = 1 / 30
#: The ribbon's half-width at the head, in the ordnance's visual radii
TRAIL_HALF_WIDTH_FACTOR = 1.0
#: How the width shrinks along the trail: width * (1 - age / duration) ** power
TRAIL_TAPER_POWER = 1.0
#: The trail's brightness at the head (times the ordnance colour's alpha)
TRAIL_OPACITY = 0.8
#: How the brightness drops along the trail: (1 - age / duration) ** power
TRAIL_FADE_POWER = 1.5
#: Cylinder shading: the glow across the ribbon follows the thickness a view
#: ray crosses in a cylinder, sqrt(1 - side^2), to this power (1 = a plain
#: cylinder, more = a thinner, sharper glow)
TRAIL_CYLINDER_POWER = 1.0
#: Hot core: where the cylinder's thickness exceeds this (0..1, 1 = never) the
#: colour turns toward white
TRAIL_CORE_START = 0.6
#: How white the core gets at full thickness and full brightness (0 = none)
TRAIL_CORE_WHITE_MIX = 0.8
#: How fast the core dies along the trail, relative to the trail's own
#: fade: the core is (remaining brightness) ** power (more = a shorter core)
TRAIL_CORE_FADE_POWER = 3.0
#: Draw order in the "fixed" bin (the orbs', the lasers')
TRAIL_BIN_ORDER = 20

TRAIL_STYLE = RibbonStyle(
    duration_s=TRAIL_DURATION_S,
    sample_interval_s=TRAIL_SAMPLE_INTERVAL_S,
    taper_power=TRAIL_TAPER_POWER,
    fade_power=TRAIL_FADE_POWER,
    cylinder_power=TRAIL_CYLINDER_POWER,
    core_start=TRAIL_CORE_START,
    core_white_mix=TRAIL_CORE_WHITE_MIX,
    core_fade_power=TRAIL_CORE_FADE_POWER,
    bin_order=TRAIL_BIN_ORDER,
)


class OrdnanceTrail(RibbonTrail):
    """
    The trail of one ordnance. It updates itself every frame through
    ``game.method_lists``, following the ordnance until :meth:`detach`.
    """

    def __init__(
        self,
        game: FlightState,
        ordnance,
        color: tuple[float, float, float, float],
        half_width_m: float,
    ):
        """
        :param game: The game/flight state
        :param ordnance: The ordnance it follows (its float64 ``position``)
        :param color: RGBA of the ordnance; the alpha scales the brightness
        :param half_width_m: The ordnance's visual radius
        """
        super().__init__(
            game=game,
            target=ordnance,
            color=color[:3],
            half_width_m=half_width_m * TRAIL_HALF_WIDTH_FACTOR,
            opacity=TRAIL_OPACITY * float(color[3]),
            style=TRAIL_STYLE,
        )
