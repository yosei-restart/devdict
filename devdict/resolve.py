"""把“选区 → 命中”的决策逻辑抽成纯函数，供 app 与测试共用。

规则：
- 整串是标识符 → 直接查（词库 → 反射兜底）
- 不是标识符 → 从选区提取候选，**逆序**尝试（越靠里/越靠后的调用越可能是目标：
  `tuple(sorted(` 应先查 `sorted`），命中即止
- 候选全不中 → 用整段查一次（保留反射兜底机会）
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .kb import Entry, KnowledgeBase, LookupHit
from .normalize import (
    clean,
    dunder_help,
    extract_identifiers,
    is_dunder,
    is_python_keyword,
    is_simple_identifier,
    keyword_help,
    keyword_params,
    keyword_syntax,
)
from .reflect import reflect_lookup

# 常见导入别名 → 真实顶层包名（查询 np.array / pd.read_csv 时不要被前缀过滤掉）
MODULE_ALIAS: dict[str, str] = {
    "np": "numpy",
    "pd": "pandas",
    "plt": "matplotlib",
    "mpl": "matplotlib",
    "tf": "tensorflow",
    "nn": "torch",
    "torch": "torch",
    "bs4": "bs4",
    "sklearn": "sklearn",
    "sp": "scipy",
}


@dataclass
class Resolution:
    query: str = ""
    hit: LookupHit | None = None
    note: str = ""
    candidates: list[str] | None = None
    raw_empty: bool = False
    tried: list[str] = field(default_factory=list)
    module: str = ""                      # 非空表示“模块名查询”，应展示模块总览
    module_entries: list = field(default_factory=list)
    module_total: int = 0
    keyword: str = ""                  # 非空表示“Python 关键字”，应展示关键字解释
    keyword_help: str = ""
    keyword_syntax: str = ""           # 关键字怎么写（语法骨架）
    keyword_params: list = field(default_factory=list)  # 关键字的语法槽位（参数级）


def lookup_one(kb: KnowledgeBase, q: str, limit: int = 3) -> LookupHit | None:
    """查一个词：先按「模块前缀 + 末段名」精确定位，再退到通用搜索 / 反射。

    带点查询先按模块定位是必要的：`np.array` 的候选里既有 numpy.array，也有
    numpy.char 下名字形如 char.array 的骨架条目。只靠通用搜索会按 name 长度和
    confidence 排序，把 char.array 顶到前面（2026-12-13 修复骨架误杀后暴露）。
    """
    if q.count(".") == 1:
        parts = q.split(".")
        prefix = MODULE_ALIAS.get(parts[0].lower(), parts[0].lower())
        suffix = parts[-1]
        row = kb.conn.execute(
            "SELECT * FROM entries WHERE lower(name)=lower(?) AND (lower(module)=? "
            "OR lower(module) LIKE ?) ORDER BY confidence DESC, length(module) LIMIT 1",
            (suffix, prefix, prefix + ".%"),
        ).fetchone()
        if row:
            return LookupHit(Entry.from_row(row), 1, 0.0)
    hits = kb.search(q, limit=limit)
    if hits:
        return hits[0]
    entry = reflect_lookup(q)
    return LookupHit(entry, 4, 0.0) if entry is not None else None


def _is_module(kb: KnowledgeBase, name: str) -> bool:
    return hasattr(kb, "is_module") and kb.is_module(name)


def _qualified_member(query: str, entry) -> bool:
    """`df.join` / `conn.rowcount` 这类：前缀是局部变量，词条是「类.成员」形式 → 放行。

    只对「两段式」查询生效：`unittest.mock.patch` 这种真正的模块路径必须继续
    走反射，否则会匹到 Flask.patch 这类同名成员。也只对词条名带点号的成员词条生效，
    所以 `info.unit` 不会匹到 numpy 里裸名的 unit。
    """
    if query.count(".") != 1:
        return False
    name = (entry.name or "").lower()
    suffix = query.lower().split(".")[-1]
    return "." in name and name.endswith("." + suffix)


def _member_fallback(kb: KnowledgeBase, query: str):
    """前缀不是已知模块时（arr.flatten），按成员名去找「类.成员」词条。"""
    if query.count(".") != 1:
        return None
    getter = getattr(kb, "member", None)
    if getter is None:  # 测试里的假 kb 没有这个方法
        return None
    entry = getter(query)
    return LookupHit(entry, 1, 0.0) if entry is not None else None



def _module_resolution(
    kb: KnowledgeBase, name: str, candidates: list[str], tried: list[str]
) -> Resolution:
    """模块总览（裸模块名 / import 行里的模块名）。"""
    return Resolution(
        query=name,
        module=name,
        module_entries=kb.module_entries(name, limit=12),
        module_total=kb.module_count(name),
        candidates=candidates,
        tried=tried,
    )


def resolve(raw: str, kb: KnowledgeBase, limit: int = 3) -> Resolution:
    q = clean(raw)
    if not q:
        return Resolution(raw_empty=True)

    # `import a.b as c`：别名只是本地名字，要解释的是模块路径本身（否则 c 会匹到别的词条）
    m = re.match(r"import\s+([\w.]+)", q)
    if m:
        return resolve(m.group(1), kb, limit)

    if is_python_keyword(q):
        # 关键字（if / for / class…）：给中文解释，别去匹 ast.If 这类骨架条目
        return Resolution(
            query=q,
            keyword=q,
            keyword_help=keyword_help(q),
            keyword_syntax=keyword_syntax(q),
            keyword_params=keyword_params(q),
        )

    if is_dunder(q):
        # 协议方法（__init__ / __call__…）：给协议说明，别去匹别的库里同名的 init / call
        help_text = dunder_help(q)
        if help_text:
            return Resolution(query=q, keyword=q, keyword_help=help_text)
        builtin = reflect_lookup(q)
        if builtin is not None:
            return Resolution(query=q, hit=LookupHit(builtin, 4, 0.0))

    if is_simple_identifier(q):
        # 裸模块名（shutil / pandas / os.path）：给模块总览，而不是随机匹一个函数。
        # 但若同时存在同名精确词条（pydantic.BaseModel 既是类、又是子模块前缀），优先给词条。
        if hasattr(kb, "is_module") and kb.is_module(q):
            exact = lookup_one(kb, q, limit)
            short = q.split(".")[-1]
            # 仅当末段是“类名”（首字母大写）且有精确词条时才返回词条；
            # 小写末段（os.path / pandas.plotting）仍给模块概览
            if (
                exact is not None
                and exact.hit_level == 1
                and short[:1].isupper()
                and exact.entry.name.split(".")[-1] == short
            ):
                return Resolution(query=q, hit=exact)
            return Resolution(
                query=q,
                module=q,
                module_entries=kb.module_entries(q, limit=12),
                module_total=kb.module_count(q),
            )
        hit = lookup_one(kb, q, limit)
        # 带点的查询要校验模块前缀，否则 codecs.lookup 会匹到 pandas 的 DataFrame.lookup、
        # xml.sax.make_parser 会匹到 Group.make_parser
        if hit is not None and "." in q:
            prefix = MODULE_ALIAS.get(q.split(".")[0].lower(), q.split(".")[0].lower())
            mod = (hit.entry.module or "").split(".")[0].lower()
            same_name = hit.entry.name.lower() == q.lower()
            if mod != prefix and not same_name and not _qualified_member(q, hit.entry):
                hit = None
        # 前缀是局部变量（arr.flatten / df.join）→ 按成员名兜底
        if hit is None and "." in q:
            hit = _member_fallback(kb, q)
        # 前缀不符（词库没有这个词）→ 用反射现场取签名，而不是给用户一条错条目
        if hit is None and "." in q:
            entry = reflect_lookup(q)
            if entry is not None:
                hit = LookupHit(entry, 4, 0.0)
        return Resolution(query=q, hit=hit)

    candidates = extract_identifiers(raw) or extract_identifiers(q)
    # 排序：带点号的（shutil.copy2）优先；其次是“处于调用位置”的（sorted(...) 里的 sorted）；
    # 最后按出现顺序逆序（越靠里越可能是目标）
    dotted = [c for c in candidates if "." in c]
    plain = [c for c in candidates if "." not in c]
    call_site = re.findall(r"([A-Za-z_]\w*(?:\.\w+)*)\s*\(", raw or "")
    # 最内层调用优先：tuple(sorted(...)) 应先查 sorted
    called_plain = [c for c in reversed(call_site) if c in plain]
    rest_plain = [c for c in reversed(plain) if c not in called_plain]
    ordered = dotted + called_plain + rest_plain
    tried: list[str] = []
    for cand in ordered:
        tried.append(cand)
        # 选区里含模块名时给模块总览：`import json` 不能匹到 JSON、`import numpy as np` 不能报未收录。
        # 带点的候选（os.path / shutil.copy2）先按条目查，查不到再整体当模块看
        if "." not in cand and _is_module(kb, cand):
            return _module_resolution(kb, cand, candidates, tried)
        found = lookup_one(kb, cand, limit)
        # 只认精确命中（层 1）或反射（层 4）；模糊命中会把 info.unit 匹到 as_unit
        if found is not None and found.hit_level not in (1, 4):
            found = None
        # 带点的候选（shutil.copy2 / pandas.read_csv）要求模块前缀对得上，
        # 否则 info.unit 会匹到 numpy 里名叫 unit 的函数
        if found is not None and "." in cand:
            prefix = MODULE_ALIAS.get(cand.split(".")[0].lower(), cand.split(".")[0].lower())
            mod = (found.entry.module or "").split(".")[0].lower()
            if (
                mod != prefix
                and found.entry.name.lower() != cand.lower()
                and not _qualified_member(cand, found.entry)
            ):
                found = None
        if found is None and "." in cand:
            found = _member_fallback(kb, cand)
        if found is not None:
            return Resolution(
                query=cand,
                hit=found,
                note=f"选区含多段，已用「{cand}」查询",
                candidates=candidates,
                tried=tried,
            )

    # 没有识别到任何标识符：含中文时仍要查（中文释义检索是核心功能）；
    # 纯数字/符号则不查，避免误命中
    if not candidates:
        if re.search(r"[\u4e00-\u9fff]", q):
            return Resolution(query=q, hit=lookup_one(kb, q, limit), candidates=[], tried=tried)
        return Resolution(query=q, hit=None, candidates=[], tried=tried)

    # 候选全不中：整段兜底一次，但只接受精确命中，避免 FTS 匹出无关条目。
    # 长文本（用户误选整段代码）不再整段查——几乎不可能命中，且扫描很慢
    if len(q) > 60:
        return Resolution(query=q, hit=None, candidates=candidates, tried=tried)
    found = lookup_one(kb, q, limit)
    if found is not None and found.hit_level not in (1, 4):
        found = None
    return Resolution(query=q, hit=found, candidates=candidates, tried=tried)