from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from kivy.core.window import Window
from kivy.graphics import Color, Line, Rectangle
from kivy.lang import Builder
from kivy.metrics import dp, sp
from kivy.properties import ListProperty, NumericProperty, StringProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput
from kivy.uix.vkeyboard import VKeyboard
from kivy.uix.widget import Widget

from piherald.backgrounds import background_path, is_night
from piherald.config import CardFace, CardsConfig
from piherald.formatters import (
    format_clock,
    format_humidity,
    format_pop,
    format_precip,
    format_pressure,
    format_temp,
    short_place,
)
from piherald.geocode import place_query_changed
from piherald.models import DayPoint, HourPoint, Snapshot, SunTimes
from piherald.plots import band_weights, horizon_title
from piherald.ui.glyphs import WeatherIcon
from piherald.ui.mapview import MapWidget
from piherald.ui.theme import MUTED, TEXT, WARN, design_px
from piherald.wmo import weather_accent, weather_name

logger = logging.getLogger("piherald.ui")
_missing_fonts: set[str] = set()

_KV = Path(__file__).with_name("dashboard.kv")
_loaded = False


class Card(BoxLayout):
    background_source = StringProperty("")
    background_opacity = NumericProperty(0.55)
    _image_set = "gnome-weather"
    _icon_set = "kivy"

    def set_image_set(self, name: str) -> None:
        self._image_set = name

    def set_icon_set(self, name: str) -> None:
        self._icon_set = name
        self._refresh_icons()

    def _refresh_icons(self) -> None:
        return None


class Chip(Label):
    pass


class RoundButton(Button):
    pass


