"""控制台主窗口：概览 / 查询日志 / 错误日志 / 设置 四个标签页。

定位：把散在托盘菜单与日志文件里的信息集中到一个窗口，方便自检与排错。
数据全部来自本机（SQLite 词库 + devdict.log），不做任何网络请求。

线程模型：只在主线程操作 QWidget；查询与日志读取都是同步短操作（<10 ms）。
"""

from __future__ import annotations

import csv
import os
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import __version__, config
from .kb import import_user_entries
from .settings_form import SettingsForm

LOG_TAIL_LINES = 500
QUERY_ROWS = 500
# 自动刷新间隔：日志是 1 MB 轮转、查询是本地 SQLite，2 秒一次 stat + 一次 max(id) 开销可忽略
REFRESH_MS = 2000


def _mono_font() -> QFont:
    font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    font.setPointSize(9)
    return font


def _kpi(title: str, value: str) -> tuple[QWidget, QLabel]:
    """一个指标卡片：大数字 + 小标题。返回 (卡片, 数字标签)。"""
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(14, 10, 14, 10)
    big = QLabel(value)
    big.setStyleSheet("font-size:22px;font-weight:600;color:#e6edf3")
    small = QLabel(title)
    small.setStyleSheet("color:#9aa4b2;font-size:12px")
    lay.addWidget(big)
    lay.addWidget(small)
    box.setObjectName("kpi")
    box.setStyleSheet("#kpi{background:#161b22;border:1px solid #30363d;border-radius:8px}")
    return box, big


