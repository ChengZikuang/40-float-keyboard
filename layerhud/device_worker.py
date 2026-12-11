"""Background thread: one connection attempt per program run, matrix polling.

The thread owns the keyboard while a session lasts. Everything that touches
the shared LayerEngine (keymap reloads, tapping term changes) is handed over
through configure() and applied by this thread, so the GUI never mutates
engine state that is being updated concurrently.

How quiet the program is (all on purpose):

- When the program starts it looks for the keyboard once and connects. That
  is the only time it does so by itself: it never polls for the keyboard
  afterwards and never reconnects on its own. The tray's "连接键盘" asks for
  one more attempt.
- While a session lasts exactly one kind of request is sent, the matrix
  read, at a fixed interval that the user can configure. Nothing else is
  asked periodically - not even whether the keyboard is still there.
- A locked keyboard is left alone: the overlay just points at the keys. Only
  when the user asks for it (click on the overlay, "解锁键盘") does Vial's
  unlock countdown run, with its own 100 ms requests, until it completes.
- While the overlay is switched off nothing is sent at all: the program
  sleeps until the overlay is switched on again.
"""

import collections
import json
import os
import threading
import time
import traceback
from datetime import datetime

from PySide6.QtCore import QThread, Signal

from . import keyboard_def
from .keymap import (LAYER_KINDS, SETTING_TAPPING_TERM,  # noqa: F401
                     SETTING_TAPPING_TOGGLE, Keymap)
from .vial_device import DeviceError, VialProtocol, enumerate_vial_paths

STATE_DISCONNECTED = "disconnected"
STATE_LOCKED = "locked"
STATE_UNLOCKING = "unlocking"    # the user asked for the countdown
STATE_READY = "ready"
STATE_SLEEP = "sleep"            # overlay off: connected, sending nothing

_LOG_LOCK = threading.Lock()
_LOG_MAX_BYTES = 512 * 1024

# Per-keystroke matrix trace logging is off by default; set
# LAYERHUD_KEYTRACE=1 to enable it while debugging.
_KEYTRACE = bool(os.environ.get("LAYERHUD_KEYTRACE"))

# Basic keycodes the firmware sends but Windows turns into nothing at all -
# no character, no usable make code (KC_KP_EQUAL, HID usage 0x67, becomes
# a VK no layout maps; the firmware really does transmit it). The passive
# listener never hears these keys, so a matrix poll is the only witness:
# the highlighted position is taken from the layer being shown.
POLL_ONLY_CODES = frozenset({0x67})     # KC_KP_EQUAL


