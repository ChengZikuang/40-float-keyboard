"""Static keycode -> keycap label table, styled after Vial's keycaps.

Each entry maps a QMK keycode name to (main_label, top_label):
main_label is the big centred text, top_label the small text in the cap's
top-left corner ("" when there is none). Labels are looked up by numeric
keycode (see BY_VALUE) so the backup file, the keyboard's live keymap and
the display all agree.
"""

from .qmk_codes_data import VALUES

LETTERS = {f"KC_{c}": (c, "") for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}

DIGITS = {
    "KC_1": ("1", "!"), "KC_2": ("2", "@"), "KC_3": ("3", "#"),
    "KC_4": ("4", "$"), "KC_5": ("5", "%"), "KC_6": ("6", "^"),
    "KC_7": ("7", "&"), "KC_8": ("8", "*"), "KC_9": ("9", "("),
    "KC_0": ("0", ")"),
}

PUNCT = {
    "KC_GRAVE": ("`", "~"), "KC_MINUS": ("-", "_"), "KC_EQUAL": ("=", "+"),
    "KC_LBRACKET": ("[", "{"), "KC_RBRACKET": ("]", "}"),
    "KC_BSLASH": ("\\", "|"), "KC_NONUS_HASH": ("#", "~"),
    "KC_SCOLON": (";", ":"), "KC_QUOTE": ("'", '"'),
    "KC_COMMA": (",", "<"), "KC_DOT": (".", ">"), "KC_SLASH": ("/", "?"),
}

SPECIALS = {
    "KC_NO": ("", ""),
    "KC_ESCAPE": ("Esc", ""), "KC_ENTER": ("Enter", ""), "KC_TAB": ("Tab", ""),
    "KC_BSPACE": ("Bksp", ""), "KC_SPACE": ("Space", ""),
    "KC_CAPSLOCK": ("Caps Lock", ""), "KC_APPLICATION": ("Menu", ""),
    "KC_PSCREEN": ("PrtSc", ""), "KC_SCROLLLOCK": ("ScrlLk", ""),
    "KC_PAUSE": ("Pause", ""),
    "KC_INSERT": ("Ins", ""), "KC_HOME": ("Home", ""), "KC_END": ("End", ""),
    "KC_PGUP": ("PgUp", ""), "KC_PGDOWN": ("PgDn", ""), "KC_DELETE": ("Del", ""),
    "KC_UP": ("\u2191", ""), "KC_DOWN": ("\u2193", ""),
    "KC_LEFT": ("\u2190", ""), "KC_RIGHT": ("\u2192", ""),
    "KC_SYSTEM_SLEEP": ("Sleep", ""), "KC_SYSTEM_WAKE": ("Wake", ""),
    "KC_SYSTEM_POWER": ("Power", ""),
    "KC_MEDIA_PLAY_PAUSE": ("\u23f8", ""), "KC_MEDIA_STOP": ("\u23f9", ""),
    "KC_MEDIA_NEXT_TRACK": ("\u23ed", ""), "KC_MEDIA_PREV_TRACK": ("\u23ee", ""),
    "KC_MEDIA_FAST_FORWARD": ("\u23e9", ""), "KC_MEDIA_REWIND": ("\u23ea", ""),
    "KC_AUDIO_MUTE": ("Mute", ""), "KC_AUDIO_VOL_UP": ("Vol+", ""),
    "KC_AUDIO_VOL_DOWN": ("Vol-", ""),
    "KC_MS_UP": ("Ms\u2191", ""), "KC_MS_DOWN": ("Ms\u2193", ""),
    "KC_MS_LEFT": ("Ms\u2190", ""), "KC_MS_RIGHT": ("Ms\u2192", ""),
    "KC_MS_BTN1": ("Ms Btn1", ""), "KC_MS_BTN2": ("Ms Btn2", ""),
    "KC_MS_WH_UP": ("Wheel\u2191", ""), "KC_MS_WH_DOWN": ("Wheel\u2193", ""),
}

FUNCTION_KEYS = {f"KC_F{n}": (f"F{n}", "") for n in range(1, 25)}

# numpad keys carry a small "Num" tag so they differ from the number row
NUMPAD = {f"KC_KP_{i}": (str(i), "Num") for i in range(10)}
NUMPAD.update({
    "KC_KP_SLASH": ("/", "Num"), "KC_KP_ASTERISK": ("*", "Num"),
    "KC_KP_MINUS": ("-", "Num"), "KC_KP_PLUS": ("+", "Num"),
    "KC_KP_ENTER": ("Enter", "Num"), "KC_KP_DOT": (".", "Num"),
    "KC_KP_EQUAL": ("=", "Num"), "KC_KP_COMMA": (",", "Num"),
    "KC_NUMLOCK": ("NumLock", ""),
})

