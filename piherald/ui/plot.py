"""Line chart cards for the 12-hour and 5-day forecasts."""

from __future__ import annotations

from kivy.core.window import Window
from kivy.graphics import Color, InstructionGroup, Line
from kivy.uix.label import Label
from kivy.uix.widget import Widget

from piherald.config import PlotSpec
from piherald.models import DayPoint, HourPoint
from piherald.plots import Chart, nice_ticks
from piherald.plots import chart_for
from piherald.ui.dashboard import Card, assign_font
from piherald.ui.theme import MUTED, TEXT, design_px


class LineChart(Widget):
    """Axes and one or two lines. Labels are child widgets, lines are canvas."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.chart: Chart | None = None
        self._font = "Roboto"
        self._text = list(TEXT)
        self._label = list(MUTED)
        self._value_px = design_px(11)
        self._time_px = design_px(11)
        self._ylabels: list[Label] = []
        self._xlabels: list[Label] = []
        self._note = _axis_label("", self._value_px, self._label, self._font)
        self._note.opacity = 0
        # Lines live in their own group. Clearing the widget canvas would
        # detach the tick labels, and a later resize would leave them blank.
        self._lines = InstructionGroup()
        self.canvas.add(self._lines)
        self.add_widget(self._note)
        self.bind(pos=self._redraw, size=self._redraw)

    def show(
        self,
        chart: Chart,
        font: str,
        textcolor,
        labelcolor,
        value_px: float,
        time_px: float,
    ) -> None:
        self.chart = chart
        self._font = font or "Roboto"
        self._text = list(textcolor)
        self._label = list(labelcolor)
        self._value_px = value_px
        self._time_px = time_px
        self._redraw()

    def _redraw(self, *_args) -> None:
        self._lines.clear()
        self._hide(self._ylabels)
        self._hide(self._xlabels)
        chart = self.chart
        if chart is None or self.width < 20 or self.height < 20:
            self._note.opacity = 0
            return
        numbers = [value for series in chart.series for value in series.values if value is not None]
        if not numbers:
            self._show_note("Forecast plot is unavailable")
            return
        self._note.opacity = 0
        value_px = self._value_px
        time_px = self._time_px
        label_w = time_px * 3.2
        left = max(value_px * 3.4, design_px(40))
        bottom = time_px * 1.9
        top = design_px(6)
        # Half a label on the right keeps the last hour or day inside the card.
        right = max(design_px(8), label_w * 0.5)
        x0 = self.x + left
        y0 = self.y + bottom
        x1 = self.right - right
        y1 = self.top - top
        if x1 - x0 < 12 or y1 - y0 < 12:
            return
        low, high = chart.y_min, chart.y_max
        span = high - low or 1.0
        count = max(len(chart.labels), 1)

        def y_of(value: float) -> float:
            return y0 + (value - low) / span * (y1 - y0)

        def x_of(index: int) -> float:
            if count == 1:
                return (x0 + x1) / 2
            return x0 + index * (x1 - x0) / (count - 1)

        ticks = [tick for tick in nice_ticks(low, high, chart.y_kind) if low - 1e-6 <= tick <= high + 1e-6]
        grid = (self._label[0], self._label[1], self._label[2], 0.28)
        colors = (self._text, self._label)
        self._lines.add(Color(*grid))
        for tick in ticks:
            yy = y_of(tick)
            self._lines.add(Line(points=[x0, yy, x1, yy], width=1))
        for index, series in enumerate(chart.series):
            self._lines.add(Color(*(colors[index % len(colors)])))
            segment: list[float] = []
            for point_index, value in enumerate(series.values):
                if value is None:
                    _stroke(self._lines, segment)
                    segment = []
                    continue
                segment.extend((x_of(point_index), y_of(value)))
            _stroke(self._lines, segment)
        self._place_y(ticks, y_of, x0, left, value_px, y0, y1)
        self._place_x(chart.labels, x_of, y0, time_px, x1 - x0)

    def _place_y(self, ticks, y_of, x0, left, value_px, y0, y1) -> None:
        width = max(left - design_px(8), value_px * 2)
        height = value_px * 1.4
        for index, tick in enumerate(ticks):
            label = self._take(self._ylabels, index)
            label.text = _tick_text(self.chart.y_kind if self.chart else "", tick)
            label.font_size = value_px
            label.color = self._label
            label.halign = "right"
            label.size = (width, height)
            y = y_of(tick) - height / 2
            y = min(max(y, y0), y1 - height)
            label.pos = (x0 - design_px(6) - width, y)
            label.text_size = label.size
            label.opacity = 1
            assign_font(label, self._font)
        self._hide(self._ylabels[len(ticks):])

    def _place_x(self, labels, x_of, y0, time_px, plot_width) -> None:
        count = len(labels)
        if count == 0:
            return
        text_w = time_px * 3.2
        height = time_px * 1.4
        slot = plot_width / max(count - 1, 1)
        stride = 2 if count > 8 and slot < text_w else 1
        shown = 0
        for index, text in enumerate(labels):
            if index % stride != 0 and index != count - 1:
                continue
            label = self._take(self._xlabels, shown)
            shown += 1
            label.text = text
            label.font_size = time_px
            label.color = self._label
            label.halign = "center"
            label.valign = "middle"
            label.size = (text_w, height)
            x = x_of(index) - text_w / 2
            x = min(max(x, self.x), self.right - text_w)
            label.pos = (x, y0 - height - design_px(2))
            label.text_size = label.size
            label.opacity = 1
            assign_font(label, self._font)
        self._hide(self._xlabels[shown:])

    def _take(self, pool: list[Label], index: int) -> Label:
        while len(pool) <= index:
            label = _axis_label("", self._value_px, self._label, self._font)
            pool.append(label)
            self.add_widget(label)
        return pool[index]

    def _show_note(self, text: str) -> None:
        self._note.text = text
        self._note.font_size = self._value_px
        self._note.color = self._label
        self._note.size = self.size
        self._note.pos = self.pos
        self._note.text_size = self.size
        self._note.halign = "center"
        self._note.valign = "middle"
        self._note.opacity = 1
        assign_font(self._note, self._font)

    @staticmethod
    def _hide(labels: list[Label]) -> None:
        for label in labels:
            label.opacity = 0
            label.text = ""


class PlotCard(Card):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.spec: PlotSpec | None = None
        self.title = Label(
            text="",
            size_hint_y=None,
            height=design_px(22),
            halign="left",
            valign="middle",
            color=list(MUTED),
        )
        self.title.bind(size=lambda widget, _size: setattr(widget, "text_size", widget.size))
        self.chart = LineChart()
        self.add_widget(self.title)
        self.add_widget(self.chart)
        Window.bind(height=self._on_height)

    def configure(self, spec: PlotSpec) -> None:
        self.spec = spec
        self.title.text = _heading(spec)
        self._apply_chrome()

    def show_forecast(self, hourly: tuple[HourPoint, ...], daily: tuple[DayPoint, ...], units: str) -> None:
        if self.spec is None:
            return
        chart = chart_for(self.spec.value, self.spec.step, self.spec.span, hourly, daily, units)
        self.title.text = chart.title
        self._apply_chrome()
        face = self.spec.face
        self.chart.show(
            chart,
            face.font,
            face.textcolor,
            face.labelcolor,
            design_px(face.size) * face.scales.value_scale,
            design_px(face.size) * face.scales.time_scale,
        )

    def _apply_chrome(self) -> None:
        if self.spec is None:
            return
        face = self.spec.face
        size = design_px(face.size) * face.scales.title_scale
        self.title.font_size = size
        self.title.height = size * 1.6
        self.title.color = list(face.labelcolor)
        assign_font(self.title, face.font)

    def _on_height(self, *_args) -> None:
        self._apply_chrome()
        if self.chart.chart is not None and self.spec is not None:
            face = self.spec.face
            self.chart.show(
                self.chart.chart,
                face.font,
                face.textcolor,
                face.labelcolor,
                design_px(face.size) * face.scales.value_scale,
                design_px(face.size) * face.scales.time_scale,
            )


def _heading(spec: PlotSpec) -> str:
    if spec.span == "hour" and spec.value == "temperature":
        return "Temperature"
    if spec.span == "hour":
        return "Chance of rain"
    if spec.value == "temperature":
        return "High and low"
    return "Precipitation"


def _tick_text(kind: str, value: float) -> str:
    if kind == "percent":
        return str(int(round(value)))
    if kind == "temperature":
        return f"{int(round(value))}°"
    if abs(value) >= 10:
        return str(int(round(value)))
    return f"{value:.1f}"


def _stroke(group: InstructionGroup, segment: list[float]) -> None:
    if len(segment) >= 4:
        group.add(Line(points=segment, width=1.6))
    elif len(segment) == 2:
        x, y = segment
        group.add(Line(points=[x - 3, y, x + 3, y], width=1.6))


def _axis_label(text: str, font_size: float, color, font_name: str) -> Label:
    label = Label(
        text=text,
        size_hint=(None, None),
        font_size=font_size,
        color=color,
        halign="right",
        valign="middle",
    )
    assign_font(label, font_name)
    return label
