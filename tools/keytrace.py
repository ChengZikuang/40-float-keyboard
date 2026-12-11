"""Passive keyboard event logger via Raw Input (read-only, no injection).

Records down/up events of the keyboard with millisecond stamps and
flags Windows auto-repeats (a down without an intervening up). Used to
verify whether LayerHUD's polling still disturbs typing.

Usage: python -I tools/keytrace.py [--seconds 60] [--csv out.csv]
       [--vid VID_1234]  tag only devices whose raw-input name contains
       this string; without it every keyboard is tagged kb1, kb2, ...
Ctrl+C stops early; a summary prints at the end.
"""

import argparse
import ctypes
import ctypes.wintypes as w
import sys
import time

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WM_INPUT = 0x00FF
RIM_TYPEKEYBOARD = 1
RID_INPUT = 0x10000003
RIDEV_INPUTSINK = 0x00000100
HID_USAGE_PAGE_GENERIC = 1
HID_USAGE_GENERIC_KEYBOARD = 6
WM_DESTROY = 0x0002
WM_QUIT = 0x0012

OUR_VID = None   # set from --vid


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", w.DWORD), ("dwSize", w.DWORD),
                ("hDevice", w.HANDLE), ("wParam", w.WPARAM)]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [("MakeCode", w.WORD), ("Flags", w.WORD), ("Reserved", w.WORD),
                ("VKey", w.WORD), ("Message", w.DWORD),
                ("ExtraInformation", w.DWORD)]


class RAWINPUT(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("keyboard", RAWKEYBOARD)]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, w.HWND, w.UINT, w.WPARAM,
                             ctypes.c_longlong)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", w.HINSTANCE), ("hIcon", w.HANDLE),
                ("hCursor", w.HANDLE), ("hbrBackground", w.HANDLE),
                ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", w.USHORT), ("usUsage", w.USHORT),
                ("dwFlags", w.DWORD), ("hwndTarget", w.HWND)]


class Tracer:
    def __init__(self):
        self.events = []          # (epoch_ms, kind, vkey, scancode, device)
        self.device_names = {}
        self.foreground = None
        self.focus_changes = 0

    # ----------------------------------------------------------- helpers
    def device_tag(self, handle):
        if handle in self.device_names:
            return self.device_names[handle]
        length = w.UINT(256)
        buf = ctypes.create_unicode_buffer(256)
        got = user32.GetRawInputDeviceInfoW(handle, 0x20000007,  # DEVICENAME
                                            buf, ctypes.byref(length))
        name = buf.value if got not in (0, 0xFFFFFFFF) else ""
        tag = OUR_VID if OUR_VID in name.upper() else \
            ("other:" + name[-24:] if name else "unknown")
        self.device_names[handle] = tag
        return tag

    def foreground_window(self):
        hwnd = user32.GetForegroundWindow()
        if hwnd != self.foreground:
            self.foreground = hwnd
            self.focus_changes += 1
            buf = ctypes.create_unicode_buffer(128)
            user32.GetWindowTextW(hwnd, buf, 128)
            self.events.append((int(time.time() * 1000), "FOCUS", 0, 0,
                                buf.value or "?"))
            return buf.value or "?"
        return None

    def on_input(self, lparam):
        size = w.UINT(ctypes.sizeof(RAWINPUT))
        data = RAWINPUT()
        got = user32.GetRawInputData(lparam, RID_INPUT,
                                     ctypes.byref(data), ctypes.byref(size),
                                     ctypes.sizeof(RAWINPUTHEADER))
        if got == 0xFFFFFFFF or data.header.dwType != RIM_TYPEKEYBOARD:
            return
        kb = data.keyboard
        # RI_KEY_BREAK is 0x0001 (0x0002 is RI_KEY_E0, the extended-key flag).
        # Testing 0x0002 instead counted the release of every ordinary key as
        # a second press, i.e. as an "auto-repeat".
        up = bool(kb.Flags & 1)
        tag = self.device_tag(data.header.hDevice)
        kind = "up" if up else "down"
        self.events.append((int(time.time() * 1000), kind, kb.VKey,
                            kb.MakeCode, tag))
        self.foreground_window()

    # ----------------------------------------------------------- summary
    def summarize(self):
        own = [e for e in self.events if e[4] != "unknown"]
        repeats = 0
        bursts = []
        cur_burst = 0
        down_keys = set()
        last_down = {}
        for stamp, kind, vkey, _sc, tag in own:
            if kind == "FOCUS":
                continue
            if kind == "down":
                if vkey in down_keys:
                    repeats += 1
                    cur_burst += 1
                else:
                    down_keys.add(vkey)
                    if cur_burst:
                        bursts.append(cur_burst)
                    cur_burst = 0
                last_down[vkey] = stamp
            elif kind == "up":
                down_keys.discard(vkey)
                if cur_burst:
                    bursts.append(cur_burst)
                cur_burst = 0
        if cur_burst:
            bursts.append(cur_burst)
        held = [(vkey, stamp) for vkey, stamp in last_down.items()
                if vkey in down_keys]
        print(f"events(own keyboard)={len(own)} "
              f"auto_repeats={repeats} bursts={bursts[:20]} "
              f"focus_changes={self.focus_changes}")
        if held:
            end = time.time() * 1000
            for vkey, stamp in held[:5]:
                print(f"  still held: vkey={vkey:#06x} for "
                      f"{(end - stamp) / 1000:.1f}s at trace end")

    def dump_csv(self, path):
        import csv
        with open(path, "w", newline="", encoding="utf-8") as f:
            wr = csv.writer(f)
            wr.writerow(["epoch_ms", "kind", "vkey", "scancode", "device"])
            for row in self.events:
                wr.writerow(row)




