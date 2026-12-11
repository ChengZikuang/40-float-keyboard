"""Experiment: is the Overlay really opaque over an arbitrary background?

Captures the screen region where the Overlay will appear (background), then
shows the Overlay there, captures again and solves per pixel
shown = alpha * own + (1 - alpha) * background for alpha.

    python tools/opacity_probe3.py [keymap.json]
"""

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QTimer, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from layerhud import keyboard_def  # noqa: E402
from layerhud.app import HeadlessHarness, layer_label, load_keymap  # noqa: E402
from layerhud.overlay import Overlay  # noqa: E402
from layerhud.settings import Settings  # noqa: E402


def stats(name, background, shown, own_img):
    """Median alpha over pixels where the background differs from own."""
    alphas = []
    w, h = own_img.width(), own_img.height()
    for y in range(0, h, 3):
        for x in range(0, w, 3):
            o = own_img.pixel(x, y)
            oa = (o >> 24) & 255
            if oa < 250:
                continue                      # rounded corners etc.
            b = background.pixel(x, y)
            s = shown.pixel(x, y)
            ob = ((o >> 16 & 255) + (o >> 8 & 255) + (o & 255))
            bb = ((b >> 16 & 255) + (b >> 8 & 255) + (b & 255))
            sb = ((s >> 16 & 255) + (s >> 8 & 255) + (s & 255))
            if abs(ob - bb) > 120:            # background visible if transparent
                alphas.append((sb - bb) / float(ob - bb))
    if not alphas:
        print("{}: background equals overlay colour everywhere - no info".format(name))
        return None
    alphas.sort()
    n = len(alphas)
    print("{}: {} informative pixels, alpha min={:.3f} p10={:.3f} "
          "median={:.3f} p90={:.3f} max={:.3f}".format(
              name, n, alphas[0], alphas[n // 10], alphas[n // 2],
              alphas[n * 9 // 10], alphas[-1]))
    return alphas[n // 2]


def main():
    app = QApplication(sys.argv)
    keymap = load_keymap(sys.argv[1] if len(sys.argv) > 1 else
                         os.path.join(ROOT, "sample", "diy_layout.json"))[0]
    screen = QGuiApplication.primaryScreen()
    where = [int(sys.argv[2]), int(sys.argv[3])] if len(sys.argv) > 3 \
        else [300, 300]
    settings = Settings(os.path.join(tempfile.mkdtemp(), "settings.json"))
    settings.update({"opacity": 1.0, "scale": 1.0, "always_show": True,
                     "pos": where})
    overlay = Overlay(settings)
    board = keyboard_def.grid_fallback(keymap)
    overlay.set_board(board, lambda r, c: layer_label(keymap, 0, r, c))
    overlay.set_layer_content(0, "probe")
    # what the overlay paints by itself, rendered offscreen by a second instance
    from PySide6.QtGui import QImage
    own_path = os.path.join(tempfile.mkdtemp(), "own.png")
    HeadlessHarness.screenshot(own_path, keymap, layer=0, title="probe",
                               geometry=board, settings=settings)
    own = QImage(own_path).convertToFormat(QImage.Format_ARGB32)

    # the overlay is placed at the saved position when it is shown; capture
    # that same rectangle before and after
    x, y = settings.get("pos")
    w, h = overlay.width(), overlay.height()
    state = {}

    def grab(key):
        img = screen.grabWindow(0, x, y, w, h).toImage()
        img = img.convertToFormat(own.format())
        state[key] = img.scaled(own.width(), own.height(),
                                Qt.IgnoreAspectRatio, Qt.FastTransformation)

    steps = [
        (300, lambda: grab("background")),
        (600, lambda: overlay.show_overlay(instant=True)),
        (1500, lambda: grab("shown@1.0")),
        (1700, lambda: (stats("opacity 1.0", state["background"], state["shown@1.0"], own),
                        print("   windowOpacity =", overlay.windowOpacity()))),
        (2000, lambda: overlay.setWindowOpacity(0.95)),
        (2700, lambda: grab("shown@0.95")),
        (2900, lambda: (stats("opacity 0.95", state["background"], state["shown@0.95"], own),)),
        (3200, app.quit),
    ]
    for ms, fn in steps:
        QTimer.singleShot(ms, fn)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
