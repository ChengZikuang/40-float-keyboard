"""Parse Vial backup JSON keycodes into Key objects and the layer table.

Keycodes are kept as numeric QMK values so the backup file, the keyboard's
live keymap and the keycap labels all go through one encoding.
"""

from dataclasses import dataclass

from . import qmk_codes
from .qmk_codes import KC_NO, KC_TRNS, QK_KB_0, decode, parse_vial_string

LAYER_KINDS = qmk_codes.LAYER_KINDS
# Vial "qmk settings" ids that matter for simulating tap-hold behaviour
SETTING_TAPPING_TERM = "7"
SETTING_TAPPING_TOGGLE = "20"


@dataclass(frozen=True)
class Key:
    """One keycode as configured on a matrix position of some layer."""
    value: int | None = KC_NO      # numeric QMK keycode (None: unparsed text)
    valid: bool = True             # False -> no physical key at this position
    code: str = "KC_NO"            # keycode as text (for display / debugging)
    kind: str | None = None        # MO/LM/LT/TG/TO/TT/DF/OSL/MODS/MT/OSM
    layer_arg: int = 0
    mods: int = 0                  # QMK mod bitmask (MODS, LM, OSM, MT)
    base: int = 0                  # innermost basic keycode (MODS/LT/MT)

    @property
    def transparent(self):
        return self.value == KC_TRNS

    @property
    def is_empty(self):
        return self.value == KC_NO

    @property
    def layer_kind(self):
        return self.kind if self.kind in LAYER_KINDS else None

    @property
    def is_layer_hold(self):
        """Holding the key keeps a layer active."""
        return self.kind in ("MO", "LM", "LT", "TT")

    @property
    def tap_value(self):
        """Inner keycode of LT / MT."""
        return self.base if self.kind in ("LT", "MT") else None

    @classmethod
    def from_value(cls, value, code=None):
        info = decode(value)
        info["layer_arg"] = info.pop("layer")
        return cls(value=value, code=code if code is not None
                   else qmk_codes.to_vial_string(value), **info)

    @classmethod
    def from_string(cls, text):
        value = parse_vial_string(text)
        if value is None:
            return cls(value=None, code=str(text).strip())
        return cls.from_value(value, code=str(text).strip())


KC_NO_KEY = Key()
TRNS_KEY = Key.from_value(KC_TRNS)
EMPTY_KEY = Key(valid=False, value=None, code="")


def parse_key(value):
    """Parse one layout cell (-1 / keycode string / raw number) into a Key."""
    if value is None or value == -1:
        return EMPTY_KEY
    if isinstance(value, int):
        return Key.from_value(value) if 0 <= value <= 0xFFFF else EMPTY_KEY
    text = str(value).strip()
    if text in ("-1", ""):
        return EMPTY_KEY
    return Key.from_string(text)


