"""热键写法转换：Qt 便携写法（`Ctrl+Alt+1`）↔ pynput 写法（`<ctrl>+<alt>+1`）。

单独成模块是因为 SettingsForm 与 SettingsDialog 都要用，放在谁那边都会造成循环导入。
"""

from __future__ import annotations

# Qt 便携写法 → pynput 写法
_MOD_TO_PYNPUT = {
    "Ctrl": "<ctrl>",
    "Alt": "<alt>",
    "Shift": "<shift>",
    "Meta": "<cmd>",
}
# pynput 修饰键 → Qt 便携写法
_PYNPUT_TO_MOD = {v: k for k, v in _MOD_TO_PYNPUT.items()}

_KEY_TO_PYNPUT = {
    "Esc": "<esc>",
    "Escape": "<esc>",
    "Tab": "<tab>",
    "Backspace": "<backspace>",
    "Del": "<delete>",
    "Delete": "<delete>",
    "Return": "<enter>",
    "Enter": "<enter>",
    "Space": "<space>",
    "Ins": "<insert>",
    "Insert": "<insert>",
    "Home": "<home>",
    "End": "<end>",
    "PgUp": "<page_up>",
    "PgDown": "<page_down>",
    "Up": "<up>",
    "Down": "<down>",
    "Left": "<left>",
    "Right": "<right>",
    "Pause": "<pause>",
    "Print": "<print_screen>",
}
_PYNPUT_TO_KEY = {v: k for k, v in _KEY_TO_PYNPUT.items()}


def qt_to_pynput(sequence: str) -> str:
    """`Ctrl+Alt+1` → `<ctrl>+<alt>+1`；空串原样返回。"""
    seq = (sequence or "").strip()
    if not seq:
        return ""
    parts: list[str] = []
    for token in seq.split("+"):
        token = token.strip()
        if not token:
            continue
        if token in _MOD_TO_PYNPUT:
            parts.append(_MOD_TO_PYNPUT[token])
        elif token in _KEY_TO_PYNPUT:
            parts.append(_KEY_TO_PYNPUT[token])
        elif len(token) == 1:
            parts.append(token.lower())
        elif token[0] in ("F", "f") and token[1:].isdigit():
            parts.append(f"<f{token[1:]}>")
        else:
            parts.append(f"<{token.lower()}>")
    return "+".join(parts)


def pynput_to_qt(combo: str) -> str:
    """`<ctrl>+<alt>+1` → `Ctrl+Alt+1`（用于回填输入框）。"""
    combo = (combo or "").strip()
    if not combo:
        return ""
    parts: list[str] = []
    for token in combo.split("+"):
        token = token.strip()
        if not token:
            continue
        if token in _PYNPUT_TO_MOD:
            parts.append(_PYNPUT_TO_MOD[token])
        elif token in _PYNPUT_TO_KEY:
            parts.append(_PYNPUT_TO_KEY[token])
        elif token.startswith("<") and token.endswith(">"):
            inner = token[1:-1]
            parts.append(
                inner.upper() if inner.startswith("f") and inner[1:].isdigit() else inner.capitalize()
            )
        else:
            parts.append(token.upper() if len(token) == 1 else token.capitalize())
    return "+".join(parts)
