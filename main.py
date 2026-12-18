"""Pi Herald.

Windowed, for a Mac or Linux desk::

    python main.py -w
    python main.py -w 1920x1200
    python main.py -w 1920x1200 -cachenews

``-w WIDTHxHEIGHT`` uses that many layout pixels. ``1920x1200`` matches the
touchscreen. ``-cachenews`` shows saved stories and does not call the news
API. Fullscreen, on the panel::

    python main.py
"""

import sys

from piherald.boot import configure

configure(sys.argv[1:])

from piherald.app import PiHeraldApp


def main() -> None:
    PiHeraldApp().run()


if __name__ == "__main__":
    main()
