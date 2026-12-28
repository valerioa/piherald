"""Save the last good response from each API call.

``cache/api.yaml`` keeps one entry per request. A missed connection returns
that entry instead of failing. Tokens are not written.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import yaml

from piherald.paths import CACHE_DIR

logger = logging.getLogger("piherald.api")

CACHE_FILE = CACHE_DIR / "api.yaml"
_SECRET = frozenset({"key", "api_token", "token", "access_token", "apikey", "api_key"})
_lock = threading.Lock()


@dataclass(frozen=True)
class SavedResponse:
    saved_at: str
    payload: dict | list


def request_id(url: str, params: dict | None) -> str:
    """Identity of one call. Secret parameters are left out."""
    pieces = []
    for key in sorted(params or {}):
        if str(key).lower() in _SECRET:
            continue
        pieces.append(f"{key}={params[key]}")
    query = "&".join(pieces)
    base = url.split("?", 1)[0]
    return f"{base}?{query}" if query else base


def remember(url: str, params: dict | None, payload: dict | list) -> None:
    """Store a successful response. A disk error leaves the live result alone."""
    if isinstance(payload, dict) and payload.get("error"):
        return
    saved_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    identity = request_id(url, params)
    try:
        with _lock:
            entries = _read()
            entries = [entry for entry in entries if entry.get("id") != identity]
            entries.append({"id": identity, "saved_at": saved_at, "payload": payload})
            _write(entries)
    except OSError:
        logger.warning("Could not save the %s response.", _host(url))


def recall(url: str, params: dict | None) -> SavedResponse | None:
    """Return the saved response for this call, or None."""
    identity = request_id(url, params)
    try:
        with _lock:
            entries = _read()
    except OSError:
        return None
    for entry in entries:
        if entry.get("id") != identity:
            continue
        payload = entry.get("payload")
        if not isinstance(payload, (dict, list)):
            return None
        return SavedResponse(_stamp(entry.get("saved_at")), payload)
    return None


def saved_payload(url: str, params: dict | None, reason: str) -> dict | list | None:
    """Log and return a saved response, or None when this call was never saved."""
    saved = recall(url, params)
    if saved is None:
        return None
    logger.warning("Using saved %s data from %s. %s", _host(url), saved.saved_at, reason)
    return saved.payload


def _host(url: str) -> str:
    return urlparse(url).netloc or url


def _stamp(value: object) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value or "")


def _read() -> list:
    path = CACHE_FILE
    if not path.is_file():
        return []
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        logger.warning("Could not read %s. A new copy will be saved.", path.name)
        return []
    if not isinstance(raw, dict):
        return []
    entries = raw.get("responses")
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def _write(entries: list) -> None:
    path = CACHE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".yaml.tmp")
    temporary.write_text(
        yaml.safe_dump({"responses": entries}, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    temporary.replace(path)