class Crosshair(Widget):
    """Marks the map point the other cards follow."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        with self.canvas:
            Color(0.95, 0.97, 1, 0.95)
            self._lines = [Line(points=[0, 0, 1, 0], width=1.5) for _ in range(4)]
        self.bind(pos=self._redraw, size=self._redraw)

    def _redraw(self, *_args) -> None:
        gap = dp(3.5)
        arm = min(self.width, self.height) / 2
        cx, cy = self.center
        segments = (
            [cx - arm, cy, cx - gap, cy],
            [cx + gap, cy, cx + arm, cy],
            [cx, cy - arm, cx, cy - gap],
            [cx, cy + gap, cx, cy + arm],
        )
        for line, points in zip(self._lines, segments):
            line.points = points


class PlaceField(TextInput):
    """The place name. A tap on the current card turns it into a search."""

    def __init__(self, **kwargs):
        self._committed = ""
        self._pending = ""
        self._cancel = False
        self.register_event_type("on_query")
        super().__init__(**kwargs)
        # Keys on the docked keyboard are outside this widget. Leave focus
        # alone for those touches, and close it ourselves for a tap elsewhere.
        self.unfocus_on_touch = False
        self.bind(focus=self._on_edit_focus)
        Window.bind(on_touch_up=self._on_window_touch)

    def on_query(self, query: str) -> None:
        pass

    def show_place(self, name: str) -> None:
        self._committed = " ".join((name or "").split())
        if self.focus or self._pending:
            return
        self.text = self._display()

    def show_resolved(self, name: str) -> None:
        self._pending = ""
        self.show_place(name)

    def cancel_pending(self) -> None:
        self._pending = ""
        if not self.focus:
            self.text = self._display()

    def apply_type(self, font: str, font_size: float, color: list, height: float) -> None:
        from piherald.fonts import resolve_font

        path = resolve_font(font)
        if font and font.strip().lower() not in {"", "roboto", "default"} and not path:
            if font not in _missing_fonts:
                _missing_fonts.add(font)
                logger.warning("Font %s is not installed. Using Roboto.", font)
        self.font_name = path or "Roboto"
        self.font_size = font_size
        self.foreground_color = list(color)
        self.cursor_color = list(color)
        self.height = height
        self._pad()

    def keyboard_on_key_down(self, window, keycode, text, modifiers):
        if keycode[1] == "escape":
            self._cancel = True
        return super().keyboard_on_key_down(window, keycode, text, modifiers)

    def _on_edit_focus(self, _instance, focused: bool) -> None:
        if focused:
            self._cancel = False
            # Start empty so the next character is the new place, not a deletion.
            self.text = ""
            return
        if self._cancel:
            self._cancel = False
            self._pending = ""
            self.text = self._display()
            return
        query = place_query_changed(self.text, self._committed)
        if query is None:
            self.text = self._display()
            return
        self._pending = query
        self.text = query
        self.dispatch("on_query", query)

    def _on_window_touch(self, _window, touch) -> None:
        if not self.focus:
            return
        button = getattr(touch, "button", "") or ""
        if button.startswith("scroll"):
            return
        card = self._card()
        if (card is not None and _hit(card, touch)) or _on_keyboard(touch):
            return
        self.focus = False

    def _card(self):
        parent = self.parent
        while parent is not None:
            if isinstance(parent, CurrentCard):
                return parent
            parent = parent.parent
        return None

    def _display(self) -> str:
        if not self._committed:
            return "—"
        return short_place(self._committed)

    def _pad(self) -> None:
        slack = max(0.0, (self.height - self.font_size * 1.15) / 2.0)
        self.padding = [0, slack, dp(4), slack]


def _hit(widget, touch) -> bool:
    """True when a window-coordinate touch lands on the widget."""
    local_x, local_y = widget.to_widget(touch.x, touch.y, relative=True)
    return 0 <= local_x <= widget.width and 0 <= local_y <= widget.height


def _on_keyboard(touch) -> bool:
    for child in Window.children:
        if isinstance(child, VKeyboard) and child.collide_point(*touch.pos):
            return True
    return False


class CurrentCard(Card):
    accent = ListProperty([0.45, 0.70, 0.95, 1])

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._face: CardFace | None = None
        self._status_warning = False
        self._weather_code: int | None = None
        self._night = False
        self.place_query = None
        Window.bind(height=self._on_height)

    def _relay_query(self, _field, query: str) -> None:
        if self.place_query is not None:
            self.place_query(query)

    def on_touch_down(self, touch):
        if self.disabled or not self.collide_point(*touch.pos):
            return super().on_touch_down(touch)
        button = getattr(touch, "button", "") or ""
        if button.startswith("scroll"):
            return super().on_touch_down(touch)
        super().on_touch_down(touch)
        field = self.ids.place_label
        if not field.focus:
            field.focus = True
        return True

    def apply_face(self, face: CardFace) -> None:
        self._face = face
        self._restyle()

    def show(self, snap: Snapshot) -> None:
        current = snap.current
        self._weather_code = current.weather_code
        self._night = is_night(
            datetime.now(ZoneInfo(snap.timezone)),
            snap.sun.sunrise,
            snap.sun.sunset,
        )
        self._apply_background()
        self.accent = weather_accent(current.weather_code)
        self.ids.place_label.show_place(snap.place)
        self._refresh_icons()
        self.ids.temp_label.text = format_temp(current.temperature, snap.units, with_unit=True)
        self.ids.condition_label.text = weather_name(current.weather_code)
        feels = format_temp(current.apparent_temperature, snap.units, with_unit=True)
        self.ids.feels_label.text = "" if current.apparent_temperature is None else f"Feels like {feels}"
        self.ids.sunrise_value.text = format_clock(snap.sun.sunrise)
        self.ids.sunset_value.text = format_clock(snap.sun.sunset)
        self.ids.moonrise_value.text = format_clock(snap.sun.moonrise)
        self.ids.moonset_value.text = format_clock(snap.sun.moonset)
        self.ids.pressure_value.text = format_pressure(current.pressure_hpa, snap.units)
        self.ids.humidity_value.text = format_humidity(current.humidity)
        phase = self.ids.phase_row
        if snap.sun.moon_phase:
            self.ids.phase_value.text = snap.sun.moon_phase
            phase.height = dp(22)
            phase.opacity = 1
        else:
            self.ids.phase_value.text = ""
            phase.height = 0
            phase.opacity = 0
        if self._face is not None:
            self._restyle()

    def show_status(self, text: str, warning: bool) -> None:
        self._status_warning = warning
        label = self.ids.status_label
        label.text = text
        if warning:
            label.color = WARN
        elif self._face is not None:
            label.color = list(self._face.labelcolor)
        else:
            label.color = MUTED
        label.height = dp(20) if text else 0
        label.opacity = 1 if text else 0
        if self._face is not None and text:
            status_px = _class_px(self._face, self._face.scales.status_scale)
            label.font_size = status_px
            label.height = _box(status_px, 0.9, 1.25)
            assign_font(label, self._face.font)

    def _on_height(self, *_args) -> None:
        if self._face is not None:
            self._restyle()

    def _restyle(self) -> None:
        face = self._face
        if face is None:
            return
        scales = face.scales
        text = list(face.textcolor)
        label = list(face.labelcolor)
        place_px = _class_px(face, scales.place_scale)
        self.ids.place_label.apply_type(face.font, place_px, text, _box(place_px, 1.5, 1.8))
        status = self.ids.status_label
        if status.text:
            status_px = _class_px(face, scales.status_scale)
            status.font_size = status_px
            status.height = _box(status_px, 0.9, 1.25)
            assign_font(status, face.font)
            if not self._status_warning:
                status.color = label
        else:
            status.height = 0
        value_px = _class_px(face, scales.value_scale)
        value_box = _box(value_px, 3.2, 3.6)
        _paint(self.ids.temp_label, face.font, value_px, text, None)
        self.ids.temp_row.height = value_box
        self.ids.now_glyph.width = value_box
        condition_px = _class_px(face, scales.condition_scale)
        _paint(self.ids.condition_label, face.font, condition_px, text, _box(condition_px, 1.3, 1.6))
        feels = self.ids.feels_label
        feels_px = _class_px(face, scales.feels_scale)
        _paint(feels, face.font, feels_px, label, _box(feels_px, 0.95, 1.3) if feels.text else 0)
        phase = self.ids.phase_row
        moon_px = _class_px(face, scales.moon_scale)
        shown = bool(self.ids.phase_value.text)
        _paint(self.ids.phase_caption, face.font, moon_px, label, None)
        _paint(self.ids.phase_value, face.font, moon_px, text, None)
        phase.height = _box(moon_px, 0.95, 1.3) if shown else 0
        phase.opacity = 1 if shown else 0
        captions = (
            self.ids.sunrise_caption,
            self.ids.sunset_caption,
            self.ids.moonrise_caption,
            self.ids.moonset_caption,
            self.ids.pressure_caption,
            self.ids.humidity_caption,
        )
        facts = (
            self.ids.sunrise_value,
            self.ids.sunset_value,
            self.ids.moonrise_value,
            self.ids.moonset_value,
            self.ids.pressure_value,
            self.ids.humidity_value,
        )
        caption_px = _class_px(face, scales.caption_scale)
        fact_px = _class_px(face, scales.fact_scale)
        for caption in captions:
            _paint(caption, face.font, caption_px, label, None)
        for fact in facts:
            _paint(fact, face.font, fact_px, text, None)
        row_height = _box(max(caption_px, fact_px), 1.05, 1.55)
        self.ids.facts.row_default_height = row_height
        self.ids.facts.height = row_height * 3
        self._apply_background()

    def _apply_background(self) -> None:
        face = self._face
        if face is None or not face.background or self._weather_code is None:
            self.background_source = ""
            return
        self.background_opacity = face.background_opacity
        path = background_path(self._weather_code, self._night, self._image_set)
        self.background_source = "" if path is None else str(path)

    def _refresh_icons(self) -> None:
        if "now_glyph" not in self.ids:
            return
        code = -1 if self._weather_code is None else self._weather_code
        self.ids.now_glyph.present(code, self._night, self._icon_set)


class HourlyCard(Card):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._face: CardFace | None = None
        self._snap: Snapshot | None = None
        Window.bind(height=self._on_height)

    def apply_face(self, face: CardFace) -> None:
        self._face = face
        self._restyle_title()
        if self._snap is not None:
            self.show(self._snap)

    def _refresh_icons(self) -> None:
        if self._snap is not None:
            self.show(self._snap)

    def set_hours(self, count: int) -> None:
        self.ids.title.text = horizon_title(count, "hour")

    def show(self, snap: Snapshot) -> None:
        self._snap = snap
        self._restyle_title()
        row = self.ids.row
        row.clear_widgets()
        if not snap.hourly:
            row.add_widget(_note("Hourly forecast is unavailable", self._face))
            return
        now = datetime.now(ZoneInfo(snap.timezone))
        for point in snap.hourly:
            row.add_widget(
                _hour_column(point, snap.units, now, self._face, snap.sun, self._image_set, self._icon_set)
            )

    def _restyle_title(self) -> None:
        if self._face is not None:
            _style_title(self.ids.title, self._face, self._face.scales.title_scale)

    def _on_height(self, *_args) -> None:
        if self._face is None:
            return
        self._restyle_title()
        if self._snap is not None:
            self.show(self._snap)


class DailyCard(Card):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._face: CardFace | None = None
        self._snap: Snapshot | None = None
        Window.bind(height=self._on_height)

    def apply_face(self, face: CardFace) -> None:
        self._face = face
        self._restyle_title()
        if self._snap is not None:
            self.show(self._snap)

    def _refresh_icons(self) -> None:
        if self._snap is not None:
            self.show(self._snap)

    def set_days(self, count: int) -> None:
        self.ids.title.text = horizon_title(count, "day")

    def show(self, snap: Snapshot) -> None:
        self._snap = snap
        self._restyle_title()
        row = self.ids.row
        row.clear_widgets()
        if not snap.daily:
            row.add_widget(_note("Daily forecast is unavailable", self._face))
            return
        for point in snap.daily:
            row.add_widget(_day_column(point, snap.units, self._face, self._image_set, self._icon_set))

    def _restyle_title(self) -> None:
        if self._face is not None:
            _style_title(self.ids.title, self._face, self._face.scales.title_scale)

    def _on_height(self, *_args) -> None:
        if self._face is None:
            return
        self._restyle_title()
        if self._snap is not None:
            self.show(self._snap)


class MapCard(Card):
    pass


class Dashboard(BoxLayout):
    def __init__(self, **kwargs):
        # Kv adds the cards during super(), and add_widget asks for this.
        self._still = None
        super().__init__(**kwargs)
        self._tickers: list = []
        self._cards: CardsConfig | None = None
        self._asleep = False
        self.wake_touch = None
        self.place_query = None
        self.ids.now_card.place_query = self._relay_place

    def cache_still_frame(self) -> None:
        """Draw the cards once and blit them while the tickers scroll."""
        if self._still is not None:
            return
        from piherald.ui.still import StillFrame

        self._still = StillFrame(self)

    def add_widget(self, widget, index=0, canvas=None):
        super().add_widget(widget, index=index, canvas=canvas)
        if self._still is not None and not getattr(widget, "scrolls", False):
            self._still.adopt(widget)

    def remove_widget(self, widget):
        if self._still is not None:
            self._still.release(widget)
        super().remove_widget(widget)

    @property
    def map(self) -> MapWidget:
        return self.ids.map_card.ids.map

    def configure_cards(self, cards: CardsConfig) -> None:
        """Apply type, show the configured plots, and style the map."""
        self._cards = cards
        for card in (self.ids.now_card, self.ids.hourly_card, self.ids.daily_card):
            card.set_image_set(cards.background_set)
            card.set_icon_set(cards.icon_set)
        self.ids.hourly_card.set_hours(cards.hours)
        self.ids.daily_card.set_days(cards.days)
        top, daily, daily_plot = band_weights(cards.hourly_plot is not None, cards.daily_plot is not None)
        self.ids.top_row.size_hint_y = top
        self.ids.daily_card.size_hint_y = daily
        hourly_plot = self.ids.hourly_plot
        if cards.hourly_plot is None:
            if hourly_plot.parent is not None:
                hourly_plot.parent.remove_widget(hourly_plot)
        else:
            hourly_plot.configure(cards.hourly_plot)
        plot = self.ids.daily_plot
        if cards.daily_plot is None:
            if plot.parent is not None:
                plot.parent.remove_widget(plot)
        else:
            plot.size_hint_y = daily_plot
            plot.configure(cards.daily_plot)
        if cards.current is not None:
            self.ids.now_card.apply_face(cards.current)
        if cards.hourly is not None:
            self.ids.hourly_card.apply_face(cards.hourly)
        if cards.daily is not None:
            self.ids.daily_card.apply_face(cards.daily)
        self.map.set_style(cards.brightness, 1.0 - cards.radar_transparency)

    def configure_tickers(self, news) -> None:
        """Add one card per news row. No rows leaves the layout unchanged."""
        if not news.rows:
            return
        from piherald.ui.ticker import NewsTickerCard

        for row in news.rows:
            card = NewsTickerCard(
                country=row.country,
                font_name=row.font,
                font_size=row.size,
                color=list(row.color),
            )
            self._tickers.append(card)
            self.add_widget(card)

    def set_asleep(self, asleep: bool) -> None:
        """Hide the cards and stop map, radar, and ticker work."""
        self._asleep = asleep
        self.disabled = asleep
        self.opacity = 0 if asleep else 1
        self.map.set_network_paused(asleep)
        for card in self._tickers:
            card.set_paused(asleep)

    def on_touch_down(self, touch):
        if self._asleep and self.collide_point(*touch.pos):
            # Keep this tap from also dragging the map once the cards return.
            touch.grab(self)
            if self.wake_touch is not None:
                self.wake_touch()
            return True
        if self.wake_touch is not None and self.collide_point(*touch.pos):
            self.wake_touch()
        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if touch.grab_current is self:
            return True
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if touch.grab_current is self:
            touch.ungrab(self)
            return True
        return super().on_touch_up(touch)

    def set_ticker(self, index: int, text: str, scroll: bool) -> None:
        if 0 <= index < len(self._tickers):
            self._tickers[index].set_line(text, scroll)

    def _relay_place(self, query: str) -> None:
        if self.place_query is not None:
            self.place_query(query)

    def show_resolved_place(self, name: str) -> None:
        self.ids.now_card.ids.place_label.show_resolved(name)
        self.ids.map_card.ids.map_place.text = short_place(name, 28)

    def revert_place_edit(self) -> None:
        self.ids.now_card.ids.place_label.cancel_pending()

    def show_snapshot(self, snap: Snapshot) -> None:
        self.ids.now_card.show(snap)
        self.ids.hourly_card.show(snap)
        self.ids.daily_card.show(snap)
        self.ids.map_card.ids.map_place.text = short_place(snap.place, 28)
        cards = self._cards
        if cards is not None and cards.hourly_plot is not None:
            self.ids.hourly_plot.show_forecast(snap.hourly, snap.daily, snap.units)
        if cards is not None and cards.daily_plot is not None:
            self.ids.daily_plot.show_forecast(snap.hourly, snap.daily, snap.units)

    def show_status(self, text: str, warning: bool = False) -> None:
        self.ids.now_card.show_status(text, warning)


def _hour_column(
    point: HourPoint,
    units: str,
    now: datetime,
    face: CardFace | None,
    sun: SunTimes | None = None,
    image_set: str = "gnome-weather",
    icon_set: str = "kivy",
) -> BoxLayout:
    column = BoxLayout(orientation="vertical", spacing=dp(4))
    night = sun is not None and is_night(point.time, sun.sunrise, sun.sunset)
    if face is not None and face.background and sun is not None:
        _paint_photo(
            column,
            point.weather_code,
            night,
            face.background_opacity,
            image_set,
        )
    hour = "Now" if point.time.date() == now.date() and point.time.hour == now.hour else point.time.strftime("%H")
    if face is None:
        column.add_widget(_fitted(hour, dp(22), sp(15), MUTED))
        column.add_widget(_weather_icon(point.weather_code, icon_set, night))
        column.add_widget(_fitted(format_temp(point.temperature, units), dp(22), sp(16), TEXT))
        column.add_widget(_fitted(format_pop(point.precip_probability), dp(18), sp(12), MUTED))
        return column
    hour_px = _class_px(face, face.scales.hour_scale)
    value_px = _class_px(face, face.scales.value_scale)
    precip_px = _class_px(face, face.scales.precipitation_prob_scale)
    column.add_widget(_fitted(hour, hour_px * 1.35, hour_px, list(face.labelcolor), face.font))
    column.add_widget(_weather_icon(point.weather_code, icon_set, night))
    column.add_widget(
        _fitted(format_temp(point.temperature, units), value_px * 1.35, value_px, list(face.textcolor), face.font)
    )
    column.add_widget(
        _fitted(format_pop(point.precip_probability), precip_px * 1.35, precip_px, list(face.labelcolor), face.font)
    )
    return column


def _day_column(
    point: DayPoint,
    units: str,
    face: CardFace | None,
    image_set: str = "gnome-weather",
    icon_set: str = "kivy",
) -> BoxLayout:
    column = BoxLayout(orientation="vertical", spacing=dp(6))
    if face is not None and face.background:
        _paint_photo(column, point.weather_code, False, face.background_opacity, image_set)
    if face is None:
        column.add_widget(_fitted(point.date.strftime("%a"), dp(28), sp(20), TEXT))
        column.add_widget(_weather_icon(point.weather_code, icon_set, False))
        column.add_widget(_fitted(format_temp(point.temp_max, units), dp(28), sp(22), TEXT))
        column.add_widget(_fitted(format_temp(point.temp_min, units), dp(24), sp(18), MUTED))
        column.add_widget(_fitted(format_precip(point.precip, units), dp(22), sp(15), MUTED))
        return column
    scales = face.scales
    day_px = _class_px(face, scales.day_scale)
    high_px = _class_px(face, scales.high_scale)
    low_px = _class_px(face, scales.low_scale)
    precip_px = _class_px(face, scales.precip_scale)
    column.add_widget(
        _fitted(point.date.strftime("%a"), _box(day_px, 1.15, 1.45), day_px, list(face.textcolor), face.font)
    )
    column.add_widget(_weather_icon(point.weather_code, icon_set, False))
    column.add_widget(
        _fitted(
            format_temp(point.temp_max, units),
            _box(high_px, 1.2, 1.45),
            high_px,
            list(face.textcolor),
            face.font,
        )
    )
    column.add_widget(
        _fitted(format_temp(point.temp_min, units), _box(low_px, 1.0, 1.3), low_px, list(face.labelcolor), face.font)
    )
    column.add_widget(
        _fitted(format_precip(point.precip, units), precip_px * 1.35, precip_px, list(face.labelcolor), face.font)
    )
    return column


def _weather_icon(code: int, icon_set: str, night: bool) -> WeatherIcon:
    """Night hours use a night file when the selected set has one."""
    return WeatherIcon(code=code, night=night, icon_set=icon_set, size_hint_y=1)


def _paint_photo(column: BoxLayout, code: int, night: bool, opacity: float, image_set: str) -> None:
    path = background_path(code, night, image_set)
    if path is None:
        return
    with column.canvas.before:
        Color(1, 1, 1, opacity)
        photo = Rectangle(source=str(path))

    def _sync(*_args) -> None:
        photo.pos = column.pos
        photo.size = column.size

    column.bind(pos=_sync, size=_sync)
    _sync()


def _fitted(text: str, height: float, font_size: float, color: list, font_name: str = "") -> Label:
    label = Label(
        text=text,
        size_hint_y=None,
        height=height,
        font_size=font_size,
        color=color,
        halign="center",
        valign="middle",
        shorten=True,
        shorten_from="right",
    )
    label.bind(size=lambda widget, size: setattr(widget, "text_size", size))
    if font_name:
        assign_font(label, font_name)
    return label


def _note(text: str, face: CardFace | None = None) -> Label:
    if face is None:
        color = MUTED
        font_size = sp(16)
        font_name = ""
    else:
        color = list(face.labelcolor)
        font_size = design_px(face.size)
        font_name = face.font
    label = Label(text=text, color=color, font_size=font_size, halign="left", valign="middle")
    label.bind(size=lambda widget, size: setattr(widget, "text_size", size))
    if font_name:
        assign_font(label, font_name)
    return label


def _class_px(face: CardFace, scale: float) -> float:
    """Pixels for one text class. Scale 1 matches the card size."""
    return design_px(face.size) * scale


def _box(font_px: float, old_font: float, old_box: float) -> float:
    """Label or row height that keeps the old padding as the font scale changes."""
    return font_px * (old_box / old_font)


def _style_title(label: Label, face: CardFace, scale: float = 1.0) -> None:
    size = _class_px(face, scale)
    _paint(label, face.font, size, list(face.labelcolor), size * 1.6)


def _paint(label: Label, font: str, font_size: float, color: list, height: float | None) -> None:
    label.font_size = font_size
    label.color = color
    if height is not None:
        label.height = height
    assign_font(label, font)


def assign_font(label: Label, name: str) -> None:
    """Point a label at a font file. An unknown name stays on Roboto."""
    from piherald.fonts import resolve_font

    path = resolve_font(name)
    if name and name.strip().lower() not in {"", "roboto", "default"} and not path:
        if name not in _missing_fonts:
            _missing_fonts.add(name)
            logger.warning("Font %s is not installed. Using Roboto.", name)
    target = path or "Roboto"
    if label.font_name == target:
        return
    previous = label.text
    try:
        if not previous:
            label.text = "Ag"
        label.font_name = target
        label.texture_update()
    except Exception:
        label.font_name = "Roboto"
    if not previous:
        label.text = previous


from piherald.ui.plot import PlotCard as PlotCard  # noqa: E402  (registers the KV class)


def ensure_ui() -> None:
    global _loaded
    if not _loaded:
        Builder.load_file(str(_KV))
        _loaded = True


ensure_ui()
