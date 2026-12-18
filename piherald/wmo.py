"""WMO weather interpretation codes used by Open-Meteo."""

from __future__ import annotations

_NAMES = {
    0: "Clear",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Rime fog",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Heavy drizzle",
    56: "Freezing drizzle",
    57: "Heavy freezing drizzle",
    61: "Light rain",
    63: "Rain",
    65: "Heavy rain",
    66: "Freezing rain",
    67: "Heavy freezing rain",
    71: "Light snow",
    73: "Snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light showers",
    81: "Showers",
    82: "Heavy showers",
    85: "Snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm, hail",
    99: "Thunderstorm, heavy hail",
}

_ACCENTS = {
    "clear": [0.98, 0.74, 0.32, 1],
    "partly": [0.96, 0.78, 0.42, 1],
    "cloud": [0.55, 0.66, 0.76, 1],
    "fog": [0.62, 0.64, 0.68, 1],
    "rain": [0.38, 0.64, 0.96, 1],
    "snow": [0.78, 0.88, 0.98, 1],
    "storm": [0.96, 0.74, 0.32, 1],
}


def weather_name(code: int) -> str:
    return _NAMES.get(int(code), "Weather")


def weather_kind(code: int) -> str:
    code = int(code)
    if code == 0:
        return "clear"
    if code in (1, 2):
        return "partly"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code in (95, 96, 99):
        return "storm"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        return "rain"
    return "cloud"


def weather_accent(code: int) -> list[float]:
    return list(_ACCENTS[weather_kind(code)])
