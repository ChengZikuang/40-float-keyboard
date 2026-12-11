"""Simulate QMK layer switching from physical matrix press/release events.

The firmware never reports its layer state to the host, so we replay the same
rules (MO/LM/LT/TG/TO/TT/DF/OSL) from the observed matrix presses and resolve
each physical position against the active layers, KC_TRNS falling through.

Tap-hold (LT) follows current QMK defaults: the key is *pending* when it goes
down. It becomes a hold - the layer turns on - as soon as another key is
pressed (IGNORE_MOD_TAP_INTERRUPT behaviour) or once the tapping term has
elapsed; a quick tap never shows the layer.
"""

import time


def _now():
    return time.perf_counter() * 1000.0


class _Press:
    __slots__ = ("t", "key", "had_company", "one_shot_pending")

    def __init__(self, t, key):
        self.t = t
        self.key = key
        self.had_company = False       # another key went down while held
        self.one_shot_pending = False  # release clears one-shot layers


class LayerEngine:
    ONE_SHOT_TIMEOUT = 5000.0   # ms
    TAP_FLASH_MS = 350.0        # LT quick-tap highlight duration

    def __init__(self, keymap, tapping_term=200.0, clock=_now,
                 tapping_toggle=5):
        self.keymap = keymap
        self.tapping_term = float(tapping_term or 200.0)
        self.tapping_toggle = max(1, int(tapping_toggle or 5))
        self.clock = clock
        self.default_layer = 0
        self.momentary = set()
        self.toggled = set()
        self.one_shot = set()
        self.one_shot_deadline = 0.0
        self.pressed = {}          # (r, c) -> _Press
        self.pending = {}          # (r, c) -> _Press of an undecided LT
        self.tap_flash = {}        # (r, c) -> deadline
        self.holding = {}          # (r, c) -> Key that keeps a layer on
        self._tt_count = 0
        self._tt_last = float("-inf")

    # -------------------------------------------------------------- state
    def reset(self):
        self.default_layer = 0
        self.momentary.clear()
        self.toggled.clear()
        self.one_shot.clear()
        self.pressed.clear()
        self.pending.clear()
        self.tap_flash.clear()
        self.holding.clear()
        self._tt_count = 0
        self._tt_last = float("-inf")

    def active_layers(self):
        return self.momentary | self.toggled | self.one_shot

    def effective_layer(self):
        return max(self.active_layers() | {self.default_layer})

    def layer_sources(self, layer):
        """Keycode texts (e.g. 'MO(4)') that currently keep `layer` on."""
        return sorted(key.code for key in self.holding.values()
                      if key.layer_arg == layer)

    def source_keys(self, layer):
        """{(r, c): Key} of the keys that currently keep `layer` on."""
        return {pos: key for pos, key in self.holding.items()
                if key.layer_arg == layer}

    # ------------------------------------------------------------- lookup
    def resolve(self, row, col, top=None):
        """Top-most non-transparent key at a position, scanning downwards."""
        if top is None:
            top = self.effective_layer()
        return self.keymap.resolve(top, row, col)

    # ------------------------------------------------------------- events
    def _settle_hold(self, pos):
        """An undecided tap-hold key becomes a hold (layer turns on)."""
        press = self.pending.pop(pos)
        layer = press.key.layer_arg
        self.momentary.add(layer)
        self.holding[pos] = press.key

    def on_press(self, row, col):
        now = self.clock()
        for p in self.pressed.values():
            p.had_company = True
        # another key going down makes every pending tap-hold key a hold
        for pos in list(self.pending):
            self._settle_hold(pos)
        pos = (row, col)
        key = self.resolve(row, col)
        press = _Press(now, key)
        self.pressed[pos] = press

        if self.one_shot and not key.is_layer_hold:
            press.one_shot_pending = True

        kind = key.kind
        layer = key.layer_arg
        if kind in ("MO", "LM", "TT"):
            self.momentary.add(layer)
            self.holding[pos] = key
            if kind == "TT":
                if now - self._tt_last < self.tapping_term:
                    self._tt_count += 1
                else:
                    self._tt_count = 1
                self._tt_last = now
                if self._tt_count >= self.tapping_toggle:
                    self._tt_count = 0
                    if layer in self.toggled:
                        self.toggled.discard(layer)
                    else:
                        self.toggled.add(layer)
        elif kind == "LT":
            self.pending[pos] = press
        elif kind == "TG":
            if layer in self.toggled:
                self.toggled.discard(layer)
                self.holding.pop(pos, None)
            else:
                self.toggled.add(layer)
                self.holding[pos] = key
        elif kind == "TO":
            self.toggled = {layer}
            self.momentary.clear()
            self.one_shot.clear()
            self.holding = {pos: key}
        elif kind == "DF":
            self.default_layer = layer
            self.momentary.clear()
            self.toggled.clear()
            self.one_shot.clear()
            self.holding.clear()
        elif kind == "OSL":
            self.one_shot.add(layer)
            self.one_shot_deadline = now + self.ONE_SHOT_TIMEOUT
            self.holding[pos] = key
        return self.changed_signature()

    def on_release(self, row, col):
        pos = (row, col)
        press = self.pressed.pop(pos, None)
        if press is None:
            return None
        now = self.clock()
        key = press.key
        quick = (now - press.t) < self.tapping_term and not press.had_company
        kind = key.kind
        layer = key.layer_arg

        if kind == "MO" or kind == "LM":
            self.momentary.discard(layer)
            self.holding.pop(pos, None)
        elif kind == "TT":
            self.momentary.discard(layer)
            if layer not in self.toggled:      # not locked on by repeated taps
                self.holding.pop(pos, None)
        elif kind == "LT":
            if pos in self.pending:           # released before it was decided
                self.pending.pop(pos)
                if quick and key.base not in (0, 1):
                    self.tap_flash[pos] = now + self.TAP_FLASH_MS
            else:                             # was a hold
                self.momentary.discard(layer)
                self.holding.pop(pos, None)
        elif kind == "OSL":
            if not quick:
                self.one_shot.discard(layer)
                self.holding.pop(pos, None)

        if press.one_shot_pending:
            self.one_shot.clear()
            self._prune_holding()
        return self.changed_signature()

    def _prune_holding(self):
        """Drop sources of layers that are no longer on."""
        kept = self.momentary | self.toggled | self.one_shot
        self.holding = {p: k for p, k in self.holding.items()
                        if k.layer_arg in kept}

    def process(self):
        """Expire timers: pending tap-holds, one-shot layers, tap flashes."""
        now = self.clock()
        for pos in list(self.pending):
            if now - self.pending[pos].t >= self.tapping_term:
                self._settle_hold(pos)
        if self.one_shot and now >= self.one_shot_deadline:
            self.one_shot.clear()
            self._prune_holding()
        if self.tap_flash:
            self.tap_flash = {p: dl for p, dl in self.tap_flash.items()
                              if now < dl}
        return self.changed_signature()

    # ------------------------------------------------------------ visuals
    def pressed_positions(self):
        return set(self.pressed.keys())

    def flash_positions(self):
        return set(self.tap_flash.keys())

    def changed_signature(self):
        """Cheap change detector so the worker only emits on real changes."""
        return (self.effective_layer(), self.default_layer,
                frozenset(self.pressed.keys()),
                frozenset(self.tap_flash.keys()),
                frozenset((k.layer_arg, k.code)
                          for k in self.holding.values()),
                frozenset(self.toggled),
                frozenset(self.holding.items()))
