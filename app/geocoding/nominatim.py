import re
import threading
import time
from importlib.metadata import version as _pkg_version

import requests

from app.geocoding.base import GeocodeResult, GeocoderTransientError

_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
_USER_AGENT = (
    f"CareerSpyder/{_pkg_version('careerspyder')}"
    " (+https://github.com/jasonkryst/CareerSpyder)"
)
_US_ZIP_RE = re.compile(r"^\d{5}(-\d{4})?$")

# Process-wide pacing (#329). Nominatim's usage policy allows at most one
# request per second per application. The background geocoder already sleeps
# between lookups, but the jobs page's location override calls geocode()
# directly, so the spacing has to live here to hold for every caller.
_MIN_INTERVAL_S = 1.0
_throttle_lock = threading.Lock()
_last_request_at: float | None = None
_monotonic = time.monotonic
_sleep = time.sleep


def _wait_for_slot() -> None:
    global _last_request_at
    with _throttle_lock:
        if _last_request_at is not None:
            remaining = _MIN_INTERVAL_S - (_monotonic() - _last_request_at)
            if remaining > 0:
                _sleep(remaining)
        _last_request_at = _monotonic()


class NominatimGeocoder:
    name = "nominatim"
    min_interval_seconds = _MIN_INTERVAL_S

    def geocode(self, location: str) -> GeocodeResult | None:
        query = location.strip()
        if _US_ZIP_RE.match(query):
            # Use structured params for US ZIP codes so Nominatim searches its
            # postal-code index rather than free-text (which fails on bare numbers).
            params = {
                "postalcode": query[:5],
                "countrycodes": "us",
                "format": "jsonv2",
                "limit": "1",
                "addressdetails": "1",
            }
        else:
            params = {"q": query, "format": "jsonv2", "limit": "1", "addressdetails": "1"}
        _wait_for_slot()
        try:
            response = requests.get(
                _SEARCH_URL,
                params=params,
                headers={"User-Agent": _USER_AGENT},
                timeout=10,
            )
            response.raise_for_status()
            results = response.json()
        except requests.RequestException as exc:
            raise GeocoderTransientError(str(exc)) from exc

        if not results:
            return None

        result = results[0]
        address = result.get("address", {})
        return GeocodeResult(
            display_name=result.get("display_name", location),
            city=address.get("city") or address.get("town") or address.get("village"),
            region=address.get("state"),
            country=address.get("country"),
            lat=float(result["lat"]),
            lng=float(result["lon"]),
        )
