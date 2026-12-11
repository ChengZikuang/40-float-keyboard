"""Scan-code -> keycode table tests (the passive highlight path).

The raw-input listener must key its translation on the PS/2 set-1 make
code: the make code identifies the physical key, while the virtual key
follows the character the layout derives from it (non-US layouts rename
characters across the board). Feeding the diy sample's layer 2 - the
digits/symbol layer - through real make codes must highlight the key cap
the user actually pressed: pressing `1` highlights `1`, never `2`.
"""

import os
import sys
import unittest

from layerhud.key_listener import (MOD_MAKE_KC, SC_DUAL, SC_TO_KC,
                                   SC_TO_KC_EXT, keycode_for)
from layerhud.app import load_keymap

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIY = os.path.join(ROOT, "sample", "diy_layout.json")


class TestKeycodeFor(unittest.TestCase):
    def test_main_block_matches_the_hid_usage_table(self):
        """(QMK keycode, PS/2 set-1 make code) of digits, letters and
        punctuation - the fixed USB HID usage <-> scancode pairing."""
        pairs = [
            (0x1E, 0x02), (0x1F, 0x03), (0x20, 0x04), (0x21, 0x05),
            (0x22, 0x06), (0x23, 0x07), (0x24, 0x08), (0x25, 0x09),
            (0x26, 0x0A), (0x27, 0x0B),                  # 1..0
            (0x2D, 0x0C), (0x2E, 0x0D), (0x2A, 0x0E),    # - = Bksp
            (0x2B, 0x0F),                                # Tab
            (0x14, 0x10), (0x1A, 0x11), (0x08, 0x12), (0x15, 0x13),
            (0x17, 0x14), (0x1C, 0x15), (0x18, 0x16), (0x0C, 0x17),
            (0x12, 0x18), (0x13, 0x19),                  # Q..P
            (0x2F, 0x1A), (0x30, 0x1B), (0x28, 0x1C),    # [ ] Enter
            (0x04, 0x1E), (0x16, 0x1F), (0x07, 0x20), (0x09, 0x21),
            (0x0A, 0x22), (0x0B, 0x23), (0x0D, 0x24), (0x0E, 0x25),
            (0x0F, 0x26),                                # A..L
            (0x33, 0x27), (0x34, 0x28), (0x35, 0x29),    # ; ' `
            (0x31, 0x2B),                                # backslash
            (0x1D, 0x2C), (0x1B, 0x2D), (0x06, 0x2E), (0x19, 0x2F),
            (0x05, 0x30), (0x11, 0x31), (0x10, 0x32), (0x36, 0x33),
            (0x37, 0x34), (0x38, 0x35),                  # Z.. /
            (0x55, 0x37), (0x2C, 0x39),                  # KP* Space
            (0x56, 0x4A), (0x57, 0x4E),                  # KP- KP+
            (0x3A, 0x3B), (0x3B, 0x3C), (0x3C, 0x3D), (0x3D, 0x3E),
            (0x3E, 0x3F), (0x3F, 0x40), (0x40, 0x41), (0x41, 0x42),
            (0x42, 0x43), (0x43, 0x44),                  # F1-F10
            (0x44, 0x57), (0x45, 0x58),                  # F11 F12
            (0x53, 0x45), (0x47, 0x46),                  # NumLock ScrLk
        ]
        for kc, sc in pairs:
            with self.subTest(kc=hex(kc), sc=hex(sc)):
                self.assertEqual(keycode_for(sc, 0, 0), kc)

    def test_digit_row_is_not_shifted(self):
        """Pressing `1`..`0` must yield KC_1..KC_0 (was once off by one,
        which made `1` highlight the `2` cap)."""
        for i, kc in enumerate((0x1E, 0x1F, 0x20, 0x21, 0x22,
                                0x23, 0x24, 0x25, 0x26, 0x27)):
            with self.subTest(digit=i + 1 if i < 9 else 0):
                self.assertEqual(keycode_for(0x02 + i, 0, 0x30 + i), kc)

    def test_vkey_does_not_change_non_dual_keys(self):
        """Shifted characters and layout quirks change the VK, never the
        make code - and the make code decides."""
        self.assertEqual(keycode_for(0x0A, 0, 0x39), 0x26)   # 9 (or `(`)
        self.assertEqual(keycode_for(0x0A, 0, 0x26), 0x26)
        self.assertEqual(keycode_for(0x0B, 0, 0x30), 0x27)   # 0 (or `)`)

    def test_dual_keys_follow_numlock_via_vkey(self):
        self.assertEqual(keycode_for(0x47, 0, 0x67), 0x5F)   # KP 7
        self.assertEqual(keycode_for(0x47, 0, 0x24), 0x4A)   # Home
        self.assertEqual(keycode_for(0x4C, 0, 0x65), 0x5D)   # KP 5
        self.assertEqual(keycode_for(0x53, 0, 0x6E), 0x63)   # KP .
        self.assertEqual(keycode_for(0x53, 0, 0x2E), 0x4C)   # Delete
        # KP2/KP3 sat one slot low for a while (KP_ENTER's code in the
        # sequence): pressing 3 highlighted the `2` cap, 2 the Enter cap
        self.assertEqual(keycode_for(0x50, 0, 0x62), 0x5A)   # KP 2
        self.assertEqual(keycode_for(0x51, 0, 0x63), 0x5B)   # KP 3
        self.assertEqual(keycode_for(0x50, 0, 0x28), 0x51)   # Down
        self.assertEqual(keycode_for(0x51, 0, 0x22), 0x4E)   # PgDn

    def test_extended_keys(self):
        self.assertEqual(keycode_for(0x1C, 0x02, 0x0D), 0x58)   # KP Enter
        self.assertEqual(keycode_for(0x35, 0x02, 0x6F), 0x54)   # KP /
        self.assertEqual(keycode_for(0x52, 0x02, 0x2D), 0x49)   # Insert
        self.assertEqual(keycode_for(0x53, 0x02, 0x2E), 0x4C)   # Delete
        self.assertEqual(keycode_for(0x5D, 0x02, 0x5D), 0x65)   # Menu

    def test_pause(self):
        self.assertEqual(keycode_for(0x1D, 0x04, 0x13), 0x48)

    def test_unknown_make_codes_are_dropped(self):
        self.assertIsNone(keycode_for(0x00, 0, 0x00))
        self.assertIsNone(keycode_for(0x63, 0, 0x00))

    def test_modifier_make_codes_map_to_qmk_modifier_keycodes(self):
        """Every modifier key must carry the QMK basic modifier keycode
        (KC_LCTL..KC_RGUI, 0xE0-0xE7), keyed on the make code + E0 flag and
        never on the VKey: injected input and some drivers report the
        generic VK_SHIFT/VK_CONTROL/VK_MENU (0x10/0x11/0x12) for both
        sides, where only the make code tells left from right."""
        self.assertEqual(sorted(MOD_MAKE_KC.values()), list(range(0xE0, 0xE8)))
        self.assertEqual(len({pair for pair in MOD_MAKE_KC}), 8)
        # the physical identities: left and right are told apart by the
        # make code (shift) or the E0 flag (ctrl / alt / gui)
        self.assertEqual(MOD_MAKE_KC[(0x2A, False)], 0xE1)   # LShift
        self.assertEqual(MOD_MAKE_KC[(0x36, False)], 0xE5)   # RShift
        self.assertEqual(MOD_MAKE_KC[(0x1D, False)], 0xE0)   # LCtrl
        self.assertEqual(MOD_MAKE_KC[(0x1D, True)], 0xE4)    # RCtrl (E0)
        self.assertEqual(MOD_MAKE_KC[(0x38, True)], 0xE6)    # RAlt (E0)
        self.assertEqual(MOD_MAKE_KC[(0x5C, True)], 0xE7)    # RGui (E0)

    def test_modifier_make_codes_never_collide_with_normal_keys(self):
        """The modifier make codes must not sit in the normal-key tables:
        they share the pressed-set's identity, so a collision would make a
        modifier swallow a normal key's press as its auto-repeat."""
        for mk, ext in MOD_MAKE_KC:
            table = SC_TO_KC_EXT if ext else SC_TO_KC
            self.assertNotIn(mk, table,
                             f"make code {mk:#04x} (E0={ext}) collides")
            if not ext:
                self.assertNotIn(mk, SC_DUAL)

    def test_every_table_value_is_a_basic_keycode(self):
        tables = (("SC_TO_KC", SC_TO_KC), ("SC_TO_KC_EXT", SC_TO_KC_EXT))
        for name, table in tables:
            for sc, kc in table.items():
                with self.subTest(table=name, sc=hex(sc)):
                    self.assertTrue(0x04 <= kc <= 0x73)
        for sc, (_nav, kp) in SC_DUAL.items():
            with self.subTest(sc=hex(sc)):
                if _nav is not None:
                    self.assertTrue(0x04 <= _nav <= 0x73)
                self.assertTrue(0x04 <= kp <= 0x73)


