"""A full-width card that crawls headlines the way a TV news bar does."""

from __future__ import annotations

import logging
import math
import time

from kivy.clock import Clock
from kivy.core.text import Label as CoreLabel
from kivy.core.window import Window
from kivy.graphics import Color, PopMatrix, PushMatrix, Rectangle, RoundedRectangle, ScissorPop, ScissorPush, Translate
from kivy.graphics.instructions import InstructionGroup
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
# Filled from the GPU once the window exists. The Pi 4 reports 4096.
_TEXTURE_LIMIT = 0


def _texture_limit() -> int:
    """Widest texture this GPU can draw, with a small margin."""
    global _TEXTURE_LIMIT
    if _TEXTURE_LIMIT:
        return _TEXTURE_LIMIT
    limit = 4096
    try:
        from kivy.graphics.opengl import GL_MAX_TEXTURE_SIZE, glGetIntegerv

        found = int(glGetIntegerv(GL_MAX_TEXTURE_SIZE)[0])
        if found > 64:
            limit = found
    except Exception:
        pass
    _TEXTURE_LIMIT = max(1024, min(limit - 64, 8192))
    logger.info("Ticker texture limit is %d px.", _TEXTURE_LIMIT)
    return _TEXTURE_LIMIT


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

    Pieces stay under the GPU texture limit. They are drawn as rectangles on
    this widget, and each frame only moves one translation. Moving a label
    widget per piece, every frame, is what makes the crawl stutter on a Pi 4.
    """

    def __init__(self, font_name: str, font_size: float, color: list, **kwargs):
        super().__init__(**kwargs)
        self._source = ""
        self._scroll = False
        self._offset = 0.0
        self._half = 0.0
        self._layout_width = -1
        self._layout_height = -1
        self._retry_at = 0.0
        self._font_size = float(font_size)
        self._color = list(color)
        self._char_budget = 0
        self._glyphs: list[tuple[Rectangle, float, float]] = []
        # Piece text -> (texture, width, height, CoreLabel). Both loop copies
        # share one texture. The label has to stay alive: the texture fills
        # from it, and a context reload asks it to draw again.
        self._rendered: dict[str, tuple] = {}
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
            self._scissor = ScissorPush(x=0, y=0, width=1, height=1)
            PushMatrix()
            self._translate = Translate(0, 0, 0)
            # The card behind this row leaves the brush transparent. The glyph
            # color is already in the texture, so the brush has to be white.
            Color(1, 1, 1, 1)
            self._batch = InstructionGroup()
        with self.canvas.after:
            PopMatrix()
            ScissorPop()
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
        width_changed = int(self.width) != self._layout_width
        height_changed = int(self.height) != self._layout_height
        if width_changed or height_changed:
            self._compose(reset_offset=False)
        else:
            self._apply_scroll()

    def _compose(self, reset_offset: bool) -> None:
        if reset_offset:
            self._offset = 0.0
        # Keep the previous textures until the new line is ready to draw.
        previous = self._rendered
        self._rendered = {}
        pieces = self._pieces(self._source)
        if self._scroll and pieces:
            cycle, cycle_width = self._cycle(pieces)
            if cycle_width <= 1 and self._source:
                self._rendered = previous
                self._half = 0.0
                self._layout_width = -1
                self._apply_scroll()
                return
            shown = cycle + cycle
        else:
            shown = pieces
            cycle_width = 0.0
        self._rebuild(shown)
        if self._scroll and self._glyphs:
            count = len(self._glyphs) // 2
            self._half = sum(item[1] for item in self._glyphs[:count])
        else:
            self._half = cycle_width
        if self._half > 1:
            self._offset %= self._half
        self._layout_width = int(self.width)
        self._layout_height = int(self.height)
        self._layout_glyphs()
        self._apply_scroll()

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
        self._char_budget = max(8, int(_texture_limit() / per))
        return self._char_budget

    def _shrink(self, piece: str) -> list[str]:
        if not piece:
            return []
        if len(piece) == 1 or self._width_of(piece) <= _texture_limit():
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

    def _render_piece(self, text: str) -> tuple | None:
        cached = self._rendered.get(text)
        if cached is not None:
            return cached
        core = CoreLabel(
            text=text,
            font_size=self._font_size,
            font_name=self._probe.font_name or "Roboto",
            color=tuple(self._color),
        )
        core.refresh()
        tex = core.texture
        if tex is None or tex.width < 1 or tex.height < 1:
            return None
        rendered = (tex, float(tex.width), float(tex.height), core)
        self._rendered[text] = rendered
        return rendered

    def _rebuild(self, pieces: list[str]) -> None:
        self._batch.clear()
        self._glyphs = []
        used: dict[str, tuple] = {}
        for piece in pieces:
            rendered = self._render_piece(piece)
            if rendered is None:
                continue
            tex, width, height, _core = rendered
            used[piece] = rendered
            rect = Rectangle(texture=tex, size=(width, height), pos=(0, 0))
            self._batch.add(rect)
            self._glyphs.append((rect, width, height))
        self._rendered = used

    def _layout_glyphs(self) -> None:
        row_h = max(self.height, 1.0)
        x = 0.0
        for rect, width, height in self._glyphs:
            rect.pos = (x, max(0.0, (row_h - height) * 0.5))
            rect.size = (width, height)
            x += width

    def _apply_scroll(self) -> None:
        # The clip is in window pixels and is not moved by the matrix, so the
        # line can slide while the visible row stays still.
        x, y = self.to_window(self.x, self.y)
        self._scissor.pos = (int(round(x)), int(round(y)))
        self._scissor.size = (
            max(0, int(round(self.width))),
            max(0, int(round(self.height))),
        )
        self._translate.xyz = (self.x - self._offset, self.y, 0)

    def _width_of(self, text: str) -> float:
        rendered = self._render_piece(text)
        if rendered is None:
            return 0.0
        return rendered[1]

    def _tick(self, dt: float) -> None:
        if not self._scroll or self._half <= 1:
            if self._scroll and self._source and self.width > 1 and time.monotonic() >= self._retry_at:
                self._retry_at = time.monotonic() + 0.25
                self._compose(reset_offset=False)
            return
        self._offset = (self._offset + _SPEED * _scale() * dt) % self._half
        # One matrix update per frame. The glyph rectangles stay where they are.
        self._translate.x = self.x - self._offset


class NewsTickerCard(Card):
    # The dashboard caches every other card. This one has to stay live.
    scrolls = True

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
