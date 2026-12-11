"""Physical keyboard geometry: from the device definition JSON (preferred)
or a plain grid fallback derived from the backup keymap."""

import re

_RE_KEY_ROWCOL = re.compile(r"^k(\d+)_(\d+)$")
_RE_KEY_3 = re.compile(r"^k(\d)(\d)$")          # VIA "k31" = row 3, col 1
_RE_KEY_4 = re.compile(r"^k(\d{2})(\d{2})$")    # VIA "k0311"
_RE_KLE_LABEL = re.compile(r"^(\d+),(\d+)$")    # KLE "3,6" = row 3, col 6


class PhysKey:
    """A physical key: position/size in key units + its matrix coordinates."""

    __slots__ = ("x", "y", "w", "h", "row", "col")

    def __init__(self, x, y, w, h, row, col):
        self.x, self.y, self.w, self.h = x, y, w, h
        self.row, self.col = row, col

    @property
    def pos(self):
        return (self.row, self.col)


class BoardGeometry:
    def __init__(self, keys, width_u, height_u, source):
        self.keys = keys              # list[PhysKey] (physical keys only)
        self.width_u = width_u        # overall size in key units
        self.height_u = height_u
        self.source = source          # "device" | "grid"

    def key_at(self, row, col):
        for k in self.keys:
            if k.row == row and k.col == col:
                return k
        return None


def _matrix_coords(label):
    m = _RE_KEY_ROWCOL.match(label)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = _RE_KEY_3.match(label)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = _RE_KEY_4.match(label)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = _RE_KLE_LABEL.match(label)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None


def _from_kle_keymap(kle_rows):
    """Parse the KLE-style layouts.keymap found on some boards:
    rows of cells where dicts carry the next keycap's props ({"w","h","x"},
    color-only dicts are ignored) and strings are matrix labels like "3,6".
    """
    keys = []
    max_x = max_y = 0.0
    for row_idx, row in enumerate(kle_rows):
        x = 0.0
        y = float(row_idx)
        pending = {}
        for cell in row:
            if isinstance(cell, str):
                w = float(pending.get("w", 1.0))
                h = float(pending.get("h", 1.0))
                x += float(pending.get("x", 0.0))
                pending = {}
                coords = _matrix_coords(cell)
                if coords is not None:
                    keys.append(PhysKey(x, y, w, h, coords[0], coords[1]))
                    max_y = max(max_y, y + h)
                x += w
            elif isinstance(cell, dict):
                pending.update({k: v for k, v in cell.items()
                                if k in ("w", "h", "x")})
            max_x = max(max_x, x)
    if not keys:
        return None
    return BoardGeometry(keys, max_x, max_y, "device")


def from_device_def(def_json, layout_options):
    """Merge the 'layouts' sections like Vial does, honouring the
    layout_options bitmask for variant keys (comma-separated labels)."""
    layouts = def_json.get("layouts") or {}
    if not layouts:
        return None
    # KLE-style rows straight under layouts.keymap (seen on custom boards)
    if isinstance(layouts, dict) and isinstance(layouts.get("keymap"), list):
        return _from_kle_keymap(layouts["keymap"])
    # Normalize three shapes seen in the wild:
    #   VIA:     {"labels": [...], "keys": [...]}
    #   Vial:    {"0": {"labels": [...], "keys": [...]}, "1": {...}}
    #   listing: [{"labels": [...], "keys": [...]}, ...]
    if "labels" in layouts or "keys" in layouts:
        layout_list = [layouts]
    elif hasattr(layouts, "values"):
        layout_list = list(layouts.values())
    else:
        layout_list = list(layouts)
    if not layout_list:
        return None
    keys = []
    shift = 0
    max_x = max_y = 0.0
    for layout in layout_list:
        labels = layout.get("labels") or []
        infos = layout.get("keys") or []
        for label, info in zip(labels, infos):
            variants = label.split(",")
            chosen = variants[0]
            if len(variants) > 1:
                bits = (len(variants) - 1).bit_length()
                mask = ((1 << bits) - 1) << shift
                sel = (layout_options & mask) >> shift
                chosen = variants[min(sel, len(variants) - 1)]
                shift += bits
            if not chosen.startswith("k"):
                continue  # encoder placeholder or non-key entry
            coords = _matrix_coords(chosen)
            if coords is None:
                continue
            row, col = coords
            x = float(info.get("x", 0))
            y = float(info.get("y", 0))
            w = float(info.get("w", 1))
            h = float(info.get("h", 1))
            keys.append(PhysKey(x, y, w, h, row, col))
            max_x = max(max_x, x + w)
            max_y = max(max_y, y + h)
    if not keys:
        return None
    return BoardGeometry(keys, max_x, max_y, "device")


def grid_fallback(keymap):
    """Unit grid mirroring the backup keymap; -1 cells have no key."""
    keys = []
    for row in range(keymap.rows):
        for col in range(keymap.cols):
            if keymap.key_at(0, row, col).valid:
                keys.append(PhysKey(col, row, 1.0, 1.0, row, col))
    return BoardGeometry(keys, keymap.cols, keymap.rows, "grid")
