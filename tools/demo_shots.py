"""Run the scripted demo in a real window and capture the overlay at key
moments, to check what the offscreen platform cannot: window opacity,
topmost band, real placement.

    python tools/demo_shots.py <out_dir> [keymap.json]

The overlay appears on the primary screen for about 8 seconds.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import layerhud.app as appmod  # noqa: E402
from tools.winorder import overlay_status  # noqa: E402


def main():
    out = sys.argv[1]
    keymap = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        ROOT, "sample", "diy_layout.json")
    os.makedirs(out, exist_ok=True)
    original_start = appmod.DemoPlayer.start

    def grab(player, name):
        overlay = player.ctrl.overlay
        g = overlay.frameGeometry()
        img = QApplication.primaryScreen().grabWindow(
            0, g.x(), g.y(), g.width(), g.height())
        img.save(os.path.join(out, name))
        print("{:<18} visible={} opacity={:.2f} target={:.2f} fading={} "
              "pos=({},{}) size={}x{} title={!r} above_zcode={}".format(
                  name, overlay.isVisible(), overlay.windowOpacity(),
                  overlay.opacity_target, overlay._fade_timer.isActive(),
                  overlay.x(), overlay.y(), overlay.width(), overlay.height(),
                  overlay.title, overlay_status()[0]), flush=True)

    def start(self):
        original_start(self)
        shots = [(1300, "1_hold_fn.png"), (2300, "2_quick_tap.png"),
                 (3900, "3_hold_space.png"), (5600, "4_menu_toggled.png"),
                 (7300, "5_menu_off.png")]
        for ms, name in shots:
            QTimer.singleShot(ms, lambda n=name: grab(self, n))

    appmod.DemoPlayer.start = start
    sys.argv = ["LayerHUD", "--demo", "--json", keymap]
    from layerhud.__main__ import main as run_app
    return run_app()


if __name__ == "__main__":
    sys.exit(main() or 0)
