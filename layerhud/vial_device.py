"""Vial/VIA raw-HID protocol (no Qt deps so it can be unit-tested offline).

Packet layout (32 bytes, report id 0x00 prepended by hidapi write):
  request: [cmd] [payload...]          (vial commands: [0xFE] [vial_cmd] ...)
  reply:   the request buffer modified in place by the firmware.

Because the reply is the request echoed back, a reply that is still sitting
in the input queue from an earlier (timed out) request looks exactly like a
valid one. The firmware only answers requests, never sends anything by
itself, so every transaction starts by draining leftover replies, and replies
are validated where the firmware leaves an identifiable echo. A request is
never re-sent blindly: that would only create another late reply.
"""

import json
import lzma
import struct
import time as _time

MSG_LEN = 32
BUFFER_FETCH_CHUNK = 28

# VIA commands (quantum/via.h)
CMD_VIA_GET_PROTOCOL_VERSION = 0x01
CMD_VIA_GET_KEYBOARD_VALUE = 0x02
CMD_VIA_SET_KEYBOARD_VALUE = 0x03
CMD_VIA_GET_LAYER_COUNT = 0x11
CMD_VIA_KEYMAP_GET_BUFFER = 0x12
CMD_VIA_VIAL_PREFIX = 0xFE
VIA_LAYOUT_OPTIONS = 0x02
VIA_SWITCH_MATRIX_STATE = 0x03

# Vial commands (quantum/vial.h)
CMD_VIAL_GET_KEYBOARD_ID = 0x00
CMD_VIAL_GET_SIZE = 0x01
CMD_VIAL_GET_DEFINITION = 0x02
CMD_VIAL_GET_UNLOCK_STATUS = 0x05
CMD_VIAL_UNLOCK_START = 0x06
CMD_VIAL_UNLOCK_POLL = 0x07
CMD_VIAL_QMK_SETTINGS_GET = 0x0A

VIAL_USAGE_PAGE = 0xFF60
VIAL_USAGE = 0x61

UNLOCK_MAX_KEYS = 15
NO_KEY_PAIR = (255, 255)
UNLOCK_COUNTER_MAX = 50


class DeviceError(RuntimeError):
    pass


def enumerate_vial_paths(hid_module=None):
    """All HID paths exposing the Vial raw interface (usage 0xFF60/0x61)."""
    hid = hid_module
    if hid is None:
        import hid as hid
    found = []
    try:
        infos = hid.enumerate()
    except Exception:
        return found
    for info in infos:
        if info.get("usage_page") == VIAL_USAGE_PAGE and \
                info.get("usage") == VIAL_USAGE and info.get("path"):
            found.append(info)
    return found


def _flag_pair(data):
    """Reply shape of unlock status / poll: two 0/1 flags, then data."""
    return data[0] in (0, 1) and data[1] in (0, 1)


