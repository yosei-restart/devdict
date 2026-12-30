"""运行时反射兜底：词库未收录时，用 inspect 现取签名与文档首段。

限制：只允许标准库模块（白名单），避免 import 第三方包触发副作用或拖慢启动。
"""

from __future__ import annotations

import builtins
import importlib
import inspect
import logging
import sys
from typing import Any

from . import config
from .kb import Entry, Param

log = logging.getLogger(config.APP_NAME)

REFLECT_WHITELIST: frozenset[str] = frozenset(sys.stdlib_module_names) | {
    "__main__", "builtins",
}

# 导入即有副作用/联网/弹窗的模块，一律拒绝（审核 P1-02）：
# antigravity 会 webbrowser.open 打开 xkcd，this 会 print 到 stdout。
REFLECT_DENY: frozenset[str] = frozenset({
    "antigravity", "this", "webbrowser", "turtle", "turtledemo", "tkinter",
    "idlelib", "ensurepip", "venv", "test", "pydoc", "pdb", "doctest",
    "cProfile", "pstats", "profile", "timeit", "site", "sysconfig",
})

_CACHE: dict[str, Entry | None] = {}
_MAX_DOC = 200


def _safe_import(modname: str) -> Any | None:
    top = modname.split(".")[0]
    if top not in REFLECT_WHITELIST or top in REFLECT_DENY:
        return None
    try:
        return importlib.import_module(modname)
    except Exception:  # 任何导入失败都只当作“取不到”
        return None


def _first_paragraph(doc: str | None) -> str:
    if not doc:
        return ""
    text = inspect.cleandoc(doc).strip()
    para = text.split("\n\n")[0].replace("\n", " ")
    return para[:_MAX_DOC]


def _params_from_signature(obj: Any) -> list[Param]:
    """从 inspect.signature 生成参数骨架（无中文说明，仅名字/类型/是否必填）。"""
    try:
        sig = inspect.signature(obj)
    except (TypeError, ValueError):
        return []
    out: list[Param] = []
    for name, p in sig.parameters.items():
        if p.kind is inspect.Parameter.VAR_POSITIONAL:
            shown, required = f"*{name}", "可变位置参数"
        elif p.kind is inspect.Parameter.VAR_KEYWORD:
            shown, required = f"**{name}", "可变关键字参数"
        elif p.kind is inspect.Parameter.KEYWORD_ONLY:
            shown = name
            required = "仅关键字；必填" if p.default is inspect.Parameter.empty else f"仅关键字；默认 {p.default!r}"
        elif p.default is inspect.Parameter.empty:
            shown, required = name, "必填"
        else:
            shown, required = name, f"可选，默认 {p.default!r}"
        ptype = "" if p.annotation is inspect.Parameter.empty else str(p.annotation)
        out.append(Param(name=shown, type=ptype, required=required))
    return out


def _describe(name: str, obj: Any, module: str) -> Entry:
    try:
        sig = str(inspect.signature(obj))
    except (TypeError, ValueError):
        sig = ""
    doc = _first_paragraph(inspect.getdoc(obj))
    kind = "class" if inspect.isclass(obj) else ("module" if inspect.ismodule(obj) else "function")
    return Entry(
        name=name,
        module=module,
        kind=kind,
        zh="",  # 反射拿不到中文释义，气泡会显示“未收录中文释义”
        signature=f"{name.split('.')[-1]}{sig}" if sig else "",
        usage=doc,
        params=_params_from_signature(obj),
        source="runtime",
        confidence=0.5,
    )


def reflect_lookup(name: str) -> Entry | None:
    """按 "a.b.c" 逐级反射；失败返回 None，绝不抛异常。"""
    key = name.strip()
    if not key:
        return None
    if key in _CACHE:
        return _CACHE[key]

    entry: Entry | None = None
    parts = key.split(".")

    for i in range(len(parts), 0, -1):
        modname = ".".join(parts[:i])
        obj = _safe_import(modname)
        if obj is None:
            continue
        rest = parts[i:]
        for attr in rest:
            try:
                obj = getattr(obj, attr)
            except AttributeError:
                obj = None
                break
        if obj is not None:
            entry = _describe(key, obj, modname)
            break

    if entry is None and len(parts) == 1:
        obj = getattr(builtins, key, None)
        if obj is not None:
            entry = _describe(key, obj, "builtins")

    _CACHE[key] = entry
    if len(_CACHE) > 500:  # 缓存上限，防内存膨胀
        _CACHE.clear()
        _CACHE[key] = entry
    return entry
