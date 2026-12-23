"""Drop the second copy of one physical tap.

The panel's touch controller is delivered twice on the Pi: SDL reports a mouse
click, and the multitouch provider reports the same contact. The virtual
keyboard then types each character twice. A second tap, or a second finger
far enough away to pinch, is kept.
"""

from __future__ import annotations

# About 48px across the 1920-wide panel, in the 0-1 touch coordinates.
_DISTANCE = 0.025
# Hardware copies land in the same frame. A deliberate second tap is slower.
_GAP = 0.05


class DropDuplicateTouch:
    """Input post-processor. Kivy calls :meth:`process` on every batch."""

    def __init__(self) -> None:
        self._open: list = []
        self._dropped: set = set()
        self._noted = False

    def process(self, events):
        begins = [touch for kind, touch in events if kind == "begin"]
        for touch in begins:
            if touch.uid in self._dropped:
                continue
            if self._copy_of(touch):
                self._dropped.add(touch.uid)
                self._note()
                continue
            self._open.append(touch)
        kept = []
        for kind, touch in events:
            if touch.uid in self._dropped:
                if kind == "end":
                    self._dropped.discard(touch.uid)
                continue
            if kind == "end":
                self._open = [item for item in self._open if item.uid != touch.uid]
            kept.append((kind, touch))
        return kept

    def _copy_of(self, touch) -> bool:
        self._open = [
            item for item in self._open if touch.time_start - item.time_start <= _GAP
        ]
        for other in self._open:
            if other.uid == touch.uid:
                continue
            if abs(other.time_start - touch.time_start) > _GAP:
                continue
            if abs(other.sx - touch.sx) <= _DISTANCE and abs(other.sy - touch.sy) <= _DISTANCE:
                return True
        return False

    def _note(self) -> None:
        if self._noted:
            return
        self._noted = True
        from kivy.logger import Logger

        Logger.info("Touch: one tap arrived twice. The extra copy is ignored.")


def skip_xinput() -> None:
    """Do not ask xinput which devices are mice.

    Kivy runs ``xinput`` while probing the touchscreen. On the Pi that client
    talks to Xwayland and prints a warning for every device. The sysfs
    capability check already tells a touchscreen from a mouse.
    """
    import kivy.input.providers.probesysfs as probesysfs

    def query_xinput() -> None:
        if probesysfs._cache_xinput is None:
            probesysfs._cache_xinput = []

    probesysfs.query_xinput = query_xinput


def install() -> None:
    """Register the filter before Kivy builds its input processors."""
    from kivy.input.postproc import kivy_postproc_modules

    skip_xinput()
    kivy_postproc_modules.setdefault("dedupe", DropDuplicateTouch())
