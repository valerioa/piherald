import sys

from piherald.boot import configure

configure(sys.argv[1:])

from piherald.app import PiHeraldApp

PiHeraldApp().run()
