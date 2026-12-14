"""Persistent settings stored in %APPDATA%/LayerHUD/settings.json."""

import json
import os

SCHEMA = 2

DEFAULTS = {
    "schema": SCHEMA,
    "json_path": "",          # Vial backup file
    "uid": 0,                 # matched keyboard uid
    "scale": 1.0,             # overlay zoom: 1.0 = 64 logical px per key unit
    "opacity": 1.0,            # 1.0 = fully opaque; less lets text behind show
    "click_through": False,
    "always_show": False,     # show even on the default layer
    "hidden": False,          # overlay disabled by user (then nothing is sent)
    "poll_ms": 60,            # ms between two matrix requests; the polls only
                              # watch the layer keys (normal keys come in
                              # through the passive listener), but a layer
                              # key tapped and released entirely between two
                              # polls (TG taps ~60 ms) is not seen, so this
                              # must stay well below a tap's duration
    "matrix_polling": False,  # poll the matrix over Vial raw HID (stock
                              # firmware); off = passive only: the layer comes
                              # from the F13-F20 signal keys a patched firmware
                              # holds while a layer is active, nothing is sent
    "pos": None,              # [x, y] saved window position
    "tapping_term": 0.0,      # ms; 0 = take it from the Vial backup/keyboard
    "live_keymap": False,     # show what the keyboard has, not the JSON file
    "sound": False,           # typing sound on every keypress; off by default
                              # because the listener hears every keyboard
    "sound_volume": 1.0,      # typing sound multiplier (1.0 = 100%)
}


class Settings:
    def __init__(self, path=None):
        if path is None:
            base = os.environ.get("APPDATA") or os.path.expanduser("~")
            self.path = os.path.join(base, "LayerHUD", "settings.json")
        else:
            self.path = path
        self.data = dict(DEFAULTS)
        self.scale_needs_migration = False   # stored zoom predates BASE_UNIT
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                stored = json.load(f)
            self.scale_needs_migration = (
                stored.get("schema", 1) < SCHEMA and "scale" in stored)
            self.data.update({k: stored[k] for k in DEFAULTS if k in stored})
        except (OSError, ValueError, AttributeError):
            pass

    def migrate_scale(self, old_unit_px):
        """Versions before schema 2 sized the overlay relative to the screen
        width. Convert once so the overlay keeps the size the user had."""
        if not self.scale_needs_migration:
            return
        self.scale_needs_migration = False
        try:
            from .overlay import BASE_UNIT
            scale = float(self.data.get("scale", 1.0))
            self.data["scale"] = round(max(0.2, min(4.0, old_unit_px * scale
                                                    / BASE_UNIT)), 2)
        except (TypeError, ValueError, ImportError):
            self.data["scale"] = 1.0
        self.data["schema"] = SCHEMA
        self.save()

    def save(self):
        try:
            folder = os.path.dirname(self.path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=1, ensure_ascii=False)
        except OSError:
            pass

    def get(self, key, _default=None):
        return self.data.get(key, DEFAULTS.get(key, _default))

    def set(self, key, value):
        self.data[key] = value
        self.save()

    def update(self, values):
        self.data.update({k: v for k, v in values.items() if k in DEFAULTS})
        self.save()

    def cache_dir(self):
        d = os.path.join(os.path.dirname(self.path), "cache")
        os.makedirs(d, exist_ok=True)
        return d
