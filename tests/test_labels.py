import unittest

from layerhud.keymap import EMPTY_KEY, parse_key
from layerhud.labels import key_labels


class TestLabels(unittest.TestCase):
    def test_plain_letter(self):
        self.assertEqual(key_labels(parse_key("KC_Q")), ("Q", ""))

    def test_digit_shifted(self):
        self.assertEqual(key_labels(parse_key("KC_9")), ("9", "("))

    def test_shift_wrapper_shows_typed_glyph(self):
        """LSFT(KC_9) types '(' - show the glyph, the modifier small."""
        self.assertEqual(key_labels(parse_key("LSFT(KC_9)")), ("(", "LSft"))
        self.assertEqual(key_labels(parse_key("LSFT(KC_A)")), ("A", "LSft"))
        self.assertEqual(key_labels(parse_key("RSFT(KC_SCOLON)")), (":", "RSft"))

    def test_other_wrapper(self):
        self.assertEqual(key_labels(parse_key("LCTL(KC_C)")), ("C", "LCtl"))
        self.assertEqual(key_labels(parse_key("LGUI(KC_S)")), ("S", "LGui"))

    def test_layer_keys(self):
        self.assertEqual(key_labels(parse_key("MO(4)")), ("MO(4)", ""))
        self.assertEqual(key_labels(parse_key("TG(5)")), ("TG(5)", ""))
        self.assertEqual(key_labels(parse_key("LT2(KC_SPACE)")), ("Space", "LT 2"))

    def test_no_and_empty(self):
        self.assertEqual(key_labels(parse_key("KC_NO")), ("", ""))
        self.assertIsNone(key_labels(EMPTY_KEY)[0])

    def test_custom_keycode_names(self):
        key = parse_key("USER09")
        self.assertEqual(key_labels(key), ("USER09", ""))
        self.assertEqual(key_labels(key, {0x7E09: "RTOG"}), ("RTOG", ""))

    def test_numpad_and_rgb(self):
        self.assertEqual(key_labels(parse_key("KC_KP_7")), ("7", "Num"))
        self.assertEqual(key_labels(parse_key("KC_KP_PLUS")), ("+", "Num"))
        self.assertEqual(key_labels(parse_key("KC_NUMLOCK")), ("NumLock", ""))
        self.assertEqual(key_labels(parse_key("RGB_MOD")), ("Mode +", "RGB"))

    def test_numeric_lookup(self):
        """Labels come from the keycode number, whichever name was used."""
        self.assertEqual(key_labels(parse_key(0x2A)), ("Bksp", ""))
        self.assertEqual(key_labels(parse_key("KC_BSPC")), ("Bksp", ""))
        self.assertEqual(key_labels(parse_key("KC_LEFT_GUI")), ("LGui", ""))

    def test_unknown_text(self):
        self.assertEqual(key_labels(parse_key("WHATEVER")), ("WHATEVER", ""))


if __name__ == "__main__":
    unittest.main()
