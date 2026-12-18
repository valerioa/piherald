from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from piherald.paths import CONFIG_PATH
from piherald.plots import MAX_DAYS, MAX_HOURS
from piherald.sleep import SleepWindow, parse_sleeptime


class ConfigError(Exception):
    pass


# Used when a row does not name a color. The sample file's "white" is one option.
_DEFAULT_COLOR = (1.0, 1.0, 1.0, 1.0)
_DEFAULT_FONT = "Roboto"
_DEFAULT_SIZE = 20

_COLOR_NAMES = {
    "white": (1.0, 1.0, 1.0, 1.0),
    "black": (0.0, 0.0, 0.0, 1.0),
    "red": (1.0, 0.0, 0.0, 1.0),
    "green": (0.0, 0.502, 0.0, 1.0),
    "blue": (0.0, 0.0, 1.0, 1.0),
    "yellow": (1.0, 1.0, 0.0, 1.0),
    "orange": (1.0, 0.647, 0.0, 1.0),
    "purple": (0.502, 0.0, 0.502, 1.0),
    "gray": (0.502, 0.502, 0.502, 1.0),
    "grey": (0.502, 0.502, 0.502, 1.0),
    "silver": (0.753, 0.753, 0.753, 1.0),
    "maroon": (0.502, 0.0, 0.0, 1.0),
    "navy": (0.0, 0.0, 0.502, 1.0),
    "teal": (0.0, 0.502, 0.502, 1.0),
    "olive": (0.502, 0.502, 0.0, 1.0),
    "lime": (0.0, 1.0, 0.0, 1.0),
    "aqua": (0.0, 1.0, 1.0, 1.0),
    "cyan": (0.0, 1.0, 1.0, 1.0),
    "fuchsia": (1.0, 0.0, 1.0, 1.0),
    "magenta": (1.0, 0.0, 1.0, 1.0),
    "pink": (1.0, 0.753, 0.796, 1.0),
    "brown": (0.647, 0.165, 0.165, 1.0),
    "gold": (1.0, 0.843, 0.0, 1.0),
    # The card sample spells this "turquise". Both names are the same color.
    "turquoise": (64 / 255, 224 / 255, 208 / 255, 1.0),
    "turquise": (64 / 255, 224 / 255, 208 / 255, 1.0),
}

# The free plan returns at most this many stories. A higher limit is rejected
# and that rejection still uses one of the 25 calls allowed per day.
MAX_STORIES = 3

# 1.0 draws the map tile as served. Higher values lighten a dark style.
_DEFAULT_BRIGHTNESS = 1.0
# 0.72 was the previous radar opacity, so the old look is transparency 0.28.
_DEFAULT_RADAR_TRANSPARENCY = 0.28
_BRIGHTNESS_LOW = 0.4
_BRIGHTNESS_HIGH = 3.0


@dataclass(frozen=True)
class NewsRow:
    country: str
    locale: str
    language: str
    kind: str
    font: str = _DEFAULT_FONT
    size: int = _DEFAULT_SIZE
    color: tuple[float, float, float, float] = _DEFAULT_COLOR
    stories: int = MAX_STORIES


@dataclass(frozen=True)
class NewsConfig:
    cache_hours: int = 12
    rows: tuple[NewsRow, ...] = ()


@dataclass(frozen=True)
class CardFace:
    """Type on one card. ``size`` is pixels on a 1200px-tall screen."""

    font: str = _DEFAULT_FONT
    size: int = 16
    textcolor: tuple[float, float, float, float] = _DEFAULT_COLOR
    labelcolor: tuple[float, float, float, float] = (64 / 255, 224 / 255, 208 / 255, 1.0)


@dataclass(frozen=True)
class PlotSpec:
    """One forecast plot. ``value`` is the y axis and ``step`` is the x axis."""

    value: str
    step: int
    span: str
    face: CardFace


