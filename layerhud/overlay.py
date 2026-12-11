"""Frameless always-on-top overlay window (click does not steal focus).

Draws the board geometry + the active layer's keycaps in a Vial-like dark
theme, highlights pressed keys, and offers a small drag handle / buttons.
"""

import ctypes
import ctypes.wintypes as w

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000

TITLE_H = 22.0           # px, title bar (not scaled)
PAD = 6.0                # padding around caps (scaled)
GAP = 0.12               # gap between caps, in key units
BASE_UNIT = 64.0         # logical px per key unit at scale 1.0

BG = QColor("#17171a")
TITLE_BG = QColor("#1f1f23")
CAP = QColor("#34343a")
CAP_BORDER = QColor("#45454c")
CAP_NONE = QColor("#202024")
CAP_PRESSED = QColor("#4c8bf5")
CAP_FLASH = QColor("#7aa2f7")
CAP_TRANSPARENT_TEXT = QColor("#8f8f98")
TEXT = QColor("#e8e8ec")
TEXT_DIM = QColor("#9a9aa2")
ACCENT = QColor("#e6b450")
UNLOCK_PULSE = QColor("#c678dd")

UNLOCK_HINT_TITLE = "键盘已锁定 \u2014 点一下浮窗开始解锁"
UNLOCK_RUN_TITLE = "解锁键盘 \u2014 按住高亮的键约 5 秒"

_user32 = ctypes.windll.user32
_user32.GetWindowLongPtrW.restype = ctypes.c_longlong
_user32.GetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int]
_user32.SetWindowLongPtrW.restype = ctypes.c_longlong
_user32.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_longlong]
_user32.SetWindowPos.restype = w.BOOL
_user32.SetWindowPos.argtypes = [w.HWND, ctypes.c_void_p, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_uint]


def apply_exstyle(hwnd, add, remove=0):
    style = _user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    style = (style | add) & ~remove
    _user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)
    return style


def set_topmost(hwnd):
    """Put the window at the top of the topmost band without activating it."""
    flags = 0x0001 | 0x0002 | 0x0010 | 0x0040   # NOSIZE | NOMOVE | NOACTIVATE
    #                                           | SHOWWINDOW
    _user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, flags)


def _fit_font(text, max_width, start_px, min_px=8):
    """Font for `text` that fits in max_width: shrink instead of elide, so a
    label like "NumLock" or "MW_CH" is never cut off on a 1u cap."""
    size = max(min_px, int(start_px))
    font = QFont("Segoe UI")
    font.setPixelSize(size)
    while size > min_px and \
            QFontMetricsF(font).horizontalAdvance(text) > max_width:
        size -= 1
        font.setPixelSize(size)
    return font


