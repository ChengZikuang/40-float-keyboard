"""Small settings dialog (poll interval / scale / opacity / tapping term /
toggles)."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QHBoxLayout,
                               QLabel, QPushButton, QSlider, QSpinBox)


class SettingsDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.reset_position = False
        self.setWindowTitle("设置 — LayerHUD")
        self.setMinimumWidth(380)
        # the overlay is always-on-top; without this flag the dialog opens
        # underneath it (and under any other foreground window)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)

        form = QFormLayout(self)

        self.poll = QSpinBox()
        self.poll.setRange(10, 1000)
        self.poll.setSuffix(" ms")
        try:
            self.poll.setValue(int(float(settings.get("poll_ms", 60) or 60)))
        except (TypeError, ValueError):
            self.poll.setValue(60)
        self.poll.setToolTip(
            "两次读取矩阵请求之间的间隔，所有状态下都保持不变。\n"
            "矩阵轮询模式下，层和按键高亮都来自读取矩阵。\n"
            "部分固件在轮询时可能出现延迟（例如约 1 秒的卡顿），\n"
            "调大间隔可以减轻；但快速轻敲（如 TG）可能落在两次\n"
            "轮询之间而被漏掉。")
        form.addRow("轮询间隔", self.poll)

        self.scale = QDoubleSpinBox()
        self.scale.setRange(0.3, 3.0)
        self.scale.setSingleStep(0.1)
        self.scale.setSuffix(" x")
        self.scale.setValue(float(settings.get("scale", 1.0) or 1.0))
        form.addRow("缩放", self.scale)

        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(30, 100)
        self.opacity.setValue(int(float(settings.get("opacity", 1.0)) * 100))
        self.opacity_text = QLabel("{}%".format(self.opacity.value()))
        self.opacity_text.setMinimumWidth(40)
        self.opacity.valueChanged.connect(
            lambda v: self.opacity_text.setText("{}%".format(v)))
        opacity_row = QHBoxLayout()
        opacity_row.addWidget(self.opacity, 1)
        opacity_row.addWidget(self.opacity_text)
        form.addRow("不透明度", opacity_row)

        self.tapping = QDoubleSpinBox()
        self.tapping.setRange(0.0, 500.0)
        self.tapping.setSingleStep(10.0)
        self.tapping.setSpecialValueText("自动（取自 Vial 备份 / 键盘）")
        self.tapping.setValue(float(settings.get("tapping_term", 0) or 0))
        self.tapping.setSuffix(" ms")
        form.addRow("按住切层的判定时间", self.tapping)

        self.click = QCheckBox("鼠标穿透（点不到悬浮窗）")
        self.click.setChecked(bool(settings.get("click_through")))
        form.addRow("", self.click)

        self.always = QCheckBox("默认层也一直显示")
        self.always.setChecked(bool(settings.get("always_show")))
        form.addRow("", self.always)

        self.live = QCheckBox("不读 JSON，直接显示键盘里存的键位")
        self.live.setChecked(bool(settings.get("live_keymap")))
        form.addRow("", self.live)

        self.sound = QCheckBox("按键音效（每次按下播放打字声）")
        self.sound.setChecked(bool(settings.get("sound")))
        form.addRow("", self.sound)

        self.sound_volume = QSlider(Qt.Horizontal)
        self.sound_volume.setRange(0, 150)
        try:
            volume = float(settings.get("sound_volume", 1.0) or 1.0)
        except (TypeError, ValueError):
            volume = 1.0
        self.sound_volume.setValue(int(round(volume * 100)))
        self.sound_volume_text = QLabel("{}%".format(self.sound_volume.value()))
        self.sound_volume_text.setMinimumWidth(40)
        self.sound_volume.valueChanged.connect(
            lambda v: self.sound_volume_text.setText("{}%".format(v)))
        sound_volume_row = QHBoxLayout()
        sound_volume_row.addWidget(self.sound_volume, 1)
        sound_volume_row.addWidget(self.sound_volume_text)
        form.addRow("音效音量", sound_volume_row)

        self.reset_pos = QPushButton("恢复默认位置")
        self.reset_pos.clicked.connect(self._reset_position)
        form.addRow("悬浮窗位置", self.reset_pos)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok |
                                   QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _reset_position(self):
        self.reset_position = True
        self.reset_pos.setText("已恢复（下次显示时居中靠下）")

    def accept(self):
        self.settings.update({
            "poll_ms": int(self.poll.value()),
            "scale": round(float(self.scale.value()), 2),
            "opacity": round(self.opacity.value() / 100.0, 2),
            "tapping_term": float(self.tapping.value()),
            "click_through": self.click.isChecked(),
            "always_show": self.always.isChecked(),
            "live_keymap": self.live.isChecked(),
            "sound": self.sound.isChecked(),
            "sound_volume": round(self.sound_volume.value() / 100.0, 2),
        })
        super().accept()
