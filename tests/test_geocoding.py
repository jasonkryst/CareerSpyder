from importlib.metadata import version as _pkg_version
from unittest.mock import Mock, patch

import pytest

from app.geocoding.base import GeocodeResult, GeocoderTransientError
from app.geocoding.factory import get_geocoder
from app.geocoding.nominatim import _USER_AGENT, NominatimGeocoder
from app.geocoding.service import geocode_pending


def test_geocode_result_holds_provider_fields():
    result = GeocodeResult(
        display_name="Chicago, IL, USA", city="Chicago", region="Illinois",
        country="USA", lat=41.8781, lng=-87.6298,
    )
    assert result.display_name == "Chicago, IL, USA"
    assert result.lat == 41.8781
    assert result.lng == -87.6298


def test_nominatim_geocode_parses_a_successful_response():
    fake_response = Mock()
    fake_response.json.return_value = [{
        "lat": "41.8781136", "lon": "-87.6297982",
        "display_name": "Chicago, Cook County, Illinois, United States",
        "address": {"city": "Chicago", "state": "Illinois", "country": "United States"},
    }]
    fake_response.raise_for_status = Mock()

    with patch("app.geocoding.nominatim.requests.get", return_value=fake_response) as mock_get:
        result = NominatimGeocoder().geocode("Chicago, IL")

    assert result.display_name == "Chicago, Cook County, Illinois, United States"
    assert result.city == "Chicago"
    assert result.region == "Illinois"
    assert result.country == "United States"
    assert result.lat == 41.8781136
    assert result.lng == -87.6297982
    _, kwargs = mock_get.call_args
    assert kwargs["params"]["q"] == "Chicago, IL"
    assert "CareerSpyder" in kwargs["headers"]["User-Agent"]


def test_nominatim_user_agent_contains_current_package_version():
    """User-Agent must reflect the installed package version (from pyproject.toml).

    A stale or fake version string can look like a spoofed identifier to the
    Nominatim service and trigger blocking (issue #235).
    """
    installed = _pkg_version("careerspyder")
    assert installed in _USER_AGENT, (
        f"User-Agent {_USER_AGENT!r} does not contain installed version {installed!r}"
    )


def test_nominatim_user_agent_contains_repo_link():
    """User-Agent must include a contact URL so Nominatim can identify the app."""
    assert "github.com/jasonkryst/CareerSpyder" in _USER_AGENT


def test_nominatim_user_agent_does_not_use_stale_1_0_placeholder():
    """Guard against accidentally reverting to the old hardcoded '1.0' string."""
    assert _USER_AGENT != "CareerSpyder/1.0 (+https://github.com/jasonkryst/CareerSpyder)"


def test_nominatim_geocode_uses_structured_params_for_bare_zip():
    fake_response = Mock()
    fake_response.json.return_value = [{
        "lat": "41.8827", "lon": "-88.0075",
        "display_name": "60148, DuPage County, Illinois, United States",
        "address": {"town": "Lombard", "state": "Illinois", "country": "United States"},
    }]
    fake_response.raise_for_status = Mock()

    with patch("app.geocoding.nominatim.requests.get", return_value=fake_response) as mock_get:
        result = NominatimGeocoder().geocode("60148")

    assert result is not None
    assert result.lat == 41.8827
    _, kwargs = mock_get.call_args
    assert "q" not in kwargs["params"]
    assert kwargs["params"]["postalcode"] == "60148"
    assert kwargs["params"]["countrycodes"] == "us"


def test_nominatim_geocode_uses_structured_params_for_zip_plus_4():
    fake_response = Mock()
    fake_response.json.return_value = [{
        "lat": "41.8827", "lon": "-88.0075",
        "display_name": "60148, DuPage County, Illinois, United States",
        "address": {"town": "Lombard", "state": "Illinois", "country": "United States"},
    }]
    fake_response.raise_for_status = Mock()

    with patch("app.geocoding.nominatim.requests.get", return_value=fake_response) as mock_get:
        result = NominatimGeocoder().geocode("60148-3401")

    assert result is not None
    _, kwargs = mock_get.call_args
    assert "q" not in kwargs["params"]
    assert kwargs["params"]["postalcode"] == "60148"
    assert kwargs["params"]["countrycodes"] == "us"


def test_nominatim_geocode_uses_free_text_for_city_state_query():
    fake_response = Mock()
    fake_response.json.return_value = [{
        "lat": "41.8781136", "lon": "-87.6297982",
        "display_name": "Chicago, Cook County, Illinois, United States",
        "address": {"city": "Chicago", "state": "Illinois", "country": "United States"},
    }]
    fake_response.raise_for_status = Mock()

    with patch("app.geocoding.nominatim.requests.get", return_value=fake_response) as mock_get:
        NominatimGeocoder().geocode("Chicago, IL")

    _, kwargs = mock_get.call_args
    assert "q" in kwargs["params"]
    assert "postalcode" not in kwargs["params"]


