"""Application assembly: wiring keymap / engine / worker / overlay / tray.

Also provides modes that need no keyboard, used for testing:
  --screenshot FILE --layer N [--pressed r:c,...]  render once offscreen
  --demo            scripted press cycle in a real window (no device)
"""

import json
import os
import sys
import threading
from datetime import datetime

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication, QDialog

from . import keyboard_def
from .device_worker import _LOG_LOCK, _LOG_MAX_BYTES
from .key_listener import RawKeyListener
from .keymap import Keymap, diff_keymaps
from .labels import key_labels
from .layer_engine import LayerEngine
from .overlay import GAP, Overlay
from .qmk_codes import describe
from .settings import Settings
from .settings_dialog import SettingsDialog
from .sound import KeySounds
from .tray import Tray

STATE_LOCKED = "locked"
STATE_UNLOCKING = "unlocking"
STATE_READY = "ready"
STATE_SLEEP = "sleep"
STATE_DISCONNECTED = "disconnected"
STATE_PASSIVE = "passive"          # no device connection; layers from signal keys

# Layer signal keys: a patched firmware holds KC_F13..KC_F20 while layer
# 2..9 is active (one key per layer, highest active layer wins). Everything
# passive - layer switching, title, highlight - is derived from these; the
# layer-key positions to highlight are looked up in the keymap on display.
SENTINEL_BASE_KC = 0x68            # KC_F13
SENTINEL_BASE_LAYER = 2
SENTINEL_COUNT = 8                 # F13..F20 -> layers 2..9

# Per-keystroke trace logging is off by default (it logs every key the
# user presses); set LAYERHUD_KEYTRACE=1 to enable it while debugging.
_KEYTRACE = bool(os.environ.get("LAYERHUD_KEYTRACE"))


def _mods_to5(mods):
    """QMK 8-bit modifier bitmask -> the 5-bit form used in keycodes
    (L: 0x01/02/04/08; R: LR flag 0x10 plus the type bit)."""
    out = 0
    for lbit, t in ((0x01, 0x01), (0x02, 0x02), (0x04, 0x04), (0x08, 0x08)):
        if mods & lbit:
            out |= t
    for rbit, t in ((0x10, 0x01), (0x20, 0x02), (0x40, 0x04), (0x80, 0x08)):
        if mods & rbit:
            out |= 0x10 | t
    return out & 0x1F


