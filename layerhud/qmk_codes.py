"""Numeric QMK keycode <-> Vial backup string.

Vial stores keycodes in backups as strings ("KC_Q", "MO(2)", "LT2(KC_SPACE)",
"LSFT(KC_9)", "USER09", "RGB_MOD") and the keyboard stores 16-bit numbers.
These helpers convert both ways using the classic QMK encoding that
vial-qmk (and therefore Vial keyboards) use.
"""

import re

from .qmk_codes_data import CANON, VALUES

QK_MODS = 0x0100
QK_LAYER_TAP = 0x4000
QK_LAYER_MOD = 0x5000
QK_TO = 0x5200
QK_MOMENTARY = 0x5220
QK_DEF_LAYER = 0x5240
QK_TOGGLE_LAYER = 0x5260
QK_ONE_SHOT_LAYER = 0x5280
QK_ONE_SHOT_MOD = 0x52A0
QK_LAYER_TAP_TOGGLE = 0x52C0
QK_MOD_TAP = 0x6000
QK_MACRO_0 = 0x7700
QK_KB_0 = 0x7E00          # Vial's USER00..USER31

KC_NO = 0x0000
KC_TRNS = 0x0001

LAYER_KINDS = ("MO", "LM", "LT", "TG", "TO", "TT", "DF", "OSL")

# QMK mod bitmask -> wrapper name Vial writes (LSFT(KC_A), LGUI(KC_X) ...)
WRAPPER = {
    0x01: "LCTL", 0x02: "LSFT", 0x04: "LALT", 0x08: "LGUI",
    0x11: "RCTL", 0x12: "RSFT", 0x14: "RALT", 0x18: "RGUI",
    0x03: "LCS", 0x05: "LCA", 0x09: "LCG", 0x06: "LSA", 0x0A: "LSG",
    0x0C: "LAG", 0x0B: "LCSG", 0x0D: "LCAG", 0x0E: "LSAG",
    0x07: "MEH", 0x0F: "HYPR", 0x17: "RMEH", 0x1F: "RHYP",
    0x13: "RCS", 0x15: "RCA", 0x19: "RCG", 0x16: "RSA", 0x1A: "RSG",
    0x1C: "RAG", 0x1B: "RCSG", 0x1D: "RCAG", 0x1E: "RSAG",
}
# every other name QMK/Vial accepts for a modifier wrapper
WRAPPER_ALIAS = {name: mask for mask, name in WRAPPER.items()}
WRAPPER_ALIAS.update({
    "C_S": 0x03, "C": 0x01, "S": 0x02, "A": 0x04, "G": 0x08,
    "LOPT": 0x04, "LCMD": 0x08, "LWIN": 0x08,
    "ROPT": 0x14, "ALGR": 0x14, "RCMD": 0x18, "RWIN": 0x18,
    "SGUI": 0x0A, "SCA": 0x06, "SCG": 0x0B, "SAG": 0x0E, "CAG": 0x0D,
})

# QMK mod bitmask -> MOD_* name (LM(2, MOD_LCTL), OSM(MOD_LSFT) ...)
MOD_BIT_NAME = {
    0x01: "MOD_LCTL", 0x02: "MOD_LSFT", 0x04: "MOD_LALT", 0x08: "MOD_LGUI",
    0x11: "MOD_RCTL", 0x12: "MOD_RSFT", 0x14: "MOD_RALT", 0x18: "MOD_RGUI",
    0x07: "MOD_MEH", 0x0F: "MOD_HYPR",
}
_MOD_SINGLE = ((0x01, "LCTL"), (0x02, "LSFT"), (0x04, "LALT"),
               (0x08, "LGUI"))

