"""Turn the attached panel on or off.

The Mac display is left alone. On the Pi the HDMI output or the backlight
is powered down so the panel can sleep.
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


def wlr_commands(listing: str, on: bool) -> list[list[str]]:
    flag = "--on" if on else "--off"
    return [["wlr-randr", "--output", name, flag] for name in _wlr_names(listing)]


def xrandr_commands(listing: str, on: bool) -> list[list[str]]:
    flag = "--auto" if on else "--off"
    return [["xrandr", "--output", name, flag] for name in _xrandr_names(listing)]


def _try_outputs(on: bool, run) -> str | None:
    listed = run(["wlr-randr"])
    if _ok(listed):
        commands = wlr_commands(getattr(listed, "stdout", "") or "", on)
        if commands and _any_ok(commands, run):
            return "wlr-randr"
    listed = run(["xrandr"])
    if _ok(listed):
        commands = xrandr_commands(getattr(listed, "stdout", "") or "", on)
        if commands and _any_ok(commands, run):
            return "xrandr"
    power = "1" if on else "0"
    result = run(["vcgencmd", "display_power", power])
    if _ok(result):
        return "vcgencmd"
    return None


def _wlr_names(listing: str) -> list[str]:
    names: list[str] = []
    for line in listing.splitlines():
        if not line or line[0].isspace():
            continue
        name = line.split(" ", 1)[0].strip()
        if name:
            names.append(name)
    return names


def _xrandr_names(listing: str) -> list[str]:
    names: list[str] = []
    for line in listing.splitlines():
        if " connected" in line:
            names.append(line.split(" ", 1)[0])
    return names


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


def _any_ok(commands: list[list[str]], run) -> bool:
    worked = False
    for command in commands:
        worked = _ok(run(command)) or worked
    return worked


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