MODIFIERS = {
    "KC_LCTRL": ("LCtrl", ""), "KC_LSHIFT": ("LShift", ""),
    "KC_LALT": ("LAlt", ""), "KC_LGUI": ("LGui", ""),
    "KC_RCTRL": ("RCtrl", ""), "KC_RSHIFT": ("RShift", ""),
    "KC_RALT": ("RAlt", ""), "KC_RGUI": ("RGui", ""),
}

RGB = {
    "RGB_TOG": ("Toggle", "RGB"), "RGB_MOD": ("Mode +", "RGB"),
    "RGB_RMOD": ("Mode -", "RGB"), "RGB_HUI": ("Hue +", "RGB"),
    "RGB_HUD": ("Hue -", "RGB"), "RGB_SAI": ("Sat +", "RGB"),
    "RGB_SAD": ("Sat -", "RGB"), "RGB_VAI": ("Bright +", "RGB"),
    "RGB_VAD": ("Bright -", "RGB"), "RGB_SPI": ("Speed +", "RGB"),
    "RGB_SPD": ("Speed -", "RGB"),
    "RGB_M_P": ("Plain", "RGB"), "RGB_M_B": ("Breathe", "RGB"),
    "RGB_M_R": ("Rainbow", "RGB"), "RGB_M_SW": ("Swirl", "RGB"),
    "RGB_M_SN": ("Snake", "RGB"), "RGB_M_K": ("Knight", "RGB"),
    "RGB_M_X": ("Xmas", "RGB"), "RGB_M_G": ("Gradient", "RGB"),
    "RGB_M_T": ("Test", "RGB"),
    "BL_TOGG": ("Toggle", "BL"), "BL_STEP": ("Cycle", "BL"),
    "BL_BRTG": ("Breathe", "BL"), "BL_ON": ("On", "BL"), "BL_OFF": ("Off", "BL"),
    "BL_UP": ("+", "BL"), "BL_DOWN": ("-", "BL"),
}

BOOT = {"QK_BOOTLOADER": ("Boot", ""), "QK_BOOT": ("Boot", ""),
        "EE_CLR": ("EE Reset", ""), "QK_CLEAR_EEPROM": ("EE Reset", ""),
        "DB_TOGG": ("Debug", ""), "QK_DEBUG_TOGGLE": ("Debug", ""),
        "QK_REPEAT_KEY": ("Repeat", ""), "QK_ALT_REPEAT_KEY": ("Alt Rep", ""),
        "QK_LAYER_LOCK": ("Lock", "")}

ALL = {}
for _table in (LETTERS, DIGITS, PUNCT, SPECIALS, FUNCTION_KEYS, NUMPAD,
               MODIFIERS, RGB, BOOT):
    ALL.update(_table)

BY_VALUE = {VALUES[name]: label for name, label in ALL.items() if name in VALUES}

# QMK mod bitmask -> the abbreviation Vial prints on a wrapped key
MOD_TAG = {
    0x01: "LCtl", 0x02: "LSft", 0x04: "LAlt", 0x08: "LGui",
    0x11: "RCtl", 0x12: "RSft", 0x14: "RAlt", 0x18: "RGui",
    0x03: "LCS", 0x05: "LCA", 0x09: "LCG", 0x06: "LSA", 0x0A: "LSG",
    0x0C: "LAG", 0x0B: "LCSG", 0x0D: "LCAG", 0x0E: "LSAG",
    0x07: "Meh", 0x0F: "Hyper",
    0x13: "RCS", 0x15: "RCA", 0x19: "RCG", 0x16: "RSA", 0x1A: "RSG",
    0x1C: "RAG", 0x1B: "RCSG", 0x1D: "RCAG", 0x1E: "RSAG",
}
MOD_SINGLE = {0x01: "LCtl", 0x02: "LSft", 0x04: "LAlt", 0x08: "LGui",
              0x10: "RCtl"}


def mod_tag(mask):
    mask &= 0x1F
    if mask in MOD_TAG:
        return MOD_TAG[mask]
    parts = [n for b, n in sorted(MOD_SINGLE.items()) if mask & b]
    return "+".join(parts) if parts else "{:#04x}".format(mask)


def fallback(value):
    """Label for a keycode that has no table entry: its name, prettified."""
    from .qmk_codes import QK_KB_0, QK_MACRO_0, to_vial_string
    if QK_KB_0 <= value < QK_KB_0 + 32:
        return "USER{:02d}".format(value - QK_KB_0)
    if QK_MACRO_0 <= value < QK_MACRO_0 + 32:
        return "M{}".format(value - QK_MACRO_0)
    name = to_vial_string(value)
    for prefix in ("KC_", "QK_"):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    return name