class DeviceWorker(QThread):
    sigState = Signal(str, dict)      # STATE_*, payload
    # layer, pressed, flashes, source keycodes, layer is toggled on,
    # {(row, col): Key} of the keys holding that layer
    sigVisual = Signal(int, frozenset, frozenset, list, bool, object)
    sigHint = Signal(str)             # tray balloon text
    sigLive = Signal(object)          # {"keymap", "tapping_term", "tapping_toggle"}
    # (row, col, down) for a key only the matrix poll can see - see
    # POLL_ONLY_CODES
    sigPollKey = Signal(int, int, bool)

    DEFAULT_POLL_MS = 40
    SLEEP_TICK_MS = 150               # how often the sleeping loop looks around
    SILENCE_GIVE_UP_S = 3.0           # no reply at all this long -> end session
    STATS_INTERVAL_S = 60.0           # one statistics line per minute in the log

    def __init__(self, keymap: Keymap, settings, cache_dir, parent=None,
                 log_dir=None):
        super().__init__(parent)
        self.keymap = keymap
        self.settings = settings
        self.cache_dir = cache_dir
        self.log_path = os.path.join(
            log_dir or cache_dir, "layerhud.log")
        self._stop = False
        self._engine = None       # set by app before start
        self._pending = None      # (keymap, tapping_term, tapping_toggle)
        self._pending_lock = threading.Lock()
        self._wake = threading.Event()       # idle loop: look at the flags
        self._reconnect = threading.Event()  # the user asked for one more try
        self._unlock_now = threading.Event() # the user asked for the countdown
        self._force_settle = threading.Event()   # passive key: settle pending now
        self.in_session = False
        self.uid = 0
        self.errors = 0            # transactions without reply (diagnostics)
        self._ready_payload = None
        self._recent = collections.deque(maxlen=8)   # last key events seen

    def stop(self):
        self._stop = True
        self._wake.set()
        self._unlock_now.set()

    def reconnect(self):
        """Ask for one more connection attempt (the tray's "连接键盘")."""
        self._reconnect.set()
        self._wake.set()
        self._unlock_now.set()            # leaves a wait on a locked keyboard

    def request_unlock(self):
        """Ask for the unlock countdown (a click on the overlay, or the
        tray's "解锁键盘"). Does nothing unless the keyboard is locked."""
        self._unlock_now.set()

    def force_settle(self):
        """Settle a pending tap-hold key immediately (the passive listener
        saw a key that only exists on another layer - the firmware has
        already settled its tap-hold, our engine must follow)."""
        self._force_settle.set()

    def configure(self, keymap, tapping_term, tapping_toggle):
        """Queue a new keymap / tap-hold timing; the thread applies it at a
        safe point (start of a session, between two matrix polls)."""
        with self._pending_lock:
            self._pending = (keymap, tapping_term, tapping_toggle)

    @property
    def engine(self):
        return self._engine

    @engine.setter
    def engine(self, value):
        self._engine = value

    def _apply_pending(self):
        """Apply a queued configure(); True when something changed."""
        with self._pending_lock:
            pending, self._pending = self._pending, None
        if pending is None or self._engine is None:
            return False
        keymap, term, toggle = pending
        self.keymap = keymap
        self._engine.keymap = keymap
        self._engine.tapping_term = float(term or 200.0)
        self._engine.tapping_toggle = max(1, int(toggle or 5))
        self._engine.reset()
        return True

    def _log(self, msg):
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

    # ---------------------------------------------------------------- run
    def run(self):
        self._log("worker started")
        self._connect_once()               # the one attempt made by itself
        while not self._stop:
            self._wake.wait(0.5)
            self._wake.clear()
            if self._stop:
                break
            if self._reconnect.is_set():
                self._reconnect.clear()
                self._connect_once()
        self.sigState.emit(STATE_DISCONNECTED, {"reason": "stopped"})

    def _connect_once(self):
        """Look for the keyboard once and run one session with it. Whatever
        ends the session - unplug, silence, a locked keyboard - leaves the
        worker idle; nothing is retried until asked."""
        found = None
        try:
            found = self._open_keyboard()
        except (DeviceError, OSError) as e:
            self._log(f"connect failed: {e!r}")
        if found is None:
            if not self._stop:
                self.sigState.emit(STATE_DISCONNECTED, {"reason": "not found"})
            return
        proto, uid = found
        try:
            self._session(proto, uid)
        except (DeviceError, OSError) as e:
            self._log(f"session ended: {e!r}")
            self.sigState.emit(STATE_DISCONNECTED,
                               {"reason": str(e) or "no reply"})
        except Exception as e:
            self._log("session crashed: " + repr(e) + "\n" +
                      traceback.format_exc())
            self.sigState.emit(STATE_DISCONNECTED,
                               {"reason": f"internal error: {e!r}"})
        finally:
            self.in_session = False
            self._close(proto)

    # ----------------------------------------------------------- discovery
    def _open_keyboard(self):
        """(proto, uid) of the Vial keyboard, or None when there is none.

        A single pass over the Vial interfaces, no retry. A 2.4G dongle
        exposes the same interface but does not answer while the keyboard is
        on USB, so it is skipped and only reported in a hint. A keyboard
        that is there but does not answer raises DeviceError.
        """
        target_uid = self.settings.get("uid", 0)
        infos = enumerate_vial_paths()
        saw_dongle = saw_keyboard = False
        for info in infos:
            hid_dev = self._open_path(info["path"])
            if hid_dev is None:
                continue
            proto = VialProtocol(hid_dev)
            try:
                _, uid = proto.get_keyboard_id(retries=1)
            except (DeviceError, OSError) as e:
                self._close(proto)
                name = f"{info.get('product_string')!r}"
                self._log(f"interface {name} does not answer: {e!r}")
                if str(info.get("serial_number", "")).startswith("vial:"):
                    saw_keyboard = True
                else:
                    saw_dongle = True
                continue
            if target_uid and uid != target_uid:
                self._log(f"ignoring other keyboard uid={uid}")
                self._close(proto)
                continue
            self.settings.set("uid", uid)
            self.uid = uid
            self._log(f"opened {info.get('product_string')!r} uid={uid}")
            return proto, uid
        if not self._stop:
            if saw_keyboard:
                self.sigHint.emit("no_reply")
            elif saw_dongle or infos:
                self.sigHint.emit("no_device")
            else:
                self.sigHint.emit("no_interface")
        return None

    @staticmethod
    def _open_path(path):
        import hid
        dev = hid.device()
        try:
            dev.open_path(path)
            return dev
        except OSError:
            return None

    @staticmethod
    def _close(proto):
        if proto is not None:
            try:
                proto.dev.close()
            except Exception:
                pass

    # ------------------------------------------------------------ session
    def _session(self, proto, uid):
        self.in_session = True
        self._apply_pending()
        self._engine.reset()          # state of the previous session is void
        self._log(f"session start uid={uid}")
        unlocked, in_progress, keys = proto.get_unlock_status(retries=1)
        self._log(f"unlock status: unlocked={unlocked} "
                  f"in_progress={in_progress} keys={keys}")
        if not unlocked:
            # Left alone until the user asks for the countdown: the overlay
            # shows which keys to hold, and nothing is sent meanwhile.
            self.sigState.emit(STATE_LOCKED, {"keys": keys,
                                              "in_progress": in_progress})
            if not self._wait_for_unlock_request():
                return
            if not self._unlock(proto):
                return
            self._log("unlocked")

        # Be usable immediately: grid geometry first, real key widths are
        # best-effort (definition download can fail in many harmless ways
        # and must never take this thread down).
        geometry = keyboard_def.grid_fallback(self.keymap)
        definition = self._cached_definition(uid)
        if definition is not None:
            better = self._geometry_from_def(definition, proto)
            if better is not None:
                geometry = better
        self._emit_ready(uid, geometry, definition)

        if definition is None:
            definition, dev_geometry = self._download_definition(proto, uid)
            if definition is not None and not self._stop:
                if dev_geometry is not None:
                    geometry = dev_geometry
                self._log("ready with device definition")
                self._emit_ready(uid, geometry, definition)
        if self._stop:
            return

        self._read_live(proto)
        self._matrix_loop(proto)

    def _emit_ready(self, uid, geometry, definition):
        payload = {"uid": uid, "geometry": geometry, "definition": definition}
        self._ready_payload = payload        # re-sent after waking up
        self.sigState.emit(STATE_READY, payload)

    def _wait_for_unlock_request(self):
        """Hold the locked keyboard without sending anything until the user
        asks for the unlock countdown. False when stopping, or when a
        reconnect was asked for instead (that ends this session)."""
        while not self._stop:
            self._unlock_now.wait(0.3)
            if self._stop or self._reconnect.is_set():
                return False
            if self._unlock_now.is_set():
                self._unlock_now.clear()
                return True
        return False

    def _unlock(self, proto):
        """Run Vial's unlock countdown because the user asked for it.

        Once started it should be completed: "unlock in progress" is a
        sticky firmware state in which the keyboard echoes every other
        command unchanged, and Vial's GUI then refuses the device until the
        unlock is finished or the keyboard is power-cycled. A keyboard that
        is already unlocked (the user did it in Vial meanwhile) is never
        armed at all. False when stopping; raises when the keyboard stops
        answering.
        """
        unlocked, in_progress, keys = proto.get_unlock_status(retries=1)
        if unlocked:
            return True
        self._log(f"unlock start, keys={keys}")
        self.sigState.emit(STATE_UNLOCKING, {"keys": keys, "counter": 50,
                                             "in_progress": in_progress})
        try:
            proto.unlock_start(retries=1)
        except (DeviceError, OSError) as e:
            self._log(f"unlock_start failed: {e!r}")
            raise
        failures = 0
        while not self._stop:
            self._wait(100)
            if self._stop:
                return False
            try:
                unlocked, in_progress, counter = proto.unlock_state()
                failures = 0
            except (DeviceError, OSError) as e:
                failures += 1
                if failures > 30:          # ~3 s without any reply
                    self._log(f"unlock_poll failed: {e!r}")
                    raise
                continue
            self.sigState.emit(STATE_UNLOCKING,
                               {"keys": keys, "counter": counter,
                                "in_progress": in_progress})
            if unlocked:
                self._log("unlock succeeded")
                return True
            if not in_progress:
                # countdown was never armed (or the firmware dropped it)
                proto.unlock_start(retries=1)
        return False

    def _geometry_from_def(self, definition, proto):
        try:
            options = proto.get_layout_options()
        except Exception as e:
            self._log(f"layout_options failed: {e!r}")
            options = 0
        try:
            return keyboard_def.from_device_def(definition, options)
        except Exception:
            self._log("from_device_def failed:\n" + traceback.format_exc())
            return None

    def _download_definition(self, proto, uid):
        try:
            definition = proto.get_definition()
        except Exception:
            self._log("definition download failed:\n" + traceback.format_exc())
            return None, None
        self._log("definition downloaded, caching")
        self._store_definition(uid, definition)
        return definition, self._geometry_from_def(definition, proto)

    def _read_live(self, proto):
        """Read the keymap and tap-hold settings the keyboard actually has."""
        try:
            definition = self._cached_definition(self.uid) or {}
            matrix = definition.get("matrix") or {}
            rows = int(matrix.get("rows") or self.keymap.rows)
            cols = int(matrix.get("cols") or self.keymap.cols)
            layers = proto.get_layer_count(retries=1)
            t0 = time.perf_counter()
            grid = proto.read_keymap(layers, rows, cols)
            ms = (time.perf_counter() - t0) * 1000.0
            live = Keymap.from_values(grid, uid=self.uid)
            term = proto.get_qmk_setting(int(SETTING_TAPPING_TERM))
            toggle = proto.get_qmk_setting(int(SETTING_TAPPING_TOGGLE), width=1)
            live.meta["settings"] = {SETTING_TAPPING_TERM: term,
                                     SETTING_TAPPING_TOGGLE: toggle}
            self._log(f"live keymap: {layers} layers {rows}x{cols} in {ms:.0f} ms, "
                      f"tapping_term={term} tapping_toggle={toggle} "
                      f"(drained={proto.drained} stale={proto.stale})")
            self.sigLive.emit({"keymap": live, "tapping_term": term,
                               "tapping_toggle": toggle})
        except Exception:
            self._log("live keymap read failed:\n" + traceback.format_exc())

    # -------------------------------------------------------------- matrix
    def _poll_interval_s(self):
        """Seconds between two matrix requests; read on every use so the
        settings dialog takes effect at once."""
        try:
            ms = float(self.settings.get("poll_ms", self.DEFAULT_POLL_MS))
        except (TypeError, ValueError):
            ms = self.DEFAULT_POLL_MS
        return max(5.0, ms) / 1000.0

    def _matrix_loop(self, proto):
        """Send the matrix request at the configured interval. That is all.

        Nothing else is asked while the session lasts. With the overlay
        switched off nothing is sent at all. A keyboard that does not answer
        is simply asked again at the same pace; after SILENCE_GIVE_UP_S
        without any reply the session ends and is not reopened by itself.
        """
        prev_rows = last_sig = None
        silent_since = None
        sleeping = False
        next_poll = time.monotonic()
        next_stats = time.monotonic() + self.STATS_INTERVAL_S
        polls = misses = 0
        while not self._stop:
            if self.settings.get("hidden"):
                if not sleeping:
                    sleeping = True
                    self._log("overlay off: sleeping, sending nothing")
                    self.sigState.emit(STATE_SLEEP, {})
                prev_rows, last_sig = None, None
                self._wait(self.SLEEP_TICK_MS)
                continue
            now = time.monotonic()
            if sleeping:
                sleeping = False
                self._log("overlay on: polling again")
                self._engine.reset()          # nothing was watched meanwhile
                prev_rows, last_sig = None, None
                if self._ready_payload is not None:
                    self.sigState.emit(STATE_READY, self._ready_payload)
                next_poll = now
            if self._force_settle.is_set():
                self._force_settle.clear()
                if self._engine.pending:
                    for pos in list(self._engine.pending):
                        self._engine._settle_hold(pos)
                    sig = self._engine.changed_signature()
                    if sig != last_sig:
                        layer = sig[0]
                        sources = self._engine.layer_sources(layer)
                        self.sigVisual.emit(layer, sig[2], sig[3],
                                            sources, layer in sig[5],
                                            self._engine.source_keys(layer))
                        last_sig = sig
            if now < next_poll:
                self._wait(int((next_poll - now) * 1000))
                continue
            next_poll = now + self._poll_interval_s()
            if self._apply_pending():
                prev_rows, last_sig = None, None
            try:
                rows = proto.get_matrix_state(self.keymap.rows,
                                              self.keymap.cols)
            except (DeviceError, OSError) as e:
                misses += 1
                now = time.monotonic()
                if silent_since is None:
                    silent_since = now
                    self._log(f"keyboard did not answer ({e!r})")
                elif now - silent_since > self.SILENCE_GIVE_UP_S:
                    self._log(f"no reply for {now - silent_since:.1f}s "
                              f"({misses} missed); last keys: "
                              f"{self._recent_text(self._recent) or '-'}; "
                              f"{e!r}")
                    raise
                continue
            now = time.monotonic()
            if silent_since is not None:
                self._log(f"keyboard silent for "
                          f"{(now - silent_since) * 1000:.0f} ms; last keys: "
                          f"{self._recent_text(self._recent) or '-'}")
                silent_since = None
            polls += 1
            if now >= next_stats:
                next_stats = now + self.STATS_INTERVAL_S
                self._log(f"stats: polls={polls} missed={misses} "
                          f"timeouts={proto.timeouts} stale={proto.stale} "
                          f"drained={proto.drained} "
                          f"interval={self._poll_interval_s() * 1000:.0f}ms")

            try:
                if prev_rows is not None:
                    self._apply_matrix(prev_rows, rows)
                prev_rows = rows
                sig = self._engine.changed_signature()
            except Exception:
                self._log("engine update failed:\n" + traceback.format_exc())
                self._engine.reset()
                prev_rows = None
                self._wait(200)
                continue

            if sig != last_sig:
                layer = sig[0]
                sources = self._engine.layer_sources(layer)
                if last_sig is None or layer != last_sig[0]:
                    self._log(f"layer {layer} on ({', '.join(sources) or 'default'})")
                self.sigVisual.emit(layer, sig[2], sig[3],
                                    sources, layer in sig[5],
                                    self._engine.source_keys(layer))
                last_sig = sig

    def _apply_matrix(self, prev_rows, rows):
        """Diff matrix bitmasks into engine press/release events.

        Hybrid mode: only layer keys (MO/LT/TG/...) are fed to the engine -
        the matrix polls exist for them. Every other key reaches the program
        through the passive key listener (key_listener.py), so the polls can
        stay slow (they are what triggers the firmware freeze).

        Every physical change is logged: correlating the polled matrix
        position with the keycode the passive path received is how a
        keymap-vs-wiring mismatch ("I press 1 and it highlights 2") is
        diagnosed - the keycode alone cannot show which physical key was
        pressed, because USB keyboards report usages, not positions.
        """
        cols = self.keymap.cols
        stamp = time.monotonic()
        for r, (cur, prev) in enumerate(zip(rows, prev_rows)):
            if cur == prev:
                continue
            changed = cur ^ prev
            for b in range(cols):
                bit = 1 << b
                if not (changed & bit):
                    continue
                pressed = bool(cur & bit)
                if _KEYTRACE:
                    self._log(f"matrix {'P' if pressed else 'R'} [{r},{b}]")
                if self.keymap.key_at(0, r, b).kind not in LAYER_KINDS:
                    # a normal key: the listener's job - except the codes
                    # Windows swallows whole (POLL_ONLY_CODES), which reach
                    # nobody on the OS side and must be highlighted from
                    # this diff, by position, on the layer being shown
                    shown = self.keymap.key_at(
                        self._engine.effective_layer(), r, b)
                    if shown.base in POLL_ONLY_CODES:
                        self.sigPollKey.emit(r, b, pressed)
                        self._recent.append((stamp, "P" if pressed else "R",
                                             shown.code))
                    continue
                if pressed:
                    self._engine.on_press(r, b)
                else:
                    self._engine.on_release(r, b)
                key = self._engine.resolve(r, b)
                self._recent.append((stamp, "P" if pressed else "R",
                                     key.code if key is not None else "?"))
        self._engine.process()

    @staticmethod
    def _recent_text(recent):
        """'P:KC_A@+0.12s R:KC_A@+0.40s ...' - the newest key events."""
        if not recent:
            return ""
        origin = recent[0][0]
        return " ".join("{}:{}@+{:.2f}s".format(kind, code, stamp - origin)
                        for stamp, kind, code in recent)

    # -------------------------------------------------------------- misc
    def _wait(self, ms):
        end = time.monotonic() + ms / 1000.0
        while not self._stop and time.monotonic() < end:
            time.sleep(min(0.02, max(0.001, end - time.monotonic())))

    def _cached_definition(self, uid):
        path = os.path.join(self.cache_dir, f"def_{uid}.json")
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):
                return None
        return None

    def _store_definition(self, uid, definition):
        os.makedirs(self.cache_dir, exist_ok=True)
        path = os.path.join(self.cache_dir, f"def_{uid}.json")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(definition, f)
        except OSError:
            pass
