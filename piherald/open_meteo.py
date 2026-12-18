from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from piherald.http_client import DataError, get_json
from piherald.models import Current, DayPoint, Forecast, HourPoint
from piherald.quota import take

_URL = "https://api.open-meteo.com/v1/forecast"
_DEFAULT_HOURS = 12
_DEFAULT_DAYS = 5
_API_DAYS = 16


def forecast_day_count(hours: int, days: int) -> int:
    """How many forecast days to request so both windows are covered.

    Hourly data starts at midnight, so a window that begins this evening
    needs one extra calendar day.
    """
    needed = (hours + 23) // 24 + 1
    return max(1, min(_API_DAYS, max(days, needed)))


def fetch_forecast(
    lat: float,
    lon: float,
    units: str,
    hours: int = _DEFAULT_HOURS,
    days: int = _DEFAULT_DAYS,
) -> Forecast:
    if units == "imperial":
        temperature_unit = "fahrenheit"
        precipitation_unit = "inch"
    else:
        temperature_unit = "celsius"
        precipitation_unit = "mm"
    take("weather")
    payload = get_json(
        _URL,
        {
            "latitude": f"{lat:.5f}",
            "longitude": f"{lon:.5f}",
            "timezone": "auto",
            "forecast_days": forecast_day_count(hours, days),
            "current": ",".join(
                [
                    "temperature_2m",
                    "relative_humidity_2m",
                    "apparent_temperature",
                    "weather_code",
                    "pressure_msl",
                ]
            ),
            "hourly": "temperature_2m,weather_code,precipitation_probability",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum",
            "temperature_unit": temperature_unit,
            "precipitation_unit": precipitation_unit,
        },
    )
    return parse_forecast(payload, hours, days)


def parse_forecast(payload: dict, hours: int = _DEFAULT_HOURS, days: int = _DEFAULT_DAYS) -> Forecast:
    try:
        timezone = str(payload.get("timezone") or "UTC")
        zone = ZoneInfo(timezone)
        current_raw = payload["current"]
        current = Current(
            temperature=float(current_raw["temperature_2m"]),
            apparent_temperature=_optional_float(current_raw.get("apparent_temperature")),
            humidity=float(current_raw["relative_humidity_2m"]),
            pressure_hpa=float(current_raw["pressure_msl"]),
            weather_code=int(current_raw["weather_code"]),
        )
        hourly = _hourly(payload["hourly"], zone, hours)
        daily = _daily(payload["daily"], days)
    except (KeyError, TypeError, ValueError) as exc:
        raise DataError("Weather data was incomplete.") from exc
    return Forecast(timezone=timezone, current=current, hourly=tuple(hourly), daily=tuple(daily))


def _hourly(block: dict, zone: ZoneInfo, hours: int) -> list[HourPoint]:
    times = block["time"]
    temps = _column(block, "temperature_2m", len(times))
    codes = _column(block, "weather_code", len(times))
    pops = _column(block, "precipitation_probability", len(times))
    points: list[HourPoint] = []
    for raw_time, temp, code, pop in zip(times, temps, codes, pops):
        moment = datetime.fromisoformat(str(raw_time))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=zone)
        if temp is None or code is None:
            continue
        points.append(
            HourPoint(
                time=moment,
                temperature=float(temp),
                weather_code=int(code),
                precip_probability=_optional_float(pop),
            )
        )
    now = datetime.now(zone).replace(minute=0, second=0, microsecond=0)
    upcoming = [point for point in points if point.time >= now]
    chosen = upcoming[:hours] if upcoming else points[-hours:]
    return chosen


def _daily(block: dict, count: int) -> list[DayPoint]:
    times = block["time"]
    codes = _column(block, "weather_code", len(times))
    highs = _column(block, "temperature_2m_max", len(times))
    lows = _column(block, "temperature_2m_min", len(times))
    precips = _column(block, "precipitation_sum", len(times))
    days: list[DayPoint] = []
    for raw_day, code, high, low, precip in zip(times, codes, highs, lows, precips):
        if code is None or high is None or low is None:
            continue
        days.append(
            DayPoint(
                date=datetime.fromisoformat(str(raw_day)).date(),
                weather_code=int(code),
                temp_max=float(high),
                temp_min=float(low),
                precip=_optional_float(precip),
            )
        )
        if len(days) == count:
            break
    return days


def _column(block: dict, key: str, count: int) -> list:
    values = list(block.get(key) or [])
    if len(values) < count:
        values.extend([None] * (count - len(values)))
    return values[:count]


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    return float(value)
