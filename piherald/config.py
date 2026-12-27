from __future__ import annotations

import re
from dataclasses import dataclass, field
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

# Shown when a row does not set stories. The basic plan allows up to MAX_STORIES.
DEFAULT_STORIES = 3
# The basic plan returns at most this many stories. A higher limit is rejected
# and that rejection still counts as a call.
MAX_STORIES = 25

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
    stories: int = DEFAULT_STORIES


@dataclass(frozen=True)
class NewsConfig:
    cache_hours: int = 12
    rows: tuple[NewsRow, ...] = ()


# 1 draws a class at the card size. A default is the size that class used before.
_SCALE_LOW = 0.1
_SCALE_HIGH = 8.0
_SCALE_DEFAULTS: dict[str, dict[str, float]] = {
    "current": {
        "place_scale": 1.5,
        "status_scale": 0.9,
        "value_scale": 3.2,
        "condition_scale": 1.3,
        "feels_scale": 0.95,
        "moon_scale": 0.95,
        "caption_scale": 1.0,
        "fact_scale": 1.05,
    },
    "hourly": {
        "title_scale": 1.0,
        "hour_scale": 1.0,
        "value_scale": 1.0,
        "precipitation_prob_scale": 1.0,
    },
    "daily": {
        "title_scale": 1.0,
        "day_scale": 1.15,
        "high_scale": 1.2,
        "low_scale": 1.0,
        "precip_scale": 0.9,
    },
    "plot": {
        "title_scale": 1.0,
        "value_scale": 0.85,
        "time_scale": 0.85,
    },
}


@dataclass(frozen=True)
class CurrentScales:
    """Font multipliers for the current-conditions card. 1 draws at ``size``.

    ``place`` is the place name. ``status`` is the status line.
    ``value`` is the large reading. It is the temperature today.
    ``condition`` is the weather name, such as "Clear".
    ``feels`` is the "Feels like" line. ``moon`` is the moon-phase line.
    ``caption`` names Sunrise, Sunset, Moonrise, Moonset, Pressure, and Humidity.
    ``fact`` is the time or number beside each caption.
    """

    place_scale: float = 1.5
    status_scale: float = 0.9
    value_scale: float = 3.2
    condition_scale: float = 1.3
    feels_scale: float = 0.95
    moon_scale: float = 0.95
    caption_scale: float = 1.0
    fact_scale: float = 1.05


@dataclass(frozen=True)
class HourlyScales:
    """Font multipliers for the next-hours card. 1 draws at ``size``.

    ``title`` is the heading, such as "Next 12 hours".
    ``hour`` is the column hour, "Now" or "14".
    ``value`` is the main reading on the hour. It is the temperature today.
    ``precipitation_prob`` is the chance of precipitation.
    """

    title_scale: float = 1.0
    hour_scale: float = 1.0
    value_scale: float = 1.0
    precipitation_prob_scale: float = 1.0


@dataclass(frozen=True)
class DailyScales:
    """Font multipliers for the next-days card. 1 draws at ``size``.

    ``title`` is the heading, such as "Next 5 days".
    ``day`` is the weekday. ``high`` and ``low`` are the temperatures.
    ``precip`` is the precipitation amount.
    """

    title_scale: float = 1.0
    day_scale: float = 1.15
    high_scale: float = 1.2
    low_scale: float = 1.0
    precip_scale: float = 0.9


@dataclass(frozen=True)
class PlotScales:
    """Font multipliers for a forecast plot. 1 draws at ``size``.

    ``title`` is the heading. ``value`` is the y-axis reading.
    ``time`` is the hour or day along the x axis.
    """

    title_scale: float = 1.0
    value_scale: float = 0.85
    time_scale: float = 0.85


@dataclass(frozen=True)
class CardFace:
    """Type on one card. ``size`` is pixels on a 1200px-tall screen."""

    font: str = _DEFAULT_FONT
    size: int = 16
    textcolor: tuple[float, float, float, float] = _DEFAULT_COLOR
    labelcolor: tuple[float, float, float, float] = (64 / 255, 224 / 255, 208 / 255, 1.0)
    background: int = 0
    background_opacity: float = 0.55
    scales: CurrentScales | HourlyScales | DailyScales | PlotScales = field(default_factory=HourlyScales)


