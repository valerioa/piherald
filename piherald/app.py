from __future__ import annotations

import logging
import os
import threading
from dataclasses import replace
from datetime import datetime

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import Metrics, sp
from kivy.uix.label import Label
from kivy.uix.vkeyboard import VKeyboard

from piherald import boot
from piherald.config import ConfigError, load_config
from piherald.display import set_panel_power
from piherald.geocode import forward_geocode
from piherald.http_client import DataError
from piherald.news import NewsError, load_stories, news_refresh_seconds, story_line
from piherald.paths import CACHE_DIR
from piherald.models import Snapshot, SunTimes
from piherald.quota import install_budget
from piherald.service import fetch_snapshot, fetch_sun_times, reused_place
from piherald.sleep import PEEK_MINUTES, in_sleep, next_change, sleep_action, touch_during_sleep
from piherald.ui.dashboard import Dashboard
from piherald.ui.theme import BG, TEXT

logger = logging.getLogger("piherald")


class DockKeyboard(VKeyboard):
    """Span the panel. The stock keyboard stops scaling up at 1.6."""

    def setup_mode_dock(self, *args):
        self.scale_max = 8
        super().setup_mode_dock(*args)


class PiHeraldApp(App):
    title = "Pi Herald"

    def build(self):
        Window.set_vkeyboard_class(DockKeyboard)
        self._generation = 0
        self._news_generation = 0
        self._asleep = False
        self._peek_until = None
        self._peek_event = None
        self._sleep_event = None
        self._weather_clock = None
        self._sun_clock = None
        self._sun_generation = 0
        self._sun: SunTimes | None = None
        self._sun_at: tuple[float, float] | None = None
        self._last_snapshot: Snapshot | None = None
        self._news_clock = None
        self._news_enabled = False
        self._news_cache_logged = False
        self._match_layout_size()
        self._apply_dpi()
        Window.bind(height=self._apply_dpi)
        Window.clearcolor = BG
        try:
            self.cfg = load_config()
        except ConfigError as exc:
            logger.error("%s", exc)
            return self._message_screen(str(exc))
        install_budget(self.cfg.apis)

        self.dashboard = Dashboard()
        self.dashboard.configure_cards(self.cfg.cards)
        center = self.dashboard.map
        center.token = self.cfg.apis.maps.api_token
        center.zoom = 8
        center.latitude = self.cfg.latitude
        center.longitude = self.cfg.longitude
        if not self.cfg.apis.maps.api_token:
            center.notice = "Add a Mapbox token under Maps in config/config.yaml"
        center.bind(on_location_commit=self._on_location)
        self.dashboard.wake_touch = self._on_screen_touch
        self.dashboard.place_query = self._on_place_query
        self._place_generation = 0
        self._arm_news()
        if in_sleep(self.cfg.sleeptime, datetime.now()):
            self._enter_sleep()
        else:
            self._arm_clocks()
            Clock.schedule_once(lambda _dt: self._load(self.cfg.latitude, self.cfg.longitude), 0.2)
            Clock.schedule_once(self._load_sun, 0.2)
            if self._news_enabled:
                Clock.schedule_once(self._load_news, 0.2)
        self._schedule_sleep_edge()
        Clock.schedule_interval(self._sleep_poll, 15)
        self._arm_screenshot()
        # After the tickers exist, so they stay on the live layer.
        self.dashboard.cache_still_frame()
        return self.dashboard

    def on_stop(self):
        # A quit during sleep must not leave the panel powered down.
        if getattr(self, "_asleep", False):
            set_panel_power(True)
            self._asleep = False

    def _match_layout_size(self) -> None:
        """Make a ``-w 1920x1200`` window use that many layout pixels."""
        from piherald.boot import requested_layout

        if not requested_layout:
            return
        density = float(Window._density or 1.0)
        if density <= 0:
            density = 1.0
        sys_w = requested_layout[0] / density
        sys_h = requested_layout[1] / density
        Window.minimum_width = sys_w
        Window.minimum_height = sys_h
        size_now = (int(Window.size[0]), int(Window.size[1]))
        system_now = Window.system_size
        if (
            abs(system_now[0] - sys_w) < 0.5
            and abs(system_now[1] - sys_h) < 0.5
            and size_now == requested_layout
        ):
            return
        Window.system_size = (sys_w, sys_h)
        Window._win.resize_window(sys_w, sys_h)

    def _apply_dpi(self, *_args) -> None:
        # Treat the layout as a 1200px-tall design, on the desk and on the panel.
        Metrics.dpi = max(64.0, Window.height * 96.0 / 1200.0)

    def _arm_news(self) -> None:
        rows = self.cfg.news.rows
        if not rows:
            return
        self.dashboard.configure_tickers(self.cfg.news)
        if not self.cfg.apis.news.api_token:
            for index in range(len(rows)):
                self.dashboard.set_ticker(index, "Add a thenewsapi token under News", scroll=False)
            return
        self._news_enabled = True
        self._news_cache_only = boot.cache_news

    def _arm_clocks(self) -> None:
        self._cancel_clocks()
        self._weather_clock = Clock.schedule_interval(
            self._periodic, self.cfg.refresh_minutes * 60
        )
        self._sun_clock = Clock.schedule_interval(
            self._load_sun, self.cfg.sun_refresh_minutes * 60
        )
        if self._news_enabled:
            self._news_clock = Clock.schedule_interval(
                self._load_news,
                news_refresh_seconds(self.cfg.news.cache_hours, self.cfg.refresh_minutes),
            )

    def _cancel_clocks(self) -> None:
        if self._weather_clock is not None:
            self._weather_clock.cancel()
            self._weather_clock = None
        if self._sun_clock is not None:
            self._sun_clock.cancel()
            self._sun_clock = None
        if self._news_clock is not None:
            self._news_clock.cancel()
            self._news_clock = None

    def _on_screen_touch(self) -> None:
        now = datetime.now()
        deadline = touch_during_sleep(
            self.cfg.sleeptime,
            now,
            asleep=self._asleep,
            peek_until=self._peek_until,
        )
        if deadline is None:
            return
        waking = self._asleep
        self._peek_until = deadline
        self._schedule_peek_end()
        if waking:
            self._leave_sleep(touched=True)
            return
        logger.info("Staying up for another %d minutes.", PEEK_MINUTES)

    def _schedule_peek_end(self) -> None:
        self._cancel_peek_event()
        if self._peek_until is None:
            return
        delay = max(1.0, (self._peek_until - datetime.now()).total_seconds())
        self._peek_event = Clock.schedule_once(self._sleep_poll, delay)

    def _cancel_peek_event(self) -> None:
        if self._peek_event is not None:
            self._peek_event.cancel()
            self._peek_event = None

    def _enter_sleep(self) -> None:
        self._peek_until = None
        self._cancel_peek_event()
        self._asleep = True
        self._generation += 1
        self._sun_generation += 1
        self._news_generation += 1
        self._cancel_clocks()
        self.dashboard.set_asleep(True)
        Window.clearcolor = (0, 0, 0, 1)
        tool = set_panel_power(False)
        label = self.cfg.sleeptime.text if self.cfg.sleeptime is not None else ""
        if tool:
            logger.info(
                "Sleeping (%s). The display is off (%s) and no APIs are called.",
                label,
                tool,
            )
        else:
            logger.info(
                "Sleeping (%s). The window is black and no APIs are called.",
                label,
            )

    def _leave_sleep(self, *, touched: bool = False) -> None:
        self._asleep = False
        set_panel_power(True)
        Window.clearcolor = BG
        self.dashboard.set_asleep(False)
        self._arm_clocks()
        self._load(self.dashboard.map.latitude, self.dashboard.map.longitude)
        self._load_sun()
        if self._news_enabled:
            self._load_news()
        if touched:
            logger.info("Awake for %d minutes after a touch.", PEEK_MINUTES)
        else:
            logger.info("Awake. The display is on.")

    def _sleep_poll(self, _dt) -> None:
        if not hasattr(self, "dashboard"):
            return
        now = datetime.now()
        if self._peek_until is not None and now >= self._peek_until:
            self._peek_until = None
            self._cancel_peek_event()
        action = sleep_action(
            in_window=in_sleep(self.cfg.sleeptime, now),
            asleep=self._asleep,
            peek_until=self._peek_until,
            moment=now,
        )
        if action == "hold":
            return
        if action == "sleep":
            self._enter_sleep()
        elif action == "wake":
            self._leave_sleep()
        self._schedule_sleep_edge()

    def _on_sleep_edge(self, _dt) -> None:
        self._sleep_event = None
        self._sleep_poll(None)

    def _schedule_sleep_edge(self) -> None:
        if self._sleep_event is not None:
            self._sleep_event.cancel()
            self._sleep_event = None
        when = next_change(self.cfg.sleeptime, datetime.now())
        if when is None:
            return
        delay = max(1.0, (when - datetime.now()).total_seconds())
        self._sleep_event = Clock.schedule_once(self._on_sleep_edge, delay)

    def _load_news(self, _dt=None) -> None:
        if self._asleep or not self._news_enabled:
            return
        if self._news_cache_only and not self._news_cache_logged:
            self._news_cache_logged = True
            logger.info("News is read from the cache. The news API is not called.")
        self._news_generation += 1
        generation = self._news_generation
        token = self.cfg.apis.news.api_token
        rows = self.cfg.news.rows
        cache_hours = self.cfg.news.cache_hours
        cache_dir = CACHE_DIR / "news"

        def work() -> None:
            results: list[tuple[str, bool]] = []
            for row in rows:
                try:
                    headlines = load_stories(
                        token,
                        row,
                        cache_dir,
                        cache_hours,
                        cache_only=self._news_cache_only,
                    )
                    text = story_line(headlines)
                    results.append((text or "No stories right now", bool(text)))
                    logger.info("News ready for %s (%d stories)", row.country, len(headlines))
                except NewsError as exc:
                    logger.warning("News ticker %s: %s", row.country, exc)
                    results.append((str(exc), False))
                except Exception:
                    logger.exception("News ticker %s failed", row.country)
                    results.append(("The news service returned an error.", False))

            def deliver(_clock_dt) -> None:
                if generation != self._news_generation or not hasattr(self, "dashboard"):
                    return
                for index, (text, scroll) in enumerate(results):
                    self.dashboard.set_ticker(index, text, scroll)

            Clock.schedule_once(deliver, 0)

        threading.Thread(target=work, name="news", daemon=True).start()

    def _on_place_query(self, query: str) -> None:
        if self._asleep:
            return
        self._place_generation += 1
        generation = self._place_generation
        # Drop a weather refresh that is still on the way for the old place.
        self._generation += 1
        self.dashboard.show_status("Looking up place…")
        token = self.cfg.apis.geocoding.api_token

        def work() -> None:
            hit = None
            error: BaseException | None = None
            try:
                hit = forward_geocode(query, token)
            except DataError as exc:
                error = exc
            except Exception:
                logger.warning("Place lookup failed")
                error = DataError("The place service returned an error.")

            def deliver(_dt) -> None:
                if generation != self._place_generation or not hasattr(self, "dashboard"):
                    return
                if self._asleep:
                    self.dashboard.revert_place_edit()
                    return
                if error is not None or hit is None:
                    self.dashboard.revert_place_edit()
                    self.dashboard.show_status(
                        str(error) if error is not None else "No place matches that.",
                        warning=True,
                    )
                    return
                logger.info("Place %s at %.4f, %.4f", hit.name, hit.latitude, hit.longitude)
                self.dashboard.show_resolved_place(hit.name)
                self.dashboard.map.latitude = hit.latitude
                self.dashboard.map.longitude = hit.longitude
                self._load(hit.latitude, hit.longitude, hit.name)
                self._load_sun()

            Clock.schedule_once(deliver, 0)

        threading.Thread(target=work, name="geocode", daemon=True).start()

    def _on_location(self, _map, lat: float, lon: float) -> None:
        if self._asleep:
            return
        logger.info("Map center %.4f, %.4f", lat, lon)
        self._load(lat, lon)
        self._load_sun()

    def _periodic(self, _dt) -> None:
        if self._asleep or not hasattr(self, "dashboard"):
            return
        self._load(self.dashboard.map.latitude, self.dashboard.map.longitude)

    def _load(self, lat: float, lon: float, known_place: str | None = None) -> None:
        if self._asleep:
            return
        # The forecast reloads on its own timer. The place name does not.
        if not known_place:
            known_place = reused_place(self._last_snapshot, lat, lon)
        self._generation += 1
        generation = self._generation
        self.dashboard.show_status("Updating…")

        def work() -> None:
            snapshot = None
            error: BaseException | None = None
            try:
                snapshot = fetch_snapshot(self.cfg, lat, lon, known_place)
            except Exception as exc:
                logger.exception("Weather refresh failed")
                error = exc

            def deliver(_dt) -> None:
                if generation != self._generation:
                    return
                if error is not None or snapshot is None:
                    self.dashboard.show_status(_short_error(error), warning=True)
                    return
                shown = self._with_sun(snapshot)
                self._last_snapshot = shown
                self.dashboard.show_snapshot(shown)
                self.dashboard.show_status("")
                logger.info(
                    "Weather ready for %s at %.2f°",
                    snapshot.place,
                    snapshot.current.temperature,
                )

            Clock.schedule_once(deliver, 0)

        threading.Thread(target=work, name="weather", daemon=True).start()

    def _load_sun(self, _dt=None) -> None:
        if self._asleep or not hasattr(self, "dashboard"):
            return
        lat = self.dashboard.map.latitude
        lon = self.dashboard.map.longitude
        self._sun_generation += 1
        generation = self._sun_generation

        def work() -> None:
            sun = fetch_sun_times(lat, lon)

            def deliver(_clock_dt) -> None:
                if generation != self._sun_generation or self._asleep:
                    return
                if not hasattr(self, "dashboard"):
                    return
                if (self.dashboard.map.latitude, self.dashboard.map.longitude) != (lat, lon):
                    return
                if sun is None:
                    return
                self._sun = sun
                self._sun_at = (lat, lon)
                logger.info("Sunrise and moon times ready")
                last = self._last_snapshot
                if last is None or (last.latitude, last.longitude) != (lat, lon):
                    return
                shown = replace(last, sun=sun)
                self._last_snapshot = shown
                self.dashboard.show_snapshot(shown)

            Clock.schedule_once(deliver, 0)

        threading.Thread(target=work, name="sun", daemon=True).start()

    def _with_sun(self, snapshot: Snapshot) -> Snapshot:
        if self._sun is None or self._sun_at != (snapshot.latitude, snapshot.longitude):
            return replace(snapshot, sun=SunTimes.empty())
        return replace(snapshot, sun=self._sun)

    def _arm_screenshot(self) -> None:
        path = os.environ.get("WEATHERTOY_SCREENSHOT")
        if not path:
            return
        delay = float(os.environ.get("WEATHERTOY_SHOT_DELAY", "4"))

        def shoot(_dt) -> None:
            self.root.export_to_png(path)
            logger.info("Wrote %s", path)
            if os.environ.get("WEATHERTOY_EXIT_AFTER_SHOT") == "1":
                self.stop()

        Clock.schedule_once(shoot, delay)

    def _message_screen(self, text: str) -> Label:
        label = Label(
            text=text,
            color=TEXT,
            font_size=sp(20),
            halign="left",
            valign="middle",
            padding=(dp_pad(), dp_pad()),
        )
        label.bind(size=lambda widget, size: setattr(widget, "text_size", size))
        return label


def _short_error(exc: BaseException | None) -> str:
    if exc is None:
        return "Couldn't refresh the weather."
    if isinstance(exc, DataError):
        return str(exc)
    text = str(exc).strip() or exc.__class__.__name__
    if len(text) > 160:
        return text[:157] + "…"
    return text


def dp_pad() -> float:
    return 24