@dataclass(frozen=True)
class CardsConfig:
    """Missing faces keep the built-in card type. Missing plots are not shown."""

    current: CardFace | None = None
    hourly: CardFace | None = None
    daily: CardFace | None = None
    hourly_plot: PlotSpec | None = None
    daily_plot: PlotSpec | None = None
    hours: int = 12
    days: int = 5
    brightness: float = _DEFAULT_BRIGHTNESS
    radar_transparency: float = _DEFAULT_RADAR_TRANSPARENCY


@dataclass(frozen=True)
class AppConfig:
    latitude: float
    longitude: float
    units: str
    refresh_minutes: int
    mapbox_token: str
    locationiq_token: str
    tomorrow_token: str
    thenews_token: str
    news: NewsConfig
    cards: CardsConfig
    sleeptime: SleepWindow | None = None


def load_config(path: Path | None = None) -> AppConfig:
    path = Path(path) if path is not None else CONFIG_PATH
    if not path.is_file():
        raise ConfigError(
            f"Missing {path}. Copy config/config.example.yaml to config/config.yaml."
        )
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must be a mapping of settings.")

    location = raw.get("location") or {}
    if not isinstance(location, dict):
        raise ConfigError("location must be a mapping with latitude and longitude.")
    latitude = _number(location.get("latitude"), "latitude", -90, 90)
    longitude = _number(location.get("longitude"), "longitude", -180, 180)

    units = str(raw.get("units") or "metric").strip().lower()
    if units not in ("metric", "imperial"):
        raise ConfigError("units must be metric or imperial.")

    refresh = raw.get("refresh_minutes", 10)
    try:
        refresh_minutes = int(refresh)
    except (TypeError, ValueError) as exc:
        raise ConfigError("refresh_minutes must be a whole number of minutes.") from exc
    if not 1 <= refresh_minutes <= 24 * 60:
        raise ConfigError("refresh_minutes must be between 1 and 1440.")

    try:
        sleeptime = parse_sleeptime(raw.get("sleeptime"))
    except ValueError as exc:
        raise ConfigError(str(exc)) from None

    tokens = raw.get("tokens") or {}
    if not isinstance(tokens, dict):
        raise ConfigError("tokens must be a mapping.")

    return AppConfig(
        latitude=latitude,
        longitude=longitude,
        units=units,
        refresh_minutes=refresh_minutes,
        mapbox_token=_token(tokens.get("mapbox")),
        locationiq_token=_token(tokens.get("locationiq")),
        tomorrow_token=_token(tokens.get("tomorrow")),
        thenews_token=_token(tokens.get("thenewsapi")),
        news=_news(raw.get("news")),
        cards=_cards(_field(raw, "cards", None)),
        sleeptime=sleeptime,
    )


def _number(value: object, name: str, low: float, high: float) -> float:
    if value is None or value == "":
        raise ConfigError(f"{name} is missing from the config file.")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be a number.") from exc
    if not low <= number <= high:
        raise ConfigError(f"{name} must be between {low} and {high}.")
    return number


