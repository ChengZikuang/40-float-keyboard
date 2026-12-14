"""Windows-side passive key listener (Raw Input, read-only).

A thread with a message-only window receives every key transition Windows
gets from any keyboard and emits it as (qmk_keycode, qmk_mods, down). No
request is ever sent to the keyboard - this listener is the passive mode's
only source: the layer signal keys the firmware holds (KC_F13..KC_F20)
switch the layer, every other key is highlighted as it arrives. It is not
running while matrix polling is on (the two modes never mix).

The emitted keycode is QMK's numeric basic keycode (HID usage), `mods` the
currently held modifiers as QMK's 8-bit bitmask (L: 0x01/02/04/08,
R: 0x10/20/40/80). A physical modifier key transition is emitted like any
key, as QMK's modifier keycode (KC_LCTL..KC_RGUI, 0xE0-0xE7); a modifier
the firmware holds without a key event (e.g. the shift a tap-hold added)
still produces no event. Windows auto-repeat is filtered out (a down for a
key that is already down).
"""

import ctypes
import ctypes.wintypes as w

from PySide6.QtCore import QThread, Signal

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WM_INPUT = 0x00FF
WM_QUIT = 0x0012
HWND_MESSAGE = -3
RID_INPUT = 0x10000003
RIDEV_INPUTSINK = 0x00000100
RI_KEY_BREAK = 0x01
RI_KEY_E0 = 0x02
RI_KEY_E1 = 0x04

WM_KEYDOWN_FIRST = 0x100          # not used; VK comes from RAWKEYBOARD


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
                ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH),
                ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", w.USHORT), ("usUsage", w.USHORT),
                ("dwFlags", w.DWORD), ("hwndTarget", w.HWND)]


def _range(sc0, count, kc0):
    return {sc: kc0 + i for i, sc in enumerate(range(sc0, sc0 + count))}


# PS/2 set-1 make code -> QMK numeric basic keycode (== HID usage, except
# the keypad block, which QMK numbers 0x54-0x63 in its own order). Keyed on
# the MAKE CODE, not the virtual key: the make code identifies the physical
# key, while the virtual key follows the character the layout derives from
# it - a non-US layout renames characters across the board, so a VK table
# highlights the wrong cap for anyone not on a US layout.
SC_TO_KC = {
    0x01: 0x29,                                  # Esc
    0x02: 0x1E, 0x03: 0x1F, 0x04: 0x20,          # 1 2 3
    0x05: 0x21, 0x06: 0x22, 0x07: 0x23,          # 4 5 6
    0x08: 0x24, 0x09: 0x25, 0x0A: 0x26,          # 7 8 9
    0x0B: 0x27, 0x0C: 0x2D, 0x0D: 0x2E,          # 0 - =
    0x0E: 0x2A, 0x0F: 0x2B,                      # Bksp Tab
}
SC_TO_KC.update({0x10: 0x14, 0x11: 0x1A, 0x12: 0x08, 0x13: 0x15,   # Q W E R
                 0x14: 0x17, 0x15: 0x1C, 0x16: 0x18, 0x17: 0x0C,   # T Y U I
                 0x18: 0x12, 0x19: 0x13})                          # O P
SC_TO_KC.update({0x1A: 0x2F, 0x1B: 0x30,          # [ ]
                 0x1C: 0x28})                     # Enter
SC_TO_KC.update({0x1E: 0x04, 0x1F: 0x16, 0x20: 0x07, 0x21: 0x09,   # A S D F
                 0x22: 0x0A, 0x23: 0x0B, 0x24: 0x0D, 0x25: 0x0E,   # G H J K
                 0x26: 0x0F})                                      # L
SC_TO_KC.update({0x27: 0x33, 0x28: 0x34,          # ; '
                 0x29: 0x35, 0x2B: 0x31})         # ` \
