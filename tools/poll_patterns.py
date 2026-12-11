"""A/B test: does the polling pace make the keyboard stall (and typing
auto-repeat)? Runs keytrace-style event logging plus a configurable matrix
poll loop in phases, then prints per-phase stats.

Phases (default):
  off 10s -> 100Hz 30s -> 100Hz+cooldown 30s -> 20Hz 30s -> 5Hz 30s -> off 10s

Type normally the whole time. The summary per phase shows poll failures,
the longest silence and auto-repeats, so a phase that triggers stalls
stands out immediately.
"""

import argparse
import ctypes
import ctypes.wintypes as w
import sys
import threading
import time

sys.path.insert(0, __file__.rsplit("\\tools", 1)[0])

from layerhud.vial_device import DeviceError, VialProtocol, enumerate_vial_paths

# reuse keytrace's raw-input plumbing
import importlib.util
spec = importlib.util.spec_from_file_location(
    "keytrace", __file__.rsplit("\\", 1)[0] + "\\keytrace.py")
keytrace = importlib.util.module_from_spec(spec)
spec.loader.exec_module(keytrace)

user32 = ctypes.windll.user32


class Poller(threading.Thread):
    def __init__(self, shared):
        super().__init__(daemon=True)
        self.shared = shared          # {"hz": float, "cooldown": bool}
        self.stats = []               # per phase: dict
        self._stop = False

    def stop(self):
        self._stop = True

    def open(self):
        paths = enumerate_vial_paths()
        for info in paths:
            try:
                dev = __import__("hid").device()
                dev.open_path(info["path"])
                proto = VialProtocol(dev)
                _ver, uid = proto.get_keyboard_id(retries=1)
                print(f"opened keyboard uid={uid}")
                return proto
            except (DeviceError, OSError):
                continue
        print("no keyboard found - polling phases will be skipped")
        return None

    def run(self):
        proto = self.open()
        plan = self.shared["plan"]
        for name, hz, seconds in plan:
            phase = {"name": name, "hz": hz, "sends": 0, "fails": 0,
                     "max_silent_ms": 0, "fail_start": None,
                     "start": time.monotonic()}
            self.shared["phase"] = name
            print(f"--- phase {name} ({hz:.0f} Hz, {seconds:.0f}s) - type "
                  f"normally ---", flush=True)
            end = time.monotonic() + seconds
            next_send = 0.0
            cooldown_until = 0.0
            fails = 0
            while time.monotonic() < end and not self._stop:
                now = time.monotonic()
                if now < max(next_send, cooldown_until):
                    time.sleep(0.002)
                    continue
                if hz <= 0:
                    time.sleep(0.05)
                    continue
                try:
                    proto.get_matrix_state(4, 12)
                    phase["sends"] += 1
                    if phase["fail_start"] is not None:
                        silent = (now - phase["fail_start"]) * 1000.0
                        phase["max_silent_ms"] = max(phase["max_silent_ms"],
                                                     silent)
                        phase["fail_start"] = None
                    fails = 0
                except (DeviceError, OSError):
                    phase["fails"] += 1
                    if phase["fail_start"] is None:
                        phase["fail_start"] = now
                    fails += 1
                    cooldown = min(6000.0, 1500.0 * 2 ** (fails - 1)) \
                        if self.shared["cooldown"] else 0.0
                    cooldown_until = now + cooldown / 1000.0
                next_send = time.monotonic() + (1.0 / hz if hz else 0.05)
            if phase["fail_start"] is not None:
                silent = (time.monotonic() - phase["fail_start"]) * 1000.0
                phase["max_silent_ms"] = max(phase["max_silent_ms"], silent)
            self.stats.append(phase)
            print(f"    sends={phase['sends']} fails={phase['fails']} "
                  f"longest_silence={phase['max_silent_ms']:.0f} ms",
                  flush=True)
            if proto is None:
                break
        self.shared["done"] = True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds-per-phase", type=float, default=None)
    args = ap.parse_args()
    s = args.seconds_per_phase
    plan = [("off", 0, s or 10), ("100Hz", 100, s or 30),
            ("100Hz+cooldown", 100, s or 30), ("20Hz", 20, s or 30),
            ("5Hz", 5, s or 30), ("off-end", 0, s or 10)]
    shared = {"plan": plan, "cooldown": False, "phase": "", "done": False}
    poller = Poller(shared)
    poller.start()

    # raw-input tracing in this thread's message loop
    tracer = keytrace.Tracer()

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == keytrace.WM_INPUT:
            tracer.on_input(lparam)
        elif msg == keytrace.WM_DESTROY:
            user32.PostQuitMessage(0)
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    proc = keytrace.WNDPROC(wndproc)
    kernel32 = ctypes.windll.kernel32
    hinst = kernel32.GetModuleHandleW(None)
    wc = keytrace.WNDCLASSW()
    wc.lpfnWndProc = proc
    wc.lpszClassName = "LayerHUDPollPatterns"
    wc.hInstance = hinst
    user32.RegisterClassW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "pollpatterns", 0,
                                  0, 0, 0, 0, w.HWND_MESSAGE, None,
                                  hinst, None)
    rid = keytrace.RAWINPUTDEVICE(1, 6, keytrace.RIDEV_INPUTSINK, hwnd)
    user32.RegisterRawInputDevices(ctypes.byref(rid), 1,
                                   ctypes.sizeof(keytrace.RAWINPUTDEVICE))

    msg = w.MSG()
    while not shared["done"]:
        got = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
        if got <= 0:
            break
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    poller.stop()
    poller.join(timeout=5)

    print("\n==== summary ====")
    for phase in poller.stats:
        print(f"{phase['name']:>16}: sends={phase['sends']} "
              f"fails={phase['fails']} "
              f"longest_silence={phase['max_silent_ms']:.0f} ms")
    tracer.summarize()


if __name__ == "__main__":
    sys.exit(main())
