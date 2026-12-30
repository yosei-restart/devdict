"""设置表单：弹窗（SettingsDialog）与控制台（ConsoleWindow）共用同一套控件。

抽出来的原因：两处如果各写一套，早晚会出现“弹窗能改、控制台改不了”的裂缝。
本模块只管控件与取值/写回，落盘与生效由调用方负责。
"""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QKeySequence, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import autofill, config
from .hotkey import pynput_to_qt, qt_to_pynput


class _ConnTestThread(QThread):
    """后台跑一次 test_connection：网络慢时不能把设置窗口卡死。"""

    done = Signal(bool, str)

    def __init__(self, settings: config.Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = settings

    def run(self) -> None:  # noqa: D102 - QThread 重载
        try:
            names = autofill.test_connection(self._settings)
        except Exception as exc:
            self.done.emit(False, str(exc))
            return
        if names:
            self.done.emit(True, "连接正常，可用模型：" + "、".join(names))
        else:
            self.done.emit(True, "连接正常（接口没返回模型列表，可直接保存后试补全）")


class SettingsForm(QWidget):
    """热键 / 自动隐藏 / 气泡宽度 / 取词开关 / 关闭方式。只读 `Settings`，`apply_to()` 才写回。"""

    def __init__(self, settings: config.Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = settings

        self.hotkey_edit = QKeySequenceEdit(QKeySequence(pynput_to_qt(settings.hotkey)))
        self.hotkey_edit.setToolTip("点一下输入框，直接按组合键即可录制（例：Ctrl+Alt+1）")

        self.auto_hide_spin = QSpinBox()
        self.auto_hide_spin.setRange(0, 600)
        self.auto_hide_spin.setSuffix(" 秒")
        self.auto_hide_spin.setSpecialValueText("不自动隐藏")
        self.auto_hide_spin.setValue(max(0, settings.auto_hide_ms // 1000))

        # 宽度单位是逻辑像素：高分屏下 Qt 会按缩放比自动放大，所以直接写像素
        self.width_spin = QSpinBox()
        self.width_spin.setRange(320, 1200)
        self.width_spin.setSingleStep(20)
        self.width_spin.setSuffix(" 像素")
        self.width_spin.setValue(max(320, min(settings.bubble_width, 1200)))
        self.width_spin.setToolTip("气泡总宽（含内边距）。屏幕太窄时会自动收窄。")

        # 详细记录：默认关；开启后命中时也把选中内容写进本地 query_log
        self.log_text_check = QCheckBox("记录查询原文（详细记录）")
        self.log_text_check.setChecked(bool(settings.log_query_text))
        self.log_text_check.setToolTip(
            "默认关闭。开启后，命中时也会把你选中的内容存进本地 devdict.log 与 "
            "devdict.db 的 query_log 表（仅在本机，不联网），便于事后分析你实际查了什么；"
            "关闭时命中不保存内容，只有查不到时才记下那个词。"
        )

        # 两种"不用按热键"的取词方式，默认都开；关掉后只剩热键可用
        self.clipboard_check = QCheckBox("复制后自动查询（在任何软件里 Ctrl+C 即查）")
        self.clipboard_check.setChecked(bool(settings.clipboard_watch))
        self.clipboard_check.setToolTip(
            "默认关闭。开启后，复制到的文本只要像标识符（字母开头、可带点号，如 sorted、"
            "os.path.join）就自动弹气泡；密码、长句、网址不会被查，也不会写进查询记录。"
        )
        self.drag_check = QCheckBox("划选后自动查询（拖选文字松手即查）")
        self.drag_check.setChecked(bool(settings.drag_lookup))
        self.drag_check.setToolTip(
            "默认开启。用鼠标拖选一段代码并松手就会自动查询；只认像代码的选区——"
            "中文句子、整段文章不会触发，位移小于 16 像素（点一下、拖窗口、拉滚动条）也不会。"
        )

        # 暂停/恢复取词的热键：留空就不占键，只用托盘菜单切换
        self.pause_hotkey_edit = QKeySequenceEdit(
            QKeySequence(pynput_to_qt(settings.pause_hotkey))
        )
        self.pause_hotkey_edit.setToolTip(
            "留空 = 不占键（默认），只用托盘菜单「暂停取词」。"
            "要热键的话点一下输入框按组合键，按一下暂停、再按一下恢复。"
        )

        # 关闭方式：四条独立开关，默认全开（与加开关前的行为一致）
        self.click_close_check = QCheckBox("单击气泡就关闭")
        self.click_close_check.setChecked(bool(settings.click_close))
        self.click_close_check.setToolTip(
            "默认开启。关掉后单击气泡不会关闭；这时可以用鼠标拖选气泡里的文字，"
            "再按 Ctrl+C 复制。"
        )
        self.dblclick_copy_check = QCheckBox("双击气泡复制全文")
        self.dblclick_copy_check.setChecked(bool(settings.dblclick_copy))
        self.dblclick_copy_check.setToolTip(
            "默认开启。双击气泡把全文复制到剪贴板并关闭气泡；关掉后双击不再复制全文，"
            "也就不会覆盖你刚拖选的内容。"
        )
        self.esc_close_check = QCheckBox("按 Esc 关闭")
        self.esc_close_check.setChecked(bool(settings.esc_close))
        self.esc_close_check.setToolTip(
            "默认开启。按 Esc 关闭气泡（全局监听，Esc 同时仍会传给前台软件）；关掉后 Esc 不关气泡。"
        )
        self.outside_close_check = QCheckBox("点击气泡外面就关闭")
        self.outside_close_check.setChecked(bool(settings.outside_close))
        self.outside_close_check.setToolTip(
            "默认开启。点气泡以外的任何位置都会收起气泡；关掉后气泡会一直留着，"
            "直到自动隐藏或按热键/Esc。"
        )
        close_box = QWidget()
        close_layout = QVBoxLayout(close_box)
        close_layout.setContentsMargins(0, 0, 0, 0)
        close_layout.setSpacing(4)
        for _c in (
            self.click_close_check,
            self.dblclick_copy_check,
            self.esc_close_check,
            self.outside_close_check,
        ):
            close_layout.addWidget(_c)

        # ---------- AI 补全：两个页签（常用提供商 / 自定义模型 API）----------
        # 两个页签展示的是同一份配置，改哪边另一边立刻同步（见 _mirror_text）。
        self._syncing = False       # 同步过程中的防环标志
        self._conn_thread = None    # 测试连接的后台线程，存引用防 GC

        self.api_provider_combo = QComboBox()
        for _p in autofill.PROVIDERS:
            self.api_provider_combo.addItem(_p["name"], _p["id"])
        self.api_provider_combo.setToolTip(
            "选一个内置提供商，接口地址与候选模型会自动填好；"
            "要填自己的地址，切到「自定义模型 API」页签。"
        )
        self.api_provider_combo.currentIndexChanged.connect(self._on_provider_changed)

        self.api_key_edit = QLineEdit(settings.api_key)
        self.api_key_edit.setEchoMode(QLineEdit.Password)
        self.api_key_edit.setPlaceholderText("sk-...")
        self.api_key_edit.setToolTip(
            "你自己的 Key，只写在本机 settings.json，不上传任何地方。"
            "每次补全消耗 1 次接口调用，费用由你的账号承担。"
        )

        self.api_model_combo = QComboBox()
        self.api_model_combo.setEditable(True)
        self.api_model_combo.setToolTip("候选模型来自所选提供商，也可以直接输入别的模型名。")

        self.api_base_hint = QLabel("")
        self.api_base_hint.setStyleSheet("color:#3b4451;font-size:12px")
        self.api_base_hint.setWordWrap(True)

        quick = QWidget()
        quick_form = QFormLayout(quick)
        quick_form.setContentsMargins(8, 8, 8, 8)
        quick_form.addRow("提供商", self.api_provider_combo)
        quick_form.addRow("API 密钥", self.api_key_edit)
        quick_form.addRow("模型", self.api_model_combo)
        quick_form.addRow("", self.api_base_hint)

        self.api_base_edit = QLineEdit(settings.api_base)
        self.api_base_edit.setPlaceholderText("https://api.deepseek.com/v1")
        self.api_base_edit.setToolTip(
            "OpenAI 兼容接口地址，通常要带 /v1。DeepSeek、Kimi、通义、"
            "Ollama（http://127.0.0.1:11434/v1）都用这一套。"
        )

        # 协议：只把 OpenAI Chat Completions 做成可选，其余置灰（未实现就不给假选项）
        self.api_protocol_combo = QComboBox()
        _pm = QStandardItemModel(self.api_protocol_combo)
        for _key, _label, _ok in autofill.PROTOCOLS:
            _item = QStandardItem(_label)
            _item.setData(_key, Qt.ItemDataRole.UserRole)
            if not _ok:
                _item.setFlags(_item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            _pm.appendRow(_item)
        self.api_protocol_combo.setModel(_pm)
        self.api_protocol_combo.setToolTip(
            "本期只实现了 OpenAI Chat Completions；灰掉的协议还没做，选了也不会生效。"
        )

        self.api_key_edit_custom = QLineEdit(settings.api_key)
        self.api_key_edit_custom.setEchoMode(QLineEdit.Password)
        self.api_key_edit_custom.setPlaceholderText("sk-...")
        self.api_model_edit = QLineEdit(settings.api_model)
        self.api_model_edit.setPlaceholderText("deepseek-chat")
        self.api_model_edit.setToolTip("模型名要与接口地址匹配，例如 deepseek-chat、qwen-plus。")
        self.api_timeout_spin = QSpinBox()
        self.api_timeout_spin.setRange(5, 120)
        self.api_timeout_spin.setSuffix(" 秒")
        self.api_timeout_spin.setValue(max(5, min(int(settings.api_timeout_s or 30), 120)))
        self.api_timeout_spin.setToolTip("单次请求超时。网络慢或本地大模型可调大。")

        self.api_test_btn = QPushButton("测试连接")
        self.api_test_btn.setToolTip("只列一次可用模型，不发补全请求，不产生 token 费用。")
        self.api_test_btn.clicked.connect(self._on_test_connection)
        self.api_test_label = QLabel("")
        self.api_test_label.setWordWrap(True)
        self.api_test_label.setStyleSheet("font-size:12px;color:#5f6a78")

        custom = QWidget()
        custom_form = QFormLayout(custom)
        custom_form.setContentsMargins(8, 8, 8, 8)
        custom_form.addRow("API 地址", self.api_base_edit)
        custom_form.addRow("API 协议", self.api_protocol_combo)
        custom_form.addRow("API 密钥", self.api_key_edit_custom)
        custom_form.addRow("模型名", self.api_model_edit)
        custom_form.addRow("超时", self.api_timeout_spin)
        custom_form.addRow("", self.api_test_btn)
        custom_form.addRow("", self.api_test_label)

        self.ai_tabs = QTabWidget()
        self.ai_tabs.addTab(quick, "常用提供商")
        self.ai_tabs.addTab(custom, "自定义模型 API")

        # 同一份配置的两处视图：互相镜像，避免两个页签各写一份打起架
        self._mirror_text(self.api_key_edit, self.api_key_edit_custom)
        self.api_model_combo.currentTextChanged.connect(self._on_model_combo_changed)
        self.api_model_edit.textChanged.connect(self._on_model_edit_changed)

        form = QFormLayout()
        form.addRow("取词热键", self.hotkey_edit)
        form.addRow("自动隐藏", self.auto_hide_spin)
        form.addRow("气泡宽度", self.width_spin)
        form.addRow("复制即查", self.clipboard_check)
        form.addRow("划选即查", self.drag_check)
        form.addRow("暂停热键", self.pause_hotkey_edit)
        form.addRow("关闭方式", close_box)
        form.addRow("隐私", self.log_text_check)

        # 以前是一大段挤在一起的浅灰文字（#9aa4b2），既难读又容易读漏，这里改成
        # 一条一段、关键词加粗、正文深色；内容也按代码实情修正（热键不会自动切换）。
        # 用 QTextBrowser 而不是 QLabel：富文本 QLabel 只按单行算 sizeHint，放进布局
        # 会被裁掉下半截（实测 6 条只剩 5 条），QTextBrowser 能按文档实际高度自适应。
        hint = QTextBrowser()
        hint.setFrameShape(QFrame.NoFrame)
        hint.setStyleSheet("QTextBrowser{background:transparent;border:none}")
        hint.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        hint.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        hint.document().setDocumentMargin(2)
        hint.setHtml(
            "<div style='color:#3b4451;font-size:12px'>"
            "<p style='margin:0 0 4px 0'><b>热键</b>　被占用不会自动换键，只有钩子启动失败才用备用键。</p>"
            "<p style='margin:0 0 4px 0'><b>划选</b>　只认单个函数：纯中文、超 200 字符、多函数都不弹。</p>"
            "<p style='margin:0 0 4px 0'><b>复制</b>　默认关（剪贴板常是密码）；气泡宽度 320–1200 像素。</p>"
            "<p style='margin:0 0 4px 0'><b>暂停</b>　热键留空不占键；按一下停 10 分钟、再按恢复，托盘同款。</p>"
            "<p style='margin:0 0 4px 0'><b>关闭</b>　四条开关至少留一条；要拖选气泡文字就关掉「单击就关闭」。</p>"
            "<p style='margin:0'><b>隐私</b>　默认不记选中内容，数据只在本机；AI 补全三项缺一不出入口。</p>"
            "</div>"
        )
        hint.document().documentLayout().documentSizeChanged.connect(
            lambda size: hint.setFixedHeight(int(size.height()) + 6)
        )

        ai_title = QLabel("AI 补全（未收录时的可选入口，用你自己的 API）")
        ai_title.setStyleSheet("color:#3b4451;font-size:12px;margin-top:6px")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(form)
        layout.addWidget(ai_title)
        layout.addWidget(self.ai_tabs)
        layout.addWidget(hint)

        self._sync_api_ui(settings)

    # ---------- AI 补全的交互 ----------
    def _mirror_text(self, a: QLineEdit, b: QLineEdit) -> None:
        """两个输入框互相同步：两个页签是同一份配置的两处视图。"""

        def push(src: QLineEdit, dst: QLineEdit) -> None:
            if self._syncing or src.text() == dst.text():
                return
            self._syncing = True
            try:
                dst.setText(src.text())
            finally:
                self._syncing = False

        a.textChanged.connect(lambda _t, s=a, d=b: push(s, d))
        b.textChanged.connect(lambda _t, s=b, d=a: push(s, a))

    def _on_model_combo_changed(self, text: str) -> None:
        if self._syncing or self.api_model_edit.text() == text:
            return
        self._syncing = True
        try:
            self.api_model_edit.setText(text)
        finally:
            self._syncing = False

    def _on_model_edit_changed(self, text: str) -> None:
        if self._syncing or self.api_model_combo.currentText() == text:
            return
        self._syncing = True
        try:
            self.api_model_combo.setCurrentText(text)
        finally:
            self._syncing = False

    def _on_provider_changed(self) -> None:
        """选中内置提供商 → 自动填地址与候选模型（已填的模型名不覆盖）。"""
        if self._syncing:
            return
        p = autofill.provider_by_id(self.api_provider_combo.currentData() or "")
        if p is not None:
            self._syncing = True
            try:
                self.api_base_edit.setText(p["base"])
                self.api_model_combo.clear()
                self.api_model_combo.addItems(list(p["models"]))
                if not self.api_model_edit.text().strip():
                    self.api_model_edit.setText(p["models"][0])
            finally:
                self._syncing = False
        self._refresh_api_hint()

    def _refresh_api_hint(self) -> None:
        base = self.api_base_edit.text().strip()
        if not base:
            self.api_base_hint.setText(
                "还没有接口地址：选上面的提供商，或到「自定义模型 API」页签自己填。"
            )
        elif self.api_provider_combo.currentData():
            self.api_base_hint.setText(f"接口地址：{base}（在「自定义模型 API」页签可改）")
        else:
            self.api_base_hint.setText(f"当前使用自定义地址：{base}（在「自定义模型 API」页签可改）")

    def _on_test_connection(self) -> None:
        """用当前控件里的值试一次，不必先保存。"""
        probe = copy.copy(self._settings)
        probe.api_base = self.api_base_edit.text().strip()
        probe.api_key = self.api_key_edit.text().strip()
        probe.api_model = self.api_model_edit.text().strip()
        probe.api_timeout_s = self.api_timeout_spin.value()
        if not probe.api_base:
            self.api_test_label.setText("先选一个提供商，或填上 API 地址")
            return
        self.api_test_btn.setEnabled(False)
        self.api_test_label.setStyleSheet("font-size:12px;color:#5f6a78")
        self.api_test_label.setText("正在测试…")
        self._conn_thread = _ConnTestThread(probe, self)
        self._conn_thread.done.connect(self._on_test_done)
        self._conn_thread.start()

    def _on_test_done(self, ok: bool, message: str) -> None:
        self.api_test_btn.setEnabled(True)
        self.api_test_label.setText(message)
        self.api_test_label.setStyleSheet(
            "font-size:12px;color:" + ("#1a7f37" if ok else "#b42318")
        )

    def _sync_api_ui(self, settings: config.Settings) -> None:
        """按 settings 铺满两个页签的控件（初始化与 reload 共用）。"""
        self._syncing = True
        try:
            idx = self.api_provider_combo.findData(settings.api_provider or "")
            # 找不到就置 -1：表示当前用的是自定义地址，不假装选中某个内置提供商
            self.api_provider_combo.setCurrentIndex(idx)
            self.api_base_edit.setText(settings.api_base)
            self.api_key_edit.setText(settings.api_key)
            self.api_key_edit_custom.setText(settings.api_key)
            self.api_model_edit.setText(settings.api_model)
            self.api_protocol_combo.setCurrentIndex(
                max(0, self.api_protocol_combo.findData(settings.api_protocol or "openai-chat"))
            )
            self.api_timeout_spin.setValue(max(5, min(int(settings.api_timeout_s or 30), 120)))
            p = autofill.provider_by_id(settings.api_provider or "")
            self.api_model_combo.clear()
            if p is not None:
                self.api_model_combo.addItems(list(p["models"]))
            self.api_model_combo.setCurrentText(settings.api_model)
        finally:
            self._syncing = False
        self._refresh_api_hint()

    def protocol_supported(self) -> bool:
        """保存前的协议校验（置灰的协议后端还没实现）。"""
        return autofill.protocol_supported(self.api_protocol_combo.currentData() or "")

    def reload(self, settings: config.Settings) -> None:
        """按 settings 当前值重铺控件。

        托盘弹窗改完设置后，控制台里的这组控件还是旧值；不重铺的话
        用户会以为"两边不同步"，更糟的是在控制台点保存会把旧值写回去。
        """
        self._settings = settings
        self.hotkey_edit.setKeySequence(QKeySequence(pynput_to_qt(settings.hotkey)))
        self.auto_hide_spin.setValue(max(0, settings.auto_hide_ms // 1000))
        self.width_spin.setValue(max(320, min(settings.bubble_width, 1200)))
        self.clipboard_check.setChecked(bool(settings.clipboard_watch))
        self.drag_check.setChecked(bool(settings.drag_lookup))
        self.pause_hotkey_edit.setKeySequence(QKeySequence(pynput_to_qt(settings.pause_hotkey)))
        # 这五项以前漏了：托盘里改过之后，控制台重铺仍是旧值，点保存会把旧值写回去
        self.log_text_check.setChecked(bool(settings.log_query_text))
        self.click_close_check.setChecked(bool(settings.click_close))
        self.dblclick_copy_check.setChecked(bool(settings.dblclick_copy))
        self.esc_close_check.setChecked(bool(settings.esc_close))
        self.outside_close_check.setChecked(bool(settings.outside_close))
        self.log_text_check.setChecked(bool(settings.log_query_text))
        self.click_close_check.setChecked(bool(settings.click_close))
        self.dblclick_copy_check.setChecked(bool(settings.dblclick_copy))
        self.esc_close_check.setChecked(bool(settings.esc_close))
        self.outside_close_check.setChecked(bool(settings.outside_close))
        self._sync_api_ui(settings)

    def result_hotkey(self) -> str:
        """pynput 写法；空串表示沿用原热键。"""
        combo = qt_to_pynput(self.hotkey_edit.keySequence().toString(QKeySequence.PortableText))
        return combo or self._settings.hotkey

    def result_auto_hide_ms(self) -> int:
        return self.auto_hide_spin.value() * 1000

    def result_pause_hotkey(self) -> str:
        """暂停热键（pynput 写法）；空串 = 不占键。"""
        return qt_to_pynput(
            self.pause_hotkey_edit.keySequence().toString(QKeySequence.PortableText)
        )

    def result_width(self) -> int:
        """气泡宽度（逻辑像素，已夹在 320–1200）。"""
        return max(320, min(self.width_spin.value(), 1200))

    def apply_to(self, settings: config.Settings) -> None:
        """把控件值写回 settings（不落盘）。"""
        settings.hotkey = self.result_hotkey()
        settings.auto_hide_ms = self.result_auto_hide_ms()
        settings.bubble_width = self.result_width()
        settings.clipboard_watch = self.clipboard_check.isChecked()
        settings.drag_lookup = self.drag_check.isChecked()
        settings.pause_hotkey = self.result_pause_hotkey()
        settings.log_query_text = self.log_text_check.isChecked()
        settings.click_close = self.click_close_check.isChecked()
        settings.dblclick_copy = self.dblclick_copy_check.isChecked()
        settings.esc_close = self.esc_close_check.isChecked()
        settings.outside_close = self.outside_close_check.isChecked()
        settings.api_base = self.api_base_edit.text().strip()
        settings.api_key = self.api_key_edit.text().strip() or self.api_key_edit_custom.text().strip()
        settings.api_model = (
            self.api_model_edit.text().strip() or self.api_model_combo.currentText().strip()
        )
        settings.api_timeout_s = self.api_timeout_spin.value()
        settings.api_provider = self.api_provider_combo.currentData() or ""
        settings.api_protocol = self.api_protocol_combo.currentData() or "openai-chat"

    def hotkeys_conflict(self) -> bool:
        """暂停热键撞上取词热键/备用热键了吗。撞了暂停键不会生效，保存前拦一次。"""
        pause_key = self.result_pause_hotkey()
        return bool(pause_key) and pause_key in (
            self.result_hotkey(),
            (self._settings.fallback_hotkey or "").strip(),
        )

    def at_least_one_close(self) -> bool:
        """四条关闭开关是否至少勾了一个（全关掉的话气泡只能退出程序才消失）。"""
        return any(
            c.isChecked()
            for c in (
                self.click_close_check,
                self.dblclick_copy_check,
                self.esc_close_check,
                self.outside_close_check,
            )
        )