SC_TO_KC.update({0x2C: 0x1D, 0x2D: 0x1B,          # Z X
                 0x2E: 0x06, 0x2F: 0x19,          # C V
                 0x30: 0x05, 0x31: 0x11,          # B N
                 0x32: 0x10, 0x33: 0x36,          # M ,
                 0x34: 0x37, 0x35: 0x38})         # . /
SC_TO_KC.update({0x37: 0x55, 0x39: 0x2C,          # KP* Space
                 0x3A: 0x39})                     # CapsLock
SC_TO_KC.update({0x4A: 0x56, 0x4E: 0x57})         # KP- KP+
SC_TO_KC.update(_range(0x3B, 10, 0x3A))           # F1-F10
SC_TO_KC.update({0x45: 0x53, 0x46: 0x47})         # NumLock ScrollLock
SC_TO_KC.update({0x57: 0x44, 0x58: 0x45})         # F11 F12
SC_TO_KC.update(_range(0x64, 11, 0x68))           # F13-F23
SC_TO_KC.update({0x76: 0x73})                     # F24

# Dual-legend keys (make code -> (navigation, keypad)): NumLock on makes
# them keypad digits, off makes them navigation. Decided by the VKey, which
# follows exactly that state.
SC_DUAL = {
    0x47: (0x4A, 0x5F),   # Home / KP 7
    0x48: (0x52, 0x60),   # Up / KP 8
    0x49: (0x4B, 0x61),   # PgUp / KP 9
    0x4B: (0x50, 0x5C),   # Left / KP 4
    0x4C: (None, 0x5D),   # KP 5 (no navigation legend)
    0x4D: (0x4F, 0x5E),   # Right / KP 6
    0x4F: (0x4D, 0x59),   # End / KP 1
    0x50: (0x51, 0x5A),   # Down / KP 2
    0x51: (0x4E, 0x5B),   # PgDn / KP 3
    0x52: (0x49, 0x62),   # Insert / KP 0
    0x53: (0x4C, 0x63),   # Delete / KP .
}

# E0-prefixed make codes (extended keys)
SC_TO_KC_EXT = {
    0x1C: 0x58,   # KP Enter
    0x35: 0x54,   # KP /
    0x37: 0x46,   # PrintScreen
    0x47: 0x4A, 0x48: 0x52, 0x49: 0x4B,           # Home Up PgUp
    0x4B: 0x50, 0x4D: 0x4F, 0x4F: 0x4D,           # Left Right End
    0x50: 0x51, 0x51: 0x4E, 0x52: 0x49, 0x53: 0x4C,  # Down PgDn Ins Del
    0x5D: 0x65,   # Application (Menu)
}

# The VKs the dual keys report while NumLock is on
NUMPAD_VKS = frozenset(range(0x60, 0x6A)) | {0x6E}


def keycode_for(make_code, flags, vkey):
    """HID usage (== QMK basic keycode) for one raw keyboard event, or None.

    Keyed on the PS/2 set-1 make code: it identifies the physical key no
    matter which character Windows derives from it, so the highlight
    follows the key the user actually pressed. `vkey` only picks the
    legend for the dual keys (keypad with NumLock on, navigation with it
    off). `flags` is RAWKEYBOARD.Flags (RI_KEY_E0 / RI_KEY_E1).
    """
    if flags & RI_KEY_E1:                        # Pause (E1 1D 45 ...)
        return 0x48                              # KC_PAUSE
    table = SC_TO_KC_EXT if flags & RI_KEY_E0 else SC_TO_KC
    if make_code in table:
        return table[make_code]
    dual = None if flags & RI_KEY_E0 else SC_DUAL.get(make_code)
    if dual is None:
        return None
    return dual[1] if vkey in NUMPAD_VKS else dual[0]


