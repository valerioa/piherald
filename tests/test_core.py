import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from piherald.backgrounds import background_path, is_night
from piherald.icons import icon_svg, rasterize_svg
from piherald.boot import (
    UsageError,
    news_cache_only,
    parse_geometry,
    skip_xrandr,
    system_size_for,
    window_request,
    window_size,
)
from piherald.config import ConfigError, NewsRow, load_config
from piherald.display import set_panel_power
from piherald.log import install_log_timestamps
from piherald.touchfilter import DropDuplicateTouch, skip_xinput
from piherald.paths import CONFIG_PATH
from piherald.sleep import (
    PEEK_MINUTES,
    SleepWindow,
    in_sleep,
    next_change,
    parse_sleeptime,
    sleep_action,
    touch_during_sleep,
)
from piherald.models import DayPoint, HourPoint
from piherald.plots import band_weights, chart_for, horizon_title, parse_frequency
from piherald.fonts import resolve_font
from piherald.news import (
    Headline,
    NewsError,
    fetch_payload,
    headlines_from_payload,
    load_stories,
    news_refresh_seconds,
    payload_error,
    request_params,
    story_line,
)
from piherald.quota import QuotaError, install_budget, reset_budget, take
from piherald.formatters import format_coords, format_pressure, format_temp, short_place
from piherald.ui.crawltext import split_crawl
from piherald.geo import (
    pan_world,
    pixel_to_latlon,
    tile_screen_box,
    tile_screen_position,
    view_origin,
    world_pixel,
    wrap_lon,
)
from piherald.geocode import forward_geocode, parse_search, place_name, place_query_changed
from piherald.http_client import DataError
from piherald.open_meteo import forecast_day_count, parse_forecast
from piherald.sun import parse_sun
from piherald.wmo import weather_kind, weather_name


class GeoTests(unittest.TestCase):
    def test_roundtrip(self):
        for lat, lon, zoom in ((0, 0, 0), (37.77, -122.42, 8), (-33.87, 151.21, 5), (64.1, 21.9, 3)):
            x, y = world_pixel(lat, lon, zoom)
            lat2, lon2 = pixel_to_latlon(x, y, zoom)
            self.assertAlmostEqual(lat, lat2, places=5)
            self.assertAlmostEqual(wrap_lon(lon), lon2, places=5)

    def test_origin_is_the_view_center(self):
        lat, lon, zoom = 37.77, -122.42, 8
        left, top = view_origin(lat, lon, zoom, 800, 500)
        lat2, lon2 = pixel_to_latlon(left + 400, top + 250, zoom)
        self.assertAlmostEqual(lat, lat2, places=5)
        self.assertAlmostEqual(lon, lon2, places=5)

    def test_pan_right_moves_center_west(self):
        cx, cy = world_pixel(37.7, -122.4, 8)
        lat, lon = pixel_to_latlon(*pan_world(cx, cy, 120, 0), 8)
        self.assertLess(lon, -122.4)
        self.assertAlmostEqual(lat, 37.7, places=3)

    def test_pan_up_moves_center_south(self):
        cx, cy = world_pixel(37.7, -122.4, 8)
        lat, lon = pixel_to_latlon(*pan_world(cx, cy, 0, 120), 8)
        self.assertLess(lat, 37.7)
        self.assertAlmostEqual(lon, -122.4, places=3)

    def test_tile_fills_a_view_of_its_own_size(self):
        self.assertEqual(tile_screen_position(0, 0, 0, 0, 256), (0, 0))

    def test_looking_south_slides_the_tile_up(self):
        sx, sy = tile_screen_position(0, 0, 0, 10, 256)
        self.assertEqual(sx, 0)
        self.assertAlmostEqual(sy, 10)

    def test_native_tile_box_matches_the_point_position(self):
        box = tile_screen_box(3, 4, 10, 20, 500, 1)
        self.assertEqual(box[:2], tile_screen_position(3, 4, 10, 20, 500))
        self.assertEqual(box[2], 256)

    def test_coarser_tile_shares_the_finer_tile_north_edge(self):
        # One zoom-7 tile covers four zoom-8 tiles. Its north edge lines up
        # with the north edge of the northern fine tile.
        radar = tile_screen_box(0, 0, 0, 0, 512, 2)
        fine = tile_screen_position(0, 0, 0, 0, 512)
        self.assertEqual(radar[0], fine[0])
        self.assertEqual(radar[2], 512)
        self.assertEqual(radar[1] + radar[2], fine[1] + 256)


class ForecastTests(unittest.TestCase):
    def test_parse_keeps_twelve_hours_from_now(self):
        zone = ZoneInfo("UTC")
        now = datetime.now(zone).replace(minute=0, second=0, microsecond=0)
        times = [(now + timedelta(hours=offset)).strftime("%Y-%m-%dT%H:%M") for offset in range(-3, 20)]
        count = len(times)
        payload = {
            "timezone": "UTC",
            "current": {
                "temperature_2m": 12.2,
                "apparent_temperature": 10.4,
                "relative_humidity_2m": 78,
                "pressure_msl": 1024.5,
                "weather_code": 0,
            },
            "hourly": {
                "time": times,
                "temperature_2m": list(range(count)),
                "weather_code": [0] * count,
                "precipitation_probability": [None] * count,
            },
            "daily": {
                "time": [(now.date() + timedelta(days=day)).isoformat() for day in range(5)],
                "weather_code": [2, 3, 61, 0, 45],
                "temperature_2m_max": [14, 15, 12, 13, 11],
                "temperature_2m_min": [7, 8, 6, 5, 4],
                "precipitation_sum": [0, 0.4, 3.2, None, 0],
            },
        }
        forecast = parse_forecast(payload)
        self.assertEqual(forecast.current.weather_code, 0)
        self.assertEqual(len(forecast.hourly), 12)
        self.assertEqual(forecast.hourly[0].time, now)
        self.assertEqual(len(forecast.daily), 5)
        short = parse_forecast(payload, hours=8, days=3)
        self.assertEqual(len(short.hourly), 8)
        self.assertEqual(short.hourly[0].time, now)
        self.assertEqual(len(short.daily), 3)
        self.assertEqual(forecast_day_count(12, 5), 5)
        self.assertEqual(forecast_day_count(48, 5), 5)
        self.assertEqual(forecast_day_count(72, 2), 4)
        self.assertEqual(forecast_day_count(12, 16), 16)
        self.assertIsNone(forecast.daily[3].precip)
        self.assertEqual(weather_name(forecast.daily[2].weather_code), "Light rain")
        self.assertEqual(weather_kind(95), "storm")

    def test_sun_v2_includes_the_moon(self):
        sun = parse_sun(
            {
                "sunrise": "2026-12-17T07:19:14-08:00",
                "sunset": "2026-12-17T16:52:37-08:00",
                "moonrise": "2026-12-17T12:16:58-08:00",
                "moonset": None,
                "moon_phase": "First Quarter",
            }
        )
        self.assertEqual(sun.sunrise, datetime(2026, 12, 17, 7, 19, 14, tzinfo=timezone(timedelta(hours=-8))))
        self.assertIsNone(sun.moonset)
        self.assertEqual(sun.moon_phase, "First Quarter")

    def test_a_forecast_refresh_leaves_the_sunrise_service_alone(self):
        from unittest.mock import patch

        from piherald.models import Current, Forecast
        from piherald.service import fetch_snapshot

        forecast = Forecast(
            timezone="America/Denver",
            current=Current(24.2, None, 10, 1000, 0),
            hourly=(),
            daily=(),
        )
        cfg = load_config(CONFIG_PATH.parent / "config.example.yaml")
        with (
            patch("piherald.service.fetch_forecast", return_value=forecast),
            patch("piherald.service.fetch_sun", side_effect=AssertionError("sun")),
        ):
            snapshot = fetch_snapshot(cfg, 35.6, -106.0, "Santa Fe")
        self.assertIsNone(snapshot.sun.sunrise)

    def test_an_unchanged_location_keeps_its_place_name(self):
        from piherald.models import Current, Snapshot, SunTimes
        from piherald.service import reused_place

        previous = Snapshot(
            35.629423,
            -106.063608,
            "Santa Fe, New Mexico",
            "imperial",
            "America/Denver",
            Current(70, None, 10, 1000, 0),
            (),
            (),
            SunTimes.empty(),
        )
        self.assertEqual(reused_place(previous, 35.629424, -106.063609), "Santa Fe, New Mexico")
        self.assertIsNone(reused_place(None, 35.629423, -106.063608))
        self.assertIsNone(reused_place(previous, 35.69, -106.06))
        unnamed = Snapshot(
            35.629423,
            -106.063608,
            "35.63° N, 106.06° W",
            "imperial",
            "America/Denver",
            previous.current,
            (),
            (),
            SunTimes.empty(),
        )
        self.assertIsNone(reused_place(unnamed, 35.629423, -106.063608))

    def test_a_sun_network_error_is_one_log_line(self):
        from unittest.mock import patch

        from piherald.service import fetch_sun_times

        with (
            patch(
                "piherald.service.fetch_sun",
                side_effect=DataError("Network error (ConnectionError)."),
            ),
            self.assertLogs("piherald", level="WARNING") as logs,
        ):
            self.assertIsNone(fetch_sun_times(35.6, -106.0))
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ["Sunrise and moon times are unavailable: Network error (ConnectionError)."],
        )
        self.assertIsNone(logs.records[0].exc_info)

    def test_place_name_prefers_city(self):
        self.assertEqual(
            place_name({"address": {"city": "San Francisco", "state": "California"}}),
            "San Francisco, California",
        )