class TestLayer2Highlight(unittest.TestCase):
    """The diy sample's layer 2 fed with real make codes: the highlighted
    position must be the cap the user pressed (regression for the digit
    row arriving one key to the right)."""

    @classmethod
    def setUpClass(cls):
        cls.km, _ = load_keymap(DIY)

    def test_digit_scan_codes_highlight_their_own_caps(self):
        cases = [
            (0x02, (0, 1)),   # 1
            (0x06, (0, 5)),   # 5  (was: highlighted the `4` cap)
            (0x07, (1, 1)),   # 6  (was: the numpad row's `6` cap)
            (0x0B, (1, 5)),   # 0
        ]
        for sc, want in cases:
            kc = keycode_for(sc, 0, 0)
            with self.subTest(sc=hex(sc), kc=hex(kc)):
                self.assertEqual(self.km.find_position(2, kc, 0), want)

    def test_shifted_parens_highlight_the_lsft_caps(self):
        # `(` = LSFT(KC_9): the `9` make code plus the report's shift bit
        self.assertEqual(
            self.km.find_position(2, keycode_for(0x0A, 0, 0), 0x02), (0, 7))
        self.assertEqual(
            self.km.find_position(2, keycode_for(0x0B, 0, 0), 0x02), (0, 8))

    def test_minus_equal_and_symbols(self):
        self.assertEqual(
            self.km.find_position(2, keycode_for(0x0C, 0, 0), 0), (0, 9))
        self.assertEqual(
            self.km.find_position(2, keycode_for(0x0D, 0, 0), 0), (0, 10))
        self.assertEqual(
            self.km.find_position(2, keycode_for(0x27, 0, 0), 0), (2, 6))
        self.assertEqual(
            self.km.find_position(2, keycode_for(0x28, 0, 0), 0), (2, 7))
        self.assertEqual(
            self.km.find_position(2, keycode_for(0x35, 0, 0), 0), (2, 8))


