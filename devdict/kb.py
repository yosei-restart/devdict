"""SQLite FTS5 知识库：建库、三级检索、查询日志。

v1.1 起词条含参数级信息：params / returns / raises（存 JSON 文本列）。
schema 变更时自动丢弃重建（知识库是派生数据，可随时从 seed 重建）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import config
from .normalize import query_variants

log = logging.getLogger(config.APP_NAME)

SCHEMA_VERSION = "4"

# 数字段按英文读音读（`2d` 读 "two-D"），谐音用中文数字更好认
_DIGIT_PRON = {
    "0": ("zˈɪroʊ", "零"), "1": ("wˈʌn", "一"), "2": ("tˈu", "二"),
    "3": ("θrˈi", "三"), "4": ("fˈɔr", "四"), "5": ("fˈaɪv", "五"),
    "6": ("sˈɪks", "六"), "7": ("sˈɛvən", "七"), "8": ("ˈeɪt", "八"),
    "9": ("nˈaɪn", "九"),
}

# 单个字母的分段要按字母名读：c_ubyte 的 c 是 /si/（"西"），不能读成 /k/
_LETTER_PRON = {
    "a": ("eɪ", "诶"), "b": ("bi", "比"), "c": ("si", "西"), "d": ("di", "迪"),
    "e": ("i", "伊"), "f": ("ɛf", "艾夫"), "g": ("dʒi", "吉"), "h": ("eɪtʃ", "诶奇"),
    "i": ("aɪ", "爱"), "j": ("dʒeɪ", "杰"), "k": ("keɪ", "凯"), "l": ("ɛl", "艾尔"),
    "m": ("ɛm", "艾姆"), "n": ("ɛn", "艾恩"), "o": ("oʊ", "欧"), "p": ("pi", "皮"),
    "q": ("kju", "丘"), "r": ("ɑr", "阿尔"), "s": ("ɛs", "艾斯"), "t": ("ti", "提"),
    "u": ("ju", "尤"), "v": ("vi", "维"), "w": ("dʌbəlju", "达布留"), "x": ("ɛks", "艾克斯"),
    "y": ("waɪ", "歪"), "z": ("zi", "兹"),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, module TEXT DEFAULT '', kind TEXT DEFAULT 'function',
  zh TEXT DEFAULT '', ipa TEXT DEFAULT '', read_as TEXT DEFAULT '',
  signature TEXT DEFAULT '', usage TEXT DEFAULT '',
  example TEXT DEFAULT '', example_out TEXT DEFAULT '', example_result TEXT DEFAULT '',
  params_json TEXT DEFAULT '[]', returns_json TEXT DEFAULT '{}', raises_json TEXT DEFAULT '[]',
  params_partial INTEGER DEFAULT 0, params_total INTEGER DEFAULT 0,
  aliases TEXT DEFAULT '', alias_key TEXT DEFAULT '',
  source TEXT DEFAULT '', confidence REAL DEFAULT 0.9,
  updated_at TEXT DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_entries_name ON entries(name, module);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS query_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, query TEXT,
  hit_level INTEGER, entry_id INTEGER, rendered INTEGER DEFAULT 0,
  miss_reason TEXT, ms INTEGER, kind TEXT DEFAULT ''
);
"""

_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
  name, module, zh, aliases, content='entries', content_rowid='id', tokenize='unicode61'
);
"""

_FTS_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
  INSERT INTO entries_fts(rowid, name, module, zh, aliases)
  VALUES (new.id, new.name, new.module, new.zh, new.aliases);
END;
CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, name, module, zh, aliases)
  VALUES ('delete', old.id, old.name, old.module, old.zh, old.aliases);
END;
CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, name, module, zh, aliases)
  VALUES ('delete', old.id, old.name, old.module, old.zh, old.aliases);
  INSERT INTO entries_fts(rowid, name, module, zh, aliases)
  VALUES (new.id, new.name, new.module, new.zh, new.aliases);
END;
"""


