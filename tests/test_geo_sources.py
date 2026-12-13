import httpx
import pytest
from factories import STRAIGHT

from niyvaru_engine.errors import NotFoundError, RemoteError
from niyvaru_engine.geo.geocode import geocode, parse_nominatim, parse_pinned
from niyvaru_engine.geo.http import GeoHttp, RateLimiter
from niyvaru_engine.geo.landmarks import landmarks_near, pick_landmarks
from niyvaru_engine.geo.routing import MAX_WALK_M, parse_osrm


def nominatim_hit(**over):
    hit = {
        "lat": "21.42",
        "lon": "39.81",
        "name": "Hotel",
        "display_name": "Hotel, Street, City",
        "namedetails": {"name:en": "Hotel EN"},
        "address": {"city": "Makkah"},
    }
    hit.update(over)
    return hit


def test_parse_nominatim_prefers_english_name_and_reads_city():
    place = parse_nominatim("q", [nominatim_hit()])
    assert (place.name, place.lat, place.lon, place.area) == ("Hotel EN", 21.42, 39.81, "Makkah")


def test_parse_nominatim_falls_back_to_display_name():
    place = parse_nominatim("q", [nominatim_hit(name="", namedetails=None, address={"town": "Town"})])
    assert (place.name, place.area) == ("Hotel", "Town")


def test_parse_nominatim_no_result_suggests_pinning():
    with pytest.raises(NotFoundError, match="lat,lon"):
        parse_nominatim("nowhere", [])


def test_parse_nominatim_rejects_unexpected_shape():
    with pytest.raises(RemoteError):
        parse_nominatim("q", {"error": "x"})


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("King Fahd Gate @ 21.421232,39.8240461", ("King Fahd Gate", 21.421232, 39.8240461)),
        ("Spot@-1.5, 2", ("Spot", -1.5, 2.0)),
        ("Address Jabal Omar Makkah", None),
    ],
)
def test_parse_pinned(query, expected):
    assert parse_pinned(query) == expected


def test_parse_pinned_rejects_out_of_range():
    with pytest.raises(ValueError, match="out of range"):
        parse_pinned("Bad @ 95,10")


def test_geocode_pinned_uses_reverse_lookup_for_area():
    paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json={"address": {"city": "Makkah"}})

    http = GeoHttp("ua", limiter=RateLimiter({}), transport=httpx.MockTransport(handler))
    place = geocode(http, "https://nominatim.test", "Gate @ 21.4,39.8")
    assert paths == ["/reverse"]
    assert (place.name, place.lat, place.lon, place.area) == ("Gate", 21.4, 39.8, "Makkah")


def test_geocode_rejects_empty_query():
    with pytest.raises(ValueError):
        geocode(GeoHttp("ua"), "https://nominatim.test", "  ")


def osrm(distance=857.0, coords=None, code="Ok"):
    coords = coords if coords is not None else [[39.81, 21.42], [39.82, 21.42]]
    return {
        "code": code,
        "routes": [{"distance": distance, "duration": 690, "geometry": {"coordinates": coords}}],
    }


def test_parse_osrm_reads_route():
    route = parse_osrm(osrm(), source="osrm")
    assert route.distance_m == 857.0
    assert route.coords == [(39.81, 21.42), (39.82, 21.42)]


@pytest.mark.parametrize("data", [osrm(code="NoRoute"), {"code": "Ok", "routes": []}, osrm(coords=[[1, 2]])])
def test_parse_osrm_without_a_usable_route(data):
    with pytest.raises(NotFoundError):
        parse_osrm(data, source="osrm")


def test_parse_osrm_rejects_routes_too_long_to_walk():
    with pytest.raises(ValueError, match="limited"):
        parse_osrm(osrm(distance=MAX_WALK_M + 1), source="osrm")


def test_parse_osrm_rejects_unexpected_shape():
    with pytest.raises(RemoteError):
        parse_osrm([], source="osrm")


def element(name, lon, lat=0.0, **tags):
    return {"type": "node", "lon": lon, "lat": lat, "tags": {"name": name, **tags}}


def test_pick_landmarks_filters_by_distance_dedupes_and_ranks_by_kind():
    data = {
        "elements": [
            element("Grand Hotel", 0.002, tourism="hotel"),
            element("Old Fort", 0.004, historic="castle"),
            element("old fort", 0.005, historic="ruins"),  # duplicate name
            element("Far Mosque", 0.004, lat=0.01, amenity="place_of_worship"),  # ~1.1 km away
            element("", 0.003, historic="x"),  # unnamed
            {
                "type": "way",
                "center": {"lon": 0.006, "lat": 0.0},
                "tags": {"name": "Park", "leisure": "park"},
            },
        ]
    }
    picked = pick_landmarks(data, STRAIGHT, radius_m=120, limit=10)
    assert [lm.name for lm in picked] == ["Old Fort", "Grand Hotel", "Park"]


def test_pick_landmarks_respects_limit():
    data = {"elements": [element(f"H{i}", 0.001 * i, tourism="hotel") for i in range(5)]}
    assert len(pick_landmarks(data, STRAIGHT, radius_m=120, limit=2)) == 2


def test_pick_landmarks_rejects_unexpected_shape():
    with pytest.raises(RemoteError):
        pick_landmarks({"remark": "timeout"}, STRAIGHT, 100, 5)


def test_landmarks_near_validates_radius():
    with pytest.raises(ValueError):
        landmarks_near(GeoHttp("ua"), "https://overpass.test", STRAIGHT, radius_m=5000)