@dataclass(frozen=True)
class PlotSpec:
    """One forecast plot. ``value`` is the y axis and ``step`` is the x axis.

    ``face.font`` and ``face.size`` come from the plot stanza. Omitted keys
    copy the matching forecast card.
    """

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
    background_set: str = "gnome-weather"
    icon_set: str = "kivy"


@dataclass(frozen=True)
class ApiSource:
    """One service the dashboard calls.

    ``provider`` selects the client. ``limit`` calls are allowed in
    ``time_limit`` seconds. An empty limit is not capped here.
    """

    role: str
    provider: str
    api_token: str
    limit: int | None = None
    time_limit: int | None = None
    time_limit_text: str = ""


@dataclass(frozen=True)
class ApiCatalog:
    """The five services. A new provider plugs into one of these roles."""

    news: ApiSource
    weather: ApiSource
    maps: ApiSource
    radar: ApiSource
    geocoding: ApiSource

    def get(self, role: str) -> ApiSource:
        return getattr(self, role)


@dataclass(frozen=True)
class AppConfig:
    latitude: float
    longitude: float
    units: str
    refresh_minutes: int
    sun_refresh_minutes: int
    apis: ApiCatalog
    news: NewsConfig
    cards: CardsConfig
    sleeptime: SleepWindow | None = None

    @property
    def mapbox_token(self) -> str:
        return self.apis.maps.api_token

    @property
    def locationiq_token(self) -> str:
        return self.apis.geocoding.api_token

    @property
    def thenews_token(self) -> str:
        return self.apis.news.api_token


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

    refresh_minutes = _minutes(raw.get("refresh_minutes", 10), "refresh_minutes")
    # Sunrise and moon times change slowly. They do not follow the forecast.
    sun_refresh_minutes = _minutes(raw.get("sun_refresh_minutes", 60), "sun_refresh_minutes")

    try:
        sleeptime = parse_sleeptime(raw.get("sleeptime"))
    except ValueError as exc:
        raise ConfigError(str(exc)) from None

    return AppConfig(
        latitude=latitude,
        longitude=longitude,
        units=units,
        refresh_minutes=refresh_minutes,
        sun_refresh_minutes=sun_refresh_minutes,
        apis=_apis(raw),
        news=_news(raw.get("news")),
        cards=_cards(_field(raw, "cards", None)),
        sleeptime=sleeptime,
    )