# PS/2 set-1 make code (plus the E0 flag) -> QMK basic modifier keycode
# (KC_LCTL..KC_RGUI, 0xE0-0xE7). Keyed on the make code, not the virtual
# key: real hardware reports the left/right VKs (VK_LSHIFT 0xA0 ...), but
# injected input and some drivers report the generic VK_SHIFT / VK_CONTROL
# / VK_MENU (0x10 / 0x11 / 0x12) for both sides - only the make code tells
# them apart. These are the same identities the pressed-set uses.
MOD_MAKE_KC = {
    (0x1D, False): 0xE0,      # LCtrl
    (0x2A, False): 0xE1,      # LShift
    (0x38, False): 0xE2,      # LAlt
    (0x5B, True): 0xE3,       # LGui (E0-prefixed)
    (0x1D, True): 0xE4,       # RCtrl (E0-prefixed)
    (0x36, False): 0xE5,      # RShift
    (0x38, True): 0xE6,       # RAlt (E0-prefixed)
    (0x5C, True): 0xE7,       # RGui (E0-prefixed)
}


class RawKeyListener(QThread):
    """Listen for key transitions; one signal per fresh press / release."""

    # QMK basic keycode, modifiers in the report, modifiers that came from
    # real key events, pressed, plus the raw make code and flags for the
    # key trace log. A firmware-held modifier (e.g. the shift a tap-hold
    # layer added) shows up in the report but has no key event, so the two
    # masks differ exactly then.
    sigKey = Signal(int, int, int, bool, int, int)
    # The listener could not start (window / raw input registration).
    # Without it the overlay would simply never highlight a normal key.
    sigFailed = Signal(str)

    # The message-only window class is registered once per process and its
    # window procedure is one process-wide ctypes callback that forwards to
    # the ACTIVE listener - the mode switch stops one listener thread and
    # starts a new one, and each new window must reach its own listener.
    _class_registered = False
    _active = None                   # the listener whose window is live
    _wndproc_cb = None               # the WNDPROC object kept alive

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hwnd = None
        self._stop = False
        self._down = set()          # vkeys currently held
        self._mods = 0              # physically held modifiers (QMK 8-bit)

    def stop(self):
        """Ask the message loop to end (called from any thread)."""
        self._stop = True
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_QUIT, 0, 0)

    # ------------------------------------------------------------ messages
    def run(self):
        user32.DefWindowProcW.restype = ctypes.c_longlong
        user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        user32.GetAsyncKeyState.argtypes = [w.INT]
        user32.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND,
                                       w.UINT, w.UINT]
        user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        # Without argtypes every int argument goes out as a 32-bit c_int,
        # and a 64-bit handle (hInstance, a raw-input HANDLE) then raises
        # OverflowError - which killed this thread silently and took the
        # whole passive path down with it.
        user32.CreateWindowExW.restype = w.HWND
        user32.CreateWindowExW.argtypes = [
            w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        user32.GetRawInputData.restype = w.UINT
        user32.GetRawInputData.argtypes = [w.HANDLE, w.UINT, w.LPVOID,
                                           ctypes.POINTER(w.UINT), w.UINT]
        user32.RegisterClassW.restype = w.ATOM
        user32.RegisterRawInputDevices.restype = w.BOOL
        kernel32.GetModuleHandleW.restype = w.HMODULE

        if RawKeyListener._wndproc_cb is None:
            # The ctypes callback behind the window class is created once and
            # is never dropped again: Windows keeps a pointer to it in the
            # class, so it must outlive every listener - even one whose
            # registration "failed" (the class may already exist).
            RawKeyListener._wndproc_cb = WNDPROC(RawKeyListener._class_wndproc)
        if not RawKeyListener._class_registered:
            wc = WNDCLASSW()
            wc.lpszClassName = "LayerHUDKeyListener"
            wc.hInstance = kernel32.GetModuleHandleW(None)
            wc.lpfnWndProc = RawKeyListener._wndproc_cb
            if not user32.RegisterClassW(ctypes.byref(wc)):
                self.sigFailed.emit("RegisterClassW failed")
                return
            RawKeyListener._class_registered = True
        RawKeyListener._active = self
        hwnd = user32.CreateWindowExW(
            0, "LayerHUDKeyListener", "layerhud-keys", 0, 0, 0, 0, 0,
            HWND_MESSAGE, None, kernel32.GetModuleHandleW(None), None)
        if not hwnd:
            RawKeyListener._active = None
            self.sigFailed.emit("CreateWindowExW failed")
            return
        self._hwnd = hwnd
        rid = RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, hwnd)   # keyboard
        if not user32.RegisterRawInputDevices(
                ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE)):
            RawKeyListener._active = None
            self.sigFailed.emit("RegisterRawInputDevices failed")
            return
        msg = w.MSG()
        while not self._stop:
            got = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if got <= 0:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self._hwnd = None
        if RawKeyListener._active is self:
            RawKeyListener._active = None

    @staticmethod
    def _class_wndproc(hwnd, msg, wparam, lparam):
        """The registered window procedure: hands WM_INPUT to whichever
        listener is active (a module-level function object, so nothing bound
        to one instance is ever dangling)."""
        try:
            active = RawKeyListener._active
            if msg == WM_INPUT and active is not None:
                active._on_input(lparam)
        except Exception:                     # never raise inside a hook
            pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _on_input(self, lparam):
        size = w.UINT(ctypes.sizeof(RAWINPUT))
        data = RAWINPUT()
        # restype is w.UINT, so a failure comes back as 0xFFFFFFFF; a
        # ctypes instance would never compare equal to a plain int
        if user32.GetRawInputData(
                lparam, RID_INPUT, ctypes.byref(data), ctypes.byref(size),
                ctypes.sizeof(RAWINPUTHEADER)) == 0xFFFFFFFF or \
                data.header.dwType != 1:                      # keyboard
            return
        kb = data.keyboard
        down = not (kb.Flags & RI_KEY_BREAK)
        ext = bool(kb.Flags & RI_KEY_E0)
        # a modifier by make code (never by VKey - see MOD_MAKE_KC); the
        # E1 Pause sequence reports make code 0x1D and must not pass for
        # LCtrl
        mod_kc = None if kb.Flags & RI_KEY_E1 \
            else MOD_MAKE_KC.get((kb.MakeCode, ext))
        if mod_kc is not None:                                # a modifier
            key_id = (kb.MakeCode, ext)
            if down:
                if key_id in self._down:
                    return                                    # auto-repeat
                self._down.add(key_id)
                self._mods |= 1 << (mod_kc - 0xE0)
            elif key_id in self._down:
                self._down.discard(key_id)
                self._mods &= ~(1 << (mod_kc - 0xE0))
            else:
                return                                        # stray up
            # emitted like any key so the overlay highlights the modifier
            # cap; report from Windows so a firmware-held shift still shows
            report = self._report_mods()
            self.sigKey.emit(mod_kc, report, self._mods, down,
                             kb.MakeCode, kb.Flags)
            return
        kc = keycode_for(kb.MakeCode, kb.Flags, kb.VKey)
        if kc is None or kc < 0x04:
            return
        # auto-repeat is a down for a key already held; the identity is the
        # physical key (make code + extended flag), not the character
        key_id = (kb.MakeCode, kb.Flags & RI_KEY_E0)
        if down:
            if key_id in self._down:
                return
            self._down.add(key_id)
        elif key_id in self._down:
            self._down.discard(key_id)
        else:
            return                                           # stray up
        # The report's modifier byte is not exposed per event; querying the
        # key state here reflects it (plus whatever is physically held).
        report = self._report_mods()
        self.sigKey.emit(kc, report, self._mods, down,
                         kb.MakeCode, kb.Flags)

    def _report_mods(self):
        """Modifier bits as Windows sees them right now (physical keys plus
        any the firmware is holding for us)."""
        mods = 0
        for vk, bit in ((0xA2, 0x01), (0xA0, 0x02), (0xA4, 0x04),
                        (0x5B, 0x08), (0xA3, 0x10), (0xA1, 0x20),
                        (0xA5, 0x40), (0x5C, 0x80)):
            if user32.GetAsyncKeyState(vk) & 0x8000:
                mods |= bit
        return mods