class GeocodeTests(unittest.TestCase):
    def test_a_search_hit_uses_the_city(self):
        hit = parse_search(
            [
                {
                    "lat": "45.520247",
                    "lon": "-122.674194",
                    "display_name": "Portland, Multnomah County, Oregon, USA",
                    "address": {"city": "Portland", "state": "Oregon", "postcode": "97204"},
                }
            ]
        )
        self.assertEqual(hit.name, "Portland, Oregon")
        self.assertAlmostEqual(hit.latitude, 45.520247)
        self.assertAlmostEqual(hit.longitude, -122.674194)

    def test_a_zip_hit_uses_the_city(self):
        hit = parse_search(
            {
                "lat": "45.512",
                "lon": "-122.676",
                "display_name": "97201, Portland, Oregon, USA",
                "address": {"postcode": "97201", "city": "Portland", "state": "Oregon"},
            }
        )
        self.assertEqual(hit.name, "Portland, Oregon")

    def test_a_search_miss_is_empty(self):
        self.assertIsNone(parse_search({"error": "Unable to geocode"}))
        self.assertIsNone(parse_search([]))
        self.assertIsNone(parse_search([{"lat": "nope", "lon": "0"}]))
        self.assertIsNone(parse_search([{"lat": "120", "lon": "0"}]))

    def test_place_query_ignores_an_unchanged_name(self):
        self.assertIsNone(place_query_changed("  ", "Santa Fe"))
        self.assertIsNone(place_query_changed("—", ""))
        self.assertIsNone(place_query_changed("Santa Fe", "Santa Fe"))
        self.assertIsNone(place_query_changed("santa fe", "Santa Fe"))
        name = "San Francisco Bay Area Regional Forecast"
        self.assertIsNone(place_query_changed(short_place(name), name))
        self.assertEqual(place_query_changed("  Portland, OR ", "Santa Fe"), "Portland, OR")
        self.assertEqual(place_query_changed("97201", "Santa Fe, New Mexico"), "97201")

    @patch("piherald.geocode.get_document")
    def test_forward_search_sends_the_typed_place(self, get_document):
        get_document.return_value = [
            {
                "lat": "45.52",
                "lon": "-122.67",
                "address": {"city": "Portland", "state": "Oregon"},
            }
        ]
        hit = forward_geocode(" Portland, OR ", "secret-token")
        url, params = get_document.call_args.args
        self.assertEqual(url, "https://us1.locationiq.com/v1/search")
        self.assertEqual(params["q"], "Portland, OR")
        self.assertEqual(params["key"], "secret-token")
        self.assertEqual(params["limit"], 1)
        self.assertEqual(params["format"], "json")
        self.assertEqual(hit.name, "Portland, Oregon")
        self.assertNotIn("secret-token", hit.name)

    @patch("piherald.geocode.get_document")
    def test_blank_query_does_not_call_locationiq(self, get_document):
        self.assertIsNone(forward_geocode("   ", "secret-token"))
        get_document.assert_not_called()

    def test_forward_search_needs_a_token(self):
        with self.assertRaises(DataError) as caught:
            forward_geocode("Portland, OR", "  ")
        self.assertNotIn("http", str(caught.exception).lower())

    @patch("piherald.geocode.get_document", return_value={"error": "Unable to geocode"})
    def test_forward_search_miss_returns_nothing(self, _get_document):
        self.assertIsNone(forward_geocode("nowhere", "secret-token"))


class FormatTests(unittest.TestCase):
    def test_units(self):
        self.assertEqual(format_temp(12.2, "metric", with_unit=True), "12°C")
        self.assertEqual(format_temp(12.2, "metric"), "12°")
        self.assertEqual(format_pressure(1013.25, "metric"), "1013 hPa")
        self.assertEqual(format_pressure(1013.25, "imperial"), "29.92 inHg")
        self.assertEqual(format_coords(37.77, -122.42), "37.77° N, 122.42° W")


class WindowSizeTests(unittest.TestCase):
    def test_fullscreen_without_w(self):
        self.assertIsNone(window_size([]))
        self.assertIsNone(window_size(["--other"]))

    def test_bare_w_uses_the_desk_size(self):
        self.assertEqual(window_size(["-w"]), (1440, 900))

    def test_geometry_sets_the_panel_size(self):
        self.assertEqual(window_size(["-w", "1920x1200"]), (1920, 1200))
        self.assertEqual(window_size(["-w1920X1200"]), (1920, 1200))
        self.assertEqual(window_request(["-w", "1920x1200"]), ((1920, 1200), True))
        self.assertEqual(window_request(["-w"]), ((1440, 900), False))

    def test_retina_system_size_is_half_the_layout(self):
        self.assertEqual(system_size_for((1920, 1200), 2), (960, 600))
        self.assertEqual(system_size_for((1920, 1200), 1), (1920, 1200))

    def test_last_w_wins(self):
        self.assertEqual(window_size(["-w", "800x600", "-w"]), (1440, 900))
        self.assertEqual(window_size(["-w", "-w", "1920x1200"]), (1920, 1200))

    def test_bad_geometry_is_rejected(self):
        with self.assertRaises(UsageError):
            parse_geometry("1920")
        with self.assertRaises(UsageError):
            window_size(["-w", "big"])
        with self.assertRaises(UsageError):
            window_size(["-w", "0x1200"])

    def test_cachenews_leaves_the_window_size_alone(self):
        self.assertFalse(news_cache_only([]))
        self.assertFalse(news_cache_only(["-w", "1920x1200"]))
        self.assertTrue(news_cache_only(["-cachenews"]))
        self.assertTrue(news_cache_only(["-w", "1920x1200", "-cachenews"]))
        self.assertEqual(window_size(["-cachenews", "-w", "1920x1200"]), (1920, 1200))
        self.assertIsNone(window_size(["-cachenews"]))


