"""Put a local timestamp on every log line.

Kivy prints ``[INFO   ] message`` and copies stderr through unformatted.
A line saved overnight should say when it happened.
"""

from __future__ import annotations

import importlib.machinery
import logging
import sys
from datetime import datetime

DATEFMT = "%Y-%m-%d %H:%M:%S"
_LINE = "%(asctime)s [%(levelname)-7s] %(message)s"
_patched = False


def now_stamp() -> str:
    """Current local time, in the same shape as a log line."""
    return datetime.now().strftime(DATEFMT)


def install_log_timestamps() -> None:
    """Stamp every log line. Safe to call more than once.

    Call this before Kivy is imported so its startup lines are stamped, and
    again after the import so a late handler uses the same format.
    """
    _patch_formatter()
    _hook_kivy_logger()
    _stamp_kivy()


def _patch_formatter() -> None:
    global _patched
    if _patched:
        return
    original = logging.Formatter.format

    def format_with_time(self, record: logging.LogRecord) -> str:
        text = original(self, record)
        # A formatter that already prints %(asctime)s keeps a single time.
        if "%(asctime)" in (self._fmt or ""):
            return text
        stamp = self.formatTime(record, DATEFMT)
        return f"{stamp} {text}" if text else stamp

    logging.Formatter.format = format_with_time
    _patched = True


def _hook_kivy_logger() -> None:
    """Stamp Kivy's handlers the moment its logger module finishes loading.

    The log file is opened and the startup lines are flushed during that
    import, before ``configure`` runs again. Patching afterwards leaves those
    lines in Kivy's own shape.
    """
    if "kivy.logger" in sys.modules:
        return
    if any(getattr(finder, "_piherald_log_hook", False) for finder in sys.meta_path):
        return

    class _Finder:
        _piherald_log_hook = True

        def find_spec(self, fullname, path, target=None):
            if fullname != "kivy.logger":
                return None
            sys.meta_path.remove(self)
            spec = importlib.machinery.PathFinder.find_spec(fullname, path)
            if spec is None or spec.loader is None:
                return spec
            original = spec.loader.exec_module

            def exec_module(module):
                original(module)
                _stamp_kivy()

            spec.loader.exec_module = exec_module
            return spec

    sys.meta_path.insert(0, _Finder())


def _stamp_kivy() -> None:
    mod = sys.modules.get("kivy.logger")
    if mod is None:
        return
    file_handler = mod.FileHandler
    console_handler = mod.ConsoleHandler

    def _keep(self, record: logging.LogRecord) -> bool:
        # Stderr used to be written raw, with no time. Format it like the rest.
        return True

    console_handler.filter = _keep

    def _write_message(self, record: logging.LogRecord) -> None:
        # Kivy also writes the level in front of format(), which would hide
        # the time behind a second copy of the level. The formatter owns both.
        fd = file_handler.fd
        if fd in (None, False):
            return
        fd.write(self.format(record) + "\n")
        fd.flush()

    file_handler._write_message = _write_message
    formatter = mod.KivyFormatter(_LINE, datefmt=DATEFMT, use_color=False)
    seen: set[int] = set()
    for logger in (logging.root, logging.getLogger("kivy")):
        for handler in logger.handlers:
            if id(handler) in seen:
                continue
            seen.add(id(handler))
            if isinstance(handler, (console_handler, file_handler)):
                handler.setFormatter(formatter)
