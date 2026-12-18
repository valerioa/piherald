"""Resolve a ticker font to a file Kivy can open.

An empty result means the built-in Roboto font.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

_HELVETICA = (
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/Library/Fonts/Helvetica.ttf",
)

_DEJAVU = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
)


def resolve_font(name: str) -> str:
    text = (name or "").strip()
    if not text or text.lower() in {"roboto", "default"}:
        return ""
    direct = Path(text).expanduser()
    if direct.is_file():
        return str(direct)
    key = " ".join(text.lower().replace("-", " ").split())
    if key in {"helvetica", "helvetica neue"}:
        for candidate in _HELVETICA:
            if Path(candidate).is_file():
                return candidate
    matched = _fc_match(text)
    if matched:
        return matched
    for candidate in _DEJAVU:
        if Path(candidate).is_file():
            return candidate
    return ""


def _fc_match(name: str) -> str:
    try:
        result = subprocess.run(
            ["fc-match", "-f", "%{file}", name],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    path = result.stdout.strip()
    if result.returncode == 0 and path and Path(path).is_file():
        return path
    return ""