class ConfigTests(unittest.TestCase):
    def test_load_and_reject(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(
                "location:\n  latitude: 41.9\n  longitude: 12.5\nunits: imperial\ntokens:\n  mapbox: abc\n",
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertEqual(cfg.latitude, 41.9)
            self.assertEqual(cfg.units, "imperial")
            self.assertEqual(cfg.mapbox_token, "abc")
            self.assertEqual(cfg.refresh_minutes, 10)
            self.assertEqual(cfg.sun_refresh_minutes, 60)
            path.write_text(
                "location:\n  latitude: 41.9\n  longitude: 12.5\nsun_refresh_minutes: 0\n",
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as caught:
                load_config(path)
            self.assertIn("sun_refresh_minutes", str(caught.exception))
            self.assertEqual(cfg.thenews_token, "")
            self.assertEqual(cfg.news.rows, ())
            self.assertIsNone(cfg.cards.current)
            self.assertIsNone(cfg.cards.hourly_plot)
            self.assertIsNone(cfg.cards.daily_plot)
            self.assertEqual(cfg.cards.hours, 12)
            self.assertEqual(cfg.cards.days, 5)
            self.assertEqual(cfg.cards.brightness, 1.0)
            self.assertAlmostEqual(cfg.cards.radar_transparency, 0.28)
            self.assertIsNone(cfg.sleeptime)
            path.write_text("location:\n  latitude: 120\n  longitude: 0\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_news_rows_follow_the_sample(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 35.6",
                        "  longitude: -106.1",
                        "tokens:",
                        "  thenewsapi: token-value",
                        "news:",
                        "  cache_hours: 12",
                        "  nrows: 2",
                        "  rows:",
                        "    - country: USA",
                        "      language: English",
                        "      class: top",
                        "      stories: 1",
                        "      Font: Helvetica",
                        "      Size: 24",
                        "      Color: White",
                        "    - country: Italy",
                        "      language: Italian",
                        "      class: top",
                        "      font: Georgia",
                        "      size: 32",
                        '      color: "#336699"',
                    ]
                ),
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertEqual(cfg.thenews_token, "token-value")
            self.assertEqual(cfg.news.cache_hours, 12)
            usa, italy = cfg.news.rows
            self.assertEqual(usa, NewsRow("USA", "us", "en", "top", "Helvetica", 24, (1, 1, 1, 1), 1))
            self.assertEqual(italy.stories, 3)
            self.assertEqual(italy.font, "Georgia")
            self.assertEqual(italy.size, 32)
            self.assertAlmostEqual(italy.color[0], 0x33 / 255)
            self.assertAlmostEqual(italy.color[1], 0x66 / 255)
            self.assertAlmostEqual(italy.color[2], 0x99 / 255)
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 1",
                        "  longitude: 2",
                        "news:",
                        "  rows:",
                        "    - country: USA",
                        "      language: English",
                        "      class: top",
                    ]
                ),
                encoding="utf-8",
            )
            plain = load_config(path).news.rows[0]
            self.assertEqual(plain.font, "Roboto")
            self.assertEqual(plain.size, 20)
            self.assertEqual(plain.color, (1, 1, 1, 1))
            self.assertEqual(plain.stories, 3)

    def test_zero_news_rows_hide_the_tickers(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 1",
                        "  longitude: 2",
                        "news:",
                        "  nrows: 0",
                        "  rows:",
                        "    - country: USA",
                        "      language: English",
                        "      class: top",
                    ]
                ),
                encoding="utf-8",
            )
            self.assertEqual(load_config(path).news.rows, ())
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 1",
                        "  longitude: 2",
                        "news:",
                        "  nrows: 3",
                        "  rows:",
                        "    - country: USA",
                        "      language: English",
                        "      class: top",
                    ]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(path)
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 1",
                        "  longitude: 2",
                        "news:",
                        "  rows:",
                        "    - country: Narnia",
                        "      language: English",
                        "      class: top",
                    ]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as caught:
                load_config(path)
            self.assertIn("unknown country", str(caught.exception))
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 1",
                        "  longitude: 2",
                        "news:",
                        "  rows:",
                        "    - country: USA",
                        "      language: English",
                        "      class: top",
                        "      color: nope",
                    ]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_story_count_stays_between_one_and_the_basic_plan_max(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 1",
                        "  longitude: 2",
                        "news:",
                        "  cache_hours: 0",
                        "  rows:",
                        "    - country: USA",
                        "      language: English",
                        "      class: top",
                        "      stories: 25",
                    ]
                ),
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertEqual(cfg.news.cache_hours, 0)
            self.assertEqual(cfg.news.rows[0].stories, 25)
            for stories in (0, 26):
                path.write_text(
                    "\n".join(
                        [
                            "location:",
                            "  latitude: 1",
                            "  longitude: 2",
                            "news:",
                            "  rows:",
                            "    - country: USA",
                            "      language: English",
                            "      class: top",
                            f"      stories: {stories}",
                        ]
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(ConfigError) as caught:
                    load_config(path)
                self.assertIn("basic-plan maximum", str(caught.exception))
                self.assertIn("25", str(caught.exception))


class NewsTests(unittest.TestCase):
    def test_headlines_and_the_crawl_line(self):
        payload = {
            "data": [
                {"title": " Cold front ", "source": " Reuters "},
                {"title": "", "source": "skip"},
                "nope",
                {"snippet": "no title"},
                {"title": "Markets rise", "source": "ANSA"},
            ]
        }
        headlines = headlines_from_payload(payload)
        self.assertEqual(headlines, [Headline("Cold front", "Reuters"), Headline("Markets rise", "ANSA")])
        self.assertEqual(
            story_line(headlines),
            "Cold front  —  Reuters    •    Markets rise  —  ANSA",
        )
        self.assertEqual(headlines_from_payload({"data": {}}), [])
        self.assertEqual(payload_error({"error": {"code": "invalid_api_token"}}), "The thenewsapi token was rejected.")

    def test_cache_skips_a_fresh_call_and_hides_the_token(self):
        row = NewsRow("USA", "us", "en", "top")
        calls = {"n": 0}

        def getter(token, _row):
            calls["n"] += 1
            self.assertEqual(token, "secret-token")
            return {"data": [{"title": "One story", "source": "Reuters"}]}

        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            first = load_stories("secret-token", row, cache, 12, now=1_000_000, getter=getter)
            second = load_stories("secret-token", row, cache, 12, now=1_000_100, getter=getter)
            self.assertEqual(calls["n"], 1)
            self.assertEqual(first, second)
            saved = next(cache.iterdir()).read_text(encoding="utf-8")
            self.assertNotIn("secret-token", saved)
            self.assertIn("top|us|en|3", saved)

    def test_a_failed_refresh_keeps_the_saved_stories(self):
        row = NewsRow("Italy", "it", "it", "all")

        def getter(_token, _row):
            return {"data": [{"title": "Roma", "source": "ANSA"}]}

        def fail(_token, _row):
            raise NewsError("The news service is unreachable.")

        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            load_stories("secret-token", row, cache, 12, now=0, getter=getter)
            stale = load_stories("secret-token", row, cache, 12, now=13 * 3600, getter=fail)
            self.assertEqual(stale, [Headline("Roma", "ANSA")])
            with self.assertRaises(NewsError):
                load_stories("secret-token", NewsRow("USA", "us", "en", "top"), cache, 12, getter=fail)

    def test_cachenews_never_calls_the_network(self):
        row = NewsRow("USA", "us", "en", "top")

        def getter(_token, _row):
            return {"data": [{"title": "Saved", "source": "Reuters"}]}

        def fail(_token, _row):
            raise AssertionError("network")

        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            load_stories("secret-token", row, cache, 12, now=0, getter=getter)
            stale = load_stories(
                "secret-token",
                row,
                cache,
                12,
                now=13 * 3600,
                getter=fail,
                cache_only=True,
            )
            self.assertEqual(stale, [Headline("Saved", "Reuters")])
            with self.assertRaises(NewsError) as caught:
                load_stories(
                    "secret-token",
                    NewsRow("Italy", "it", "it", "top"),
                    cache,
                    12,
                    getter=fail,
                    cache_only=True,
                )
            self.assertIn("No cached news", str(caught.exception))

    def test_story_count_is_the_request_limit_and_shortens_a_saved_list(self):
        wide = NewsRow("USA", "us", "en", "top", stories=3)
        short = NewsRow("USA", "us", "en", "top", stories=1)
        self.assertEqual(
            request_params("secret-token", short),
            {"api_token": "secret-token", "locale": "us", "language": "en", "limit": 1},
        )
        calls = {"n": 0}

        def getter(_token, row):
            calls["n"] += 1
            self.assertEqual(row.stories, 3)
            return {
                "data": [
                    {"title": "One", "source": "A"},
                    {"title": "Two", "source": "B"},
                    {"title": "Three", "source": "C"},
                    {"title": "Four", "source": "D"},
                ]
            }

        def fail(_token, _row):
            raise AssertionError("network")

        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            loaded = load_stories("secret-token", wide, cache, 12, now=0, getter=getter)
            self.assertEqual(
                loaded,
                [Headline("One", "A"), Headline("Two", "B"), Headline("Three", "C")],
            )
            shown = load_stories("secret-token", short, cache, 12, now=100, getter=fail)
            self.assertEqual(shown, [Headline("One", "A")])
            self.assertEqual(calls["n"], 1)
            saved = next(cache.glob("*.json")).read_text(encoding="utf-8")
            self.assertIn("top|us|en|3", saved)
            self.assertIn("Three", saved)
            self.assertNotIn("Four", saved)
            offline = load_stories(
                "secret-token",
                short,
                cache,
                12,
                now=13 * 3600,
                getter=fail,
                cache_only=True,
            )
            self.assertEqual(offline, [Headline("One", "A")])

    def test_a_short_cache_is_not_reused_as_a_longer_ticker(self):
        short = NewsRow("USA", "us", "en", "top", stories=1)
        wide = NewsRow("USA", "us", "en", "top", stories=3)

        def getter(_token, row):
            self.assertEqual(row.stories, 1)
            return {
                "data": [
                    {"title": "Only", "source": "A"},
                    {"title": "Hidden", "source": "B"},
                ]
            }

        def widen(_token, row):
            self.assertEqual(row.stories, 3)
            return {
                "data": [
                    {"title": "Only", "source": "A"},
                    {"title": "Two", "source": "B"},
                    {"title": "Three", "source": "C"},
                ]
            }

        def fail(_token, _row):
            raise AssertionError("network")

        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            loaded = load_stories("secret-token", short, cache, 12, now=0, getter=getter)
            self.assertEqual(loaded, [Headline("Only", "A")])
            saved = next(cache.glob("*.json")).read_text(encoding="utf-8")
            self.assertIn("top|us|en|1", saved)
            self.assertNotIn("Hidden", saved)
            offline = load_stories(
                "secret-token",
                wide,
                cache,
                12,
                getter=fail,
                cache_only=True,
            )
            self.assertEqual(offline, [Headline("Only", "A")])
            refreshed = load_stories("secret-token", wide, cache, 12, now=100, getter=widen)
            self.assertEqual(len(refreshed), 3)

    def test_a_limit_above_the_basic_plan_does_not_call_the_network(self):
        row = NewsRow("USA", "us", "en", "top", stories=26)

        def getter(_token, _row):
            raise AssertionError("network")

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(NewsError) as caught:
                load_stories("secret-token", row, Path(directory), 12, getter=getter)
            self.assertIn("basic-plan maximum", str(caught.exception))

    def test_zero_cache_hours_does_not_read_or_write(self):
        row = NewsRow("USA", "us", "en", "top", stories=2)
        calls = {"n": 0}

        def getter(_token, _row):
            calls["n"] += 1
            return {"data": [{"title": "Live", "source": "Reuters"}, {"title": "Also", "source": "AP"}]}

        def fail(_token, _row):
            raise NewsError("The news service is unreachable.")

        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            planted = cache / "old.json"
            planted.write_text(
                json.dumps(
                    {
                        "fetched_at": 0,
                        "query": "top|us|en|2",
                        "stories": [{"title": "Old", "source": "Saved"}],
                    }
                ),
                encoding="utf-8",
            )
            first = load_stories("secret-token", row, cache, 0, now=1_000, getter=getter)
            second = load_stories("secret-token", row, cache, 0, now=1_001, getter=getter)
            self.assertEqual(calls["n"], 2)
            self.assertEqual(first, [Headline("Live", "Reuters"), Headline("Also", "AP")])
            self.assertEqual(second, first)
            self.assertEqual(list(cache.iterdir()), [planted])
            with self.assertRaises(NewsError):
                load_stories("secret-token", row, cache, 0, now=1_002, getter=fail)
            self.assertEqual(news_refresh_seconds(0, 10), 600)
            self.assertEqual(news_refresh_seconds(12, 10), 12 * 3600)

    def test_font_path(self):
        self.assertEqual(resolve_font(""), "")
        self.assertEqual(resolve_font("Roboto"), "")
        with tempfile.NamedTemporaryFile() as handle:
            self.assertEqual(resolve_font(handle.name), handle.name)
        helvetica = Path("/System/Library/Fonts/Helvetica.ttc")
        if helvetica.is_file():
            self.assertEqual(resolve_font("Helvetica"), str(helvetica))


class CardConfigTests(unittest.TestCase):
    def _load(self, body: str):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(
                "location:\n  latitude: 35.6\n  longitude: -106.1\n" + body,
                encoding="utf-8",
            )
            return load_config(path)

    def test_clean_stanza_and_inherited_plot_type(self):
        cfg = self._load(
            "\n".join(
                [
                    "cards:",
                    "  current:",
                    "    font: Roboto",
                    "    size: 16",
                    "    textcolor: white",
                    "    labelcolor: turquoise",
                    "  nexthours:",
                    "    hours: 18",
                    "    font: Helvetica",
                    "    size: 18",
                    "    textcolor: white",
                    "    labelcolor: '#40E0D0'",
                    "  nexthours_plot:",
                    "    value: temperature",
                    "    frequency: 2h",
                    "  nextdays:",
                    "    days: 7",
                    "    size: 16",
                    "  nextdays_plot:",
                    "    value: temp",
                    "  map:",
                    "    brightness: 1.8",
                    "    radar_transparency: 0.47",
                ]
            )
        )
        cards = cfg.cards
        self.assertEqual(cards.current.font, "Roboto")
        self.assertEqual(cards.current.size, 16)
        self.assertEqual(cards.current.textcolor, (1, 1, 1, 1))
        self.assertAlmostEqual(cards.current.labelcolor[1], 224 / 255)
        self.assertEqual(cards.hourly_plot.value, "temperature")
        self.assertEqual(cards.hourly_plot.step, 2)
        self.assertEqual(cards.hourly_plot.span, "hour")
        self.assertEqual(cards.hourly_plot.face.font, "Helvetica")
        self.assertEqual(cards.hourly_plot.face.size, 18)
        self.assertEqual(cards.hours, 18)
        self.assertEqual(cards.days, 7)
        self.assertEqual(cards.daily_plot.value, "temperature")
        self.assertEqual(cards.daily_plot.step, 1)
        self.assertEqual(cards.daily_plot.face.font, "Roboto")
        self.assertEqual(cards.daily_plot.face.size, 16)
        self.assertEqual(cards.brightness, 1.8)
        self.assertAlmostEqual(cards.radar_transparency, 0.47)

    def test_plot_font_and_size_override_the_forecast_card(self):
        cfg = self._load(
            "\n".join(
                [
                    "cards:",
                    "  nexthours_plot:",
                    "    value: temperature",
                    "    font: Georgia",
                    "    size: 22",
                    "  nexthours:",
                    "    font: Helvetica",
                    "    size: 18",
                    "  nextdays:",
                    "    font: Roboto",
                    "    size: 16",
                    "  nextdays_plot:",
                    "    value: temperature",
                    "    font: Nimbus Sans",
                    "    size: 12",
                ]
            )
        )
        cards = cfg.cards
        self.assertEqual(cards.hourly.font, "Helvetica")
        self.assertEqual(cards.hourly.size, 18)
        self.assertEqual(cards.hourly_plot.face.font, "Georgia")
        self.assertEqual(cards.hourly_plot.face.size, 22)
        self.assertEqual(cards.hourly_plot.face.textcolor, cards.hourly.textcolor)
        self.assertEqual(cards.daily.font, "Roboto")
        self.assertEqual(cards.daily.size, 16)
        self.assertEqual(cards.daily_plot.face.font, "Nimbus Sans")
        self.assertEqual(cards.daily_plot.face.size, 12)
        self.assertEqual(cards.daily_plot.face.labelcolor, cards.daily.labelcolor)

    def test_background_is_off_until_set(self):
        cfg = self._load(
            "\n".join(
                [
                    "cards:",
                    "  current:",
                    "    background: 1",
                    "    background_opacity: 0.3",
                    "  nexthours:",
                    "    background: 0",
                    "  nextdays:",
                    "    size: 16",
                ]
            )
        )
        self.assertEqual(cfg.cards.current.background, 1)
        self.assertAlmostEqual(cfg.cards.current.background_opacity, 0.3)
        self.assertEqual(cfg.cards.hourly.background, 0)
        self.assertAlmostEqual(cfg.cards.hourly.background_opacity, 0.55)
        self.assertEqual(cfg.cards.daily.background, 0)
        self.assertAlmostEqual(cfg.cards.daily.background_opacity, 0.55)
        with self.assertRaises(ConfigError) as raised:
            self._load("cards:\n  current:\n    background: 2\n")
        self.assertIn("photograph", str(raised.exception))
        with self.assertRaises(ConfigError) as opaque:
            self._load("cards:\n  nexthours:\n    background_opacity: 1.4\n")
        self.assertIn("full strength", str(opaque.exception))

    def test_nexthours_text_scales_multiply_size(self):
        cfg = self._load(
            "\n".join(
                [
                    "cards:",
                    "  nexthours:",
                    "    size: 20",
                    "    title_scale: 1",
                    "    hour_scale: 1.25",
                    "    value_scale: 0.5",
                    "    precipitation_prob_scale: 2",
                    "  nexthours_plot:",
                    "    value: temperature",
                    "    frequency: 1h",
                ]
            )
        )
        scales = cfg.cards.hourly.scales
        self.assertEqual(scales.title_scale, 1.0)
        self.assertAlmostEqual(scales.hour_scale, 1.25)
        self.assertAlmostEqual(scales.value_scale, 0.5)
        self.assertAlmostEqual(scales.precipitation_prob_scale, 2.0)
        self.assertEqual(cfg.cards.hourly_plot.face.scales.title_scale, 1.0)
        self.assertAlmostEqual(cfg.cards.hourly_plot.face.scales.value_scale, 0.85)
        self.assertAlmostEqual(cfg.cards.hourly_plot.face.scales.time_scale, 0.85)
        omitted = self._load("cards:\n  nexthours:\n    size: 16\n")
        self.assertEqual(omitted.cards.hourly.scales.hour_scale, 1.0)
        self.assertEqual(omitted.cards.hourly.scales.precipitation_prob_scale, 1.0)
        with self.assertRaises(ConfigError) as low:
            self._load("cards:\n  nexthours:\n    title_scale: 0\n")
        self.assertIn("size", str(low.exception))
        with self.assertRaises(ConfigError) as elsewhere:
            self._load("cards:\n  current:\n    hour_scale: 2\n")
        self.assertIn("not a text class", str(elsewhere.exception))

    def test_current_daily_and_plot_text_scales(self):
        cfg = self._load(
            "\n".join(
                [
                    "cards:",
                    "  current:",
                    "    place_scale: 2",
                    "    value_scale: 4",
                    "    fact_scale: 0.8",
                    "  nextdays:",
                    "    day_scale: 1.4",
                    "    precip_scale: 0.5",
                    "  nextdays_plot:",
                    "    value: temperature",
                    "    time_scale: 1.5",
                ]
            )
        )
        current = cfg.cards.current.scales
        self.assertEqual(current.place_scale, 2.0)
        self.assertEqual(current.value_scale, 4.0)
        self.assertAlmostEqual(current.fact_scale, 0.8)
        self.assertAlmostEqual(current.condition_scale, 1.3)
        daily = cfg.cards.daily.scales
        self.assertAlmostEqual(daily.day_scale, 1.4)
        self.assertAlmostEqual(daily.precip_scale, 0.5)
        self.assertAlmostEqual(daily.high_scale, 1.2)
        self.assertEqual(daily.title_scale, 1.0)
        plot = cfg.cards.daily_plot.face.scales
        self.assertAlmostEqual(plot.time_scale, 1.5)
        self.assertAlmostEqual(plot.value_scale, 0.85)
        self.assertEqual(plot.title_scale, 1.0)
        bare = self._load("cards:\n  current:\n    size: 16\n  nextdays:\n    size: 12\n")
        self.assertAlmostEqual(bare.cards.current.scales.value_scale, 3.2)
        self.assertAlmostEqual(bare.cards.daily.scales.precip_scale, 0.9)
        with self.assertRaises(ConfigError) as plot_key:
            self._load("cards:\n  nexthours_plot:\n    value: temperature\n    place_scale: 2\n")
        self.assertIn("not a text class", str(plot_key.exception))

    def test_background_set_selects_a_data_directory(self):
        cfg = self._load("cards:\n  background_set: grok-generated\n")
        self.assertEqual(cfg.cards.background_set, "grok-generated")
        omitted = self._load("cards:\n  current:\n    size: 16\n")
        self.assertEqual(omitted.cards.background_set, "gnome-weather")
        with self.assertRaises(ConfigError) as missing:
            self._load("cards:\n  background_set: missing-pictures\n")
        self.assertIn("data/backgrounds/", str(missing.exception))

    def test_icon_set_selects_kivy_or_a_gw_directory(self):
        cfg = self._load("cards:\n  icon_set: kivy\n")
        self.assertEqual(cfg.cards.icon_set, "kivy")
        omitted = self._load("cards:\n  current:\n    size: 16\n")
        self.assertEqual(omitted.cards.icon_set, "kivy")
        for name in ("gw-flat", "gw-v1", "gw-v2", "gw-v3"):
            chosen = self._load(f"cards:\n  icon_set: {name}\n")
            self.assertEqual(chosen.cards.icon_set, name)
        with self.assertRaises(ConfigError) as other:
            self._load("cards:\n  icon_set: google\n")
        self.assertIn("gw-v1", str(other.exception))

    def test_suggestion_list_form_and_typo_keys(self):
        cfg = self._load(
            "\n".join(
                [
                    "Cards:",
                    "  12hours_plot:",
                    "    -",
                    "      value: temperature",
                    "  5days:",
                    "    -",
                    "      font: Georgia",
                    "      labelcolor: turquise",
                    "  5days_plot:",
                    "    -",
                    "      value: precipitation",
                    "      frequency: 1d",
                    "  maps:",
                    "    -",
                    "      terrain_brightnewss: 2",
                    "      radar_transparency: 0.47",
                ]
            )
        )
        cards = cfg.cards
        self.assertIsNone(cards.current)
        self.assertIsNone(cards.hourly)
        self.assertEqual(cards.hourly_plot.step, 1)
        self.assertEqual(cards.hourly_plot.face.size, 14)
        self.assertEqual(cards.daily.font, "Georgia")
        self.assertEqual(cards.daily.labelcolor, cards.daily_plot.face.labelcolor)
        self.assertEqual(cards.daily_plot.value, "precipitation")
        self.assertEqual(cards.hours, 12)
        self.assertEqual(cards.days, 5)
        self.assertEqual(cards.brightness, 2.0)
        self.assertAlmostEqual(cards.radar_transparency, 0.47)

    def test_bad_plot_and_map_values(self):
        with self.assertRaises(ConfigError):
            self._load("cards:\n  nexthours_plot:\n    value: humidity\n")
        with self.assertRaises(ConfigError) as daily_chance:
            self._load("cards:\n  nextdays_plot:\n    value: precip_probability\n")
        self.assertIn("precipitation", str(daily_chance.exception))
        with self.assertRaises(ConfigError) as hours:
            self._load("cards:\n  nexthours_plot:\n    value: temperature\n    frequency: 1d\n")
        self.assertIn("hours", str(hours.exception))
        with self.assertRaises(ConfigError) as wide:
            self._load(
                "cards:\n  nexthours:\n    hours: 6\n  nexthours_plot:\n    value: temperature\n    frequency: 12h\n"
            )
        self.assertIn("6", str(wide.exception))
        with self.assertRaises(ConfigError):
            self._load("cards:\n  nexthours:\n    hours: 12\n  nexthours_plot:\n    hours: 24\n    value: temperature\n")
        with self.assertRaises(ConfigError):
            self._load("cards:\n  nextdays:\n    days: 20\n")
        counted = self._load("cards:\n  12hours:\n    hours: 10\n  5days_plot:\n    days: 4\n    value: temperature\n")
        self.assertEqual(counted.cards.hours, 10)
        self.assertEqual(counted.cards.days, 4)
        with self.assertRaises(ConfigError) as bright:
            self._load("cards:\n  map:\n    brightness: 0.25\n")
        self.assertIn("lighten", str(bright.exception))
        with self.assertRaises(ConfigError):
            self._load("cards:\n  map:\n    radar_transparency: 2\n")


class PlotSeriesTests(unittest.TestCase):
    def _hours(self):
        start = datetime(2026, 5, 1, 8, tzinfo=timezone.utc)
        return tuple(
            HourPoint(start + timedelta(hours=index), float(index), 1, float(index * 5))
            for index in range(12)
        )

    def _days(self):
        origin = datetime(2026, 5, 1, tzinfo=timezone.utc).date()
        return tuple(
            DayPoint(origin + timedelta(days=index), 1, 20 + index, 10 + index, float(index))
            for index in range(5)
        )

    def test_frequency_steps_and_band_heights(self):
        self.assertEqual(parse_frequency("1h", "hour"), 1)
        self.assertEqual(parse_frequency("hourly", "hour"), 1)
        self.assertEqual(parse_frequency("2h", "hour"), 2)
        self.assertEqual(parse_frequency("1d", "day"), 1)
        self.assertEqual(parse_frequency("24h", "hour"), 24)
        self.assertEqual(horizon_title(12, "hour"), "Next 12 hours")
        self.assertEqual(horizon_title(1, "day"), "Next 1 day")
        with self.assertRaises(ValueError):
            parse_frequency("1d", "hour")
        with self.assertRaises(ValueError):
            parse_frequency("1h", "day")
        top, daily, plot = band_weights(True, True)
        self.assertEqual(top / 2, daily)
        self.assertEqual(daily, plot)
        self.assertEqual(band_weights(False, False), (0.58, 1.0, 0.0))
        self.assertEqual(band_weights(True, False)[2], 0.0)
        self.assertEqual(band_weights(False, True)[0], 0.58)

    def test_hourly_step_and_daily_high_low(self):
        hourly = chart_for("temperature", 2, "hour", self._hours(), self._days(), "metric")
        self.assertEqual(hourly.title, "Temperature, °C · every 2 hours")
        self.assertEqual(hourly.labels, ("08", "10", "12", "14", "16", "18"))
        self.assertEqual(hourly.series[0].values, (0, 2, 4, 6, 8, 10))
        self.assertLess(hourly.y_min, 0)
        self.assertGreater(hourly.y_max, 10)
        chance = chart_for("precipitation", 1, "hour", self._hours(), (), "metric")
        self.assertEqual(chance.title, "Chance of rain, %")
        self.assertEqual(chance.y_kind, "percent")
        self.assertEqual(chance.y_min, 0)
        self.assertEqual(chance.y_max, 100)
        self.assertEqual(chance.series[0].values[1], 5)
        daily = chart_for("temperature", 1, "day", (), self._days(), "imperial")
        self.assertEqual(daily.title, "High and low, °F")
        self.assertEqual(daily.series[0].name, "High")
        self.assertEqual(daily.series[1].values, (10, 11, 12, 13, 14))
        self.assertLess(daily.y_min, 10)
        self.assertGreater(daily.y_max, 24)
        rain = chart_for("precipitation", 2, "day", (), self._days(), "metric")
        self.assertEqual(rain.title, "Precipitation, mm · every 2 days")
        self.assertEqual(rain.series[0].values, (0, 2, 4))
        self.assertEqual(rain.y_min, 0)
        self.assertGreater(rain.y_max, 4)


class _CommandResult:
    def __init__(self, code: int, stdout: str = ""):
        self.returncode = code
        self.stdout = stdout


class SleepTests(unittest.TestCase):
    def test_both_clock_styles_and_the_sample_file(self):
        evening = parse_sleeptime("10:20PM to 5:05AM")
        hours = parse_sleeptime("22:00 to 06:42")
        spaced = parse_sleeptime("  10:20 pm  to  5:05 am ")
        self.assertEqual(evening, SleepWindow(22 * 60 + 20, 5 * 60 + 5, "10:20PM to 5:05AM"))
        self.assertEqual(spaced.start, evening.start)
        self.assertEqual(spaced.end, evening.end)
        self.assertEqual(hours.start, 22 * 60)
        self.assertEqual(hours.end, 6 * 60 + 42)
        self.assertEqual(parse_sleeptime("12:00AM to 12:00PM").start, 0)
        self.assertEqual(parse_sleeptime("12:00AM to 12:00PM").end, 12 * 60)
        self.assertEqual(parse_sleeptime("12:30PM to 1:00PM").start, 12 * 60 + 30)
        self.assertIsNone(parse_sleeptime(None))
        self.assertIsNone(parse_sleeptime(""))
        for bad in ("later", "25:00 to 01:00", "10:20PM to 10:20PM", "13:00PM to 2:00AM", 22, "10:20PM - 5:05AM"):
            with self.assertRaises(ValueError):
                parse_sleeptime(bad)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(
                "location:\n  latitude: 1\n  longitude: 2\nsleeptime: 25:00 to 01:00\n",
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as caught:
                load_config(path)
            self.assertIn("10:20PM to 5:05AM", str(caught.exception))
            self.assertIn("22:00 to 06:42", str(caught.exception))
        example = load_config(CONFIG_PATH.with_name("config.example.yaml"))
        self.assertEqual(example.sleeptime.start, evening.start)
        self.assertEqual(example.sleeptime.end, evening.end)
        self.assertEqual(example.refresh_minutes, 10)
        self.assertEqual(example.sun_refresh_minutes, 60)

    def test_overnight_and_daytime_windows_flip_on_the_minute(self):
        windows = (
            parse_sleeptime("10:20PM to 5:05AM"),
            parse_sleeptime("22:00 to 06:42"),
            parse_sleeptime("09:00 to 17:00"),
        )
        for window in windows:
            day = datetime(2026, 12, 17)
            previous = None
            for minute in range(24 * 60):
                moment = day + timedelta(minutes=minute)
                asleep = in_sleep(window, moment)
                if previous is not None and asleep != previous:
                    self.assertIn(minute, (window.start, window.end))
                nxt = next_change(window, moment)
                self.assertIsNotNone(nxt)
                self.assertGreater(nxt, moment)
                self.assertNotEqual(in_sleep(window, nxt), asleep)
                before = nxt - timedelta(minutes=1)
                if before >= moment:
                    self.assertEqual(in_sleep(window, before), asleep)
                previous = asleep

    def test_a_touch_during_sleep_buys_five_minutes(self):
        window = parse_sleeptime("10:20PM to 5:05AM")
        night = datetime(2026, 12, 17, 23, 10)
        deadline = touch_during_sleep(window, night, asleep=True, peek_until=None)
        self.assertEqual(deadline, night + timedelta(minutes=PEEK_MINUTES))
        later = night + timedelta(minutes=4)
        extended = touch_during_sleep(window, later, asleep=False, peek_until=deadline)
        self.assertEqual(extended, later + timedelta(minutes=PEEK_MINUTES))
        morning = datetime(2026, 12, 18, 5, 2)
        late = touch_during_sleep(window, morning, asleep=True, peek_until=None)
        self.assertEqual(late, morning + timedelta(minutes=5))
        afternoon = datetime(2026, 12, 17, 15, 30)
        self.assertIsNone(touch_during_sleep(window, afternoon, asleep=False, peek_until=None))
        self.assertEqual(
            sleep_action(in_window=True, asleep=False, peek_until=deadline, moment=later),
            "hold",
        )
        self.assertEqual(
            sleep_action(in_window=True, asleep=False, peek_until=None, moment=night),
            "sleep",
        )
        self.assertEqual(
            sleep_action(
                in_window=False,
                asleep=False,
                peek_until=None,
                moment=late + timedelta(minutes=5),
            ),
            "stay",
        )
        self.assertEqual(
            sleep_action(in_window=False, asleep=True, peek_until=None, moment=afternoon),
            "wake",
        )

    def test_panel_power_leaves_the_mac_display_alone(self):
        calls: list[list[str]] = []

        def run(args):
            calls.append(args)
            return _CommandResult(0)

        self.assertIsNone(
            set_panel_power(False, run=run, platform="darwin", backlight_root=Path("/missing"))
        )
        self.assertEqual(calls, [])

    def test_panel_power_blanks_with_wlopm_and_leaves_the_session_up(self):
        calls: list[list[str]] = []

        def run(args):
            calls.append(args)
            if args[:1] == ["wlopm"]:
                return _CommandResult(0, "")
            return _CommandResult(1, "")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            panel = root / "panel"
            panel.mkdir()
            power = panel / "bl_power"
            power.write_text("0", encoding="utf-8")
            tool = set_panel_power(False, run=run, platform="linux", backlight_root=root)
            self.assertEqual(tool, "wlopm")
            self.assertEqual(power.read_text(encoding="utf-8"), "4")
            self.assertEqual(calls, [["wlopm", "--off", "*"]])

    def test_panel_power_does_not_disable_the_output_without_wlopm(self):
        calls: list[list[str]] = []

        def run(args):
            calls.append(args)
            return _CommandResult(1, "")

        tool = set_panel_power(True, run=run, platform="linux", backlight_root=Path("/missing"))
        self.assertIsNone(tool)
        self.assertEqual(calls, [["wlopm", "--on", "*"]])

    def test_sdl_does_not_query_xrandr_after_the_panel_powers_down(self):
        import os

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SDL_VIDEO_X11_XRANDR", None)
            skip_xrandr(platform="linux")
            self.assertEqual(os.environ["SDL_VIDEO_X11_XRANDR"], "0")
            os.environ["SDL_VIDEO_X11_XRANDR"] = "1"
            skip_xrandr(platform="darwin")
            self.assertEqual(os.environ["SDL_VIDEO_X11_XRANDR"], "1")


class ApiConfigTests(unittest.TestCase):
    def test_the_sample_file_names_the_current_providers(self):
        cfg = load_config(CONFIG_PATH.parent / "config.example.yaml")
        self.assertEqual(cfg.apis.news.provider, "thenewsapi")
        self.assertEqual(cfg.apis.weather.provider, "open-meteo")
        self.assertEqual(cfg.apis.maps.provider, "mapbox")
        self.assertEqual(cfg.apis.radar.provider, "rainviewer")
        self.assertEqual(cfg.apis.geocoding.provider, "locationiq")
        self.assertIsNone(cfg.apis.maps.limit)
        self.assertEqual(cfg.mapbox_token, "")
        self.assertEqual(cfg.news.cache_hours, 12)
        self.assertEqual(cfg.news.rows, ())

    def test_service_blocks_replace_the_old_token_list(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 1",
                        "  longitude: 2",
                        "News:",
                        "  Provider: TheNewsAPI",
                        "  ApiToken: news-key",
                        "  Limit: 25",
                        "  TimeLimit: 1d",
                        "Weather:",
                        "  Provider: OpenMeteo",
                        "Maps:",
                        "  ApiToken: map-key",
                        "tokens:",
                        "  mapbox: old-map",
                        "  thenewsapi: old-news",
                        "  tomorrow: ignored",
                    ]
                ),
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertEqual(cfg.apis.news.provider, "thenewsapi")
            self.assertEqual(cfg.apis.news.api_token, "news-key")
            self.assertEqual(cfg.apis.news.limit, 25)
            self.assertEqual(cfg.apis.news.time_limit, 24 * 60 * 60)
            self.assertEqual(cfg.apis.news.time_limit_text, "1d")
            self.assertEqual(cfg.thenews_token, "news-key")
            self.assertEqual(cfg.apis.weather.provider, "open-meteo")
            self.assertEqual(cfg.apis.weather.api_token, "")
            self.assertEqual(cfg.apis.maps.api_token, "map-key")
            self.assertEqual(cfg.mapbox_token, "map-key")
            self.assertEqual(cfg.apis.radar.provider, "rainviewer")
            self.assertEqual(cfg.apis.geocoding.provider, "locationiq")
            self.assertEqual(cfg.locationiq_token, "")

    def test_the_ticker_list_is_not_the_news_api(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 1",
                        "  longitude: 2",
                        "tokens:",
                        "  thenewsapi: token-value",
                        "news:",
                        "  rows:",
                        "    - country: USA",
                        "      language: English",
                        "      class: top",
                    ]
                ),
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertEqual(cfg.apis.news.provider, "thenewsapi")
            self.assertEqual(cfg.thenews_token, "token-value")
            self.assertEqual(cfg.news.rows[0].country, "USA")

    def test_an_unknown_provider_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 1",
                        "  longitude: 2",
                        "Weather:",
                        "  Provider: tomorrow",
                    ]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as caught:
                load_config(path)
            self.assertIn("not supported", str(caught.exception))
            self.assertIn("open-meteo", str(caught.exception))

    def test_a_budget_needs_both_fields_and_a_real_window(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 1",
                        "  longitude: 2",
                        "News:",
                        "  Limit: 25",
                    ]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as caught:
                load_config(path)
            self.assertIn("both Limit and TimeLimit", str(caught.exception))
            path.write_text(
                "\n".join(
                    [
                        "location:",
                        "  latitude: 1",
                        "  longitude: 2",
                        "Maps:",
                        "  Limit: 10",
                        "  TimeLimit: 1 week",
                    ]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as caught:
                load_config(path)
            self.assertIn("30m", str(caught.exception))


class _Tap:
    def __init__(self, uid, sx, sy, started):
        self.uid = uid
        self.sx = sx
        self.sy = sy
        self.time_start = started


class DuplicateTouchTests(unittest.TestCase):
    def test_one_tap_from_two_devices_is_kept_once(self):
        filt = DropDuplicateTouch()
        mouse = _Tap("mouse", 0.40, 0.20, 10.0)
        copy = _Tap("touch", 0.402, 0.201, 10.01)
        kept = filt.process(
            [("begin", mouse), ("begin", copy), ("end", mouse), ("end", copy)]
        )
        self.assertEqual([touch.uid for _kind, touch in kept], ["mouse", "mouse"])

    def test_a_pinch_keeps_both_fingers(self):
        filt = DropDuplicateTouch()
        first = _Tap("a", 0.30, 0.50, 10.0)
        second = _Tap("b", 0.55, 0.50, 10.01)
        kept = filt.process([("begin", first), ("begin", second)])
        self.assertEqual([touch.uid for _kind, touch in kept], ["a", "b"])

    def test_a_later_tap_on_the_same_key_is_kept(self):
        filt = DropDuplicateTouch()
        first = _Tap("a", 0.40, 0.20, 10.0)
        second = _Tap("b", 0.40, 0.20, 10.20)
        kept = filt.process(
            [("begin", first), ("end", first), ("begin", second), ("end", second)]
        )
        self.assertEqual([touch.uid for _kind, touch in kept], ["a", "a", "b", "b"])

    def test_a_copy_that_arrives_in_the_next_batch_is_dropped(self):
        filt = DropDuplicateTouch()
        mouse = _Tap("mouse", 0.40, 0.20, 10.0)
        copy = _Tap("touch", 0.40, 0.20, 10.02)
        first = filt.process([("begin", mouse)])
        second = filt.process([("begin", copy), ("end", mouse), ("end", copy)])
        self.assertEqual([touch.uid for _kind, touch in first], ["mouse"])
        self.assertEqual([touch.uid for _kind, touch in second], ["mouse"])

    def test_xinput_is_not_queried(self):
        import kivy.input.providers.probesysfs as probesysfs

        original = probesysfs.query_xinput
        previous = probesysfs._cache_xinput
        ran = []

        def boom():
            ran.append(True)

        probesysfs.query_xinput = boom
        probesysfs._cache_xinput = None
        try:
            skip_xinput()
            probesysfs.query_xinput()
            self.assertEqual(ran, [])
            self.assertEqual(probesysfs._cache_xinput, [])
        finally:
            probesysfs.query_xinput = original
            probesysfs._cache_xinput = previous


class LogStampTests(unittest.TestCase):
    def test_every_log_line_starts_with_a_timestamp(self):
        import logging
        import re

        install_log_timestamps()
        import kivy.logger  # noqa: F401  (handlers exist only after this)

        install_log_timestamps()
        message = "Sleep marker for the log stamp"
        logger = logging.getLogger("piherald.test.logstamp")
        record = logger.makeRecord(logger.name, logging.INFO, __file__, 1, message, (), None)
        console = _kivy_handler("ConsoleHandler")
        line = console.format(record)
        self.assertRegex(line, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[INFO")
        self.assertIn(message, line)
        self.assertEqual(len(re.findall(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", line)), 1)

        stderr_record = logger.makeRecord(
            logger.name, logging.WARNING, __file__, 1, "stderr: panel stayed off", (), None
        )
        self.assertTrue(console.filter(stderr_record))
        stderr_line = console.format(stderr_record)
        self.assertRegex(stderr_line, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[WARNING\]")
        self.assertIn("panel stayed off", stderr_line)

        file_handler = _kivy_handler("FileHandler")
        self.assertEqual(file_handler.format(record), line)
        import io

        saved = type(file_handler).fd
        buf = io.StringIO()
        type(file_handler).fd = buf
        try:
            file_handler._write_message(record)
        finally:
            type(file_handler).fd = saved
        self.assertEqual(buf.getvalue(), line + "\n")

    def test_a_traceback_keeps_its_timestamp(self):
        import logging
        import sys

        install_log_timestamps()
        import kivy.logger  # noqa: F401

        install_log_timestamps()
        logger = logging.getLogger("piherald.test.logstamp.trace")
        try:
            raise RuntimeError("display did not wake")
        except RuntimeError:
            record = logger.makeRecord(
                logger.name,
                logging.ERROR,
                __file__,
                1,
                "Weather refresh failed",
                (),
                sys.exc_info(),
            )
        line = _kivy_handler("ConsoleHandler").format(record)
        self.assertRegex(line.splitlines()[0], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[ERROR")
        self.assertIn("RuntimeError: display did not wake", line)

    def test_startup_lines_in_the_log_file_are_stamped(self):
        import subprocess
        import sys

        code = (
            "import re\n"
            "from pathlib import Path\n"
            "from piherald.log import install_log_timestamps\n"
            "install_log_timestamps()\n"
            "import kivy.logger\n"
            "lines = Path(kivy.logger.FileHandler.filename).read_text().splitlines()\n"
            "if not lines:\n"
            "    raise SystemExit('log file is empty')\n"
            "for line in lines:\n"
            "    if not re.match(r'\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2} \\[', line):\n"
            "        raise SystemExit(line)\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_a_formatter_that_already_has_a_time_is_not_stamped_twice(self):
        import logging
        import re

        install_log_timestamps()
        record = logging.getLogger("piherald.test.logstamp.once").makeRecord(
            "piherald.test.logstamp.once", logging.INFO, __file__, 1, "once", (), None
        )
        stamped = logging.Formatter("%(asctime)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
        plain = logging.Formatter("%(message)s")
        self.assertEqual(len(re.findall(r"\d{4}-\d{2}-\d{2}", stamped.format(record))), 1)
        self.assertRegex(plain.format(record), r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} once$")


def _kivy_handler(name: str):
    import logging

    for handler in logging.root.handlers:
        if type(handler).__module__ == "kivy.logger" and type(handler).__name__ == name:
            return handler
    raise AssertionError(f"no kivy {name}")


class CrawlSplitTests(unittest.TestCase):
    def test_pieces_join_back_and_stay_within_the_limit(self):
        text = "    •    ".join(f"Headline number {index} from a long source" for index in range(25))
        pieces = split_crawl(text, 40)
        self.assertGreater(len(pieces), 1)
        self.assertEqual("".join(pieces), text)
        self.assertTrue(all(len(piece) <= 40 for piece in pieces))
        self.assertEqual(split_crawl("", 10), [])
        self.assertEqual(split_crawl("short", 10), ["short"])


class QuotaTests(unittest.TestCase):
    def tearDown(self):
        reset_budget()

    def _config(self, directory: str, body: str) -> Path:
        path = Path(directory) / "config.yaml"
        path.write_text(
            "location:\n  latitude: 1\n  longitude: 2\n" + body,
            encoding="utf-8",
        )
        return path

    def test_an_empty_limit_is_not_counted(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = load_config(self._config(directory, "Weather:\n  Provider: open-meteo\n"))
            install_budget(cfg.apis, Path(directory) / "quota.json")
            take("weather")
            take("weather")

    def test_the_window_drops_old_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = load_config(
                self._config(directory, "Maps:\n  Provider: mapbox\n  Limit: 2\n  TimeLimit: 1h\n")
            )
            quota_path = Path(directory) / "quota.json"
            install_budget(cfg.apis, quota_path)
            take("maps", now=0)
            take("maps", now=1_000)
            with self.assertRaises(QuotaError) as caught:
                take("maps", now=2_000)
            self.assertEqual(caught.exception.resume_at, 3_600)
            saved = json.loads(quota_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["mapbox"]["started"], 0)
            self.assertEqual(saved["mapbox"]["calls"], [0, 1_000])
            self.assertTrue(saved["mapbox"]["stopped"])
            with self.assertRaises(QuotaError):
                take("maps", now=3_500)
            take("maps", now=3_600)
            restarted = json.loads(quota_path.read_text(encoding="utf-8"))
            self.assertEqual(restarted["mapbox"]["started"], 3_600)
            self.assertEqual(restarted["mapbox"]["calls"], [3_600])
            self.assertFalse(restarted["mapbox"]["stopped"])

    def test_news_stops_before_the_network(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = load_config(
                self._config(
                    directory,
                    "News:\n  Provider: thenewsapi\n  ApiToken: secret\n  Limit: 1\n  TimeLimit: 1d\n",
                )
            )
            install_budget(cfg.apis, Path(directory) / "quota.json")
            take("news")
            row = NewsRow("USA", "us", "en", "top")
            with patch("piherald.news.requests.get") as get:
                with self.assertRaises(NewsError) as caught:
                    fetch_payload("secret", row)
            get.assert_not_called()
            self.assertIn("call limit", str(caught.exception))
            self.assertNotIn("secret", str(caught.exception))


class ApiCacheTests(unittest.TestCase):
    def test_a_missed_connection_uses_the_saved_response(self):
        import requests

        from piherald.api_cache import CACHE_FILE
        from piherald.http_client import get_json
        from piherald.news import _request_json

        payload = {"timezone": "America/Denver", "current": {"temperature_2m": 70}}
        news = {"data": [{"title": "Saved headline", "source": "Wire"}]}

        class _Response:
            status_code = 200

            def __init__(self, body):
                self._body = body

            def json(self):
                return self._body

            def raise_for_status(self):
                return None

        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "api.yaml"
            with patch("piherald.api_cache.CACHE_FILE", cache_file):
                calls = {"n": 0}

                def get(*_args, **_kwargs):
                    calls["n"] += 1
                    if calls["n"] == 1:
                        return _Response(payload)
                    raise requests.ConnectionError("down")

                with patch("piherald.http_client.requests.get", get):
                    self.assertEqual(
                        get_json(
                            "https://api.open-meteo.com/v1/forecast",
                            {"latitude": "35.62942", "key": "secret-token"},
                        ),
                        payload,
                    )
                    with self.assertLogs("piherald.api", level="WARNING") as logs:
                        again = get_json(
                            "https://api.open-meteo.com/v1/forecast",
                            {"latitude": "35.62942", "key": "secret-token"},
                        )
                self.assertEqual(again, payload)
                self.assertEqual(len(logs.records), 1)
                self.assertIsNone(logs.records[0].exc_info)
                self.assertIn("api.open-meteo.com", logs.records[0].getMessage())
                self.assertIn("ConnectionError", logs.records[0].getMessage())
                stored = cache_file.read_text(encoding="utf-8")
                self.assertNotIn("secret-token", stored)
                self.assertIn("America/Denver", stored)

                with self.assertRaises(DataError):
                    with patch("piherald.http_client.requests.get", side_effect=requests.ConnectionError("down")):
                        get_json("https://api.open-meteo.com/v1/forecast", {"latitude": "1"})

                def news_get(*_args, **_kwargs):
                    calls["news"] = calls.get("news", 0) + 1
                    if calls["news"] == 1:
                        return _Response(news)
                    raise requests.ConnectionError("down")

                with patch("piherald.news.requests.get", news_get):
                    first = _request_json(
                        "https://api.thenewsapi.com/v1/news/top",
                        {"api_token": "secret-token", "locale": "us", "limit": 1},
                    )
                    with self.assertLogs("piherald.api", level="WARNING") as news_logs:
                        second = _request_json(
                            "https://api.thenewsapi.com/v1/news/top",
                            {"api_token": "secret-token", "locale": "us", "limit": 1},
                        )
                self.assertEqual(first, news)
                self.assertEqual(second, news)
                self.assertIn("api.thenewsapi.com", news_logs.records[0].getMessage())
                self.assertIn("unreachable", news_logs.records[0].getMessage())
                self.assertNotIn("secret-token", cache_file.read_text(encoding="utf-8"))
                self.assertEqual(CACHE_FILE.name, "api.yaml")


class BackgroundTests(unittest.TestCase):
    def test_each_state_has_a_photograph(self):
        self.assertEqual(background_path(0, False).name, "weather-clear.jpg")
        self.assertEqual(background_path(0, True).name, "weather-clear-night.jpg")
        self.assertEqual(background_path(2, True).name, "weather-few-clouds-night.jpg")
        self.assertEqual(background_path(3, True).name, "weather-overcast.jpg")
        self.assertEqual(background_path(45, False).name, "weather-fog.jpg")
        self.assertEqual(background_path(63, True).name, "weather-showers.jpg")
        self.assertEqual(background_path(73, False).name, "weather-snow.jpg")
        self.assertEqual(background_path(95, False).name, "weather-storm.jpg")
        grok = background_path(0, False, "grok-generated")
        gnome = background_path(0, False, "gnome-weather")
        self.assertEqual(grok.name, "weather-clear.jpg")
        self.assertNotEqual(grok.parent, gnome.parent)

    def test_night_follows_sunrise_and_sunset(self):
        zone = ZoneInfo("America/New_York")
        sunrise = datetime(2026, 6, 21, 5, 30, tzinfo=zone)
        sunset = datetime(2026, 6, 21, 20, 30, tzinfo=zone)
        noon = datetime(2026, 6, 21, 12, 0, tzinfo=zone)
        late = datetime(2026, 6, 21, 21, 0, tzinfo=zone)
        early = datetime(2026, 6, 21, 4, 0, tzinfo=zone)
        self.assertFalse(is_night(noon, sunrise, sunset))
        self.assertTrue(is_night(late, sunrise, sunset))
        self.assertTrue(is_night(early, sunrise, sunset))
        self.assertFalse(is_night(late, None, sunset))


class IconTests(unittest.TestCase):
    def test_night_file_follows_the_set(self):
        cases = (
            ("gw-flat", 0, "clear_day.svg", "clear_night.svg"),
            ("gw-flat", 1, "mostly_clear_day.svg", "mostly_clear_night.svg"),
            ("gw-flat", 2, "partly_cloudy_day.svg", "partly_cloudy_night.svg"),
            ("gw-flat", 45, "haze_fog_dust_smoke.svg", "haze_fog_dust_smoke.svg"),
            ("gw-flat", 61, "scattered_showers_day.svg", "scattered_showers_night.svg"),
            ("gw-flat", 63, "showers_rain.svg", "showers_rain.svg"),
            ("gw-flat", 66, "icy.svg", "icy.svg"),
            ("gw-flat", 73, "showers_snow.svg", "showers_snow.svg"),
            ("gw-flat", 85, "scattered_snow_showers_day.svg", "scattered_snow_showers_night.svg"),
            ("gw-flat", 95, "isolated_scattered_thunderstorms_day.svg", "isolated_scattered_thunderstorms_night.svg"),
            ("gw-v1", 0, "clear_day.svg", "clear_night.svg"),
            ("gw-v1", 1, "partly_cloudy_day.svg", "mostly_clear_night.svg"),
            ("gw-v1", 2, "partly_cloudy_day.svg", "partly_cloudy_night.svg"),
            ("gw-v1", 45, "haze_fog.svg", "haze_fog.svg"),
            ("gw-v1", 80, "scattered_rain_showers_day.svg", "scattered_rain_showers_night.svg"),
            ("gw-v1", 73, "snow_showers.svg", "snow_showers.svg"),
            ("gw-v1", 95, "thunderstorms_day.svg", "thunderstorms_night.svg"),
            ("gw-v2", 63, "rain_showers.svg", "rain_showers.svg"),
            ("gw-v2", 96, "strong_thunderstorms.svg", "strong_thunderstorms.svg"),
            ("gw-v3", 73, "scattered_snow_showers_day.svg", "scattered_snow_showers_night.svg"),
            ("gw-v3", 95, "thunderstorms_day.svg", "thunderstorms_night.svg"),
        )
        for icon_set, code, day, night in cases:
            self.assertEqual(icon_svg(icon_set, code, False).name, day, (icon_set, code))
            self.assertEqual(icon_svg(icon_set, code, True).name, night, (icon_set, code))

    def test_every_code_resolves_to_a_file(self):
        codes = (
            0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67,
            71, 73, 75, 77, 80, 81, 82, 85, 86, 95, 96, 99, 999,
        )
        for icon_set in ("gw-flat", "gw-v1", "gw-v2", "gw-v3"):
            for code in codes:
                for night in (False, True):
                    path = icon_svg(icon_set, code, night)
                    self.assertTrue(path.is_file(), path)
        self.assertIsNone(icon_svg("kivy", 0, True))

    def test_flat_dip_units_rasterize(self):
        svg = icon_svg("gw-flat", 0, True)
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory) / "moon.png"
            rasterize_svg(svg, dest)
            self.assertGreater(dest.stat().st_size, 1000)
            self.assertEqual(dest.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")


if __name__ == "__main__":
    unittest.main()
