import pytest
from factories import STRAIGHT

from niyvaru_engine.geo.geometry import (
    distance_to_path_m,
    haversine_m,
    path_length_m,
    point_at_fraction,
    progress_along_path,
)


def test_haversine_one_degree_latitude_is_about_111_km():
    assert haversine_m((0, 0), (0, 1)) == pytest.approx(111_195, rel=1e-3)


def test_haversine_same_point_is_zero():
    assert haversine_m((39.8, 21.4), (39.8, 21.4)) == 0


def test_path_length_sums_segments():
    assert path_length_m(STRAIGHT) == pytest.approx(9 * 111.2, rel=1e-2)
    assert path_length_m(STRAIGHT[:1]) == 0


@pytest.mark.parametrize(
    ("fraction", "expected_lon"), [(0.0, 0.0), (0.5, 0.0045), (1.0, 0.009), (2.0, 0.009)]
)
def test_point_at_fraction_interpolates_and_clamps(fraction, expected_lon):
    lon, lat = point_at_fraction(STRAIGHT, fraction)
    assert lon == pytest.approx(expected_lon, abs=1e-6)
    assert lat == 0


def test_point_at_fraction_rejects_empty_path():
    with pytest.raises(ValueError, match="empty"):
        point_at_fraction([], 0.5)


def test_distance_to_path_is_perpendicular_distance():
    # 0.001 deg north of the middle of the path: ~111 m away.
    assert distance_to_path_m((0.0045, 0.001), STRAIGHT) == pytest.approx(111.2, rel=1e-2)


def test_distance_to_single_point_path():
    assert distance_to_path_m((0, 0.001), [(0, 0)]) == pytest.approx(111.2, rel=1e-2)


def test_progress_along_path_uses_nearest_vertex():
    assert progress_along_path((0.0031, 0.0002), STRAIGHT) == pytest.approx(3 / 9, rel=1e-3)
    assert progress_along_path((5, 5), [(0, 0), (0, 0)]) == 0.0
