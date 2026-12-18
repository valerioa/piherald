"""Download map and radar tiles onto disk. Callbacks run on the worker thread."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import requests

from piherald.http_client import HEADERS
from piherald.paths import CACHE_DIR
from piherald.quota import QuotaError, take

logger = logging.getLogger("piherald.tiles")

TILE_URL_TIMEOUT = 12
_WORKERS = 4


def mapbox_tile_url(token: str, zoom: int, x: int, y: int) -> str:
    safe = quote(token, safe="")
    return (
        "https://api.mapbox.com/styles/v1/mapbox/dark-v11/tiles/"
        f"256/{zoom}/{x}/{y}?access_token={safe}"
    )


def radar_tile_url(prefix: str, zoom: int, x: int, y: int) -> str:
    # Universal Blue, smoothed, with the snow layer. Free tiles stop at zoom 7.
    return f"{prefix}/256/{zoom}/{x}/{y}/2/1_1.png"


def tile_cache_path(kind: str, zoom: int, x: int, y: int, frame: str = "") -> Path:
    wrapped = x % (1 << zoom) if zoom >= 0 else x
    parts = [CACHE_DIR, kind]
    if frame:
        parts.append(_safe(frame))
    parts.extend([str(zoom), str(wrapped)])
    return Path(*parts) / f"{y}.png"


def frame_id(prefix: str) -> str:
    return _safe(prefix.rstrip("/").split("/")[-1] or "frame")


class TileFetcher:
    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="tiles")
        self._lock = threading.Lock()
        self._inflight: set[tuple] = set()
        self._failed_until: dict[tuple, float] = {}
        self.auth_failed = False
        self.resume_in = 0.0

    def request(self, key: tuple, url: str, dest: Path, on_done) -> None:
        """Fetch ``url`` into ``dest``. ``on_done(key, path or None, error)`` runs off the UI thread."""
        if self.auth_failed and key and key[0] == "map":
            return
        now = time.time()
        with self._lock:
            until = self._failed_until.get(key, 0)
            if now < until or key in self._inflight:
                return
            if dest.is_file() and dest.stat().st_size > 32:
                path = dest
            else:
                path = None
                self._inflight.add(key)
        if path is not None:
            on_done(key, path, None)
            return
        self._executor.submit(self._download, key, url, dest, on_done)

    def _download(self, key: tuple, url: str, dest: Path, on_done) -> None:
        error = None
        path = None
        try:
            role = "maps" if key and key[0] == "map" else "radar" if key and key[0] == "radar" else ""
            if role:
                take(role)
            response = requests.get(url, headers=HEADERS, timeout=TILE_URL_TIMEOUT)
            if response.status_code in (401, 403) and key and key[0] == "map":
                self.auth_failed = True
                error = "auth"
                self._cool(key, 3600)
            elif response.status_code == 200 and response.content:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(response.content)
                path = dest
            elif response.status_code == 404:
                error = "missing"
                self._cool(key, 600)
            else:
                error = f"HTTP {response.status_code}"
                self._cool(key, 30)
                logger.info("Tile %s failed: %s", key[0], error)
        except QuotaError as exc:
            delay = max(1.0, exc.resume_at - time.time())
            self._cool(key, delay)
            self.resume_in = delay
            error = "limit"
        except requests.RequestException as exc:
            error = exc.__class__.__name__
            self._cool(key, 30)
            logger.info("Tile %s failed: %s", key[0], error)
        finally:
            with self._lock:
                self._inflight.discard(key)
        on_done(key, path, error)

    def _cool(self, key: tuple, seconds: float) -> None:
        with self._lock:
            self._failed_until[key] = time.time() + seconds


def _safe(part: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in part)