def _token(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _news(section: object) -> NewsConfig:
    if section is None:
        return NewsConfig()
    if not isinstance(section, dict):
        raise ConfigError("news must be a mapping.")
    cache_hours = _whole(_field(section, "cache_hours", 12), "news.cache_hours", 1, 168)
    rows_raw = _field(section, "rows", []) or []
    if not isinstance(rows_raw, list):
        raise ConfigError("news.rows must be a list.")
    rows = tuple(_news_row(item, index) for index, item in enumerate(rows_raw, start=1))
    nrows = _field(section, "nrows", None)
    if nrows is not None:
        count = _whole(nrows, "news.nrows", 0, 50)
        if count > len(rows):
            raise ConfigError(f"news.nrows is {count}, but only {len(rows)} rows are listed.")
        rows = rows[:count]
    return NewsConfig(cache_hours=cache_hours, rows=rows)


def _news_row(item: object, index: int) -> NewsRow:
    from piherald.news import language_code, locale_code

    if not isinstance(item, dict):
        raise ConfigError(f"news row {index} must be a mapping.")
    country = str(_field(item, "country", "") or "").strip()
    language = str(_field(item, "language", "") or "").strip()
    if not country:
        raise ConfigError(f"news row {index} needs a country.")
    if not language:
        raise ConfigError(f"news row {index} needs a language.")
    try:
        locale = locale_code(country)
    except ValueError:
        raise ConfigError(f"news row {index} has an unknown country {country!r}.") from None
    try:
        language_id = language_code(language)
    except ValueError:
        raise ConfigError(f"news row {index} has an unknown language {language!r}.") from None
    kind = str(_field(item, "class", "top") or "top").strip().lower()
    if kind not in ("top", "all"):
        raise ConfigError(f"news row {index} class must be top or all.")
    font = str(_field(item, "font", _DEFAULT_FONT) or _DEFAULT_FONT).strip() or _DEFAULT_FONT
    size_value = _field(item, "size", _DEFAULT_SIZE)
    size = _whole(size_value, f"news row {index} size", 8, 96)
    color = _color(_field(item, "color", None), f"news row {index} color")
    stories = _whole(
        _field(item, "stories", MAX_STORIES),
        f"news row {index} stories",
        1,
        MAX_STORIES,
        f"{MAX_STORIES} is the free-plan maximum. "
        "A higher limit is rejected and still counts as a call.",
    )
    return NewsRow(
        country=country,
        locale=locale,
        language=language_id,
        kind=kind,
        font=font,
        size=size,
        color=color,
        stories=stories,
    )


_PLOT_VALUES = {
    "temperature": "temperature",
    "temp": "temperature",
    "precipitation": "precipitation",
    "precip": "precipitation",
    "rain": "precipitation",
    "precip_probability": "precip_probability",
    "precipitation_probability": "precip_probability",
    "probability": "precip_probability",
    "pop": "precip_probability",
    "chance": "precip_probability",
}

_CARD_KEYS = {
    "current": "current",
    "nexthours": "hourly",
    "12hours": "hourly",
    "12hour": "hourly",
    "hourly": "hourly",
    "nextdays": "daily",
    "5days": "daily",
    "5day": "daily",
    "daily": "daily",
}

_PLOT_KEYS = {
    "nexthours_plot": "hourly",
    "12hours_plot": "hourly",
    "12hour_plot": "hourly",
    "hourly_plot": "hourly",
    "nextdays_plot": "daily",
    "5days_plot": "daily",
    "5day_plot": "daily",
    "daily_plot": "daily",
}


def _cards(section: object) -> CardsConfig:
    if section is None:
        return CardsConfig()
    if not isinstance(section, dict):
        raise ConfigError("cards must be a mapping.")
    faces: dict[str, CardFace | None] = {"current": None, "hourly": None, "daily": None}
    plots: dict[str, PlotSpec | None] = {"hourly": None, "daily": None}
    for key in section:
        name = str(key).strip().lower()
        if name in {"map", "maps"}:
            continue
        if name in _CARD_KEYS:
            slot = _CARD_KEYS[name]
            if faces[slot] is not None:
                raise ConfigError(f"cards lists the {_slot_name(slot)} more than once.")
            block = _block(section, name)
            faces[slot] = _face_from(block, f"cards.{name}", CardFace())
            continue
        if name in _PLOT_KEYS:
            slot = _PLOT_KEYS[name]
            if plots[slot] is not None:
                raise ConfigError(f"cards lists the {_slot_name(slot)} plot more than once.")
            block = _block(section, name)
            plots[slot] = _plot(block, f"cards.{name}", "hour" if slot == "hourly" else "day", faces[slot])
            continue
        raise ConfigError(f"cards has an unknown entry {key!r}.")
    # A plot listed before its card still inherits that card's type.
    for key in section:
        name = str(key).strip().lower()
        if name not in _PLOT_KEYS:
            continue
        slot = _PLOT_KEYS[name]
        sibling = faces[slot]
        if sibling is None or plots[slot] is None:
            continue
        block = _block(section, name)
        plots[slot] = _plot(block, f"cards.{name}", plots[slot].span, sibling)
    hours = _window_count(section, "hourly")
    day_count = _window_count(section, "daily")
    _check_step(plots["hourly"], hours, "hour")
    _check_step(plots["daily"], day_count, "day")
    brightness, transparency = _map_style(_map_block(section))
    return CardsConfig(
        current=faces["current"],
        hourly=faces["hourly"],
        daily=faces["daily"],
        hourly_plot=plots["hourly"],
        daily_plot=plots["daily"],
        hours=hours,
        days=day_count,
        brightness=brightness,
        radar_transparency=transparency,
    )


def _map_block(section: dict) -> dict | None:
    for key in section:
        name = str(key).strip().lower()
        if name in {"map", "maps"}:
            return _block(section, name)
    return None


def _slot_name(slot: str) -> str:
    if slot == "hourly":
        return "nexthours card"
    if slot == "daily":
        return "nextdays card"
    return "current card"


def _window_count(section: dict, slot: str) -> int:
    """Hours or days shared by a forecast card and its plot."""
    field = "hours" if slot == "hourly" else "days"
    high = MAX_HOURS if slot == "hourly" else MAX_DAYS
    default = 12 if slot == "hourly" else 5
    names = {name for name, mapped in {**_CARD_KEYS, **_PLOT_KEYS}.items() if mapped == slot}
    found: list[int] = []
    for key in section:
        name = str(key).strip().lower()
        if name not in names:
            continue
        raw = _field(_block(section, name), field, None)
        if raw is None or raw == "":
            continue
        found.append(_whole(raw, f"cards.{name} {field}", 1, high))
    if not found:
        return default
    if any(item != found[0] for item in found):
        raise ConfigError(f"cards sets {field} more than once and the values do not match.")
    return found[0]


def _check_step(plot: PlotSpec | None, count: int, unit: str) -> None:
    if plot is None or plot.step <= count:
        return
    word = unit if plot.step == 1 else f"{unit}s"
    raise ConfigError(
        f"The {unit} plot steps by {plot.step} {word}, but only {count} {unit}s are shown."
    )


def _block(section: dict, key: str) -> dict:
    value = _field(section, key, None)
    if isinstance(value, list):
        if len(value) == 1 and isinstance(value[0], dict):
            return value[0]
        raise ConfigError(f"cards.{key} must be a mapping.")
    if isinstance(value, dict):
        return value
    raise ConfigError(f"cards.{key} must be a mapping.")


def _face_from(mapping: dict, name: str, fallback: CardFace) -> CardFace:
    font_value = _field(mapping, "font", None)
    if font_value is None or str(font_value).strip() == "":
        font = fallback.font
    else:
        font = str(font_value).strip()
    size_value = _field(mapping, "size", None)
    size = fallback.size if size_value is None else _whole(size_value, f"{name}.size", 8, 96)
    text_value = _field(mapping, "textcolor", None)
    if text_value is None or text_value == "":
        textcolor = fallback.textcolor
    else:
        textcolor = _color(text_value, f"{name}.textcolor")
    label_value = _field(mapping, "labelcolor", None)
    if label_value is None or label_value == "":
        labelcolor = fallback.labelcolor
    else:
        labelcolor = _color(label_value, f"{name}.labelcolor")
    return CardFace(font=font, size=size, textcolor=textcolor, labelcolor=labelcolor)


def _plot(mapping: dict, name: str, span: str, sibling: CardFace | None) -> PlotSpec:
    from piherald.plots import parse_frequency

    raw_value = _field(mapping, "value", None)
    if raw_value is None or str(raw_value).strip() == "":
        raise ConfigError(f"{name} needs a value for the y axis.")
    value = _PLOT_VALUES.get(str(raw_value).strip().lower())
    if value is None:
        raise ConfigError(f"{name} value must be temperature, precipitation, or precip_probability.")
    if span == "day" and value == "precip_probability":
        raise ConfigError(f"{name} cannot plot chance of rain. Use precipitation for the 5-day amount.")
    default_frequency = "1h" if span == "hour" else "1d"
    raw_frequency = _field(mapping, "frequency", default_frequency)
    if raw_frequency is None or str(raw_frequency).strip() == "":
        raw_frequency = default_frequency
    try:
        step = parse_frequency(str(raw_frequency), span)
    except ValueError:
        if span == "hour":
            raise ConfigError(f"{name} frequency must be a number of hours, like 1h or 2h.") from None
        raise ConfigError(f"{name} frequency must be a number of days, like 1d.") from None
    fallback = sibling if sibling is not None else CardFace(size=14)
    face = _face_from(mapping, name, fallback)
    return PlotSpec(value=value, step=step, span=span, face=face)


def _map_style(mapping: dict | None) -> tuple[float, float]:
    if mapping is None:
        return (_DEFAULT_BRIGHTNESS, _DEFAULT_RADAR_TRANSPARENCY)
    raw_brightness = _pick(mapping, ("brightness", "terrain_brightness", "terrain_brightnewss"), None)
    if raw_brightness is None:
        brightness = _DEFAULT_BRIGHTNESS
    else:
        brightness = _bounded_float(
            raw_brightness,
            "cards.map brightness",
            _BRIGHTNESS_LOW,
            _BRIGHTNESS_HIGH,
        )
    raw_transparency = _field(mapping, "radar_transparency", None)
    if raw_transparency is None:
        transparency = _DEFAULT_RADAR_TRANSPARENCY
    else:
        transparency = _bounded_float(raw_transparency, "cards.map radar_transparency", 0.0, 1.0)
    return (brightness, transparency)


def _pick(mapping: dict, names: tuple[str, ...], default: object) -> object:
    for name in names:
        for key, value in mapping.items():
            if str(key).strip().lower() == name:
                return value
    return default


def _bounded_float(value: object, name: str, low: float, high: float) -> float:
    if isinstance(value, bool):
        raise ConfigError(f"{name} must be a number from {low:g} to {high:g}.")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be a number from {low:g} to {high:g}.") from exc
    if not low <= number <= high:
        if "brightness" in name:
            raise ConfigError(
                f"{name} must be between {low:g} and {high:g}. "
                "1 is the map tile as served, and higher values lighten it."
            )
        raise ConfigError(f"{name} must be between {low:g} and {high:g}. 0 is opaque and 1 is invisible.")
    return number


def _field(mapping: dict, name: str, default: object) -> object:
    for key, value in mapping.items():
        if str(key).strip().lower() == name:
            return value
    return default


def _whole(value: object, name: str, low: int, high: int, reason: str = "") -> int:
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        raise ConfigError(f"{name} must be a whole number.")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be a whole number.") from exc
    if not low <= number <= high:
        message = f"{name} must be between {low} and {high}."
        if reason:
            message = f"{message} {reason}"
        raise ConfigError(message)
    return number


def _color(value: object, label: str) -> tuple[float, float, float, float]:
    if value is None or value == "":
        return _DEFAULT_COLOR
    if isinstance(value, (list, tuple)) and len(value) in (3, 4):
        try:
            channels = [float(item) for item in value]
        except (TypeError, ValueError) as exc:
            raise ConfigError(f'{label} must be a name like white or a hex color like "#F1F5F9".') from exc
        if any(item < 0 or item > 255 for item in channels):
            raise ConfigError(f'{label} must be a name like white or a hex color like "#F1F5F9".')
        if any(item > 1 for item in channels):
            channels = [item / 255 for item in channels]
        if len(channels) == 3:
            channels.append(1.0)
        return (channels[0], channels[1], channels[2], channels[3])
    text = str(value).strip()
    named = _COLOR_NAMES.get(text.lower())
    if named is not None:
        return named
    if text.startswith("#"):
        hexpart = text[1:]
        if len(hexpart) == 3:
            hexpart = "".join(character * 2 for character in hexpart)
        if len(hexpart) == 6:
            hexpart += "ff"
        if len(hexpart) == 8 and all(character in "0123456789abcdefABCDEF" for character in hexpart):
            channels = [int(hexpart[index:index + 2], 16) / 255 for index in (0, 2, 4, 6)]
            return (channels[0], channels[1], channels[2], channels[3])
    raise ConfigError(f'{label} must be a name like white or a hex color like "#F1F5F9".')
