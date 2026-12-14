"""Tray icon: status, keymap source, overlay toggles, exit."""

import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap, QPen
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

STATE_LABELS = {
    "passive": "设备：纯被动监听（层信号键，不发送请求）",
    "disconnected": "设备：未连接（可点“连接键盘”重试）",
    "locked": "设备：已锁定（点一下浮窗，或点“解锁键盘”）",
    "unlocking": "设备：正在解锁…",
    "ready": "设备：已连接",
    "sleep": "设备：休眠（悬浮显示已关闭，不发送请求）",
}

COLORS = {"passive": "#4caf7d",
          "ready": "#4c8bf5", "locked": "#e6b450", "unlocking": "#e6b450",
          "sleep": "#77777f"}


def make_icon(color="#4c8bf5"):
    pm = QPixmap(64, 64)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor("#45454c"), 2))
    p.setBrush(QColor("#17171a"))
    p.drawRoundedRect(4, 12, 56, 40, 10, 10)
    p.setPen(QPen(QColor(color), 2))
    p.setBrush(QColor(color))
    for x, y in ((14, 26), (28, 26), (42, 26), (14, 38), (28, 38)):
        p.drawRoundedRect(x, y, 8, 8, 2, 2)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(42, 38, 12, 8, 2, 2)
    p.end()
    return QIcon(pm)


class Tray(QObject):
    pick_file_requested = Signal()
    reload_requested = Signal()
    reconnect_requested = Signal()
    unlock_requested = Signal()
    show_toggled = Signal(bool)
    click_through_toggled = Signal(bool)
    always_show_toggled = Signal(bool)
    live_toggled = Signal(bool)
    poll_toggled = Signal(bool)
    sound_toggled = Signal(bool)
    quit_requested = Signal()

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self._last_hint = ("", 0.0)
        self._device_text = STATE_LABELS["disconnected"]
        self.tray = QSystemTrayIcon(make_icon())
        self.tray.setToolTip("LayerHUD \u2014 QMK \u5206\u5c42\u60ac\u6d6e\u952e\u76d8")

        # one menu for both entry points: the tray icon and a right-click
        # on the overlay (see Overlay.set_context_menu)
        menu = self.menu = QMenu()
        self.status_action = QAction(self._device_text)
        self.status_action.setEnabled(False)
        menu.addAction(self.status_action)
        self.note_action = QAction("")
        self.note_action.setEnabled(False)
        self.note_action.setVisible(False)
        menu.addAction(self.note_action)
        menu.addSeparator()

        # the program never looks for the keyboard by itself after start
        self.act_connect = QAction("连接键盘")
        self.act_connect.setToolTip("重新找一次键盘并连接（平时不会自动探测）")
        self.act_connect.triggered.connect(self.reconnect_requested)
        menu.addAction(self.act_connect)

        # the unlock countdown only runs when the user asks for it
        self.act_unlock = QAction("解锁键盘")
        self.act_unlock.setToolTip("开始解锁倒计时：按住浮窗高亮的键约 5 秒。"
                                   "开始后请按完，否则 Vial 会连不上")
        self.act_unlock.triggered.connect(self.unlock_requested)
        menu.addAction(self.act_unlock)
        menu.addSeparator()

        self.act_pick = QAction("选择键位文件\u2026")
        self.act_pick.triggered.connect(self.pick_file_requested)
        menu.addAction(self.act_pick)

        self.act_reload = QAction("重新载入键位")
        self.act_reload.triggered.connect(self.reload_requested)
        menu.addAction(self.act_reload)
        menu.addSeparator()

        self.act_show = QAction("显示悬浮键盘")
        self.act_show.setCheckable(True)
        self.act_show.setChecked(not settings.get("hidden"))
        self.act_show.toggled.connect(self.show_toggled)
        menu.addAction(self.act_show)

        self.act_click = QAction("鼠标穿透悬浮窗")
        self.act_click.setCheckable(True)
        self.act_click.setChecked(bool(settings.get("click_through")))
        self.act_click.toggled.connect(self.click_through_toggled)
        menu.addAction(self.act_click)

        self.act_always = QAction("总是显示（含默认层）")
        self.act_always.setCheckable(True)
        self.act_always.setChecked(bool(settings.get("always_show")))
        self.act_always.toggled.connect(self.always_show_toggled)
        menu.addAction(self.act_always)

        self.act_live = QAction("直接读取键盘键位（不用 JSON 文件）")
        self.act_live.setCheckable(True)
        self.act_live.setChecked(bool(settings.get("live_keymap")))
        self.act_live.toggled.connect(self.live_toggled)
        menu.addAction(self.act_live)

        # the two modes never mix: this one reads layers and highlights from
        # the keyboard's matrix (it sends requests); the default, passive
        # mode only listens to the keys Windows receives
        self.act_poll = QAction("矩阵轮询（原版固件）")
        self.act_poll.setCheckable(True)
        self.act_poll.setChecked(bool(settings.get("matrix_polling")))
        self.act_poll.setToolTip("连接键盘并读取矩阵，用来显示层和按键高亮。\n"
                                 "默认关闭：纯被动模式只监听按键事件，"
                                 "不向键盘发送任何请求")
        self.act_poll.toggled.connect(self.poll_toggled)
        menu.addAction(self.act_poll)

        self.act_sound = QAction("按键音效（打字声）")
        self.act_sound.setCheckable(True)
        self.act_sound.setChecked(bool(settings.get("sound")))
        self.act_sound.setToolTip("每次按下按键播放一声打字音，默认关闭")
        self.act_sound.toggled.connect(self.sound_toggled)
        menu.addAction(self.act_sound)
        menu.addSeparator()

        self.act_quit = QAction("退出程序")
        self.act_quit.triggered.connect(self.quit_requested)
        menu.addAction(self.act_quit)

        self.tray.setContextMenu(menu)
        self.tray.show()

    def set_state(self, code, _payload=None):
        self._device_text = STATE_LABELS.get(code, code)
        self.status_action.setText(self._device_text)
        self.tray.setIcon(make_icon(COLORS.get(code, "#77777f")))

    def set_note(self, text):
        """Second status line (e.g. a keymap mismatch warning)."""
        self.note_action.setText(text)
        self.note_action.setVisible(bool(text))

    def hint(self, text, repeat_after_s=30.0):
        """Balloon message; an identical message is not repeated at once."""
        now = time.monotonic()
        last_text, last_time = self._last_hint
        if text == last_text and now - last_time < repeat_after_s:
            return
        self._last_hint = (text, now)
        self.tray.showMessage("LayerHUD", text,
                              QSystemTrayIcon.Information, 8000)

    def set_shown(self, shown):
        self._set_checked(self.act_show, shown)

    def set_live(self, on):
        self._set_checked(self.act_live, on)

    def set_polling(self, on):
        self._set_checked(self.act_poll, on)

    def set_device_actions_enabled(self, on):
        """Passive-only mode never talks to the keyboard, so the device
        actions have nothing to act on."""
        for action in (self.act_connect, self.act_unlock, self.act_live):
            action.setEnabled(bool(on))

    def set_sound_enabled(self, on):
        """The typing sound comes from the passive key listener, which only
        runs in the passive mode."""
        self.act_sound.setEnabled(bool(on))

    def set_sound(self, on):
        self._set_checked(self.act_sound, on)

    @staticmethod
    def _set_checked(action, on):
        action.blockSignals(True)
        action.setChecked(on)
        action.blockSignals(False)

    def pick_file_default(self, last_dir):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            None, "选择 Vial 备份 JSON",
            last_dir, "Vial backup (*.json)")
        return path
