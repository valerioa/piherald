"""Slippy map: Mapbox base tiles, RainViewer radar, one-finger pan, pinch zoom."""

from __future__ import annotations

import logging
import math
import shutil
import threading
import time

from kivy.clock import Clock
from kivy.core.image import Image as CoreImage
from kivy.graphics import Color, Rectangle, RenderContext, ScissorPop, ScissorPush
from kivy.properties import NumericProperty, StringProperty
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.relativelayout import RelativeLayout
from kivy.uix.widget import Widget

from piherald.http_client import DataError
from piherald.geo import (
    TILE_SIZE,
    clamp_lat,
    pan_world,
    pixel_to_latlon,
    tile_screen_box,
    tile_screen_position,
    view_origin,
    visible_tile_range,
    world_pixel,
    wrap_lon,
)
from piherald.paths import CACHE_DIR
from piherald.radar import RadarCatalog
from piherald.tiles import TileFetcher, frame_id, mapbox_tile_url, radar_tile_url, tile_cache_path

logger = logging.getLogger("piherald.map")

MIN_ZOOM = 4
MAX_ZOOM = 14
# RainViewer returns a "Zoom Level Not Supported" tile above this.
RADAR_MAX_ZOOM = 7
PAN_COMMIT_PX = 12
PINCH_IN = 1.22
PINCH_OUT = 0.82

# Vertex colors are clamped on GLES, so a dark Mapbox style is lightened here.
_TILE_FS = """
$HEADER$
uniform float brightness;

void main(void) {
    vec4 color = frag_color * texture2D(texture0, tex_coord0);
    color.rgb *= brightness;
    gl_FragColor = color;
}
"""


class TileSprite(Widget):
    """One map tile. ``brightness`` above 1 lightens the texture."""

    def __init__(self, **kwargs):
        self.canvas = RenderContext(
            use_parent_projection=True,
            use_parent_modelview=True,
            use_parent_frag_modelview=True,
        )
        super().__init__(**kwargs)
        self._source = ""
        self._rgb = 1.0
        self._alpha = 0.0
        try:
            self.canvas.shader.fs = _TILE_FS
        except Exception:
            logger.warning("Map brightness shader is unavailable.")
        with self.canvas:
            self._color = Color(1, 1, 1, 0)
            self._rect = Rectangle(pos=self.pos, size=self.size)
        self.canvas["brightness"] = 1.0
        self.bind(pos=self._geom, size=self._geom)

    def _geom(self, *_args) -> None:
        self._rect.pos = self.pos
        self._rect.size = self.size

    @property
    def loaded(self) -> bool:
        return self._rect.texture is not None

    def set_tone(self, rgb: float, alpha: float) -> None:
        self._rgb = rgb
        self._alpha = alpha
        shown = alpha if self.loaded else 0.0
        self._color.rgba = (1.0, 1.0, 1.0, shown)
        self.canvas["brightness"] = float(rgb)

    def show_file(self, path: str, rgb: float, alpha: float) -> None:
        if path and path != self._source:
            try:
                texture = CoreImage(path).texture
            except Exception:
                logger.warning("Could not open a map tile")
                return
            self._source = path
            self._rect.texture = texture
        self.set_tone(rgb, alpha)


