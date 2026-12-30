# BUILD · 打包指南

把 DevDict 打成 Windows 可执行程序（用户无需装 Python）。全流程离线，不需要网络。

---

## 1. 前置

| 项 | 要求 |
|---|---|
| 系统 | Windows 10 / 11 x64 |
| Python | **3.11**（与开发环境一致；3.12+ 未验证） |
| 依赖 | `pip install -r requirements.txt` + `pip install pyinstaller` |
| 磁盘 | 预留 ~500 MB（`build/` 中间产物 + `dist/` 产物） |

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pip install pyinstaller
```

## 2. 一键打包

```bat
python build_exe.py --clean
:: 或双击 run_build.bat（= 检查依赖 → 打包 → 自检产物）
```

图标：`assets/icon.ico`（16,958 B 多尺寸图标，随仓库提供），存在时自动传给 `--icon`。没放图标文件时程序会调用 `devdict/app.py::_make_icon` 现场画一个「蓝底白 D」当托盘图标兜底——那只是运行时图形，不会导出 `.ico`。

产物：

```
dist\DevDict\DevDict.exe        ← 双击这个（onedir，启动 1-2 秒）
dist\DevDict\                    ← 整个目录一起分发
```

### 参数

| 参数 | 作用 | 何时用 |
|---|---|---|
| （默认） | onedir | 推荐：启动快，Qt 库可替换（LGPL 合规更简单） |
| `--onefile` | 单文件 | 图省事；启动会慢 2–5 秒（每次解压到临时目录） |
| `--clean` | 打包前删 `build/` `dist/` | 换版本时 |
| `--licenses` | 只整理 `licenses/`，不打包 | 只补许可文件 |

## 3. 打包做了什么

```bat
python -m PyInstaller --name DevDict --onedir --windowed --noconfirm --clean ^
  --add-data "devdict\data;devdict/data" ^
  --hidden-import pynput.keyboard._win32 ^
  --hidden-import pynput.mouse._win32 ^
  --hidden-import win32clipboard ^
  --hidden-import win32con ^
  --collect-submodules pynput ^
  run_devdict_entry.py
```

> 实际调用以 `build_exe.py` 为准：它还会按需加 `--icon assets\icon.ico` 与 PySide6 的 `--hidden-import`。上面只是把关键参数摊开便于理解。

关键点：

- **`--add-data devdict/data`**：`RUNTIME_DATA` 里那 5 个数据文件必须进包（seed_entries / stdlib_index / thirdparty_index / pronounce / param_docs），否则启动时查不到词条或缺读音（`config.seed_path()` 指向包内 `devdict/data`）。
- **`--hidden-import pynput.*._win32`**：pynput 按平台动态选后端，PyInstaller 静态分析扫不到。
- **`--hidden-import win32clipboard/win32con`**：pywin32 的 C 扩展同理。
- **`--windowed`**：不弹黑框。CLI 参数在 `--windowed` 下照样能往当前控制台输出——实测 `dist\DevDict\DevDict.exe --lookup sorted` 正常打印释义；只有排查启动崩溃时才需要临时去掉该参数看 traceback。
- **`run_devdict_entry.py`**：独立入口，避免把 `app.py` 当脚本跑导致相对导入失败。

## 4. 打包后必须验证（3 步）

```bat
:: ① 版本能出来（说明依赖都打进去了）
dist\DevDict\DevDict.exe --version

:: ② 词库能查（说明 data 打进去了）
dist\DevDict\DevDict.exe --lookup sorted

:: ③ 托盘与热键（人工）
dist\DevDict\DevDict.exe
::   在记事本里选中 enumerate → Ctrl+Alt+1 → 气泡出现
::   托盘右键 → 设置… → 改热键 → 保存 → 新热键生效
```

常见失败对照：

| 现象 | 原因 | 处理 |
|---|---|---|
| 启动闪退、无窗口 | 缺 hidden-import | 用 `--windowed` 改成控制台版（去掉该参数）看 traceback |
| 查询提示"未收录"且无签名 | `devdict/data` 没进包 | 检查 `--add-data` 分隔符：Windows 用 `;`，Linux/macOS 用 `:` |
| `--lookup` 打印乱码/报错 | 控制台 GBK | 程序已内置 UTF-8 重定向；仍异常请 `chcp 65001` |
| 杀软误报 | PyInstaller 单文件常见 | 用 onedir，或对 exe 做代码签名 |

## 5. 分发合规（必做）

1. `python build_exe.py` → 打包成功后**自动**把 `LICENSE` 与 `licenses/NOTICE.md` 复制进 `dist\DevDict\`
2. 打 ZIP 时把 `dist\DevDict\` 整个目录打进去即可，许可文本已在里面
3. 发布说明里写清：PySide6/pynput 为 **LGPLv3**，本项目代码为 **PolyForm Noncommercial 1.0.0（非商业）**

> 许可文件在仓库里**只存一份**：根目录 `LICENSE` + `licenses/NOTICE.md` + `licenses/*.txt`，不再互相复制，避免副本不同步。
> LGPL-3.0 与 GPL-3.0 全文已随仓库（`licenses/lgpl-3.0.txt`、`licenses/gpl-3.0.txt`）——PySide6 的 wheel 不带这两份全文，必须自带。
> `python build_exe.py --licenses` 只用于刷新 Qt 发行包自带的许可声明到 `licenses/PySide6/`。
> 检查清单见 [licenses/README.md](licenses/README.md)。

## 6. 版本与发布

| 项 | 规则 |
|---|---|
| 版本号 | `devdict/config.py::__version__`（当前 1.0.1） |
| 发布 | GitHub Release 附 `DevDict-<版本>.zip`，正文写"相对上一版改了什么" |
| 数据变更 | 词库变了只需重新打包（`devdict/data/` 下的数据文件会被 `build_exe.py` 的 `RUNTIME_DATA` 一起收进 exe，漏一个装机版就静默缺功能） |

## 7. 已知限制

- 只支持 Windows：`pywin32` / 全局热键 / `%LOCALAPPDATA%` 都是 Windows 专属。
- 未做代码签名：SmartScreen 会提示"未知发布者"，点"更多信息 → 仍要运行"。
- 打包体积主要来自 Qt。`build_exe.py` **已默认排除**程序用不到的 Qt 子模块（WebEngine、Quick/QML、Multimedia、Charts、3D、Pdf、Sql 等 32 项），不需要你手工加参数。
