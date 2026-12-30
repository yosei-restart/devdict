"""选中文本捕获：保护剪贴板 → 注入 Ctrl+C → 等剪贴板序号变化 → 恢复。

数据保护（审核 P0-1）：
- 剪贴板是"复制的文件"时不注入 Ctrl+C，返回 reason="clipboard_busy"，由界面提示用户手动复制；
  绝不主动清空剪贴板。
- 复制出来的是图片时返回 reason="image_result"，一律丢弃（只查文字），且不还原剪贴板。
- 用 `GetClipboardSequenceNumber()` 判断目标程序是否写入，替代"先清空文本槽"。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from . import config

log = logging.getLogger(config.APP_NAME)

CF_BITMAP = 2
CF_DIB = 8
CF_DIBV5 = 17
CF_HDROP = 15
CF_UNICODETEXT = 13

KEYEVENTF_KEYUP = 0x0002
VK_MENU = 0x12
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LWIN = 0x5B


@dataclass
class CaptureResult:
    text: str = ""
    reason: str = "ok"  # ok | clipboard_busy | copy_failed | timeout | image_result


class Clipboard:
    """pywin32 剪贴板封装；任何异常都不上抛。"""

    def _open(self, retries: int = 5) -> bool:
        import win32clipboard

        for _ in range(retries):
            try:
                win32clipboard.OpenClipboard()
                return True
            except Exception:
                time.sleep(0.01)
        return False

    def get_sequence(self) -> int:
        import win32clipboard

        try:
            return int(win32clipboard.GetClipboardSequenceNumber())
        except Exception:
            return -1

    def get_text(self) -> str:
        import win32clipboard

        if not self._open():
            return ""
        try:
            if win32clipboard.IsClipboardFormatAvailable(CF_UNICODETEXT):
                data = win32clipboard.GetClipboardData(CF_UNICODETEXT)
                return data if isinstance(data, str) else ""
            return ""
        except Exception:
            return ""
        finally:
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass

    def set_text(self, text: str) -> bool:
        import win32clipboard

        if not self._open():
            return False
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(CF_UNICODETEXT, text or "")
            return True
        except Exception:
            return False
        finally:
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass

    def has_image(self) -> bool:
        """剪贴板里有没有图片（BITMAP / DIB / DIBV5 任一）。"""
        import win32clipboard

        if not self._open():
            return False
        try:
            return any(
                win32clipboard.IsClipboardFormatAvailable(f)
                for f in (CF_BITMAP, CF_DIB, CF_DIBV5)
            )
        except Exception:
            return False
        finally:
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass

    def has_non_text(self) -> bool:
        """兼容旧接口：剪贴板里有图片或文件即 True。"""
        return self.has_files() or self.has_image()

    def has_files(self) -> bool:
        """剪贴板里是不是“资源管理器复制的文件”（还原成本高，仍拒绝处理）。"""
        import win32clipboard

        if not self._open():
            return False
        try:
            return bool(win32clipboard.IsClipboardFormatAvailable(CF_HDROP))
        except Exception:
            return False
        finally:
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass

    def get_image(self) -> tuple[int, bytes] | None:
        """取剪贴板图片（优先 DIB，其次 DIBV5）；没有返回 None。"""
        import win32clipboard

        if not self._open():
            return None
        try:
            for fmt in (CF_DIB, CF_DIBV5):
                if win32clipboard.IsClipboardFormatAvailable(fmt):
                    data = win32clipboard.GetClipboardData(fmt)
                    if isinstance(data, (bytes, bytearray)) and data:
                        return fmt, bytes(data)
            return None
        except Exception:
            return None
        finally:
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass

    def set_image(self, fmt: int, data: bytes, text: str | None = None) -> bool:
        """把图片写回剪贴板；同时带了文本就一并写入（多格式剪贴板）。

        必须支持 text：EmptyClipboard 会清掉所有格式，只写回图片会把原本的文本槽
        一起抹掉，导致「还原图片」实际破坏了用户剪贴板里的文字。
        """
        import win32clipboard

        if not self._open():
            return False
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(fmt, data)
            if text:
                win32clipboard.SetClipboardData(CF_UNICODETEXT, text)
            return True
        except Exception:
            return False
        finally:
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass


def _has_image(cb: Clipboard) -> bool:
    """剪贴板里现在是图片吗（不支持的实现一律当 False）。"""
    probe = getattr(cb, "has_image", None)
    if probe is None:
        return False
    try:
        return bool(probe())
    except Exception:
        return False


def _release_modifiers() -> None:
    """热键（Ctrl+Alt+1）按下时修饰键仍被物理按住，直接注入会变成 Ctrl+Alt+C。

    先合成 keyup 释放 Alt/Ctrl/Win，再注入 Ctrl+C（对应审核 P1-04）。
    """
    try:
        import win32api

        for vk in (VK_MENU, VK_LCONTROL, VK_RCONTROL, VK_LWIN):
            win32api.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(0.02)
    except Exception as exc:  # 释放失败不阻断，记日志由真机验证兜底
        log.warning("释放修饰键失败: %s", exc)


def send_ctrl_c() -> None:
    from pynput.keyboard import Controller, Key

    _release_modifiers()
    kb = Controller()
    with kb.pressed(Key.ctrl):
        kb.press("c")
        kb.release("c")


def capture_selected_text(
    timeout_ms: int = 400,
    clipboard: Clipboard | None = None,
    send_copy: Callable[[], None] | None = None,
    keep_result: bool = False,
) -> CaptureResult:
    """取当前激活软件中选中的文本；失败返回 reason，由界面决定提示。

    keep_result=True 用于划选触发：用户拖选的意图本来就是「复制这段」，
    取完词后保留剪贴板里的选中内容，让他直接 Ctrl+V 就能粘；否则还原成取词前的旧值，
    兑现「不弄乱用户剪贴板」的承诺（热键路径走这套）。
    """
    cb = clipboard or Clipboard()
    copy = send_copy or send_ctrl_c

    if hasattr(cb, "has_files") and cb.has_files():
        log.warning("剪贴板是复制的文件，跳过注入以保护数据")
        return CaptureResult("", "clipboard_busy")

    # 图片可以完整备份/还原，所以照常取词；只有“取不到 DIB 字节”的极少数情况才拒绝
    image = cb.get_image() if hasattr(cb, "get_image") else None
    if image is None and hasattr(cb, "has_image") and cb.has_image():
        log.warning("剪贴板含图片但取不到 DIB 字节，跳过注入以免无法还原")
        return CaptureResult("", "clipboard_busy")
    if image is not None:
        log.info("剪贴板含图片，已备份，取词后还原")

    backup = cb.get_text()
    seq_before = cb.get_sequence()

    try:
        copy()
    except Exception as exc:
        log.warning("注入 Ctrl+C 失败: %s", exc)
        return CaptureResult("", "copy_failed")

    text = ""
    deadline = time.monotonic() + max(timeout_ms, 50) / 1000.0
    while time.monotonic() < deadline:
        time.sleep(0.02)
        if cb.get_sequence() != seq_before:
            text = cb.get_text()
            break

    if not text and _has_image(cb):
        # Ctrl+C 复制出来的是图片（截图工具、"复制图片"、资源管理器缩略图）：
        # 按"只查文字"的规则整条丢弃。这里绝不还原——还原会把用户刚截的图换回旧内容。
        log.info("取到的是图片，不是文字：丢弃（剪贴板保持现状）")
        return CaptureResult("", "image_result")

    if image is not None:
        # 图片分支原来只写回图片，EmptyClipboard 会把文本槽一起抹掉：
        #   热键路径 → 违背"文本 100% 恢复"；划选路径 → 用户刚选中的文本被吃掉
        # 所以按路径决定文本槽写什么：划选留选中内容，热键留取词前的旧文本。
        keep_text = (text if keep_result else backup) or None
        fmt, data = image
        if cb.set_image(fmt, data, keep_text):
            log.info(
                "已还原剪贴板图片%s",
                "（并保留选中文本）" if keep_result and text else "",
            )
        else:
            log.warning("还原剪贴板图片失败")
    elif text != backup:
        if keep_result:
            # 划选路径：把选中内容留在剪贴板里，等于顺手帮用户完成一次复制
            log.info("划选取词：剪贴板保留为选中内容，不还原")
        else:
            cb.set_text(backup)
    if not text:
        return CaptureResult("", "timeout")
    return CaptureResult(text, "ok")
