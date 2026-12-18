from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from piherald.config import AppConfig
from piherald.formatters import format_coords
from piherald.geocode import reverse_geocode
from piherald.models import Snapshot, SunTimes
from piherald.open_meteo import fetch_forecast
from piherald.sun import fetch_sun

logger = logging.getLogger("piherald")


def fetch_snapshot(
    cfg: AppConfig,
    lat: float,
    lon: float,
    known_place: str | None = None,
) -> Snapshot:
    named = " ".join((known_place or "").split())
    with ThreadPoolExecutor(max_workers=3) as pool:
        weather_job = pool.submit(
            fetch_forecast,
            lat,
            lon,
            cfg.units,
            cfg.cards.hours,
            cfg.cards.days,
        )
        sun_job = pool.submit(fetch_sun, lat, lon)
        # A typed place already came from LocationIQ. Skip a second call.
        place_job = None if named else pool.submit(
            reverse_geocode, lat, lon, cfg.apis.geocoding.api_token
        )
        forecast = weather_job.result()
        try:
            sun = sun_job.result()
        except Exception:
            logger.warning("Sunrise and moon times are unavailable", exc_info=True)
            sun = SunTimes.empty()
        if place_job is None:
            place = named
        else:
            try:
                place = place_job.result()
            except Exception:
                logger.warning("Place name lookup failed", exc_info=True)
                place = None
    return Snapshot(
        latitude=lat,
        longitude=lon,
        place=place or format_coords(lat, lon),
        units=cfg.units,
        timezone=forecast.timezone,
        current=forecast.current,
        hourly=forecast.hourly,
        daily=forecast.daily,
        sun=sun,
    )
