from __future__ import annotations

from datetime import datetime

_HPA_TO_INHG = 0.029529983071445


def format_temp(value: float | None, units: str, *, with_unit: bool = False) -> str:
    if value is None:
        return "—"
    text = f"{round(value)}°"
    if not with_unit:
        return text
    return text + ("F" if units == "imperial" else "C")


def format_pressure(hpa: float | None, units: str) -> str:
    if hpa is None:
        return "—"
    if units == "imperial":
        return f"{hpa * _HPA_TO_INHG:.2f} inHg"
    return f"{round(hpa)} hPa"


def format_humidity(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{round(value)}%"


def format_pop(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{round(value)}%"


def format_precip(value: float | None, units: str) -> str:
    if value is None:
        return "—"
    if units == "imperial":
        return f"{value:.2f} in"
    if value < 0.05:
        return "0 mm"
    if value >= 10:
        return f"{round(value)} mm"
    return f"{value:.1f} mm"


def format_clock(moment: datetime | None) -> str:
    if moment is None:
        return "—"
    return moment.strftime("%H:%M")


def format_coords(lat: float, lon: float) -> str:
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lon >= 0 else "W"
    return f"{abs(lat):.2f}° {ns}, {abs(lon):.2f}° {ew}"


def short_place(name: str, limit: int = 36) -> str:
    name = " ".join(name.split())
    if len(name) <= limit:
        return name
    return name[: limit - 1].rstrip() + "…"
