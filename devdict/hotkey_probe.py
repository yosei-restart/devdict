"""取词热键占用探测（L1）。

为什么需要：pynput 走的是低级键盘钩子（WH_KEYBOARD_LL），它不向系统注册热键。
所以别的程序用 RegisterHotKey 占了同一个组合键时，DevDict 照样能取词——但那个
程序也会同时响应，用户只会觉得"按一下弹出两个东西"，而两份日志里都查不出原因。

做法：用 Win32 RegisterHotKey 试注册一次，成功就立刻 UnregisterHotKey 放回。
权限说明：RegisterHotKey 不需要管理员权限（需要提权的是把模拟按键 SendInput
送进管理员进程，那是 UIPI 隔离，与本模块无关）。
"""

from __future__ import annotations

import ctypes
import logging

log = logging.getLogger("DevDict")

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

# 任意 id，只要探测期间没有被同线程的其他 RegisterHotKey 占用即可
PROBE_ID = 0x0DDB

_MODS = {
    "<ctrl>": MOD_CONTROL,
    "<ctrl_l>": MOD_CONTROL,
    "<ctrl_r>": MOD_CONTROL,
    "<alt>": MOD_ALT,
    "<alt_l>": MOD_ALT,
    "<alt_r>": MOD_ALT,
    "<alt_gr>": MOD_ALT,
    "<shift>": MOD_SHIFT,
    "<shift_l>": MOD_SHIFT,
    "<shift_r>": MOD_SHIFT,
    "<cmd>": MOD_WIN,
    "<cmd_l>": MOD_WIN,
    "<cmd_r>": MOD_WIN,
}

_VK_NAMED = {
    "<esc>": 0x1B,
    "<tab>": 0x09,
    "<space>": 0x20,
    "<enter>": 0x0D,
    "<backspace>": 0x08,
    "<delete>": 0x2E,
    "<insert>": 0x2D,
    "<home>": 0x24,
    "<end>": 0x23,
    "<page_up>": 0x21,
    "<page_down>": 0x22,
    "<up>": 0x26,
    "<down>": 0x28,
    "<left>": 0x25,
    "<right>": 0x27,
    "<pause>": 0x13,
    "<print_screen>": 0x2C,
    "<caps_lock>": 0x14,
    "<num_lock>": 0x90,
    "<scroll_lock>": 0x91,
}

# RegisterHotKey 只认虚拟键码，符号键要查 OEM 码
_VK_SYMBOL = {
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "`": 0xC0,
}


def to_win(combo: str) -> tuple[int, int] | None:
    """pynput 写法 → (mods, vk)。

    `<ctrl>+<alt>+1` → (0x0002|0x0001, 0x31)。
    认不出来的键（`<media_play_pause>` 这类）返回 None：此时不探测，按可用处理，
    免得给用户报一个假警报。
    """
    mods = 0
    vk: int | None = None
    for token in (combo or "").lower().replace(" ", "").split("+"):
        if not token:
            continue
        if token in _MODS:
            mods |= _MODS[token]
            continue
        if token in _VK_NAMED:
            vk = _VK_NAMED[token]
            continue
        if token.startswith("<"):
            inner = token[1:-1] if token.endswith(">") else ""
            if not inner.startswith("f") or not inner[1:].isdigit():
                return None
            n = int(inner[1:])
            if not 1 <= n <= 24:
                return None
            vk = 0x70 + n - 1
            continue
        if len(token) != 1:
            return None
        ch = token.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            vk = ord(ch)
        elif token in _VK_SYMBOL:
            vk = _VK_SYMBOL[token]
        else:
            return None
    if vk is None:  # 只有修饰键、没有主键
        return None
    return mods, vk


def probe(
    combo: str,
    register=None,
    unregister=None,
) -> tuple[bool, int | None]:
    """试注册一次再注销，判断这个组合键有没有被别的程序占着。

    返回 (可用, 错误码)：可用时错误码为 None；被占用时错误码通常是 1409
    （ERROR_HOTKEY_ALREADY_REGISTERED，含义是"该热键已被注册"）。
    `register/unregister` 可注入，便于在无 Windows API 的环境里单测。
    """
    parsed = to_win(combo)
    if parsed is None:
        return True, None
    mods, vk = parsed
    try:
        if register is None or unregister is None:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            reg = register or (lambda m, v: user32.RegisterHotKey(None, PROBE_ID, m, v))
            unreg = unregister or (lambda m, v: user32.UnregisterHotKey(None, PROBE_ID))
        else:
            reg, unreg = register, unregister
        if reg(mods, vk):
            unreg(mods, vk)
            return True, None
    except Exception as exc:  # 探测只是锦上添花，绝不允许挡住启动
        log.warning("热键占用探测异常（按可用处理）: %s", exc)
        return True, None
    return False, ctypes.get_last_error() or None
