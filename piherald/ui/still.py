"""Keep the dashboard cards in one texture so a ticker frame stays cheap.

The Pi 4 walks every graphics instruction whenever the window redraws. The
crawl needs a new frame each refresh. If the map, plots, and cards are in
that walk, the crawl stutters. Those widgets are drawn into a framebuffer
and the window only blits that image, then draws the ticker rows.
"""

from __future__ import annotations

import logging

from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Callback, Color, Rectangle
from kivy.graphics.fbo import Fbo
from kivy.uix.widget import Widget

logger = logging.getLogger("piherald.still")


class StillFrame:
    """Offscreen copy of every child that is not a scrolling ticker."""

    def __init__(self, host: Widget) -> None:
        self.host = host
        self._held: list[Widget] = []
        self._fbo: Fbo | None = None
        self._blit: Rectangle | None = None
        self._watch = None
        width, height = _window_size()
        try:
            self._fbo = _open_fbo(width, height)
        except Exception:
            logger.exception("Could not cache the dashboard. It redraws with the ticker.")
            return
        with host.canvas.before:
            Callback(self._paint)
            Color(1, 1, 1, 1)
            self._blit = Rectangle(pos=(0, 0), size=(width, height), texture=self._fbo.texture)
        for child in reversed(list(host.children)):
            if not getattr(child, "scrolls", False):
                self.adopt(child)
        Window.bind(on_resize=self._on_resize)
        self._watch = Clock.schedule_interval(self._watch_cards, 0)

    def adopt(self, child: Widget) -> None:
        """Draw this child from the cache instead of the window."""
        fbo = self._fbo
        if fbo is None or child in self._held:
            return
        _detach(self.host, child)
        self._held.append(child)
        fbo.add(child.canvas)

    def release(self, child: Widget) -> None:
        """Stop drawing a child that is leaving the dashboard."""
        if child not in self._held or self._fbo is None:
            return
        self._held.remove(child)
        if child.canvas in self._fbo.children:
            self._fbo.remove(child.canvas)

    def _paint(self, _instruction) -> bool:
        fbo = self._fbo
        if fbo is None or not fbo.needs_redraw:
            return True
        # The framebuffer keeps old pixels. Clear, or a moved card leaves a ghost.
        fbo.bind()
        fbo.clear_buffer()
        fbo.release()
        fbo.draw()
        return True

    def _watch_cards(self, _dt) -> None:
        # A tile or a forecast does not touch the ticker, so flag the blit
        # or the new cards would wait until the crawl's next frame.
        blit = self._blit
        fbo = self._fbo
        if blit is not None and fbo is not None and fbo.needs_redraw:
            blit.flag_update()

    def _on_resize(self, *_args) -> None:
        fbo = self._fbo
        blit = self._blit
        if fbo is None or blit is None:
            return
        size = _window_size()
        if tuple(int(v) for v in fbo.size) == size:
            return
        try:
            fbo.size = size
        except Exception:
            logger.exception("Could not resize the dashboard cache.")
            return
        blit.texture = fbo.texture
        blit.size = size


def _window_size() -> tuple[int, int]:
    return max(1, int(Window.width)), max(1, int(Window.height))


def _open_fbo(width: int, height: int) -> Fbo:
    return Fbo(size=(width, height), clear_color=(0, 0, 0, 0), noadd=True)


def _detach(host: Widget, child: Widget) -> None:
    canvas = child.canvas
    if canvas in host.canvas.children:
        host.canvas.remove(canvas)
    elif canvas in host.canvas.before.children:
        host.canvas.before.remove(canvas)
    elif canvas in host.canvas.after.children:
        host.canvas.after.remove(canvas)
