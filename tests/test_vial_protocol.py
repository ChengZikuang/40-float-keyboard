import json
import lzma
import struct
import unittest

from layerhud.vial_device import DeviceError, VialProtocol

UID = 0x2211F6E5D4C3B2A1


class FakeHid:
    """Minimal hidapi stand-in for a Vial keyboard.

    write(packet) stores the request, read() answers it. `late` replies can
    be queued to simulate a keyboard that answers after the host gave up.
    """

    def __init__(self, definition_blob=b"", keymap=None, layers=6):
        self.definition_blob = definition_blob
        self.layers = layers
        self.keymap = keymap or {}          # (layer,row,col) -> keycode
        self.matrix = [0] * 4
        self.unlocked = False
        self.in_progress = False
        self.counter = 0
        self.settings = {7: 180, 20: 5}
        self.silent = False                 # never answer
        self.stale = []                     # replies injected before each answer
        self.writes = []                    # every request written
        self._queue = []                    # replies waiting to be read
        self.closed = False
        self.nonblocking = 0
        self.read_timeouts = []             # timeout of every timed read

    # ---- hidapi
    def set_nonblocking(self, flag):
        self.nonblocking = flag

    def write(self, data):
        self.writes.append(bytes(data[1:]))       # strip report id
        if self.silent:
            return len(data)
        self._queue.append(self._answer(bytes(data[1:])))
        for stale in self.stale:                  # a late reply lands first
            self._queue.insert(len(self._queue) - 1, bytes(stale))
        return len(data)

    def read(self, length=32, timeout_ms=None):
        """Like the real binding: only non-blocking reads return at once, a
        read with no timeout or timeout 0 can wait forever."""
        if self.nonblocking:
            return self._pop(length)
        if timeout_ms is None or timeout_ms <= 0:
            raise AssertionError(
                "read(timeout_ms={!r}) blocks forever".format(timeout_ms))
        self.read_timeouts.append(timeout_ms)
        return self._pop(length)

    def _pop(self, length):
        if not self._queue:
            return b""
        return bytes(self._queue.pop(0))[:length]

    def close(self):
        self.closed = True

    def _answer(self, msg):
        msg = bytearray(msg)
        cmd, sub = msg[0], msg[1]
        if cmd == 0x02 and sub == 0x03:                      # matrix state
            if self.unlocked:
                for r in range(4):
                    msg[2 + r * 2] = self.matrix[r] >> 8
                    msg[3 + r * 2] = self.matrix[r] & 0xFF
            return msg                                     # else: request echo
        if cmd == 0x02 and sub == 0x02:                     # layout options
            struct.pack_into(">I", msg, 2, 0)
            return msg
        if cmd == 0x11:                                     # layer count
            msg[1] = self.layers
            return msg
        if cmd == 0x12:                                     # keymap buffer
            offset = (msg[1] << 8) | msg[2]
            size = msg[3]
            for i in range(size // 2):
                li, rest = divmod(offset // 2 + i, 48)
                ri, ci = divmod(rest, 12)
                kc = self.keymap.get((li, ri, ci), 0)
                # QMK keeps keycodes big-endian in the EEPROM image
                msg[4 + i * 2] = kc >> 8
                msg[5 + i * 2] = kc & 0xFF
            return msg
        if cmd != 0xFE:
            return msg
        if sub == 0x00:                                     # keyboard id
            return struct.pack("<IQ", 6, UID) + bytes(20)
        if sub == 0x01:                                     # definition size
            return struct.pack("<I", len(self.definition_blob)) + bytes(28)
        if sub == 0x02:                                     # definition page
            block = struct.unpack("<I", msg[2:6])[0]
            page = self.definition_blob[block * 32:(block + 1) * 32]
            return page + bytes(32 - len(page))
        if sub == 0x05:                                     # unlock status
            data = bytearray(b"\xff" * 32)
            data[0], data[1] = int(self.unlocked), int(self.in_progress)
            data[2], data[3], data[4], data[5] = 0, 0, 0, 1
            return data
        if sub == 0x06:                                     # unlock start
            self.in_progress = True
            self.counter = 50
            return msg
        if sub == 0x07:                                     # unlock poll
            out = bytearray(32)
            out[0], out[1], out[2] = int(self.unlocked), int(self.in_progress), self.counter
            return out
        if sub == 0x0A:                                     # qmk setting
            qsid = msg[2] | msg[3] << 8
            value = self.settings.get(qsid)
            if value is None:
                out = bytearray(32)
                out[0] = 1
                return out
            return bytes([0]) + value.to_bytes(4, "little") + bytes(27)
        return msg


def fast(fn, *args, timeout_ms=20, **kw):
    """Run a protocol call with a short timeout so failures are quick."""
    return fn(*args, timeout_ms=timeout_ms, **kw)


class TestProtocol(unittest.TestCase):
    def test_keyboard_id(self):
        proto = VialProtocol(FakeHid())
        self.assertEqual(fast(proto.get_keyboard_id), (6, UID))

    def test_matrix_state(self):
        hid = FakeHid()
        hid.unlocked = True
        hid.matrix = [0x001, 0x000, 0x200, 0x000]
        self.assertEqual(fast(VialProtocol(hid).get_matrix_state, 4, 12),
                         [1, 0, 0x200, 0])

    def test_locked_keyboard_reads_as_idle(self):
        """While locked the firmware returns the request unchanged."""
        hid = FakeHid()
        hid.matrix = [0x001, 0x000, 0x200, 0x000]
        self.assertEqual(fast(VialProtocol(hid).get_matrix_state, 4, 12),
                         [0, 0, 0, 0])
        self.assertFalse(fast(VialProtocol(hid).get_unlock_status)[0])

    def test_stale_reply_is_skipped_not_accepted(self):
        hid = FakeHid()
        hid.unlocked = True
        hid.matrix = [0x010, 0, 0, 0]
        # every answer is preceded by a leftover reply (older, all ones)
        hid.stale = [bytes([1, 0, 17]) + bytes(29)]
        proto = VialProtocol(hid)
        self.assertEqual(fast(proto.get_matrix_state, 4, 12), [0x010, 0, 0, 0])
        self.assertEqual(proto.stale, 1)              # recognised and skipped
        self.assertEqual(len(hid.writes), 1)          # request sent once

    def test_duplicate_matrix_reply_is_harmless(self):
        hid = FakeHid()
        hid.unlocked = True
        hid.stale = [bytes([0x02, 0x03]) + bytes(30)]     # older, all zero
        hid.matrix = [0x010, 0, 0, 0]
        self.assertEqual(fast(VialProtocol(hid).get_matrix_state, 4, 12),
                         [0, 0, 0, 0])                # the first valid reply

    def test_leftover_reply_is_drained_before_next_request(self):
        hid = FakeHid()
        hid.unlocked = True
        hid.matrix = [0x010, 0, 0, 0]
        proto = VialProtocol(hid)
        fast(proto.get_unlock_status)
        fast(proto.get_matrix_state, 4, 12)
        fast(proto.get_matrix_state, 4, 12)
        self.assertEqual(len(hid._queue), 0)       # nothing accumulates
        self.assertEqual(hid.nonblocking, 0)       # blocking mode restored

    def test_no_read_can_block_forever(self):
        """Regression: read(timeout_ms=0) waits forever with the installed
        hidapi binding, which froze the worker thread on a keyboard that
        stopped answering."""
        hid = FakeHid()
        hid.silent = True                         # keyboard went silent
        proto = VialProtocol(hid)
        for _ in range(3):
            with self.assertRaises(DeviceError):
                fast(proto.get_matrix_state, 4, 12)
        self.assertTrue(all(t > 0 for t in hid.read_timeouts))
        self.assertTrue(proto.drain() == 0)

    def test_no_reply_raises_without_resending(self):
        hid = FakeHid()
        hid.silent = True
        proto = VialProtocol(hid)
        with self.assertRaises(DeviceError):
            fast(proto.get_matrix_state, 4, 12)
        self.assertEqual(len(hid.writes), 1)
        self.assertEqual(proto.timeouts, 1)

    def test_matrix_short_reply_rejected(self):
        with self.assertRaises(DeviceError):
            fast(VialProtocol(FakeHid()).get_matrix_state, 16, 24)

    def test_unlock_commands_exist_only_for_the_users_request(self):
        """LayerHUD can run Vial's countdown, but only when the user asks
        for it: an unlock that is started and never finished leaves the
        keyboard answering every other command with an empty echo, which is
        what made Vial's GUI refuse the device. It never locks a keyboard."""
        hid = FakeHid()
        proto = VialProtocol(hid)
        self.assertEqual(fast(proto.get_unlock_status),
                         (False, False, [(0, 0), (0, 1)]))
        self.assertFalse(hasattr(VialProtocol, "lock"))
        fast(proto.unlock_start)                     # arms the countdown
        self.assertEqual(fast(proto.unlock_state), (False, True, 50))
        hid.counter = 17
        self.assertEqual(fast(proto.unlock_state), (False, True, 17))
        hid.unlocked, hid.in_progress = True, False
        self.assertEqual(fast(proto.get_unlock_status),
                         (True, False, [(0, 0), (0, 1)]))
        # the program only ever sends the status query unprompted
        self.assertEqual([bytes(w[:2]) for w in hid.writes].count(b"\xfe\x06"), 1)

    def test_qmk_settings(self):
        proto = VialProtocol(FakeHid())
        self.assertEqual(fast(proto.get_qmk_setting, 7), 180)
        self.assertEqual(fast(proto.get_qmk_setting, 20, width=1), 5)
        self.assertIsNone(fast(proto.get_qmk_setting, 99))

    def test_read_keymap(self):
        keymap = {(0, 3, 3): 0x422C, (4, 1, 10): 0x7821, (5, 3, 10): 0x5265}
        grid = fast(VialProtocol(FakeHid(keymap=keymap)).read_keymap, 6, 4, 12)
        self.assertEqual(grid[0][3][3], 0x422C)
        self.assertEqual(grid[4][1][10], 0x7821)
        self.assertEqual(grid[5][3][10], 0x5265)
        self.assertEqual(grid[0][0][0], 0)

    def test_read_keymap_real_reply_bytes(self):
        """Regression: the first chunk as the user's keyboard really answers
        it - keycodes big-endian. Reading them little-endian turned every key
        into garbage and produced a bogus "205 differences" warning."""
        chunk = bytes.fromhex(
            "12 00 00 1c 00 29 00 14 00 1a 00 08 00 15 00 17 00 1c 00 18 "
            "00 0c 00 12 00 13 00 2a 00 2b 00 04")

        class RealHid(FakeHid):
            def _answer(self, msg):
                if msg[0] == 0x12 and msg[1] == 0 and msg[2] == 0:
                    return chunk
                return super()._answer(msg)

        proto = VialProtocol(RealHid())
        row0, row1 = fast(proto.read_keymap, 1, 2, 12)[0]
        self.assertEqual(row0[0], 0x29)                     # KC_ESCAPE
        self.assertEqual(row0[1], 0x14)                     # KC_Q
        self.assertEqual(row0[11], 0x2A)                    # KC_BSPACE
        self.assertEqual(row1[0], 0x2B)                     # KC_TAB

    def test_read_keymap_little_endian_firmware(self):
        class LeHid(FakeHid):
            def _answer(self, msg):
                out = bytearray(super()._answer(msg))
                if msg[0] == 0x12:
                    for i in range(msg[3] // 2):            # swap each pair
                        out[4 + i * 2], out[5 + i * 2] = \
                            out[5 + i * 2], out[4 + i * 2]
                return bytes(out)
        keymap = {(0, 0, 0): 0x29, (0, 0, 1): 0x422C}
        row0 = fast(VialProtocol(LeHid(keymap=keymap)).read_keymap, 1, 1, 12)[0][0]
        self.assertEqual(row0[0], 0x29)
        self.assertEqual(row0[1], 0x422C)

    def test_read_keymap_ignores_reply_for_another_offset(self):
        """A reply echoing another offset than requested is skipped."""
        keymap = {(0, 3, 3): 0x422C}
        hid = FakeHid(keymap=keymap)
        hid.stale = [bytes([0x12, 0x7F, 0x7F, 28]) + bytes(28)]   # far offset
        proto = VialProtocol(hid)
        grid = fast(proto.read_keymap, 6, 4, 12)
        self.assertEqual(proto.stale, 21)         # one per 28-byte chunk
        self.assertEqual(grid[0][3][3], 0x422C)

    def test_read_keymap_all_replies_shifted_raises(self):
        class ShiftedHid(FakeHid):
            def _answer(self, msg):
                out = bytearray(super()._answer(msg))
                if msg[0] == 0x12:
                    out[2] = (out[2] + 1) & 0xFF   # wrong offset
                return bytes(out)
        with self.assertRaises(DeviceError):
            fast(VialProtocol(ShiftedHid()).read_keymap, 1, 4, 12)


class TestDefinition(unittest.TestCase):
    def test_download(self):
        blob = lzma.compress(json.dumps({"name": "test40"}).encode())
        self.assertGreater(len(blob), 32)          # multi-page path
        definition = VialProtocol(FakeHid(definition_blob=blob)).get_definition()
        self.assertEqual(definition, {"name": "test40"})

    def test_bad_payload_retries_then_raises(self):
        class GarbageHid(FakeHid):
            def _answer(self, msg):
                if msg[0] == 0xFE and msg[1] == 0x01:
                    return struct.pack("<I", 100) + bytes(28)
                return b"\xff" * 32
        proto = VialProtocol(GarbageHid())
        with self.assertRaises(DeviceError):
            proto.get_definition(attempts=2, timeout_ms=20)
        sizes = [w for w in proto.dev.writes if w[:2] == b"\xfe\x01"]
        self.assertEqual(len(sizes), 2)           # whole download restarted

    def test_implausible_size(self):
        class LyingHid(FakeHid):
            def _answer(self, msg):
                if msg[0] == 0xFE and msg[1] == 0x01:
                    return struct.pack("<I", 10 * 1024 * 1024) + bytes(28)
                return bytes(32)
        with self.assertRaises(DeviceError):
            VialProtocol(LyingHid()).get_definition(attempts=1, timeout_ms=20)


if __name__ == "__main__":
    unittest.main()