_RE_LAYER = re.compile(r"^(TO|MO|DF|TG|OSL|TT)\(\s*(\d+)\s*\)$")
_RE_LM = re.compile(r"^LM\(\s*(\d+)\s*,\s*(.+?)\s*\)$")
_RE_LT_VIAL = re.compile(r"^LT(\d+)\((.+)\)$")
_RE_LT_PAIR = re.compile(r"^LT\(\s*(\d+)\s*,\s*(.+?)\s*\)$")
_RE_MT = re.compile(r"^MT\(\s*(.+?)\s*,\s*(.+?)\s*\)$")
_RE_OSM = re.compile(r"^OSM\((.+)\)$")
_RE_MACRO = re.compile(r"^M\((\d+)\)$")
_RE_USER = re.compile(r"^USER(\d{1,2})$")
_RE_ANY = re.compile(r"^ANY\(\s*(0x[0-9A-Fa-f]+|\d+)\s*\)$", re.I)
_RE_NAME = r"(?:[A-Z][A-Z0-9_]*|0x[0-9A-Fa-f]+)"
_RE_WRAP = re.compile(r"^({}(?:\|{}*)*)\((.+)\)$".format(_RE_NAME, _RE_NAME))

LAYER_OPS = (("TO", QK_TO), ("MO", QK_MOMENTARY), ("DF", QK_DEF_LAYER),
             ("TG", QK_TOGGLE_LAYER), ("OSL", QK_ONE_SHOT_LAYER),
             ("TT", QK_LAYER_TAP_TOGGLE))


def mod_mask(arg):
    """'MOD_LCTL|MOD_LSFT', '0x03' or '3' -> QMK mod bitmask (-1 if unknown)."""
    mask = 0
    for part in re.split(r"[|+,]", arg.strip()):
        part = part.strip()
        if not part:
            continue
        if part in VALUES and part.startswith("MOD_"):
            mask |= VALUES[part]
        else:
            try:
                mask |= int(part, 0)
            except ValueError:
                return -1
    return mask & 0xFF


def mod_bits_name(mask):
    """MOD_* style name for a mod bitmask."""
    mask &= 0x1F
    if mask in MOD_BIT_NAME:
        return MOD_BIT_NAME[mask]
    parts = [n for b, n in sorted(MOD_BIT_NAME.items())
             if b in (0x01, 0x02, 0x04, 0x08) and mask & b]
    if mask & 0x10:
        parts.append("{:#04x}".format(mask & 0x10))
    return "|".join(parts) if parts else "0"


def mod_name(mask):
    """Vial wrapper name for a mod bitmask ('LCTL', 'LCS', 'MEH' ...).

    Combinations without a name of their own are written as 'LCTL|0x10'.
    """
    mask &= 0x1F
    if mask in WRAPPER:
        return WRAPPER[mask]
    parts = [n for b, n in _MOD_SINGLE if mask & b]
    if mask & 0x10:
        parts.append("0x10")
    return "|".join(parts) if parts else "0"


def _basic_name(kc):
    """Canonical (Vial style) name for a basic keycode."""
    if kc in CANON:
        return CANON[kc]
    return "ANY({:#06x})".format(kc)


def parse_vial_string(code):
    """Vial backup string -> numeric keycode (None when not understood)."""
    if code is None or isinstance(code, bool):
        return None
    if isinstance(code, int):
        return code if 0 <= code <= 0xFFFF else None
    s = str(code).strip()
    if s in ("-1", ""):
        return None
    if s in VALUES:
        v = VALUES[s]
        return v if 0 <= v <= 0xFFFF else None
    m = _RE_LAYER.match(s)
    if m:
        n = int(m.group(2))
        if n > 31:
            return None
        return dict((name, base) for name, base in LAYER_OPS)[m.group(1)] | n
    m = _RE_LM.match(s)
    if m:
        layer, mods = int(m.group(1)), mod_mask(m.group(2))
        if layer > 15 or mods < 0:
            return None
        return QK_LAYER_MOD | (layer << 5) | (mods & 0x1F)
    m = _RE_LT_VIAL.match(s) or _RE_LT_PAIR.match(s)
    if m:
        inner = parse_vial_string(m.group(2))
        if inner is None or inner > 0xFF:
            return None
        return QK_LAYER_TAP | ((int(m.group(1)) & 0xF) << 8) | inner
    m = _RE_MT.match(s)
    if m:
        mods, inner = mod_mask(m.group(1)), parse_vial_string(m.group(2))
        if inner is None or inner > 0xFF or mods < 0:
            return None
        return QK_MOD_TAP | ((mods & 0x1F) << 8) | inner
    m = _RE_OSM.match(s)
    if m:
        mods = mod_mask(m.group(1))
        return None if mods < 0 else QK_ONE_SHOT_MOD | (mods & 0x1F)
    m = _RE_MACRO.match(s)
    if m:
        n = int(m.group(1))
        return QK_MACRO_0 + n if n < 0x20 else None
    m = _RE_USER.match(s)
    if m:
        n = int(m.group(1))
        return QK_KB_0 + n if n < 0x20 else None
    m = _RE_ANY.match(s)
    if m:
        n = int(m.group(1), 0)
        return n if n <= 0xFFFF else None
    m = _RE_WRAP.match(s)
    if m:
        name, inner = m.group(1), parse_vial_string(m.group(2))
        if inner is None or inner > 0xFF:
            return None
        parts = name.split("|")
        mask = 0
        for p in parts:                        # "LCTL|LSFT" -> 0x03
            if p in WRAPPER_ALIAS:
                mask |= WRAPPER_ALIAS[p]
            elif p.lower().startswith("0x"):
                mask |= int(p, 16)
            else:
                break
        else:
            return (mask << 8) | inner
        if name.endswith("_T") and name[:-2] in WRAPPER_ALIAS:
            return QK_MOD_TAP | (WRAPPER_ALIAS[name[:-2]] << 8) | inner
    return None