def _minutes(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ConfigError(f"{name} must be a whole number of minutes.")
    try:
        minutes = int(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a whole number of minutes.") from exc
    if not 1 <= minutes <= 24 * 60:
        raise ConfigError(f"{name} must be between 1 and 1440.")
    return minutes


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


# Only this provider is built for each role. Another name is rejected.
_PROVIDERS = {
    "news": {"thenewsapi": "thenewsapi"},
    "weather": {"open-meteo": "open-meteo", "openmeteo": "open-meteo"},
    "maps": {"mapbox": "mapbox"},
    "radar": {"rainviewer": "rainviewer"},
    "geocoding": {"locationiq": "locationiq"},
}
_API_FIELDS = {"provider", "apitoken", "api_token", "token", "limit", "timelimit", "time_limit"}
_TIME_LIMIT = re.compile(
    r"^(\d+)\s*(m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)$",
    re.IGNORECASE,
)
_MAX_WINDOW = 366 * 24 * 60 * 60


def _apis(raw: dict) -> ApiCatalog:
    legacy = _field(raw, "tokens", {}) or {}
    if not isinstance(legacy, dict):
        raise ConfigError("tokens must be a mapping.")
    return ApiCatalog(
        news=_api_source(
            raw, "News", "news", "thenewsapi", _legacy_token(legacy, "thenewsapi"), ("news",)
        ),
        weather=_api_source(raw, "Weather", "weather", "open-meteo", "", ("weather",)),
        maps=_api_source(
            raw, "Maps", "maps", "mapbox", _legacy_token(legacy, "mapbox"), ("maps",)
        ),
        radar=_api_source(
            raw, "RadarMaps", "radar", "rainviewer", "", ("radarmaps", "radar")
        ),
        geocoding=_api_source(
            raw,
            "Geocoding",
            "geocoding",
            "locationiq",
            _legacy_token(legacy, "locationiq"),
            ("geocoding",),
        ),
    )


def _legacy_token(tokens: dict, name: str) -> str:
    return _token(_field(tokens, name, ""))


def _api_source(
    raw: dict,
    label: str,
    role: str,
    default_provider: str,
    legacy_token: str,
    names: tuple[str, ...],
) -> ApiSource:
    block = _find_api(raw, label, names)
    if block is None:
        provider = default_provider
        token = legacy_token
        limit, window, window_text = None, None, ""
    else:
        provider = _provider(block, label, role, default_provider)
        token = _api_token(block, legacy_token)
        limit, window, window_text = _budget(block, label)
    return ApiSource(role, provider, token, limit, window, window_text)


def _find_api(raw: dict, label: str, names: tuple[str, ...]) -> dict | None:
    """The API block for one role. The lowercase ``news`` ticker list is not one."""
    wanted = set(names)
    found: dict | None = None
    seen = False
    for key, value in raw.items():
        folded = str(key).strip().casefold().replace("_", "").replace(" ", "")
        if folded not in wanted:
            continue
        # ``news:`` holds ticker rows. It is the API block only when it names one.
        if folded == "news" and str(key).strip() != "News":
            if not isinstance(value, dict) or not _is_api_block(value):
                continue
        if value is None:
            found = {}
            seen = True
            continue
        if not isinstance(value, dict):
            raise ConfigError(f"{label} must be a mapping.")
        found = value
        seen = True
    if not seen:
        return None
    return found


def _is_api_block(value: dict) -> bool:
    return any(str(key).strip().lower() in _API_FIELDS for key in value)


def _has(mapping: dict, name: str) -> bool:
    target = name.strip().lower()
    return any(str(key).strip().lower() == target for key in mapping)


def _provider(block: dict, label: str, role: str, default: str) -> str:
    if not _has(block, "provider"):
        return default
    raw = _field(block, "provider", "")
    if raw is None or str(raw).strip() == "":
        return default
    key = str(raw).strip().casefold().replace(" ", "").replace("_", "")
    known = _PROVIDERS[role]
    found = known.get(key)
    if found is None:
        raise ConfigError(f"{label} provider {str(raw).strip()!r} is not supported. Use {default}.")
    return found


def _api_token(block: dict, legacy: str) -> str:
    for name in ("apitoken", "api_token", "token"):
        if _has(block, name):
            return _token(_field(block, name, ""))
    return legacy


def _budget(block: dict, label: str) -> tuple[int | None, int | None, str]:
    has_limit = _has(block, "limit")
    has_time = _has(block, "timelimit") or _has(block, "time_limit")
    limit_raw = _field(block, "limit", None) if has_limit else None
    time_raw = _pick(block, ("timelimit", "time_limit"), None) if has_time else None
    limit_blank = limit_raw is None or limit_raw == ""
    time_blank = time_raw is None or time_raw == ""
    if limit_blank and time_blank:
        return None, None, ""
    if limit_blank or time_blank:
        raise ConfigError(f"{label} needs both Limit and TimeLimit, such as 25 and 1d.")
    limit = _whole(limit_raw, f"{label} Limit", 1, 1_000_000)
    seconds, text = _time_limit(time_raw, label)
    return limit, seconds, text


def _time_limit(value: object, label: str) -> tuple[int, str]:
    text = " ".join(str(value).strip().lower().split())
    match = _TIME_LIMIT.fullmatch(text)
    if match is None or isinstance(value, bool):
        raise ConfigError(f"{label} TimeLimit must look like 30m, 12h, or 1d.")
    count = int(match.group(1))
    unit = match.group(2)[0].lower()
    if unit == "m":
        seconds = count * 60
    elif unit == "h":
        seconds = count * 3600
    else:
        seconds = count * 86400
    if seconds < 60 or seconds > _MAX_WINDOW:
        raise ConfigError(f"{label} TimeLimit must be between 1m and 366d.")
    return seconds, f"{count}{unit}"


def _news(section: object) -> NewsConfig:
    if section is None:
        return NewsConfig()
    if not isinstance(section, dict):
        raise ConfigError("news must be a mapping.")
    cache_hours = _whole(_field(section, "cache_hours", 12), "news.cache_hours", 0, 168)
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
        _field(item, "stories", DEFAULT_STORIES),
        f"news row {index} stories",
        1,
        MAX_STORIES,
        f"{MAX_STORIES} is the basic-plan maximum. "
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
        if name in {"map", "maps", "background_set", "icon_set"}:
            continue
        if name in _CARD_KEYS:
            slot = _CARD_KEYS[name]
            if faces[slot] is not None:
                raise ConfigError(f"cards lists the {_slot_name(slot)} more than once.")
            block = _block(section, name)
            faces[slot] = _face_from(block, f"cards.{name}", CardFace(), slot)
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
        background_set=_background_set(section),
        icon_set=_icon_set(section),
    )


def _icon_set(section: dict) -> str:
    from piherald.icons import icon_set_name

    try:
        return icon_set_name(_field(section, "icon_set", None))
    except ValueError as exc:
        if str(exc) == "missing":
            name = str(_field(section, "icon_set", "")).strip()
            raise ConfigError(
                f"cards.icon_set {name!r} is not a directory under data/icons/."
            ) from None
        raise ConfigError(
            "cards.icon_set must be kivy, gw-flat, gw-v1, gw-v2, or gw-v3."
        ) from None


def _background_set(section: dict) -> str:
    from piherald.backgrounds import image_set_name

    try:
        return image_set_name(_field(section, "background_set", None))
    except ValueError as exc:
        if str(exc) == "missing":
            name = str(_field(section, "background_set", "")).strip()
            raise ConfigError(
                f"cards.background_set {name!r} is not a directory under data/backgrounds/."
            ) from None
        raise ConfigError("cards.background_set must be a directory name under data/backgrounds/.") from None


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


def _face_from(mapping: dict, name: str, fallback: CardFace, scale_for: str) -> CardFace:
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
    raw_background = _field(mapping, "background", None)
    if raw_background is None or raw_background == "":
        background = fallback.background
    else:
        background = _whole(
            raw_background,
            f"{name}.background",
            0,
            1,
            "0 keeps the flat card and 1 shows the weather photograph.",
        )
    raw_opacity = _field(mapping, "background_opacity", None)
    if raw_opacity is None or raw_opacity == "":
        background_opacity = fallback.background_opacity
    else:
        background_opacity = _bounded_float(
            raw_opacity,
            f"{name}.background_opacity",
            0.0,
            1.0,
            "0 hides the photograph and 1 shows it at full strength.",
        )
    text_scales = _text_scales(mapping, name, scale_for)
    return CardFace(
        font=font,
        size=size,
        textcolor=textcolor,
        labelcolor=labelcolor,
        background=background,
        background_opacity=background_opacity,
        scales=text_scales,
    )


def _text_scales(mapping: dict, name: str, kind: str) -> CurrentScales | HourlyScales | DailyScales | PlotScales:
    defaults = _SCALE_DEFAULTS[kind]
    allowed = set(defaults)
    known = {key for fields in _SCALE_DEFAULTS.values() for key in fields}
    for key in mapping:
        normalized = str(key).strip().lower()
        if normalized in known and normalized not in allowed:
            raise ConfigError(f"{name}.{normalized} is not a text class on this card.")
    values: dict[str, float] = {}
    for key, default in defaults.items():
        raw = _field(mapping, key, None)
        if raw is None or raw == "":
            values[key] = default
            continue
        values[key] = _bounded_float(
            raw,
            f"{name}.{key}",
            _SCALE_LOW,
            _SCALE_HIGH,
            "1 draws this text at size. Smaller shrinks it and larger enlarges it.",
        )
    if kind == "current":
        return CurrentScales(**values)
    if kind == "hourly":
        return HourlyScales(**values)
    if kind == "daily":
        return DailyScales(**values)
    return PlotScales(**values)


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
    face = _face_from(mapping, name, fallback, "plot")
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


def _bounded_float(
    value: object,
    name: str,
    low: float,
    high: float,
    note: str = "",
) -> float:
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
        detail = note or "0 is opaque and 1 is invisible."
        raise ConfigError(f"{name} must be between {low:g} and {high:g}. {detail}")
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
