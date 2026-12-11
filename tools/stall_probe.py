"""Correlate keyboard stalls with what Windows receives from the keyboard.

    python -I tools/stall_probe.py [--plan off:30,40:60,15:30] [--csv out.csv]

One interleaved timeline (millisecond stamps) of:

  KEY   key events as Windows received them (Raw Input, read-only):
        down / REPEAT (a second down without an up = Windows auto-repeat)
        / up with the hold time
  MAT   matrix changes seen by the polls (same wire sequence as
        device_worker: drain, write, read 150 ms)
  POLL  every failed poll with the write duration, then a read-only listen
        that tells when (or whether) the missing reply turns up
  USB   device arrival / removal notifications for HID devices
  REOPEN  after a dead handle: when the keyboard answers again, and whether
        it is still unlocked (a reset MCU comes back locked)

Phases are "interval_ms:seconds"; interval 0 sends nothing. Stop LayerHUD
first - two pollers on the same keyboard confuse each other.
"""

import argparse
import ctypes
import ctypes.wintypes as w
import importlib.util
import os
import struct
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from layerhud.vial_device import (MSG_LEN, DeviceError, VialProtocol,  # noqa: E402
                                  enumerate_vial_paths)

# raw-input plumbing shared with keytrace.py
_spec = importlib.util.spec_from_file_location(
    "keytrace", os.path.join(ROOT, "tools", "keytrace.py"))
keytrace = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(keytrace)

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WM_DEVICECHANGE = 0x0219
WM_APP = 0x8000
HWND_MESSAGE = -3
DBT_NAMES = {0x8000: "ARRIVAL", 0x8001: "QUERYREMOVE", 0x8002: "QUERYREMOVEFAILED",
             0x8003: "REMOVEPENDING", 0x8004: "REMOVECOMPLETE", 0x8005: "TYPESPECIFIC",
             0x0007: "DEVNODES_CHANGED"}

NAMES = {0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x10: "Shift", 0x11: "Ctrl",
         0x12: "Alt", 0x1B: "Esc", 0x20: "Space", 0x21: "PgUp", 0x22: "PgDn",
         0x23: "End", 0x24: "Home", 0x25: "Left", 0x26: "Up", 0x27: "Right",
         0x28: "Down", 0x2C: "PrtSc", 0x2E: "Delete", 0x5B: "LWin", 0x5C: "RWin",
         0x90: "NumLock", 0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBE: ".", 0xBF: "/",
         0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "-"}

_PRINT_LOCK = threading.Lock()


def stamp(epoch=None):
    t = time.time() if epoch is None else epoch
    return time.strftime("%H:%M:%S", time.localtime(t)) + ".%03d" % int((t % 1) * 1000)


def emit(text, epoch=None):
    with _PRINT_LOCK:
        print(stamp(epoch), text, flush=True)


def key_name(vkey, scan):
    if 0x30 <= vkey <= 0x39 or 0x41 <= vkey <= 0x5A:
        return chr(vkey)
    return NAMES.get(vkey, "vk%02x" % vkey)


class DEV_BROADCAST_HDR(ctypes.Structure):
    _fields_ = [("dbch_size", w.DWORD), ("dbch_devicetype", w.DWORD),
                ("dbch_reserved", w.DWORD)]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", w.DWORD), ("Data2", w.WORD), ("Data3", w.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class DEV_BROADCAST_DEVICEINTERFACE_W(ctypes.Structure):
    _fields_ = [("dbcc_size", w.DWORD), ("dbcc_devicetype", w.DWORD),
                ("dbcc_reserved", w.DWORD), ("dbcc_classguid", GUID),
                ("dbcc_name", w.WCHAR * 1)]


