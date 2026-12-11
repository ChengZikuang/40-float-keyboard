import unittest

from layerhud.keyboard_def import from_device_def
from layerhud.keymap import Keymap, parse_key
from layerhud.layer_engine import LayerEngine


class TinyMap(Keymap):
    def __init__(self):
        layer = [[parse_key("KC_A")]]
        super().__init__([layer], uid=1)


DEF_LIST = {
    "layouts": [
        {"labels": ["k0_0", "k0_1"], "keys": [{"x": 0, "y": 0},
                                              {"x": 1, "y": 0, "w": 2}]},
    ]
}

DEF_DICT = {
    "layouts": {
        "0": {"labels": ["k0_0", "k0_1"], "keys": [{"x": 0, "y": 0},
                                                   {"x": 1, "y": 0, "w": 2}]},
    }
}

DEF_KLE = {
    "matrix": {"rows": 4, "cols": 12},
    "layouts": {"keymap": [
        [{"c": "#777777"}, {"w": 1.0, "h": 1.0, "x": 0.0}, "0,0"],
        [{"w": 1.25, "h": 1.0, "x": 0.0}, "1,0",
         {"w": 1.0, "h": 1.0, "x": 0.0}, "1,1"],
        [{"w": 1.75, "h": 1.0, "x": 0.0}, "2,0",
         {"w": 1.0, "h": 1.0, "x": 0.0}, "2,1",
         {"w": 1.25, "h": 1.0, "x": 0.0}, "1,11"],
        [{"w": 1.25, "h": 1.0, "x": 0.0}, "3,0",
         {"w": 2.75, "h": 1.0, "x": 0.0}, "3,6"],
    ]},
}


class TestKleLayout(unittest.TestCase):
    """Regression: this keyboard's definition uses KLE rows under
    layouts.keymap with 'row,col' string labels."""

    def test_kle_parse(self):
        geo = from_device_def(DEF_KLE, 0)
        self.assertIsNotNone(geo)
        self.assertEqual(len(geo.keys), 8)
        self.assertEqual(geo.source, "device")

        by_pos = {k.pos: k for k in geo.keys}
        self.assertAlmostEqual(by_pos[(1, 0)].w, 1.25)
        self.assertAlmostEqual(by_pos[(3, 6)].w, 2.75)
        # RSHIFT (1,11) is drawn at the end of visual row 2
        self.assertAlmostEqual(by_pos[(1, 11)].y, 2.0)

    def test_real_definition_if_cached(self):
        """If the user's keyboard definition is cached, parse it fully."""
        import glob
        import json
        import os
        base = os.path.join(os.environ.get("APPDATA", ""), "LayerHUD",
                            "cache")
        files = glob.glob(os.path.join(base, "def_*.json"))
        if not files:
            self.skipTest("no cached definition")
        with open(files[0], encoding="utf-8") as f:
            d = json.load(f)
        geo = from_device_def(d, 0)
        self.assertIsNotNone(geo)
        self.assertGreaterEqual(len(geo.keys), 40)


class TestLayoutsListOrDict(unittest.TestCase):
    def test_list_layouts(self):
        geo = from_device_def(DEF_LIST, 0)
        self.assertIsNotNone(geo)
        self.assertEqual(len(geo.keys), 2)
        self.assertEqual(geo.width_u, 3.0)

    def test_dict_layouts(self):
        geo = from_device_def(DEF_DICT, 0)
        self.assertIsNotNone(geo)
        self.assertEqual(len(geo.keys), 2)


if __name__ == "__main__":
    unittest.main()
