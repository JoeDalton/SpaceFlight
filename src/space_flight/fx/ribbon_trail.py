"""
A translucent ribbon through the past positions of a moving target, tapering and
fading with age: the generic part of the missile engine trail
(:mod:`space_flight.fx.ordnance_trail`) and other trails. The shaders
(``ordnance_trail.vert/.frag``) expand it across its direction and hide it
behind the clouds in front of it (WorldBuilder's cloud_cover.glsl).

The trail outlives its target: once the target is gone (:meth:`RibbonTrail.detach`),
the ribbon keeps fading and removes itself when its last point has expired.

Each recorded point keeps the *emission* the trail had when it was recorded (a
factor on its brightness, 1 by default, set through :attr:`RibbonTrail.emission`):
a trail can be switched down or off at its source while what it already left
behind goes on fading on its own.

Its node is a direct child of the game's root node, placed at the first
position, and its points are kept in float64 world coordinates, written
relative to that anchor: a render-origin re-base shifts direct children, so the
trail stays where it is in the world.

Every look number is a field of :class:`RibbonStyle`, whose values are the
header constants of the module that creates the trail.
"""

from __future__ import annotations

import math
import uuid
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

import numpy as np
from panda3d.core import (
    BitMask32,
    ColorBlendAttrib,
    CullFaceAttrib,
    Geom,
    GeomNode,
    GeomTristrips,
    GeomVertexArrayFormat,
    GeomVertexData,
    GeomVertexFormat,
    InternalName,
    OmniBoundingVolume,
    Vec3,
)
from world_builder.clouds.cover import no_cover

from space_flight.fx import load_glsl_shader

if TYPE_CHECKING:
    from space_flight.game.flight_state import FlightState

#: Two points closer than this (metres) are one (no direction between them)
_SAME_POINT_M = 1e-6
#: Floats per vertex: position, a point ahead of it along the trail (gives the
#: direction), (side, half-width, alpha)
_FLOATS_PER_VERTEX = 9


@dataclass(frozen=True)
class RibbonStyle:
    """
    How a ribbon trail looks and lasts.
    """

    #: How long a point of the trail lasts, seconds: the trail's length is this
    #: times the target's speed
    duration_s: float
    #: Time between two recorded points, seconds (the live head point is added
    #: on top, every frame)
    sample_interval_s: float = 1 / 30
    #: How the width shrinks along the trail: width * (1 - age / duration) ** power
    taper_power: float = 1.0
    #: How the brightness drops along the trail: (1 - age / duration) ** power
    fade_power: float = 1.5
    #: Cylinder shading: the glow across the ribbon follows the thickness a view
    #: ray crosses in a cylinder, sqrt(1 - side^2), to this power (1 = a plain
    #: cylinder, more = a thinner, sharper glow)
    cylinder_power: float = 1.0
    #: Hot core: where the cylinder's thickness exceeds this (0..1, 1 = never)
    #: the colour turns toward white
    core_start: float = 0.6
    #: How white the core gets at full thickness and full brightness (0 = none)
    core_white_mix: float = 0.8
    #: How fast the core dies along the trail, relative to the trail's own
    #: fade: the core is (remaining brightness) ** power (more = a shorter core)
    core_fade_power: float = 3.0
    #: Draw order in the "fixed" bin (the orbs', the lasers')
    bin_order: int = 20
    #: Whether it glows: unlit and additive (fire, a hot core allowed), else
    #: lit (its colour times the light given to :meth:`RibbonTrail.set_light`)
    #: and alpha-blended, the ribbon's alpha being its opacity
    glowing: bool = True

    @property
    def max_points(self) -> int:
        """
        Most points a trail ever holds: the recorded ones, the head, a spare.
        """
        return math.ceil(self.duration_s / self.sample_interval_s) + 3


class TrailPoint(NamedTuple):
    """
    A recorded point of a trail.
    """

    #: Game time it was recorded at, seconds
    time: float
    #: World position (float64)
    position: np.ndarray
    #: The trail's emission when it was recorded
    emission: float


def _trail_format() -> GeomVertexFormat:
    array = GeomVertexArrayFormat()
    array.addColumn("vertex", 3, Geom.NTFloat32, Geom.CPoint)
    array.addColumn(InternalName.make("other"), 3, Geom.NTFloat32, Geom.COther)
    array.addColumn(InternalName.make("ribbon"), 3, Geom.NTFloat32, Geom.COther)
    fmt = GeomVertexFormat()
    fmt.addArray(array)
    return GeomVertexFormat.registerFormat(fmt)