class Poller(threading.Thread):
    """Matrix polls with per-transaction timings; phases of (interval_ms, s)."""

    def __init__(self, shared, plan, cooldown_ms):
        super().__init__(daemon=True)
        self.shared = shared
        self.plan = plan
        self.cooldown_ms = cooldown_ms
        self._halt = threading.Event()

    def stop(self):
        self._halt.set()

    # ------------------------------------------------------------ device
    def open(self):
        import hid
        for info in enumerate_vial_paths():
            if not str(info.get("serial_number", "")).startswith("vial:"):
                continue                    # the 2.4G dongle
            dev = hid.device()
            try:
                dev.open_path(info["path"])
                proto = VialProtocol(dev)
                proto.get_keyboard_id(retries=0)
                return proto
            except (DeviceError, OSError, KeyError):
                try:
                    dev.close()
                except Exception:  # noqa: BLE001 - diagnostic tool
                    pass
        return None

    @staticmethod
    def close(proto):
        try:
            proto.dev.close()
        except Exception:  # noqa: BLE001
            pass

    def reopen(self, limit_s=20.0):
        t0 = time.time()
        while not self._halt.is_set() and time.time() - t0 < limit_s:
            proto = self.open()
            if proto is not None:
                try:
                    unlocked = proto.get_unlock_status(retries=0)[0]
                except (DeviceError, OSError):
                    unlocked = "no reply"
                emit("REOPEN keyboard answers again %.1f s after the handle "
                     "died; unlocked=%r" % (time.time() - t0, unlocked))
                self.shared["last_ok"] = time.time()
                return proto
            time.sleep(0.5)
        emit("REOPEN gave up")
        return None

    def xact(self, proto, timeout_ms=150):
        """VialProtocol.send_recv's wire sequence, with timings.
        -> (kind, t_done, write_ms, rows_or_detail)."""
        proto.drain()
        c0 = time.perf_counter()
        try:
            n = proto.dev.write(b"\x00" + struct.pack("<BB", 2, 3) + b"\x00" * 30)
        except OSError as e:
            return "write-error", time.time(), (time.perf_counter() - c0) * 1000, repr(e)
        if n != MSG_LEN + 1:
            return "write-short", time.time(), (time.perf_counter() - c0) * 1000, n
        write_ms = (time.perf_counter() - c0) * 1000
        try:
            data = proto._read_reply(timeout_ms, lambda d: d[0] == 2 and d[1] == 3)
        except DeviceError as e:
            data = None
            self.shared["read_errors"] += 1
            emit("POLL  read error: %r" % (e,))
        t = time.time()
        if data is None:
            return "timeout", t, write_ms, None
        return "ok", t, write_ms, [int.from_bytes(data[2 + r * 2:4 + r * 2], "big")
                                   for r in range(4)]

    def listen(self, proto, until):
        """Read only, never write: when does the missing reply turn up?"""
        while time.time() < until and not self._halt.is_set():
            try:
                proto.dev.set_nonblocking(1)
                data = proto.dev.read(MSG_LEN)
            except OSError as e:
                emit("POLL  read-only listen failed: %r" % (e,))
                return None
            finally:
                try:
                    proto.dev.set_nonblocking(0)
                except OSError:
                    pass
            if data:
                return time.time(), bytes(data[:4])
            time.sleep(0.004)
        return None

    @staticmethod
    def diff(prev, rows):
        for r, (cur, old) in enumerate(zip(rows, prev)):
            changed, c = cur ^ old, 0
            while changed:
                if changed & 1:
                    emit("MAT   %s [%d,%d]" % ("PRESS  " if cur >> c & 1 else "RELEASE", r, c))
                changed >>= 1
                c += 1

    # -------------------------------------------------------------- run
    def run(self):
        shared = self.shared
        proto = self.open()
        if proto is None:
            emit("POLL  keyboard not found - poll phases are skipped")
        else:
            try:
                unlocked, in_progress, _ = proto.get_unlock_status(retries=0)
            except (DeviceError, OSError):
                unlocked = in_progress = None
            if unlocked is True:
                emit("POLL  opened the keyboard")
            elif unlocked is False and in_progress:
                emit("POLL  opened the keyboard; it is stuck in 'unlock in "
                     "progress' - power-cycle it")
            elif unlocked is False:
                # like LayerHUD, this probe never starts an unlock: an
                # unlock that is started and not finished leaves the
                # keyboard in a state Vial's GUI refuses
                emit("POLL  opened the keyboard; LOCKED - unlock it in Vial "
                     "first; the matrix reads as idle meanwhile")
            else:
                emit("POLL  opened the keyboard; no unlock status - matrix "
                     "answers are meaningless")
            shared["last_ok"] = time.time()
        for interval_ms, seconds in self.plan:
            label = "no polling" if not interval_ms else "poll every %d ms" % interval_ms
            emit("--- phase: %s for %.0f s" % (label, seconds))
            mark = {"interval": interval_ms, "start": time.time(), "ok": [],
                    "timeouts": [], "write_fail": [], "late": []}
            shared["phases"].append(mark)
            end = time.monotonic() + seconds
            next_send = cooldown_until = 0.0
            prev = None
            while time.monotonic() < end and not self._halt.is_set():
                if time.monotonic() < max(next_send, cooldown_until):
                    time.sleep(0.002)
                    continue
                if not interval_ms:
                    time.sleep(0.05)
                    continue
                if proto is None:
                    prev = None
                    proto = self.reopen()
                    if proto is None:
                        break
                sent = time.time()
                kind, t, write_ms, extra = self.xact(proto)
                if kind == "ok":
                    mark["ok"].append((sent, t))
                    shared["last_ok"] = t
                    if shared["stalls"] and "first_ok" not in shared["stalls"][-1]:
                        st = shared["stalls"][-1]
                        st["first_ok"] = t
                        emit("POLL  recovered: good reply %.0f ms after the failure "
                             "(write %.1f ms, round trip %.0f ms)" % (
                                 (t - st["timeout"]) * 1000, write_ms, (t - sent) * 1000))
                    if prev is not None:
                        self.diff(prev, extra)
                    prev = extra
                    next_send = time.monotonic() + interval_ms / 1000.0
                elif kind == "timeout":
                    last_ok = shared["last_ok"]
                    st = {"interval": interval_ms, "last_ok": last_ok, "timeout": t,
                          "phase": mark}
                    shared["stalls"].append(st)
                    mark["timeouts"].append(t)
                    emit("POLL  TIMEOUT: write %.1f ms ok, no reply within 150 ms; "
                         "last good poll %s (%.0f ms before the timeout)" % (
                             write_ms, stamp(last_ok), (t - last_ok) * 1000))
                    late = self.listen(proto, t + self.cooldown_ms / 1000.0)
                    if late:
                        st["late"] = late
                        mark["late"].append(late[0] - t)
                        emit("POLL  late reply %.0f ms after the request: %s" % (
                            (late[0] - t) * 1000, late[1].hex(" ")))
                    else:
                        emit("POLL  no reply ever came for that request")
                    cooldown_until = time.monotonic() + max(
                        0.0, t + self.cooldown_ms / 1000.0 - time.time())
                else:
                    emit("POLL  WRITE FAILED after %.0f ms: %r; hid error=%r" % (
                        write_ms, extra, proto.dev.error()))
                    shared["stalls"].append({"interval": interval_ms,
                                             "last_ok": shared["last_ok"],
                                             "timeout": t, "phase": mark,
                                             "write_fail": extra})
                    mark["write_fail"].append(t)
                    self.close(proto)
                    proto, prev = None, None
                    cooldown_until = time.monotonic() + 1.0
            mark["end"] = time.time()
        if proto is not None:
            self.close(proto)
        shared["done"] = True
        if shared.get("hwnd"):
            user32.PostMessageW(shared["hwnd"], WM_APP, 0, 0)


