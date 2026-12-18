"""Colors for a 1200px-tall design. The app scales dpi with the window."""

BG = [0.047, 0.067, 0.090, 1]
CARD = [0.102, 0.145, 0.188, 1]
CARD_EDGE = [0.188, 0.235, 0.290, 1]
TEXT = [0.945, 0.957, 0.973, 1]
MUTED = [0.620, 0.694, 0.765, 1]
WARN = [0.965, 0.760, 0.380, 1]
CHIP = [0.035, 0.050, 0.075, 0.84]
MAP_BG = [0.055, 0.075, 0.098, 1]
BUTTON = [0.090, 0.120, 0.160, 0.92]


def design_px(size: float) -> float:
    """Pixels for a 1200px-tall design. ``sp()`` is smaller at the panel dpi."""
    from kivy.core.window import Window

    return float(size) * float(Window.height) / 1200.0
