from __future__ import annotations

from datetime import datetime

from piherald.http_client import DataError, get_json
from piherald.models import SunTimes

_URL = "https://api.sunrise-sunset.org/v2"


def fetch_sun(lat: float, lon: float) -> SunTimes:
    payload = get_json(_URL, {"lat": f"{lat:.5f}", "lng": f"{lon:.5f}"})
    return parse_sun(payload)


def parse_sun(payload: dict) -> SunTimes:
    data = payload
    if "results" in payload and isinstance(payload["results"], dict):
        status = payload.get("status")
        if status and status != "OK":
            raise DataError(f"Sunrise service: {status}")
        data = payload["results"]
    if "sunrise" not in data and "sunset" not in data:
        status = data.get("status") or payload.get("status") or "no times"
        raise DataError(f"Sunrise service: {status}")
    phase = data.get("moon_phase")
    return SunTimes(
        sunrise=_moment(data.get("sunrise")),
        sunset=_moment(data.get("sunset")),
        moonrise=_moment(data.get("moonrise")),
        moonset=_moment(data.get("moonset")),
        moon_phase=str(phase) if phase else None,
    )


def _moment(value: object) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    return datetime.fromisoformat(value)