def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--csv", default="")
    args = ap.parse_args()

    tracer = Tracer()

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            tracer.on_input(lparam)
        elif msg == WM_DESTROY:
            user32.PostQuitMessage(0)
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    proc = WNDPROC(wndproc)
    hinst = kernel32.GetModuleHandleW(None)
    kernel32.GetModuleHandleW.restype = w.HMODULE
    user32.DefWindowProcW.restype = ctypes.c_longlong
    user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user32.GetRawInputData.restype = w.UINT
    user32.GetRawInputData.argtypes = [w.HANDLE, w.UINT, w.LPVOID,
                                       ctypes.POINTER(w.UINT), w.UINT]
    user32.GetRawInputDeviceInfoW.restype = w.UINT
    user32.CreateWindowExW.restype = w.HWND
    user32.CreateWindowExW.argtypes = [
        w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
    user32.RegisterRawInputDevices.argtypes = [
        ctypes.POINTER(RAWINPUTDEVICE), w.UINT, w.UINT]
    wc = WNDCLASSW()
    wc.lpfnWndProc = proc
    wc.lpszClassName = "LayerHUDKeyTrace"
    wc.hInstance = hinst
    if not user32.RegisterClassW(ctypes.byref(wc)):
        print("RegisterClass failed", file=sys.stderr)
        return 1
    hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "keytrace", 0,
                                  0, 0, 0, 0, -3,   # HWND_MESSAGE
                                  None, hinst, None)
    rid = RAWINPUTDEVICE(HID_USAGE_PAGE_GENERIC, HID_USAGE_GENERIC_KEYBOARD,
                         RIDEV_INPUTSINK, hwnd)
    if not user32.RegisterRawInputDevices(ctypes.byref(rid), 1,
                                          ctypes.sizeof(RAWINPUTDEVICE)):
        print("RegisterRawInputDevices failed", file=sys.stderr)
        return 1
    print(f"tracing {args.seconds:.0f}s - type normally now "
          f"(Ctrl+C stops early)")
    deadline = time.monotonic() + args.seconds
    msg = w.MSG()
    while time.monotonic() < deadline:
        got = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
        if got <= 0:
            break
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    tracer.summarize()
    if args.csv:
        tracer.dump_csv(args.csv)
        print(f"csv: {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