class MapWidget(FloatLayout):
    latitude = NumericProperty(0.0)
    longitude = NumericProperty(0.0)
    zoom = NumericProperty(8)
    notice = StringProperty("")

    def __init__(self, **kwargs):
        self.token = ""
        self.brightness = 1.0
        self.radar_opacity = 0.72
        self._images: dict[tuple, TileSprite] = {}
        self._sync_scheduled = False
        self._points: dict[int, tuple[float, float]] = {}
        self._origin: tuple[float, float] | None = None
        self._travel = 0.0
        self._pinch_dist: float | None = None
        self._radar = RadarCatalog()
        self._radar_prefix: str | None = None
        self._radar_loading = False
        self._fetcher = TileFetcher()
        self._retry_scheduled = False
        self._last_frame = ""
        self._radar_backoff = 0.0
        self._paused = False
        super().__init__(**kwargs)
        self.register_event_type("on_location_commit")
        self.base_layer = RelativeLayout(size_hint=(1, 1), pos_hint={"x": 0, "y": 0})
        self.radar_layer = RelativeLayout(size_hint=(1, 1), pos_hint={"x": 0, "y": 0})
        self.add_widget(self.base_layer)
        self.add_widget(self.radar_layer)
        with self.canvas.before:
            Color(*_map_bg())
            self._bg = Rectangle(pos=self.pos, size=self.size)
            # Tiles hang off the edge while panning. A scissor keeps them in
            # the card, including when the card is drawn into the still frame.
            # The Pi's framebuffer objects do not give Kivy a working stencil.
            self._clip = ScissorPush(pos=(0, 0), size=(1, 1))
        with self.canvas.after:
            ScissorPop()
        self.bind(pos=self._sync_clip, size=self._on_size)
        self.bind(latitude=self._request_sync, longitude=self._request_sync, zoom=self._request_sync)
        self._sync_clip()

    def on_location_commit(self, lat: float, lon: float) -> None:
        """Default handler. The app binds its own."""

    def zoom_by(self, steps: int) -> None:
        new_zoom = max(MIN_ZOOM, min(MAX_ZOOM, int(self.zoom) + int(steps)))
        if new_zoom != int(self.zoom):
            self.zoom = new_zoom

    def set_style(self, brightness: float, radar_opacity: float) -> None:
        """Lighten base tiles and set how solid the radar overlay is."""
        self.brightness = brightness
        self.radar_opacity = radar_opacity
        for key, sprite in self._images.items():
            rgb, alpha = self._tone(key)
            sprite.set_tone(rgb, alpha if sprite.loaded else 0.0)

    def _tone(self, key: tuple) -> tuple[float, float]:
        if key[0] == "radar":
            return (1.0, self.radar_opacity)
        return (self.brightness, 1.0)

    def on_touch_down(self, touch):
        if super().on_touch_down(touch):
            return True
        if not self.collide_point(*touch.pos):
            return False
        if touch.is_mouse_scrolling:
            self.zoom_by(1 if touch.button == "scrollup" else -1)
            return True
        touch.grab(self)
        self._points[touch.uid] = (touch.x, touch.y)
        if len(self._points) == 1:
            self._origin = (self.latitude, self.longitude)
            self._travel = 0.0
            self._pinch_dist = None
        elif len(self._points) >= 2:
            self._pinch_dist = self._finger_distance()
        return True

    def on_touch_move(self, touch):
        if touch.uid not in self._points:
            return super().on_touch_move(touch)
        previous = self._points[touch.uid]
        self._points[touch.uid] = (touch.x, touch.y)
        if len(self._points) == 1:
            dx = touch.x - previous[0]
            dy = touch.y - previous[1]
            self._travel += math.hypot(dx, dy)
            self._pan_pixels(dx, dy)
        else:
            distance = self._finger_distance()
            if self._pinch_dist and distance > 0:
                ratio = distance / self._pinch_dist
                if ratio >= PINCH_IN:
                    self.zoom_by(1)
                    self._pinch_dist = distance
                elif ratio <= PINCH_OUT:
                    self.zoom_by(-1)
                    self._pinch_dist = distance
        return True

    def on_touch_up(self, touch):
        tracked = touch.uid in self._points or touch.grab_current is self
        if not tracked:
            return super().on_touch_up(touch)
        self._points.pop(touch.uid, None)
        if touch.grab_current is self:
            touch.ungrab(self)
        if not self._points:
            if self._travel >= PAN_COMMIT_PX:
                self.dispatch("on_location_commit", self.latitude, self.longitude)
            elif self._travel > 0 and self._origin is not None:
                self.latitude, self.longitude = self._origin
            self._travel = 0.0
            self._origin = None
            self._pinch_dist = None
        elif len(self._points) == 1:
            self._pinch_dist = None
        return True

    def _pan_pixels(self, dx: float, dy: float) -> None:
        zoom = int(self.zoom)
        cx, cy = world_pixel(self.latitude, self.longitude, zoom)
        cx, cy = pan_world(cx, cy, dx, dy)
        lat, lon = pixel_to_latlon(cx, cy, zoom)
        self.latitude = clamp_lat(lat)
        self.longitude = wrap_lon(lon)

    def _finger_distance(self) -> float:
        points = list(self._points.values())
        if len(points) < 2:
            return 0.0
        (x1, y1), (x2, y2) = points[0], points[1]
        return math.hypot(x2 - x1, y2 - y1)

    def _on_size(self, *_args) -> None:
        self._sync_clip()
        self._request_sync()

    def _sync_clip(self, *_args) -> None:
        self._bg.pos = self.pos
        self._bg.size = self.size
        x, y = self.to_window(self.x, self.y)
        self._clip.pos = (int(round(x)), int(round(y)))
        self._clip.size = (
            max(0, int(round(self.width))),
            max(0, int(round(self.height))),
        )

    def set_network_paused(self, paused: bool) -> None:
        """Stop map and radar downloads. Cached tiles stay where they are."""
        self._paused = bool(paused)
        if not self._paused:
            self._request_sync()
            return
        self._sync_scheduled = False
        Clock.unschedule(self._sync_once)
        self._retry_scheduled = False
        Clock.unschedule(self._retry_tiles)

    def _request_sync(self, *_args) -> None:
        if self._paused or self._sync_scheduled:
            return
        self._sync_scheduled = True
        Clock.schedule_once(self._sync_once, 0)

    def _sync_once(self, _dt) -> None:
        self._sync_scheduled = False
        self._sync()

    def _sync(self) -> None:
        if self._paused or self.width < 2 or self.height < 2:
            return
        zoom = int(self.zoom)
        self._ensure_radar()
        left, top = view_origin(self.latitude, self.longitude, zoom, self.width, self.height)
        x0, x1, y0, y1 = visible_tile_range(left, top, self.width, self.height)
        n = 1 << zoom
        needed: set[tuple] = set()
        prefix = self._radar_prefix
        radar_frame = frame_id(prefix) if prefix else ""
        if radar_frame and radar_frame != self._last_frame:
            self._last_frame = radar_frame
            self._prune_radar(radar_frame)
        for tx in range(x0, x1 + 1):
            wrapped = tx % n
            for ty in range(y0, y1 + 1):
                if ty < 0 or ty >= n:
                    continue
                sx, sy = tile_screen_position(tx, ty, left, top, self.height)
                if self.token:
                    key = ("map", zoom, tx, ty)
                    url = mapbox_tile_url(self.token, zoom, wrapped, ty)
                    dest = tile_cache_path("mapbox", zoom, wrapped, ty)
                    self._place(self.base_layer, key, sx, sy, url, dest, needed)
        if prefix:
            self._place_radar(prefix, radar_frame, zoom, left, top, needed)
        for key in list(self._images):
            if key not in needed:
                image = self._images.pop(key)
                if image.parent is not None:
                    image.parent.remove_widget(image)

    def _place_radar(self, prefix, radar_frame, zoom, left, top, needed) -> None:
        """Draw radar at its own zoom, stretched when the map is zoomed in further."""
        radar_zoom = min(zoom, RADAR_MAX_ZOOM)
        scale = 1 << (zoom - radar_zoom)
        span = 1 << radar_zoom
        x0, x1, y0, y1 = visible_tile_range(left / scale, top / scale, self.width / scale, self.height / scale)
        for tx in range(x0, x1 + 1):
            wrapped = tx % span
            for ty in range(y0, y1 + 1):
                if ty < 0 or ty >= span:
                    continue
                sx, sy, size = tile_screen_box(tx, ty, left, top, self.height, scale)
                key = ("radar", radar_frame, radar_zoom, tx, ty)
                url = radar_tile_url(prefix, radar_zoom, wrapped, ty)
                dest = tile_cache_path("radar", radar_zoom, wrapped, ty, radar_frame)
                self._place(self.radar_layer, key, sx, sy, url, dest, needed, size)

    def _place(self, layer, key, sx, sy, url, dest, needed, size=TILE_SIZE) -> None:
        needed.add(key)
        sprite = self._images.get(key)
        if sprite is None:
            sprite = TileSprite(size_hint=(None, None), size=(size, size))
            self._images[key] = sprite
            layer.add_widget(sprite)
        sprite.pos = (sx, sy)
        sprite.size = (size, size)
        rgb, alpha = self._tone(key)
        if dest.is_file() and dest.stat().st_size > 32:
            sprite.show_file(str(dest), rgb, alpha)
            return
        if not sprite.loaded:
            sprite.set_tone(rgb, 0.0)
        self._fetcher.request(key, url, dest, self._on_tile_ready)

    def _on_tile_ready(self, key, path, error) -> None:
        Clock.schedule_once(lambda _dt, k=key, p=path, e=error: self._apply_tile(k, p, e), 0)

    def _apply_tile(self, key, path, error) -> None:
        if error == "auth":
            self.notice = "Mapbox rejected the access token"
            return
        if error == "limit":
            if not self._retry_scheduled:
                self._retry_scheduled = True
                Clock.schedule_once(self._retry_tiles, max(1.0, self._fetcher.resume_in))
            return
        if error and not self._retry_scheduled:
            self._retry_scheduled = True
            Clock.schedule_once(self._retry_tiles, 20)
        sprite = self._images.get(key)
        if sprite is None or path is None:
            return
        rgb, alpha = self._tone(key)
        sprite.show_file(str(path), rgb, alpha)

    def _retry_tiles(self, _dt) -> None:
        self._retry_scheduled = False
        if self._paused:
            return
        self._request_sync()

    def _ensure_radar(self) -> None:
        if self._paused:
            return
        prefix, stale = self._radar.cached_prefix()
        if prefix:
            self._radar_prefix = prefix
        if not stale or self._radar_loading or time.time() < self._radar_backoff:
            return
        self._radar_loading = True

        def work() -> None:
            try:
                fresh = self._radar.refresh()
            except DataError as exc:
                logger.warning("RainViewer catalog failed: %s", exc)
                fresh = None
            except Exception:
                logger.warning("RainViewer catalog failed", exc_info=True)
                fresh = None

            def done(_dt, value=fresh) -> None:
                self._radar_loading = False
                if not value:
                    self._radar_backoff = time.time() + 30
                    return
                if value != self._radar_prefix:
                    self._radar_prefix = value
                    self._request_sync()

            Clock.schedule_once(done, 0)

        threading.Thread(target=work, daemon=True).start()

    def _prune_radar(self, keep: str) -> None:
        root = CACHE_DIR / "radar"
        if not root.is_dir():
            return

        def work() -> None:
            for child in root.iterdir():
                if child.name != keep and child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)

        threading.Thread(target=work, daemon=True).start()


def _map_bg():
    from piherald.ui.theme import MAP_BG

    return MAP_BG
