"""Weather photographs for a card. ``background: 1`` selects one of these."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from piherald.paths import ROOT
from piherald.wmo import weather_kind

_DEFAULT_SET = "gnome-weather"

# Night photographs exist only for clear and partly cloudy.
_FILES = {
    "clear": ("weather-clear.jpg", "weather-clear-night.jpg"),
    "partly": ("weather-few-clouds.jpg", "weather-few-clouds-night.jpg"),
    "cloud": ("weather-overcast.jpg", "weather-overcast.jpg"),
    "fog": ("weather-fog.jpg", "weather-fog.jpg"),
    "rain": ("weather-showers.jpg", "weather-showers.jpg"),
    "snow": ("weather-snow.jpg", "weather-snow.jpg"),
    "storm": ("weather-storm.jpg", "weather-storm.jpg"),
}


def image_set_name(value: object) -> str:
    """Return a directory name under ``data/backgrounds``. An empty value keeps the GNOME set."""
    if value is None or str(value).strip() == "":
        return _DEFAULT_SET
    if not isinstance(value, str):
        raise ValueError("form")
    name = value.strip()
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise ValueError("form")
    if not (ROOT / "data" / "backgrounds" / name).is_dir():
        raise ValueError("missing")
    return name


def background_path(code: int, night: bool, image_set: str = _DEFAULT_SET) -> Path | None:
    """Return the photograph for this condition, or None when the file is absent."""
    pair = _FILES.get(weather_kind(code))
    if pair is None:
        return None
    path = ROOT / "data" / "backgrounds" / image_set / pair[1 if night else 0]
    return path if path.is_file() else None


def is_night(moment: datetime, sunrise: datetime | None, sunset: datetime | None) -> bool:
    """True after sunset and before sunrise. Missing times stay on the day photograph."""
    if sunrise is None or sunset is None or sunrise == sunset:
        return False
    if moment.tzinfo is None or sunrise.tzinfo is None or sunset.tzinfo is None:
        moment = moment.replace(tzinfo=None)
        sunrise = sunrise.replace(tzinfo=None)
        sunset = sunset.replace(tzinfo=None)
    else:
        sunrise = sunrise.astimezone(moment.tzinfo)
        sunset = sunset.astimezone(moment.tzinfo)
    if sunrise < sunset:
        return moment < sunrise or moment >= sunset
    return sunset <= moment < sunrise
