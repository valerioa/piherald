"""Web Mercator tile math. World +y points south. Screen +y points up."""

from __future__ import annotations

import math

TILE_SIZE = 256
MAX_LAT = 85.0511287798


def clamp_lat(lat: float) -> float:
    return max(-MAX_LAT, min(MAX_LAT, lat))


def wrap_lon(lon: float) -> float:
    return (lon + 180.0) % 360.0 - 180.0


def world_pixel(lat: float, lon: float, zoom: int, tile: int = TILE_SIZE) -> tuple[float, float]:
    lat = clamp_lat(lat)
    lon = wrap_lon(lon)
    span = (2 ** zoom) * tile
    x = (lon + 180.0) / 360.0 * span
    lat_rad = math.radians(lat)
    y = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * span
    return x, y


def pixel_to_latlon(x: float, y: float, zoom: int, tile: int = TILE_SIZE) -> tuple[float, float]:
    span = (2 ** zoom) * tile
    x = x % span
    y = max(0.0, min(span, y))
    lon = x / span * 360.0 - 180.0
    merc = math.pi * (1.0 - 2.0 * y / span)
    lat = math.degrees(math.atan(math.sinh(merc)))
    return lat, lon


def pan_world(cx: float, cy: float, dx_finger: float, dy_finger: float) -> tuple[float, float]:
    """Move the world-pixel center so the map follows the finger.

    ``dx_finger`` and ``dy_finger`` are in Kivy window pixels, where +y is up.
    """
    return cx - dx_finger, cy + dy_finger


def view_origin(
    lat: float,
    lon: float,
    zoom: int,
    width: float,
    height: float,
    tile: int = TILE_SIZE,
) -> tuple[float, float]:
    """World pixel at the top-left of a view centered on lat/lon."""
    cx, cy = world_pixel(lat, lon, zoom, tile)
    return cx - width / 2.0, cy - height / 2.0


def visible_tile_range(
    left: float,
    top: float,
    width: float,
    height: float,
    tile: int = TILE_SIZE,
) -> tuple[int, int, int, int]:
    """Inclusive tile index bounds. ``top`` is the north edge in world pixels."""
    epsilon = 1e-6
    x0 = math.floor(left / tile)
    x1 = math.floor((left + max(width - epsilon, 0.0)) / tile)
    y0 = math.floor(top / tile)
    y1 = math.floor((top + max(height - epsilon, 0.0)) / tile)
    return x0, x1, y0, y1


def tile_screen_position(
    tx: int,
    ty: int,
    left: float,
    top: float,
    view_height: float,
    tile: int = TILE_SIZE,
) -> tuple[float, float]:
    """Bottom-left of a tile in view-local pixels, with +y up."""
    sx, sy, _size = tile_screen_box(tx, ty, left, top, view_height, 1, tile)
    return sx, sy


def tile_screen_box(
    tx: int,
    ty: int,
    left: float,
    top: float,
    view_height: float,
    scale: int = 1,
    tile: int = TILE_SIZE,
) -> tuple[float, float, int]:
    """Bottom-left and drawn size of a tile that covers ``scale`` map pixels per tile pixel.

    ``left`` and ``top`` stay in map-zoom world pixels. ``scale`` is 1 for a native
    tile and ``2 ** (map_zoom - radar_zoom)`` when a coarser radar tile is stretched
    to the current map zoom.
    """
    size = tile * scale
    sx = tx * size - left
    sy = view_height - ((ty + 1) * size - top)
    return sx, sy, size
