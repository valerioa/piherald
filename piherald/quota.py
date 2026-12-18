"""Count API calls per provider and stop a provider that is over its budget.

Each provider with a Limit and a TimeLimit gets a window that starts at its
first call. The time of every call in that window is stored in
cache/quota.json. When the count reaches Limit, that provider is not called
again. Once TimeLimit has passed since the first call, the count starts over
and the provider is called again. A provider with no Limit is not counted.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from piherald.config import ApiCatalog
from piherald.http_client import DataError
from piherald.paths import CACHE_DIR

logger = logging.getLogger("piherald.quota")

_budget: "CallBudget | None" = None
_lock = threading.Lock()


class QuotaError(DataError):
    """This provider already made as many calls as the config allows."""

    def __init__(self, message: str, resume_at: float = 0.0) -> None:
        super().__init__(message)
        self.resume_at = resume_at


class CallBudget:
    def __init__(self, apis: ApiCatalog, path: Path) -> None:
        self._apis = apis
        self._path = path
        self._file_lock = threading.Lock()

    def take(self, role: str, now: float | None = None) -> None:
        source = self._apis.get(role)
        if source.limit is None or source.time_limit is None:
            return
        moment = time.time() if now is None else now
        provider = source.provider
        window = source.time_limit_text or f"{source.time_limit}s"
        with self._file_lock:
            stored = self._read()
            previous = stored.get(provider)
            record = _open_window(previous, moment, source.time_limit)
            if record is None:
                if isinstance(previous, dict) and previous.get("stopped"):
                    logger.info("%s resumed after %s.", provider, window)
                record = {"started": moment, "calls": [], "stopped": False}
            calls = record["calls"]
            if len(calls) >= source.limit:
                if not record.get("stopped"):
                    logger.info(
                        "%s stopped after %d calls in %s. It resumes when that time has passed.",
                        provider,
                        source.limit,
                        window,
                    )
                    record["stopped"] = True
                    stored[provider] = record
                    self._write(stored)
                raise QuotaError(
                    f"The {provider} call limit was reached ({source.limit} per {window}).",
                    resume_at=float(record["started"]) + source.time_limit,
                )
            calls.append(moment)
            record["stopped"] = False
            stored[provider] = record
            self._write(stored)

    def _read(self) -> dict:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return data

    def _write(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(data), encoding="utf-8")


def install_budget(apis: ApiCatalog, path: Path | None = None) -> None:
    """Start counting calls against ``apis``. Tests pass their own file."""
    global _budget
    with _lock:
        _budget = CallBudget(apis, path or (CACHE_DIR / "quota.json"))


def reset_budget() -> None:
    global _budget
    with _lock:
        _budget = None


def take(role: str, now: float | None = None) -> None:
    """Record one call for the provider in ``role``, or do nothing when no budget is installed."""
    with _lock:
        budget = _budget
    if budget is None:
        return
    budget.take(role, now)


def _open_window(value: object, now: float, window: int) -> dict | None:
    """The open window for one provider, or None when TimeLimit has passed."""
    started, calls, stopped = _parts(value)
    if started is None or now - started >= window:
        return None
    return {"started": started, "calls": calls, "stopped": stopped}


def _parts(value: object) -> tuple[float | None, list[float], bool]:
    if isinstance(value, dict):
        raw_calls = value.get("calls")
        started = value.get("started")
        stopped = bool(value.get("stopped"))
    elif isinstance(value, list):
        raw_calls = value
        started = None
        stopped = False
    else:
        return None, [], False
    calls = [float(item) for item in raw_calls if _is_number(item)] if isinstance(raw_calls, list) else []
    if not _is_number(started):
        started = min(calls) if calls else None
    if started is None:
        return None, [], False
    return float(started), calls, stopped


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
