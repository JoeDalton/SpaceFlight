import math

import pytest

from space_flight.fx.impact_gain import (
    MAX_DISTANCE_M,
    MIN_DISTANCE_M,
    REFERENCE_DISTANCE_M,
    impact_gain,
    impact_volume_correction,
    physical_gain,
)

DISTANCES_M = [10, 20, 50, 100, 200, 500, 1000, 1500, 1999]


def test_is_one_at_and_below_the_reference_distance():
    assert impact_gain(REFERENCE_DISTANCE_M) == 1.0
    assert impact_gain(REFERENCE_DISTANCE_M / 2) == 1.0


def test_physical_curve_is_6_db_per_doubling_of_distance():
    # Past the reference distance, before the fade
    r = REFERENCE_DISTANCE_M
    assert impact_gain(r * 1.2) == pytest.approx(1 / 1.2)
    assert impact_gain(r * 2.4, max_m=1e9) == pytest.approx(1 / 2.4)
    assert 20 * math.log10(impact_gain(r * 4, max_m=1e9)) == pytest.approx(
        20 * math.log10(impact_gain(r * 2, max_m=1e9)) - 6.02, abs=0.01
    )


def test_decreases_with_distance():
    gains = [impact_gain(d, reference_m=50) for d in DISTANCES_M]
    assert gains == sorted(gains, reverse=True)
    # Strictly, past the reference distance
    past = [impact_gain(d, reference_m=50) for d in DISTANCES_M if d > 50]
    assert len(set(past)) == len(past)


@pytest.mark.parametrize("boost", [0.0, 1.0, 3.0])
def test_decreases_with_distance_whatever_the_boost(boost):
    gains = [impact_gain(d, distant_boost=boost) for d in DISTANCES_M]
    assert gains == sorted(gains, reverse=True)


@pytest.mark.parametrize("boost", [0.0, 2.0])
def test_is_silent_at_and_beyond_the_maximum_distance(boost):
    assert impact_gain(MAX_DISTANCE_M, distant_boost=boost) == 0.0
    assert impact_gain(MAX_DISTANCE_M * 10, distant_boost=boost) == 0.0


@pytest.mark.parametrize("boost", [0.0, 2.0])
def test_fades_smoothly_to_silence(boost):
    # No jump just below the cut-off, and quieter than at the fade start
    assert impact_gain(MAX_DISTANCE_M - 1, distant_boost=boost) < 0.01
    assert impact_gain(MAX_DISTANCE_M - 1, distant_boost=boost) > 0.0


@pytest.mark.parametrize("distance", [0.0, 1e-9, MIN_DISTANCE_M / 2])
def test_zero_and_tiny_distances_are_safe_and_bounded(distance):
    assert 0.0 <= impact_gain(distance, reference_m=10) <= 1.0
    assert impact_gain(distance, reference_m=10) == impact_gain(
        MIN_DISTANCE_M, reference_m=10
    )


def test_never_exceeds_one():
    for boost in (0.0, 1.0, 5.0):
        for distance in (0, 1, 10, 500, 1000):
            assert impact_gain(distance, reference_m=1e6, distant_boost=boost) <= 1.0


def test_zero_boost_is_the_physical_curve():
    assert impact_gain(800, distant_boost=0.0) == pytest.approx(
        REFERENCE_DISTANCE_M / 800
    )


def test_boost_makes_far_impacts_louder_but_leaves_a_unit_gain_alone():
    assert impact_gain(800, distant_boost=1.0) > impact_gain(800)
    assert impact_gain(800, distant_boost=1.0) == pytest.approx(
        (REFERENCE_DISTANCE_M / 800) ** 0.5
    )
    assert impact_gain(REFERENCE_DISTANCE_M, distant_boost=4.0) == 1.0


def test_negative_boost_counts_as_none():
    assert impact_gain(800, distant_boost=-1.0) == impact_gain(800)


@pytest.mark.parametrize("distance", [0.0, 10, 100, 500, 900])
def test_correction_is_one_without_boost_before_the_fade(distance):
    assert impact_volume_correction(distance) == pytest.approx(1.0)


@pytest.mark.parametrize("boost", [0.0, 1.0])
@pytest.mark.parametrize("distance", [0.0, 50, 300, 800, 1500, 1999, 2500])
def test_correction_times_openal_attenuation_is_the_impact_gain(distance, boost):
    assert impact_volume_correction(distance, distant_boost=boost) * physical_gain(
        distance
    ) == pytest.approx(impact_gain(distance, distant_boost=boost))


def test_correction_is_zero_past_the_maximum_distance():
    assert impact_volume_correction(MAX_DISTANCE_M) == 0.0


def test_correction_raises_far_impacts_with_a_boost():
    assert impact_volume_correction(4 * REFERENCE_DISTANCE_M, distant_boost=1.0) == (
        pytest.approx(2.0)
    )
