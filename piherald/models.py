from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class Current:
    temperature: float
    apparent_temperature: float | None
    humidity: float
    pressure_hpa: float
    weather_code: int


@dataclass(frozen=True)
class HourPoint:
    time: datetime
    temperature: float
    weather_code: int
    precip_probability: float | None


@dataclass(frozen=True)
class DayPoint:
    date: date
    weather_code: int
    temp_max: float
    temp_min: float
    precip: float | None


@dataclass(frozen=True)
class SunTimes:
    sunrise: datetime | None
    sunset: datetime | None
    moonrise: datetime | None
    moonset: datetime | None
    moon_phase: str | None

    @staticmethod
    def empty() -> SunTimes:
        return SunTimes(None, None, None, None, None)


@dataclass(frozen=True)
class Forecast:
    timezone: str
    current: Current
    hourly: tuple[HourPoint, ...]
    daily: tuple[DayPoint, ...]


@dataclass(frozen=True)
class Snapshot:
    latitude: float
    longitude: float
    place: str
    units: str
    timezone: str
    current: Current
    hourly: tuple[HourPoint, ...]
    daily: tuple[DayPoint, ...]
    sun: SunTimes