class ConsoleWindow(QMainWindow):
    """DevDict 控制台。settings 是共享对象，保存时直接写回并通知 app。"""

    settings_saved = Signal()

    def __init__(self, kb, settings: config.Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.kb = kb
        self.settings = settings
        self.setWindowTitle(f"DevDict 控制台 · v{__version__}")
        self.resize(920, 620)

        tabs = QTabWidget()
        tabs.addTab(self._build_overview(), "概览")
        tabs.addTab(self._build_queries(), "查询日志")
        tabs.addTab(self._build_errors(), "错误日志")
        tabs.addTab(self._build_settings(), "设置")
        self.tabs = tabs
        self.setCentralWidget(tabs)
        self.statusBar().showMessage("就绪")
        # 自动刷新用：上次看到的日志文件指纹 / query_log 最大 id
        self._log_sig: tuple[float, int] | None = None
        self._query_mark = 0
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(REFRESH_MS)
        self._refresh_timer.timeout.connect(self.poll_updates)
        self.refresh_all()

    # ---------- 概览 ----------
    def _build_overview(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)

        row = QHBoxLayout()
        self.kpi_labels: dict[str, QLabel] = {}
        for key, title in (
            ("entries", "词条总数"),
            ("zh", "中文覆盖"),
            ("modules", "模块数"),
            ("queries", "累计查询"),
            ("hit", "命中率"),
            ("avg", "平均耗时"),
        ):
            card, label = _kpi(title, "-")
            self.kpi_labels[key] = label
            row.addWidget(card)
        root.addLayout(row)

        self.source_table = QTableWidget(0, 2)
        self.source_table.setHorizontalHeaderLabels(["来源", "条数"])
        self.source_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.source_table.verticalHeader().setVisible(False)
        self.source_table.setEditTriggers(QTableWidget.NoEditTriggers)
        root.addWidget(QLabel("词条来源分布"))
        root.addWidget(self.source_table)

        self.env_label = QLabel()
        self.env_label.setWordWrap(True)
        self.env_label.setStyleSheet("color:#9aa4b2;font-size:12px")
        root.addWidget(self.env_label)

        row2 = QHBoxLayout()
        row2.addStretch(1)
        for text, slot in (
            ("导入词条", self._import_entries),
            ("打开数据目录", self._open_data_dir),
            ("打开日志文件", self._open_log_file),
            ("刷新", self.refresh_all),
        ):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row2.addWidget(b)
        root.addLayout(row2)
        return page

    # ---------- 查询日志 ----------
    def _build_queries(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)

        bar = QHBoxLayout()
        self.only_miss = QCheckBox("只看未命中")
        self.only_miss.stateChanged.connect(self.refresh_queries)
        bar.addWidget(self.only_miss)
        bar.addStretch(1)
        for text, slot in (
            ("刷新", self.refresh_queries),
            ("导出 CSV", self._export_queries),
            ("清除记录", self._clear_queries),
        ):
            b = QPushButton(text)
            b.clicked.connect(slot)
            bar.addWidget(b)
        root.addLayout(bar)

        self.query_table = QTableWidget(0, 6)
        self.query_table.setHorizontalHeaderLabels(
            ["时间", "查询词", "层级", "词条", "气泡", "耗时(ms)"]
        )
        self.query_table.verticalHeader().setVisible(False)
        self.query_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.query_table.setSelectionBehavior(QTableWidget.SelectRows)
        head = self.query_table.horizontalHeader()
        head.setSectionResizeMode(3, QHeaderView.Stretch)
        for col in (0, 1, 2, 4, 5):
            head.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        root.addWidget(self.query_table)

        self.query_hint = QLabel("命中时不记录内容（设置里可开「详细记录」）；未命中才留查询词。")
        self.query_hint.setStyleSheet("color:#9aa4b2;font-size:12px")
        root.addWidget(self.query_hint)
        return page

    # ---------- 错误日志 ----------
    def _build_errors(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)

        bar = QHBoxLayout()
        self.only_problem = QCheckBox("只看 WARNING / ERROR")
        self.only_problem.stateChanged.connect(self.refresh_logs)
        bar.addWidget(self.only_problem)
        bar.addStretch(1)
        for text, slot in (
            ("刷新", self.refresh_logs),
            ("打开日志文件", self._open_log_file),
            ("复制全部", self._copy_logs),
        ):
            b = QPushButton(text)
            b.clicked.connect(slot)
            bar.addWidget(b)
        root.addLayout(bar)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(_mono_font())
        self.log_view.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.log_view.setPlaceholderText("还没有日志内容")
        root.addWidget(self.log_view)
        return page

    # ---------- 设置 ----------
    def _build_settings(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        self.form = SettingsForm(self.settings)
        # 必须放进滚动区：设置页内容比窗口高时，直接塞进布局会让 Qt 压缩子控件高度，
        # 复选框与说明文字会叠在一起（实测 700px 高的窗口就会重叠）。
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(self.form)
        root.addWidget(area)

        bar = QHBoxLayout()
        self.save_hint = QLabel("")
        self.save_hint.setStyleSheet("color:#7ee787;font-size:12px")
        bar.addWidget(self.save_hint)
        bar.addStretch(1)

        revert = QPushButton("撤销修改")
        revert.setToolTip("丢掉还没保存的改动，恢复到已保存的状态（不写盘）")
        revert.clicked.connect(self._revert_settings)
        bar.addWidget(revert)

        defaults = QPushButton("恢复默认值")
        defaults.setToolTip("把所有项填成出厂默认值；还要点「保存设置」才会生效")
        defaults.clicked.connect(self._restore_defaults)
        bar.addWidget(defaults)

        save = QPushButton("保存设置")
        save.clicked.connect(self._save_settings)
        bar.addWidget(save)
        root.addLayout(bar)
        return page

    def _revert_settings(self) -> None:
        """取消未保存的修改：从磁盘重读配置铺回控件。"""
        self.settings = config.load_settings()
        self.form.reload(self.settings)
        self.save_hint.setText("已撤销未保存的修改")

    def _restore_defaults(self) -> None:
        """填成出厂默认值，但不写盘——仍要按「保存设置」才生效。"""
        self.form.reload(config.Settings())
        self.save_hint.setText("已填入默认值，点「保存设置」生效")

    def _save_settings(self) -> None:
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
        self.form.apply_to(self.settings)
        config.save_settings(self.settings)
        self.form.reload(self.settings)  # 规范化显示（等热键回写成 F4 这类写法）
        self.settings_saved.emit()
        self.save_hint.setText("已保存并生效")
        self.statusBar().showMessage("设置已保存", 3000)
        self.refresh_all()

    # ---------- 数据刷新 ----------
    def showEvent(self, event) -> None:  # noqa: N802 - Qt 重载
        """每次窗口出现都按 settings 重铺设置页：托盘那边可能刚改过，不重铺就不同步。"""
        self.form.reload(self.settings)
        self.refresh_all()
        self._refresh_timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt 重载
        """窗口收起就停表：后台空转没人获益。"""
        self._refresh_timer.stop()
        super().hideEvent(event)

    def _log_signature(self) -> tuple[float, int] | None:
        try:
            st = config.log_path().stat()
        except OSError:
            return None
        return (st.st_mtime, st.st_size)

    def _query_mark_value(self) -> int:
        row = self.kb.conn.execute("SELECT coalesce(max(id),0) FROM query_log").fetchone()
        return int(row[0]) if row else 0

    def poll_updates(self) -> None:
        """自动刷新：日志文件变了吗？query_log 有新行吗？变了才重绘，没变不动。

        为什么不用 QFileSystemWatcher：日志走 RotatingFileHandler，轮转时
        原文件被改名/删除，watcher 会静默失效且不再报事件；比对 mtime+size
        更稳，代价只是一次 stat()。
        """
        try:
            sig = self._log_signature()
            if sig != self._log_sig:
                self._log_sig = sig
                self._reload_logs_keep_scroll()
            mark = self._query_mark_value()
            if mark != self._query_mark:
                self._query_mark = mark
                self.refresh_queries()
                self.refresh_overview()
        except Exception:  # 自动刷新失败绝不能弹框打断人
            self.statusBar().showMessage("自动刷新失败（可点「刷新」重试）", 4000)

    def _reload_logs_keep_scroll(self) -> None:
        """用户正在往上翻日志时，别把他拽回底部。"""
        bar = self.log_view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        pos = bar.value()
        self.refresh_logs()  # 内部会把滚动条移到底部
        if not at_bottom:
            bar.setValue(min(pos, bar.maximum()))

    def refresh_all(self) -> None:
        self.refresh_overview()
        self.refresh_queries()
        self.refresh_logs()
        # refresh_all 之后以"刚看到的版本"为基准，下一轮 poll 不会白刷一次
        self._log_sig = self._log_signature()
        self._query_mark = self._query_mark_value()

    def refresh_overview(self) -> None:
        c = self.kb.conn
        total, zh = c.execute(
            "SELECT count(*), sum(CASE WHEN zh!='' THEN 1 ELSE 0 END) FROM entries"
        ).fetchone()
        modules = c.execute("SELECT count(DISTINCT module) FROM entries").fetchone()[0]
        q_total, q_hit, q_avg = c.execute(
            "SELECT count(*), sum(CASE WHEN hit_level>0 THEN 1 ELSE 0 END), avg(ms) FROM query_log"
        ).fetchone()

        self.kpi_labels["entries"].setText(f"{total:,}")
        self.kpi_labels["zh"].setText(f"{(zh or 0) * 100 // max(total, 1)}%")
        self.kpi_labels["modules"].setText(f"{modules:,}")
        self.kpi_labels["queries"].setText(f"{q_total or 0:,}")
        ratio = (q_hit or 0) * 100 // max(q_total or 0, 1)
        self.kpi_labels["hit"].setText(f"{ratio}%" if q_total else "-")
        self.kpi_labels["avg"].setText(f"{q_avg:.0f} ms" if q_avg else "-")

        sources = c.execute(
            "SELECT source, count(*) n FROM entries GROUP BY source ORDER BY n DESC"
        ).fetchall()
        self.source_table.setRowCount(len(sources))
        for i, row in enumerate(sources):
            self.source_table.setItem(i, 0, QTableWidgetItem(str(row[0] or "(空)")))
            self.source_table.setItem(i, 1, QTableWidgetItem(f"{row[1]:,}"))

        self.env_label.setText(
            f"版本 v{__version__} ｜ Python {sys.version.split()[0]}\n"
            f"数据目录（词库 devdict.db 与设置 settings.json 就放在这里）：{config.app_dir()}\n"
            f"日志（「错误日志」页显示的就是它的最后 {LOG_TAIL_LINES} 行）：{config.log_path()}"
        )

    def refresh_queries(self) -> None:
        sql = (
            "SELECT q.ts, q.query, q.hit_level, q.rendered, q.ms, q.miss_reason, q.kind, "
            "e.name, e.module FROM query_log q LEFT JOIN entries e ON e.id=q.entry_id"
        )
        if self.only_miss.isChecked():
            sql += " WHERE q.hit_level=0"
        sql += " ORDER BY q.id DESC LIMIT ?"
        rows = self.kb.conn.execute(sql, (QUERY_ROWS,)).fetchall()

        self.query_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            cells = [
                (r["ts"] or "")[:19],
                r["query"] or self._query_placeholder(r),
                str(r["hit_level"]),
                self._entry_text(r),
                "是" if r["rendered"] else "否",
                str(r["ms"]),
            ]
            for j, text in enumerate(cells):
                self.query_table.setItem(i, j, QTableWidgetItem(text))
        self.query_hint.setText(
            f"显示最近 {len(rows)} 条（上限 {QUERY_ROWS}）。"
            "命中时不记录你选中的内容（设置里可开「详细记录」）；未命中才留查询词。"
            "「复制即查」「划选即查」来源的记录一律不留原文。"
        )

    @staticmethod
    def _query_placeholder(row) -> str:
        """查询词为空时给一句人话，别让用户以为记录坏了。"""
        kind = (row["kind"] or "").lower()
        if kind == "hit":
            return "未开启详细记录"
        if kind == "keyword":
            return "关键字（未记录）"
        if kind == "module":
            return "模块名（未记录）"
        if kind == "miss":
            return "未命中（未记录原文）"
        return "（旧记录，无原文）"

    @staticmethod
    def _entry_text(row) -> str:
        """词条列：说明这次命中的是哪一条，或为什么没有词条。"""
        name, module = row["name"] or "", row["module"] or ""
        if name:
            # name 常已带模块前缀（os.path.join），别拼成 os.path.os.path.join
            return name if (not module or name.startswith(module + ".")) else f"{module}.{name}"
        kind = (row["kind"] or "").lower()
        if kind == "keyword":
            return "Python 关键字"
        if kind == "module":
            return "模块名（不列词条）"
        if kind == "miss":
            return "未命中"
        if kind == "hit":
            return "词条已变更/删除"
        return "（旧记录）"

    def refresh_logs(self) -> None:
        path = config.log_path()
        if not path.exists():
            self.log_view.setPlainText("")
            return
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-LOG_TAIL_LINES:]
        if self.only_problem.isChecked():
            lines = [ln for ln in lines if " ERROR " in ln or " WARNING " in ln]
        self.log_view.setPlainText("\n".join(lines))
        self.log_view.verticalScrollBar().setValue(self.log_view.verticalScrollBar().maximum())

    # ---------- 动作 ----------
    def _import_entries(self) -> None:
        """把外部 JSONL 词条并入用户词库（%LOCALAPPDATA%\\DevDict\\user_entries.jsonl）。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择词条文件（JSONL，一行一条）", str(Path.home()), "JSONL (*.jsonl);;所有文件 (*)"
        )
        if not path:
            return
        try:
            added, replaced = import_user_entries(Path(path))
            n = self.kb.ensure_built(force=True)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "导入失败", f"{type(exc).__name__}: {exc}")
            return
        self.refresh_all()
        QMessageBox.information(
            self,
            "导入完成",
            f"新增 {added} 条，覆盖 {replaced} 条。\n词库重建后共 {n} 条。\n\n"
            f"文件位置：{config.user_entries_path()}",
        )

    def _export_queries(self) -> None:
        default = str(Path.home() / "Desktop" / "devdict_queries.csv")
        path, _ = QFileDialog.getSaveFileName(self, "导出查询记录", default, "CSV (*.csv)")
        if not path:
            return
        headers = ["时间", "查询词", "命中层级", "词条", "渲染", "耗时(ms)"]
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(headers)
                for i in range(self.query_table.rowCount()):
                    w.writerow(
                        [
                            self.query_table.item(i, j).text() if self.query_table.item(i, j) else ""
                            for j in range(self.query_table.columnCount())
                        ]
                    )
        except OSError as exc:
            QMessageBox.warning(self, "导出失败", f"{type(exc).__name__}: {exc}")
            return
        self.statusBar().showMessage(f"已导出 {path}", 5000)

    def _clear_queries(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("清除查询记录")
        box.setText("将删除本地所有查询记录（时间、命中情况、耗时）。")
        box.setInformativeText("词库与设置不受影响。是否继续？")
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.button(QMessageBox.Yes).setText("清除")
        box.button(QMessageBox.Cancel).setText("取消")
        if box.exec() != QMessageBox.Yes:
            return
        n = self.kb.clear_query_log()
        self.statusBar().showMessage(f"已清除 {n} 条查询记录", 5000)
        self.refresh_all()

    def _open_log_file(self) -> None:
        try:
            os.startfile(str(config.log_path()))  # type: ignore[attr-defined]
        except Exception:
            self.statusBar().showMessage("打开日志失败", 5000)

    def _open_data_dir(self) -> None:
        try:
            os.startfile(str(config.app_dir()))  # type: ignore[attr-defined]
        except Exception:
            self.statusBar().showMessage(f"数据目录：{config.app_dir()}", 8000)

    def _copy_logs(self) -> None:
        self.log_view.selectAll()
        self.log_view.copy()
        self.statusBar().showMessage("日志已复制到剪贴板", 3000)
