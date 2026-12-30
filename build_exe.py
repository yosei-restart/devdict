"""PyInstaller 打包脚本：把 DevDict 打成可双击运行的 Windows 程序。

用法：
    python build_exe.py              # onedir（推荐，启动快、便于替换 Qt 库）
    python build_exe.py --onefile    # 单文件（启动慢 2-5 秒，体积相近）
    python build_exe.py --licenses   # 只整理 licenses/ 目录，不打包
    python build_exe.py --clean      # 打包前清掉 build/ dist/

产物：
    dist/DevDict/DevDict.exe        （onedir）
    dist/DevDict.exe                （onefile）
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_NAME = "DevDict"


def _site_packages() -> Path:
    import PySide6  # noqa: F401  # 确认已安装

    return Path(PySide6.__file__).resolve().parent


def copy_licenses() -> int:
    """把 PySide6 发行包里的 Qt 许可声明收进 licenses/PySide6/。

    注意：PySide6 6.11 的 wheel **没有** `PySide6/LICENSES/` 目录（早先版本才有），
    许可声明藏在 `pyside6-*.dist-info/licenses/` 里，所以这里按 dist-info 找。
    LGPL-3.0 / GPL-3.0 全文由仓库自带的 `licenses/*.txt` 提供（wheel 里同样没有），
    不联网、不依赖安装目录。
    本项目的 LICENSE 与 NOTICE.md 是仓库里唯一一份（根 `LICENSE`、`licenses/NOTICE.md`），
    这里不生成副本——副本会不同步，曾出现 licenses/NOTICE.md 停在旧版、仍引用已删文档。
    """
    dst = ROOT / "licenses"
    dst.mkdir(exist_ok=True)
    count = 0

    sp = _site_packages().parent
    sources = sorted(sp.glob("pyside6*-*.dist-info/licenses"))
    if sources:
        target = dst / "PySide6"
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        for lic_dir in sources:
            for f in lic_dir.glob("*.txt"):
                shutil.copy2(f, target / f.name)
                count += 1
        print(f"[licenses] Qt 许可声明 -> {target}（{count} 个文件）")
    else:
        print("[licenses] 未找到 PySide6 许可声明（见 licenses/README.md 手动获取）")
    return count


def copy_legal_to_dist(onefile: bool) -> None:
    """把许可文本复制到产物根目录：用户解压后一眼可见，不用翻进 licenses/。"""
    target = ROOT / "dist" if onefile else ROOT / "dist" / APP_NAME
    target.mkdir(parents=True, exist_ok=True)
    items = [(ROOT / "LICENSE", "LICENSE"), (ROOT / "licenses" / "NOTICE.md", "NOTICE.md")]
    items += [(p, p.name) for p in sorted((ROOT / "licenses").glob("*.txt"))]
    for src, name in items:
        if src.exists():
            shutil.copy2(src, target / name)
        else:
            print(f"[licenses] 缺少 {src}，分发合规有缺口")
    print(f"[licenses] {len(items)} 个许可文件 -> {target}")


RUNTIME_DATA = (
    "seed_entries.jsonl",
    "stdlib_index.jsonl",
    "thirdparty_index.jsonl",
    "pronounce.jsonl",
    "param_docs.jsonl",
)


def stage_data() -> Path:
    """只把运行时真正读的这几个文件拷进临时目录，避免把开发期草稿和备份目录打进包。

    清单漏项会让装机版「静默缺功能」——曾漏过 pronounce.jsonl，源码跑正常、装完没读音。
    `RUNTIME_DATA` 是唯一准绳：`kb.py` 实际读的文件名必须都在这里，漏一个装机版就静默缺功能。
    """
    stage = ROOT / "build" / "data_runtime"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    for name in RUNTIME_DATA:
        src = ROOT / "devdict" / "data" / name
        if src.exists():
            shutil.copy2(src, stage / name)
        else:
            print(f"[stage] 缺少 {name}（运行时可能查不到该层词条）")
    total = sum(f.stat().st_size for f in stage.iterdir()) / 1024 / 1024
    print(f"[stage] 运行时词库 {len(list(stage.iterdir()))} 个文件，合计 {total:.1f} MB")
    return stage


def build(onefile: bool, clean: bool) -> int:
    # 先清再 stage：否则 --clean 会把刚生成的 build/data_runtime 删掉
    if clean:
        for d in ("build", "dist"):
            shutil.rmtree(ROOT / d, ignore_errors=True)
    data_dir = stage_data()

    icon = ROOT / "assets" / "icon.ico"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--name", APP_NAME,
        "--onefile" if onefile else "--onedir",
        "--windowed",
        *([f"--icon={icon}"] if icon.exists() else []),
        "--noconfirm",
        "--clean",
        # 词库数据必须随包（app.py 通过 config.seed_path() 读取包内 data/）
        "--add-data", f"{data_dir}{';' if sys.platform == 'win32' else ':'}devdict/data",
        "--hidden-import", "pynput.keyboard._win32",
        "--hidden-import", "pynput.mouse._win32",
        "--hidden-import", "win32clipboard",
        "--hidden-import", "win32con",
        "--hidden-import", "PySide6.QtCore",
        "--hidden-import", "PySide6.QtGui",
        "--hidden-import", "PySide6.QtWidgets",
        # 不要吞掉 Qt 依赖
        "--collect-submodules", "pynput",
        # 程序完全没用到的 Qt 子模块全部排除：默认就瘦，不让用户自己想办法
        *[
            arg
            for mod in (
                "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
                "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQml",
                "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtSpatialAudio",
                "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtSensors",
                "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
                "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
                "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtSql", "PySide6.QtTest",
                "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtUiTools",
                "PySide6.QtSerialPort", "PySide6.QtSerialBus", "PySide6.QtWebChannel",
                "PySide6.QtWebSockets", "PySide6.QtRemoteObjects", "PySide6.QtTextToSpeech",
            )
            for arg in ("--exclude-module", mod)
        ],
        str(ROOT / "run_devdict_entry.py"),
    ]
    print("[build]", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=ROOT)
    if proc.returncode != 0:
        print("[build] 失败，退出码", proc.returncode)
        return proc.returncode

    out = ROOT / "dist" / (f"{APP_NAME}.exe" if onefile else f"{APP_NAME}/{APP_NAME}.exe")
    if not out.exists():
        print(f"[build] 未找到产物：{out}")
        return 1
    size_mb = out.stat().st_size / 1024 / 1024
    copy_legal_to_dist(onefile)
    print(f"[build] 成功：{out}（{size_mb:.1f} MB），许可文本已随包")
    return 0


def _force_utf8_stdio() -> None:
    """Windows 控制台代码页可能装不下中文，统一改成 UTF-8 + replace。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main() -> int:
    _force_utf8_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--onefile", action="store_true", help="打成单文件（启动较慢）")
    ap.add_argument("--clean", action="store_true", help="打包前清理 build/ dist/")
    ap.add_argument("--licenses", action="store_true", help="只整理 licenses/，不打包")
    args = ap.parse_args()

    copy_licenses()
    if args.licenses:
        return 0
    return build(args.onefile, args.clean)


if __name__ == "__main__":
    raise SystemExit(main())
