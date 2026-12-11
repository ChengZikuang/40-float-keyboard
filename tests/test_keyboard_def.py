import unittest

from layerhud import keyboard_def
from layerhud.keyboard_def import from_device_def, grid_fallback
from layerhud.keymap import Keymap

DEF = {
    "layouts": {
        "0": {
            "labels": [
                ["k0_0", "k0_1", "k1_0,k1_1,k1_2", "k2_0", "k2_1"],
            ][0],
            "keys": [
                {"x": 0, "y": 0}, {"x": 1, "y": 0},
                {"x": 2, "y": 0, "w": 2}, {"x": 4, "y": 0}, {"x": 5, "y": 0},
            ],
        },
    }
}


class TestDeviceDef(unittest.TestCase):
    def test_basic(self):
        geo = from_device_def(DEF, layout_options=0)
        self.assertEqual(len(geo.keys), 5)
        self.assertEqual((geo.width_u, geo.height_u), (6.0, 1.0))
        # label "k1_0,k1_1,k1_2": 3 variants -> 2 bits; options=0 -> variant 0
        k = geo.key_at(1, 0)
        self.assertIsNotNone(k)
        self.assertEqual((k.row, k.col), (1, 0))
        self.assertIsNone(geo.key_at(1, 1))

    def test_variant_select(self):
        geo = from_device_def(DEF, layout_options=0b01)
        self.assertEqual(geo.key_at(1, 1).pos, (1, 1))
        geo = from_device_def(DEF, layout_options=0b10)
        self.assertEqual(geo.key_at(1, 2).pos, (1, 2))

    def test_no_layouts(self):
        self.assertIsNone(from_device_def({}, 0))


class TestGrid(unittest.TestCase):
    def _km(self):
        import json, os
        sample = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "sample", "default_backup.json")
        with open(sample, encoding="utf-8") as f:
            return Keymap.from_backup(json.load(f))

    def test_grid_skips_minus_one(self):
        km = self._km()
        geo = grid_fallback(km)
        # row 2 cols 10/11 and row 3 cols 4/5/7/11 are -1 in the backup
        self.assertIsNone(geo.key_at(2, 11))
        self.assertIsNone(geo.key_at(3, 5))
        self.assertIsNotNone(geo.key_at(2, 0))
        self.assertEqual(geo.source, "grid")
        self.assertEqual((geo.width_u, geo.height_u), (12, 4))
        self.assertEqual(len(geo.keys), 42)  # 48 - 6 empty (-1) cells


if __name__ == "__main__":
    unittest.main()
