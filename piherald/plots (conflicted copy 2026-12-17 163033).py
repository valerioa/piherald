"""Forecast chart series. No UI toolkit, so the sampling can be tested alone."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from piherald.models import DayPoint, HourPoint

_FREQ = re.compile(r"^(\d+)\s*([hd])$")
MAX_HOURS = 48
MAX_DAYS = 16


@dataclass(frozen=True)
class ChartSeries:
    name: str
    values: tuple[float | None, ...]


@dataclass(frozen=True)
class Chart:
    title: str
    y_kind: str
    labels: tuple[str, ...]
    series: tuple[ChartSeries, ...]
    y_min: float
    y_max: float


def parse_frequency(text: str, span: str, limit: int | None = None) -> int:
    """Return how many hours or days each plotted point steps.

    ``span`` is ``hour`` for the nexthours plot and ``day`` for the nextdays plot.
    ``limit`` is how many hours or days that card shows.
    """
    raw = " ".join(str(text).strip().lower().split())
    cap = MAX_HOURS if span == "hour" else MAX_DAYS
    if limit is not None:
        cap = limit
    if span == "hour":
        if raw in {"hourly", "hour", "1h", "1 h"}:
            return 1
        step, unit = _split_frequency(raw)
        if unit != "h" or not 1 <= step <= cap:
            raise ValueError("hour")
        return step
    if raw in {"daily", "day", "1d", "1 d"}:
        return 1
    step, unit = _split_frequency(raw)
    if unit != "d" or not 1 <= step <= cap:
        raise ValueError("day")
    return step


def horizon_title(count: int, unit: str) -> str:
    """``Next 12 hours`` or ``Next 1 day``."""
    word = unit if count == 1 else f"{unit}s"
    return f"Next {count} {word}"


def chart_for(
    value: str,
    step: int,
    span: str,
    hourly: tuple[HourPoint, ...],
    daily: tuple[DayPoint, ...],
    units: str,
) -> Chart:
    """Sample one forecast at ``step`` and describe the y axis."""
    if span == "hour":
        points = tuple(hourly)[::step]
        labels = tuple(point.time.strftime("%H") for point in points)
        if value == "temperature":
            series = (ChartSeries("Temperature", tuple(point.temperature for point in points)),)
            kind = "temperature"
        else:
            # The hourly feed has a chance of rain, not a millimeter amount.
            series = (ChartSeries("Chance", tuple(point.precip_probability for point in points)),)
            kind = "percent"
    else:
        points = tuple(daily)[::step]
        labels = tuple(point.date.strftime("%a") for point in points)
        if value == "temperature":
            series = (
                ChartSeries("High", tuple(point.temp_max for point in points)),
                ChartSeries("Low", tuple(point.temp_min for point in points)),
            )
            kind = "temperature"
        else:
            series = (ChartSeries("Precipitation", tuple(point.precip for point in points)),)
            kind = "precip"
    values = [item for series_item in series for item in series_item.values]
    low, high = _y_range(kind, values, units)
    title = _title(value, span, step, units)
    return Chart(title, kind, labels, series, low, high)


def band_weights(hourly_plot: bool, daily_plot: bool) -> tuple[float, float, float]:
    """Return ``(top band, nextdays card, nextdays plot)``.

    A zero plot weight means that card is not shown. When the hours plot is
    on, the top band is twice one card, and the column under the hours
    forecast splits that band in half. Each pair then has one shared height.
    With no plots, the weights are the original top band and days card.
    """
    if hourly_plot and daily_plot:
        return (2.0, 1.0, 1.0)
    if hourly_plot:
        return (2.0, 1.0, 0.0)
    if daily_plot:
        return (0.58, 1.0, 1.0)
    return (0.58, 1.0, 0.0)


def _split_frequency(raw: str) -> tuple[int, str]:
    match = _FREQ.match(raw)
    if not match:
        raise ValueError("form")
    return int(match.group(1)), match.group(2)


def _title(value: str, span: str, step: int, units: str) -> str:
    if span == "hour" and value == "temperature":
        name = "Temperature"
    elif span == "hour":
        name = "Chance of rain"
    elif value == "temperature":
        name = "High and low"
    else:
        name = "Precipitation"
    if value == "temperature":
        unit = "°F" if units == "imperial" else "°C"
    elif span == "hour":
        unit = "%"
    else:
        unit = "in" if units == "imperial" else "mm"
    title = f"{name}, {unit}"
    if step > 1:
        word = "hours" if span == "hour" else "days"
        title = f"{title} · every {step} {word}"
    return title


def _y_range(kind: str, values: list[float | None], units: str) -> tuple[float, float]:
    numbers = [value for value in values if value is not None]
    if not numbers:
        return (0.0, 1.0)
    if kind == "percent":
        return (0.0, 100.0)
    if kind == "precip":
        highest = max(numbers)
        if highest <= 0:
            highest = 0.1 if units == "imperial" else 1.0
        else:
            highest *= 1.18
        return (0.0, highest)
    low = min(numbers)
    high = max(numbers)
    if high - low < 1:
        middle = (high + low) / 2
        low = middle - 1
        high = middle + 1
    pad = (high - low) * 0.22
    return (low - pad, high + pad)


def nice_ticks(low: float, high: float, kind: str) -> tuple[float, ...]:
    """A few axis stops. Percent is fixed. Other axes use a 1-2-5 step."""
    if kind == "percent":
        return (0.0, 25.0, 50.0, 75.0, 100.0)
    if high <= low:
        return (low,)
    span = high - low
    raw = span / 4.0
    magnitude = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    step = magnitude
    for factor in (1, 2, 2.5, 5, 10):
        step = factor * magnitude
        if span / step <= 5:
            break
    start = math.ceil((low - 1e-9) / step) * step
    ticks: list[float] = []
    value = start
    for _ in range(12):
        if value > high + step * 1e-6:
            break
        if value >= low - step * 1e-6:
            ticks.append(0.0 if abs(value) < 1e-9 else round(value, 6))
        value += step
    if len(ticks) < 2:
        return (low, high)
    return tuple(ticks)
