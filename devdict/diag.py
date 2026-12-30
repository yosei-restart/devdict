"""导出诊断包：把一个 zip 交给支持者就能定位大部分问题。

放进去的：版本、运行环境、设置、词库统计、查询**聚合**统计、日志文件。
不放进任何东西：用户选中的原文（query_log 的 query 列只参与计数，绝不落盘）、
密钥、剪贴板内容。这条是硬约束。
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import sys
import zipfile
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from . import config


def _env_info() -> dict:
    info = {
        "python": sys.version.split()[0],
        "executable": Path(sys.executable).name,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
    }
    try:
        import PySide6

        info["pyside6"] = PySide6.__version__
    except Exception:
        info["pyside6"] = "未安装"
    try:
        import pynput

        info["pynput"] = getattr(pynput, "__version__", "未知")
    except Exception:
        info["pynput"] = "未安装"
    return info


def _kb_stats(conn) -> dict:
    """词库统计：只看分布，不看具体条目名。"""
    total, zh = conn.execute(
        "SELECT count(*), sum(CASE WHEN zh!='' THEN 1 ELSE 0 END) FROM entries"
    ).fetchone()
    by_source = conn.execute(
        "SELECT source, count(*) FROM entries GROUP BY source ORDER BY 2 DESC"
    ).fetchall()
    modules = conn.execute("SELECT count(DISTINCT module) FROM entries").fetchone()[0]
    return {
        "entries": total,
        "with_chinese": zh,
        "chinese_ratio": round(zh / total, 3) if total else 0.0,
        "modules": modules,
        "by_source": {str(s or "(空)"): n for s, n in by_source},
    }


def _query_stats(conn) -> dict:
    """查询聚合统计。**禁止**输出 query 列内容。"""
    row = conn.execute(
        "SELECT count(*), sum(CASE WHEN hit_level>0 THEN 1 ELSE 0 END), "
        "avg(ms), sum(rendered) FROM query_log"
    ).fetchone()
    total, hits, avg_ms, rendered = row
    miss = conn.execute(
        "SELECT miss_reason, count(*) FROM query_log WHERE miss_reason IS NOT NULL "
        "GROUP BY miss_reason ORDER BY 2 DESC"
    ).fetchall()
    return {
        "queries": total or 0,
        "hits": hits or 0,
        "hit_ratio": round((hits or 0) / total, 3) if total else 0.0,
        "avg_ms": round(avg_ms, 1) if avg_ms else 0.0,
        "rendered": rendered or 0,
        "miss_reasons": {str(k): v for k, v in miss},
    }


def _log_files() -> list[Path]:
    base = config.log_path()
    out = []
    for p in (base, base.with_suffix(".log.1"), base.with_suffix(".log.2")):
        if p.exists():
            out.append(p)
    return out


def export(out_dir: Path, settings: config.Settings, kb=None, stamp: str | None = None) -> Path:
    """生成诊断包 zip，返回路径。kb 传入时附带词库/查询统计。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = out_dir / f"DevDict_diag_{stamp}.zip"

    payload: dict[str, str] = {}
    payload["env.json"] = json.dumps(_env_info(), ensure_ascii=False, indent=2)
    payload["settings.json"] = json.dumps(asdict(settings), ensure_ascii=False, indent=2)
    if kb is not None:
        payload["kb_stats.json"] = json.dumps(_kb_stats(kb.conn), ensure_ascii=False, indent=2)
        payload["query_stats.json"] = json.dumps(_query_stats(kb.conn), ensure_ascii=False, indent=2)

    env = _env_info()
    lines = [
        f"DevDict 诊断包  {stamp}",
        f"版本：{config.__version__}",
        f"Python：{env['python']}  PySide6：{env['pyside6']}  pynput：{env['pynput']}",
        f"系统：{env['platform']}  CPU：{env['cpu_count']} 核",
        f"数据目录：{config.app_dir()}",
        "",
        "本包不含：你选中的原文、剪贴板内容、任何密钥。",
        "查询统计只给条数与命中率，不给文本。",
    ]
    payload["summary.txt"] = "\n".join(lines)

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, text in payload.items():
            zf.writestr(name, text)
        for log_file in _log_files():
            zf.write(log_file, f"logs/{log_file.name}")
    return zip_path


def copy_to_desktop(zip_path: Path) -> Path | None:
    """把诊断包复制到桌面（导出目录不可写时的兜底）。"""
    desktop = Path.home() / "Desktop"
    if not desktop.exists():
        return None
    try:
        target = desktop / Path(zip_path).name
        shutil.copy2(zip_path, target)
        return target
    except OSError:
        return None