def load_keymap(path):
    """(Keymap, raw json) of a Vial backup file."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or "layout" not in data:
        raise ValueError("文件缺少 layout 字段，请确认是 Vial 备份 JSON")
    return Keymap.from_backup(data), data


def cached_definition(cache_dir, uid):
    path = os.path.join(cache_dir, f"def_{uid}.json")
    if not uid or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def layer_label(keymap, layer, row, col, custom=None, sources=None):
    """(main, top, transparent, empty) for one position of one layer.

    A key that is currently holding the shown layer keeps its own label
    (e.g. "MO(4)") instead of whatever the layer has at that position.
    """
    if sources and (row, col) in sources:
        main, top = key_labels(sources[(row, col)], custom)
        return (main, top, False, False)
    top_key = keymap.key_at(layer, row, col)
    if not top_key.valid:
        return ("", "", False, True)
    key = keymap.resolve(layer, row, col)
    transparent = top_key.transparent
    if key is None:                       # transparent all the way down
        return ("\u25bd", "", True, False)
    main, top = key_labels(key, custom)
    return (main or "", top or "", transparent, key.is_empty)


class Controller(QObject):
    """Glue between worker thread signals and the overlay."""

    def __init__(self, app, settings, keymap, engine, overlay, tray,
                 sounds=None):
        super().__init__()
        self.app = app
        self.settings = settings
        self.keymap = keymap          # the keymap on display
        self.file_keymap = keymap     # loaded from the JSON backup
        self.live_keymap = None       # read from the keyboard
        self.engine = engine
        self.overlay = overlay
        self.tray = tray
        self.worker = None
        self.make_worker = None       # factory for the polling thread; run() injects it
        self.sounds = sounds if sounds is not None else KeySounds()
        self.definition = None        # keyboard definition json
        self.device_geometry = None   # BoardGeometry from the definition
        self.board = None
        self.source_keys = {}
        self.live_term = None         # tapping term reported by the keyboard
        self._sources = None
        self._locked_hinted = False   # one balloon per lock episode
        self._listener = None         # RawKeyListener, set by run()
        self._passive_pressed = set()  # positions from the key listener
        self._sentinels = set()       # signal keycodes (F13..F20) currently held
        self._sentinel_visual = None  # last (layer, sources) shown for them
        self._file_uid = keymap.uid if keymap is not None else 0
        self._engine_pressed = frozenset()   # layer keys the polls reported
        self._vis = None              # last worker visual, for re-rendering
        self._dismissed = False      # closed with the X button for this state
        self.log_path = os.path.join(
            os.path.dirname(settings.path) or os.path.curdir, "layerhud.log")

        overlay.hide_requested.connect(self._user_hide)
        overlay.settings_requested.connect(self.open_settings)
        overlay.moved_by_user.connect(self._save_pos)
        overlay.unlock_requested.connect(self.request_unlock)

    def _keylog(self, msg, force=False):
        """One line per passive key event, same file as the worker log.
        Diagnosing "the highlight does not match the key I pressed" needs
        the raw keycode Windows actually delivered, not just the visible
        outcome - a wrong or missing highlight is otherwise invisible.
        Sound enable/disable is always logged (force) - the tray balloon
        is gone in seconds, the failure is not reproducible afterwards."""
        if not force and not _KEYTRACE:
            return
        now = datetime.now()
        line = f"{now:%Y-%m-%d %H:%M:%S}.{now.microsecond // 1000:03d} {msg}"
        with _LOG_LOCK:
            try:
                try:
                    if os.path.getsize(self.log_path) > _LOG_MAX_BYTES:
                        os.replace(self.log_path, self.log_path + ".old")
                except OSError:
                    pass
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    # --------------------------------------------------------- overlays
    def label_lookup(self, row, col):
        return layer_label(self.keymap, self.overlay.layer_no, row, col,
                           self.keymap.custom_names, self.source_keys)

    def refresh_board(self, geometry=None):
        if geometry is not None:
            self.device_geometry = geometry \
                if geometry.source == "device" else None
        board = self.device_geometry or keyboard_def.grid_fallback(self.keymap)
        if board is not self.board:
            self.board = board
            self.overlay.set_board(board, self.label_lookup)
        else:
            self.overlay.labels = {key.pos: self.label_lookup(key.row, key.col)
                                   for key in board.keys}
            self.overlay.update()

    def set_layer(self, layer, sources=()):
        if layer != self.overlay.layer_no:
            self._dismissed = False
            self._passive_pressed.clear()   # re-map on the new layer
        default = self.engine.default_layer
        title = f"Layer {layer}" if layer != default else "LayerHUD"
        if sources:
            title += "  \u00b7  " + " + ".join(sources)
        self.overlay.set_layer_content(layer, title)
        self.refresh_board()
        self.sync_visibility()

    def sync_visibility(self):
        """The overlay is up while a non-default layer is active, or always
        when the user asked for that - unless the user switched it off or
        just closed it for the current state."""
        if self.settings.get("hidden") or self._dismissed:
            return
        if self.overlay.layer_no != self.engine.default_layer or \
                self.settings.get("always_show"):
            self.overlay.cancel_hide()
        else:
            self.overlay.request_hide()

    def set_visual(self, layer, pressed, flashes, sources, toggled,
                   source_keys):
        # layer keys produce no USB event, so their strike sound comes from
        # the poll edge (the passive path covers every key Windows sees)
        pressed_set = frozenset(pressed)
        if pressed_set - self._engine_pressed:
            self.sounds.play_layer_key()
        self._engine_pressed = pressed_set
        self._vis = (layer, pressed_set, frozenset(flashes),
                     list(sources), bool(toggled), dict(source_keys or {}))
        self.overlay.set_visuals(pressed | self._passive_pressed, flashes)
        sources = list(sources)
        if layer != self.overlay.layer_no or sources != self._sources or \
                set(source_keys or ()) != set(self.source_keys):
            self.source_keys = dict(source_keys or {})
            self._sources = sources
            self.set_layer(layer, sources)

    # ----------------------------------------------------------- worker
    def attach_worker(self, worker):
        self.worker = worker
        worker.engine = self.engine
        worker.sigState.connect(self.on_state)
        worker.sigVisual.connect(self.set_visual)
        worker.sigHint.connect(self.on_hint)
        worker.sigLive.connect(self.on_live)
        self.push_config()
        worker.start()

    def detach_worker(self):
        """Stop and forget the polling thread (back to passive-only)."""
        worker, self.worker = self.worker, None
        if worker is None:
            return
        worker.stop()
        worker.wait(2000)
        self.engine.reset()           # polls may have left keys "held"
        self._vis = None
        self._sources = None
        self._engine_pressed = frozenset()
        self.source_keys = {}
        self.tray.set_note("")
        self.tray.set_state(STATE_PASSIVE)
        self.set_layer(self.engine.default_layer)

    def set_matrix_polling(self, on):
        """Tray switch between the two modes. They never mix: passive mode
        listens to the keys Windows receives and sends nothing; matrix
        polling reads everything (layers and highlights) from the keyboard
        and keeps the listener off."""
        on = bool(on)
        was_polling = self.worker is not None
        self.settings.set("matrix_polling", on)
        self.tray.set_polling(on)
        self.tray.set_device_actions_enabled(on)
        self.tray.set_sound_enabled(not on)    # the sound needs the listener
        self._sentinels.clear()           # the layer source changes wholesale
        if on and self.worker is None and self.make_worker is not None:
            self.attach_worker(self.make_worker())
        elif not on and self.worker is not None:
            self.detach_worker()
        if self.worker is None:
            self.tray.set_state(STATE_PASSIVE)
            self.start_listener()         # idempotent; covers startup too
        if was_polling != on:
            # whatever the other source had highlighted is gone with it
            self._passive_pressed.clear()
            self._engine_pressed = frozenset()
            self._sentinel_visual = None
            if on:
                self._stop_listener()
            self.overlay.set_visuals(frozenset(), frozenset())

    def push_config(self):
        """Hand the worker the keymap on display plus the tap-hold timing."""
        override = float(self.settings.get("tapping_term") or 0)
        # the keyboard itself knows best; the backup file comes next
        term = override or self.live_term or \
            self.keymap.setting("7", 200) or 200
        toggle = self.keymap.setting("20", 5) or 5
        if self.worker is not None:
            self.worker.configure(self.keymap, term, toggle)
        else:
            self.engine.keymap = self.keymap
            self.engine.tapping_term = float(term)
            self.engine.tapping_toggle = int(toggle)

    def on_state(self, code, payload):
        self.tray.set_state(code, payload)
        if code == STATE_LOCKED:
            # Left alone until the user asks: the overlay only points at the
            # keys, nothing is sent. A click starts the countdown.
            if not self._locked_hinted:
                self._locked_hinted = True
                self.tray.hint(self._locked_text(
                    payload.get("keys", ()), payload.get("in_progress")))
            self._show_unlock_screen(payload, running=False)
        elif code == STATE_UNLOCKING:
            keys = set(payload.get("keys", ()))
            counter = payload.get("counter")
            progress = max(0.0, min(1.0, (50 - counter) / 50.0)) \
                if counter is not None else 0.0
            self.overlay.set_unlock(True, keys, progress, running=True)
            if not self.settings.get("hidden") and not self._dismissed:
                self.overlay.cancel_hide()
        elif code == STATE_SLEEP:
            # overlay switched off: the worker sends nothing until it is on
            self.overlay.set_unlock(False)
            self._show_base_layer()
        elif code == STATE_READY:
            self.overlay.set_unlock(False)
            self._locked_hinted = False
            self._dismissed = False
            self.apply_definition(payload.get("definition"),
                                  payload.get("geometry"))
            self.sync_visibility()
        elif code == STATE_DISCONNECTED:
            # The keyboard is gone or was never there. Nothing is retried by
            # itself; "连接键盘" in the tray asks for one more attempt.
            self.overlay.set_unlock(False)
            self._show_base_layer()
            if payload.get("reason") not in (None, "not found", "stopped"):
                self.tray.hint("键盘连接已断开。重新连接请点托盘菜单“连接键盘”。")

    def _show_unlock_screen(self, payload, running):
        self.overlay.set_unlock(True, set(payload.get("keys", ())), 0.0,
                                running=running)
        if not self.settings.get("hidden") and not self._dismissed:
            self.overlay.cancel_hide()

    def reconnect(self):
        """Tray action: look for the keyboard once more and connect."""
        if self.worker is not None:
            self.worker.reconnect()

    def request_unlock(self):
        """Overlay click or tray action: run the unlock countdown."""
        if self.worker is not None:
            self.worker.request_unlock()

    # -------------------------------------------------- layer signal keys
    def _layer_holders(self, layer):
        """Positions of the layer keys that activate `layer`, from the
        keymap on display (default layer). The highlight shows the user
        which physical key is keeping this layer up."""
        holders = {}
        if not (0 <= layer < self.keymap.layer_count):
            return holders
        for r in range(self.keymap.rows):
            for c in range(self.keymap.cols):
                key = self.keymap.key_at(0, r, c)
                if key.layer_kind is not None and key.layer_arg == layer:
                    holders[(r, c)] = key
        return holders

    def _sentinel_layer(self):
        """Highest layer whose signal key is currently held (None: none)."""
        layers = [(kc - SENTINEL_BASE_KC) + SENTINEL_BASE_LAYER
                  for kc in self._sentinels]
        layers = [l for l in layers if 0 <= l < self.keymap.layer_count]
        return max(layers) if layers else None

    def _apply_sentinels(self, reset=False):
        """Derive layer, highlight and title from the held signal keys and
        run them through set_visual - same path the polls use, so the
        layer-key sound, title and visibility behave identically. The layer
        keys pointing at the layer are shown pressed (the polls get that
        from the matrix; here the signal key is the evidence)."""
        if reset:
            self._sentinel_visual = None
        if self.worker is not None:
            return                          # polls own the layers while on
        layer = self._sentinel_layer()
        if layer is None:
            if self._sentinel_visual is None:
                return                      # nothing was shown; stay quiet
            self._sentinel_visual = None
            self._vis = None                # no stale pressed set downstream
            self._engine_pressed = frozenset()
            self.overlay.set_visuals(frozenset(self._passive_pressed),
                                     frozenset())
            if self.overlay.layer_no != self.engine.default_layer:
                self.set_layer(self.engine.default_layer)
            return
        holders = self._layer_holders(layer)
        sources = sorted({key.code for key in holders.values()})
        if self._sentinel_visual == (layer, sources):
            return                          # keymap reload produced the same view
        self._sentinel_visual = (layer, sources)
        self.set_visual(layer, frozenset(holders), frozenset(),
                        sources, False, holders)

    def _sentinel_for(self, kc):
        """The signal-key layer for a keycode, or None."""
        offset = kc - SENTINEL_BASE_KC
        if not (0 <= offset < SENTINEL_COUNT):
            return None
        layer = offset + SENTINEL_BASE_LAYER
        return layer if 0 <= layer < self.keymap.layer_count else None

    # ------------------------------------------------------ passive keys
    def start_listener(self):
        """Listen for the keys the keyboard sends to Windows (read-only).
        The passive mode's only source; may be called again after
        _stop_listener() - a stopped listener thread cannot be reused."""
        if self._listener is not None and self._listener.isRunning():
            return
        self._listener = RawKeyListener()
        self._listener.sigKey.connect(self.on_passive_key)
        self._listener.sigFailed.connect(
            lambda reason: self.tray.hint(
                f"被动按键监听启动失败（{reason}），普通按键不会高亮。"
                f"请把 layerhud.log 发给开发者"))
        self._listener.start()

    def _stop_listener(self):
        listener, self._listener = self._listener, None
        if listener is not None:
            listener.stop()
            listener.wait(1000)

    def on_passive_key(self, kc, mods, mods_phys, down,
                       make_code=0, flags=0):
        """A key the keyboard sent to Windows (any keyboard, no polling).

        Passive mode only. Maps the keycode back to a matrix position on
        the layer being shown and highlights it. A layer signal key (held by
        the firmware while its layer is active) switches the layer instead.
        Modifier key events (0xE0-0xE7) highlight their cap like any other
        key - but only physical ones: a modifier the firmware holds without
        a key event (a tap-hold's shift) sends nothing here.

        A keycode that matches nothing on the shown layer is looked up on
        the other layers and highlighted where exactly one layer explains
        it (e.g. a key of layer 1, which has no signal key of its own).
        Candidates are filtered by the physical modifiers (`mods_phys`): a
        plain key cannot have produced a report whose shift nobody pressed,
        so it cannot mask the modded key that did.
        """
        if self.keymap is None or self.worker is not None or \
                not (0x04 <= kc <= 0x73 or 0xE0 <= kc <= 0xE7):
            return                      # polling mode: the matrix is the source
        # a layer signal key switches the layer and is not typing: no
        # strike sound, no keycap highlight. (This path only runs in the
        # passive mode - matrix polling keeps the listener off.)
        offset = kc - SENTINEL_BASE_KC
        if 0 <= offset < SENTINEL_COUNT:
            if down:
                self._sentinels.add(kc)
            else:
                self._sentinels.discard(kc)
            self._apply_sentinels()
            return
        if down:
            self.sounds.play_keycode(kc)
        m5 = _mods_to5(mods)
        pos = self.keymap.find_position(self.overlay.layer_no, kc, m5)
        how = "direct"
        if pos is None:
            phys = _mods_to5(mods_phys)
            matches = []
            for layer in range(self.keymap.layer_count):
                found = self.keymap.find_position(layer, kc, m5, phys)
                if found is not None:
                    matches.append((layer, found))
            if len(matches) == 1:
                layer, pos = matches[0]
                how = f"inferred L{layer}"
        if _KEYTRACE:
            tail = (f"-> [{pos[0]},{pos[1]}] {how}" if pos is not None
                    else "-> no match")
            self._keylog(f"passive kc={kc:#04x} rep={mods:#04x} "
                         f"phys={mods_phys:#04x} {'dn' if down else 'up'} "
                         f"mk={make_code:#04x} fl={flags:#04x} "
                         f"L{self.overlay.layer_no} {tail}")
        if pos is None:
            return
        if down:
            self._passive_pressed.add(pos)
        else:
            self._passive_pressed.discard(pos)
        if self._vis is None:
            self.overlay.set_visuals(frozenset(self._passive_pressed),
                                     frozenset())
            return
        layer, pressed, flashes, sources, toggled, source_keys = self._vis
        self.overlay.set_visuals(pressed | self._passive_pressed, flashes)

    def _show_base_layer(self):
        """Nothing is being read: back to the default layer's keycaps."""
        self.source_keys = {}
        default = self.engine.default_layer
        self.overlay.set_layer_content(default, "LayerHUD")
        self.refresh_board()
        self.sync_visibility()

    def _locked_text(self, keys, in_progress=False):
        names = []
        for row, col in sorted(keys):
            main, _ = key_labels(self.keymap.key_at(0, row, col),
                                 self.keymap.custom_names)
            names.append(main or f"[{row},{col}]")
        combo = " + ".join(names) if names else "指定的组合键"
        if in_progress:
            return (f"键盘停在“解锁进行中”状态，Vial 可能连不上。点一下浮窗，"
                    f"按住 {combo} 约 5 秒完成解锁；或者给键盘断电重插")
        return (f"键盘处于锁定状态。点一下浮窗开始解锁（按住 {combo} 约 5 秒），"
                f"或者在 Vial 里解锁后点托盘菜单“连接键盘”")

    def on_hint(self, code):
        self.tray.hint({
            "no_interface": "未检测到 Vial 键盘。连上键盘后点托盘菜单“连接键盘”",
            "no_device": "只检测到 2.4G 接收器。无线模式下读不到层状态，"
                         "请改用有线 USB 连接键盘，再点托盘菜单“连接键盘”",
            "no_reply": "键盘没有应答。稍后点托盘菜单“连接键盘”重试",
        }.get(code, code))

    def on_live(self, info):
        live = info.get("keymap")
        self.live_term = info.get("tapping_term") or None
        if live is not None:
            if self.definition is not None:
                live.set_custom_names(self.definition.get("customKeycodes"))
            self.live_keymap = live
            if self.settings.get("live_keymap"):
                self.use_keymap(live)
            else:
                self._check_mismatch(live)
        self.push_config()

    def _check_mismatch(self, live):
        """Warn when the backup file no longer matches the keyboard."""
        note = ""
        if self.file_keymap.uid and live.uid and self.file_keymap.uid != live.uid:
            note = "键位文件不是这台键盘的备份"
        diffs = diff_keymaps(self.file_keymap, live)
        if diffs:
            layer, row, col, va, vb = diffs[0]
            note = f"键位文件与键盘有 {len(diffs)} 处不一致"
            self.tray.hint(
                f"键位文件与键盘实际键位有 {len(diffs)} 处不同，悬浮显示可能与"
                f"实际不符。\n例如第 {layer} 层 [{row},{col}]：文件 "
                f"{describe(va)}，键盘 {describe(vb)}。\n请在 Vial 里重新"
                f"导出备份，或开启「直接读取键盘键位」。")
        self.tray.set_note(note)

    def apply_definition(self, definition, geometry=None):
        """The keyboard definition became known (from the device or its
        cache): custom keycode names and the real key widths."""
        if definition is not None:
            self._apply_definition(definition)
        if geometry is not None:
            self.refresh_board(geometry)

    def _apply_definition(self, definition):
        self.definition = definition
        custom = definition.get("customKeycodes") if \
            isinstance(definition, dict) else None
        for km in (self.keymap, self.file_keymap, self.live_keymap):
            if km is not None:
                km.set_custom_names(custom)
        self.refresh_board()

    # ----------------------------------------------------------- keymaps
    def use_keymap(self, keymap):
        """Show another keymap (reloaded file, or the keyboard's live one)."""
        if self.worker is None and keymap.uid != self._file_uid:
            # another keyboard's file: the whole device context (cached
            # definition, key widths, custom names) belongs to it, and
            # passive mode has no device to correct any of that - a fresh
            # start applies it cleanly
            self.tray.hint("键位文件属于另一块键盘，LayerHUD 即将退出，"
                           "请重新打开以加载新文件")
            QTimer.singleShot(0, self.app.quit)
            return
        self.keymap = keymap
        self.source_keys = {}
        self.board = None
        self.push_config()
        if self.worker is None:
            # same keyboard, new layout: its cached device definition
            # (real key widths, custom names) if we have one, grid otherwise
            definition = cached_definition(self.settings.cache_dir(),
                                           keymap.uid)
            if definition is not None:
                self._apply_definition(definition)
            else:
                self.definition = None
                self.device_geometry = None
                self.refresh_board()
        self.set_layer(self.engine.effective_layer())
        self._apply_sentinels(reset=True)   # retitle for the new file

    def reload_keymap(self, path=None, auto=False):
        """Load the backup file; the previous keymap stays if it fails."""
        path = path or self.settings.get("json_path")
        try:
            keymap, _ = load_keymap(path)
        except (OSError, ValueError, KeyError, TypeError) as e:
            self.tray.hint(f"键位文件加载失败：{e}")
            return False
        self.file_keymap = keymap
        if self.definition is not None:
            keymap.set_custom_names(self.definition.get("customKeycodes"))
        if keymap.unparsed:
            shown = ", ".join(code for *_, code in keymap.unparsed[:5])
            self.tray.hint(f"有 {len(keymap.unparsed)} 个键码无法识别：{shown}")
        if not self.settings.get("live_keymap"):
            self.use_keymap(keymap)
            self.tray.set_note("")
        if auto:
            self.tray.hint("键位文件已更新，已自动重新载入")
        return True

    def set_live_mode(self, on):
        """on: show what the keyboard reports; off: show the backup file."""
        self.settings.set("live_keymap", bool(on))
        self.tray.set_live(bool(on))
        if on and self.live_keymap is not None:
            self.use_keymap(self.live_keymap)
        elif not on:
            self.use_keymap(self.file_keymap)
        self.tray.set_note("")

    # ------------------------------------------------------------- sound
    def toggle_sound(self, on):
        """Tray toggle: enable the typing sound, or switch it off."""
        if bool(on):
            error = self.sounds.set_enabled(True)
            if error is not None:
                self._keylog(f"sound enable failed: {error}", force=True)
                self.tray.hint(f"按键音效无法开启：{error}")
                self.tray.set_sound(False)
                self.settings.set("sound", False)
                return
            self._keylog("sound enabled", force=True)
            self.settings.set("sound", True)
        else:
            self.sounds.set_enabled(False)
            self.settings.set("sound", False)
            self._keylog("sound disabled", force=True)

    def apply_sound_settings(self):
        """(Re)apply the persisted sound switch and volume."""
        self.sounds.set_volume(float(self.settings.get("sound_volume") or 1.0))
        self.toggle_sound(bool(self.settings.get("sound")))

    # ----------------------------------------------------------- actions
    def _user_hide(self):
        """Close button: hide for what is on show right now. The overlay
        returns with the next layer change; the tray's "显示悬浮键盘" is
        the switch that keeps it off for good."""
        self._dismissed = True
        self.overlay.hide()

    def toggle_shown(self, shown):
        self.settings.set("hidden", not shown)
        self.tray.set_shown(shown)
        if shown:
            self._dismissed = False
            self.overlay.cancel_hide()
        else:
            self.overlay.hide()

    def toggle_click_through(self, on):
        self.overlay.set_click_through(bool(on))

    def toggle_always_show(self, on):
        self.settings.set("always_show", bool(on))
        if on:
            self._dismissed = False
        self.sync_visibility()

    def _save_pos(self, x, y):
        self.settings.set("pos", [int(x), int(y)])

    def open_settings(self):
        dlg = SettingsDialog(self.settings)
        if dlg.exec() != QDialog.Accepted:
            return
        if dlg.reset_position:
            self.settings.set("pos", None)
            self.overlay.reset_position()
        self.overlay.reflow()
        self.set_live_mode(self.settings.get("live_keymap"))
        self.push_config()
        self.sync_visibility()
        self.apply_sound_settings()

    def shutdown(self):
        if self.worker is not None:
            self.worker.stop()
            self.worker.wait(2000)
        self._stop_listener()
        self.sounds.close()

    def quit(self):
        """Exit from the tray menu or from the overlay's right-click menu."""
        self.shutdown()
        self.app.quit()


class HeadlessHarness:
    """Offscreen rendering for screenshots and CI-ish checks."""

    @staticmethod
    def screenshot(out_path, keymap, layer=0, pressed_spec="", title=None,
                   geometry=None, settings=None, sources=None):
        settings = settings or Settings(os.devnull)
        overlay = Overlay(settings)
        if geometry is None:
            geometry = keyboard_def.grid_fallback(keymap)
        overlay.set_board(geometry, lambda r, c: layer_label(
            keymap, layer, r, c, keymap.custom_names, sources))
        overlay.set_layer_content(layer, title or f"Layer {layer}")
        pressed = frozenset()
        if pressed_spec:
            pressed = frozenset(tuple(map(int, s.split(":")))
                                for s in pressed_spec.split(","))
        overlay.set_visuals(pressed, frozenset())
        overlay.resize(overlay._content_size())
        overlay.grab().save(out_path)
        return out_path


class DemoPlayer(QObject):
    """Scripted press sequence on the engine, driving the real UI."""

    TICK_MS = 15

    def __init__(self, controller, engine):
        super().__init__()
        self.ctrl = controller
        self.engine = engine
        self._timer = QTimer(self, interval=self.TICK_MS)
        self._timer.timeout.connect(self._tick)

    def start(self):
        keymap = self.ctrl.keymap
        hold = tap = toggle = None
        for r, row in enumerate(keymap.layers[0]):
            for c, key in enumerate(row):
                if key.kind == "MO" and hold is None:
                    hold = (r, c)
                elif key.kind == "LT" and tap is None:
                    tap = (r, c)
                elif key.kind == "TG" and toggle is None:
                    toggle = (r, c)
        hold = hold or (3, 9)
        other = (0, 1)
        script = [
            (400, lambda: self.press(hold)),
            (1500, lambda: self.release(hold)),
            (2000, lambda: self.press(tap or (3, 3))),
            (2080, lambda: self.release(tap or (3, 3))),     # quick tap
            (2500, lambda: self.press(tap or (3, 3))),       # hold
            (3600, lambda: self.press(other)),
            (4100, lambda: self.release(other)),
            (4500, lambda: self.release(tap or (3, 3))),
            (5000, lambda: self.press(toggle or (3, 10))),
            (5100, lambda: self.release(toggle or (3, 10))),
            (7000, lambda: self.press(toggle or (3, 10))),
            (7100, lambda: self.release(toggle or (3, 10))),
            (7600, self._finish),
        ]
        for delay, fn in script:
            QTimer.singleShot(delay, fn)
        self._timer.start()

    def press(self, pos):
        self.engine.on_press(*pos)

    def release(self, pos):
        self.engine.on_release(*pos)

    def _tick(self):
        sig = self.engine.process()
        self.ctrl.set_visual(sig[0], sig[2], sig[3],
                             self.engine.layer_sources(sig[0]),
                             sig[0] in sig[5], self.engine.source_keys(sig[0]))

    def _finish(self):
        self.ctrl.app.quit()


def _legacy_unit_px(rows, cols):
    """Overlay unit size the pre-schema-2 (screen relative) settings had."""
    screen = QApplication.primaryScreen()
    if screen is None or not rows or not cols:
        return 64.0
    avail = screen.availableGeometry()
    return min((avail.width() - 40) / (cols + GAP),
               (avail.height() // 2) / (rows + GAP))


def _default_sample():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ("diy_layout.json", "default_backup.json"):
        sample = os.path.join(here, "sample", name)
        if os.path.isfile(sample):
            return sample
    return ""


def run(argv, args):
    app = QApplication(argv)
    app.setApplicationName("LayerHUD")
    app.setQuitOnLastWindowClosed(False)

    from PySide6.QtCore import QLockFile
    import tempfile
    lock = QLockFile(os.path.join(tempfile.gettempdir(), "layerhud.lock"))
    if not lock.tryLock(0):
        return 0  # already running; second launch is a no-op

    settings = Settings()
    test_mode = bool(args.screenshot or args.demo)
    if args.json and not test_mode:
        # --json is a persistent choice, except in the headless / simulated
        # modes which must never touch the user's settings
        settings.set("json_path", os.path.abspath(args.json))
    json_path = args.json or settings.get("json_path") or _default_sample()

    if not json_path and not args.screenshot:
        from PySide6.QtWidgets import QFileDialog
        json_path, _ = QFileDialog.getOpenFileName(
            None, "选择 Vial 备份 JSON", "", "Vial backup (*.json)")
        if json_path:
            settings.set("json_path", os.path.abspath(json_path))
            json_path = os.path.abspath(json_path)
    if not json_path:
        return 1

    def fail(message):
        if args.screenshot:
            print(message, file=sys.stderr)
        else:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(None, "LayerHUD", message)
        return 1

    try:
        keymap, _ = load_keymap(json_path)
    except (OSError, ValueError, AssertionError, KeyError, TypeError) as e:
        return fail(f"键位文件加载失败：{e}")
    settings.migrate_scale(_legacy_unit_px(keymap.rows, keymap.cols))

    if args.screenshot:
        layer = 2 if args.layer is None else int(args.layer)
        geometry = None
        if args.geometry == "device":
            definition = cached_definition(settings.cache_dir(), keymap.uid)
            if definition:
                keymap.set_custom_names(definition.get("customKeycodes"))
                geometry = keyboard_def.from_device_def(definition, 0)
        out = HeadlessHarness.screenshot(
            args.screenshot, keymap, layer, args.pressed or "",
            geometry=geometry, settings=settings)
        print(f"saved: {out}")
        return 0

    demo = bool(args.demo)
    if demo:
        # a simulated run must not leave traces in the user's settings, so
        # it works on a throw-away copy of them
        import tempfile
        clone = Settings(os.path.join(tempfile.mkdtemp(), "settings.json"))
        clone.data.update(settings.data)
        clone.data.update(always_show=True, hidden=False, pos=None,
                          opacity=1.0)
        settings = clone

    engine = LayerEngine(keymap)
    overlay = Overlay(settings)
    tray = Tray(settings)
    controller = Controller(app, settings, keymap, engine, overlay, tray)
    controller.refresh_board()
    # the definition cached from an earlier run gives real key widths and
    # the names of custom keycodes before the keyboard has even answered
    cached = cached_definition(settings.cache_dir(), keymap.uid)
    if cached:
        try:
            cached_geometry = keyboard_def.from_device_def(cached, 0)
        except Exception:
            cached_geometry = None
        controller.apply_definition(cached, cached_geometry)
    tray.click_through_toggled.connect(controller.toggle_click_through)
    tray.always_show_toggled.connect(controller.toggle_always_show)
    tray.live_toggled.connect(controller.set_live_mode)
    tray.poll_toggled.connect(controller.set_matrix_polling)
    tray.sound_toggled.connect(controller.toggle_sound)
    tray.reconnect_requested.connect(controller.reconnect)
    tray.unlock_requested.connect(controller.request_unlock)
    tray.quit_requested.connect(controller.quit)
    overlay.set_context_menu(tray.menu)
    controller.push_config()
    controller.apply_sound_settings()

    # the backup file is re-read whenever Vial (or the user) rewrites it
    from PySide6.QtCore import QFileSystemWatcher
    watcher = QFileSystemWatcher()
    reload_timer = QTimer(singleShot=True, interval=400)

    def watch():
        if os.path.isfile(json_path) and json_path not in watcher.files():
            watcher.addPath(json_path)

    def file_changed(_path):
        reload_timer.start()

    def reload_from_file():
        controller.reload_keymap()
        watch()

    watcher.fileChanged.connect(file_changed)
    reload_timer.timeout.connect(reload_from_file)
    watch()

    def pick_file():
        nonlocal json_path
        path = tray.pick_file_default(os.path.dirname(json_path or ""))
        if not path:
            return
        json_path = os.path.abspath(path)
        settings.set("json_path", json_path)
        controller.reload_keymap(json_path)
        watch()

    tray.show_toggled.connect(controller.toggle_shown)
    tray.pick_file_requested.connect(pick_file)
    tray.reload_requested.connect(lambda: controller.reload_keymap())

    if demo:
        overlay.show_overlay(instant=True)
        player = DemoPlayer(controller, engine)      # keep it referenced
        app.aboutToQuit.connect(player.deleteLater)
        player.start()
    else:
        def make_worker():
            from .device_worker import DeviceWorker
            return DeviceWorker(keymap, settings, settings.cache_dir(),
                                log_dir=os.path.dirname(settings.path))
        controller.make_worker = make_worker
        # two modes, never mixed: the default is passive-only (layers come
        # from the F13-F20 signal keys, nothing is sent to the keyboard);
        # matrix polling reads layers and highlights from the keyboard and
        # keeps the listener off. set_matrix_polling starts the right one.
        controller.set_matrix_polling(settings.get("matrix_polling"))
        controller.sync_visibility()

    ret = app.exec()
    controller.shutdown()
    return ret