@dataclass
class Param:
    """一个函数参数：作用 / 规格 / 怎么填 / 例 / 填错会怎样 / 联动。"""

    name: str
    type: str = ""
    required: str = ""
    role: str = ""
    spec: str = ""
    how: str = ""
    example: str = ""
    wrong: str = ""
    link: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> Param:
        return cls(
            name=str(d.get("name", "")),
            type=str(d.get("type", "")),
            required=str(d.get("required", "")),
            role=str(d.get("role", "")),
            spec=str(d.get("spec", "")),
            how=str(d.get("how", "")),
            example=str(d.get("example", "")),
            wrong=str(d.get("wrong", "")),
            link=str(d.get("link", "")),
        )

    def to_dict(self) -> dict:
        return {
            "name": self.name, "type": self.type, "required": self.required,
            "role": self.role, "spec": self.spec, "how": self.how,
            "example": self.example, "wrong": self.wrong, "link": self.link,
        }


@dataclass
class Entry:
    id: int | None = None
    name: str = ""
    module: str = ""
    kind: str = "function"
    zh: str = ""
    ipa: str = ""
    read_as: str = ""
    signature: str = ""
    usage: str = ""
    example: str = ""
    example_out: str = ""
    example_result: str = ""
    params: list[Param] = field(default_factory=list)
    returns: dict = field(default_factory=dict)
    raises: list[dict] = field(default_factory=list)
    params_partial: bool = False
    params_total: int = 0
    aliases: list[str] = field(default_factory=list)
    source: str = "curated"
    confidence: float = 0.9

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Entry:
        alias_raw = row["aliases"] or ""
        params = _loads(row["params_json"], [])
        returns = _loads(row["returns_json"], {})
        raises = _loads(row["raises_json"], [])
        return cls(
            id=row["id"], name=row["name"], module=row["module"] or "",
            kind=row["kind"] or "function", zh=row["zh"] or "", ipa=row["ipa"] or "",
            read_as=row["read_as"] or "", signature=row["signature"] or "",
            usage=row["usage"] or "", example=row["example"] or "",
            example_out=row["example_out"] or "",
            example_result=(
                row["example_result"] or "" if "example_result" in row.keys() else ""
            ),
            params=[Param.from_dict(p) for p in params if isinstance(p, dict)],
            returns=returns if isinstance(returns, dict) else {},
            raises=[r for r in raises if isinstance(r, dict)],
            params_partial=bool(row["params_partial"]) if "params_partial" in row.keys() else False,
            params_total=int(row["params_total"] or 0) if "params_total" in row.keys() else 0,
            aliases=[a for a in alias_raw.split(",") if a],
            source=row["source"] or "", confidence=row["confidence"] or 0.9,
        )


@dataclass
class LookupHit:
    entry: Entry
    hit_level: int  # 1 精确 2 FTS 3 模糊 4 反射
    score: float = 0.0


def _loads(text: str | None, default):
    try:
        return json.loads(text) if text else default
    except (json.JSONDecodeError, TypeError):
        return default


def _alias_key(aliases: list[str]) -> str:
    return "|" + "|".join(a.strip().lower() for a in aliases if a.strip()) + "|" if aliases else ""


def seed_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_seed(path: Path) -> list[Entry]:
    """读取 JSONL 词库（一行一条）。缺字段按默认值补齐。

    用 utf-8-sig 读：用户手写的 JSONL 多为记事本保存，带 BOM 会解析失败。
    """
    out: list[Entry] = []
    for i, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError as exc:  # pragma: no cover
            raise ValueError(f"seed 第 {i} 行不是合法 JSON: {exc}") from exc
        out.append(
            Entry(
                name=d.get("name", "").strip(),
                module=d.get("module", ""),
                kind=d.get("kind", "function"),
                zh=d.get("zh", ""), ipa=d.get("ipa", ""), read_as=d.get("read_as", ""),
                signature=d.get("signature", ""), usage=d.get("usage", ""),
                example=d.get("example", ""), example_out=d.get("example_out", ""),
                example_result=d.get("example_result", ""),
                params=[Param.from_dict(p) for p in (d.get("params") or []) if isinstance(p, dict)],
                returns=d.get("returns") or {},
                raises=[r for r in (d.get("raises") or []) if isinstance(r, dict)],
                params_partial=bool(d.get("params_partial")),
                params_total=int(d.get("params_total") or 0),
                aliases=list(d.get("aliases") or []),
                source=d.get("source", "curated"),
                confidence=float(d.get("confidence", 0.9)),
            )
        )
    return out


