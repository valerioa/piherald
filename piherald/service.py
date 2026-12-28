from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from piherald.config import AppConfig
from piherald.formatters import format_coords
from piherald.geocode import reverse_geocode
from piherald.http_client import DataError
from piherald.models import Snapshot, SunTimes
from piherald.open_meteo import fetch_forecast
from piherald.sun import fetch_sun

logger = logging.getLogger("piherald")


def reused_place(previous: Snapshot | None, lat: float, lon: float) -> str | None:
    """Place name to keep when the map has not moved. None asks LocationIQ.

    Coordinates are the same when they match to five decimal places, which is
    the precision of the reverse-geocode request. A coordinate fallback is not
    reused, so a missed lookup is tried again on the next refresh.
    """
    if previous is None:
        return None
    if f"{previous.latitude:.5f}" != f"{lat:.5f}" or f"{previous.longitude:.5f}" != f"{lon:.5f}":
        return None
    if previous.place == format_coords(lat, lon):
        return None
    return previous.place


def fetch_snapshot(
    cfg: AppConfig,
    lat: float,
    lon: float,
    known_place: str | None = None,
) -> Snapshot:
    named = " ".join((known_place or "").split())
    with ThreadPoolExecutor(max_workers=2) as pool:
        weather_job = pool.submit(
            fetch_forecast,
            lat,
            lon,
            cfg.units,
            cfg.cards.hours,
            cfg.cards.days,
        )
        # A typed place already came from LocationIQ. Skip a second call.
        place_job = None if named else pool.submit(
            reverse_geocode, lat, lon, cfg.apis.geocoding.api_token
        )
        forecast = weather_job.result()
        if place_job is None:
            place = named
        else:
            place = _optional(place_job, "Place name lookup failed", None)
    # Sunrise and moon times use their own schedule. Leave them empty here.
    return Snapshot(
        latitude=lat,
        longitude=lon,
        place=place or format_coords(lat, lon),
        units=cfg.units,
        timezone=forecast.timezone,
        current=forecast.current,
        hourly=forecast.hourly,
        daily=forecast.daily,
        sun=SunTimes.empty(),
    )


def fetch_sun_times(lat: float, lon: float) -> SunTimes | None:
    """Sunrise, sunset, moonrise, and moonset. None when the service misses."""
    try:
        return fetch_sun(lat, lon)
    except DataError as exc:
        logger.warning("Sunrise and moon times are unavailable: %s", exc)
        return None
    except Exception:
        logger.warning("Sunrise and moon times are unavailable", exc_info=True)
        return None


def _optional(job, message: str, fallback):
    """Use a side request when it works. A network miss is one log line."""
    try:
        return job.result()
    except DataError as exc:
        logger.warning("%s: %s", message, exc)
        return fallback
    except Exception:
        logger.warning("%s", message, exc_info=True)
        return fallback
