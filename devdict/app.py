"""DevDict 应用装配：热键 → 取词 → 检索 → 气泡。

线程模型：pynput 回调在监听线程，只做 capture 与 emit；所有 QWidget 操作在主线程。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from . import __version__, autofill, clipwatch, config, hotkey_probe
from .bubble import Bubble
from .capture import CaptureResult, Clipboard, capture_selected_text
from .console import ConsoleWindow
from .kb import Entry, KnowledgeBase, LookupHit, import_user_entries
from .normalize import MAX_QUERY_LEN, clean, is_chinese_only, is_multi_symbol
from .reflect import reflect_lookup
from .resolve import resolve
from .settings_dialog import SettingsDialog

MISS_NO_TEXT = (
    "没取到文字。原因：目标软件里可能没选中内容，或它的「复制」是自绘的、收不到 Ctrl+C。\n"
    "下一步：① 先选中一个函数名再按热键；② 或手动 Ctrl+C（开着「复制即查」时也会自动查）；"
    "③ 目标程序以管理员运行时，DevDict 也得用管理员身份启动。"
)
MISS_BUSY = (
    "剪贴板里现在是「复制的文件」（不是文字）。为免把文件列表冲掉，这次没有替你按 Ctrl+C。"
    "请手动 Ctrl+C 复制要查的文字，再按一次热键。"
)
MISS_IMAGE = (
    "这次复制到的是图片，不是文字，所以没有查。"
    "DevDict 只处理文字：截图、复制图片都会被跳过。"
    "要查代码请先选中文字，再按热键或手动 Ctrl+C。"
)
COPY_FAILED = (
    "Ctrl+C 没能送进目标软件。原因：目标程序以管理员权限运行，"
    "Windows 的 UIPI 权限隔离会拦下低权限程序发出的模拟按键。\n"
    "下一步：① 手动 Ctrl+C 复制要查的文字（开着「复制即查」时会自动查）；"
    "② 或右键 DevDict，用「以管理员身份运行」重开。"
)
MISS_TIMEOUT = (
    "已发出 Ctrl+C，但目标软件没在时限内把文字写进剪贴板（大型 IDE、远程桌面、虚拟机里常见）。\n"
    "下一步：① 再按一次热键（第二次通常已就绪）；② 或手动 Ctrl+C 复制；"
    "③ 远程桌面场景请把 DevDict 装在被控的那台机器上。"
)

# 单实例互斥用的本地套接字名（Windows 下是命名管道）。带版本号，避免旧版残留管道串味
IPC_NAME = "DevDict.SingleInstance.v1"

# 划选取词的门槛：位移太短=点一下，时长太短=误触、太长=拖窗口/发呆
DRAG_MIN_PIXELS = 16
DRAG_MIN_SECONDS = 0.15
DRAG_MAX_SECONDS = 3.0

# 松手后的观察窗口（毫秒）。实测数据（2026-12-30，本机 ShareX F3 区域截图，
# temp/_probe/raw_sharex_timeline.md）：松手后 63 ms 图片才进剪贴板，
# 所以"松手瞬间查剪贴板"永远查不到——这就是截图一直漏过去的原因。
# 取 250 ms（实测值 4 倍余量），代价是正常划选的气泡晚 0.25 秒弹出。
DRAG_SETTLE_MS = 250
DRAG_SETTLE_POLL_MS = 15

# 托盘菜单「暂停取词」一次暂停多久。只在内存里计时，重启程序即恢复取词
PAUSE_MINUTES = 10


def _lookup_paused(app: object) -> bool:
    """取词是否处于暂停中。

    做成模块级函数而不是方法：单元测试里的桩对象只提供必要属性，
    没有 `_paused_until` 就等同于"没暂停"，不必给每个桩补字段。
    """
    until = getattr(app, "_paused_until", None)
    return until is not None and time.monotonic() < until


def _clip_state() -> tuple[int, bool]:
    """剪贴板 (序列号, 是否图片)。取不到（被别的程序锁住等）一律当 (0, False)。"""
    try:
        cb = Clipboard()
        return int(cb.get_sequence()), bool(cb.has_image())
    except Exception:
        return 0, False


def drag_is_screenshot(start_seq: int, seq: int, has_image: bool) -> bool:
    """这次拖动是不是截图工具在拉框：观察窗口内剪贴板换成了另一张图片。

    不看进程名、不看窗口标题、不看是否铺满屏幕——那些属性判据一变就失效
    （实测 ShareX 能绕过）。只看一个事实：截图一定会把新图片写进剪贴板，
    而"选文字"不会动剪贴板。按下时就存在的旧图片（序列号没变）不算截图，
    所以"先复制一张图、再划选文字"不会误伤。
    """
    return bool(has_image) and int(seq) != int(start_seq)


def notify_running_instance(timeout_ms: int = 400) -> bool:
    """已有实例在跑就通知它亮一下气泡并返回 True；否则返回 False（可以继续启动）。"""
    sock = QLocalSocket()
    sock.connectToServer(IPC_NAME)
    if not sock.waitForConnected(timeout_ms):
        return False
    sock.write(b"show")
    sock.flush()
    sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    return True


def _clip_has_image() -> bool:
    """剪贴板里现在是图片吗（设置页/诊断等地方用）。"""
    return _clip_state()[1]


class DevDictApp(QObject):
    lookup_requested = Signal(str)
    # 划选取词专用：成功也走这条，好让 handle_text 知道"这不是手按热键"，不落原文、空文本静默
    silent_lookup_requested = Signal(str)
    hide_requested = Signal()
    # pynput 线程 → 主线程：所有气泡文案投递都走这个信号（禁止在监听线程碰 QWidget）
    message_requested = Signal(str, str)
    # 同上，走托盘气泡（监听线程崩了也要让用户看见）
    tray_requested = Signal(str, str)
    # AI 补全线程 → 主线程：(词条名, 错误消息)。错误为空代表成功。
    # 词库重建必须在主线程做——sqlite 连接默认不允许跨线程使用。
    autofill_done = Signal(str, str)
    # 暂停热键在 pynput 线程被按下 → 主线程切换暂停状态（要改菜单文案与托盘气泡）
    pause_toggle_requested = Signal()

    def __init__(self, qapp: QApplication, settings: config.Settings) -> None:
        super().__init__()
        self.qapp = qapp
        self.settings = settings
        self.log = config.setup_logging(settings.log_level)
        self.kb = KnowledgeBase()
        self._param_docs: dict[str, dict] = {}
        try:
            _pd = config.param_docs_path()
            if _pd.exists():
                self._param_docs = {
                    r['name']: r
                    for r in map(
                        json.loads, _pd.read_text(encoding='utf-8').splitlines()
                    )
                    if r
                }
        except Exception:
            self._param_docs = {}
        self.kb.log_text = settings.log_query_text
        count = self.kb.ensure_built()
        self.log.info("词库就绪 entries=%d fts=%s", count, self.kb.fts)
        self.bubble = Bubble(settings)
        self.bubble.expand_requested.connect(self._expand_params)
        self.bubble.autofill_requested.connect(self._on_autofill)
        # 同一时刻只跑一条补全：连点会各花一次钱，用忙碌标志挡掉
        self._autofill_busy = False
        self.tray: QSystemTrayIcon | None = None
        self.console: ConsoleWindow | None = None
        self._listener = None
        self._mouse_listener = None
        self._ipc: QLocalServer | None = None
        self._watchdog: QTimer | None = None
        self._clipwatch = None
        self._hotkey_restarts = 0
        # 鼠标按下时的 (时刻, 坐标)，由松开事件判断"这次是拖选还是点一下"
        self._press: tuple[float, QPoint] | None = None
        # 按下那一刻的剪贴板序列号：松手后它变了、且变成图片 = 截图工具在拉框
        self._press_clip_seq: int | None = None
        # 每次划选递增，用来让"延迟确认"只由最后一次拖动负责（连拖两次不串扰）
        self._drag_gen = 0
        # 暂停取词：只在内存里计时（不落盘），重启程序即恢复取词
        self._paused_until: float | None = None
        self._pause_action = None
        self._pause_hotkey_applied = ""
        # 热键被占用只提示一次，别每次看门狗重启都来一次
        self._hotkey_occupied = False
        self.hotkey_active = ""

        self.lookup_requested.connect(self.handle_text, Qt.QueuedConnection)
        self.silent_lookup_requested.connect(self._on_silent_lookup, Qt.QueuedConnection)
        self.hide_requested.connect(self._on_hide, Qt.QueuedConnection)
        self.message_requested.connect(self._on_message, Qt.QueuedConnection)
        self.tray_requested.connect(self._on_tray_message, Qt.QueuedConnection)
        self.autofill_done.connect(self._on_autofill_done, Qt.QueuedConnection)
        self.pause_toggle_requested.connect(self._on_pause_toggle, Qt.QueuedConnection)
        # 监听线程只读这个 bool，不碰 QWidget（QWidget 的方法不是线程安全的）
        self._bubble_visible = False
        self.bubble.hidden.connect(self._on_bubble_hidden)

    # ---------- 生命周期 ----------
    def start(self) -> None:
        self._build_tray()
        self._start_hotkey()
        self._start_mouse_watch()
        self._setup_clipwatch()
        self._start_ipc()
        self._start_watchdog()
        self._hint_tray_once()

    def _hint_tray_once(self) -> None:
        """首次启动提示图标在任务栏溢出区（托盘图标默认被 Windows 折叠，用户找不到）。"""
        if self.settings.tray_hint_shown:
            return
        body = (
            f"热键 {self.settings.hotkey}：选中英文标识符后按一下。\n"
            "图标在任务栏右下角的「∧」溢出区里，点开就能看到；右键可设置或退出。\n"
            "全程本地处理、不联网；命中时不记录你选中的内容，只有没查到时才记下那个词。"
        )
        self._notify_tray("DevDict 已启动", body, 12000)
        # 控制台在启动时已经弹出，这里不再叠一层气泡（两层弹窗反而挡视线）
        self.settings.tray_hint_shown = True
        config.save_settings(self.settings)

    def _start_ipc(self) -> None:
        """单实例互斥：第一个实例占住本地套接字，后来者只能通知它，不再起第二份。"""
        QLocalServer.removeServer(IPC_NAME)  # 上一份进程被强杀时可能留下僵尸管道
        self._ipc = QLocalServer(self)
        self._ipc.newConnection.connect(self._on_ipc_connection)
        if not self._ipc.listen(IPC_NAME):
            # 监听失败不拦用户：宁可多开一份，也不能让人打不开
            self.log.warning("单实例监听失败: %s", self._ipc.errorString())

    def _on_ipc_connection(self) -> None:
        if self._ipc is None:
            return
        while self._ipc.hasPendingConnections():
            conn = self._ipc.nextPendingConnection()
            if conn is not None:
                conn.disconnected.connect(conn.deleteLater)
                conn.disconnectFromServer()
        self._notify_tray(
            "DevDict 已在运行",
            f"没有重复启动第二份。热键：{self.settings.hotkey}（控制台已为你打开）",
        )
        if self.tray is not None:
            self.tray.show()
        self.open_console()

    def _start_watchdog(self) -> None:
        """每 5 秒看一眼监听线程：pynput 线程被系统钩子踢掉时要让用户看见，而不是静默失效。"""
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(5000)
        self._watchdog.timeout.connect(self._check_listeners)
        self._watchdog.start()

    def _check_listeners(self) -> None:
        dead: list[str] = []
        if self._listener is not None and not getattr(self._listener, "running", True):
            dead.append("键盘热键")
        if self._mouse_listener is not None and not getattr(self._mouse_listener, "running", True):
            dead.append("鼠标监听")
        if not dead:
            return
        names = "、".join(dead)
        self.log.error("监听线程已退出: %s", names)
        self._listener = None
        self._mouse_listener = None
        if self._hotkey_restarts >= 3:
            self._notify_tray(
                "监听线程反复崩溃", f"{names} 已停止，自动重启 3 次仍失败。请重启 DevDict。"
            )
            self.message_requested.emit(
                "监听线程反复崩溃",
                f"{names} 已停止。热键和点外部关闭都失效了，请重启 DevDict"
                "（控制台里能看日志确认原因）。",
            )
            return
        self._hotkey_restarts += 1
        self._notify_tray("监听线程已崩溃", f"{names} 已停止，正在自动重启（第 {self._hotkey_restarts} 次）。")
        self.message_requested.emit(
            "监听线程已崩溃",
            f"{names} 停止运行，热键可能没反应。已自动重启第 {self._hotkey_restarts} 次。\n"
            "若反复出现，请查看日志（托盘→打开日志）。",
        )
        self._start_hotkey()
        self._start_mouse_watch()

    def stop(self) -> None:
        if self._watchdog is not None:
            self._watchdog.stop()
            self._watchdog = None
        if self._ipc is not None:
            self._ipc.close()
            self._ipc = None
        for listener in (self._listener, self._mouse_listener):
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
        self._listener = None
        self._mouse_listener = None
        if self._clipwatch is not None:
            self._clipwatch.stop()
            self._clipwatch.deleteLater()
            self._clipwatch = None
        self._press = None
        self.bubble.hide_bubble()
        if self.tray is not None:
            self.tray.hide()

    # ---------- 托盘 ----------
    def _notify_tray(self, title: str, body: str, ms: int = 8000) -> None:
        """托盘气泡提示（只在主线程调用）。托盘不可用时静默跳过，仍有气泡兜底。"""
        if self.tray is not None:
            self.tray.showMessage(title, body, QSystemTrayIcon.Information, ms)

    def _on_tray_message(self, title: str, body: str) -> None:
        self._notify_tray(title, body)

    # ---------- AI 补全（未收录词条 → 用户自己的 API → 本地词库） ----------
    def _on_autofill(self, name: str) -> None:
        """点了未收录气泡里的「AI 补全」：网络请求丢后台线程，这里只负责起线程。"""
        if self._autofill_busy:
            self._notify_tray("AI 补全", "上一条还在请求中，等托盘通知后再点", 4000)
            return
        self._autofill_busy = True
        self.bubble.hide_bubble()
        self._notify_tray("AI 补全已开始", f"正在向你的 API 询问「{name}」…", 3000)

        def work() -> None:
            err = ""
            try:
                entry = autofill.request_entry(name, self.settings)
                autofill.save_entry(entry)
                self.log.info("AI 补全成功 name=%s", name)
            except autofill.AutofillError as exc:
                err = str(exc)
            except Exception as exc:  # noqa: BLE001 - 线程里绝不能把异常漏给 Qt
                self.log.warning("AI 补全异常 name=%s: %s", name, exc)
                err = f"{type(exc).__name__}: {exc}"
            self.autofill_done.emit(name, err)

        threading.Thread(target=work, name="devdict-autofill", daemon=True).start()

    def _on_autofill_done(self, name: str, err: str) -> None:
        """补全线程结束（主线程执行）。sqlite 连接不能跨线程，重建只能在这里做。"""
        self._autofill_busy = False
        if err:
            self._notify_tray("AI 补全失败", err, 12000)
            return
        self.kb.ensure_built()
        self._notify_tray(
            "AI 补全完成",
            f"「{name}」已写入本地词库（标记 AI 生成·未验证），再划一次词即可看到",
            8000,
        )

    def _build_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.log.warning("系统托盘不可用，仍可用热键")
            return
        menu = QMenu()
        menu.addAction("控制台").triggered.connect(self.open_console)
        menu.addAction("添加词条").triggered.connect(self._add_entry)
        menu.addAction("设置").triggered.connect(self._open_settings)
        self._pause_action = menu.addAction(f"暂停取词 {PAUSE_MINUTES} 分钟")
        self._pause_action.triggered.connect(self._on_pause_toggle)
        # 菜单一展开就按当前状态刷新文案，不需要额外的定时器
        menu.aboutToShow.connect(self._refresh_pause_action)
        menu.addSeparator()
        menu.addAction("打开日志").triggered.connect(self._open_log)
        menu.addAction("打开数据目录").triggered.connect(self._open_data_dir)
        menu.addAction("导出诊断包").triggered.connect(self._export_diag)
        menu.addAction("清除查询记录").triggered.connect(self._clear_query_log)
        menu.addAction("清空本地数据").triggered.connect(self._clear_local_data)
        menu.addAction("退出").triggered.connect(self._quit)

        self.tray = QSystemTrayIcon(_make_icon(), self)
        self.tray.setToolTip(f"DevDict · {self.settings.hotkey}")
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _add_entry(self) -> None:
        """FR32：表单录入词条。名称可模糊搜索词库，选中后模块/参数自动带出。"""
        dlg = QDialog()
        dlg.setWindowTitle("添加词条")
        dlg.setMinimumWidth(620)
        root = QVBoxLayout(dlg)
        tip = QLabel("名称和中文释义必填。名称先输几个字母，从下拉里选现成的词条，模块和参数会自动带出。")
        tip.setWordWrap(True)
        root.addWidget(tip)

        form = QFormLayout()
        name = QLineEdit()
        name.setObjectName("f_name")
        name.setPlaceholderText("输入字母后从下拉选择，也可直接填新名字")
        module = QLineEdit()
        module.setObjectName("f_module")
        module.setPlaceholderText("留空 = 通用词条")
        zh = QLineEdit()
        zh.setObjectName("f_zh")
        zh.setPlaceholderText("一句话说清它做什么，不要抄文档长句")
        example = QLineEdit()
        example.setObjectName("f_example")
        example.setPlaceholderText("选填，如 my_helper(3)")
        comp = QCompleter(self.kb.all_names(), name)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setMaxVisibleItems(12)
        name.setCompleter(comp)
        form.addRow("名称 *", name)
        form.addRow("模块", module)
        form.addRow("中文释义 *", zh)
        form.addRow("示例", example)
        root.addLayout(form)

        box = QGroupBox("参数（可空；每行一个，说明它填什么）")
        bv = QVBoxLayout(box)
        table = QTableWidget(0, 3)
        table.setObjectName("f_params")
        table.setHorizontalHeaderLabels(["参数名", "必填", "这个参数干什么"])
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setVisible(False)
        table.setMinimumHeight(110)
        table.setMaximumHeight(170)
        bv.addWidget(table)
        hb = QHBoxLayout()
        add_btn, del_btn = QPushButton("+ 加一行"), QPushButton("删除选中行")
        hb.addWidget(add_btn)
        hb.addWidget(del_btn)
        hb.addStretch(1)
        bv.addLayout(hb)
        root.addWidget(box)

        root.addWidget(QLabel("预览：保存后气泡里显示的样子"))
        preview = QLabel()
        preview.setObjectName("f_preview")
        preview.setWordWrap(True)
        preview.setMinimumHeight(64)
        preview.setStyleSheet("background:#1f1f23;color:#e8e8ea;border-radius:8px;padding:10px;")
        root.addWidget(preview)

        status = QLabel()
        status.setObjectName("f_status")
        status.setStyleSheet("color:#c0392b;")
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("保存")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.button(QDialogButtonBox.Save).setDefault(True)
        bottom = QHBoxLayout()
        bottom.addWidget(status, 1)
        bottom.addWidget(bb)
        root.addLayout(bottom)
        save_btn = bb.button(QDialogButtonBox.Save)

        def rows() -> list[tuple[str, str, str]]:
            out = []
            for i in range(table.rowCount()):
                cell = table.item(i, 0)
                pname = cell.text().strip() if cell else ""
                if not pname:
                    continue
                chk = table.cellWidget(i, 1)
                required = "必填" if isinstance(chk, QCheckBox) and chk.isChecked() else "可选"
                desc = table.item(i, 2)
                out.append((pname, required, desc.text().strip() if desc else ""))
            return out

        def refresh() -> None:
            missing = [label for label, w in (("名称", name), ("中文释义", zh)) if not w.text().strip()]
            save_btn.setEnabled(not missing)
            status.setText(f"还需要填：{'、'.join(missing)}" if missing else "")
            dup = self.kb.get(name.text().strip()) if name.text().strip() else None
            if dup is not None:
                status.setText(f"⚠ 词库里已有同名「{dup.name}」，保存会覆盖它的释义")
            lines = [f"<b>{name.text().strip() or '（未填名称）'}</b>"]
            if module.text().strip():
                lines.append(f"<span style='color:#8ab4f8'>{module.text().strip()}</span>")
            lines.append(zh.text().strip() or "（中文释义）")
            ps = rows()
            if ps:
                lines.append("<br>".join(f"· {p}：{d or '（未说明）'}" for p, _r, d in ps[:6]))
                if len(ps) > 6:
                    lines.append(f"…共 {len(ps)} 个参数")
            preview.setText("<br>".join(lines))

        def fill_from_name(text: str) -> None:
            entry = self.kb.get(text)
            if entry is None:
                refresh()
                return
            module.setText(entry.module or "")
            zh.setText(entry.zh or "")
            example.setText(entry.example or "")
            table.setRowCount(0)
            for p in entry.params or []:
                add_param_row(p.name, p.required, p.role or "")
            refresh()

        def add_param_row(pname: str = "", required: str = "", desc: str = "") -> None:
            i = table.rowCount()
            table.insertRow(i)
            table.setItem(i, 0, QTableWidgetItem(pname))
            chk = QCheckBox()
            chk.setChecked(required == "必填")
            table.setCellWidget(i, 1, chk)
            table.setItem(i, 2, QTableWidgetItem(desc))

        add_btn.clicked.connect(lambda: add_param_row())
        del_btn.clicked.connect(lambda: table.removeRow(table.currentRow()) if table.currentRow() >= 0 else None)
        comp.activated[str].connect(fill_from_name)
        for w in (name, module, zh, example):
            w.textChanged.connect(refresh)
        table.itemChanged.connect(lambda *_: refresh())
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        refresh()
        if dlg.exec() != QDialog.Accepted:
            return

        entry: dict = {
            "name": name.text().strip(),
            "zh": zh.text().strip(),
            "source": "user",
            "confidence": 1.0,
        }
        if module.text().strip():
            entry["module"] = module.text().strip()
        if example.text().strip():
            entry["example"] = example.text().strip()
        ps = rows()
        if ps:
            entry["params"] = [
                {"name": p, "required": r, **({"role": d} if d else {})} for p, r, d in ps
            ]
            if any(not d for _p, _r, d in ps):
                entry["params_partial"] = True

        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            tmp = Path(f.name)
        try:
            added, replaced = import_user_entries(tmp)
        finally:
            tmp.unlink(missing_ok=True)
        self.kb.ensure_built(force=True)
        self.log.info("添加词条 %s（新增 %d 覆盖 %d）", entry["name"], added, replaced)
        self._notify_tray(
            "词条已保存",
            f"{entry['name']}：新增 {added} 条、覆盖 {replaced} 条，词库已重建。",
            8000,
        )

    def _expand_params(self) -> None:
        """「显示全部参数」：词库同名条目 → inspect 兜底；说明取 param_docs（中文优先，英文原文兜底）。"""
        hit = self.bubble._hit
        if hit is None:
            return
        names: list[str] = []
        for h in self.kb.search(hit.entry.name, limit=20):
            if h.entry.name == hit.entry.name:
                names.extend(p.name for p in h.entry.params or [])
        # 词库同名条目给不出更多参数时，用 inspect 取真实签名（这才是「全部参数」的来源）
        if len(set(names)) <= len(hit.entry.params):
            from .reflect import reflect_lookup

            target = f"{hit.entry.module}.{hit.entry.name}" if hit.entry.module else hit.entry.name
            full = reflect_lookup(target)
            names = [p.name for p in full.params] if full else []
        have = {p.name for p in hit.entry.params}
        items: list[tuple[str, str]] = []
        for n in dict.fromkeys(names):
            if n in have:
                continue
            d = self._param_docs.get(n) or {}
            items.append((n, d.get("zh") or d.get("en") or ""))
        self.bubble.show_extra(items)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """左键单击/双击 → 打开控制台；右键只弹菜单。

        早先写成"任何激活都去取词"，导致右键菜单弹出的同时还会弹一个
        「没取到选中文字」的气泡（Windows 右键同样会发 activated 信号）。
        """
        if reason == QSystemTrayIcon.Context:
            return
        self.open_console()

    def _apply_settings(self, old_hotkey: str) -> None:
        """落盘并让改动生效。弹窗与控制台两个入口共用，避免两套逻辑走偏。

        宽度与自动隐藏不需要重启：Bubble 每次弹窗都实时读 settings。
        """
        config.save_settings(self.settings)
        # kb 不知道 settings，这里把开关同步过去（log_query 每次读 self.log_text）
        self.kb.log_text = self.settings.log_query_text
        if self.settings.hotkey != old_hotkey or (
            (self.settings.pause_hotkey or "").strip() != self._pause_hotkey_applied
        ):
            # 换了组合键（含暂停键）就重新判一次占用情况，否则新的键被占用也不会提示
            self._hotkey_occupied = False
            self.stop()
            self.start()
        if self.tray is not None:
            self.tray.setToolTip(f"DevDict · {self.settings.hotkey}")

    def open_console(self) -> None:
        """控制台：概览 / 查询日志 / 错误日志 / 设置。懒创建，关掉只是隐藏。"""
        if self.console is None:
            self.console = ConsoleWindow(self.kb, self.settings)
            self.console.settings_saved.connect(self._on_console_saved)
        self.console.refresh_all()
        self.console.show()
        self.console.raise_()
        self.console.activateWindow()

    def _on_console_saved(self) -> None:
        """控制台里点保存：settings 已被写回，这里负责落盘与生效。"""
        # 用当前生效的热键做比较基准：settings.hotkey 此刻已是新值
        self._apply_settings(self.hotkey_active or self.settings.hotkey)
        hide_txt = "不自动隐藏" if self.settings.auto_hide_ms == 0 else f"{self.settings.auto_hide_ms // 1000} 秒"
        self.log.info(
            "设置已更新（控制台） hotkey=%s auto_hide=%s width=%d log_query_text=%s",
            self.settings.hotkey, hide_txt, self.settings.bubble_width,
            self.settings.log_query_text,
        )

    def _open_settings(self) -> None:
        """设置窗口：热键 + 自动隐藏 + 气泡宽度 + 取词/记录/关闭方式开关；确定后落盘并重启热键监听。"""
        old_hotkey, old_hide = self.settings.hotkey, self.settings.auto_hide_ms
        old_width = self.settings.bubble_width
        old_log_text = self.settings.log_query_text
        old_close = (
            self.settings.click_close,
            self.settings.dblclick_copy,
            self.settings.esc_close,
            self.settings.outside_close,
        )
        old_api = (
            self.settings.api_base,
            self.settings.api_key,
            self.settings.api_model,
            self.settings.api_timeout_s,
        )
        old_pause_hotkey = self.settings.pause_hotkey
        dlg = SettingsDialog(self.settings)
        if dlg.exec() != QDialog.Accepted:
            # 取消：把内存里的值还原（窗口里改了 self.settings，但没落盘）
            self.settings.hotkey, self.settings.auto_hide_ms = old_hotkey, old_hide
            self.settings.bubble_width = old_width
            self.settings.log_query_text = old_log_text
            self.settings.pause_hotkey = old_pause_hotkey
            (
                self.settings.click_close,
                self.settings.dblclick_copy,
                self.settings.esc_close,
                self.settings.outside_close,
            ) = old_close
            (
                self.settings.api_base,
                self.settings.api_key,
                self.settings.api_model,
                self.settings.api_timeout_s,
            ) = old_api
            return
        self._apply_settings(old_hotkey)
        hide_txt = "不自动隐藏" if self.settings.auto_hide_ms == 0 else f"{self.settings.auto_hide_ms // 1000} 秒"
        self.log.info(
            "设置已更新 hotkey=%s pause_hotkey=%s auto_hide=%s width=%d log_query_text=%s "
            "click_close=%s dblclick_copy=%s esc_close=%s outside_close=%s",
            self.settings.hotkey, self.settings.pause_hotkey, hide_txt,
            self.settings.bubble_width, self.settings.log_query_text,
            self.settings.click_close, self.settings.dblclick_copy,
            self.settings.esc_close, self.settings.outside_close,
        )
        self.bubble.show_message(
            "设置已保存",
            f"热键：{self.settings.hotkey}\n自动隐藏：{hide_txt}\n"
            f"气泡宽度：{self.settings.bubble_width} 像素（这张气泡就是新宽度）\n"
            f"详细记录：{'开（命中也会记原文）' if self.settings.log_query_text else '关（命中不记内容）'}",
            auto_hide_ms=2000,
        )

    def _open_data_dir(self) -> None:
        """打开 %LOCALAPPDATA%\\DevDict，方便用户自己看/删文件。"""
        try:
            os.startfile(str(config.app_dir()))  # type: ignore[attr-defined]
        except Exception:
            self.bubble.show_message("数据目录", str(config.app_dir()), auto_hide_ms=2000)

    def _export_diag(self) -> None:
        """把排查问题要的信息打成 zip：日志 + 环境 + 设置 + 词库/查询统计。

        隐私红线：不含选中的原文、剪贴板内容、密钥（query_log 只做计数，见 diag.py）。
        """
        from PySide6.QtWidgets import QFileDialog

        from . import diag

        start = str(Path.home() / "Desktop")
        out_dir = QFileDialog.getExistingDirectory(
            self.qapp.activeWindow(), "选择诊断包保存位置", start
        )
        if not out_dir:
            return
        try:
            path = diag.export(Path(out_dir), self.settings, self.kb)
        except Exception as exc:
            self.log.exception("导出诊断包失败")
            self.bubble.show_message("导出失败", f"{type(exc).__name__}: {exc}")
            return
        self.log.info("诊断包已导出 %s", path.name)
        self.bubble.show_message(
            "诊断包已导出",
            f"{path}\n不含你选中的原文、剪贴板内容或任何密钥。",
            auto_hide_ms=2000,
        )

    def _clear_query_log(self) -> None:
        """只清查询记录（使用痕迹），不动词库与设置。"""
        box = QMessageBox(self.qapp.activeWindow())
        box.setWindowTitle("清除查询记录")
        box.setText("将删除本地所有查询记录（时间、命中情况、耗时）。")
        box.setInformativeText(
            "词库与设置不受影响。清除后按查询热度的分析会从零开始积累。是否继续？"
        )
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.button(QMessageBox.Yes).setText("清除")
        box.button(QMessageBox.Cancel).setText("取消")
        if box.exec() != QMessageBox.Yes:
            return
        n = self.kb.clear_query_log()
        self.log.info("清空查询记录 rows=%d", n)
        self.bubble.show_message(
            "查询记录已清除", f"删除 {n} 条记录；词库与设置未改动。", auto_hide_ms=2000
        )

    def _clear_local_data(self) -> None:
        """清空本地数据：默认只删日志与词库，设置保留。"""
        box = QMessageBox(self.qapp.activeWindow())
        box.setWindowTitle("清空本地数据")
        box.setText("将删除日志与本地词库（下次启动自动重建）。")
        box.setInformativeText("设置（热键、自动隐藏）默认保留。是否继续？")
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.button(QMessageBox.Yes).setText("清空")
        box.button(QMessageBox.Cancel).setText("取消")
        if box.exec() != QMessageBox.Yes:
            return
        removed = config.clear_local_data(keep_settings=True)
        self.log.info("清空本地数据 files=%s", removed)
        self.bubble.show_message(
            "已清空",
            "删除：" + ("、".join(removed) if removed else "无文件"),
            auto_hide_ms=2000,
        )

    def _open_log(self) -> None:
        try:
            os.startfile(str(config.log_path()))  # type: ignore[attr-defined]
        except Exception:
            self.log.warning("打开日志失败")

    def _quit(self) -> None:
        if self.console is not None:
            self.console.close()
            self.console = None
        self.stop()
        self.qapp.quit()

    # ---------- 暂停取词 ----------
    def _pause_left_text(self) -> str:
        """剩余暂停时间的中文描述（向上取整到分钟，免得显示"0 分钟"却还没恢复）。"""
        left = max(0.0, (self._paused_until or 0.0) - time.monotonic())
        minutes = int(left // 60) + (1 if left % 60 else 0)
        return f" {minutes} 分钟"

    def pause_lookup(self, seconds: int = PAUSE_MINUTES * 60) -> None:
        """暂停所有取词通道（热键/划选/复制）。只在内存里计时，重启即恢复。"""
        self._paused_until = time.monotonic() + seconds
        self.bubble.hide_bubble()
        self._refresh_pause_action()
        self._notify_tray(
            "已暂停取词",
            f"{seconds // 60} 分钟内热键、划选、复制都不查词（截图也不会再被误当成取词）。"
            "托盘菜单「恢复取词」或暂停热键可立刻恢复。",
            6000,
        )

    def resume_lookup(self, notify: bool = True) -> None:
        self._paused_until = None
        self._refresh_pause_action()
        if notify:
            self._notify_tray("已恢复取词", f"热键 {self.settings.hotkey} 已可用", 4000)

    def _on_pause_toggle(self) -> None:
        """暂停热键与托盘菜单的入口（主线程）。"""
        if _lookup_paused(self):
            self.resume_lookup()
        else:
            self.pause_lookup()

    def _refresh_pause_action(self) -> None:
        """托盘菜单那一条的文案跟着状态走（菜单打开时刷新，不用额外定时器）。"""
        if self._pause_action is None:
            return
        if _lookup_paused(self):
            self._pause_action.setText(f"恢复取词（还剩{self._pause_left_text()}）")
        else:
            self._pause_action.setText(f"暂停取词 {PAUSE_MINUTES} 分钟")

    # ---------- 热键 ----------
    def _start_hotkey(self) -> None:
        try:
            from pynput import keyboard
        except Exception as exc:  # pragma: no cover
            self.log.error("pynput 不可用: %s", exc)
            self.bubble.show_message("热键不可用", "pynput 未安装，重启程序或重装依赖后再试")
            return

        for combo in (self.settings.hotkey, self.settings.fallback_hotkey):
            try:
                listener = keyboard.GlobalHotKeys(self._hotkey_bindings(keyboard, combo))
                listener.start()
                self._listener = listener
                self.hotkey_active = combo
                self.log.info("热键已注册 %s", combo)
                self._probe_hotkey(combo)
                return
            except Exception as exc:
                self.log.warning("热键 %s 注册失败: %s", combo, exc)

        self.bubble.show_message("热键注册失败", "组合键被占用，请改 settings.json 或使用托盘菜单")

    def _hotkey_bindings(self, keyboard, combo: str) -> dict:
        """热键绑定表：取词热键 + Esc +（可选）暂停切换键。

        暂停键格式不合法就丢掉它——绝不能因为一个附属键把取词热键一起废掉。
        """
        pause_key = (self.settings.pause_hotkey or "").strip()
        # 记下"这一轮用的是哪个暂停键"，设置变化时靠它判断要不要重注册监听器
        self._pause_hotkey_applied = pause_key
        bindings = {combo: self.on_hotkey, "<esc>": self._on_escape}
        if not pause_key or pause_key == combo:
            return bindings
        try:
            keyboard.HotKey.parse(pause_key)
        except Exception:
            self.log.warning("暂停热键格式无效，已忽略: %s", pause_key)
            return bindings
        bindings[pause_key] = self._on_pause_hotkey
        return bindings

    def _on_pause_hotkey(self) -> None:
        """pynput 线程：只发信号（改菜单文案、弹托盘都在主线程做）。"""
        self.pause_toggle_requested.emit()

    def _probe_hotkey(self, combo: str) -> None:
        """L1：探测这个组合键有没有被别的程序注册。

        pynput 用键盘钩子，不注册也能取词，所以这里只在托盘提示一次"对方也会响应"，
        绝不阻断启动——报错拦人比"多弹一个气泡"更糟。
        """
        ok, err = hotkey_probe.probe(combo)
        if ok:
            self.log.info("热键占用探测：%s 可用", combo)
            return
        self.log.warning("热键占用探测：%s 已被其他程序注册 err=%s", combo, err)
        if self._hotkey_occupied:
            return
        self._hotkey_occupied = True
        self._notify_tray(
            "热键可能被占用",
            f"{combo} 已被另一个程序注册（错误码 {err}）。DevDict 仍能取词，"
            "但按一下对方也会响应。可在「设置」里换一个组合键。",
            12000,
        )

    def _setup_clipwatch(self) -> None:
        """L2：装剪贴板监听。是否真的查由 settings.clipboard_watch 在回调里判，
        这样开关改完不用重建监听器。"""
        if self._clipwatch is not None:
            return
        try:
            self._clipwatch = clipwatch.ClipWatcher(self.qapp.clipboard(), self)
            self._clipwatch.text_ready.connect(self._on_clipboard_text, Qt.QueuedConnection)
        except Exception as exc:  # pragma: no cover - 剪贴板不可用时不该拦住热键
            self.log.warning("剪贴板监听启动失败: %s", exc)
            self._clipwatch = None

    def _on_clipboard_text(self, text: str) -> None:
        """主线程：剪贴板里出现了像标识符的内容 → 静默查询。"""
        if not self.settings.clipboard_watch or _lookup_paused(self):
            return
        self.handle_text(text, source="clipboard")

    def _start_mouse_watch(self) -> None:
        """全局鼠标监听：气泡弹出后点外部任意位置即关闭（气泡不抢焦点，收不到失焦事件）。"""
        try:
            from pynput import mouse
        except Exception as exc:  # pragma: no cover
            self.log.warning("pynput.mouse 不可用，点外部关闭失效: %s", exc)
            return
        try:
            self._mouse_listener = mouse.Listener(on_click=self._on_global_click)
            self._mouse_listener.start()
        except Exception as exc:  # pragma: no cover
            self.log.warning("鼠标监听启动失败: %s", exc)

    def _on_escape(self) -> None:
        """pynput 监听不吞键，所以 Esc 仍能正常给前台软件用。"""
        if not self.settings.esc_close:
            return
        self.hide_requested.emit()

    def on_hotkey(self) -> None:
        """在 pynput 线程执行：只捕获，UI 全部投递到主线程。

        气泡已显示时也照常取词，让内容原地刷新（早先"先隐藏再返回"的写法
        会导致气泡被点掉/自动隐藏后第一次按热键毫无反应）。
        """
        self._capture_and_lookup(silent=False)

    def _capture_and_lookup(self, silent: bool) -> None:
        """取词 → 投递查询。silent=True 用于划选触发：失败不弹错，免得边选边报错。

        整段包 try：监听线程里抛异常会让 pynput 静默死掉，用户只会觉得"热键没反应"。
        """
        # 暂停期间三个通道一律不查，连 Ctrl+C 都不注入（截图工具里拖框也就不会触发）
        if _lookup_paused(self):
            if not silent:
                self.tray_requested.emit(
                    "取词已暂停", f"还剩{self._pause_left_text()}。托盘菜单里可以恢复取词。"
                )
            return
        # capture 会自己写剪贴板（备份/还原），不抑制就会触发一次"复制即查"
        clipwatch.suppress(1200)
        try:
            # 划选（silent=True）时保留剪贴板为选中内容：用户拖选就是想复制，
            # 取完还原会把他刚选的东西吃掉，粘出来还是旧内容
            result: CaptureResult = capture_selected_text(
                self.settings.capture_timeout_ms, keep_result=silent
            )
        except Exception as exc:  # pragma: no cover - 需要真实剪贴板故障才触发
            self.log.exception("取词异常: %s", exc)
            if silent:
                return
            self.tray_requested.emit("热键出错", f"取词时发生异常：{exc}（详见日志）")
            self.message_requested.emit(
                "热键出错", f"取词时发生异常：{exc}\n可先手动 Ctrl+C 复制，再按一次热键。"
            )
            return
        if result.reason == "ok":
            if silent:
                # 划选只认"像代码"的选区：文档里拖选一句中文也弹「未收录」属误触
                if clipwatch.looks_like_lookup_target(result.text):
                    self.silent_lookup_requested.emit(result.text)
            else:
                self.lookup_requested.emit(result.text)
            return
        if silent:
            return
        if result.reason == "image_result":
            self.message_requested.emit("剪贴板里是图片", MISS_IMAGE)
        elif result.reason == "clipboard_busy":
            self.message_requested.emit("剪贴板里是文件", MISS_BUSY)
        elif result.reason == "copy_failed":
            self.message_requested.emit("复制失败", COPY_FAILED)
        elif result.reason == "timeout":
            self.message_requested.emit("取词超时", MISS_TIMEOUT)
        else:
            self.message_requested.emit("没取到选中文字", MISS_NO_TEXT)

    # ---------- 主线程处理 ----------
    def _on_hide(self) -> None:
        self.bubble.hide_bubble()

    def _on_silent_lookup(self, text: str) -> None:
        """主线程：划选取词的结果（静默口径，不落原文）。"""
        self.handle_text(text, source="drag")

    def _on_bubble_hidden(self) -> None:
        self._bubble_visible = False

    def _on_global_click(self, x: float, y: float, button, pressed: bool) -> None:
        """监听线程：一个回调干两件事。

        1) 按下时点在气泡外面 → 收起气泡（气泡不抢焦点，收不到失焦事件）；
        2) 按左键拖动一段距离后松手 → 当作"划选取词"（L3），失败静默。
        用位移 >16px 且时长 150ms–3s 两个门槛把"点一下""拖窗口""拉滚动条"挡掉。
        """
        try:
            pos = QPoint(int(x), int(y))
            in_bubble = self._bubble_visible and self.bubble.last_rect.contains(pos)
            if pressed:
                if self._bubble_visible and not in_bubble and self.settings.outside_close:
                    self.hide_requested.emit()
                # 在气泡里按下是在选文字复制，不能当成划选取词
                self._press = None if in_bubble else (time.monotonic(), pos)
                # 记下按下这一刻的剪贴板序列号：松手后它变成了另一张图片 = 截图
                self._press_clip_seq = _clip_state()[0]
                return

            press, self._press = self._press, None
            if press is None or not self.settings.drag_lookup:
                return
            if getattr(button, "name", "") != "left":
                return
            t0, p0 = press
            duration = time.monotonic() - t0
            if (pos - p0).manhattanLength() < DRAG_MIN_PIXELS:
                return
            if not DRAG_MIN_SECONDS <= duration <= DRAG_MAX_SECONDS:
                return
            # 松手后不马上取词：截图工具要过几十毫秒才把图片写进剪贴板（实测 ShareX 63 ms），
            # 松手瞬间查不到图。交给延迟确认去判，绝不在判明前注入 Ctrl+C
            # （注入了 ShareX 反而会把选区坐标当文本写进剪贴板，被当成选中内容查一次）。
            self._defer_drag_lookup()
        except Exception as exc:  # pragma: no cover - 监听线程不能向外抛
            self.log.exception("鼠标回调异常: %s", exc)

    def _defer_drag_lookup(self) -> None:
        """松手后在观察窗口里反复看剪贴板：出现新图片就当截图，否则才取词。

        必须开独立线程等：pynput 的鼠标钩子回调卡住会被 Windows 摘钩（LowLevelHooksTimeout），
        鼠标会开始发飘，比误弹气泡严重得多。
        """
        self._drag_gen = getattr(self, "_drag_gen", 0) + 1
        gen = self._drag_gen
        start_seq = self._press_clip_seq or 0

        def work() -> None:
            deadline = time.monotonic() + DRAG_SETTLE_MS / 1000
            while time.monotonic() < deadline:
                seq, has_image = _clip_state()
                if drag_is_screenshot(start_seq, seq, has_image):
                    # 抑制剪贴板监听：图片变化本身会触发一次"复制即查"
                    clipwatch.suppress(1200)
                    self.log.info("松手后剪贴板出现新图片 → 判定为截图，不取词、不注入 Ctrl+C")
                    return
                time.sleep(DRAG_SETTLE_POLL_MS / 1000)
            if gen != getattr(self, "_drag_gen", 0):
                return  # 观察期间又拖了一次，这次交给新的那一次负责
            self._capture_and_lookup(silent=True)

        threading.Thread(target=work, name="devdict-drag-settle", daemon=True).start()

    def _on_message(self, title: str, body: str) -> None:
        self._bubble_visible = True
        self.bubble.show_message(title, body)

    def handle_text(self, raw: str, source: str = "hotkey") -> None:
        """source：hotkey（手按热键）/ clipboard（复制即查）/ drag（划选取词）。

        非 hotkey 的两条通道是"用户没主动按键"触发的，口径不同：
        - 空文本静默返回：不弹"没取到"的错，免得边复制边报错；
        - 不落原文：keep_text=False，剪贴板里可能是密码。
        """
        silent = source != "hotkey"
        # 全中文不是代码：三条通道一律丢弃，不查库、不弹气泡、不记查询日志。
        # 中文释义检索仍可用命令行 `devdict --lookup 排序`（GUI 里不再触发）。
        if is_chinese_only(raw):
            self.log.info("全中文选区已丢弃（source=%s）：%s", source, (raw or "")[:20])
            return
        # 划选区超长（> MAX_QUERY_LEN=200 字符）或含多个函数：一律不查。
        # 一次只展示一个函数，拖选几行代码里有好几个函数，展示哪个都是猜。
        # 热键是用户主动按的，不设此限。
        if source == "drag" and (len(raw or "") > MAX_QUERY_LEN or is_multi_symbol(raw)):
            self.log.info(
                "划选区过长（%d 字符）或含多个符号，已丢弃：%s",
                len(raw or ""),
                (raw or "")[:30],
            )
            return
        t0 = time.perf_counter()
        res = resolve(raw, self.kb, self.settings.max_results)
        if res.raw_empty:
            if silent:
                return
            self._bubble_visible = True
            self.bubble.show_message("没取到选中文字", MISS_NO_TEXT)
            return

        q, hit, note, candidates = res.query, res.hit, res.note, res.candidates
        miss_reason = None if (hit is not None or res.module) else "not_in_kb"
        keep_text = False if silent else None
        ms = int((time.perf_counter() - t0) * 1000)
        if res.keyword:
            self._bubble_visible = True
            self.bubble.show_keyword(
                res.keyword,
                res.keyword_help,
                syntax=res.keyword_syntax,
                params=res.keyword_params,
            )
            self.kb.log_query(
                q, 1, ms, entry_id=None, rendered=1, kind="keyword", keep_text=keep_text
            )
            return
        if res.module:
            self._bubble_visible = True
            self.bubble.show_module(res.module, res.module_entries, res.module_total)
            self.kb.log_query(
                q, 1, ms, entry_id=None, rendered=1, kind="module", keep_text=keep_text
            )
            return
        if hit is not None:
            self._bubble_visible = True
            self.bubble.show_hit(hit, note=note)
        else:
            self._bubble_visible = True
            self.bubble.show_missing(q, candidates=candidates)
        self.kb.log_query(
            q,
            hit.hit_level if hit else 0,
            ms,
            entry_id=hit.entry.id if hit else None,
            rendered=1,
            miss_reason=miss_reason,
            kind="hit" if hit else "miss",
            keep_text=keep_text,
        )


def _make_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setBrush(QColor("#4f7cff"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setPen(QColor("#ffffff"))
    f = QFont()
    f.setBold(True)
    f.setPointSize(24)
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignCenter, "D")
    p.end()
    return QIcon(pm)


# ---------- CLI ----------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="devdict", description="DevDict 编程助手：选中即查，气泡释义")
    p.add_argument("--lookup", metavar="TEXT", help="命令行查词（无界面）")
    p.add_argument("--import-entries", metavar="PATH", help="把 JSONL 词条导入用户词库并重建")
    p.add_argument("--build-kb", action="store_true", help="强制重建词库")
    p.add_argument("--selftest", action="store_true", help="自检：建库 + 查询 + 渲染气泡截图")
    p.add_argument("--export-md", metavar="PATH", help="导出词库手册（Markdown）")
    p.add_argument("--export-module", metavar="MODULE", help="只导出某个模块（如 os.path）")
    p.add_argument("--only-curated", action="store_true", help="只导出有中文释义的词条")
    p.add_argument("--version", action="version", version=f"devdict {__version__}")
    return p


def export_markdown(path: str, module: str | None = None, only_curated: bool = False) -> int:
    """把词库导出成 Markdown 手册，按模块分组。"""
    kb = KnowledgeBase()
    kb.ensure_built()
    sql = "SELECT * FROM entries"
    cond, args = [], []
    if module:
        cond.append("module = ?")
        args.append(module)
    if only_curated:
        cond.append("zh != ''")
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    sql += " ORDER BY module, name"
    rows = kb.conn.execute(sql, args).fetchall()

    by_module: dict[str, list] = {}
    for row in rows:
        by_module.setdefault(row["module"] or "builtins", []).append(row)

    out = [
        "# DevDict 词库手册",
        "",
        f"共 **{len(rows)}** 条，来自 **{len(by_module)}** 个模块。"
        "（中文为人工编写；`—` 表示该参数没有说明。签名为 CPython 3.11 实测。）",
        "",
    ]
    for mod in sorted(by_module):
        items = by_module[mod]
        out += [f"## {mod}", "", "| 名称 | 中文 | 签名 | 参数 |", "|---|---|---|---|"]
        for row in items:
            e = Entry.from_row(row)
            ps = "；".join(
                f"{p.name}（{p.required or '—'}）" for p in e.params
            ) or "—"
            zh = e.zh or "—"
            sig = (e.signature or "").replace("|", "\\|")
            out.append(f"| `{e.name}` | {zh} | `{sig}` | {ps} |")
        out.append("")

    Path(path).write_text("\n".join(out), encoding="utf-8")
    print(f"已导出 {len(rows)} 条到 {path}")
    return 0


def _cli_lookup(text: str) -> int:
    kb = KnowledgeBase()
    kb.ensure_built()
    hits = kb.search(text, limit=1)
    hit = hits[0] if hits else None
    if hit is None:
        entry = reflect_lookup(clean(text))
        hit = LookupHit(entry, 4) if entry else None
    if hit is None:
        print(f"未收录：{text}")
        return 1
    e = hit.entry
    print(f"{e.name}  [{e.module or 'builtins'} · {e.kind}]  命中层级={hit.hit_level}")
    if e.zh:
        print(f"中文：{e.zh}")
    if e.ipa or e.read_as:
        print(f"读音：{e.ipa} {e.read_as}".strip())
    if e.signature:
        print(f"结构：{e.signature}")
    if e.returns:
        print(f"返回：{e.returns.get('type', '')} {e.returns.get('desc', '')}".strip())
    if e.params:
        print(f"参数（{len(e.params)} 个）：")
        for i, p in enumerate(e.params, 1):
            head = f"  {i}. {p.name}"
            if p.type:
                head += f"  {p.type}"
            if p.required:
                head += f"  · {p.required}"
            print(head)
            for label, val in (
                ("作用", p.role), ("规格", p.spec), ("怎么填", p.how),
                ("例", p.example), ("填错", p.wrong), ("联动", p.link),
            ):
                if val:
                    print(f"     {label}：{val}")
    if e.raises:
        for r in e.raises:
            print(f"报错：{r.get('type', '')} — {r.get('when', '')}")
    if e.usage:
        print(f"用法：{e.usage}")
    if e.example:
        print(f"示例：{e.example}")
    if e.example_out:
        print(f"输出：{e.example_out}")
    return 0


def run_selftest() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    settings = config.Settings()
    t0 = time.perf_counter()
    kb = KnowledgeBase()
    n = kb.ensure_built()
    t_build = (time.perf_counter() - t0) * 1000
    print(f"[selftest] 词库条目={n} fts={kb.fts} 建库耗时={t_build:.0f}ms")
    if n < 60:
        print("[selftest] FAIL: 词库少于 60 条")
        return 1
    if kb.fts and not kb.fts_healthy():
        print("[selftest] FAIL: FTS 索引不同步")
        return 1

    ok = True
    for q in ("sorted", "os.path.join", "排 序"):
        t = time.perf_counter()
        hits = kb.search(q, limit=1)
        ms = (time.perf_counter() - t) * 1000
        level = hits[0].hit_level if hits else 0
        name = hits[0].entry.name if hits else "-"
        print(f"[selftest] {q!r} -> {name} (level={level}) {ms:.2f}ms")
        ok = ok and bool(hits)

    entry = reflect_lookup("shutil.copytree")
    print(f"[selftest] reflect shutil.copytree -> {entry.signature if entry else None}")
    ok = ok and entry is not None
    print(f"[selftest] reflect 拒黑名单 antigravity -> {reflect_lookup('antigravity')}")

    bubble = Bubble(settings)
    bubble.show_hit(kb.search("sorted", limit=1)[0])
    app.processEvents()
    out_dir = config.app_dir() / "preview"
    out_dir.mkdir(parents=True, exist_ok=True)
    png = out_dir / "bubble_preview.png"
    pm = bubble.grab()
    saved = pm.save(str(png))
    print(f"[selftest] 气泡截图 {png} {pm.width()}x{pm.height()} saved={saved}")
    ok = ok and bool(saved) and pm.width() > 100

    # 仓库内再存一份，便于审阅（offscreen 无字体，会渲染成方块，故跳过）
    repo_assets = Path("docs/assets")
    if repo_assets.is_dir() and saved and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        shutil.copyfile(png, repo_assets / "bubble_preview.png")
        print(f"[selftest] 已复制到 {repo_assets / 'bubble_preview.png'}")
    elif repo_assets.is_dir() and saved:
        print("[selftest] offscreen 无字体，跳过复制到 docs/assets（用 QT_QPA_PLATFORM=windows 重跑）")

    print("[selftest] PASS" if ok else "[selftest] FAIL")
    return 0 if ok else 1


def _force_utf8_stdio() -> None:
    """Windows 控制台默认 GBK，打印 IPA/音标会 UnicodeEncodeError。

    这里只改本进程的 stdout/stderr，不动系统代码页；errors="replace" 保证再差的
    终端也只是显示问号，不会抛异常。
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _install_qt_log_redirect(logger: logging.Logger) -> None:
    """把 Qt 自己的警告从 stderr 转进日志文件。

    典型来源：气泡用无边框 + 半透明 + 阴影，Qt 走分层窗口，显示瞬间会打
    `UpdateLayeredWindowIndirect failed ... (?????)`。这条警告本身无害，但会把
    终端刷满，而且末尾是 Windows 的中文错误描述，在 GBK 控制台下全变问号。
    转进 devdict.log 后终端干净，排查时仍能翻到。
    """
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler

    noise = ("UpdateLayeredWindowIndirect failed",)

    def handler(mode, context, message: str) -> None:  # noqa: ANN001
        if any(n in message for n in noise):
            logger.debug("[Qt] %s", message)
        elif mode in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            logger.error("[Qt] %s", message)
        elif mode == QtMsgType.QtWarningMsg:
            logger.warning("[Qt] %s", message)
        else:
            logger.debug("[Qt] %s", message)

    qInstallMessageHandler(handler)


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    args = build_parser().parse_args(argv)

    if args.import_entries:
        added, replaced = import_user_entries(Path(args.import_entries))
        n = KnowledgeBase().ensure_built(force=True)
        print(f"用户词条已导入：新增 {added} 条，覆盖 {replaced} 条；词库重建后 {n} 条")
        return 0
    if args.build_kb:
        n = KnowledgeBase().ensure_built(force=True)
        print(f"词库已重建：{n} 条")
        return 0
    if args.lookup:
        return _cli_lookup(args.lookup)
    if args.export_md:
        return export_markdown(args.export_md, args.export_module, args.only_curated)
    if args.selftest:
        return run_selftest()

    QApplication.setQuitOnLastWindowClosed(False)
    qapp = QApplication(sys.argv[:1])
    qapp.setApplicationName("DevDict")
    # 界面字体统一指定为黑体（SimHei），不依赖微软雅黑；程序只调用系统已装字体，不分发字体文件
    qapp.setFont(QFont("SimHei", 10))
    # 单实例：第二份只负责通知第一份，然后立刻退出（避免两个热键钩子抢同一组合键）
    if notify_running_instance():
        print("DevDict 已在运行，本次不重复启动。")
        return 0
    settings = config.load_settings()
    # 用与 DevDictApp 相同的日志实例（setup_logging 幂等），避免重复 handler 与级别错位
    _install_qt_log_redirect(config.setup_logging(settings.log_level))
    app = DevDictApp(qapp, settings)
    app.start()
    # 启动即把控制台摆出来（托盘图标会被 Windows 折叠进溢出区，光有图标等于没入口）
    app.open_console()
    return qapp.exec()
