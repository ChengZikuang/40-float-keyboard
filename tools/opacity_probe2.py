"""Experiment: how opaque is the Overlay window on the real desktop?

Puts a small plain white reference window on screen, the Overlay on top of
it, and samples screen pixels (overlay background, a key cap, the title bar
and a rounded corner). With white behind, the blended pixel is
own*alpha + 255*(1-alpha), so each sample yields the effective alpha.

    python tools/opacity_probe2.py [keymap.json]
"""

import ctypes
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from layerhud import keyboard_def  # noqa: E402
from layerhud.app import layer_label, load_keymap  # noqa: E402
from layerhud.overlay import BG, CAP, TITLE_BG, TITLE_H, Overlay  # noqa: E402
from layerhud.settings import Settings  # noqa: E402

GWL_EXSTYLE = -20
STYLE_NAMES = [(0x8, "TOPMOST"), (0x80, "TOOLWINDOW"),
               (0x8000000, "NOACTIVATE"), (0x20, "TRANSPARENT"),
               (0x80000, "LAYERED"), (0x200000, "NOREDIRECTIONBITMAP")]


def alpha_of(sample, own):
    return (sum(sample) - 765.0) / (sum(own) - 765.0)


def main():
    app = QApplication(sys.argv)
    keymap = load_keymap(sys.argv[1] if len(sys.argv) > 1 else
                         os.path.join(ROOT, "sample", "diy_layout.json"))[0]
    screen = QGuiApplication.primaryScreen()
    unit = 64.0
    size = (int(12 * unit + 12), int(4 * unit + 12 + TITLE_H))
    origin = screen.availableGeometry().topLeft() + __import__("PySide6.QtCore", fromlist=["QPoint"]).QPoint(40, 40)

    ref = QWidget(None, Qt.FramelessWindowHint | Qt.Tool)
    ref.setAttribute(Qt.WA_ShowWithoutActivating)
    ref.setStyleSheet("background:#ffffff;")
    ref.resize(size[0] + 40, size[1] + 40)
    ref.move(origin)
    ref.show()

    settings = Settings(os.path.join(tempfile.mkdtemp(), "settings.json"))
    settings.update({"opacity": 1.0, "scale": 1.0, "always_show": True,
                     "pos": [origin.x() + 20, origin.y() + 20]})
    overlay = Overlay(settings)
    overlay.set_board(keyboard_def.grid_fallback(keymap),
                      lambda r, c: layer_label(keymap, 0, r, c))
    overlay.set_layer_content(0, "probe")

    def sample(name):
        g = overlay.frameGeometry()
        img = screen.grabWindow(0, g.x(), g.y(), g.width(), g.height()).toImage()

        def px(wx, wy):
            c = img.pixel(int(wx * img.width() / overlay.width()),
                          int(wy * img.height() / overlay.height()))
            return (c >> 16 & 255, c >> 8 & 255, c & 255)

        pts = (("background", px(overlay.width() / 2, TITLE_H + 3), BG),
               ("cap", px(overlay.width() / 2, TITLE_H + overlay.unit_px * 1.5), CAP),
               ("title bar", px(overlay.width() / 2, TITLE_H / 2), TITLE_BG))
        ex = ctypes.windll.user32.GetWindowLongPtrW(int(overlay.winId()), GWL_EXSTYLE)
        print("{:<22} qt_opacity={:.2f} exStyle=[{}]".format(
            name, overlay.windowOpacity(),
            ",".join(n for b, n in STYLE_NAMES if ex & b)))
        for label, s, own in pts:
            print("    {:<10} sample={} own={} alpha={:.2f}".format(
                label, s, (own.red(), own.green(), own.blue()),
                alpha_of(s, (own.red(), own.green(), own.blue()))))
        corner = img.pixel(1, 1) & 0xFFFFFF
        print("    corner pixel over white: #{:06x} (ffffff = fully "
              "transparent)".format(corner))

    def set_opacity(v):
        overlay.setWindowOpacity(v)

    steps = [
        (500, lambda: overlay.show_overlay(instant=True)),
        (1300, lambda: sample("instant show, 1.0")),
        (1700, lambda: set_opacity(0.6)),
        (2300, lambda: sample("set 0.6")),
        (2700, lambda: set_opacity(1.0)),
        (3300, lambda: sample("set 1.0 again")),
        (3700, lambda: overlay.repaint()),
        (4300, lambda: sample("after repaint()")),
        (4700, lambda: (overlay.hide(), overlay.show_overlay(instant=True))),
        (5500, lambda: sample("hidden + shown")),
        (6000, app.quit),
    ]
    for ms, fn in steps:
        QTimer.singleShot(ms, fn)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
