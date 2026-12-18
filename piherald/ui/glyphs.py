"""Small weather icons drawn with Kivy instructions, so the Pi needs no icon font."""

from __future__ import annotations

import math

from kivy.graphics import Color, Ellipse, InstructionGroup, Line
from kivy.metrics import dp
from kivy.properties import BooleanProperty, NumericProperty, StringProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.image import Image
from kivy.uix.widget import Widget

from piherald.icons import icon_png
from piherald.wmo import weather_kind

_SUN = (0.99, 0.80, 0.32, 1)
_RAY = (0.98, 0.74, 0.28, 1)
_CLOUD = (0.80, 0.85, 0.90, 1)
_RAIN = (0.45, 0.70, 0.98, 1)
_SNOW = (0.93, 0.96, 1.0, 1)
_FOG = (0.70, 0.74, 0.78, 1)
_BOLT = (0.99, 0.84, 0.35, 1)


class WeatherGlyph(Widget):
    code = NumericProperty(-1)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._drawing = InstructionGroup()
        self.canvas.add(self._drawing)
        self.bind(pos=self._redraw, size=self._redraw, code=self._redraw)
        self._redraw()

    def _redraw(self, *_args) -> None:
        self._drawing.clear()
        if self.code < 0 or self.width < 4 or self.height < 4:
            return
        kind = weather_kind(int(self.code))
        cx, cy = self.center
        radius = min(self.width, self.height, dp(88)) * 0.46
        if kind == "clear":
            self._sun(cx, cy, radius * 0.42, rays=True)
        elif kind == "partly":
            self._sun(cx + radius * 0.16, cy + radius * 0.16, radius * 0.30, rays=True)
            self._cloud(cx - radius * 0.06, cy - radius * 0.10, radius * 0.85)
        elif kind == "cloud":
            self._cloud(cx, cy, radius * 0.95)
        elif kind == "fog":
            self._fog(cx, cy, radius)
        elif kind == "rain":
            self._cloud(cx, cy + radius * 0.12, radius * 0.82)
            self._drops(cx, cy - radius * 0.42, radius, _RAIN)
        elif kind == "snow":
            self._cloud(cx, cy + radius * 0.12, radius * 0.82)
            self._drops(cx, cy - radius * 0.40, radius, _SNOW, flakes=True)
        elif kind == "storm":
            self._cloud(cx, cy + radius * 0.14, radius * 0.82)
            self._bolt(cx + radius * 0.02, cy - radius * 0.18, radius)
        else:
            self._cloud(cx, cy, radius * 0.95)

    def _sun(self, cx: float, cy: float, radius: float, rays: bool) -> None:
        if rays:
            self._drawing.add(Color(*_RAY))
            width = max(1.2, radius * 0.16)
            for index in range(8):
                angle = index * math.pi / 4 + 0.18
                inner = radius * 1.35
                outer = radius * 1.85
                self._drawing.add(
                    Line(
                        points=[
                            cx + math.cos(angle) * inner,
                            cy + math.sin(angle) * inner,
                            cx + math.cos(angle) * outer,
                            cy + math.sin(angle) * outer,
                        ],
                        width=width,
                        cap="round",
                    )
                )
        self._drawing.add(Color(*_SUN))
        self._circle(cx, cy, radius)

    def _cloud(self, cx: float, cy: float, scale: float) -> None:
        self._drawing.add(Color(*_CLOUD))
        puffs = (
            (cx - 0.22 * scale, cy, 0.28 * scale, 0.20 * scale),
            (cx + 0.20 * scale, cy + 0.02 * scale, 0.24 * scale, 0.18 * scale),
            (cx, cy + 0.12 * scale, 0.24 * scale, 0.20 * scale),
            (cx, cy - 0.06 * scale, 0.40 * scale, 0.16 * scale),
        )
        for px, py, rx, ry in puffs:
            self._ellipse(px, py, rx, ry)

    def _drops(self, cx: float, cy: float, radius: float, color: tuple, flakes: bool = False) -> None:
        self._drawing.add(Color(*color))
        spread = radius * 0.34
        for index, dx in enumerate((-spread, 0.0, spread)):
            if flakes:
                flake = max(1.4, radius * 0.07)
                self._circle(cx + dx, cy - index * radius * 0.06, flake)
            else:
                top = cy + radius * 0.16 - index * radius * 0.05
                self._drawing.add(
                    Line(
                        points=[cx + dx, top, cx + dx - radius * 0.06, top - radius * 0.28],
                        width=max(1.1, radius * 0.08),
                        cap="round",
                    )
                )

    def _fog(self, cx: float, cy: float, radius: float) -> None:
        self._drawing.add(Color(*_FOG))
        width = max(1.4, radius * 0.09)
        for index, shrink in enumerate((0.0, 0.12, 0.04, 0.18)):
            y = cy + radius * 0.28 - index * radius * 0.22
            half = radius * (0.62 - shrink)
            self._drawing.add(
                Line(points=[cx - half, y, cx + half, y], width=width, cap="round")
            )

    def _bolt(self, cx: float, cy: float, radius: float) -> None:
        self._drawing.add(Color(*_BOLT))
        arm = radius * 0.16
        self._drawing.add(
            Line(
                points=[
                    cx + arm,
                    cy + radius * 0.28,
                    cx - arm * 0.15,
                    cy + radius * 0.02,
                    cx + arm * 0.35,
                    cy + radius * 0.02,
                    cx - arm * 0.85,
                    cy - radius * 0.42,
                ],
                width=max(1.6, radius * 0.10),
                cap="round",
                joint="round",
            )
        )

    def _circle(self, cx: float, cy: float, radius: float) -> None:
        self._ellipse(cx, cy, radius, radius)

    def _ellipse(self, cx: float, cy: float, rx: float, ry: float) -> None:
        self._drawing.add(Ellipse(pos=(cx - rx, cy - ry), size=(rx * 2, ry * 2)))


class WeatherIcon(BoxLayout):
    """A drawn kivy icon, or a file from the selected gw set."""

    code = NumericProperty(-1)
    night = BooleanProperty(False)
    icon_set = StringProperty("kivy")

    def __init__(self, **kwargs):
        self._batch = False
        super().__init__(**kwargs)
        self.bind(code=self._sync, night=self._sync, icon_set=self._sync)
        self._sync()

    def present(self, code: int, night: bool, icon_set: str) -> None:
        self._batch = True
        self.code = code
        self.night = night
        self.icon_set = icon_set
        self._batch = False
        self._sync()

    def _sync(self, *_args) -> None:
        if self._batch:
            return
        self.clear_widgets()
        if self.icon_set == "kivy" or self.code < 0:
            self.add_widget(WeatherGlyph(code=self.code, size_hint=(1, 1)))
            return
        path = icon_png(self.icon_set, int(self.code), bool(self.night))
        if path is None:
            self.add_widget(WeatherGlyph(code=self.code, size_hint=(1, 1)))
            return
        self.add_widget(
            Image(source=str(path), size_hint=(1, 1), fit_mode="contain", mipmap=True)
        )