class TestLayer5NumpadHighlight(unittest.TestCase):
    """The diy sample's layer 5 (TG(5) numpad) fed with real make codes:
    pressing KP3 must highlight the `Num 3` cap, KP+/KP- their own caps -
    all three were dead once (KP3 sat on KP2's code; KP+/KP- had no entry
    at all, while `+` and `-` still reached the application, so only the
    highlight was missing)."""

    @classmethod
    def setUpClass(cls):
        cls.km, _ = load_keymap(DIY)

    def test_every_numpad_cap_highlights_itself(self):
        # (legend, make code, E0 flag, NumLock-on VKey, (row, col))
        cases = [
            ("NumLock", 0x45, 0, 0x90, (0, 0)),
            ("Num 7", 0x47, 0, 0x67, (0, 1)),
            ("Num 8", 0x48, 0, 0x68, (0, 2)),
            ("Num 9", 0x49, 0, 0x69, (0, 3)),
            ("Bksp", 0x0E, 0, 0x08, (0, 11)),
            ("Num 4", 0x4B, 0, 0x64, (1, 1)),
            ("Num 5", 0x4C, 0, 0x65, (1, 2)),
            ("Num 6", 0x4D, 0, 0x66, (1, 3)),
            ("Num +", 0x4E, 0, 0x6B, (1, 6)),
            ("Num -", 0x4A, 0, 0x6D, (1, 7)),
            ("Num *", 0x37, 0, 0x6A, (1, 8)),
            ("Num /", 0x35, 2, 0x6F, (1, 9)),
            ("Num Enter", 0x1C, 2, 0x0D, (1, 10)),
            ("Num 1", 0x4F, 0, 0x61, (2, 1)),
            ("Num 2", 0x50, 0, 0x62, (2, 2)),
            ("Num 3", 0x51, 0, 0x63, (2, 3)),
            ("Num 0", 0x52, 0, 0x60, (3, 2)),
            ("Num .", 0x53, 0, 0x6E, (3, 3)),
        ]
        for legend, sc, flags, vkey, want in cases:
            kc = keycode_for(sc, flags, vkey)
            with self.subTest(legend=legend, sc=hex(sc), kc=hex(kc)):
                self.assertEqual(self.km.find_position(5, kc, 0), want)

    def test_keypad_equal_reaches_no_keycode(self):
        """The wide cap at the space position is KC_KP_EQUAL. Windows turns
        its HID usage into nothing at all, so no make code maps to it and
        only the matrix poll can highlight it (see POLL_ONLY_CODES)."""
        from layerhud.device_worker import POLL_ONLY_CODES
        self.assertIn(0x67, POLL_ONLY_CODES)          # KC_KP_EQUAL
        self.assertIn(self.km.key_at(5, 3, 6).base, POLL_ONLY_CODES)


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestAgainstWindowsLayout(unittest.TestCase):
    def test_every_main_block_scan_code_is_known(self):
        """Whatever the active layout, the make codes Windows derives for
        the main-block VKs must all be present in the table (guards against
        typos in the hand-written scancode table)."""
        import ctypes
        user32 = ctypes.windll.user32
        vks = list(range(0x30, 0x3A)) + list(range(0x41, 0x5B)) + [
            0x0D, 0x08, 0x09, 0x1B, 0x20, 0xBA, 0xBB, 0xBC, 0xBD,
            0xBE, 0xBF, 0xC0, 0xDB, 0xDC, 0xDD, 0xDE]
        for vk in vks:
            sc = user32.MapVirtualKeyW(vk, 0)      # MAPVK_VK_TO_VSC
            if not sc:
                continue                            # not on this layout
            with self.subTest(vk=hex(vk), sc=hex(sc)):
                self.assertIn(sc, SC_TO_KC,
                              f"VK {vk:#04x} -> unknown make code {sc:#04x}")


if __name__ == "__main__":
    unittest.main()
