"""Weather icon files under data/icons/.

``kivy`` is drawn by the app. ``gw-flat``, ``gw-v1``, ``gw-v2``, and ``gw-v3``
are the icon directories. Versioned sets have a light and a dark drawing of
each file; the light drawing is the full-color one shown on the cards.

Night selects the night file when the set has one. The caller decides which
moments are night. A condition with no night file keeps its day file.
"""

from __future__ import annotations

import logging
from pathlib import Path

from piherald.paths import CACHE_DIR, ROOT

logger = logging.getLogger("piherald.icons")

ICON_SETS = ("kivy", "gw-flat", "gw-v1", "gw-v2", "gw-v3")
_FILE_SETS = frozenset(ICON_SETS[1:])
# Full-color drawings. The dark drawings are a lighter tint of the same art.
_THEME = "light"
_RASTER_PX = 256

# Day candidates, then night candidates. The first file that exists wins.
_CONDITIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "clear": (("clear_day.svg",), ("clear_night.svg",)),
    "mostly_clear": (
        ("mostly_clear_day.svg", "partly_cloudy_day.svg"),
        ("mostly_clear_night.svg", "partly_cloudy_night.svg"),
    ),
    "partly_cloudy": (("partly_cloudy_day.svg",), ("partly_cloudy_night.svg",)),
    "cloudy": (("cloudy.svg",), ("cloudy.svg",)),
    "fog": (
        ("haze_fog_dust_smoke.svg", "haze_fog.svg"),
        ("haze_fog_dust_smoke.svg", "haze_fog.svg"),
    ),
    "drizzle": (("drizzle.svg",), ("drizzle.svg",)),
    "light_rain": (
        ("scattered_showers_day.svg", "scattered_rain_showers_day.svg", "drizzle.svg"),
        ("scattered_showers_night.svg", "scattered_rain_showers_night.svg", "drizzle.svg"),
    ),
    "rain": (
        ("showers_rain.svg", "rain_showers.svg", "heavy_rain.svg"),
        ("showers_rain.svg", "rain_showers.svg", "heavy_rain.svg"),
    ),
    "heavy_rain": (("heavy_rain.svg",), ("heavy_rain.svg",)),
    "icy": (("icy.svg", "sleet_hail.svg"), ("icy.svg", "sleet_hail.svg")),
    "sleet": (
        ("sleet_hail.svg", "mixed_rain_hail_sleet.svg", "mixed_rain_hail_rain_sleet.svg", "icy.svg"),
        ("sleet_hail.svg", "mixed_rain_hail_sleet.svg", "mixed_rain_hail_rain_sleet.svg", "icy.svg"),
    ),
    "flurries": (("flurries.svg",), ("flurries.svg",)),
    "snow": (
        ("showers_snow.svg", "snow_showers.svg", "scattered_snow_showers_day.svg", "flurries.svg"),
        ("showers_snow.svg", "snow_showers.svg", "scattered_snow_showers_night.svg", "flurries.svg"),
    ),
    "heavy_snow": (("heavy_snow.svg",), ("heavy_snow.svg",)),
    "snow_showers": (
        ("scattered_snow_showers_day.svg", "showers_snow.svg", "snow_showers.svg"),
        ("scattered_snow_showers_night.svg", "showers_snow.svg", "snow_showers.svg"),
    ),
    "thunderstorm": (
        (
            "isolated_scattered_thunderstorms_day.svg",
            "thunderstorms_day.svg",
            "thunderstorms.svg",
            "isolated_thunderstorms.svg",
        ),
        (
            "isolated_scattered_thunderstorms_night.svg",
            "thunderstorms_night.svg",
            "thunderstorms.svg",
            "isolated_thunderstorms.svg",
        ),
    ),
    "strong_thunderstorm": (
        ("strong_thunderstorms.svg", "thunderstorms.svg"),
        ("strong_thunderstorms.svg", "thunderstorms.svg"),
    ),
}

# Open-Meteo WMO codes. Unknown codes use the cloudy icon.
_CODE_CONDITION = {
    0: "clear",
    1: "mostly_clear",
    2: "partly_cloudy",
    3: "cloudy",
    45: "fog",
    48: "fog",
    51: "drizzle",
    53: "drizzle",
    55: "drizzle",
    56: "icy",
    57: "icy",
    61: "light_rain",
    63: "rain",
    65: "heavy_rain",
    66: "icy",
    67: "sleet",
    71: "flurries",
    73: "snow",
    75: "heavy_snow",
    77: "flurries",
    80: "light_rain",
    81: "rain",
    82: "heavy_rain",
    85: "snow_showers",
    86: "heavy_snow",
    95: "thunderstorm",
    96: "strong_thunderstorm",
    99: "strong_thunderstorm",
}


def icon_set_name(value: object) -> str:
    """Return a known icon set. An empty value keeps the drawn kivy icons."""
    if value is None or str(value).strip() == "":
        return "kivy"
    if not isinstance(value, str):
        raise ValueError("form")
    name = value.strip().lower()
    if name not in ICON_SETS:
        raise ValueError("unknown")
    if name != "kivy" and not _folder(name).is_dir():
        raise ValueError("missing")
    return name


def icon_svg(icon_set: str, code: int, night: bool) -> Path | None:
    """SVG for one condition. ``None`` when the set is drawn by the app."""
    if icon_set not in _FILE_SETS:
        return None
    folder = _folder(icon_set)
    condition = _CODE_CONDITION.get(int(code), "cloudy")
    day_names, night_names = _CONDITIONS[condition]
    day = _first(folder, day_names) or _first(folder, _CONDITIONS["cloudy"][0])
    if day is None:
        return None
    chosen = _first(folder, night_names) if night else day
    return folder / (chosen or day)


def icon_png(icon_set: str, code: int, night: bool) -> Path | None:
    """Cached PNG for a file icon. ``None`` when the set is drawn, or the draw fails."""
    svg = icon_svg(icon_set, code, night)
    if svg is None:
        return None
    dest = CACHE_DIR / "icons" / svg.relative_to(ROOT / "data" / "icons").with_suffix(".png")
    if dest.is_file() and dest.stat().st_mtime >= svg.stat().st_mtime:
        return dest
    try:
        rasterize_svg(svg, dest)
    except Exception:
        logger.exception("Could not draw %s", svg)
        return None
    return dest


def rasterize_svg(svg: Path, dest: Path) -> None:
    """Draw one SVG to a PNG. Flat icons use ``48.0dip`` units, which Cairo rejects."""
    import cairosvg

    text = svg.read_text(encoding="utf-8").replace("48.0dip", "48")
    dest.parent.mkdir(parents=True, exist_ok=True)
    cairosvg.svg2png(
        bytestring=text.encode("utf-8"),
        write_to=str(dest),
        output_width=_RASTER_PX,
        output_height=_RASTER_PX,
    )


def _folder(icon_set: str) -> Path:
    root = ROOT / "data" / "icons" / icon_set
    if icon_set == "gw-flat":
        return root
    return root / _THEME


def _first(folder: Path, names: tuple[str, ...]) -> str | None:
    for name in names:
        if (folder / name).is_file():
            return name
    return None
