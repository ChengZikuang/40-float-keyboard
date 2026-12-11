"""Generate layerhud/qmk_codes_data.py from QMK's keycode headers.

    python -I tools/gen_qmk_codes.py <out.py> <keycodes.h> [more headers...]

The headers (vial-qmk flavour, classic keycode encoding) are parsed as plain
text only - never executed:

    enum lines   NAME = 0x....        direct value
    enum lines   NAME = OTHER         alias
    #define      NAME OTHER           alias (legacy headers)

Output:

    VALUES  {name: keycode}   every name QMK defines for a value, plus the
                              classic long names Vial writes in backups
    NAMES   {keycode: [..]}   all names of a value, definition order
    CANON   {keycode: name}   the name to print a keycode with: the classic
                              long name when one exists, else the first name
                              QMK's headers define for it
"""

import re
import sys

RE_ENUM_HEX = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*=\s*(0x[0-9A-Fa-f]+)\s*,?\s*(?://.*)?$")
RE_ENUM_ALIAS = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*=\s*([A-Z][A-Z0-9_]*)\s*,?\s*(?://.*)?$")
RE_DEFINE_HEX = re.compile(r"^\s*#\s*define\s+([A-Z][A-Z0-9_]*)\s+\(?(0x[0-9A-Fa-f]+)\)?\s*(?://.*)?$")
RE_DEFINE_ALIAS = re.compile(r"^\s*#\s*define\s+([A-Z][A-Z0-9_]*)\s+([A-Z][A-Z0-9_]*)\s*(?://.*)?$")

# Classic long names (tmk_core/common/keycode.h) that Vial still writes in
# backups but which current QMK headers no longer define. HID usage values.
# These are also the preferred (canonical) name of their keycode.
CLASSIC = {
    "KC_BSPACE": 0x2A, "KC_LBRACKET": 0x2F, "KC_RBRACKET": 0x30,
    "KC_BSLASH": 0x31, "KC_SCOLON": 0x33, "KC_CAPSLOCK": 0x39,
    "KC_PSCREEN": 0x46, "KC_SCROLLLOCK": 0x47, "KC_NUMLOCK": 0x53,
    "KC_PGDOWN": 0x4E, "KC_NONUS_BSLASH": 0x64, "KC_APPLICATION": 0x65,
    "KC_LCTRL": 0xE0, "KC_LSHIFT": 0xE1, "KC_LALT": 0xE2, "KC_LGUI": 0xE3,
    "KC_RCTRL": 0xE4, "KC_RSHIFT": 0xE5, "KC_RALT": 0xE6, "KC_RGUI": 0xE7,
    "KC_KP_COMMA": 0x85, "KC_KP_EQUAL": 0x67,
}
LEGACY = dict(CLASSIC, **{
    # common short aliases
    "KC_ESC": 0x29, "KC_BSPC": 0x2A, "KC_ENT": 0x28, "KC_GRV": 0x35,
    "KC_MINS": 0x2D, "KC_EQL": 0x2E, "KC_LBRC": 0x2F, "KC_RBRC": 0x30,
    "KC_BSLS": 0x31, "KC_SCLN": 0x33, "KC_QUOT": 0x34, "KC_COMM": 0x36,
    "KC_SLSH": 0x38, "KC_CAPS": 0x39, "KC_NLCK": 0x53, "KC_PSCR": 0x46,
    "KC_INS": 0x49, "KC_DEL": 0x4C, "KC_PGDN": 0x4E, "KC_APP": 0x65,
    "KC_LCTL": 0xE0, "KC_LSFT": 0xE1, "KC_LALT": 0xE2, "KC_LGUI": 0xE3,
    "KC_RCTL": 0xE4, "KC_RSFT": 0xE5, "KC_RALT": 0xE6, "KC_RGUI": 0xE7,
    "KC_LCMD": 0xE3, "KC_LWIN": 0xE3, "KC_LOPT": 0xE2,
    "KC_RCMD": 0xE7, "KC_RWIN": 0xE7, "KC_ROPT": 0xE6,
    # modifier bitmasks and QK_MODS bits as used by Vial's backup strings
    "MOD_LCTL": 0x01, "MOD_LSFT": 0x02, "MOD_LALT": 0x04, "MOD_LGUI": 0x08,
    "MOD_RCTL": 0x11, "MOD_RSFT": 0x12, "MOD_RALT": 0x14, "MOD_RGUI": 0x18,
    "MOD_MEH": 0x07, "MOD_HYPR": 0x0F,
    "QK_LCTL": 0x0100, "QK_LSFT": 0x0200, "QK_LALT": 0x0400, "QK_LGUI": 0x0800,
    "QK_RCTL": 0x1100, "QK_RSFT": 0x1200, "QK_RALT": 0x1400, "QK_RGUI": 0x1800,
})


def parse(paths):
    values, aliases, order = {}, {}, []
    for path in paths:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = RE_ENUM_HEX.match(line) or RE_DEFINE_HEX.match(line)
                if m:
                    name, val = m.group(1), int(m.group(2), 16)
                    if name not in values and name not in aliases:
                        order.append(name)
                    values[name] = val
                    continue
                m = RE_ENUM_ALIAS.match(line) or RE_DEFINE_ALIAS.match(line)
                if m and m.group(1) != m.group(2):
                    aliases.setdefault(m.group(1), m.group(2))
                    if m.group(1) not in order:
                        order.append(m.group(1))
    for name in list(aliases):
        seen = set()
        cur = name
        while cur in aliases and cur not in seen:
            seen.add(cur)
            cur = aliases[cur]
        if cur in values:
            values[name] = values[cur]
    return values, order


def build(values, order):
    for name, val in LEGACY.items():
        if name not in values:
            order.append(name)
        values[name] = val          # authoritative for the legacy names
    names = {}
    for name in order:
        val = values.get(name)
        if val is None:
            continue
        names.setdefault(val, [])
        if name not in names[val]:
            names[val].append(name)
    canon = {val: _canonical(ns) for val, ns in names.items()}
    for name, val in CLASSIC.items():
        canon[val] = name
    return values, names, canon


def _canonical(names):
    """First KC_/RGB_ name in definition order (skips MOD_*/QK_* constants
    that share a value with a basic keycode), else the first name."""
    for prefix in ("KC_", "RGB_"):
        for name in names:
            if name.startswith(prefix):
                return name
    return names[0]


def dump(values, names, canon, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        f.write('"""Generated by tools/gen_qmk_codes.py from QMK keycode headers'
                ' - do not edit.\n\nGPL-2.0-or-later, QMK contributors. Only numeric constants'
                'and keycode names are reproduced.\n"""\n\n')
        f.write("VALUES = {\n")
        for name in sorted(values):
            f.write("    {!r}: {},\n".format(name, values[name]))
        f.write("}\n\nNAMES = {\n")
        for val in sorted(names):
            f.write("    {}: {!r},\n".format(val, tuple(names[val])))
        f.write("}\n\nCANON = {\n")
        for val in sorted(canon):
            f.write("    {}: {!r},\n".format(val, canon[val]))
        f.write("}\n")


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    out = sys.argv[1]
    values, order = parse(sys.argv[2:])
    values, names, canon = build(values, order)
    dump(values, names, canon, out)
    print("wrote {} ({} names, {} distinct keycodes)".format(
        out, len(values), len(names)))


if __name__ == "__main__":
    main()
