"""
Loudness of a distant impact (a shot landing away from the player) as a
function of its distance.

``setVolume`` is a linear *amplitude* gain, not dB. A sound's amplitude falls as
1 / distance (its intensity as 1 / distance², i.e. 6 dB less per doubling of the
distance): the physical curve. OpenAL applies it itself to a 3D sound placed at
its emission point, past the sound's min distance (the reference distance
here, see ``AudioSound.set3dMinDistance``), with Panda's default drop-off
factor of 1.

On top of it:

- ``distant_boost``, a gameplay trick that makes far impacts louder than they
  physically should be (0 = physical);
- a smooth fade to silence at ``max_m``, so that far impacts are never heard
  and the cut-off is not abrupt.

:func:`impact_gain` is the resulting total gain; :func:`impact_volume_correction`
is what is left to multiply a sound's volume by once OpenAL has applied the
physical part.
"""

#: Distance up to which the gain is 1, and from which it falls physically (m):
#: the min distance of the impact sounds
REFERENCE_DISTANCE_M = 125.0
#: From this distance on, an impact is not heard at all (m)
MAX_DISTANCE_M = 2000.0
#: The fade to silence starts at this fraction of the maximum distance
FADE_START_FRACTION = 0.5
#: Below this distance, the gain does not grow any more (m): no division by
#: zero
MIN_DISTANCE_M = 5.0


def physical_gain(
    distance_m: float,
    reference_m: float = REFERENCE_DISTANCE_M,
    min_distance_m: float = MIN_DISTANCE_M,
) -> float:
    """
    :param distance_m: Distance from the listener to the impact (m)
    :param reference_m: Distance up to which the gain is 1 (m)
    :param min_distance_m: Distances below this one count as this one (m)
    :return: The physical gain, as OpenAL applies it to a 3D sound whose min
        distance is ``reference_m``, in ]0, 1]
    """
    return min(1.0, reference_m / max(distance_m, min_distance_m))


def impact_gain(
    distance_m: float,
    reference_m: float = REFERENCE_DISTANCE_M,
    max_m: float = MAX_DISTANCE_M,
    fade_start_fraction: float = FADE_START_FRACTION,
    min_distance_m: float = MIN_DISTANCE_M,
    distant_boost: float = 0.0,
) -> float:
    """
    :param distance_m: Distance from the listener to the impact (m)
    :param reference_m: Distance up to which the gain is 1 (m)
    :param max_m: Distance from which nothing is heard (m)
    :param fade_start_fraction: Fraction of ``max_m`` at which the fade to
        silence starts (the gain is multiplied by a linear ramp from 1 there to
        0 at ``max_m``)
    :param min_distance_m: Distances below this one count as this one (m)
    :param distant_boost: Gameplay trick, >= 0: 0 is the physical curve; the
        higher, the flatter the curve, i.e. the louder far impacts are
        compared to near ones. The gain is raised to the power
        1 / (1 + boost), so a gain of 1 stays 1.
    :return: The total linear gain of the impact, in [0, 1]
    """
    if distance_m >= max_m:
        return 0.0
    physical = physical_gain(distance_m, reference_m, min_distance_m)
    boosted = physical ** (1.0 / (1.0 + max(distant_boost, 0.0)))
    fade_start_m = fade_start_fraction * max_m
    if distance_m <= fade_start_m:
        return boosted
    return boosted * (max_m - distance_m) / (max_m - fade_start_m)


def impact_volume_correction(
    distance_m: float,
    reference_m: float = REFERENCE_DISTANCE_M,
    max_m: float = MAX_DISTANCE_M,
    fade_start_fraction: float = FADE_START_FRACTION,
    min_distance_m: float = MIN_DISTANCE_M,
    distant_boost: float = 0.0,
) -> float:
    """
    :param distance_m: Distance from the listener to the impact (m)
    :param reference_m: See :func:`impact_gain`
    :param max_m: See :func:`impact_gain`
    :param fade_start_fraction: See :func:`impact_gain`
    :param min_distance_m: See :func:`impact_gain`
    :param distant_boost: See :func:`impact_gain`
    :return: What to multiply the volume of a 3D sound placed at the impact
        (min distance ``reference_m``) by, for its gain to be
        :func:`impact_gain` once OpenAL has applied :func:`physical_gain`:
        1 without boost nor fade, above 1 with a boost, 0 past ``max_m``
    """
    return impact_gain(
        distance_m,
        reference_m=reference_m,
        max_m=max_m,
        fade_start_fraction=fade_start_fraction,
        min_distance_m=min_distance_m,
        distant_boost=distant_boost,
    ) / physical_gain(distance_m, reference_m, min_distance_m)
