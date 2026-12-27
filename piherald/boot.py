"""Set Kivy graphics options before any other Kivy module is imported."""

from __future__ import annotations

import os
import re
import sys

# The 14-inch touchscreen. Fullscreen uses this size.
PANEL_SIZE = (1920, 1200)
# Desk preview when -w is given without a size.
DESK_SIZE = (1440, 900)
_MIN_SIZE = (1100, 680)
_GEOMETRY = re.compile(r"^(\d+)x(\d+)$", re.IGNORECASE)


class UsageError(Exception):
    """The command line asked for a window size that is not WIDTHxHEIGHT."""


# Set by configure() when the user passes a geometry, for example -w 1920x1200.
requested_layout: tuple[int, int] | None = None
# Set by configure() when the user passes -cachenews.
cache_news = False


def window_request(argv: list[str]) -> tuple[tuple[int, int] | None, bool]:
    """Return ``(size, explicit)``.

    ``size`` is None for fullscreen. ``explicit`` is true when the user named a
    geometry. ``-w`` alone is the desk size. The last ``-w`` wins.
    """
    chosen: tuple[int, int] | None = None
    explicit = False
    windowed = False
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "-w":
            windowed = True
            nxt = argv[index + 1] if index + 1 < len(argv) else ""
            if nxt and not nxt.startswith("-"):
                chosen = parse_geometry(nxt)
                explicit = True
                index += 2
                continue
            chosen = DESK_SIZE
            explicit = False
        elif arg.startswith("-w") and _GEOMETRY.fullmatch(arg[2:]):
            windowed = True
            chosen = parse_geometry(arg[2:])
            explicit = True
        index += 1
    if not windowed:
        return None, False
    return chosen, explicit


def news_cache_only(argv: list[str]) -> bool:
    """True when ``-cachenews`` is present. News is then read from disk only."""
    return "-cachenews" in argv


def window_size(argv: list[str]) -> tuple[int, int] | None:
    """Return a window size when ``-w`` is present, else None for fullscreen."""
    size, _explicit = window_request(argv)
    return size


def system_size_for(layout: tuple[int, int], scale: int = 1) -> tuple[int, int]:
    """SDL window size whose framebuffer matches ``layout`` at ``scale`` pixels per point."""
    scale = max(1, int(scale))
    return max(1, round(layout[0] / scale)), max(1, round(layout[1] / scale))


def parse_geometry(text: str) -> tuple[int, int]:
    match = _GEOMETRY.fullmatch(text.strip())
    if match is None:
        raise UsageError(f"expected a size like 1920x1200, got {text!r}")
    width, height = int(match.group(1)), int(match.group(2))
    if width < 1 or height < 1:
        raise UsageError(f"expected a size like 1920x1200, got {text!r}")
    return width, height


def skip_xrandr(platform: str | None = None) -> None:
    """Do not let SDL query XRandR.

    wlopm powers the panel down. SDL, running through Xwayland, then calls
    RRGetOutputInfo on that output. X treats the output as invalid and its
    default error handler exits the process: BadRROutput. The panel size is
    fixed, so SDL does not need XRandR. The variable must be set before SDL
    initializes.
    """
    if (platform or sys.platform) == "darwin":
        return
    os.environ["SDL_VIDEO_X11_XRANDR"] = "0"


def configure(argv: list[str]) -> None:
    global requested_layout, cache_news
    os.environ.setdefault("KIVY_NO_ARGS", "1")
    # Before Kivy opens its window. SDL reads this when the video driver starts.
    skip_xrandr()
    # Before Kivy installs its handlers, so the startup lines carry a time.
    from piherald.log import install_log_timestamps, now_stamp

    install_log_timestamps()
    try:
        size, explicit = window_request(argv)
    except UsageError as exc:
        print(f"{now_stamp()} piherald: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    requested_layout = size if explicit else None
    cache_news = news_cache_only(argv)

    from kivy.config import Config

    # The import above flushes Kivy's startup lines. Stamp again so a handler
    # created during that import uses the same clock.
    install_log_timestamps()
    Config.set("kivy", "log_level", "info")
    # A tap on the place name types a city or ZIP. Dock a virtual keyboard
    # and keep a real keyboard working. Its dismiss key is Escape, so Escape
    # must not quit the dashboard.
    Config.set("kivy", "keyboard_mode", "systemanddock")
    Config.set("kivy", "exit_on_escape", "0")
    Config.set("graphics", "resizable", "1")
    if sys.platform != "darwin":
        # Each crawl frame blits the full panel. Multisampling that blit
        # drops frames on the Pi 4. Vsync locks the steps to the refresh.
        Config.set("graphics", "multisamples", "0")
        Config.set("graphics", "vsync", "1")
        Config.set("graphics", "maxfps", "60")
    if size is not None:
        # A named geometry is the layout resolution. Retina displays put two
        # pixels behind each point, so the SDL window is opened at half size
        # and the app corrects it from the real density.
        width, height = system_size_for(size, 2 if explicit and sys.platform == "darwin" else 1)
        Config.set("graphics", "fullscreen", "0")
        Config.set("graphics", "width", str(width))
        Config.set("graphics", "height", str(height))
        if explicit:
            Config.set("graphics", "minimum_width", str(width))
            Config.set("graphics", "minimum_height", str(height))
        else:
            Config.set("graphics", "minimum_width", str(min(_MIN_SIZE[0], width)))
            Config.set("graphics", "minimum_height", str(min(_MIN_SIZE[1], height)))
        # A mouse drags with one cursor. Pinch still works on a real touchscreen.
        Config.set("input", "mouse", "mouse,multitouch_on_demand")
    else:
        Config.set("graphics", "fullscreen", "auto")
        Config.set("graphics", "width", str(PANEL_SIZE[0]))
        Config.set("graphics", "height", str(PANEL_SIZE[1]))
    # The touchscreen is also reported as a mouse click. Without this, one
    # key press on the virtual keyboard inserts two characters.
    from piherald.touchfilter import install

    install()
