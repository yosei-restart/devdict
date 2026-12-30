"""设置窗口：把 SettingsForm 包一层对话框，逻辑全部复用（控制台也用它）。

设计取舍：
- 热键用 QKeySequenceEdit 录制，避免用户手写 pynput 语法出错；
- 表单本身在 settings_form.SettingsForm，弹窗与控制台共用，不会出现两套设置；
- 保存后由调用方落盘并重启热键监听，本窗口不直接持有监听器。
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import config

# re-export：测试与外部一直从本模块导入转换函数，保持向后兼容
from .hotkey import pynput_to_qt, qt_to_pynput  # noqa: F401
from .settings_form import SettingsForm


class SettingsDialog(QDialog):
    """热键 + 自动隐藏 + 气泡宽度 + 取词/记录/关闭方式开关。只读 `Settings`，点保存才写回。"""

    def __init__(self, settings: config.Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("DevDict 设置")
        self.setModal(True)
        self._settings = settings

        self.form = SettingsForm(settings, self)
        # 转发控件引用：app 与测试历史上直接访问 dlg.width_spin 等，保持可用
        self.hotkey_edit = self.form.hotkey_edit
        self.auto_hide_spin = self.form.auto_hide_spin
        self.width_spin = self.form.width_spin
        self.clipboard_check = self.form.clipboard_check
        self.drag_check = self.form.drag_check
        self.pause_hotkey_edit = self.form.pause_hotkey_edit
        self.log_text_check = self.form.log_text_check
        self.click_close_check = self.form.click_close_check
        self.dblclick_copy_check = self.form.dblclick_copy_check
        self.esc_close_check = self.form.esc_close_check
        self.outside_close_check = self.form.outside_close_check

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("保存")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        # 装进滚动区：屏幕高度不够时滚动查看，不让 Qt 压缩控件（压缩会让文字叠在一起）
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(self.form)

        layout = QVBoxLayout(self)
        layout.addWidget(area)
        layout.addWidget(buttons)
        self.setMinimumWidth(520)

    def result_settings(self) -> tuple[str, int]:
        """返回 (pynput 热键, 自动隐藏毫秒)。空热键表示沿用原值。"""
        return self.form.result_hotkey(), self.form.result_auto_hide_ms()

    def result_width(self) -> int:
        """气泡宽度（逻辑像素，已夹在 320–1200）。"""
        return self.form.result_width()

    def accept(self) -> None:  # noqa: D102 - Qt 重载
        # 四条关闭开关全关掉的话，气泡只能退出程序才消失——拦住，且不改动 settings
        if not self.form.at_least_one_close():
            QMessageBox.warning(
                self,
                "至少保留一种关闭方式",
                "四个关闭开关不能全部关掉，否则气泡只能退出程序才消失。请至少勾选一个。",
            )
            return
        if not self.form.protocol_supported():
            QMessageBox.warning(
                self,
                "这个协议还没实现",
                "「API 协议」里只有 OpenAI Chat Completions 已经实现，"
                "其它协议选了也不会生效。请改回 OpenAI Chat Completions 再保存。",
            )
            return
        if self.form.hotkeys_conflict():
            QMessageBox.warning(
                self,
                "热键重复",
                "「暂停热键」和取词热键（或备用热键）是同一个组合。"
                "同一个键不能干两件事，请给暂停热键换一个组合，或留空不占键。",
            )
            return
        self.form.apply_to(self._settings)
        super().accept()