def import_user_entries(src: Path, dest: Path | None = None) -> tuple[int, int]:
    """把外部 JSONL 词条并入用户词库，返回 (新增, 覆盖已有)。

    只校验最关键的字段（name 非空），其余字段原样保留——
    用户写多少算多少，气泡缺哪块就不渲染哪块。同名同 module 视为覆盖。
    """
    dest = Path(dest) if dest else config.user_entries_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    merged: dict[tuple[str, str], dict] = {}
    if dest.exists():
        for line in dest.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(d, dict) and d.get("name"):
                merged[(d["name"].strip().lower(), str(d.get("module", "")))] = d
    added = replaced = 0
    for i, line in enumerate(Path(src).read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"第 {i} 行不是合法 JSON: {exc}") from exc
        name = str(d.get("name", "")).strip()
        if not name:
            raise ValueError(f"第 {i} 行缺 name 字段")
        d["name"] = name
        key = (name.lower(), str(d.get("module", "")))
        if key in merged:
            replaced += 1
        else:
            added += 1
        merged[key] = d
    dest.write_text(
        "\n".join(json.dumps(v, ensure_ascii=False) for v in merged.values()) + "\n",
        encoding="utf-8",
    )
    log.info("用户词条导入 %s：新增 %d 覆盖 %d", src, added, replaced)
    return added, replaced


def _lookup_seg(seg: str, table: dict[str, dict]) -> dict | None:
    """先按原样查，再去掉数字查（loop1 → loop），都不中返回 None。"""
    row = table.get(seg)
    if row is None:
        bare = re.sub(r"[^a-z]", "", seg)
        if bare != seg and len(bare) >= 3:
            row = table.get(bare)
    return row


def _seg_bits(seg: str, table: dict[str, dict]) -> tuple[str, str] | None:
    """把一段拆成「数字 / 字母」小块分别读音，全中才返回。

    `2d` → 二-D、`b64encode` → B-六四-encode、`PCA` → P-C-A。
    任一小块没有读音就返回 None（宁可整条不读，也不拼出半截）。
    """
    ipa: list[str] = []
    zh: list[str] = []
    # 全大写短段（PCA、DER、QS）是缩写，整体按字母名读
    if 2 <= len(seg) <= 6 and seg.isupper() and seg.isalpha():
        for ch in seg.lower():
            sym, z = _LETTER_PRON[ch]
            ipa.append(sym)
            zh.append(z)
        return ".".join(ipa), "-".join(zh)
    for part in re.findall(r"\d+|[A-Za-z]+", seg):
        if part.isdigit():
            for ch in part:
                sym, z = _DIGIT_PRON[ch]
                ipa.append(sym)
                zh.append(z)
        elif len(part) == 1:
            sym, z = _LETTER_PRON[part.lower()]
            ipa.append(sym)
            zh.append(z)
        else:
            row = _lookup_seg(part.lower(), table)
            if not row:
                return None
            bit = (row.get("ipa") or "").strip("/")
            if bit:
                ipa.append(bit)
            if row.get("read_as"):
                zh.append(row["read_as"])
    if not ipa:
        return None
    return ".".join(ipa), "-".join(zh)


def _pronounce_leaf(leaf: str, table: dict[str, dict]) -> tuple[str, str]:
    """整名优先 → 多段拼接 → 单段兜底，返回 (ipa, read_as)。

    旧实现按"整名 → 各分段"顺序查表，第一个命中就返回，导致 `read_bytes`
    读成 `/rˈed/`、`find_parent` 读成 `/fˈaɪnd/`——下划线命名的复合函数
    只读了第一段。现在整名查不到就把各段读音用 `.` 串起来；单个字母按
    字母名读（`c_ubyte` 的 c 不能读成 /k/）；数字段按数字读（`2d` → 二-D）。

    注意 `os.path.join` 这类只读 `join` 是**对的**：调用方已用
    `name.split(".")[-1]` 剥掉模块路径，用户不需要连着读 `os.path`。
    """
    low = leaf.lower()
    raw_segs = [re.sub(r"[^A-Za-z0-9]", "", p) for p in re.split(r"[_.]", leaf)]
    raw_segs = [s for s in raw_segs if s]
    segs = [s.lower() for s in raw_segs]
    keys = [low]
    merged = "".join(segs)
    if merged and merged != low:
        keys.append(merged)  # 表里存的是"去下划线整名"，如 absolutelinkerror
    for k in keys:
        row = _lookup_seg(k, table)
        if row:
            return row.get("ipa", ""), row.get("read_as", "")
    if len(raw_segs) >= 2:
        ipa_bits: list[str] = []
        zh_bits: list[str] = []
        for raw in raw_segs:
            got = _seg_bits(raw, table)
            if got is None:  # 有一段读不出就整条不读：半截读音比空着更误导
                return "", ""
            ipa_bits.append(got[0])
            zh_bits.append(got[1])
        return "/" + ".".join(ipa_bits) + "/", "-".join(zh_bits)
    # 兜底：单段名（叶子名就是一段）查表，取得到就读
    for s in segs:
        if len(s) < 3:
            continue
        row = _lookup_seg(s, table)
        if row:
            return row.get("ipa", ""), row.get("read_as", "")
    return "", ""


