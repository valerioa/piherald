from __future__ import annotations

from dataclasses import dataclass

from piherald.formatters import short_place
from piherald.http_client import DataError, get_document, get_json
from piherald.quota import take

_URL = "https://us1.locationiq.com/v1/reverse"
_SEARCH = "https://us1.locationiq.com/v1/search"


def reverse_geocode(lat: float, lon: float, token: str) -> str | None:
    """Return a short place name, or None when no token is configured."""
    token = (token or "").strip()
    if not token:
        return None
    take("geocoding")
    payload = get_json(
        _URL,
        {
            "key": token,
            "lat": f"{lat:.5f}",
            "lon": f"{lon:.5f}",
            "format": "json",
            "normalizecity": 1,
        },
    )
    if payload.get("error"):
        raise DataError(f"LocationIQ: {payload['error']}")
    return place_name(payload)


def place_name(payload: dict) -> str | None:
    address = payload.get("address") or {}
    if not isinstance(address, dict):
        address = {}
    locality = ""
    for key in ("city", "town", "village", "hamlet", "suburb", "county"):
        value = address.get(key)
        if value:
            locality = str(value)
            break
    region = str(address.get("state") or address.get("country") or "")
    if locality and region and region not in locality:
        return f"{locality}, {region}"
    if locality:
        return locality
    display = str(payload.get("display_name") or "")
    if display:
        return display.split(",")[0].strip() or None
    return None


@dataclass(frozen=True)
class PlaceHit:
    latitude: float
    longitude: float
    name: str


def place_query_changed(typed: str, committed: str) -> str | None:
    """Query to geocode, or None when the field was left as it was."""
    query = " ".join((typed or "").split())
    current = " ".join((committed or "").split())
    if not query or query == "—":
        return None
    if current and query.casefold() == current.casefold():
        return None
    if current and query.casefold() == short_place(current).casefold():
        return None
    return query


def parse_search(payload: dict | list) -> PlaceHit | None:
    """First LocationIQ search hit, or None when the search missed."""
    if isinstance(payload, dict):
        if payload.get("error"):
            return None
        rows = [payload]
    elif isinstance(payload, list):
        rows = payload
    else:
        return None
    if not rows or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    try:
        latitude = float(row["lat"])
        longitude = float(row["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        return None
    name = place_name(row)
    if not name:
        return None
    return PlaceHit(latitude=latitude, longitude=longitude, name=name)


def forward_geocode(query: str, token: str) -> PlaceHit | None:
    """Look up a city or ZIP. None means nothing matched."""
    query = " ".join((query or "").split())
    if not query:
        return None
    token = (token or "").strip()
    if not token:
        raise DataError("Add a LocationIQ token under Geocoding in config/config.yaml")
    take("geocoding")
    payload = get_document(
        _SEARCH,
        {
            "key": token,
            "q": query,
            "format": "json",
            "limit": 1,
            "addressdetails": 1,
            "normalizecity": 1,
        },
    )
    if isinstance(payload, dict) and payload.get("error"):
        message = str(payload["error"])
        if token in message:
            message = message.replace(token, "…")
        if "unable to geocode" in message.lower():
            return None
        raise DataError(f"LocationIQ: {message}")
    if not isinstance(payload, list):
        raise DataError("The place service returned an unexpected document.")
    return parse_search(payload)
