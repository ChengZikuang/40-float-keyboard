"""Run the real app for a limited time, then quit the way the tray's "退出"
does - to verify state transitions, the log and a clean shutdown.

    python tools/autoquit_run.py <seconds> [--demo] [--json file]

Prints every device state change and hint with a timestamp.
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import layerhud.app as appmod  # noqa: E402
from layerhud.tray import Tray  # noqa: E402


def main():
    seconds = float(sys.argv[1])
    extra = sys.argv[2:]
    t0 = time.monotonic()
    tray_holder = {}

    class TimedApp(appmod.QApplication):
        def exec(self):
            def quit_like_tray():
                print("[{:6.2f}s] tray 退出 pressed".format(time.monotonic() - t0),
                      flush=True)
                tray_holder["tray"].quit_requested.emit()

            QTimer.singleShot(int(seconds * 1000), quit_like_tray)
            return super().exec()

    original_init = Tray.__init__
    original_state = Tray.set_state
    original_hint = Tray.hint

    def init(self, settings):
        original_init(self, settings)
        tray_holder["tray"] = self

    def set_state(self, code, payload=None):
        original_state(self, code, payload)
        print("[{:6.2f}s] state {} {}".format(
            time.monotonic() - t0, code, payload or ""), flush=True)

    def hint(self, text, repeat_after_s=30.0):
        before = len(self.tray.messages) if hasattr(self.tray, "messages") else None
        original_hint(self, text, repeat_after_s)
        print("[{:6.2f}s] hint {}".format(time.monotonic() - t0, text.replace("\n", " / ")),
              flush=True)

    from PySide6.QtCore import QTimer
    Tray.__init__ = init
    Tray.set_state = set_state
    Tray.hint = hint
    appmod.QApplication = TimedApp
    sys.argv = ["LayerHUD"] + extra
    from layerhud.__main__ import main as run_app
    code = run_app()
    print("[{:6.2f}s] run() returned {}".format(time.monotonic() - t0, code),
          flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main() or 0)
