"""复制即查（L2）：监听系统剪贴板，复制到"像标识符的文本"就自动查。

三条硬约束：
1. 自己写剪贴板时必须抑制（capture 的备份/还原、气泡双击复制），否则自触发成环；
2. 只放行像标识符的文本（字母/下划线开头，允许点号），密码、长句、URL 一律不查；
   剪贴板里是图片时直接跳过（截图工具截完就往剪贴板塞图，图片永远不查）；
3. 这个通道产生的查询记录不落原文（`kb.log_query(keep_text=False)`）。

抑制量与 Qt 无关，做成模块级时间戳：capture 在监听线程写剪贴板，气泡在主线程写，
两处都要能抑制同一个 watcher，共享一个截止时间最省事。
"""

from __future__ import annotations

import logging
import re
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

log = logging.getLogger("DevDict")

# 标识符：字母/下划线开头，可带点号（os.path.join、pd.read_csv），最长 81 字符
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,80}$")

# 同一段文本在这个窗口内重复复制不重复弹（换个别处再复制会重新查）
DEDUPE_SECONDS = 5.0

_deadline = 0.0


def suppress(ms: int = 600) -> None:
    """抑制接下来的 N 毫秒：这段时间里剪贴板变化不触发查询。"""
    global _deadline
    _deadline = max(_deadline, time.monotonic() + max(0, ms) / 1000.0)


def suppressed() -> bool:
    return time.monotonic() < _deadline


def looks_like_identifier(text: str) -> bool:
    """只放行单个标识符，把密码/长句/URL 挡在门外。"""
    return bool(_IDENT_RE.match((text or "").strip()))


# 划选取词的入口门槛：只允许"代码样"的字符集（显式不用 \w，否则中文也会被放过）
_CODE_CHARS = re.compile(r"^[A-Za-z0-9_.\[\]()'\"{},:=+\-*/%<>\s]{1,120}$")
# 代码里几乎必然出现其中之一；纯字母单词串起来的更像英文散文
_CODE_SYMBOL = re.compile(r"[()\[\]{},.:=+\-*/%'\"_<>]")


def looks_like_lookup_target(text: str) -> bool:
    """划选后这段选区值不值得查：像代码才查，一句中文/英文散文/整段文章直接放弃。

    起因是用户实测反馈：在文档里拖选一句中文说明，松手也弹「未收录」。
    只看位移和时长判断不出"选的是不是代码"，所以在取词之前先过一遍内容。
    比 `looks_like_identifier` 宽：允许 `df.groupby('a').sum()`、`dict[str, int]` 这类片段。
    """
    t = (text or "").strip()
    if not t or len(t) > 120:
        return False
    if not re.search(r"[A-Za-z_]", t):  # 连一个英文字母都没有，不可能是 Python 标识符
        return False
    if "://" in t or t.lower().startswith("www."):  # 拖选网址也常发生，必然查不到
        return False
    if not _CODE_CHARS.match(t):
        return False
    # 多个英文单词且一个代码符号都没有 → 按英文散文处理（读英文文档时常被整句选中）
    if len(t.split()) >= 2 and not _CODE_SYMBOL.search(t):
        return False
    return True


class ClipWatcher(QObject):
    """剪贴板监听器：dataChanged → 去抖 → 过滤 → text_ready(str)。"""

    text_ready = Signal(str)

    def __init__(
        self,
        clipboard=None,
        parent: QObject | None = None,
        debounce_ms: int = 250,
    ) -> None:
        super().__init__(parent)
        self._clipboard = clipboard or QApplication.clipboard()
        self._last = ""
        self._last_ts = 0.0
        # 去抖：一次复制有时会连发两次 dataChanged（文本格式与 HTML 格式各一次）
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(max(0, debounce_ms))
        self._timer.timeout.connect(self._flush)
        self._clipboard.dataChanged.connect(self._on_changed)

    def _on_changed(self) -> None:
        if suppressed():
            return
        self._timer.start()

    def _has_image(self) -> bool:
        """剪贴板里是不是图片。图片一律不查（截图工具会把图塞进剪贴板）。"""
        try:
            data = self._clipboard.mimeData()
            if data is not None and data.hasImage():
                return True
        except Exception:
            pass
        probe = getattr(self._clipboard, "has_image", None)
        if probe is None:
            return False
        try:
            return bool(probe())
        except Exception:
            return False

    def _flush(self) -> None:
        if suppressed():
            return
        if self._has_image():
            log.info("剪贴板里是图片，跳过（只查文字）")
            return
        try:
            text = (self._clipboard.text() or "").strip()
        except Exception as exc:  # 剪贴板被别的程序锁住时不值得惊动用户
            log.warning("读取剪贴板失败: %s", exc)
            return
        now = time.monotonic()
        if not text:
            return
        if text == self._last and now - self._last_ts < DEDUPE_SECONDS:
            return
        self._last, self._last_ts = text, now
        if not looks_like_identifier(text):
            return
        log.info("剪贴板取词 %d 字符", len(text))  # 不记原文
        self.text_ready.emit(text)

    def stop(self) -> None:
        self._timer.stop()
        try:
            self._clipboard.dataChanged.disconnect(self._on_changed)
        except (RuntimeError, TypeError):
            pass
