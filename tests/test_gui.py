"""GUI-layer tests that need Qt but no keyboard (offscreen platform)."""

import os
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QObject, Qt, Signal  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from layerhud import keyboard_def  # noqa: E402
from layerhud.app import (Controller, HeadlessHarness, layer_label,  # noqa: E402
                          load_keymap)
from layerhud.device_worker import (STATE_DISCONNECTED, STATE_LOCKED,  # noqa: E402
                                    STATE_READY, STATE_SLEEP,
                                    STATE_UNLOCKING, DeviceWorker)
from layerhud.keymap import Keymap  # noqa: E402
from layerhud.layer_engine import LayerEngine  # noqa: E402
from layerhud.overlay import BASE_UNIT, Overlay  # noqa: E402
from layerhud.settings import Settings  # noqa: E402
from layerhud.settings_dialog import SettingsDialog  # noqa: E402
from layerhud.tray import Tray  # noqa: E402
try:
    from .test_vial_protocol import FakeHid  # noqa: E402
except ImportError:
    from test_vial_protocol import FakeHid  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIY = os.path.join(ROOT, "sample", "diy_layout.json")

APP = None


def setUpModule():
    global APP
    APP = QApplication.instance() or QApplication([])


def temp_settings(**values):
    handle, path = tempfile.mkstemp(suffix=".json")
    os.close(handle)
    os.remove(path)
    settings = Settings(path)
    settings.update(values)
    return settings


def diy_keymap():
    return load_keymap(DIY)[0]


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)


class TestOverlay(unittest.TestCase):
    def make(self, **values):
        settings = temp_settings(**{"scale": 1.0, "opacity": 1.0, **values})
        overlay = Overlay(settings)
        board = keyboard_def.grid_fallback(diy_keymap())
        lookup = lambda r, c: layer_label(diy_keymap(), 0, r, c)  # noqa: E731
        return settings, overlay, board, lookup

    def test_opacity_follows_settings_live(self):
        """Regression: opacity was read once at start, so the slider in the
        settings dialog had no effect until the app was restarted."""
        settings, overlay, _, _ = self.make(opacity=0.3)
        self.assertAlmostEqual(overlay.opacity_target, 0.3)
        settings.set("opacity", 1.0)
        self.assertAlmostEqual(overlay.opacity_target, 1.0)

    def test_unit_is_a_fixed_base_times_zoom(self):
        """Regression: the key size used to depend on the screen width."""
        settings, overlay, board, lookup = self.make()
        overlay.set_board(board, lookup)
        self.assertGreaterEqual(overlay.unit_px, BASE_UNIT * 0.95)
        settings.set("scale", 0.5)
        self.assertAlmostEqual(overlay.unit_px, BASE_UNIT * 0.5, delta=2.0)
        width = overlay._content_size().width()
        overlay.reflow()
        self.assertEqual(overlay.width(), width)
        self.assertAlmostEqual(overlay.unit_px, BASE_UNIT * 0.5, delta=2.0)

    def test_position_survives_a_new_board(self):
        """Regression: every layer change re-centred the window."""
        settings, overlay, board, lookup = self.make(pos=None)
        overlay.set_board(board, lookup)
        overlay.show_overlay(instant=True)
        overlay.move(100, 200)
        before = overlay.pos()
        device = keyboard_def.BoardGeometry(
            [keyboard_def.PhysKey(k.x, k.y, k.w, k.h, k.row, k.col)
             for k in board.keys], board.width_u, board.height_u, "device")
        overlay.set_board(device, lookup)
        self.assertEqual(overlay.pos(), before)

    def test_saved_position_is_restored(self):
        settings, overlay, board, lookup = self.make(pos=[5, 5])
        overlay.set_board(board, lookup)
        overlay.show_overlay(instant=True)
        self.assertEqual((overlay.x(), overlay.y()), (5, 5))

    def test_off_screen_position_falls_back(self):
        settings, overlay, board, lookup = self.make(pos=[9000, 9000])
        overlay.set_board(board, lookup)
        overlay.show_overlay(instant=True)
        screen = APP.primaryScreen().availableGeometry()
        self.assertTrue(screen.contains(overlay.frameGeometry()))

    def test_drag_reports_new_position(self):
        settings, overlay, board, lookup = self.make(pos=None)
        overlay.set_board(board, lookup)
        overlay.show_overlay(instant=True)
        got = Recorder()
        overlay.moved_by_user.connect(got)
        x, y = overlay.x(), overlay.y()
        # simulate a title-bar drag
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QMouseEvent
        press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(60, 10),
                            QPointF(overlay.x() + 60, overlay.y() + 10),
                            Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        move = QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(90, 30),
                           QPointF(overlay.x() + 90, overlay.y() + 30),
                           Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(90, 30),
                              QPointF(overlay.x() + 90, overlay.y() + 30),
                              Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        APP.sendEvent(overlay, press)
        APP.sendEvent(overlay, move)
        APP.sendEvent(overlay, release)
        self.assertEqual(got.calls, [(x + 30, y + 20)])

    def test_screenshot_is_written(self):
        out = os.path.join(tempfile.mkdtemp(), "layer2.png")
        HeadlessHarness.screenshot(out, diy_keymap(), layer=2, title="Layer 2")
        self.assertGreater(os.path.getsize(out), 1000)


class FakeWorker(QObject):
    sigState = Signal(str, dict)
    sigVisual = Signal(int, frozenset, frozenset, list, bool, object)
    sigHint = Signal(str)
    sigLive = Signal(object)

    def __init__(self):
        super().__init__()
        self.configured = []
        self.reconnects = 0
        self.unlock_requests = 0

    def start(self):
        pass

    def stop(self):
        pass

    def wait(self, _ms):
        return True

    def reconnect(self):
        self.reconnects += 1

    def request_unlock(self):
        self.unlock_requests += 1

    def configure(self, keymap, term, toggle):
        self.configured.append((keymap, term, toggle))


