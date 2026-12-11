import json
import os
import unittest

from layerhud.keymap import Keymap, parse_key
from layerhud.layer_engine import LayerEngine
from layerhud.qmk_codes import parse_vial_string

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIY = os.path.join(ROOT, "sample", "diy_layout.json")

LT_SPACE = (3, 3)      # LT2(KC_SPACE)
FN = (3, 9)            # MO(4)
MENU = (3, 10)         # TG(5)
Q_KEY = (0, 1)


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, ms):
        self.t += ms


def diy_engine(term=200):
    with open(DIY, encoding="utf-8") as f:
        km = Keymap.from_backup(json.load(f))
    clock = Clock()
    return LayerEngine(km, tapping_term=term, clock=clock,
                       tapping_toggle=km.setting("20", 5)), clock


def synthetic_engine(cells, layers=3, rows=2, cols=3, term=200, toggle=5):
    """Layer 0 filled with KC_NO, other layers KC_TRNS, then `cells`."""
    grid = [[[0] * cols for _ in range(rows)] for _ in range(layers)]
    for layer in range(1, layers):
        grid[layer] = [[1] * cols for _ in range(rows)]
    for (li, ri, ci), text in cells.items():
        grid[li][ri][ci] = parse_vial_string(text)
    clock = Clock()
    return LayerEngine(Keymap.from_values(grid), tapping_term=term,
                       clock=clock, tapping_toggle=toggle), clock


class TestRealKeymap(unittest.TestCase):
    """The user's actual keymap: left space LT2, Fn = MO(4), Menu = TG(5)."""

    def test_default_layer(self):
        eng, _ = diy_engine()
        self.assertEqual(eng.effective_layer(), 0)

    def test_fn_hold(self):
        eng, _ = diy_engine()
        eng.on_press(*FN)
        self.assertEqual(eng.effective_layer(), 4)
        self.assertEqual(eng.layer_sources(4), ["MO(4)"])
        self.assertEqual(set(eng.source_keys(4)), {FN})
        self.assertEqual(eng.resolve(0, 0).code, "KC_F1")
        eng.on_press(0, 0)                      # F1 on layer 4
        self.assertIn((0, 0), eng.pressed_positions())
        eng.on_release(0, 0)
        eng.on_release(*FN)
        self.assertEqual(eng.effective_layer(), 0)

    def test_menu_toggles_numpad_layer(self):
        eng, _ = diy_engine()
        eng.on_press(*MENU)
        self.assertEqual(eng.effective_layer(), 5)
        eng.on_release(*MENU)
        self.assertEqual(eng.effective_layer(), 5)      # stays on
        self.assertEqual(eng.layer_sources(5), ["TG(5)"])
        self.assertEqual(eng.resolve(0, 1).code, "KC_KP_7")
        # TG(5) is also on layer 5: pressing it again switches the layer off
        eng.on_press(*MENU)
        eng.on_release(*MENU)
        self.assertEqual(eng.effective_layer(), 0)
        self.assertEqual(eng.layer_sources(5), [])

    def test_left_space_is_pending_until_tapping_term(self):
        eng, clock = diy_engine(term=200)
        eng.on_press(*LT_SPACE)
        self.assertEqual(eng.effective_layer(), 0)       # not decided yet
        clock.advance(150)
        eng.process()
        self.assertEqual(eng.effective_layer(), 0)
        clock.advance(60)
        eng.process()
        self.assertEqual(eng.effective_layer(), 2)       # held long enough
        self.assertEqual(eng.layer_sources(2), ["LT2(KC_SPACE)"])
        self.assertEqual(eng.resolve(0, 7).value, 0x0226)
        eng.on_release(*LT_SPACE)
        self.assertEqual(eng.effective_layer(), 0)

    def test_left_space_quick_tap_shows_no_layer(self):
        eng, clock = diy_engine(term=200)
        eng.on_press(*LT_SPACE)
        clock.advance(60)
        eng.on_release(*LT_SPACE)
        self.assertEqual(eng.effective_layer(), 0)
        self.assertIn(LT_SPACE, eng.flash_positions())
        clock.advance(400)
        eng.process()
        self.assertEqual(eng.flash_positions(), set())

    def test_left_space_interrupted_is_a_hold(self):
        """Another key going down inside the tapping term holds the layer
        (QMK's default IGNORE_MOD_TAP_INTERRUPT behaviour)."""
        eng, clock = diy_engine(term=200)
        eng.on_press(*LT_SPACE)
        clock.advance(40)
        eng.on_press(1, 1)                              # '6' on layer 2
        self.assertEqual(eng.effective_layer(), 2)
        self.assertEqual(eng.resolve(1, 1).code, "KC_6")
        eng.on_release(1, 1)
        eng.on_release(*LT_SPACE)
        self.assertEqual(eng.effective_layer(), 0)
        self.assertNotIn(LT_SPACE, eng.flash_positions())

    def test_key_pressed_before_left_space_does_not_hold(self):
        eng, clock = diy_engine(term=200)
        eng.on_press(*Q_KEY)
        clock.advance(30)
        eng.on_press(*LT_SPACE)
        eng.on_release(*Q_KEY)          # rolling over the space bar
        self.assertEqual(eng.effective_layer(), 0)
        eng.on_release(*LT_SPACE)
        self.assertIn(LT_SPACE, eng.flash_positions())


