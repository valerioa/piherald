"""A full-width card that crawls headlines the way a TV news bar does."""

from __future__ import annotations

import logging
import math
import time

from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, Rectangle, RoundedRectangle, StencilPop, StencilPush, StencilUnUse, StencilUse
from kivy.uix.label import Label
from kivy.uix.widget import Widget

from piherald.fonts import resolve_font
from piherald.ui.dashboard import Card
from piherald.ui.theme import CARD, CHIP

logger = logging.getLogger("piherald.ticker")

# Pixels per second on a 1200px-tall layout. The row's size uses that same scale.
_SPEED = 96.0
_PAD_X = 18.0
_PAD_Y = 10.0
_ROW_EXTRA = 28.0
_LOOP_GAP = "      •      "


def _scale() -> float:
    height = float(Window.height or 1200.0)
    if height <= 0:
        height = 1200.0
    return height / 1200.0


class _Badge(Label):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        with self.canvas.before:
            Color(*CHIP)
            self._bg = RoundedRectangle(radius=[8])
        self.bind(pos=self._sync, size=self._sync, texture_size=self._fit_width)
        self._fit_width()

    def _fit_width(self, *_args) -> None:
        pad = 20.0 * _scale()
        self.width = self.texture_size[0] + pad

    def _sync(self, *_args) -> None:
        inset = max(2.0, self.height * 0.14)
        self._bg.pos = (self.x, self.y + inset)
        self._bg.size = (self.width, max(0.0, self.height - 2 * inset))
        self._bg.radius = [max(4.0, self.height * 0.22)]
        self.text_size = (None, self.height)


class CrawlStrip(Widget):
    """Clips one line of text and slides a repeated copy through the card."""

    def __init__(self, font_name: str, font_size: float, color: list, **kwargs):
        super().__init__(**kwargs)
        self._source = ""
        self._scroll = False
        self._offset = 0.0
        self._half = 0.0
        self._layout_width = -1
        self._retry_at = 0.0
        self._label = Label(
            text="",
            font_size=font_size,
            color=list(color),
            size_hint=(None, None),
            halign="left",
            valign="middle",
            markup=False,
        )
        _assign_font(self._label, font_name)
        self.add_widget(self._label)
        with self.canvas.before:
            StencilPush()
            Color(*CARD)
            self._clip = Rectangle()
            StencilUse()
        with self.canvas.after:
            StencilUnUse()
            self._clip_end = Rectangle()
            StencilPop()
        self.bind(pos=self._sync_clip, size=self._sync_clip)
        self._clock = Clock.schedule_interval(self._tick, 0)
        self.bind(parent=self._on_parent)

    def set_font_size(self, size: float) -> None:
        if abs(float(self._label.font_size) - size) < 0.1:
            return
        self._label.font_size = size
        self._layout_width = -1
        self._compose(reset_offset=False)

    def set_paused(self, paused: bool) -> None:
        if paused:
            Clock.unschedule(self._tick)
            self._clock = None
            return
        if self._clock is None and self.parent is not None:
            self._clock = Clock.schedule_interval(self._tick, 0)

    def set_line(self, text: str, scroll: bool) -> None:
        self._source = text or ""
        self._scroll = bool(scroll and self._source)
        self._layout_width = -1
        self._compose(reset_offset=True)

    def _on_parent(self, _widget, parent) -> None:
        if parent is None:
            Clock.unschedule(self._tick)
            self._clock = None
        elif self._clock is None:
            self._clock = Clock.schedule_interval(self._tick, 0)

    def _sync_clip(self, *_args) -> None:
        self._clip.pos = self.pos
        self._clip.size = self.size
        self._clip_end.pos = self.pos
        self._clip_end.size = self.size
        if int(self.width) != self._layout_width:
            self._compose(reset_offset=False)
        else:
            self._place()

    def _compose(self, reset_offset: bool) -> None:
        label = self._label
        label.text_size = (None, max(self.height, 1))
        if reset_offset:
            self._offset = 0.0
        if not self._scroll:
            label.text = self._source
            label.texture_update()
            self._half = 0.0
            self._layout_width = int(self.width)
            self._place()
            return

        unit = self._measure(self._source)
        if unit <= 1 and self._source:
            self._half = 0.0
            self._layout_width = -1
            self._place()
            return
        gap = self._measure(_LOOP_GAP)
        span = max(unit + gap, 1)
        copies = max(1, math.ceil(self.width / span)) if self.width else 1
        block = (self._source + _LOOP_GAP) * copies
        label.text = block + block
        label.texture_update()
        self._half = label.texture_size[0] / 2
        if self._half > 1:
            self._offset %= self._half
        self._layout_width = int(self.width)
        self._place()

    def _measure(self, text: str) -> float:
        label = self._label
        label.text = text
        label.texture_update()
        return float(label.texture_size[0])

    def _tick(self, dt: float) -> None:
        if self._scroll and self._half <= 1 and self._source and self.width > 1:
            if time.monotonic() >= self._retry_at:
                self._retry_at = time.monotonic() + 0.25
                self._compose(reset_offset=False)
        elif self._scroll and self._half > 1:
            self._offset = (self._offset + _SPEED * _scale() * dt) % self._half
        self._place()

    def _place(self) -> None:
        label = self._label
        if label.text_size[1] != self.height:
            label.text_size = (None, max(self.height, 1))
        width = max(float(label.texture_size[0]), 1.0)
        label.size = (width, self.height)
        label.pos = (self.x - self._offset, self.y)


