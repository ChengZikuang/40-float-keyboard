"""Passive print of raw keyboard events (no injection, no requests).

Starts the app's own raw-input listener and prints every key event with
its original fields (make code, flags) and the keycode it translates to.
Use it to check the scan-code mapping against a real keyboard.

    python -I tools/probe_rawinput.py

Runs until Ctrl+C; nothing is ever sent to the keyboard.
"""

import sys
import time

ROOT = __file__.rsplit("\\tools", 1)[0]
sys.path.insert(0, ROOT)

from PySide6.QtCore import QCoreApplication  # noqa: E402

from layerhud.key_listener import RawKeyListener  # noqa: E402


def main():
    app = QCoreApplication(sys.argv)

    def on_key(kc, report, phys, down, make_code, flags):
        print(f"{time.strftime('%H:%M:%S')} {'dn' if down else 'up'} "
              f"make={make_code:#04x} flags={flags:#04x} -> kc={kc:#04x} "
              f"rep={report:#04x}", flush=True)

    listener = RawKeyListener()
    listener.sigKey.connect(on_key)
    listener.sigFailed.connect(
        lambda reason: print(f"sigFailed: {reason}", flush=True))
    listener.start()
    print("listening - press keys (Ctrl+C stops)", flush=True)
    app.exec()
    return 0


if __name__ == "__main__":
    sys.exit(main())