def test_nominatim_geocode_uses_free_text_for_zip_with_country_suffix():
    """'60148, USA' is not a bare ZIP — passes through free-text as entered."""
    fake_response = Mock()
    fake_response.json.return_value = [{
        "lat": "41.8827", "lon": "-88.0075",
        "display_name": "60148, DuPage County, Illinois, United States",
        "address": {"town": "Lombard", "state": "Illinois", "country": "United States"},
    }]
    fake_response.raise_for_status = Mock()

    with patch("app.geocoding.nominatim.requests.get", return_value=fake_response) as mock_get:
        NominatimGeocoder().geocode("60148, USA")

    _, kwargs = mock_get.call_args
    assert kwargs["params"]["q"] == "60148, USA"
    assert "postalcode" not in kwargs["params"]


def test_nominatim_geocode_falls_back_to_town_when_no_city_field():
    fake_response = Mock()
    fake_response.json.return_value = [{
        "lat": "44.9", "lon": "-93.1", "display_name": "Small Town, USA",
        "address": {"town": "Small Town", "state": "MN", "country": "USA"},
    }]
    fake_response.raise_for_status = Mock()

    with patch("app.geocoding.nominatim.requests.get", return_value=fake_response):
        result = NominatimGeocoder().geocode("Small Town, MN")

    assert result.city == "Small Town"


def test_nominatim_geocode_returns_none_for_no_results():
    fake_response = Mock()
    fake_response.json.return_value = []
    fake_response.raise_for_status = Mock()

    with patch("app.geocoding.nominatim.requests.get", return_value=fake_response):
        result = NominatimGeocoder().geocode("Nowhere, XX")

    assert result is None


def test_nominatim_geocode_raises_transient_error_on_request_exception():
    import requests

    with patch("app.geocoding.nominatim.requests.get", side_effect=requests.RequestException("boom")), \
         pytest.raises(GeocoderTransientError):
        NominatimGeocoder().geocode("Chicago, IL")


def test_get_geocoder_defaults_to_nominatim(monkeypatch):
    monkeypatch.delenv("GEOCODER_PROVIDER", raising=False)
    assert isinstance(get_geocoder(), NominatimGeocoder)


def test_get_geocoder_treats_blank_provider_as_default(monkeypatch):
    # docker-compose passes `GEOCODER_PROVIDER: ${GEOCODER_PROVIDER:-}`, so an
    # unset .env value reaches the app as "" rather than being absent.
    monkeypatch.setenv("GEOCODER_PROVIDER", "")
    assert isinstance(get_geocoder(), NominatimGeocoder)


def test_get_geocoder_reads_provider_from_env(monkeypatch):
    monkeypatch.setenv("GEOCODER_PROVIDER", "nominatim")
    assert isinstance(get_geocoder(), NominatimGeocoder)


def test_get_geocoder_raises_on_unknown_provider(monkeypatch):
    monkeypatch.setenv("GEOCODER_PROVIDER", "not-a-real-provider")
    with pytest.raises(ValueError, match="not-a-real-provider"):
        get_geocoder()


class _FakeGeocoder:
    name = "fake"
    min_interval_seconds = 0.0

    def __init__(self, results=None, raises_for=()):
        self.results = results or {}
        self.raises_for = set(raises_for)
        self.calls = []

    def geocode(self, location):
        self.calls.append(location)
        if location in self.raises_for:
            raise RuntimeError("provider outage")
        return self.results.get(location)


def test_geocode_pending_resolves_a_pending_location(pg_conn):
    conn = pg_conn
    conn.execute("INSERT INTO geocoded_locations (location, status) VALUES ('Chicago, IL', 'pending')")
    conn.commit()
    geocoder = _FakeGeocoder(results={
        "Chicago, IL": GeocodeResult(display_name="Chicago, IL, USA", city="Chicago",
                                      region="Illinois", country="USA", lat=41.8, lng=-87.6),
    })

    geocode_pending(conn, geocoder)

    row = conn.execute(
        "SELECT status, display_name, city, region, country, lat, lng, provider "
        "FROM geocoded_locations WHERE location = 'Chicago, IL'"
    ).fetchone()
    assert row == ("resolved", "Chicago, IL, USA", "Chicago", "Illinois", "USA", 41.8, -87.6, "fake")


