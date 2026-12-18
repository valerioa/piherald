from __future__ import annotations

import time
from threading import Lock

from piherald.http_client import get_json
from piherald.quota import QuotaError, take

_URL = "https://api.rainviewer.com/public/weather-maps.json"
_MAX_AGE = 300


class RadarCatalog:
    """Latest RainViewer frame. The tile prefix is cached for a few minutes."""

    def __init__(self) -> None:
        self.prefix: str | None = None
        self.fetched_at = 0.0
        self._lock = Lock()

    def cached_prefix(self) -> tuple[str | None, bool]:
        """Return the prefix and whether it should be refreshed."""
        with self._lock:
            if not self.prefix:
                return None, True
            stale = (time.time() - self.fetched_at) >= _MAX_AGE
            return self.prefix, stale

    def refresh(self) -> str | None:
        try:
            take("radar")
        except QuotaError:
            return self.prefix
        payload = get_json(_URL)
        host = str(payload.get("host") or "").rstrip("/")
        radar = payload.get("radar") or {}
        past = radar.get("past") or []
        nowcast = radar.get("nowcast") or []
        frame = past[-1] if past else (nowcast[0] if nowcast else None)
        if not frame or not host:
            return self.prefix
        path = str(frame.get("path") or "")
        if path.startswith("http://") or path.startswith("https://"):
            prefix = path.rstrip("/")
        else:
            prefix = host + "/" + path.lstrip("/")
        with self._lock:
            self.prefix = prefix
            self.fetched_at = time.time()
        return prefix