class TestController(unittest.TestCase):
    def make(self, **values):
        settings = temp_settings(**values)
        keymap = diy_keymap()
        engine = LayerEngine(keymap)
        overlay = Overlay(settings)
        tray = Tray(settings)
        tray.hint = Recorder()
        controller = Controller(APP, settings, keymap, engine, overlay, tray)
        controller.refresh_board()
        return controller, overlay, tray, settings, engine

    def test_held_layer_key_keeps_its_own_label(self):
        ctrl, overlay, _, _, _ = self.make(hidden=False)
        fn = (3, 9)
        key = ctrl.keymap.key_at(0, *fn)
        ctrl.set_visual(4, frozenset({fn}), frozenset(), ["MO(4)"], False,
                        {fn: key})
        self.assertEqual(overlay.labels[fn][:2], ("MO(4)", ""))
        self.assertEqual(overlay.labels[(0, 0)][:2], ("F1", ""))
        self.assertIn("Layer 4", overlay.title)
        self.assertIn("MO(4)", overlay.title)
        self.assertTrue(overlay.isVisible())

    def test_toggled_layer_title_and_visibility(self):
        ctrl, overlay, _, _, _ = self.make(hidden=False, always_show=False)
        menu = (3, 10)
        key = ctrl.keymap.key_at(0, *menu)
        ctrl.set_visual(5, frozenset(), frozenset(), ["TG(5)"], True,
                        {menu: key})
        self.assertIn("Layer 5", overlay.title)
        self.assertEqual(overlay.labels[(0, 1)][:2], ("7", "Num"))
        self.assertTrue(overlay.isVisible())

    def test_hidden_overlay_stays_hidden(self):
        """Regression: every reconnect made a hidden overlay reappear."""
        ctrl, overlay, tray, _, _ = self.make(hidden=True)
        QTest.qWait(500)
        self.assertFalse(overlay.isVisible())
        ctrl.on_state(STATE_LOCKED, {"keys": [(0, 0), (0, 1)]})
        self.assertFalse(overlay.isVisible())
        self.assertIn("Vial", tray.hint.calls[0][0])       # told where to unlock
        self.assertIn("Esc", tray.hint.calls[0][0])
        self.assertIn("Q", tray.hint.calls[0][0])

    def test_locked_keyboard_shows_the_unlock_hint_and_waits(self):
        """A locked keyboard is shown, not touched: the overlay points at the
        keys to hold and nothing is sent until the user clicks. One balloon
        explains it; an unlock that was started but never finished (which
        keeps Vial's GUI from connecting) gets its own wording."""
        ctrl, overlay, tray, _, _ = self.make(hidden=False)
        ctrl.set_visual(4, frozenset(), frozenset(), ["MO(4)"], False, {})
        ctrl.on_state(STATE_LOCKED, {"keys": [(0, 0), (0, 1)],
                                     "in_progress": False})
        self.assertTrue(overlay.isVisible())
        self.assertTrue(overlay.unlock_mode)
        self.assertFalse(overlay.unlock_running)
        self.assertEqual(overlay.unlock_keys, {(0, 0), (0, 1)})
        self.assertEqual(len(tray.hint.calls), 1)          # one balloon, not more
        self.assertIn("点一下浮窗", tray.hint.calls[0][0])
        self.assertIn("Esc", tray.hint.calls[0][0])
        self.assertNotIn("断电", tray.hint.calls[0][0])

        ctrl, _, tray, _, _ = self.make(hidden=True)
        ctrl.on_state(STATE_LOCKED, {"keys": [], "in_progress": True})
        self.assertIn("断电", tray.hint.calls[0][0])

    def test_unlock_runs_only_after_a_click(self):
        """A click on the hint screen (or the tray action) starts the
        countdown; its progress shows in the title bar until the keyboard
        reports ready."""
        ctrl, overlay, _, _, _ = self.make(hidden=False)
        ctrl.worker = FakeWorker()
        ctrl.on_state(STATE_LOCKED, {"keys": [(0, 0), (0, 1)],
                                     "in_progress": False})
        self.assertEqual(ctrl.worker.unlock_requests, 0)   # nothing by itself
        overlay.unlock_requested.emit()                    # the click
        self.assertEqual(ctrl.worker.unlock_requests, 1)
        ctrl.on_state(STATE_UNLOCKING, {"keys": [(0, 0), (0, 1)], "counter": 20})
        self.assertTrue(overlay.unlock_running)
        self.assertAlmostEqual(overlay.unlock_progress, 0.6)
        ctrl.on_state(STATE_READY, {"geometry": None, "definition": None})
        self.assertFalse(overlay.unlock_mode)

    def test_passive_key_highlights_its_position(self):
        ctrl, overlay, _, _, _ = self.make(hidden=True)
        ctrl.on_passive_key(0x14, 0, 0, True)             # KC_Q -> (0,1)
        self.assertIn((0, 1), overlay.pressed)
        self.assertIn((0, 1), ctrl._passive_pressed)
        ctrl.on_passive_key(0x14, 0, 0, False)
        self.assertNotIn((0, 1), overlay.pressed)
        self.assertEqual(ctrl._passive_pressed, set())

    def test_passive_mods_match_the_modded_key(self):
        ctrl, overlay, _, _, _ = self.make(hidden=True)
        ctrl.set_visual(2, frozenset(), frozenset(), ["LT2(KC_SPACE)"],
                        False, {})
        ctrl.on_passive_key(0x27, 0x02, 0x02, True)          # shift+9: layer 2
        self.assertIn((0, 8), overlay.pressed)
        ctrl.on_passive_key(0x27, 0x02, 0x02, False)
        self.assertNotIn((0, 8), overlay.pressed)

    def test_passive_key_on_a_pending_tap_hold_layer_infers_the_layer(self):
        """A keycode that matches nothing on the shown layer is highlighted
        on the one layer that explains it (the firmware may have switched
        before the signal key arrived)."""
        ctrl, overlay, _, _, _ = self.make(hidden=True)
        ctrl.on_passive_key(0x26, 0x02, 0x00, True)          # shift+9: layer 2 only
        self.assertIn((0, 7), overlay.pressed)
        ctrl.on_passive_key(0x26, 0x02, 0x00, False)
        self.assertNotIn((0, 7), overlay.pressed)

    def test_passive_ambiguous_key_does_not_infer(self):
        """Space exists on the shown layer: no need to look elsewhere."""
        ctrl, overlay, _, _, _ = self.make(hidden=True)
        ctrl.on_passive_key(0x2C, 0, 0, True)
        self.assertIn((3, 6), overlay.pressed)

    def test_passive_unknown_key_is_ignored(self):
        ctrl, overlay, _, _, _ = self.make(hidden=True)
        ctrl.on_passive_key(0x2C, 0, 0, True)             # space -> real space
        self.assertEqual(ctrl._passive_pressed, {(3, 6)})
        ctrl.on_passive_key(0x63, 0, 0, True)             # KP dot: only on the
        # numpad layer at (3, 3) - the inference finds it there
        self.assertEqual(ctrl._passive_pressed, {(3, 6), (3, 3)})
        ctrl.on_passive_key(0x63, 0, 0, False)
        self.assertEqual(ctrl._passive_pressed, {(3, 6)})
        ctrl.on_passive_key(0x2C, 0, 0, False)
        self.assertEqual(ctrl._passive_pressed, set())

    def test_passive_modifier_key_highlights_its_cap(self):
        """Regression: modifier key events were swallowed twice - the
        listener updated its mods mask but never emitted, and the controller
        dropped anything outside the basic 0x04-0x73 - so a pressed shift
        never highlighted. A physical modifier must highlight like any
        other key."""
        ctrl, overlay, _, _, _ = self.make(hidden=True)
        ctrl.on_passive_key(0xE1, 0x02, 0x02, True)       # KC_LSFT -> (2,0)
        self.assertIn((2, 0), overlay.pressed)
        ctrl.on_passive_key(0xE1, 0, 0, False)
        self.assertNotIn((2, 0), overlay.pressed)
        ctrl.on_passive_key(0xE5, 0x20, 0x20, True)       # KC_RSFT -> (1,11)
        self.assertIn((1, 11), overlay.pressed)
        ctrl.on_passive_key(0xE5, 0, 0, False)
        self.assertNotIn((1, 11), overlay.pressed)

    def test_passive_modifier_highlights_without_touching_the_layer(self):
        """A physical modifier press is not proof the firmware switched
        layers (a held shift is ordinary typing): the cap highlights, the
        layer stays."""
        ctrl, overlay, _, _, _ = self.make(hidden=True)
        ctrl.on_passive_key(0xE1, 0x02, 0x02, True)    # KC_LSFT -> (2,0)
        self.assertIn((2, 0), overlay.pressed)
        self.assertEqual(overlay.layer_no, 0)
        ctrl.on_passive_key(0xE1, 0, 0, False)
        self.assertNotIn((2, 0), overlay.pressed)

    def test_passive_modifier_infers_across_layers(self):
        """Shift not declared on the shown layer: the inference finds the
        cap that sends it and highlights it."""
        ctrl, overlay, _, _, _ = self.make(hidden=True)
        grid = [[[None] * 12 for _ in range(4)] for _ in range(2)]
        grid[0][2][0] = 0xE1                 # KC_LSHIFT only on layer 0
        grid[1] = [[1] * 12 for _ in range(4)]        # shown layer: all TRNS
        ctrl.keymap = Keymap.from_values(grid)
        ctrl.set_visual(1, frozenset(), frozenset(), [], False, {})
        ctrl.on_passive_key(0xE1, 0x02, 0x02, True)
        self.assertIn((2, 0), overlay.pressed)
        ctrl.on_passive_key(0xE1, 0, 0, False)
        self.assertNotIn((2, 0), overlay.pressed)

    def test_mismatch_is_reported(self):
        ctrl, overlay, tray, _, _ = self.make()
        grid = [[[k.value if k.valid else None for k in row]
                 for row in layer] for layer in ctrl.file_keymap.layers]
        grid[4][1][10] = 0x7822
        ctrl.on_live({"keymap": Keymap.from_values(grid, uid=ctrl.file_keymap.uid),
                      "tapping_term": 180, "tapping_toggle": 5})
        self.assertEqual(len(tray.hint.calls), 1)
        self.assertIn("1 处", tray.hint.calls[0][0])
        self.assertIs(ctrl.keymap, ctrl.file_keymap)

    def test_tapping_term_precedence(self):
        ctrl, _, _, settings, engine = self.make()
        worker = FakeWorker()
        ctrl.worker = worker
        ctrl.push_config()
        self.assertEqual(worker.configured[-1][1], 200)        # from the file
        ctrl.live_term = 180
        ctrl.push_config()
        self.assertEqual(worker.configured[-1][1], 180)        # keyboard wins
        settings.set("tapping_term", 250)
        ctrl.push_config()
        self.assertEqual(worker.configured[-1][1], 250)        # user override

    def test_live_mode_uses_the_keyboard_keymap(self):
        ctrl, overlay, tray, settings, _ = self.make()
        grid = [[[k.value if k.valid else None for k in row]
                 for row in layer] for layer in ctrl.file_keymap.layers]
        grid[0][3][9] = 0x5223                              # keyboard: MO(3)
        live = Keymap.from_values(grid, uid=ctrl.file_keymap.uid)
        ctrl.worker = FakeWorker()
        ctrl.on_live({"keymap": live, "tapping_term": None, "tapping_toggle": None})
        self.assertIs(ctrl.keymap, ctrl.file_keymap)         # file by default
        ctrl.set_live_mode(True)
        self.assertIs(ctrl.keymap, live)
        self.assertEqual(overlay.labels[(3, 9)][:2], ("MO(3)", ""))
        ctrl.set_live_mode(False)
        self.assertIs(ctrl.keymap, ctrl.file_keymap)
        self.assertEqual(overlay.labels[(3, 9)][:2], ("MO(4)", ""))

    def test_reload_failure_keeps_current_keymap(self):
        ctrl, overlay, tray, _, _ = self.make()
        before = ctrl.keymap
        self.assertFalse(ctrl.reload_keymap(os.path.join(ROOT, "nope.json")))
        self.assertIs(ctrl.keymap, before)
        self.assertIn("加载失败", tray.hint.calls[-1][0])

    def test_close_button_hides_only_until_the_next_layer_change(self):
        """Regression: the X button used to switch the overlay off for good,
        so it never came back on a layer key."""
        ctrl, overlay, tray, settings, _ = self.make(hidden=False)
        fn = (3, 9)
        key = ctrl.keymap.key_at(0, *fn)

        def hold(pressed):
            ctrl.set_visual(4, frozenset({fn}) if pressed else frozenset(),
                            frozenset(), ["MO(4)"], False, {fn: key})

        hold(True)
        self.assertTrue(overlay.isVisible())
        overlay.hide_requested.emit()                 # the X button
        self.assertFalse(overlay.isVisible())
        self.assertFalse(settings.get("hidden"))      # not off for good
        hold(False)                                   # same layer: stays away
        self.assertFalse(overlay.isVisible())
        ctrl.set_visual(0, frozenset(), frozenset(), [], False, {})
        hold(True)                                    # Fn again: back
        self.assertTrue(overlay.isVisible())

    def test_tray_reconnect_reaches_the_worker(self):
        ctrl, _, _, _, _ = self.make()
        ctrl.reconnect()                             # no worker yet: fine
        ctrl.worker = FakeWorker()
        ctrl.reconnect()
        self.assertEqual(ctrl.worker.reconnects, 1)

    def test_disconnect_returns_to_base_layer(self):
        ctrl, overlay, _, _, _ = self.make(hidden=False)
        fn = (3, 9)
        ctrl.set_visual(4, frozenset({fn}), frozenset(), ["MO(4)"], False,
                        {fn: ctrl.keymap.key_at(0, *fn)})
        self.assertTrue(overlay.isVisible())
        ctrl.on_state(STATE_DISCONNECTED, {"reason": "unplugged"})
        self.assertEqual(overlay.layer_no, 0)
        QTest.qWait(900)
        self.assertFalse(overlay.isVisible())

    def test_definition_names_custom_keycodes(self):
        ctrl, overlay, _, _, _ = self.make(hidden=False)
        definition = {"customKeycodes": [{"name": f"K{i}"} for i in range(6)]}
        ctrl.on_state(STATE_READY, {"geometry": None, "definition": definition})
        # layer 4 row 1 starts with USER04, USER01 ... and USER00 at col 4
        ctrl.set_visual(4, frozenset(), frozenset(), ["MO(4)"], False, {})
        self.assertEqual(overlay.labels[(1, 0)][:2], ("K4", ""))
        self.assertEqual(overlay.labels[(1, 4)][:2], ("K0", ""))

    def test_layer_label_transparent_and_empty(self):
        keymap = diy_keymap()
        self.assertEqual(layer_label(keymap, 2, 0, 6)[:2], ("", ""))
        self.assertTrue(layer_label(keymap, 2, 0, 6)[3])          # KC_NO
        self.assertTrue(layer_label(keymap, 2, 2, 10)[3])         # no key
        self.assertFalse(layer_label(keymap, 2, 0, 6)[2])         # not trns
        self.assertEqual(layer_label(keymap, 2, 0, 7)[:2], ("(", "LSft"))