def summarise(shared, min_hold_ms):
    print("\n==== summary ====")
    holds = [h for h in shared["holds"] if h[0][2] == keytrace.OUR_VID]
    for mark in shared["phases"]:
        ok = mark["ok"]
        gap = max((b[0] - a[1] for a, b in zip(ok, ok[1:])), default=0.0) * 1000
        rtt = sorted((b - a) * 1000 for a, b in ok)
        in_phase = [h for h in holds if mark["start"] * 1000 <= h[1] <= mark["end"] * 1000]
        long = [h for h in in_phase if h[2] - h[1] >= min_hold_ms]
        print("poll=%-4d ms: good polls=%-5d timeouts=%-3d write failures=%d "
              "late replies=%s; longest gap between good polls=%.0f ms; "
              "round trip median=%.0f max=%.0f ms | Windows: key downs=%d "
              "auto-repeats=%d holds>=%dms=%d" % (
                  mark["interval"], len(ok), len(mark["timeouts"]),
                  len(mark["write_fail"]),
                  ["%.0f" % (d * 1000) for d in mark["late"]], gap,
                  rtt[len(rtt) // 2] if rtt else 0, rtt[-1] if rtt else 0,
                  len(in_phase), sum(h[3] for h in in_phase), min_hold_ms, len(long)))
    print("\nholds >= %d ms (a quick tap is 60-120 ms):" % min_hold_ms)
    for key, first, up, n_rep in holds:
        if up - first < min_hold_ms:
            continue
        st = next((s for s in shared["stalls"]
                   if s["last_ok"] * 1000 <= up and s["timeout"] * 1000 >= first - 150),
                  None)
        if st is None:
            note = "no stall overlapped"
        else:
            note = "stall overlapped: keyboard last answered %+.0f ms after key down, " \
                   "silent from %+.0f ms, %s" % (
                       st["last_ok"] * 1000 - first, st["timeout"] * 1000 - first,
                       ("answered again %+.0f ms" % (st["first_ok"] * 1000 - first))
                       if "first_ok" in st else "handle died")
        print("  %-10s held %5d ms, %2d auto-repeats (down %s)  %s" % (
            key_name(key[0], key[1]), up - first, n_rep, stamp(first / 1000), note))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", default="off:30,40:60,15:30,off:15")
    ap.add_argument("--csv", default="")
    ap.add_argument("--cooldown", type=int, default=1500)
    ap.add_argument("--min-hold", type=int, default=400)
    args = ap.parse_args()
    plan = [(int(p.split(":")[0]), float(p.split(":")[1]))
            for p in args.plan.split(",")]
    shared = {"phases": [], "stalls": [], "last_ok": None, "holds": [],
              "down": {}, "hwnd": None, "done": False, "read_errors": 0}

    tracer = keytrace.Tracer()

    def on_key(stamp_ms, kind, vkey, scan, tag):
        key = (vkey, scan, tag)
        down = shared["down"]
        if kind == "down":
            rec = down.get(key)
            if rec is not None:
                rec[2] += 1
                return "REPEAT %-10s #%d (Windows re-sent a key that is still down)" % (
                    key_name(vkey, scan), rec[2])
            down[key] = [stamp_ms, 0, 0]      # first down, last event, auto-repeats
            return "down   %-10s" % key_name(vkey, scan)
        rec = down.pop(key, None)
        if rec is None:
            return "up     %-10s (no down seen)" % key_name(vkey, scan)
        shared["holds"].append((key, rec[0], stamp_ms, rec[2]))
        return "up     %-10s held %4d ms, %d auto-repeats" % (
            key_name(vkey, scan), stamp_ms - rec[0], rec[2])

    def wndproc(hwnd, msg, wparam, lparam):
        try:
            if msg == keytrace.WM_INPUT:
                size = w.UINT(ctypes.sizeof(keytrace.RAWINPUT))
                data = keytrace.RAWINPUT()
                if user32.GetRawInputData(lparam, keytrace.RID_INPUT,
                                          ctypes.byref(data), ctypes.byref(size),
                                          ctypes.sizeof(keytrace.RAWINPUTHEADER)) != w.UINT(-1) \
                        and data.header.dwType == keytrace.RIM_TYPEKEYBOARD:
                    kb = data.keyboard
                    # RI_KEY_BREAK is 0x0001; 0x0002 is RI_KEY_E0 (extended)
                    kind = "up" if kb.Flags & 1 else "down"
                    scan = kb.MakeCode | (0x100 if kb.Flags & 2 else 0)
                    text = on_key(int(time.time() * 1000), kind, kb.VKey, scan,
                                  tracer.device_tag(data.header.hDevice))
                    emit("KEY   " + text)
            elif msg == WM_DEVICECHANGE and lparam:
                hdr = ctypes.cast(lparam, ctypes.POINTER(DEV_BROADCAST_HDR)).contents
                name = ""
                if hdr.dbch_devicetype == 5:
                    iff = ctypes.cast(lparam, ctypes.POINTER(
                        DEV_BROADCAST_DEVICEINTERFACE_W)).contents
                    name = ctypes.wstring_at(ctypes.addressof(iff) +
                                             DEV_BROADCAST_DEVICEINTERFACE_W.dbcc_name.offset)
                emit("USB   %s devicetype=%d %s" % (
                    DBT_NAMES.get(wparam, "%#06x" % wparam), hdr.dbch_devicetype,
                    name[-70:]))
        except Exception as e:  # noqa: BLE001 - never raise inside a hook
            print("wndproc error", repr(e), file=sys.stderr, flush=True)
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    poller = Poller(shared, plan, args.cooldown)
    poller.start()

    user32.DefWindowProcW.restype = ctypes.c_longlong
    user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user32.GetRawInputData.restype = w.UINT
    user32.GetRawInputData.argtypes = [w.HANDLE, w.UINT, ctypes.c_void_p,
                                       ctypes.POINTER(w.UINT), w.UINT]
    user32.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
    user32.TranslateMessage.argtypes = [ctypes.POINTER(w.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
    user32.CreateWindowExW.restype = w.HWND
    user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE,
                                       w.LPVOID]
    user32.RegisterClassW.argtypes = [ctypes.POINTER(keytrace.WNDCLASSW)]
    user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(keytrace.RAWINPUTDEVICE),
                                               w.UINT, w.UINT]
    user32.RegisterDeviceNotificationW.argtypes = [w.HWND, ctypes.c_void_p, w.DWORD]
    user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    kernel32.GetModuleHandleW.restype = w.HMODULE

    proc = keytrace.WNDPROC(wndproc)
    hinst = kernel32.GetModuleHandleW(None)
    wc = keytrace.WNDCLASSW()
    wc.lpfnWndProc = proc
    wc.lpszClassName = "LayerHUDStallProbe"
    wc.hInstance = hinst
    if not user32.RegisterClassW(ctypes.byref(wc)):
        print("RegisterClass failed", file=sys.stderr)
        return 1
    hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "stall_probe", 0, 0, 0, 0, 0,
                                  HWND_MESSAGE, None, hinst, None)
    shared["hwnd"] = hwnd
    rid = keytrace.RAWINPUTDEVICE(1, 6, keytrace.RIDEV_INPUTSINK, hwnd)
    if not user32.RegisterRawInputDevices(ctypes.byref(rid), 1,
                                          ctypes.sizeof(keytrace.RAWINPUTDEVICE)):
        print("RegisterRawInputDevices failed", file=sys.stderr)
        return 1
    filt = DEV_BROADCAST_DEVICEINTERFACE_W()
    filt.dbcc_size = ctypes.sizeof(DEV_BROADCAST_DEVICEINTERFACE_W)
    filt.dbcc_devicetype = 5
    filt.dbcc_classguid = GUID.from_buffer_copy(bytes([
        0xB2, 0x55, 0x1E, 0x4D, 0x6F, 0xF1, 0xCF, 0x11,
        0x88, 0xCB, 0x00, 0x11, 0x11, 0x00, 0x00, 0x30]))   # GUID_DEVINTERFACE_HID
    user32.RegisterDeviceNotificationW(hwnd, ctypes.byref(filt), 0)

    emit("started - type normally in a text box where repeated characters do "
         "no harm (e.g. Notepad); %d s total" % sum(s for _, s in plan))
    msg = w.MSG()
    while not shared["done"]:
        got = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
        if got <= 0:
            break
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    poller.stop()
    poller.join(timeout=5)
    end = time.time() * 1000
    for key in list(shared["down"]):
        rec = shared["down"].pop(key)
        shared["holds"].append((key, rec[0], end, rec[2]))
    summarise(shared, args.min_hold)
    if args.csv:
        with open(args.csv, "w", encoding="utf-8") as f:
            f.write("key,down_ms,up_ms,hold_ms,auto_repeats,device\n")
            for key, first, up, n_rep in shared["holds"]:
                f.write("%s,%d,%d,%d,%d,%s\n" % (key_name(key[0], key[1]), first,
                                                 up, up - first, n_rep, key[2]))
        print("csv:", args.csv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
