import json
import os
import unittest

from layerhud.keymap import EMPTY_KEY, Key, Keymap, diff_keymaps, parse_key
from layerhud import qmk_codes as q

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIY = os.path.join(ROOT, "sample", "diy_layout.json")


class TestParse(unittest.TestCase):
    def test_minus_one(self):
        self.assertFalse(parse_key(-1).valid)
        self.assertFalse(parse_key(None).valid)
        self.assertFalse(parse_key("-1").valid)

    def test_plain(self):
        k = parse_key("KC_Q")
        self.assertEqual((k.value, k.code, k.kind), (0x14, "KC_Q", None))
        self.assertFalse(k.transparent)
        self.assertEqual(parse_key(0x2C).value, 0x2C)      # raw number

    def test_no_trns(self):
        self.assertTrue(parse_key("KC_NO").is_empty)
        self.assertTrue(parse_key("KC_TRNS").transparent)

    def test_mo(self):
        k = parse_key("MO(4)")
        self.assertEqual((k.layer_kind, k.layer_arg, k.value), ("MO", 4, 0x5224))
        self.assertTrue(k.is_layer_hold)

    def test_lt_vial_format(self):
        """Vial writes layer-tap keys as LT2(KC_SPACE)."""
        k = parse_key("LT2(KC_SPACE)")
        self.assertEqual((k.layer_kind, k.layer_arg, k.base), ("LT", 2, 0x2C))
        self.assertEqual(k.value, 0x422C)
        self.assertEqual(parse_key("LT(2, KC_SPACE)").value, 0x422C)

    def test_mod_wrapper(self):
        k = parse_key("LSFT(KC_9)")
        self.assertEqual((k.kind, k.mods, k.base, k.value),
                         ("MODS", 0x02, 0x26, 0x0226))
        self.assertEqual(parse_key("LGUI(KC_S)").value, 0x0816)
        self.assertEqual(parse_key("LCTL_T(KC_ESC)").kind, "MT")

    def test_lm(self):
        k = parse_key("LM(1, MOD_LCTL)")
        self.assertEqual((k.layer_kind, k.layer_arg, k.mods, k.value),
                         ("LM", 1, 0x01, 0x5021))

    def test_user_rgb_macro_any(self):
        self.assertEqual(parse_key("USER09").value, 0x7E09)
        self.assertEqual(parse_key("RGB_MOD").value, 0x7821)
        self.assertEqual(parse_key("M(3)").value, 0x7703)
        self.assertEqual(parse_key("ANY(0x5F00)").value, 0x5F00)

    def test_unknown_text_is_kept(self):
        k = parse_key("SOMETHING_ODD")
        self.assertIsNone(k.value)
        self.assertTrue(k.valid)
        self.assertEqual(k.code, "SOMETHING_ODD")


class TestBackup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(DIY, encoding="utf-8") as f:
            cls.data = json.load(f)
        cls.km = Keymap.from_backup(cls.data)

    def test_shape(self):
        self.assertEqual(self.km.layer_count, len(self.data["layout"]))
        self.assertEqual((self.km.rows, self.km.cols), (4, 12))
        self.assertEqual(self.km.unparsed, [])

    def test_uid_and_settings(self):
        self.assertEqual(self.km.uid, 81985529216486895)   # synthetic uid
        self.assertEqual(self.km.setting("7"), 200)       # tapping term ms
        self.assertEqual(self.km.setting("20"), 5)        # tapping toggle
        self.assertEqual(self.km.setting("does-not-exist", 42), 42)

    def test_layer_keys_on_base_layer(self):
        """The three layer keys the user relies on are all recognised."""
        self.assertEqual(self.km.find_key("MO(4)"), (3, 9))
        self.assertEqual(self.km.find_key("TG(5)"), (3, 10))
        self.assertEqual(self.km.find_key("LT2(KC_SPACE)"), (3, 3))
        self.assertEqual(self.km.key_at(0, 3, 1).value, 0xE3)   # LGui

    def test_layer2_content(self):
        self.assertEqual(self.km.key_at(2, 0, 7).value, 0x0226)  # LSFT(KC_9)
        self.assertTrue(self.km.key_at(2, 0, 6).is_empty)
        self.assertFalse(self.km.key_at(2, 2, 10).valid)

    def test_custom_names(self):
        custom = [{"name": "2.4G"}, {"name": "BLE1"}, {"name": "USB"}]
        self.km.set_custom_names(custom)
        self.assertEqual(self.km.custom_names[0x7E02], "USB")

    def test_from_values_roundtrip(self):
        grid = [[[k.value if k.valid else None for k in row]
                 for row in layer] for layer in self.km.layers]
        live = Keymap.from_values(grid, uid=self.km.uid)
        self.assertEqual(diff_keymaps(self.km, live), [])

    def test_diff(self):
        grid = [[[k.value if k.valid else None for k in row]
                 for row in layer] for layer in self.km.layers]
        grid[4][1][10] = 0x7822
        live = Keymap.from_values(grid)
        self.assertEqual(diff_keymaps(self.km, live), [(4, 1, 10, 0x7821, 0x7822)])
        self.assertEqual(diff_keymaps(live, self.km), [(4, 1, 10, 0x7822, 0x7821)])


class TestQmkCodes(unittest.TestCase):
    def test_roundtrip(self):
        from layerhud.qmk_codes_data import CANON
        for value, name in CANON.items():
            if value >= 0xFFFF or name.endswith(("_MIN", "_MAX")) or \
                    (value < 0x4000 and value >> 8 > 0x1F):
                continue      # range constants, not keycodes
            text = q.to_vial_string(value)
            self.assertEqual(q.parse_vial_string(text), value,
                             f"{name} #{value:#06x} -> {text}")

    def test_vial_names(self):
        self.assertEqual(q.to_vial_string(0x2A), "KC_BSPACE")
        self.assertEqual(q.to_vial_string(0xE1), "KC_LSHIFT")
        self.assertEqual(q.to_vial_string(0x422C), "LT2(KC_SPACE)")
        self.assertEqual(q.to_vial_string(0x0226), "LSFT(KC_9)")
        self.assertEqual(q.to_vial_string(0x7821), "RGB_MOD")
        self.assertEqual(q.to_vial_string(0x7E04), "USER04")
        self.assertEqual(q.to_vial_string(0x5265), "TG(5)")

    def test_every_vial_basic_name_resolves(self):
        for text in ("KC_A", "KC_Z", "KC_0", "KC_BSPACE", "KC_LSHIFT",
                     "KC_SCOLON", "KC_KP_0", "KC_KP_DOT", "KC_PSCREEN",
                     "KC_ESCAPE", "KC_APPLICATION", "KC_KP_EQUAL"):
            self.assertIsNotNone(q.parse_vial_string(text), text)

    def test_decode(self):
        self.assertEqual(q.decode(0x422C),
                         {"kind": "LT", "layer": 2, "mods": 0, "base": 0x2C})
        self.assertEqual(q.decode(0x5224)["kind"], "MO")
        self.assertEqual(q.decode(0x04)["kind"], None)
        self.assertEqual(Key.from_value(0x5265).layer_kind, "TG")


if __name__ == "__main__":
    unittest.main()