class SoundSpy:
    """Record which sounds the controller asks for."""

    def __init__(self):
        self.keys = []
        self.layers = 0

    def play_keycode(self, kc):
        self.keys.append(kc)

    def play_layer_key(self):
        self.layers += 1

    def set_volume(self, _v):
        pass

    def set_enabled(self, _on):
        return None

    def close(self):
        pass


class PollWorkerFake(QObject):
    """Just enough worker for set_matrix_polling / detach_worker."""

    sigState = Signal(str, dict)
    sigVisual = Signal(int, frozenset, frozenset, list, bool, object)
    sigHint = Signal(str)
    sigLive = Signal(object)

    def __init__(self):
        super().__init__()
        self.configured = []

    def start(self):
        pass

    def stop(self):
        pass

    def wait(self, _ms):
        return True

    def reconnect(self):
        pass

    def request_unlock(self):
        pass

    def configure(self, keymap, term, toggle):
        self.configured.append((keymap, term, toggle))


class TestPassiveLayers(unittest.TestCase):
    """Layers derived purely from the F13-F20 signal keys (no polls)."""

    F13, F15, F16, F20 = 0x68, 0x6A, 0x6B, 0x6F

    def make(self, **values):
        settings = temp_settings(**values)
        keymap = diy_keymap()
        engine = LayerEngine(keymap)
        overlay = Overlay(settings)
        tray = Tray(settings)
        tray.hint = Recorder()
        controller = Controller(APP, settings, keymap, engine, overlay, tray)
        controller.refresh_board()
        controller.sounds = SoundSpy()
        self.addCleanup(controller.shutdown)   # ends any thread a test started
        return controller, overlay, tray, settings, engine

    def test_f13_press_shows_layer2_and_release_returns(self):
        ctrl, overlay, _, _, _ = self.make(hidden=False)
        ctrl.on_passive_key(self.F13, 0, 0, True)
        self.assertEqual(overlay.layer_no, 2)
        self.assertIn("Layer 2", overlay.title)
        self.assertIn("LT2(KC_SPACE)", overlay.title)
        self.assertIn((3, 3), overlay.pressed)      # the layer key lights up
        ctrl.on_passive_key(self.F13, 0, 0, False)
        self.assertEqual(overlay.layer_no, 0)
        self.assertEqual(overlay.pressed, set())
        self.assertEqual(ctrl._sentinels, set())

    def test_f16_behaves_like_a_toggle_layer_while_held(self):
        """TG(5)'s sentinel keeps layer 5 up for as long as it is held -
        hold and release are the firmware's business, not ours."""
        ctrl, overlay, _, _, _ = self.make(hidden=False)
        ctrl.on_passive_key(self.F16, 0, 0, True)
        self.assertEqual(overlay.layer_no, 5)
        self.assertIn("TG(5)", overlay.title)
        self.assertIn((3, 10), overlay.pressed)
        ctrl.on_passive_key(self.F16, 0, 0, False)
        self.assertEqual(overlay.layer_no, 0)

    def test_highest_signal_key_wins(self):
        ctrl, overlay, _, _, _ = self.make(hidden=False)
        ctrl.on_passive_key(self.F13, 0, 0, True)
        ctrl.on_passive_key(self.F15, 0, 0, True)
        self.assertEqual(overlay.layer_no, 4)
        ctrl.on_passive_key(self.F15, 0, 0, False)
        self.assertEqual(overlay.layer_no, 2)
        ctrl.on_passive_key(self.F13, 0, 0, False)
        self.assertEqual(overlay.layer_no, 0)

    def test_signal_keys_are_not_typing(self):
        """A signal key plays the layer sound only - it types nothing."""
        ctrl, overlay, _, _, _ = self.make(hidden=False)
        ctrl.on_passive_key(self.F13, 0, 0, True)
        ctrl.on_passive_key(self.F13, 0, 0, False)
        self.assertEqual(ctrl.sounds.keys, [])
        self.assertEqual(ctrl.sounds.layers, 1)

    def test_signal_key_beyond_the_keymap_is_ignored(self):
        """The sample has 6 layers; F20 means layer 9 and must do nothing."""
        ctrl, overlay, _, _, _ = self.make(hidden=False)
        ctrl.on_passive_key(self.F20, 0, 0, True)
        ctrl.on_passive_key(self.F20, 0, 0, False)
        self.assertEqual(overlay.layer_no, 0)
        self.assertEqual(ctrl.sounds.layers, 0)
        self.assertEqual(ctrl.sounds.keys, [])

    def test_no_layer_from_signal_keys_while_polling(self):
        """Matrix polling is the only source in its mode: the listener is
        off, and a key event arriving anyway switches no layer."""
        ctrl, overlay, _, _, _ = self.make(hidden=False)
        ctrl.worker = FakeWorker()
        ctrl.on_passive_key(self.F13, 0, 0, True)
        self.assertEqual(overlay.layer_no, 0)
        self.assertEqual(ctrl._sentinels, set())

    def test_polling_stops_the_listener_and_passive_restarts_it(self):
        """The two modes never mix: turning polling on stops the passive
        listener (and drops what it highlighted), turning it off starts a
        fresh one - a stopped listener thread cannot be reused."""
        from layerhud.key_listener import RawKeyListener

        ctrl, overlay, _, _, _ = self.make(hidden=False)
        ctrl.start_listener()
        first = ctrl._listener
        self.assertIsInstance(first, RawKeyListener)
        self.assertTrue(self._running(first))
        self.assertTrue(ctrl.tray.act_sound.isEnabled())
        ctrl.on_passive_key(0x14, 0, 0, True)             # Q highlighted
        self.assertIn((0, 1), overlay.pressed)

        ctrl.make_worker = PollWorkerFake
        ctrl.set_matrix_polling(True)
        self.assertIsNone(ctrl._listener)
        self.assertFalse(self._running(first))
        self.assertEqual(overlay.pressed, set())        # its highlight is gone
        self.assertEqual(ctrl._passive_pressed, set())
        self.assertFalse(ctrl.tray.act_sound.isEnabled())   # no listener, no sound

        ctrl.set_matrix_polling(False)
        second = ctrl._listener
        self.assertIsNotNone(second)
        self.assertIsNot(second, first)                 # a new thread
        self.assertTrue(self._running(second))
        self.assertTrue(ctrl.tray.act_sound.isEnabled())    # and the sound is back
        ctrl._stop_listener()
        self.assertIsNone(ctrl._listener)
        # both listener threads have ended before their objects go away
        for listener in (first, second):
            self.assertTrue(listener.wait(2000))
            self.assertTrue(listener.isFinished())

    def test_startup_in_passive_mode_starts_the_listener(self):
        """The regression that froze layers: run() only asks
        set_matrix_polling to apply the saved setting, and with polling off
        that call used to skip start_listener because nothing "changed".
        A plain re-apply of the default must leave a live listener, and a
        second identical call must reuse it."""
        from layerhud.key_listener import RawKeyListener

        ctrl, _, _, _, _ = self.make(hidden=False)
        ctrl.set_matrix_polling(False)          # what run() does at startup
        first = ctrl._listener
        self.assertIsInstance(first, RawKeyListener)
        self.assertTrue(self._running(first))
        ctrl.set_matrix_polling(False)          # same setting again
        self.assertIs(ctrl._listener, first)    # idempotent, not restarted
        first.stop()
        self.assertTrue(first.wait(2000))
        ctrl._stop_listener()

    @staticmethod
    def _running(listener):
        """Wait until the listener's window exists: stop() ends the thread
        by posting WM_QUIT to that window, so a stop issued before it is
        there would leave the thread waiting in GetMessageW forever."""
        end = time.monotonic() + 3.0
        while time.monotonic() < end:
            if listener._hwnd is not None and listener.isRunning():
                return True
            time.sleep(0.01)
        return listener.isRunning()

    def test_matrix_polling_defaults_to_off(self):
        _, _, tray, settings, _ = self.make()
        self.assertFalse(settings.get("matrix_polling"))
        self.assertFalse(tray.act_poll.isChecked())
        self.assertTrue(tray.act_connect.isEnabled())
        ctrl, _, tray, settings, _ = self.make()               # noqa: F841
        ctrl.set_matrix_polling(False)
        self.assertFalse(tray.act_poll.isChecked())
        self.assertFalse(tray.act_connect.isEnabled())

    def test_polling_switch_attaches_and_detaches(self):
        ctrl, overlay, tray, _, _ = self.make(hidden=False)
        ctrl.on_passive_key(self.F13, 0, 0, True)
        self.assertEqual(overlay.layer_no, 2)
        ctrl.make_worker = PollWorkerFake
        ctrl.set_matrix_polling(True)
        self.assertIsInstance(ctrl.worker, PollWorkerFake)
        self.assertTrue(tray.act_poll.isChecked())
        self.assertTrue(tray.act_connect.isEnabled())
        ctrl.set_matrix_polling(False)
        self.assertIsNone(ctrl.worker)
        self.assertFalse(tray.act_poll.isChecked())
        self.assertEqual(overlay.layer_no, 0)      # polls off: passive again
        self.assertEqual(tray.status_action.text(),
                         "设备：纯被动监听（层信号键，不发送请求）")

    def test_keymap_reload_retitles_held_sentinels(self):
        """Importing a new layout of the same keyboard updates the title
        and highlight while a signal key is held."""
        import json
        ctrl, overlay, _, _, _ = self.make(hidden=False)
        ctrl.on_passive_key(self.F13, 0, 0, True)
        self.assertIn("LT2(KC_SPACE)", overlay.title)
        with open(DIY, encoding="utf-8") as f:
            data = json.load(f)
        data["layout"][0][3][3] = "MO(2)"              # the layer 2 entry key
        km2 = Keymap.from_backup(data)
        ctrl.use_keymap(km2)
        self.assertIn("MO(2)", overlay.title)
        self.assertIn((3, 3), overlay.pressed)

    def test_other_keyboard_file_quits_with_a_hint(self):
        """Passive mode has no device to correct another keyboard's device
        context, so it refuses the file and asks for a restart."""
        import copy
        import json
        ctrl, overlay, tray, _, _ = self.make(hidden=False)
        original = ctrl.keymap
        ctrl.on_passive_key(self.F13, 0, 0, True)
        with open(DIY, encoding="utf-8") as f:
            data = json.load(f)
        data["uid"] = 12345
        km2 = Keymap.from_backup(copy.deepcopy(data))
        ctrl.use_keymap(km2)
        self.assertIs(ctrl.keymap, original)           # file not applied
        self.assertEqual(overlay.layer_no, 2)          # view untouched
        self.assertTrue(any("另一块键盘" in call[0] for call in tray.hint.calls))