def to_vial_string(kc):
    """Numeric keycode -> Vial-style string (round-trips parse_vial_string)."""
    kc &= 0xFFFF
    if kc < 0x0100:
        return _basic_name(kc)
    if kc < QK_LAYER_TAP:                             # QK_MODS
        return "{}({})".format(mod_name(kc >> 8), _basic_name(kc & 0xFF))
    if kc < QK_LAYER_MOD:                             # QK_LAYER_TAP
        return "LT{}({})".format((kc >> 8) & 0xF, _basic_name(kc & 0xFF))
    if kc < QK_TO:                                    # QK_LAYER_MOD
        return "LM({}, {})".format((kc >> 5) & 0xF, mod_bits_name(kc & 0x1F))
    for name, base in LAYER_OPS:
        if kc & 0xFFE0 == base:
            return "{}({})".format(name, kc & 0x1F)
    if kc & 0xFFE0 == QK_ONE_SHOT_MOD:
        return "OSM({})".format(mod_bits_name(kc & 0x1F))
    if QK_MOD_TAP <= kc < 0x7000:                     # QK_MOD_TAP
        return "{}_T({})".format(mod_name((kc >> 8) & 0x1F),
                                 _basic_name(kc & 0xFF))
    if QK_MACRO_0 <= kc < QK_MACRO_0 + 0x20:
        return "M({})".format(kc - QK_MACRO_0)
    if QK_KB_0 <= kc < QK_KB_0 + 0x20:
        return "USER{:02d}".format(kc - QK_KB_0)
    return _basic_name(kc)


def decode(kc):
    """Numeric keycode -> dict {kind, layer, mods, base}.

    kind is one of LAYER_KINDS, "MODS", "MT", "OSM" or None.
    """
    kc &= 0xFFFF
    info = {"kind": None, "layer": None, "mods": 0, "base": kc}
    if kc < 0x0100:
        return info
    if kc < QK_LAYER_TAP:
        info.update(kind="MODS", mods=(kc >> 8) & 0x1F, base=kc & 0xFF)
    elif kc < QK_LAYER_MOD:
        info.update(kind="LT", layer=(kc >> 8) & 0xF, base=kc & 0xFF)
    elif kc < QK_TO:
        info.update(kind="LM", layer=(kc >> 5) & 0xF, mods=kc & 0x1F, base=0)
    else:
        for name, base in LAYER_OPS:
            if kc & 0xFFE0 == base:
                info.update(kind=name, layer=kc & 0x1F, base=0)
                return info
        if kc & 0xFFE0 == QK_ONE_SHOT_MOD:
            info.update(kind="OSM", mods=kc & 0x1F, base=0)
        elif QK_MOD_TAP <= kc < 0x7000:
            info.update(kind="MT", mods=(kc >> 8) & 0x1F, base=kc & 0xFF)
    return info


describe = to_vial_string