class RibbonTrail:
    """
    The trail of one target. It updates itself every frame through
    ``game.method_lists``, following the target until :meth:`detach`.
    """

    def __init__(
        self,
        game: FlightState,
        target,
        color: tuple[float, float, float],
        half_width_m: float,
        opacity: float,
        style: RibbonStyle,
    ):
        """
        :param game: The game/flight state
        :param target: What it follows: its float64 world ``position`` and its
            ``forward`` (the trail's direction until the target has moved)
        :param color: RGB of the ribbon
        :param half_width_m: The ribbon's half-width at the head
        :param opacity: The ribbon's opacity at the head, for an emission of 1 (for
            a glowing ribbon, its brightness)
        :param style: How it looks and lasts
        """
        self.game = game
        self.target = target
        self.style = style
        self.id = uuid.uuid4()
        self.half_width_m = half_width_m
        self.opacity = opacity
        #: Factor on the opacity of the points recorded from now on
        self.emission = 1.0
        #: The light a lit ribbon takes (see :meth:`set_light`)
        self.light = (1.0, 1.0, 1.0)
        self.points: deque[TrailPoint] = deque()
        self.last_sample_s = -math.inf
        self.head = np.array(target.position, dtype=float)
        self.anchor = self.head.copy()
        self.following = True
        self.is_done = False
        # The last known direction of the trail, toward the head (the target's
        # heading, until it has moved)
        self.last_tangent = np.array(target.forward, dtype=float)

        rows = style.max_points * 2
        vdata = GeomVertexData("ribbon_trail", _trail_format(), Geom.UHDynamic)
        vdata.setNumRows(rows)
        self.vdata = vdata
        strip = GeomTristrips(Geom.UHStatic)
        strip.addConsecutiveVertices(0, rows)
        strip.closePrimitive()
        geom = Geom(vdata)
        geom.addPrimitive(strip)
        geom_node = GeomNode("ribbon_trail")
        geom_node.addGeom(geom)
        # Nothing to draw until the first update
        self._write(np.zeros((rows, _FLOATS_PER_VERTEX), dtype=np.float32))

        node = self.game.root_node.attachNewNode(geom_node)
        node.setPos(*self.game.render_origin.to_local(self.anchor))
        node.setShader(load_glsl_shader("ordnance_trail.vert", "ordnance_trail.frag"))
        node.setShaderInputs(
            uColor=Vec3(*color[:3]),
            uOpacity=self.opacity,
            uGlowing=1.0 if style.glowing else 0.0,
            uLight=Vec3(*self.light),
            uCylinderPower=style.cylinder_power,
            uCoreStart=style.core_start,
            uCoreWhiteMix=style.core_white_mix,
            uCoreFadePower=style.core_fade_power,
        )
        # Hidden by the clouds in front of it: the scene's world sets their
        # inputs, none without one
        no_cover(node)
        scene = getattr(game, "scene", None)
        if scene is not None:
            scene.track_translucent(node)
        if style.glowing:
            source, destination = ColorBlendAttrib.OOne, ColorBlendAttrib.OOne
        else:
            source = ColorBlendAttrib.OIncomingAlpha
            destination = ColorBlendAttrib.OOneMinusIncomingAlpha
        node.setAttrib(
            ColorBlendAttrib.make(ColorBlendAttrib.MAdd, source, destination)
        )
        node.setAttrib(CullFaceAttrib.make(CullFaceAttrib.MCullNone))
        node.setLightOff()
        node.setDepthWrite(False)
        node.setBin("fixed", style.bin_order)
        # The points move every frame: never culled by a stale extent
        node.node().setBounds(OmniBoundingVolume())
        node.node().setFinal(True)
        node.node().setIntoCollideMask(BitMask32.allOff())
        self.node = node

        self.game.method_lists[self.id] = [self.update]

    def set_light(self, light: tuple[float, float, float]) -> None:
        """
        :param light: The light a lit (not glowing) ribbon takes, linear RGB: its
            colour is multiplied by it
        """
        self.light = tuple(float(c) for c in light)
        self.node.setShaderInput("uLight", Vec3(*self.light))

    def detach(self) -> None:
        """
        The target is gone: record where it ended and let the trail fade out.
        """
        if not self.following:
            return
        self.following = False
        now = self.game.game_time.get_current_time()
        self.points.append(TrailPoint(now, self.head.copy(), self.emission))
        self.target = None

    def update(self) -> None:
        """
        Record the target's position, drop the expired points and rewrite the
        ribbon. Removes the trail once it has faded out.
        """
        now = self.game.game_time.get_current_time()
        if self.following:
            self.head = np.array(self.target.position, dtype=float)
            if now - self.last_sample_s >= self.style.sample_interval_s:
                self.points.append(TrailPoint(now, self.head.copy(), self.emission))
                self.last_sample_s = now
        while self.points and now - self.points[0].time >= self.style.duration_s:
            self.points.popleft()
        if not self.following and not self.points:
            self.clean()
            return

        points = list(self.points)
        # The head joins the recorded points, unless it is the last of them
        # (a point recorded this very frame): two identical points have no
        # direction between them
        if self.following and (
            not points
            or np.linalg.norm(self.head - points[-1].position) > _SAME_POINT_M
        ):
            points.append(TrailPoint(now, self.head, self.emission))
        self._write(self._build_vertices(points, now))

    def _build_vertices(self, points: list[TrailPoint], now: float) -> np.ndarray:
        """
        :param points: The trail's points, oldest first
        :param now: The current time
        :return: The ribbon's vertices, (2 * max_points, _FLOATS_PER_VERTEX):
            two per point, the unused ones collapsed on the head with no alpha
        """
        style = self.style
        max_points = style.max_points
        positions = np.array([p.position for p in points]) - self.anchor
        ages = np.array([now - p.time for p in points])
        emissions = np.array([p.emission for p in points])
        life_left = np.clip(1.0 - ages / style.duration_s, 0.0, 1.0)
        # The direction is a point ahead, along the trail's own direction at each
        # point (central differences, one-sided at the ends), always pointing the
        # same way: the ribbon is expanded across it, so a direction that flipped
        # at the head, or fell back on an arbitrary one, would twist the ribbon.
        ahead = positions + self._tangents(positions)
        half_widths = self.half_width_m * life_left**style.taper_power
        alphas = self.opacity * emissions * life_left**style.fade_power

        out = np.zeros((max_points * 2, _FLOATS_PER_VERTEX), dtype=np.float32)
        count = min(len(points), max_points)
        # Unused points: on the last one, invisible
        out[:, 0:3] = positions[-1]
        out[:, 3:6] = positions[-1]
        for side, offset in ((-1.0, 0), (1.0, 1)):
            rows = slice(offset, 2 * count, 2)
            out[rows, 0:3] = positions[-count:]
            out[rows, 3:6] = ahead[-count:]
            out[rows, 6] = side
            out[rows, 7] = half_widths[-count:]
            out[rows, 8] = alphas[-count:]
        return out

    def _tangents(self, positions: np.ndarray) -> np.ndarray:
        """
        :param positions: The trail's points relative to the anchor, oldest first
        :return: A unit tangent at each, pointing toward the head. Where the
            points do not tell (a single point, or coincident ones) the last
            valid tangent carries over, from the head backwards too, else the
            previous frame's.
        """
        count = len(positions)
        tangents = np.zeros_like(positions)
        if count > 1:
            tangents[1:-1] = positions[2:] - positions[:-2]
            tangents[0] = positions[1] - positions[0]
            tangents[-1] = positions[-1] - positions[-2]
        norms = np.linalg.norm(tangents, axis=1)
        valid = norms > _SAME_POINT_M
        tangents[valid] /= norms[valid, None]
        # Carry the nearest valid tangent over the invalid ones: first from the
        # tail toward the head, then, for leading ones, back
        last = self.last_tangent
        for i in range(count):
            if valid[i]:
                last = tangents[i]
            else:
                tangents[i] = last
        for i in range(count - 1, -1, -1):
            if valid[i]:
                last = tangents[i]
            elif not np.any(tangents[i]):
                tangents[i] = last
        if valid.any():
            self.last_tangent = tangents[-1].copy()
        return tangents

    def _write(self, vertices: np.ndarray) -> None:
        """
        :param vertices: The whole vertex array, as floats
        """
        handle = self.vdata.modifyArray(0).modifyHandle()
        handle.copyDataFrom(vertices.tobytes())

    def clean(self) -> None:
        """
        Remove the trail.
        """
        if self.is_done:
            return
        self.is_done = True
        self.game.method_lists.pop(self.id, None)
        scene = getattr(self.game, "scene", None)
        if scene is not None:
            scene.untrack_translucent(self.node)
        self.node.removeNode()
        self.target = None
        self.game = None