class Keymap:
    """All layers of a Vial backup (or of the keyboard's live keymap)."""

    def __init__(self, layers, uid=0, meta=None):
        self.layers = layers      # list[layer][row][col] -> Key
        self.uid = uid
        self.rows = len(layers[0]) if layers else 0
        self.cols = len(layers[0][0]) if self.rows else 0
        self.meta = meta or {}
        self.custom_names = {}    # 0x7E00+n -> name from the keyboard definition
        self.unparsed = []        # (layer, row, col, text) not understood

    @classmethod
    def from_backup(cls, data):
        layout = data["layout"]
        layers = [[[parse_key(v) for v in row] for row in layer]
                  for layer in layout]
        rows = len(layers[0]) if layers else 0
        cols = len(layers[0][0]) if rows else 0
        for layer in layers:
            if len(layer) != rows or any(len(row) != cols for row in layer):
                raise ValueError(
                    "备份文件的 layout 行列不齐（每一层必须有相同的行列数）")
        km = cls(layers, uid=data.get("uid", 0),
                 meta={k: v for k, v in data.items() if k != "layout"})
        for li, layer in enumerate(layers):
            for ri, row in enumerate(layer):
                for ci, key in enumerate(row):
                    if key.valid and key.value is None:
                        km.unparsed.append((li, ri, ci, key.code))
        return km

    @classmethod
    def from_values(cls, grid, uid=0, meta=None):
        """grid[layer][row][col] -> int keycode (None = no physical key)."""
        layers = [[[EMPTY_KEY if v is None else Key.from_value(v)
                    for v in row] for row in layer] for layer in grid]
        return cls(layers, uid=uid, meta=meta)

    @property
    def layer_count(self):
        return len(self.layers)

    def key_at(self, layer, row, col):
        if not (0 <= layer < len(self.layers)):
            return EMPTY_KEY
        if not (0 <= row < self.rows and 0 <= col < self.cols):
            return EMPTY_KEY
        return self.layers[layer][row][col]

    def value_at(self, layer, row, col):
        """Numeric keycode or None (no key / unknown text)."""
        key = self.key_at(layer, row, col)
        return key.value if key.valid else None

    def resolve(self, layer, row, col):
        """Top-most non-transparent key at a position, scanning downwards."""
        for top in range(min(layer, self.layer_count - 1), -1, -1):
            key = self.key_at(top, row, col)
            if not key.valid:
                return key
            if not key.transparent:
                return key
        return None

    def find_key(self, value, layer=0):
        """First (row, col) on a layer configured with the given keycode."""
        if isinstance(value, str):
            value = parse_vial_string(value)
        for r, row in enumerate(self.layers[layer]):
            for c, key in enumerate(row):
                if key.value == value:
                    return r, c
        return None

    def find_position(self, layer, kc, mods, mods_phys=None):
        """(row, col) on `layer` whose key sends basic keycode `kc` with the
        modifiers `mods` (QMK 5-bit), or None.

        Used by the passive listener: the keyboard emits keycodes, and this
        maps them back to the position to highlight. Layer-key kinds are
        skipped (MO/LM/... send nothing themselves); LT and MT are matched
        by their tap keycode so a tap highlights its cap. `mods` is only
        checked for the kinds that carry it (MODS/MT), so plain keys match
        whatever the physical shift state is.

        `mods_phys` (5-bit) is the subset of those modifiers that came from
        real key events; when given, a plain-key candidate must not claim
        modifiers nobody pressed - a shift that only the firmware added
        cannot come from a plain key, which is how the layer inference
        tells a modded key from a plain one that looks the same.
        """
        mods &= 0x1F
        phys = None if mods_phys is None else mods_phys & 0x1F
        if not (0 <= layer < len(self.layers)):
            return None
        for r, row in enumerate(self.layers[layer]):
            for c, key in enumerate(row):
                if not key.valid or key.is_empty or \
                        key.kind in LAYER_KINDS or key.base != kc:
                    continue
                if key.kind in ("MODS", "MT"):
                    if key.mods != mods:
                        continue
                elif key.kind is None and phys is not None and \
                        mods & ~phys:
                    continue
                return r, c
        return None

    def setting(self, key, default=None):
        settings = self.meta.get("settings") or {}
        try:
            return int(settings[key])
        except (KeyError, TypeError, ValueError):
            return default

    def set_custom_names(self, custom_keycodes):
        """customKeycodes list of the keyboard definition -> USERnn labels."""
        names = {}
        for i, item in enumerate(custom_keycodes or ()):
            if i >= 32:
                break
            name = item.get("name") or item.get("shortName") \
                or "USER{:02d}".format(i)
            names[QK_KB_0 + i] = str(name)
        self.custom_names = names


def diff_keymaps(a, b):
    """Positions whose numeric keycodes differ between two keymaps.

    Returns [(layer, row, col, value_in_a, value_in_b)]. Positions that have
    no physical key in `a` (the backup file) are ignored.
    """
    out = []
    layers = min(a.layer_count, b.layer_count)
    for li in range(layers):
        for ri in range(min(a.rows, b.rows)):
            for ci in range(min(a.cols, b.cols)):
                va = a.value_at(li, ri, ci)
                if va is None:
                    continue
                vb = b.value_at(li, ri, ci)
                if va != vb:
                    out.append((li, ri, ci, va, vb))
    return out
