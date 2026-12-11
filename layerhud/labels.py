"""Keycap label computation: keycode Key -> (main_label, top_label)."""

from . import labels_data
from .labels_data import mod_tag
from .qmk_codes import KC_NO, KC_TRNS

LEFT_SHIFT, RIGHT_SHIFT = 0x02, 0x12


def base_labels(value, custom=None):
    """(main, top) for a basic keycode value."""
    if value is None:
        return "", ""
    label = labels_data.BY_VALUE.get(value)
    if label is not None:
        return label
    if custom and value in custom:
        return custom[value], ""
    return labels_data.fallback(value), ""


def key_labels(key, custom=None):
    """Return (main, top) labels for a resolved Key.

    main   - centred label on the cap ("" for empty caps)
    top    - small label in the cap's top-left corner ("" if none)
    custom - {keycode: name} of the keyboard's custom keycodes (USERnn)
    """
    if key is None or not key.valid:
        return None, None
    if key.value is None:                # text the parser did not understand
        return key.code, ""
    if key.value in (KC_NO, KC_TRNS):
        return "", ""

    kind = key.kind
    if kind == "LT":
        main, _ = base_labels(key.base, custom)
        tag = "LT {}".format(key.layer_arg)
        return (main or tag), tag
    if kind in ("MO", "LM", "TG", "TO", "TT", "DF", "OSL"):
        return "{}({})".format(kind, key.layer_arg), ""
    if kind in ("MODS", "MT", "OSM"):
        if kind == "OSM":
            return "OSM", mod_tag(key.mods)
        main, top = base_labels(key.base, custom)
        if not main:
            main = labels_data.fallback(key.base)
        tag = mod_tag(key.mods) + ("_T" if kind == "MT" else "")
        if kind == "MODS" and key.mods in (LEFT_SHIFT, RIGHT_SHIFT) and top:
            return top, tag               # a shifted key types its top glyph
        return main, tag
    return base_labels(key.value, custom)
