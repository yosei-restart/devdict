"""无边框悬浮气泡：可滚动富文本卡片（函数级 + 参数级）。

视觉 v1.2：深色高对比 + 统一黑体加粗；参数名/类型/必填用不同色相区分。
内容用 QTextBrowser 渲染，超出屏高 62% 时内部滚动；不抢焦点，Esc/热键/定时关闭。
"""

from __future__ import annotations

import html
import logging

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import autofill, clipwatch, config
from .kb import Entry, LookupHit, Param

log = logging.getLogger(config.APP_NAME)

# 深色渐变卡 + 亮边框（对比度：正文 #F5F8FF on #101724 ≈ 16:1）
CARD_QSS = """
QFrame#card {
  background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                    stop:0 #182238, stop:0.55 #111A2B, stop:1 #0C1220);
  border: 1px solid #33456B;
  border-radius: 14px;
}
"""

VIEW_QSS = """
QTextBrowser { background: transparent; border: none; color: #F5F8FF; }
QScrollBar:vertical { background: #1A2438; width: 8px; margin: 0; border-radius: 4px; }
QScrollBar::handle:vertical { background: #4F7CFF; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #6E93FF; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""

PROMPT_TEMPLATE = (
    "请用中文解释 Python 里的 {name}：中文意思、函数结构（签名）、"
    "逐个参数的作用与类型要求、一个最小可运行示例，并说明常见坑。"
)

MARKS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮"

# 统一色板（全部高对比，字体一律加粗）
C_TITLE = "#FFFFFF"
C_BADGE = "#93A7CC"
C_ZH = "#7CF7B0"       # 释义：亮薄荷绿
C_READ = "#6FD6FF"     # 读音：亮青
C_LABEL = "#8FA3C8"    # 小标题：灰蓝
C_SIG = "#FFD75E"      # 签名/代码：亮黄
C_BODY = "#E9EFFC"     # 正文
C_PNAME = "#FFFFFF"    # 参数名
C_PTYPE = "#7FE3FF"    # 类型
C_REQ = "#FFA657"      # 必填/默认值
C_EX = "#FFBE7B"       # 例子
C_WRONG = "#FF8585"    # 填错
C_LINK = "#BBA6FF"     # 联动
C_FOOT = "#6E7C9C"

SECT = f"color:{C_LABEL};font-size:11px;font-weight:700;margin-top:10px;letter-spacing:1px"
MONO = f"font-family:Consolas,'Cascadia Mono',monospace;font-weight:700;color:{C_SIG};font-size:12px"
BODY = f"color:{C_BODY};font-size:12px;font-weight:600"


def esc(text: str) -> str:
    return html.escape(text or "", quote=False)


def _line(label: str, value: str, color: str = C_BODY, mono: bool = False) -> str:
    if not value:
        return ""
    style = (
        f"font-family:Consolas,'Cascadia Mono',monospace;font-weight:700;color:{color}"
        if mono
        else f"color:{color};font-weight:600"
    )
    return (
        f'<div style="margin-left:16px;font-size:12px">'
        f'<span style="color:{C_LABEL};font-weight:700">{esc(label)}</span> '
        f'<span style="{style}">{esc(value)}</span></div>'
    )


def _param_html(index: int, p: Param) -> str:
    mark = MARKS[index] if index < len(MARKS) else f"{index + 1}."
    head = (
        f'<span style="color:#4F7CFF;font-size:13px;font-weight:700">{mark}</span> '
        f'<span style="color:{C_PNAME};font-size:13px;font-weight:700">{esc(p.name)}</span>'
    )
    if p.type:
        head += (
            f' <span style="font-family:Consolas,\'Cascadia Mono\',monospace;'
            f'color:{C_PTYPE};font-size:12px;font-weight:700">{esc(p.type)}</span>'
        )
    if p.required:
        head += f' <span style="color:{C_REQ};font-size:11px;font-weight:700">· {esc(p.required)}</span>'
    rows = (
        _line("作用", p.role)
        + _line("规格", p.spec)
        + _line("怎么填", p.how)
        + _line("例", p.example, C_EX, mono=True)
        + _line("填错", p.wrong, C_WRONG)
        + _line("联动", p.link, C_LINK)
    )
    return f'<div style="margin-top:9px">{head}</div>{rows}'


# 早期批量填充的占位话：5,528 条词条都写着它，但实测只有 8.8% 真跑过示例。
# 渲染时一律当作「没有输出」——宁可空着，也不显示一句没信息量的自证。
_PLACEHOLDER_OUT = "结果（已在本地实跑验证）"


def _example_out_text(e: Entry) -> tuple[str, str]:
    """示例输出取哪一段、标题用什么。

    优先级：真实跑出来的结果（example_result）> 人工说明（example_out）。
    占位话丢弃；「调用示意」这类提示标「说明」，避免被当成真实输出。
    """
    result = (e.example_result or "").strip()
    if result:
        return result, "输出"
    out = (e.example_out or "").strip()
    if not out or out == _PLACEHOLDER_OUT:
        return "", ""
    return out, ("说明" if out.startswith("调用示意") else "输出")


def render_html(
    hit: LookupHit,
    missing: bool = False,
    note: str = "",
    extra_params: list[str] | None = None,
    close_hint: str = "",
) -> str:
    e: Entry = hit.entry
    parts: list[str] = []
    if note:
        parts.append(
            f'<div style="color:{C_FOOT};font-size:11px;margin-bottom:6px">{esc(note)}</div>'
        )

    # AI 补全的词条必须和 5 千多条人工精选在视觉上分开，不能让用户以为是校对过的
    ai_mark = ""
    if (e.source or "").lower() == "ai-autofill":
        ai_mark = (
            f'<span style="color:{C_WRONG};font-size:11px;font-weight:700">'
            f' · AI 生成·未验证</span>'
        )
    parts.append(
        f'<div style="font-size:17px;font-weight:700;color:{C_TITLE}">{esc(e.name)}'
        f'<span style="color:{C_BADGE};font-size:11px;font-weight:700"> · '
        f'{esc(e.module or "builtins")} · {esc(e.kind or "function")}</span>{ai_mark}</div>'
    )

    if e.zh:
        parts.append(
            f'<div style="color:{C_ZH};font-size:14px;font-weight:700;margin-top:5px">'
            f"{esc(e.zh)}</div>"
        )
    else:
        src = (e.source or "").lower()
        if "thirdparty" in src:
            label = "第三方库骨架"
        elif "stdlib" in src:
            label = "标准库骨架"
        else:
            label = "骨架"
        parts.append(
            f'<div style="color:{C_REQ};font-size:12px;font-weight:700;margin-top:5px">'
            f"未收录中文释义（{label}）</div>"
        )

    read_bits = [b for b in (e.ipa, f"近似「{e.read_as}」" if e.read_as else "") if b]
    if read_bits:
        parts.append(
            f'<div style="color:{C_READ};font-size:12px;font-weight:700;margin-top:4px">'
            f'读音 {esc(" · ".join(read_bits))}</div>'
        )

    if e.signature:
        parts.append(f'<div style="{SECT}">结构</div><div style="{MONO}">{esc(e.signature)}</div>')
    if e.usage:
        title = "整体用法" if e.zh else "英文原文（机器摘录）"
        parts.append(f'<div style="{SECT}">{title}</div><div style="{BODY}">{esc(e.usage)}</div>')

    if e.returns:
        rtype = e.returns.get("type", "")
        rdesc = e.returns.get("desc", "")
        tail = f' <span style="color:{C_BODY};font-weight:600">— {esc(rdesc)}</span>' if rdesc else ""
        parts.append(
            f'<div style="{SECT}">返回</div>'
            f'<div style="font-size:12px"><span style="{MONO}">{esc(rtype)}</span>{tail}</div>'
        )

    if e.params:
        has_role = any(p.role for p in e.params)
        if e.params_partial and e.params_total:
            parts.append(
                f'<div style="{SECT}">参数（只列常用 {len(e.params)} 个 / 实际 {e.params_total} 个）</div>'
            )
        elif has_role:
            parts.append(f'<div style="{SECT}">参数（{len(e.params)} 个，逐个说明）</div>')
        else:
            parts.append(f'<div style="{SECT}">参数（{len(e.params)} 个，仅骨架）</div>')
        parts.extend(_param_html(i, p) for i, p in enumerate(e.params))
        if extra_params:
            rest = [(n, d) for n, d in extra_params if n not in {p.name for p in e.params}]
            if rest:
                parts.append(f'<div style="{SECT}">其余参数（{len(rest)} 个）</div>')
                for n, d in rest:
                    parts.append(
                        f'<div style="color:{C_PNAME};font-size:12px;font-weight:700">· {esc(n)}</div>'
                        f'<div style="font-size:12px;color:#d8d8dc;margin:0 0 4px 8px">'
                        f"{esc(d) if d else '（该参数暂无说明）'}</div>"
                    )
    elif e.signature and "(" not in e.signature:
        parts.append(
            f'<div style="{SECT}">参数</div>'
            f'<div style="color:{C_ZH};font-size:12px;font-weight:700">'
            "这不是函数（是对象/属性），没有参数，直接取用即可。</div>"
        )
    elif e.signature and "()" in e.signature:
        parts.append(
            f'<div style="{SECT}">参数</div>'
            f'<div style="color:{C_ZH};font-size:12px;font-weight:700">'
            "无参数：括号里不用写东西，直接调用。</div>"
        )
    elif e.signature:
        parts.append(
            f'<div style="{SECT}">参数</div>'
            f'<div style="color:{C_REQ};font-size:12px;font-weight:700">'
            "该函数参数未收录。可双击气泡复制问 AI 的提示词。</div>"
        )

    if e.raises:
        items = "".join(
            f'<div style="margin-left:6px;font-size:12px;font-weight:600">'
            f'<span style="font-family:Consolas,monospace;color:{C_WRONG};font-weight:700">'
            f'{esc(r.get("type", ""))}</span> '
            f'<span style="color:{C_BODY}">— {esc(r.get("when", ""))}</span></div>'
            for r in e.raises
        )
        parts.append(f'<div style="{SECT}">常见报错</div>{items}')

    if e.example:
        parts.append(f'<div style="{SECT}">示例</div><div style="{MONO}">{esc(e.example)}</div>')
    _out, _label = _example_out_text(e)
    if _out:
        parts.append(f'<div style="{SECT}">{_label}</div><div style="{MONO}">{esc(_out)}</div>')

    footer = " · ".join(
        b
        for b in (
            f"来源 {esc(e.source or 'curated')} · 命中层级 {hit.hit_level}",
            close_hint,
        )
        if b
    )
    parts.append(
        f'<div style="margin-top:12px;padding-top:8px;border-top:1px solid #2B3A57;'
        f'color:{C_FOOT};font-size:10px;font-weight:600">{footer}</div>'
    )
    return "".join(parts)


def _code_html(code: str) -> str:
    """语法骨架：保留换行与 4 空格缩进（QTextDocument 会吞空格，用 nbsp 顶住）。"""
    indented = "\n".join(ln.replace("    ", "\u00a0\u00a0\u00a0\u00a0") for ln in code.split("\n"))
    return esc(indented).replace("\n", "<br>")


def compute_position(anchor: QPoint, size: QSize, screen: QRect, offset: int = 16) -> QPoint:
    """默认在锚点右下；越界则左/上翻转，最后夹到屏幕可用区。"""
    x = anchor.x() + offset
    y = anchor.y() + offset
    if x + size.width() > screen.right():
        x = anchor.x() - size.width() - offset
    if y + size.height() > screen.bottom():
        y = anchor.y() - size.height() - offset
    x = max(screen.left(), min(x, screen.right() - size.width()))
    y = max(screen.top(), min(y, screen.bottom() - size.height()))
    return QPoint(x, y)


def max_bubble_height(screen: QRect) -> int:
    """气泡总高上限：实时屏幕可用高度的 1/2（内容超了就在气泡内滚动）。"""
    return max(160, screen.height() // 2)


# 卡片自身占掉的固定高度：外边距 12×2 + 卡片内边距 16×2 + 边框 2
CARD_CHROME_H = 58


class Bubble(QWidget):
    expand_requested = Signal()
    # 任何隐藏路径（定时/点击/Esc/热键）都通知 app，避免 app 的“气泡已显示”状态变陈旧
    hidden = Signal()
    # 用户点了未收录气泡里的「AI 补全」，携带词条名；实际请求由 app 放后台线程做
    autofill_requested = Signal(str)

    def __init__(self, settings: config.Settings | None = None) -> None:
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.NoDropShadowWindowHint
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.settings = settings or config.Settings()
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setWindowTitle("DevDict")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        self.card = QFrame(self)
        self.card.setObjectName("card")
        self.card.setStyleSheet(CARD_QSS)
        outer.addWidget(self.card)

        inner = QVBoxLayout(self.card)
        inner.setContentsMargins(18, 16, 12, 16)
        self.view = QTextBrowser(self.card)
        self.view.setFrameShape(QFrame.NoFrame)
        self.view.setStyleSheet(VIEW_QSS)
        self.view.setOpenExternalLinks(False)
        # 自己处理锚点：QTextBrowser 默认点链接会试图导航，setOpenLinks(False) 后只发信号
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self._on_anchor)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.view.document().setDocumentMargin(0)
        inner.addWidget(self.view)

        # 参数折叠：默认只显示常用参数，点按钮用 inspect 现场取全部（不编中文）
        self.expand_btn = QPushButton(self.card)
        self.expand_btn.setStyleSheet(
            "QPushButton{background:#2d2d33;color:#9ecbff;border:1px solid #3a3a42;"
            "border-radius:6px;padding:5px 10px;font-size:12px;font-weight:700;}"
            "QPushButton:hover{background:#3a3a42;}"
        )
        self.expand_btn.hide()
        self.expand_btn.clicked.connect(self._toggle_expand)

        # 复制选中：气泡不接收键盘焦点，Ctrl+C 到不了这里，只能靠鼠标。
        # 所以给两条路：① 拖选松手自动复制 ② 这个按钮手动复制。
        self.copy_sel_btn = QPushButton(self.card)
        self.copy_sel_btn.setStyleSheet(
            "QPushButton{background:#2d2d33;color:#9ecbff;border:1px solid #3a3a42;"
            "border-radius:6px;padding:5px 10px;font-size:12px;font-weight:700;}"
            "QPushButton:hover{background:#3a3a42;}"
        )
        self.copy_sel_btn.hide()
        self.copy_sel_btn.setToolTip("把气泡里选中的文字复制到剪贴板（气泡不抢键盘焦点，Ctrl+C 无效）")
        # QPushButton.clicked 会带一个 checked=False 参数，直接连会让 flash 收到 False
        self.copy_sel_btn.clicked.connect(lambda: self._copy_selection())

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(8)
        btn_row.addWidget(self.expand_btn)
        btn_row.addWidget(self.copy_sel_btn)
        btn_row.addStretch(1)
        inner.addLayout(btn_row)
        self.view.selectionChanged.connect(self._sync_copy_btn)
        self._hit: LookupHit | None = None
        self._expanded = False

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(36)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 210))
        self.card.setGraphicsEffect(shadow)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide_bubble)
        # 单击关闭的延时器：给双击留出判定窗口，避免"想复制却先被关掉"
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(QApplication.doubleClickInterval())
        self._click_timer.timeout.connect(self.hide_bubble)
        self._plain = ""
        self._query = ""
        self._missing = False
        self.last_rect = QRect()
        # 可视区域几乎全是 QTextBrowser（要处理文字选择），按下事件不会冒泡到 Bubble，
        # 所以必须拦在 viewport / view / card 上，否则"单击关闭"只有 12px 阴影边距能用
        for w in (self.view.viewport(), self.view, self.card):
            w.installEventFilter(self)

    # ---------- 展示 ----------
    def _place_and_show(self, anchor: QPoint | None, auto_hide_ms: int | None = None) -> None:
        pt = anchor or QCursor.pos()
        screen = QGuiApplication.screenAt(pt) or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry()

        width = max(320, min(self.settings.bubble_width, geo.width() - 40))
        self.view.setFixedWidth(width - 56)  # 卡片内边距 + 滚动条
        doc = self.view.document()
        doc.setTextWidth(width - 56)
        # 量文档实际高度：不能用 adjustSize()——它会把页宽改回“理想宽度”，量出来偏矮
        need = int(doc.documentLayout().documentSize().height()) + 4
        # 只包住内容；超过屏幕可用高度的一半就封顶，改用内部滚动条
        view_h = min(need, max(120, max_bubble_height(geo) - CARD_CHROME_H))
        self.view.setFixedHeight(view_h)

        # 直接钉死窗口尺寸：resize/adjustSize 会被上一层布局的旧最小高度卡住，缩不回去
        self.setFixedSize(width, view_h + CARD_CHROME_H + self._extra_row_height())
        self.move(compute_position(pt, self.size(), geo))
        self.show()
        self.raise_()
        # 供监听线程判断“点在气泡里还是外”：pynput 报物理像素、Qt 用逻辑像素，按缩放比换算
        dpr = self.devicePixelRatioF()
        rect = self.frameGeometry()
        self.last_rect = QRect(
            int(rect.x() * dpr), int(rect.y() * dpr),
            int(rect.width() * dpr), int(rect.height() * dpr),
        )
        self.view.verticalScrollBar().setValue(0)
        # auto_hide_ms=0 是设置里明说的“不自动隐藏”，此时不能起定时器
        # （早先写成 max(1000, 0) 会变成 1 秒后消失，与设置项文案不一致）
        hide_ms = self.settings.auto_hide_ms if auto_hide_ms is None else auto_hide_ms
        if hide_ms > 0:
            self._timer.start(max(1000, hide_ms))
        else:
            self._timer.stop()

    def show_hit(self, hit: LookupHit, anchor: QPoint | None = None, note: str = "") -> None:
        e = hit.entry
        self._missing = False
        self._query = e.name
        lines = [f"{e.name} ({e.module})", e.zh]
        if e.signature:
            lines.append(f"结构 {e.signature}")
        if e.returns:
            lines.append(f"返回 {e.returns.get('type', '')} {e.returns.get('desc', '')}".strip())
        for p in e.params:
            bits = [f"参数 {p.name}", p.type, p.required]
            detail = "；".join(x for x in (p.role, p.spec, p.how) if x)
            lines.append(" | ".join(b for b in bits if b) + (f"：{detail}" if detail else ""))
        if e.example:
            lines.append(f"示例 {e.example}")
        _out, _label = _example_out_text(e)
        if _out:
            lines.append(f"{_label} {_out}")
        if note:
            lines.insert(0, note)
        self._plain = "\n".join(x for x in lines if x)
        self._hit = hit
        self._expanded = False
        self.view.setHtml(render_html(hit, note=note, close_hint=self._close_hint(with_scroll=True)))
        self._sync_expand_btn()
        self._place_and_show(anchor)

    def _sync_expand_btn(self) -> None:
        # finally 保证「展开按钮显隐」也会触发高度重算，否则按钮同样会画到卡片外
        try:
            hit = self._hit
            if hit is None or self._missing:
                self.expand_btn.hide()
                return
            e = hit.entry
            if self._expanded:
                self.expand_btn.setText("只看常用参数")
            elif (e.params_total or 0) > len(e.params):
                self.expand_btn.setText(f"显示全部 {e.params_total} 个参数")
            else:
                self.expand_btn.hide()
                return
            self.expand_btn.show()
        finally:
            self._refit_height()

    def _toggle_expand(self) -> None:
        """展开/收起参数。数据由 app 侧组装（词库同名条目 → inspect 兜底 → 中文说明表）。"""
        if self._hit is None:
            return
        if self._expanded:
            self._expanded = False
            self.view.setHtml(render_html(self._hit, close_hint=self._close_hint(with_scroll=True)))
            self._sync_expand_btn()
            return
        self.expand_requested.emit()

    def show_extra(self, items: list[tuple[str, str]]) -> None:
        """由 app 回调：拿到「参数名 → 说明」后重渲染。"""
        if self._hit is None:
            return
        if not items:
            self.expand_btn.setText("取不到完整签名")
            return
        self._expanded = True
        self.view.setHtml(
            render_html(
                self._hit, extra_params=items, close_hint=self._close_hint(with_scroll=True)
            )
        )
        self._sync_expand_btn()

    def show_keyword(
        self,
        word: str,
        help_text: str,
        anchor: QPoint | None = None,
        syntax: str = "",
        params: list | None = None,
    ) -> None:
        """Python 关键字：给中文解释 + 语法骨架 + 槽位说明，而不是去匹 ast.If 这类骨架条目。"""
        self._missing = False
        self._query = word
        self._plain = f"{word}（Python 关键字）\n{help_text}"
        if syntax:
            self._plain += f"\n语法：\n{syntax}"
        syntax_html = (
            f'<div style="{SECT}">语法</div><div style="{MONO}">{_code_html(syntax)}</div>'
            if syntax
            else ""
        )
        params = params or []
        params_html = ""
        if params:
            for p in params:
                self._plain += (
                    f"\n参数 {p.get('name', '')}：{p.get('role', '')}"
                    f"｜怎么填：{p.get('how', '')}"
                    + (f"｜例：{p.get('example', '')}" if p.get("example") else "")
                )
            params_html = f'<div style="{SECT}">参数（{len(params)} 个，逐个说明）</div>' + "".join(
                _param_html(i, Param.from_dict(p)) for i, p in enumerate(params)
            )
        tail = (
            "关键字不是函数，没有返回值；想查具体函数，请选中函数名再按热键（如 print、sorted、Path）。"
            if params
            else "关键字没有参数。想查具体函数，请选中函数名再按热键（如 print、sorted、Path）。"
        )
        self.view.setHtml(
            f'<div style="font-size:16px;font-weight:700;color:{C_TITLE}">{esc(word)}'
            f'<span style="font-size:12px;color:{C_FOOT};font-weight:600"> · Python 关键字</span></div>'
            f'<div style="color:{C_TITLE};font-size:13px;font-weight:700;margin-top:8px">'
            f"{esc(help_text)}</div>"
            f"{syntax_html}"
            f"{params_html}"
            f'<div style="color:{C_BODY};font-size:12px;font-weight:600;margin-top:10px">{tail}</div>'
            f"{self._close_hint_html()}"
        )
        self._place_and_show(anchor)

    def show_module(
        self,
        module: str,
        entries: list,
        total: int = 0,
        anchor: QPoint | None = None,
    ) -> None:
        """模块名查询：列出该模块的词条（选中具体函数名再按热键可看参数）。"""
        self._missing = False
        self._query = module
        shown = total or len(entries)
        lines = [f"{module}（模块 · 共 {shown} 条）"]
        rows = []
        for e in entries:
            zh = e.zh or "（未收录中文）"
            rows.append(
                f'<div style="margin:4px 0;font-size:12px">'
                f'<span style="color:{C_TITLE};font-weight:700">{esc(e.name)}</span>'
                f'<span style="color:{C_BODY};font-weight:600"> — {esc(zh)}</span></div>'
            )
            lines.append(f"{e.name} — {zh}")
        self._plain = "\n".join(lines)
        if not rows:
            rows = [f'<div style="color:{C_BODY}">该模块没有可用词条</div>']
        self.view.setHtml(
            f'<div style="font-size:16px;font-weight:700;color:{C_TITLE}">'
            f"{esc(module)}（模块）</div>"
            f'<div style="color:{C_REQ};font-size:12px;font-weight:700;margin-top:6px">'
            f"共 {shown} 条词条；选中具体函数名再按热键，可看逐个参数说明</div>"
            f'{"""<div style="margin-top:8px">"""}{"".join(rows)}</div>'
            f'{self._close_hint_html(" ｜ ")}'
        )
        self._place_and_show(anchor)

    def _on_anchor(self, url: QUrl) -> None:
        """只认 autofill: 协议，其余链接一律不响应（绝不外跳浏览器）。"""
        if url.scheme() == "autofill":
            name = (url.path() or url.host() or "").strip()
            if name:
                self.autofill_requested.emit(name)

    def _ai_ready(self) -> bool:
        """三项都配好才允许出「AI 补全」入口，缺一项就不给按钮（避免点了必然报错）。"""
        s = self.settings
        return bool(
            (s.api_base or "").strip()
            and (s.api_key or "").strip()
            and (s.api_model or "").strip()
        )

    def show_missing(
        self,
        query: str,
        anchor: QPoint | None = None,
        candidates: list[str] | None = None,
    ) -> None:
        self._missing = True
        self._query = query
        self._plain = PROMPT_TEMPLATE.format(name=query)
        # 用户可能选中整段代码，标题里必须截断，否则溢出气泡
        shown_query = query if len(query) <= 40 else query[:40] + "…"
        hint = (
            "词库与标准库反射都没有找到。可以换个写法再试（如只选函数名）；"
            "<b>双击气泡</b>可复制一句问大模型的提示词。"
        )
        # AI 补全入口：只在配好接口、且选区是单个合法标识符时出现
        if self._ai_ready() and autofill.is_valid_name(query):
            hint += (
                f'<br><a href="autofill:{esc(query.strip())}" '
                f'style="color:{C_READ};font-weight:700;text-decoration:none">'
                f'AI 补全「{esc(query.strip())}」</a>'
                f'<span style="color:{C_LABEL}"> （用你自己的 API，消耗 1 次调用）</span>'
            )
        extra = ""
        if candidates:
            shown = "、".join(candidates[:6])
            extra = (
                f'<div style="color:{C_FOOT};font-size:11px;margin-top:8px">'
                f"选区里识别到这些候选：{esc(shown)}<br>下次试试只选中其中一个再按热键。</div>"
            )
        elif candidates is not None:
            extra = (
                f'<div style="color:{C_FOOT};font-size:11px;margin-top:8px">'
                "选中的是数值/表达式，里面没有可查的标识符。<br>"
                "请选中一个函数名或类名（如 sorted、Path、pd.read_csv）。</div>"
            )
        self.view.setHtml(
            f'<div style="font-size:16px;font-weight:700;color:{C_TITLE}">未收录：{esc(shown_query)}</div>'
            f'<div style="color:{C_BODY};font-size:12px;font-weight:600;margin-top:7px">{hint}</div>'
            f"{extra}"
            f"{self._close_hint_html()}"
        )
        self._place_and_show(anchor)

    def show_message(
        self,
        title: str,
        body: str,
        anchor: QPoint | None = None,
        auto_hide_ms: int | None = None,
    ) -> None:
        """提示气泡。auto_hide_ms 传值可覆盖设置的自动隐藏（如"设置已保存"只停 2 秒）。"""
        self._missing = False
        self._query = ""
        self._plain = f"{title}\n{body}"
        self.view.setHtml(
            f'<div style="font-size:16px;font-weight:700;color:{C_TITLE}">{esc(title)}</div>'
            f'<div style="color:{C_BODY};font-size:12px;font-weight:600;margin-top:7px">'
            f"{esc(body)}</div>"
            f"{self._close_hint_html()}"
        )
        self._place_and_show(anchor, auto_hide_ms)

    def hide_bubble(self) -> None:
        self._timer.stop()
        self._click_timer.stop()
        self.hide()

    def hideEvent(self, event) -> None:  # noqa: N802 - 所有隐藏路径统一上报
        self.hidden.emit()
        super().hideEvent(event)

    # ---------- 交互 ----------
    def _close_hint(self, sep: str = " · ", with_scroll: bool = False) -> str:
        """底部提示里的「关闭/复制」文案：按开关动态拼，全关掉时返回空串。

        with_scroll=True 用于词条气泡：它中间还夹一句「滚轮翻页」（不是关闭方式，
        所以不受四个开关控制，但仍要参与拼接以保持原有顺序）。
        """
        items = []
        if self.settings.click_close:
            items.append("单击关闭")
        if with_scroll:
            items.append("滚轮翻页")
        if self.settings.dblclick_copy:
            items.append("双击复制")
        if self.settings.esc_close:
            items.append("Esc 关闭")
        return sep.join(items)

    def _close_hint_html(self, sep: str = " · ") -> str:
        """提示行 HTML；一个字都没有时返回空串，不留空行或多余额分隔符。"""
        hint = self._close_hint(sep)
        if not hint:
            return ""
        return f'<div style="color:{C_FOOT};font-size:10px;margin-top:11px">{hint}</div>'

    def _extra_row_height(self) -> int:
        """按钮行的实际高度；两个按钮都藏起来时返回 0，气泡才贴合内容不留空白。"""
        vis = [w for w in (self.expand_btn, self.copy_sel_btn) if w.isVisible()]
        if not vis:
            return 0
        return max(w.sizeHint().height() for w in vis) + 10

    def _refit_height(self) -> None:
        """按钮行显示/隐藏后重算窗口高度。

        `_place_and_show` 把高度钉死成「view 高度 + CARD_CHROME_H」，里面不含按钮行；
        不重算的话按钮会被画到卡片底边之外，视觉上像多出来的第二个气泡压在原气泡上。
        """
        if not self.isVisible():
            return
        want = self.view.height() + CARD_CHROME_H + self._extra_row_height()
        if want == self.height():
            return
        self.setFixedSize(self.width(), want)
        # 往下长可能顶出屏幕，超出就整体上移，保证完整可见
        screen = QGuiApplication.screenAt(self.pos()) or QGuiApplication.primaryScreen()
        bottom = screen.availableGeometry().bottom()
        if self.y() + want > bottom:
            self.move(self.x(), max(screen.availableGeometry().top(), bottom - want))

    def _selected_text(self) -> str:
        """当前选中的纯文本；Qt 用 U+2029 表示段落分隔，粘到编辑器里要换回换行。"""
        return self.view.textCursor().selectedText().replace("\u2029", "\n")

    def _sync_copy_btn(self) -> None:
        """选区一变就显示「复制选中（N 字）」；随后松手会自动复制并转成「已复制」终态。"""
        text = self._selected_text()
        if text.strip():
            self.copy_sel_btn.setText(f"复制选中（{len(text)} 字）")
            self.copy_sel_btn.show()
        else:
            self.copy_sel_btn.hide()
        self._refit_height()

    def _copy_selection(self) -> None:
        """把选区写入剪贴板（纯文本）。自己写的剪贴板要抑制复制即查，否则会反查一次。

        复制完直接把按钮切成「已复制选中（N 字）」并**保持**——
        拖选松手本来就已经复制过了，再显示「复制选中」等于让用户白点一次。
        """
        text = self._selected_text()
        if not text.strip():
            return
        clipwatch.suppress(800)
        QApplication.clipboard().setText(text)
        self.copy_sel_btn.setText(f"已复制选中（{len(text)} 字）")
        self._refit_height()

    def _copy_and_hide(self) -> None:
        if self._plain:
            # 抑制剪贴板监听：这次复制是我们自己发起的，不该反过来触发一次查询
            clipwatch.suppress(800)
            QApplication.clipboard().setText(self._plain)
        self.hide_bubble()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        et = event.type()
        if et == QEvent.MouseButtonPress:
            # 先不关：等一个双击判定窗口。单击到点就关，双击则在下面取消并复制
            # 关掉「单击关闭」后不起表，用户才能在气泡里拖选文字复制
            if self.settings.click_close:
                self._click_timer.start()
        elif et == QEvent.MouseButtonDblClick:
            # 双击一律取消「单击关闭」计时器：双击的意图是复制或选词，不是关闭。
            # 否则 click_close=True 且 dblclick_copy=False 时，双击第一下的 press 已经
            # 起表，dblclick 不吃事件就没人停表，约 400ms 后气泡仍被关掉，选词被打断。
            self._click_timer.stop()
            # 关掉「双击复制」后不消耗事件，交给 QTextBrowser 正常做选词
            if self.settings.dblclick_copy:
                self._copy_and_hide()
                return True
        elif et == QEvent.MouseButtonRelease:
            # 拖选松手即复制：气泡不接收键盘焦点，用户按 Ctrl+C 是无效的，
            # 所以把「选完就要用」这个动作直接做完。
            if self._selected_text().strip():
                self._copy_selection()
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - 点击卡片边缘关闭
        if self.settings.click_close:
            self.hide_bubble()
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - 供测试/直接调用
        if self.settings.dblclick_copy:
            self._copy_and_hide()
        if hasattr(event, "accept"):
            event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            if self.settings.esc_close:
                self.hide_bubble()
            event.accept()
            return
        super().keyPressEvent(event)

    # 关闭路径：点击卡片边缘 / Esc（全局监听）/ auto_hide_ms / 再按热键
