import httpx
import pytest

from niyvaru_engine.errors import NotFoundError, RemoteError
from niyvaru_engine.geo.gazetteer import lookup
from niyvaru_engine.geo.geocode import geocode, parse_photon
from niyvaru_engine.geo.http import GeoHttp, RateLimiter


@pytest.mark.parametrize(
    ("query", "name"),
    [
        ("King Fahd Gate Masjid al-Haram Makkah", "King Fahd Gate"),
        ("king fahd gate", "King Fahd Gate"),
        ("Gate 79, Makkah", "King Fahd Gate"),
        ("the Haram", "Masjid al-Haram"),
    ],
)
def test_gazetteer_matches_pinned_places(query, name):
    place = lookup(query)
    assert place is not None
    assert place.name == name
    assert place.query == query


@pytest.mark.parametrize("query", ["Swissotel Al Haram", "Address Jabal Omar Makkah", "Fahd", "Eiffel Tower"])
def test_gazetteer_does_not_swallow_other_places(query):
    assert lookup(query) is None


def photon(name="Eiffel Tower", city="Paris", coords=(2.2945, 48.8582)):
    return {
        "features": [{"geometry": {"coordinates": list(coords)}, "properties": {"name": name, "city": city}}]
    }


def test_parse_photon():
    place = parse_photon("eiffel towr", photon())
    assert (place.name, place.area, place.lon, place.lat) == ("Eiffel Tower", "Paris", 2.2945, 48.8582)


def test_parse_photon_empty_and_bad_shape():
    with pytest.raises(NotFoundError):
        parse_photon("x", {"features": []})
    with pytest.raises(RemoteError):
        parse_photon("x", [])


def test_geocode_falls_back_to_photon_anywhere_in_the_world():
    hosts = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "nominatim.test":
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=photon())

    http = GeoHttp("ua", limiter=RateLimiter({}), transport=httpx.MockTransport(handler))
    place = geocode(http, "https://nominatim.test", "eiffel towr paris", "https://photon.test/api/")
    assert hosts == ["nominatim.test", "photon.test"]
    assert place.name == "Eiffel Tower"


def test_geocode_uses_gazetteer_without_network():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no network expected")

    http = GeoHttp("ua", limiter=RateLimiter({}), transport=httpx.MockTransport(handler))
    assert geocode(http, "https://nominatim.test", "King Fahd Gate").name == "King Fahd Gate"


def test_geocode_without_photon_reports_not_found():
    http = GeoHttp(
        "ua", limiter=RateLimiter({}), transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[]))
    )
    with pytest.raises(NotFoundError):
        geocode(http, "https://nominatim.test", "nowhere at all")