class TestWorkerEndToEnd(unittest.TestCase):
    """Drive the real worker thread with a simulated keyboard."""

    FAKE_LIST = [{"path": b"fake", "product_string": "TestKeyboard",
                  "serial_number": "vial:test"}]

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.settings = Settings(os.path.join(self.tmp, "settings.json"))
        self.settings.update({"uid": 0x2211F6E5D4C3B2A1, "hidden": False})
        self.keymap = diy_keymap()
        self.engine = LayerEngine(self.keymap)
        self.hid = FakeHid(keymap={(0, 3, 3): 0x422C, (0, 3, 9): 0x5224,
                                    (0, 3, 10): 0x5265})
        self.states, self.visuals, self.hints, self.lives = [], [], [], []
        self.pressed_sets = []                  # highlighted positions per visual
        self.enum_calls = []                    # every look for the keyboard
        self._old = DeviceWorker._open_path
        DeviceWorker._open_path = staticmethod(lambda path: self.hid)
        import layerhud.device_worker as dw
        self._old_enum = dw.enumerate_vial_paths
        dw.enumerate_vial_paths = self.enumerate
        self.worker = DeviceWorker(self.keymap, self.settings,
                                   os.path.join(self.tmp, "cache"),
                                   log_dir=self.tmp)
        self.worker.engine = self.engine
        self.worker.sigState.connect(
            lambda code, payload: self.states.append(code), Qt.DirectConnection)
        self.worker.sigVisual.connect(
            lambda *a: (self.visuals.append(a[0]),
                        self.pressed_sets.append(frozenset(a[1]))),
            Qt.DirectConnection)
        self.worker.sigHint.connect(self.hints.append, Qt.DirectConnection)
        self.worker.sigLive.connect(self.lives.append, Qt.DirectConnection)

    def tearDown(self):
        self.worker.stop()
        self.worker.wait(3000)
        DeviceWorker._open_path = self._old
        import layerhud.device_worker as dw
        dw.enumerate_vial_paths = self._old_enum

    def enumerate(self):
        self.enum_calls.append(1)
        return self.FAKE_LIST

    def wait_for(self, predicate, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    # ------------------------------------------------------------ helpers
    MATRIX = b"\x02\x03"          # VIA "read the switch matrix"
    STATUS = b"\xfe\x05"          # Vial "unlock status"

    def requests(self, kind=None):
        """Requests written so far; with `kind`, only those starting with it."""
        writes = self.hid.writes
        if kind is not None:
            writes = [w for w in writes if bytes(w[:2]) == kind]
        return len(writes)

    def cadence(self, requests=8, timeout=4.0):
        """Average seconds between two matrix requests, timed from one
        request to a later one (so the window edges add no error)."""
        start = self.requests(self.MATRIX)
        self.assertTrue(self.wait_for(
            lambda: self.requests(self.MATRIX) > start, timeout))
        n0, t0 = self.requests(self.MATRIX), time.monotonic()
        self.assertTrue(self.wait_for(
            lambda: self.requests(self.MATRIX) >= n0 + requests, timeout))
        n1, t1 = self.requests(self.MATRIX), time.monotonic()
        return (t1 - t0) / (n1 - n0)

    def start_ready(self):
        self.hid.unlocked = True
        self.worker.start()
        self.assertTrue(self.wait_for(lambda: STATE_READY in self.states))
        self.assertTrue(self.wait_for(lambda: self.lives))

    # -------------------------------------------------------------- tests
    def test_only_the_matrix_is_requested_at_the_configured_interval(self):
        self.start_ready()
        self.assertTrue(self.wait_for(lambda: self.visuals))
        self.assertEqual(self.requests(self.STATUS), 1)   # once, at connect
        done = len(self.hid.writes)
        time.sleep(0.5)
        self.assertTrue(all(bytes(w[:2]) == self.MATRIX
                            for w in self.hid.writes[done:]))
        avg = self.cadence()                             # default 60 ms
        self.assertGreaterEqual(avg, 0.05)
        self.assertLess(avg, 0.10)

        # a request that gets no answer is simply repeated: no slow-down
        self.hid.silent = True
        time.sleep(0.4)                                   # under the 3 s limit
        self.hid.silent = False
        self.assertLess(self.cadence(), 0.10)

        # the settings dialog takes effect at once
        self.settings.set("poll_ms", 200)
        self.assertGreaterEqual(self.cadence(), 0.18)

    def test_normal_keys_come_from_the_matrix(self):
        """Matrix polling is the only source in its mode (no passive
        listener): a normal key's press/release is read from the matrix and
        highlighted, exactly like a layer key."""
        self.start_ready()
        self.assertTrue(self.wait_for(lambda: self.visuals))
        self.hid.matrix[0] = 1 << 1                    # (0,1) = KC_Q
        self.assertTrue(self.wait_for(
            lambda: (0, 1) in (self.pressed_sets or [frozenset()])[-1]))
        self.hid.matrix[0] = 0
        self.assertTrue(self.wait_for(
            lambda: self.pressed_sets and (0, 1) not in self.pressed_sets[-1]))
        self.hid.matrix[3] = 1 << 9                    # Fn = MO(4)
        self.assertTrue(self.wait_for(lambda: 4 in self.visuals))
        self.hid.matrix[3] = 0
        self.assertTrue(self.wait_for(lambda: self.visuals[-1] == 0))

    def test_layers_are_reported(self):
        self.start_ready()
        bit = lambda col: 1 << col  # noqa: E731
        self.hid.matrix[3] = bit(9)                       # Fn = MO(4)
        self.assertTrue(self.wait_for(lambda: 4 in self.visuals))
        self.hid.matrix[3] = 0
        self.assertTrue(self.wait_for(lambda: self.visuals[-1] == 0))
        # the overlay fading out on the base layer is not "overlay off":
        # polling must go on or the next layer key would never be seen
        self.assertNotIn(STATE_SLEEP, self.states)
        self.assertLess(self.cadence(), 0.220)

        # left space is LT2: only a long hold shows layer 2 (term = 180 ms)
        self.hid.matrix[3] = bit(3)
        time.sleep(0.08)
        self.assertEqual(self.visuals[-1], 0)
        self.assertTrue(self.wait_for(lambda: 2 in self.visuals))
        self.hid.matrix[3] = 0
        self.assertTrue(self.wait_for(lambda: self.visuals[-1] == 0))

        # Menu = TG(5) toggles the numpad layer on and off
        self.hid.matrix[3] = bit(10)
        self.assertTrue(self.wait_for(lambda: 5 in self.visuals))
        self.hid.matrix[3] = 0
        time.sleep(0.15)
        self.assertEqual(self.visuals[-1], 5)            # stays on
        # hold longer than one poll (160 ms), or the tap falls between
        # two polls and the firmware-true toggle is never seen
        self.hid.matrix[3] = bit(10)
        time.sleep(0.3)
        self.hid.matrix[3] = 0
        self.assertTrue(self.wait_for(lambda: self.visuals[-1] == 0))

    def test_hidden_overlay_sends_nothing_and_wakes_up(self):
        self.start_ready()
        self.assertTrue(self.wait_for(lambda: self.visuals))
        self.settings.set("hidden", True)
        self.assertTrue(self.wait_for(lambda: STATE_SLEEP in self.states))
        time.sleep(0.2)                                   # a last poll may be out
        sent = len(self.hid.writes)
        time.sleep(0.7)
        self.assertEqual(len(self.hid.writes), sent)     # asleep: no request
        self.settings.set("hidden", False)
        self.assertTrue(self.wait_for(
            lambda: self.states.count(STATE_READY) >= 2))
        self.assertTrue(self.wait_for(lambda: len(self.hid.writes) > sent + 3))

    def test_locked_keyboard_waits_for_the_unlock_request(self):
        self.worker.start()                               # locked, as after power-on
        self.assertTrue(self.wait_for(lambda: STATE_LOCKED in self.states))
        time.sleep(0.6)
        self.assertEqual(self.requests(self.MATRIX), 0)  # never polled
        self.assertEqual(self.requests(self.STATUS), 1)  # asked once, then never
        self.assertEqual(self.requests(b"\xfe\x06"), 0)  # countdown not armed
        self.worker.request_unlock()                      # the click
        self.assertTrue(self.wait_for(
            lambda: STATE_UNLOCKING in self.states))
        self.assertEqual(self.requests(b"\xfe\x06"), 1)  # armed once
        self.assertTrue(self.wait_for(lambda: self.requests(b"\xfe\x07") > 2))
        self.assertTrue(self.hid.in_progress)            # the keys were not held
        self.hid.unlocked, self.hid.in_progress = True, False   # held ~5 s
        self.assertTrue(self.wait_for(lambda: STATE_READY in self.states))
        self.assertTrue(self.wait_for(lambda: self.requests(self.MATRIX) > 3))
        self.assertNotIn(b"\xfe\x08", [bytes(w[:2]) for w in self.hid.writes])

    def test_no_countdown_for_a_keyboard_unlocked_in_vial(self):
        self.worker.start()
        self.assertTrue(self.wait_for(lambda: STATE_LOCKED in self.states))
        self.hid.unlocked = True                          # the user did it in Vial
        time.sleep(0.3)
        self.assertEqual(self.requests(self.MATRIX), 0)  # still not probed
        self.worker.reconnect()                           # the tray's action
        self.assertTrue(self.wait_for(lambda: STATE_READY in self.states))
        self.assertTrue(self.wait_for(lambda: self.requests(self.MATRIX) > 3))
        self.assertNotIn(b"\xfe\x06", [bytes(w[:2]) for w in self.hid.writes])

    def test_silence_ends_the_session_and_nothing_is_retried(self):
        self.start_ready()
        self.assertTrue(self.wait_for(lambda: self.visuals))
        self.hid.silent = True                            # keyboard is gone
        self.assertTrue(self.wait_for(
            lambda: STATE_DISCONNECTED in self.states, timeout=8.0))
        time.sleep(0.3)
        sent = len(self.hid.writes)
        time.sleep(0.8)
        self.assertEqual(len(self.enum_calls), 1)        # looked for once
        self.assertEqual(len(self.hid.writes), sent)     # nothing sent after
        self.hid.silent = False
        self.worker.reconnect()                           # only on request
        self.assertTrue(self.wait_for(
            lambda: self.states.count(STATE_READY) >= 2))
        self.assertEqual(len(self.enum_calls), 2)

    def test_missing_keyboard_is_looked_for_once(self):
        import layerhud.device_worker as dw
        dw.enumerate_vial_paths = lambda: (self.enum_calls.append(1), [])[1]
        self.worker.start()
        self.assertTrue(self.wait_for(lambda: STATE_DISCONNECTED in self.states))
        time.sleep(0.8)
        self.assertEqual(len(self.enum_calls), 1)
        self.assertIn("no_interface", self.hints)


class TestSettingsDialog(unittest.TestCase):
    def test_poll_interval_is_stored(self):
        settings = temp_settings()
        self.assertEqual(settings.get("poll_ms"), 60)    # the default
        dlg = SettingsDialog(settings)
        dlg.poll.setValue(120)
        dlg.accept()
        self.assertEqual(settings.get("poll_ms"), 120)

    def test_dialog_stays_on_top(self):
        """The overlay is always-on-top; without this flag the settings
        dialog opens underneath it (and under other foreground windows)."""
        dlg = SettingsDialog(temp_settings())
        self.assertTrue(bool(dlg.windowFlags() & Qt.WindowStaysOnTopHint))


class TestRawKeyListener(unittest.TestCase):
    """The real listener thread, on Windows (no key injection needed)."""

    def setUp(self):
        import sys
        if sys.platform != "win32":
            self.skipTest("Windows only")

    def test_thread_survives_setup_and_creates_its_window(self):
        """The passive path was once killed at startup: a 64-bit hInstance
        passed through a ctypes call without argtypes raised OverflowError
        inside QThread.run, the thread died, and no normal key ever
        highlighted - silently. Assert the setup completes instead."""
        from layerhud.key_listener import RawKeyListener
        listener = RawKeyListener()
        listener.start()
        try:
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if listener._hwnd is not None:
                    break
                time.sleep(0.02)
            self.assertTrue(listener.isRunning())
            self.assertIsNotNone(listener._hwnd,
                                 "listener window was never created")
        finally:
            listener.stop()
            listener.wait(2000)
        self.assertTrue(listener.isFinished())

    def test_failed_registration_is_reported(self):
        """A dead listener must not be silent again: sigFailed carries the
        reason so the tray can show it."""
        import ctypes
        from PySide6.QtCore import QCoreApplication
        from layerhud.key_listener import RawKeyListener
        app = QCoreApplication.instance()
        # the window class is registered once per process; force this run
        # down the registration path even if an earlier test did it already
        registered = RawKeyListener._class_registered
        RawKeyListener._class_registered = False
        listener = RawKeyListener()
        failures = []
        listener.sigFailed.connect(failures.append)
        saved = ctypes.windll.user32.RegisterClassW
        ctypes.windll.user32.RegisterClassW = lambda *_args: 0
        try:
            listener.start()
            self.assertTrue(listener.wait(3000))    # run() returns early
        finally:
            ctypes.windll.user32.RegisterClassW = saved
            RawKeyListener._class_registered = registered
        self.assertIsNone(listener._hwnd)
        for _ in range(50):                          # drain queued signal
            app.processEvents()
            if failures:
                break
            time.sleep(0.02)
        self.assertEqual(failures, ["RegisterClassW failed"])


if __name__ == "__main__":
    unittest.main()