class NewsTickerCard(Card):
    def __init__(self, country: str, font_name: str, font_size: float, color: list, **kwargs):
        self._design_size = float(font_size)
        self._color = list(color)
        scale = _scale()
        super().__init__(
            orientation="horizontal",
            size_hint_y=None,
            height=(self._design_size + _ROW_EXTRA) * scale,
            padding=[_PAD_X * scale, _PAD_Y * scale, _PAD_X * scale, _PAD_Y * scale],
            spacing=14 * scale,
            **kwargs,
        )
        face = self._design_size * scale
        self._badge = _Badge(
            text=country.strip().upper(),
            color=self._color,
            font_size=face,
            size_hint=(None, 1),
            halign="center",
            valign="middle",
            markup=False,
        )
        chosen = _resolve_row_font(font_name)
        _assign_font(self._badge, chosen)
        self._strip = CrawlStrip(font_name=self._badge.font_name, font_size=face, color=self._color)
        self.add_widget(self._badge)
        self.add_widget(self._strip)
        Window.bind(height=self._on_window)
        self.set_line("Loading news…", scroll=False)

    def set_paused(self, paused: bool) -> None:
        self._strip.set_paused(paused)

    def set_line(self, text: str, scroll: bool) -> None:
        self._strip.set_line(text, scroll)

    def _on_window(self, *_args) -> None:
        scale = _scale()
        face = self._design_size * scale
        self.height = (self._design_size + _ROW_EXTRA) * scale
        self.padding = [_PAD_X * scale, _PAD_Y * scale, _PAD_X * scale, _PAD_Y * scale]
        self.spacing = 14 * scale
        self._badge.font_size = face
        self._strip.set_font_size(face)


def _resolve_row_font(name: str) -> str:
    requested = (name or "").strip()
    resolved = resolve_font(requested)
    if requested.lower() not in ("", "roboto", "default") and not resolved:
        logger.info("Font %s is not installed. This ticker uses the default font.", requested)
    return resolved or "Roboto"


def _assign_font(label: Label, font_name: str) -> None:
    chosen = font_name or "Roboto"
    previous = label.text
    try:
        label.font_name = chosen
        # An empty label never opens the font file.
        label.text = previous or "Ag"
        label.texture_update()
        if not previous:
            label.text = ""
    except Exception:
        logger.warning("Could not load the ticker font. Using the default.")
        label.font_name = "Roboto"
        label.text = previous
