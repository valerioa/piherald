"""Turn the attached panel on or off.

The Mac display is left alone. On the Pi the panel is powered with wlopm.
That blanks the output without removing it, so the Wayland session stays
logged in. Disabling the output with wlr-randr returns the desktop to the
login screen. The backlight is powered down as well when the kernel
exposes one.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_BACKLIGHT = Path("/sys/class/backlight")


def set_panel_power(
    on: bool,
    *,
    run=None,
    platform: str | None = None,
    backlight_root: Path | None = None,
) -> str | None:
    """Power the panel. Return the tool that did it, or None if none did.

    ``run`` is ``subprocess.run`` in production. Tests pass a fake.
    """
    if (platform or sys.platform) == "darwin":
        return None
    run = run or _run
    root = _BACKLIGHT if backlight_root is None else backlight_root
    if on and _set_backlight(True, root):
        light = "backlight"
    else:
        light = None
    tool = _try_outputs(on, run)
    if not on:
        if _set_backlight(False, root):
            light = "backlight"
    return tool or light


def _try_outputs(on: bool, run) -> str | None:
    # '*' is an output name for wlopm, not a shell glob. It covers every panel.
    flag = "--on" if on else "--off"
    if _ok(run(["wlopm", flag, "*"])):
        return "wlopm"
    return None


def _set_backlight(on: bool, root: Path) -> bool:
    if not root.is_dir():
        return False
    # 0 is unblank. 4 is powerdown. See the kernel backlight ABI.
    flag = "0" if on else "4"
    changed = False
    for panel in root.iterdir():
        path = panel / "bl_power"
        try:
            path.write_text(flag)
        except OSError:
            continue
        changed = True
    return changed


def _ok(result: object) -> bool:
    return result is not None and getattr(result, "returncode", 1) == 0


def _run(args: list[str]):
    try:
        return subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            timeout=8,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
