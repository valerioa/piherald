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
from piherald.ui.crawltext import split_crawl
from piherald.ui.dashboard import Card
from piherald.ui.theme import CARD, CHIP

logger = logging.getLogger("piherald.ticker")

# Pixels per second on a 1200px-tall layout. The row's size uses that same scale.
_SPEED = 96.0
_PAD_X = 18.0
_PAD_Y = 10.0
_ROW_EXTRA = 28.0
_LOOP_GAP = "      •      "
# This Mac's OpenGL limit is 16384. A wider label is unloaded and draws nothing.
_MAX_TEXTURE = 8192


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
    """Clips one line of text and slides a repeated copy through the card.

    The line is several labels. One label for 25 headlines is wider than the
    GPU texture limit, and that label is drawn blank.
    """

    def __init__(self, font_name: str, font_size: float, color: list, **kwargs):
        super().__init__(**kwargs)
        self._source = ""
        self._scroll = False
        self._offset = 0.0
        self._half = 0.0
        self._layout_width = -1
        self._retry_at = 0.0
        self._font_size = float(font_size)
        self._color = list(color)
        self._char_budget = 0
        self._labels: list[Label] = []
        self._probe = Label(
            text="",
            font_size=self._font_size,
            color=list(color),
            size_hint=(None, None),
            halign="left",
            valign="middle",
            markup=False,
        )
        _assign_font(self._probe, font_name)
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
        if abs(self._font_size - size) < 0.1:
            return
        self._font_size = float(size)
        self._probe.font_size = self._font_size
        self._char_budget = 0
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
        if reset_offset:
            self._offset = 0.0
        pieces = self._pieces(self._source)
        if self._scroll and pieces:
            cycle, cycle_width = self._cycle(pieces)
            if cycle_width <= 1 and self._source:
                self._half = 0.0
                self._layout_width = -1
                self._place()
                return
            shown = cycle + cycle
            self._half = cycle_width
            if self._half > 1:
                self._offset %= self._half
        else:
            shown = pieces
            self._half = 0.0
        self._rebuild(shown)
        self._layout_width = int(self.width)
        self._place()

    def _pieces(self, text: str) -> list[str]:
        if not text:
            return []
        pieces: list[str] = []
        for piece in split_crawl(text, self._char_limit()):
            pieces.extend(self._shrink(piece))
        return pieces

    def _char_limit(self) -> int:
        if self._char_budget:
            return self._char_budget
        sample = self._width_of("W" * 32)
        per = sample / 32 if sample > 1 else 16.0
        self._char_budget = max(8, int(_MAX_TEXTURE / per))
        return self._char_budget

    def _shrink(self, piece: str) -> list[str]:
        if not piece:
            return []
        if len(piece) == 1 or self._width_of(piece) <= _MAX_TEXTURE:
            return [piece]
        return [
            narrower
            for half in split_crawl(piece, max(1, len(piece) // 2))
            for narrower in self._shrink(half)
        ]

    def _cycle(self, pieces: list[str]) -> tuple[list[str], float]:
        unit = sum(self._width_of(piece) for piece in pieces)
        gap = self._width_of(_LOOP_GAP)
        span = max(unit + gap, 1.0)
        copies = max(1, math.ceil(self.width / span)) if self.width else 1
        cycle: list[str] = []
        for _copy in range(copies):
            cycle.extend(pieces)
            cycle.append(_LOOP_GAP)
        return cycle, copies * span

    def _rebuild(self, pieces: list[str]) -> None:
        for label in self._labels:
            self.remove_widget(label)
        self._labels = []
        height = max(self.height, 1)
        for piece in pieces:
            label = Label(
                text=piece,
                font_size=self._font_size,
                color=list(self._color),
                font_name=self._probe.font_name,
                size_hint=(None, None),
                halign="left",
                valign="middle",
                markup=False,
            )
            label.text_size = (None, height)
            label.texture_update()
            self._labels.append(label)
            self.add_widget(label)

    def _width_of(self, text: str) -> float:
        probe = self._probe
        probe.text = text
        probe.font_size = self._font_size
        probe.text_size = (None, None)
        probe.texture_update()
        return float(probe.texture_size[0])

    def _tick(self, dt: float) -> None:
        if self._scroll and self._half <= 1 and self._source and self.width > 1:
            if time.monotonic() >= self._retry_at:
                self._retry_at = time.monotonic() + 0.25
                self._compose(reset_offset=False)
        elif self._scroll and self._half > 1:
            self._offset = (self._offset + _SPEED * _scale() * dt) % self._half
        self._place()

    def _place(self) -> None:
        height = max(self.height, 1)
        x = self.x - self._offset
        for label in self._labels:
            if label.text_size[1] != height:
                label.text_size = (None, height)
            width = max(float(label.texture_size[0]), 1.0)
            label.size = (width, self.height)
            label.pos = (x, self.y)
            x += width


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