class TestSynthetic(unittest.TestCase):
    def test_kc_no_blocks_fallthrough(self):
        eng, _ = synthetic_engine({(0, 0, 0): "MO(2)", (2, 0, 1): "KC_NO",
                                   (1, 0, 1): "KC_A", (0, 0, 1): "KC_B"})
        eng.on_press(0, 0)
        self.assertEqual(eng.effective_layer(), 2)
        self.assertTrue(eng.resolve(0, 1).is_empty)   # KC_NO on layer 2 wins

    def test_tt_hold_then_release(self):
        eng, clock = synthetic_engine({(0, 0, 0): "TT(1)", (1, 0, 1): "KC_A"})
        eng.on_press(0, 0)
        self.assertEqual(eng.effective_layer(), 1)
        eng.on_release(0, 0)
        self.assertEqual(eng.effective_layer(), 0)

    def test_tt_toggles_after_tapping_toggle_taps(self):
        eng, clock = synthetic_engine({(0, 0, 0): "TT(1)"}, toggle=2)
        for _ in range(2):
            eng.on_press(0, 0)
            eng.on_release(0, 0)
            clock.advance(50)
        self.assertEqual(eng.effective_layer(), 1)        # toggled on
        self.assertEqual(eng.layer_sources(1), ["TT(1)"])
        eng.on_press(0, 0)
        eng.on_release(0, 0)
        self.assertEqual(eng.effective_layer(), 1)        # still on

    def test_osl_one_shot(self):
        eng, _ = synthetic_engine({(0, 0, 0): "OSL(2)", (2, 0, 1): "KC_X",
                                   (0, 0, 1): "KC_Y"})
        eng.on_press(0, 0)
        eng.on_release(0, 0)
        self.assertEqual(eng.effective_layer(), 2)
        self.assertEqual(eng.resolve(0, 1).code, "KC_X")
        eng.on_press(0, 1)
        eng.on_release(0, 1)
        self.assertEqual(eng.effective_layer(), 0)

    def test_to_and_df(self):
        eng, _ = synthetic_engine({(0, 0, 0): "TO(2)", (2, 0, 0): "TO(0)",
                                   (0, 0, 1): "DF(1)"})
        eng.on_press(0, 0)
        eng.on_release(0, 0)
        self.assertEqual(eng.effective_layer(), 2)
        eng.on_press(0, 0)
        eng.on_release(0, 0)
        self.assertEqual(eng.effective_layer(), 0)
        eng.on_press(0, 1)
        eng.on_release(0, 1)
        self.assertEqual((eng.default_layer, eng.effective_layer()), (1, 1))

    def test_signature_changes(self):
        eng, clock = synthetic_engine({(0, 0, 0): "MO(2)"})
        sig = eng.changed_signature()
        eng.on_press(0, 0)
        self.assertNotEqual(eng.changed_signature(), sig)
        self.assertEqual(eng.changed_signature()[0], 2)


class TestFlashRegression(unittest.TestCase):
    def test_process_keeps_flash_dict(self):
        eng, clock = synthetic_engine({})
        eng.tap_flash[(0, 0)] = 1250.0
        eng.process()
        eng.process()
        self.assertIsInstance(eng.tap_flash, dict)
        clock.advance(300)
        self.assertEqual(eng.process()[3], frozenset())


if __name__ == "__main__":
    unittest.main()