class Overlay(QWidget):
    hide_requested = Signal()
    settings_requested = Signal()
    moved_by_user = Signal(int, int)
    unlock_requested = Signal()     # a click on the "keyboard is locked" screen

    def __init__(self, settings):
        super().__init__(None,
                         Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.Tool)
        self.settings = settings
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)

        self.board = None        # BoardGeometry
        self.context_menu = None  # shown on right-click (the tray's menu)
        self.labels = {}         # (row,col) -> (main, top, transparent, empty)
        self.layer_no = 0
        self.title = "LayerHUD"
        self.pressed = frozenset()
        self.flashes = frozenset()
        self.unlock_mode = False        # showing the "keyboard is locked" screen
        self.unlock_keys = set()        # {(r, c)} of the keys to hold
        self.unlock_progress = 0.0      # countdown, 0..1 (0 = not started)
        self.unlock_running = False     # countdown asked for and under way

        self._placed = False    # a window position has been chosen
        self._hide_timer = QTimer(self, singleShot=True)
        self._hide_timer.timeout.connect(self._do_hide)
        self._fade_timer = QTimer(self, interval=16)
        self._fade_timer.timeout.connect(self._fade_tick)
        self._drag_off = None
        self._fade_direction = 0
        self._button_close = QRectF()
        self._button_gear = QRectF()

    # ------------------------------------------------------------ settings
    @property
    def opacity_target(self):
        """Read on every use so the settings dialog takes effect at once."""
        try:
            return min(1.0, max(0.05, float(self.settings.get("opacity", 1.0))))
        except (TypeError, ValueError):
            return 0.95

    @property
    def unit_px(self):
        """Pixel size of one key unit (fixed base x zoom, never wider
        than the screen)."""
        scale = float(self.settings.get("scale", 1.0) or 1.0)
        unit = BASE_UNIT * scale
        screen = QGuiApplication.primaryScreen()
        if screen is not None and self.board is not None:
            avail = screen.availableGeometry()
            unit = min(unit,
                       (avail.width() - 24) / (self.board.width_u + GAP),
                       (avail.height() - 80) / (self.board.height_u + GAP))
        return max(8.0, unit)

    # ------------------------------------------------------------- content
    def set_board(self, board, label_lookup):
        """label_lookup(row, col) -> (main, top, transparent, empty)."""
        self.board = board
        self.labels = {key.pos: label_lookup(key.row, key.col)
                       for key in board.keys}
        self._refit()

    def set_layer_content(self, layer_no, title):
        self.layer_no = layer_no
        if title != self.title:
            self.title = title
            self.update()

    def set_context_menu(self, menu):
        """Menu to pop up when the overlay is right-clicked."""
        self.context_menu = menu

    def set_visuals(self, pressed, flashes):
        if pressed != self.pressed or flashes != self.flashes:
            self.pressed = pressed
            self.flashes = flashes
            self.update()

    def set_unlock(self, mode, keys=None, progress=0.0, running=False):
        """Show (mode) or drop the "keyboard is locked" screen: the keys to
        hold stand out, everything else goes dark. `running` means the
        countdown was asked for, `progress` how far it got."""
        self.unlock_mode = mode
        self.unlock_keys = set(keys or ())
        self.unlock_progress = progress
        self.unlock_running = running
        self.update()

    # -------------------------------------------------------------- window
    def show_overlay(self, instant=False):
        self._hide_timer.stop()
        if not self._placed or not self._on_screen():
            self._place_initial()
            self._placed = True
        target = self.opacity_target
        self.setWindowOpacity(target if instant else 0.0)
        self._fade_direction = 1
        self.show()
        if instant:
            self._fade_timer.stop()
        else:
            self._fade_timer.start()
        self.apply_win32_style()
        try:
            set_topmost(int(self.winId()))
        except Exception:
            pass

    def request_hide(self):
        self._hide_timer.start(150)

    def _do_hide(self):
        if self.settings.get("always_show"):
            return
        self._fade_direction = -1
        self._fade_timer.start()

    def cancel_hide(self):
        self._hide_timer.stop()
        if not self.isVisible():
            self.show_overlay()

    def apply_win32_style(self):
        try:
            hwnd = int(self.winId())
            click_through = bool(self.settings.get("click_through"))
            add = WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
            if click_through:
                add |= WS_EX_TRANSPARENT | WS_EX_LAYERED
            apply_exstyle(hwnd, add,
                          0 if click_through else WS_EX_TRANSPARENT)
        except Exception:
            pass

    def set_click_through(self, enabled):
        self.settings.set("click_through", enabled)
        self.apply_win32_style()

    # -------------------------------------------------------------- layout
    def _content_size(self):
        unit = self.unit_px
        w = self.board.width_u * unit + PAD * 2 if self.board else 200
        h = self.board.height_u * unit + PAD * 2 if self.board else 100
        return QSize(int(w), int(h + TITLE_H))

    def _refit(self):
        if self.board is None:
            return
        self.resize(self._content_size())
        if self._placed:
            self._keep_on_screen()
        self.update()

    def _place_initial(self):
        pos = self.settings.get("pos")
        rect = QRect(QPoint(*pos), self.size()) if pos else None
        if rect is not None:
            screen = QGuiApplication.screenAt(rect.topLeft())
            if screen is not None and screen.availableGeometry().contains(rect):
                self.move(rect.topLeft())
                return
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry()
        x = avail.x() + (avail.width() - self.width()) // 2
        y = avail.bottom() - self.height() - 24
        self.move(max(avail.x(), x), max(avail.y(), y))

    def _on_screen(self):
        """True while the title bar is reachable on some monitor (a window
        parked partly off-screen on purpose is left alone)."""
        bar = QPoint(self.x() + self.width() // 2, self.y() + int(TITLE_H // 2))
        return QGuiApplication.screenAt(bar) is not None

    def _keep_on_screen(self):
        if not self._on_screen():
            self._place_initial()

    def reflow(self):
        """Settings changed: size, opacity and window style all follow."""
        self._refit()
        if self.isVisible() and not self._fade_timer.isActive():
            self.setWindowOpacity(self.opacity_target)
        self.apply_win32_style()

    # --------------------------------------------------------------- paint
    def _cap_rect(self, key, unit):
        x = PAD + key.x * unit + GAP * unit / 2
        y = TITLE_H + PAD + key.y * unit + GAP * unit / 2
        wd = key.w * unit - GAP * unit
        ht = key.h * unit - GAP * unit
        return QRectF(x, y, wd, ht)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        total = QRectF(0, 0, self.width(), self.height())
        p.setPen(QPen(CAP_BORDER, 1))
        p.setBrush(BG)
        p.drawRoundedRect(total, 8, 8)
        self._paint_titlebar(p)
        if self.board is None:
            return
        unit = self.unit_px
        for key in self.board.keys:
            rect = self._cap_rect(key, unit)
            if self.unlock_mode:
                self._paint_unlock_cap(p, rect, key.pos)
            else:
                self._paint_keycap(p, rect, key.pos)

    def _paint_titlebar(self, p):
        bar = QRectF(0, 0, self.width(), TITLE_H)
        p.setPen(Qt.NoPen)
        p.setBrush(TITLE_BG)
        p.drawRoundedRect(bar, 8, 8)
        p.setClipRect(bar)

        font = QFont("Segoe UI", 8)
        p.setFont(font)

        self._button_gear = QRectF(6, 2, 16, 18)
        p.setPen(QPen(TEXT_DIM, 1))
        p.drawText(self._button_gear, Qt.AlignCenter, "\u2699")

        label = self.title
        if self.unlock_mode:
            label = UNLOCK_RUN_TITLE if self.unlock_running \
                else UNLOCK_HINT_TITLE
        p.setPen(QPen(TEXT_DIM, 1))
        p.drawText(QRectF(26, 0, self.width() - 70, TITLE_H),
                   Qt.AlignVCenter | Qt.AlignLeft, label)

        self._button_close = QRectF(self.width() - 24, 2, 18, 18)
        p.drawText(self._button_close, Qt.AlignCenter, "\u2715")

        if self.unlock_mode and self.unlock_running:
            # countdown, as a bar along the title bar's bottom edge
            wd = (self.width() - 16) * max(0.0, min(1.0, self.unlock_progress))
            p.setPen(Qt.NoPen)
            p.setBrush(UNLOCK_PULSE)
            p.drawRect(QRectF(8, TITLE_H - 3, wd, 2))
        p.setClipping(False)

    def _paint_keycap(self, p, rect, pos):
        main, top, transparent, empty = self.labels.get(
            pos, ("", "", False, True))
        is_pressed = pos in self.pressed
        is_flash = pos in self.flashes
        active = is_pressed or is_flash

        if empty:
            # no function on this key: a dark blank cap
            p.setPen(QPen(CAP_PRESSED if active else CAP_NONE, 1))
            p.setBrush(QColor(76, 139, 245, 70) if active else CAP_NONE)
            p.drawRoundedRect(rect, 4, 4)
            return

        p.setPen(QPen(CAP_BORDER, 1))
        if is_pressed:
            p.setBrush(CAP_PRESSED)
        elif is_flash:
            p.setBrush(CAP_FLASH)
        else:
            p.setBrush(CAP)
        p.drawRoundedRect(rect, 4, 4)

        if not main and not top:
            return
        h = rect.height()
        wd = rect.width()
        color = QColor("#ffffff") if active else (
            CAP_TRANSPARENT_TEXT if transparent else TEXT)
        if top:
            p.setFont(_fit_font(top, wd - 8, h * 0.22))
            p.setPen(QPen(QColor("#c9c9d0") if not (active or transparent)
                          else color, 1))
            p.drawText(rect.adjusted(4, 1, -4, 0),
                       Qt.AlignTop | Qt.AlignLeft, top)
        p.setFont(_fit_font(main, wd - 10, h * (0.32 if top else 0.40)))
        p.setPen(QPen(color, 1))
        # with a top label the main text sits a little below centre
        area = rect.adjusted(2, h * (0.10 if top else 0.02), -2, -h * 0.04)
        p.drawText(area, Qt.AlignCenter, main)
        if transparent:
            # small marker that the cap inherits from a lower layer
            p.drawText(rect.adjusted(2, 0, -4, -2),
                       Qt.AlignBottom | Qt.AlignRight, "\u25bd")

    # -------------------------------------------------------------- unlock
    def _paint_unlock_cap(self, p, rect, pos):
        """The "keyboard is locked" screen: the two keys to hold stand out,
        the rest of the board goes dark."""
        main = self.labels.get(pos, ("", "", False, True))[0]
        held = pos in self.pressed
        if pos in self.unlock_keys:
            p.setPen(QPen(UNLOCK_PULSE if not held else ACCENT, 2))
            p.setBrush(CAP.lighter(160) if held else CAP)
            p.drawRoundedRect(rect, 4, 4)
            font = QFont("Segoe UI", 8)
            font.setPixelSize(max(9, int(rect.height() * 0.3)))
            p.setFont(font)
            p.setPen(QPen(TEXT, 1))
            p.drawText(rect, Qt.AlignCenter, main)
        else:
            p.setPen(QPen(CAP_NONE, 1))
            p.setBrush(CAP_NONE)
            p.drawRoundedRect(rect, 4, 4)

    # --------------------------------------------------------------- mouse
    def _hit_title(self, pos):
        return pos.y() <= TITLE_H

    def _popup_menu(self, global_pos):
        if self.context_menu is not None and not self.context_menu.isVisible():
            self.context_menu.popup(global_pos)

    def contextMenuEvent(self, ev):
        # Windows asks for the context menu on right-button release
        self._popup_menu(ev.globalPos())
        ev.accept()

    def mousePressEvent(self, ev):
        pos = ev.position()
        left = ev.button() == Qt.LeftButton
        if left and self._button_close.contains(pos):
            self.hide_requested.emit()
            ev.accept()
            return
        if left and self._button_gear.contains(pos):
            self.settings_requested.emit()
            return
        if left and self.unlock_mode:
            # the countdown only runs when the user asks for it
            self.unlock_requested.emit()
            ev.accept()
            return
        if left and self._hit_title(pos) and \
                not self.settings.get("click_through"):
            self._drag_off = QPoint(int(ev.globalPosition().x() - self.x()),
                                    int(ev.globalPosition().y() - self.y()))
            ev.accept()
            return
        ev.ignore()

    def mouseMoveEvent(self, ev):
        if self._drag_off is not None and \
                ev.buttons() & Qt.LeftButton and \
                not self.settings.get("click_through"):
            nx = int(ev.globalPosition().x() - self._drag_off.x())
            ny = int(ev.globalPosition().y() - self._drag_off.y())
            self.move(nx, ny)
            ev.accept()
            return
        ev.ignore()

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.RightButton:
            self._popup_menu(ev.globalPosition().toPoint())
            ev.accept()
            return
        if self._drag_off is not None:
            self._drag_off = None
            self.moved_by_user.emit(self.x(), self.y())
            ev.accept()
            return
        ev.ignore()

    def mouseDoubleClickEvent(self, ev):
        if not self._hit_title(ev.position()):
            self.settings_requested.emit()
            ev.accept()
            return
        super().mouseDoubleClickEvent(ev)

    # ---------------------------------------------------------------- fade
    def _fade_tick(self):
        cur = self.windowOpacity()
        step = 0.12
        if self._fade_direction > 0:
            target = self.opacity_target
            cur = min(target, cur + step)
            self.setWindowOpacity(cur)
            if cur >= target:
                self._fade_timer.stop()
        else:
            cur = max(0.0, cur - step)
            self.setWindowOpacity(cur)
            if cur <= 0.0:
                self._fade_timer.stop()
                self.hide()