class VialProtocol:
    """Request/reply framing over an open hidapi device."""

    DEFAULT_TIMEOUT_MS = 150

    def __init__(self, hid_device):
        self.dev = hid_device
        self.timeouts = 0     # transactions that got no (valid) reply
        self.stale = 0        # replies discarded because they did not match
        self.drained = 0      # leftover replies dropped before a request

    # ------------------------------------------------------------ transport
    def drain(self, limit=16):
        """Drop replies left over from earlier transactions (read-only).

        Uses the binding's non-blocking mode: with this hidapi build
        read(timeout_ms=0) waits forever, and a timed read with nothing to
        read costs ~15 ms. Non-blocking returns at once either way.
        """
        dropped = 0
        try:
            self.dev.set_nonblocking(1)
            while dropped < limit:
                data = self.dev.read(MSG_LEN)
                if not data:
                    break
                dropped += 1
        except OSError:
            pass
        finally:
            try:
                self.dev.set_nonblocking(0)
            except OSError:
                pass
        self.drained += dropped
        return dropped

    def send_recv(self, msg, timeout_ms=DEFAULT_TIMEOUT_MS, retries=0,
                  expect=None):
        """Send one command and return its 32-byte reply.

        expect(data) -> bool validates the reply; a reply that fails is
        treated as stale and reading continues until the timeout. `retries`
        is only safe for idempotent single-request commands.
        """
        if len(msg) > MSG_LEN:
            raise DeviceError("message too long")
        packet = msg + b"\x00" * (MSG_LEN - len(msg))
        last_error = None
        for attempt in range(max(1, retries + 1)):
            if attempt:
                _time.sleep(0.05)
            self.drain()
            try:
                if self.dev.write(b"\x00" + packet) != MSG_LEN + 1:
                    raise DeviceError("hid write failed")
            except DeviceError:
                raise
            except OSError as e:
                raise DeviceError(f"hid write failed: {e}") from e
            data = self._read_reply(timeout_ms, expect)
            if data is not None:
                return data
            last_error = "hid read timeout"
        raise DeviceError(last_error or "communication failed")

    def _read_reply(self, timeout_ms, expect):
        deadline = _time.monotonic() + timeout_ms / 1000.0
        while True:
            remaining = deadline - _time.monotonic()
            if remaining <= 0:
                break
            try:
                data = bytes(self.dev.read(
                    MSG_LEN, timeout_ms=max(1, int(remaining * 1000))))
            except OSError as e:
                raise DeviceError(f"hid read failed: {e}") from e
            if not data:
                break
            if len(data) < MSG_LEN:
                data = data.ljust(MSG_LEN, b"\x00")
            if expect is None or expect(data):
                return data
            self.stale += 1
        self.timeouts += 1
        return None

    # ---- vial helpers -------------------------------------------------
    def get_keyboard_id(self, **kw):
        data = self.send_recv(
            struct.pack("<BB", CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_KEYBOARD_ID),
            expect=lambda d: d[0] <= 0x20, **kw)
        vial_protocol, uid = struct.unpack("<IQ", data[0:12])
        return vial_protocol, uid

    def get_unlock_status(self, **kw):
        data = self.send_recv(
            struct.pack("<BB", CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_UNLOCK_STATUS),
            expect=_flag_pair, **kw)
        unlocked, in_progress = data[0], data[1]
        keys = []
        for x in range(UNLOCK_MAX_KEYS):
            pair = (data[2 + x * 2], data[3 + x * 2])
            if pair == NO_KEY_PAIR:
                break
            keys.append(pair)
        return bool(unlocked), bool(in_progress), keys

    def unlock_start(self, **kw):
        """Arm the unlock countdown. Only on the user's request.

        Sticky firmware state: until the unlock is completed the keyboard
        answers every other command with an empty echo, which Vial's GUI
        reads as protocol version 0 - it then refuses the device. So this
        is never sent by itself, and never to a keyboard that is already
        unlocked.
        """
        echo = struct.pack("<BB", CMD_VIA_VIAL_PREFIX, CMD_VIAL_UNLOCK_START)
        return self.send_recv(echo, expect=lambda d: d[:2] == echo, **kw)

    def unlock_state(self, **kw):
        data = self.send_recv(
            struct.pack("<BB", CMD_VIA_VIAL_PREFIX, CMD_VIAL_UNLOCK_POLL),
            expect=lambda d: _flag_pair(d) and d[2] <= UNLOCK_COUNTER_MAX, **kw)
        return bool(data[0]), bool(data[1]), data[2]

    def get_qmk_setting(self, qsid, width=2, **kw):
        """Value of a Vial "qmk setting" (7 = tapping term, 20 = tapping
        toggle ...) or None when the firmware does not expose it."""
        try:
            data = self.send_recv(
                struct.pack("<BBH", CMD_VIA_VIAL_PREFIX,
                            CMD_VIAL_QMK_SETTINGS_GET, qsid), **kw)
        except DeviceError:
            return None
        if data[0] != 0:
            return None
        return int.from_bytes(data[1:1 + width], "little")

    # ---- via helpers --------------------------------------------------
    def get_layout_options(self, **kw):
        data = self.send_recv(
            struct.pack("<BB", CMD_VIA_GET_KEYBOARD_VALUE, VIA_LAYOUT_OPTIONS),
            expect=lambda d: d[0] == CMD_VIA_GET_KEYBOARD_VALUE
            and d[1] == VIA_LAYOUT_OPTIONS, **kw)
        return struct.unpack(">I", data[2:6])[0]

    def get_layer_count(self, **kw):
        data = self.send_recv(struct.pack("<B", CMD_VIA_GET_LAYER_COUNT),
                              expect=lambda d: d[0] == CMD_VIA_GET_LAYER_COUNT,
                              **kw)
        return data[1]

    def get_matrix_state(self, rows, cols, **kw):
        """Per-row column bitmasks of currently held physical keys.

        While the keyboard is locked the firmware returns the request
        unchanged, which reads as an idle (all-zero) matrix.
        """
        bpr = (cols + 7) // 8
        data = self.send_recv(
            struct.pack("<BB", CMD_VIA_GET_KEYBOARD_VALUE,
                        VIA_SWITCH_MATRIX_STATE),
            expect=lambda d: d[0] == CMD_VIA_GET_KEYBOARD_VALUE
            and d[1] == VIA_SWITCH_MATRIX_STATE, **kw)
        need = 2 + rows * bpr
        if need > MSG_LEN:
            raise DeviceError(f"matrix too large for one packet: {need}")
        return [int.from_bytes(data[2 + r * bpr: 2 + (r + 1) * bpr], "big")
                for r in range(rows)]

    def read_keymap(self, layers, rows, cols, **kw):
        """The keymap stored in the keyboard: [layer][row][col] keycodes.

        Uses the VIA buffered read (28 bytes per transaction); every reply
        echoes the offset it answers for, so a shifted reply is detected.
        QMK keeps keycodes big-endian in EEPROM ("00 29" = KC_ESCAPE); the
        byte order is verified on the data itself.
        """
        total = layers * rows * cols * 2

        def fetch(offset, size):
            req = struct.pack(">BBBB", CMD_VIA_KEYMAP_GET_BUFFER,
                              offset >> 8, offset & 0xFF, size)
            data = self.send_recv(
                req, expect=lambda d: d[:4] == req, retries=1, **kw)
            return data[4:4 + size]

        buf = bytearray()
        offset = 0
        while offset < total:
            size = min(BUFFER_FETCH_CHUNK, total - offset)
            buf += fetch(offset, size)
            offset += size
        big_endian = [buf[i] << 8 | buf[i + 1]
                      for i in range(0, total - 1, 2)]
        little_endian = [buf[i + 1] << 8 | buf[i]
                         for i in range(0, total - 1, 2)]
        # nearly every key of a real keymap is a basic keycode (< 0x100)
        if sum(v < 0x0100 for v in little_endian) > \
                sum(v < 0x0100 for v in big_endian):
            values = little_endian
        else:
            values = big_endian
        grid, at = [], 0
        for _ in range(layers):
            layer = []
            for _ in range(rows):
                layer.append(values[at:at + cols])
                at += cols
            grid.append(layer)
        return grid

    def get_definition(self, max_size=256 * 1024, deadline_s=12.0, attempts=2,
                       timeout_ms=DEFAULT_TIMEOUT_MS):
        """Download and decompress the LZMA'd keyboard definition JSON.

        A page that goes missing corrupts the whole stream, so a failed
        download is restarted from the beginning rather than patched.
        """
        last = None
        for _ in range(max(1, attempts)):
            try:
                return self._download_definition(max_size, deadline_s,
                                                 timeout_ms)
            except (DeviceError, lzma.LZMAError, ValueError, EOFError) as e:
                last = e
                self.drain()
        raise DeviceError(f"definition download failed: {last}") from last

    def _download_definition(self, max_size, deadline_s, timeout_ms):
        t0 = _time.monotonic()
        data = self.send_recv(
            struct.pack("<BB", CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_SIZE),
            timeout_ms=timeout_ms,
            expect=lambda d: 0 < struct.unpack("<I", d[0:4])[0] <= max_size)
        remaining = struct.unpack("<I", data[0:4])[0]
        payload = bytearray()
        block = 0
        while remaining > 0:
            if _time.monotonic() - t0 > deadline_s:
                raise DeviceError("definition download timed out")
            chunk = self.send_recv(
                struct.pack("<BBI", CMD_VIA_VIAL_PREFIX,
                            CMD_VIAL_GET_DEFINITION, block),
                timeout_ms=timeout_ms)
            take = min(MSG_LEN, remaining)
            payload += chunk[:take]
            remaining -= MSG_LEN
            block += 1
        return json.loads(lzma.decompress(bytes(payload)))
