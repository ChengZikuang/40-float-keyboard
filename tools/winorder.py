"""Diagnostic: where does the LayerHUD overlay sit in the Windows Z-order?

    python tools/winorder.py

Lists the overlay window's extended styles and every window stacked above a
reference window (default title contains "ZCode"). Read-only.
"""

import ctypes
import ctypes.wintypes as w
import os

GWL_EXSTYLE = -20
GW_HWNDPREV = 3
STYLE_NAMES = [(0x8, "TOPMOST"), (0x80, "TOOLWINDOW"),
               (0x8000000, "NOACTIVATE"), (0x20, "TRANSPARENT"),
               (0x80000, "LAYERED"), (0x40000, "APPWINDOW"),
               (0x8088, "?")]

u = ctypes.windll.user32
u.GetWindowLongPtrW.restype = ctypes.c_longlong
u.GetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int]
u.GetWindow.argtypes = [w.HWND, w.UINT]
u.GetWindow.restype = w.HWND


def flags(ex):
    return ",".join(n for b, n in STYLE_NAMES[:6] if ex & b)


def describe(h):
    cls = ctypes.create_unicode_buffer(128)
    u.GetClassNameW(h, cls, 128)
    n = u.GetWindowTextLengthW(h)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(h, buf, n + 1)
    return cls.value, buf.value, u.GetWindowLongPtrW(h, GWL_EXSTYLE)


def overlay_status(verbose=False):
    """(above_zcode, [hwnd...]) for this process's visible Qt top-level windows."""
    me = os.getpid()
    mine, zc = [], []
    pid = w.DWORD()

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def cb(h, _):
        if not u.IsWindowVisible(h):
            return True
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        cls, title, ex = describe(h)
        if pid.value == me and cls.startswith("Qt6") and \
                ("QWindowTool" in cls or "QWindowIcon" in cls):
            mine.append((h, cls, ex))
        elif "ZCode" in title:
            zc.append((h, cls, ex))
        return True

    u.EnumWindows(cb, 0)
    if not mine or not zc:
        return None, [h for h, _, _ in mine]
    above = set()
    h = zc[0][0]
    while True:
        h = u.GetWindow(h, GW_HWNDPREV)
        if not h:
            break
        above.add(h)
    if verbose:
        for h, c, ex in mine:
            print("   hwnd=%#x class=%s exStyle=%#x [%s] topmost=%s above=%s" % (
                h, c, ex, flags(ex), bool(ex & 0x8), h in above))
    return all(h in above for h, _, _ in mine), [h for h, _, _ in mine]


def main():
    ok, _ = overlay_status(verbose=True)
    print("LayerHUD above ZCode:", ok)


if __name__ == "__main__":
    main()