def _zh_bigrams(text: str) -> list[str]:
    """把中文查询拆成二字片段（`读取文件` → 读取/取文/文件），用于 AND 式 LIKE 检索。"""
    out: list[str] = []
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        out.extend(run[i:i + 2] for i in range(len(run) - 1))
    return list(dict.fromkeys(out))


class KnowledgeBase:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else config.db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self._prepare_schema()
        # 查询缓存：同一标识符反复查询（用户连按热键）时省掉 SQLite 往返
        self._search_cache: dict[tuple[str, int], list[LookupHit]] = {}
        # 详细记录开关（由 app 按 settings.log_query_text 同步）；False 时命中不落文本
        self.log_text = False
        self.fts = True
        try:
            self.conn.executescript(_FTS_SCHEMA)
            self.conn.executescript(_FTS_TRIGGERS)
        except sqlite3.OperationalError:  # 极少数构建无 FTS5
            self.fts = False
            log.warning("FTS5 不可用，降级为 LIKE 检索")
        self.conn.commit()

    def _prepare_schema(self) -> None:
        self.conn.executescript("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);")
        version = self._meta("schema_version")
        if version != SCHEMA_VERSION:
            # entries 是派生数据（seed 可重建）；query_log 是用户的使用痕迹，
            # 跨版本必须保住，只做加列迁移，不能顺手 DROP。
            for table in ("entries_fts", "entries"):
                self.conn.execute(f"DROP TABLE IF EXISTS {table}")
            log.info("知识库 schema %s -> %s，重建中", version, SCHEMA_VERSION)
        self.conn.executescript(_SCHEMA)
        self._ensure_query_log_columns()
        self._ensure_entries_columns()
        # 表达式索引：T1 精确查询用的是 lower(name)=lower(?)，没索引会全表扫描
        self.conn.executescript(
            "CREATE INDEX IF NOT EXISTS idx_entries_name_lower ON entries(lower(name));"
            "CREATE INDEX IF NOT EXISTS idx_entries_module ON entries(module);"
        )
        self._set_meta("schema_version", SCHEMA_VERSION)
        self.conn.commit()

    def _ensure_entries_columns(self) -> None:
        """老库增量补列，不重建库。

        example_result：示例代码真实跑出来的结果。早先只有 example_out（人工说明），
        结果 5 千多条都写着同一句占位话「结果（已在本地实跑验证）」，等于没验证也盖了章。
        """
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(entries)")}
        if "example_result" not in cols:
            self.conn.execute("ALTER TABLE entries ADD COLUMN example_result TEXT DEFAULT ''")
            log.info("entries 已补 example_result 列")

    def _ensure_query_log_columns(self) -> None:
        """老库增量补列：kind 记录这次命中的类型（hit/keyword/module/miss）。

        只加列不重建，历史查询记录不会丢。
        """
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(query_log)")}
        if "kind" not in cols:
            self.conn.execute("ALTER TABLE query_log ADD COLUMN kind TEXT DEFAULT ''")
            log.info("query_log 已补 kind 列")

    # ---------- 建库 ----------
    def _fill_pronunciation(self, entries: list[Entry]) -> None:
        """用随包分发的读音表补齐 ipa / read_as（词库自身没写读音的条目）。

        读音表由 CMUdict 在构建期离线生成，运行时不依赖 cmudict；查不到就留空，不臆造。
        """
        path = config.seed_path().with_name("pronounce.jsonl")
        if not path.exists():
            return
        try:
            table: dict[str, dict] = {}
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                d = json.loads(line)
                table[d["word"]] = d
        except (OSError, ValueError, KeyError) as exc:
            log.warning("读音表读取失败: %s", exc)
            return

        filled = 0
        for e in entries:
            if e.ipa and e.read_as:
                continue
            ipa, read_as = _pronounce_leaf(e.name.split(".")[-1], table)
            if not (ipa or read_as):
                continue
            if not e.ipa:
                e.ipa = ipa
            if not e.read_as:
                e.read_as = read_as
            filled += 1
        log.info("读音补齐 %d 条", filled)

    def all_names(self) -> list[str]:
        """全部词条名，供表单的模糊搜索自动补全用。"""
        rows = self.conn.execute("SELECT DISTINCT name FROM entries ORDER BY name").fetchall()
        return [r["name"] for r in rows]

    def count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) c FROM entries").fetchone()["c"])

    def count_with_params(self) -> int:
        """有参数级说明的词条数（v1.1 指标）。"""
        row = self.conn.execute(
            "SELECT COUNT(*) c FROM entries WHERE params_json IS NOT NULL AND params_json != '[]'"
        ).fetchone()
        return int(row["c"])

    def count_params(self) -> int:
        """参数块总数（每个参数算一块）。"""
        total = 0
        for row in self.conn.execute("SELECT params_json FROM entries"):
            total += len(_loads(row["params_json"], []))
        return total

    def _meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
        return row["v"] if row else None

    def _set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (key, value),
        )

    def fts_healthy(self, probe: str | None = None) -> bool:
        """用真实 MATCH 验证索引可用（只数主表行数会误判）。"""
        if not self.fts:
            return False
        if not probe:
            row = self.conn.execute("SELECT name FROM entries LIMIT 1").fetchone()
            if not row:
                return False
            probe = row["name"]
        try:
            row = self.conn.execute(
                "SELECT count(*) c FROM entries_fts WHERE entries_fts MATCH ?", (f'"{probe}"',)
            ).fetchone()
            return bool(row and row["c"] > 0)
        except sqlite3.OperationalError:
            return False

    def ensure_built(self, seed: Path | None = None, force: bool = False) -> int:
        seed = seed or config.seed_path()
        if not seed.exists():
            log.error("缺词库文件: %s", seed)
            return self.count()
        # 读音表也是输入源：只哈希 seed 的话，重生成 pronounce.jsonl 后
        # 老库不会重建，用户看到的仍是旧读音。
        h = seed_hash(seed)
        pron = seed.with_name("pronounce.jsonl")
        if pron.exists():
            h += ":" + seed_hash(pron)
        user = config.user_entries_path()
        if user.exists():
            h += ":" + seed_hash(user)  # 用户导入词条后也要触发重建
        if not force and self.count() > 0 and self._meta("seed_hash") == h:
            if not self.fts or self.fts_healthy():
                return self.count()
            log.warning("FTS 索引与主表不同步，触发重建")
        entries = load_seed(seed)
        # 建库期间关掉 fsync（写完立即恢复）：这段时间的数据可重建，不必每条落盘
        try:
            self.conn.execute("PRAGMA synchronous=OFF")
        except sqlite3.OperationalError:
            pass
        # 标准库全量骨架 + 已装第三方库骨架：中文精选优先，同名不再收录
        for extra_name in ("stdlib_index.jsonl", "thirdparty_index.jsonl"):
            index_path = seed.with_name(extra_name)
            if not index_path.exists():
                continue
            # 去重键必须是 (name, module)：库里唯一索引是 ux_entries_name(name, module)。
            # 只按 name 去重会把跨模块同名骨架整批误杀（实测 987 条，如 curated 里的
            # parse/walk/dump/encode 会让 ast.parse、ast.walk、base64.encode 全部消失）。
            curated = {(e.name.lower(), e.module) for e in entries}
            skeletons = []
            for e in load_seed(index_path):
                key = (e.name.lower(), e.module)
                if key in curated:
                    continue
                curated.add(key)
                e.source = extra_name.replace(".jsonl", "")
                e.confidence = 0.4
                skeletons.append(e)
            entries.extend(skeletons)
            log.info("%s 并入 %d 条", extra_name, len(skeletons))
        # 用户词条放最后：库里是 INSERT OR REPLACE + (name,module) 唯一索引，
        # 后写的自然覆盖内置的（同名同模块 = 用户想改这条）
        if user.exists():
            try:
                mine = load_seed(user)
            except ValueError as exc:
                log.warning("用户词条读取失败，已跳过: %s", exc)
                mine = []
            for e in mine:
                e.source = "user"
                e.confidence = 1.0
            entries.extend(mine)
            log.info("用户词条并入 %d 条", len(mine))
        self._fill_pronunciation(entries)
        with self.conn:
            self.conn.execute("DELETE FROM entries")
            # 批量插入期间先停掉 FTS 触发器，插入完再一次性 rebuild：
            # 否则每条 INSERT 都维护一次 FTS，再加一次 rebuild 等于做两遍
            if self.fts:
                self.conn.executescript(
                    "DROP TRIGGER IF EXISTS entries_ai;"
                    "DROP TRIGGER IF EXISTS entries_ad;"
                    "DROP TRIGGER IF EXISTS entries_au;"
                )
            now = datetime.now().isoformat(timespec="seconds")
            self.conn.executemany(
                """INSERT OR REPLACE INTO entries
                   (name, module, kind, zh, ipa, read_as, signature, usage,
                    example, example_out, example_result, params_json, returns_json,
                    raises_json, params_partial, params_total,
                    aliases, alias_key, source, confidence, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                [
                    (e.name, e.module, e.kind, e.zh, e.ipa, e.read_as, e.signature,
                     e.usage, e.example, e.example_out, e.example_result,
                     json.dumps([p.to_dict() for p in e.params], ensure_ascii=False),
                     json.dumps(e.returns, ensure_ascii=False),
                     json.dumps(e.raises, ensure_ascii=False),
                     1 if e.params_partial else 0, e.params_total,
                     ",".join(e.aliases), _alias_key(e.aliases), e.source, e.confidence, now)
                    for e in entries
                ],
            )
            if self.fts:
                self.conn.execute("INSERT INTO entries_fts(entries_fts) VALUES('rebuild')")
                self.conn.executescript(_FTS_TRIGGERS)
            self._set_meta("seed_hash", h)
            self._set_meta("built_at", now)
        if self.fts and not self.fts_healthy(entries[0].name if entries else None):
            log.warning("重建后 FTS 仍不可用，降级为 LIKE 检索")
            self.fts = False
        try:
            self.conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.OperationalError:
            pass
        log.info("词库已构建 entries=%d fts=%s", self.count(), self.fts)
        return self.count()

    # ---------- 检索 ----------
    def get(self, name: str) -> Entry | None:
        row = self.conn.execute(
            "SELECT * FROM entries WHERE lower(name)=lower(?) LIMIT 1", (name,)
        ).fetchone()
        return Entry.from_row(row) if row else None

    def search(self, query: str, limit: int = 3) -> list[LookupHit]:
        # 长文本（用户误选整段代码）会让 FTS/LIKE 扫描极慢（实测 568ms），先截断
        if len(query) > 200:
            query = query[:200]
        # 同一查询短时间内可能被重复触发（连按热键），命中缓存直接返回
        cache_key = (query, limit)
        cached = self._search_cache.get(cache_key)
        if cached is not None:
            return cached
        result = self._search_uncached(query, limit)
        if len(self._search_cache) > 256:
            self._search_cache.clear()
        self._search_cache[cache_key] = result
        return result

    def _search_uncached(self, query: str, limit: int = 3) -> list[LookupHit]:
        variants = query_variants(query)
        if not variants:
            return []

        # T1 精确名 / 别名：先只在中文精选里找，找不到再退到英文骨架
        curated_sql = "(source LIKE 'curated%' OR source LIKE 'bulk-zh%')"
        for v in variants:
            row = self.conn.execute(
                f"""SELECT * FROM entries WHERE lower(name)=lower(?) AND {curated_sql}
                    ORDER BY confidence DESC, length(name) LIMIT 1""",
                (v,),
            ).fetchone()
            if row:
                return [LookupHit(Entry.from_row(row), 1, 0.0)]
            row = self.conn.execute(
                f"""SELECT * FROM entries WHERE alias_key LIKE ? AND {curated_sql}
                    ORDER BY confidence DESC, length(name) LIMIT 1""",
                (f"%|{v.lower()}|%",),
            ).fetchone()
            if row:
                return [LookupHit(Entry.from_row(row), 1, 0.0)]

        for v in variants:
            row = self.conn.execute(
                "SELECT * FROM entries WHERE lower(name)=lower(?) ORDER BY length(name) LIMIT 1",
                (v,),
            ).fetchone()
            if row:
                return [LookupHit(Entry.from_row(row), 1, 0.0)]
            row = self.conn.execute(
                "SELECT * FROM entries WHERE alias_key LIKE ? ORDER BY length(name) LIMIT 1",
                (f"%|{v.lower()}|%",),
            ).fetchone()
            if row:
                return [LookupHit(Entry.from_row(row), 1, 0.0)]

        # T1.5 带点查询：按后缀匹配（pandas.Series.apply → Series.apply；sympy.simplify → *.simplify）
        for v in variants:
            if "." not in v:
                continue
            suffix = v.split(".")[-1].lower()
            row = self.conn.execute(
                """SELECT * FROM entries WHERE lower(name) LIKE ?
                   ORDER BY (source LIKE 'curated%' OR source LIKE 'bulk-zh%') DESC,
                            confidence DESC, length(name) LIMIT 1""",
                (f"%.{suffix}",),
            ).fetchone()
            if row:
                return [LookupHit(Entry.from_row(row), 1, 0.0)]

        # T2 FTS5（OR 连接，任一 token 命中即可）
        # 短查询（≤2 字符，如 x / np）走向 FTS 只会匹出无关条目，直接跳过
        _stripped = re.sub(r"[^\w\u4e00-\u9fff]", "", query)
        # 只把 ≤2 个 ASCII 字符视为短查询；中文两字（去重/排序）信息量大，照常检索
        short_query = len(_stripped) <= 2 and not re.search(r"[\u4e00-\u9fff]", _stripped)
        if self.fts and not short_query:
            tokens = [re.sub(r'["*():^]', " ", v).strip() for v in variants]
            tokens = [t for t in tokens if t]
            if tokens:
                match = " OR ".join(f'"{t}"' for t in tokens)
                try:
                    rows = self.conn.execute(
                        """SELECT e.*, bm25(entries_fts) AS score
                           FROM entries_fts JOIN entries e ON e.id = entries_fts.rowid
                           WHERE entries_fts MATCH ? ORDER BY score LIMIT ?""",
                        (match, limit),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
                if rows:
                    return [LookupHit(Entry.from_row(r), 2, float(r["score"])) for r in rows]

        # T3 中文/前缀模糊
        # 短查询（≤2 字符）不做子串模糊，否则 x / np 会匹出完全无关的条目
        if short_query:
            return []
        for q in variants[:3]:
            rows = self.conn.execute(
                """SELECT * FROM entries
                   WHERE zh LIKE ? OR name LIKE ? OR aliases LIKE ?
                   ORDER BY length(name) LIMIT ?""",
                (f"%{q}%", f"%{q}%", f"%{q}%", limit),
            ).fetchall()
            if rows:
                return [LookupHit(Entry.from_row(r), 3, 0.0) for r in rows]
        # T3b 中文二字片段：FTS5 的 unicode61 不切中文，整串 LIKE 又要求连续出现，
        # 「读取文件」在 zh 里写成「读取文件内容」才命中。拆成二字片段做 AND，
        # 词序略有差异也能找到；12k 行全表 LIKE 是毫秒级，不需要分词器依赖。
        grams = _zh_bigrams(_stripped)
        # 只取首尾两个片段：全都 AND 会让「读取文件」要求出现「取文」这种跨词片段，
        # 反而一条都命中不了（实测 73∩143 条被「取文」清成 0）
        if len(grams) > 1:
            grams = [grams[0], grams[-1]]
        if grams:
            where = " AND ".join(["zh LIKE ?"] * len(grams))
            rows = self.conn.execute(
                f"""SELECT * FROM entries WHERE {where}
                    ORDER BY (source LIKE 'curated%' OR source LIKE 'bulk-zh%') DESC,
                             confidence DESC, length(name) LIMIT ?""",
                (*[f"%{g}%" for g in grams], limit),
            ).fetchall()
            if rows:
                return [LookupHit(Entry.from_row(r), 3, 0.0) for r in rows]
        return []

    def member(self, query: str) -> Entry | None:
        """按“类.成员”找词条：`arr.flatten` → `ndarray.flatten`，`df.join` → `DataFrame.join`。

        只在查询前缀不是已知模块时兜底用：用户代码里的对象变量名千变万化
        （df / conn / arr / p），按变量名去比模块前缀必然落空。
        """
        suffix = (query or "").split(".")[-1].strip().lower()
        if not suffix:
            return None
        row = self.conn.execute(
            """SELECT * FROM entries
               WHERE name LIKE '%.%' AND lower(name) LIKE ?
               ORDER BY (source LIKE 'curated%' OR source LIKE 'bulk-zh%') DESC,
                        confidence DESC, length(name) LIMIT 1""",
            (f"%.{suffix}",),
        ).fetchone()
        return Entry.from_row(row) if row else None

    def is_module(self, name: str) -> bool:
        """这个名字是不是一个“模块”（有 ≥2 条同模块词条），用于裸模块名查询。"""
        key = (name or "").strip().lower()
        if not key:
            return False
        row = self.conn.execute(
            "SELECT count(*) c FROM entries WHERE lower(module)=?", (key,)
        ).fetchone()
        return bool(row and row["c"] >= 2)

    def module_entries(self, module: str, limit: int = 12) -> list[Entry]:
        """取某模块的词条（有中文的优先，再按名字排序）。"""
        rows = self.conn.execute(
            """SELECT * FROM entries WHERE lower(module)=lower(?)
               ORDER BY (kind='class') ASC, (zh='') ASC, name LIMIT ?""",
            (module, limit),
        ).fetchall()
        return [Entry.from_row(r) for r in rows]

    def module_count(self, module: str) -> int:
        row = self.conn.execute(
            "SELECT count(*) c FROM entries WHERE lower(module)=lower(?)", (module,)
        ).fetchone()
        return int(row["c"]) if row else 0

    def log_query(
        self,
        query: str,
        hit_level: int,
        ms: int,
        entry_id: int | None = None,
        rendered: int = 0,
        miss_reason: str | None = None,
        kind: str = "",
        keep_text: bool | None = None,
    ) -> None:
        """记录一次查询（WEL 采集）。

        隐私口径（方案 a「分离记录」）：命中时只记 entry_id，不落选中内容；只有未命中
        才记查询词——因为「缺哪些 API」是补词条的唯一数据源。日志与 DB 同一口径。
        用户在设置里打开「详细记录」后（self.log_text=True），命中时也会存原文。

        kind：这次响应属于哪条渲染路径（hit / keyword / module / miss）。
        关键字与模块名命中没有词条 id，控制台靠它把空白行解释清楚。

        keep_text：显式指定"要不要留原文"。复制即查、划选即查这类**不是你亲手选的**
        内容一律传 False —— 剪贴板里可能是密码，宁可丢一条缺口线索也不能落库。
        """
        miss = entry_id is None and not hit_level
        if keep_text is False:
            stored = ""
        else:
            stored = query[:200] if (miss or self.log_text) else ""
        log.info(
            "query=%s hit=%s ms=%d rendered=%d kind=%s",
            stored or "<命中，内容未记录>", hit_level, ms, rendered, kind or "-",
        )
        try:
            with self.conn:
                self.conn.execute(
                    "INSERT INTO query_log(ts, query, hit_level, entry_id, rendered,"
                    " miss_reason, ms, kind) VALUES(?,?,?,?,?,?,?,?)",
                    (
                        datetime.now().isoformat(timespec="seconds"),
                        stored, hit_level, entry_id, rendered, miss_reason, ms, kind,
                    ),
                )
        except sqlite3.Error:
            pass

    def clear_query_log(self) -> int:
        """清空查询记录，返回删除行数。

        除隐私清理外也用于"重置统计"；删的是使用痕迹，不影响词库本身。
        """
        try:
            with self.conn:
                row = self.conn.execute("SELECT count(*) c FROM query_log").fetchone()
                n = int(row["c"]) if row else 0
                self.conn.execute("DELETE FROM query_log")
        except sqlite3.Error as exc:
            log.warning("清空查询记录失败: %s", exc)
            return 0
        # VACUUM 不能在事务里执行，所以放在上面的 with 提交之后再单独跑
        try:
            self.conn.execute("VACUUM")
        except sqlite3.Error:
            pass
        return n

    def close(self) -> None:
        self.conn.close()