def test_geocode_pending_marks_a_location_failed_when_geocoder_returns_none(pg_conn):
    conn = pg_conn
    conn.execute("INSERT INTO geocoded_locations (location, status) VALUES ('Remote', 'pending')")
    conn.commit()
    geocoder = _FakeGeocoder(results={"Remote": None})

    geocode_pending(conn, geocoder)

    row = conn.execute("SELECT status FROM geocoded_locations WHERE location = 'Remote'").fetchone()
    assert row == ("failed",)


def test_geocode_pending_never_requeries_already_resolved_or_failed_rows(pg_conn):
    conn = pg_conn
    conn.execute(
        "INSERT INTO geocoded_locations (location, status) VALUES "
        "('Chicago, IL', 'resolved'), ('Remote', 'failed'), ('New York, NY', 'pending')"
    )
    conn.commit()
    geocoder = _FakeGeocoder(results={"New York, NY": GeocodeResult(
        display_name="New York, NY, USA", city="New York", region="New York",
        country="USA", lat=40.7, lng=-74.0,
    )})

    geocode_pending(conn, geocoder)

    assert geocoder.calls == ["New York, NY"]


def test_geocode_pending_catches_a_per_location_exception_and_marks_it_failed(pg_conn):
    conn = pg_conn
    conn.execute(
        "INSERT INTO geocoded_locations (location, status) VALUES "
        "('Boom Town', 'pending'), ('Chicago, IL', 'pending')"
    )
    conn.commit()
    geocoder = _FakeGeocoder(
        results={"Chicago, IL": GeocodeResult(display_name="Chicago, IL, USA", city="Chicago",
                                               region="Illinois", country="USA", lat=41.8, lng=-87.6)},
        raises_for=["Boom Town"],
    )

    geocode_pending(conn, geocoder)

    boom_row = conn.execute("SELECT status FROM geocoded_locations WHERE location = 'Boom Town'").fetchone()
    chicago_row = conn.execute("SELECT status FROM geocoded_locations WHERE location = 'Chicago, IL'").fetchone()
    assert boom_row == ("failed",)
    assert chicago_row == ("resolved",)


def test_geocode_pending_leaves_pending_on_transient_network_error(pg_conn):
    """A GeocoderTransientError must leave status='pending' so the location is
    retried on the next geocoding pass rather than permanently marked failed."""
    conn = pg_conn
    conn.execute(
        "INSERT INTO geocoded_locations (location, status) VALUES "
        "('Network Town', 'pending'), ('Chicago, IL', 'pending')"
    )
    conn.commit()

    class _TransientGeocoder:
        name = "fake"
        min_interval_seconds = 0.0

        def geocode(self, location):
            if location == "Network Town":
                raise GeocoderTransientError("connection refused")
            return GeocodeResult(display_name="Chicago, IL, USA", city="Chicago",
                                 region="Illinois", country="USA", lat=41.8, lng=-87.6)

    geocode_pending(conn, _TransientGeocoder())

    network_row = conn.execute(
        "SELECT status FROM geocoded_locations WHERE location = 'Network Town'"
    ).fetchone()
    chicago_row = conn.execute(
        "SELECT status FROM geocoded_locations WHERE location = 'Chicago, IL'"
    ).fetchone()
    assert network_row == ("pending",)
    assert chicago_row == ("resolved",)


# ---------------------------------------------------------------------------
# #329 — a process-wide Nominatim throttle, whoever calls geocode()
# ---------------------------------------------------------------------------

def test_nominatim_calls_are_spaced_by_min_interval(monkeypatch):
    from app.geocoding import nominatim

    clock = [100.0]
    sleeps: list[float] = []

    def fake_sleep(s):
        sleeps.append(s)
        clock[0] += s

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return []

    monkeypatch.setattr(nominatim, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(nominatim, "_sleep", fake_sleep)
    monkeypatch.setattr(nominatim, "_last_request_at", None)
    monkeypatch.setattr(nominatim.requests, "get", lambda *a, **k: _Resp())

    geocoder = nominatim.NominatimGeocoder()
    geocoder.geocode("A")
    clock[0] += 0.25
    geocoder.geocode("B")
    assert sleeps == [pytest.approx(0.75)]


def test_nominatim_throttle_does_not_sleep_after_a_long_gap(monkeypatch):
    from app.geocoding import nominatim

    clock = [100.0]
    sleeps: list[float] = []

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return []

    monkeypatch.setattr(nominatim, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(nominatim, "_sleep", sleeps.append)
    monkeypatch.setattr(nominatim, "_last_request_at", None)
    monkeypatch.setattr(nominatim.requests, "get", lambda *a, **k: _Resp())

    geocoder = nominatim.NominatimGeocoder()
    geocoder.geocode("A")
    clock[0] += 5
    geocoder.geocode("B")
    assert sleeps == []
