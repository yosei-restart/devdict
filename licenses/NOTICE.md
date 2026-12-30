# NOTICE · 第三方组件与许可

本仓库代码以 **PolyForm Noncommercial 1.0.0（非商业许可，源码可见）** 发布（见 [../LICENSE](../LICENSE)）：
个人学习、研究、业余项目与非商业组织可自由使用与修改；**公司/企业等业务目的须先取得书面授权**。
运行时依赖与随包内容涉及以下第三方组件；
分发二进制（EXE/ZIP）时**必须**同时附带本文件与 `licenses/` 目录。

## 运行时依赖（随包分发）

| 组件 | 版本 | 许可 | 说明 |
|---|---|---|---|
| **PySide6**（Qt for Python） | 6.11.1 | **LGPL-3.0**（也可选 GPL/商业） | 本项目按 LGPLv3 动态链接使用，未修改 Qt 源码；用户可自行替换同版本 Qt 库 |
| **pynput** | 1.8.2 | **LGPL-3.0** | 全局热键与键鼠监听 |
| **pywin32** | 312 | **PSF-2.0** | Windows 剪贴板与窗口 API |
| Python 运行时 | 3.11.9 | **PSF-2.0** | 打包时随 exe 内嵌 |

> LGPL 义务摘要：① 声明使用了该库与版本；② 附完整许可文本；③ 允许用户替换该库（动态链接/可替换文件形式即可）。
> 完整文本随仓库提供：`licenses/lgpl-3.0.txt`（LGPL-3.0 全文）、`licenses/gpl-3.0.txt`（GPL-3.0 全文，LGPL 正文引用它）、
> `licenses/PySide6/`（Qt 发行包自带的许可声明）。打包时这些文件会**自动复制进 `dist\DevDict\`**。
> 替换方式：PySide6 以独立动态库随包分发，直接替换 `dist\DevDict\_internal\PySide6\` 下的同名 DLL 即可，无需重新编译本项目。

## 词库数据来源

| 来源 | 许可 | 使用方式 |
|---|---|---|
| CPython 标准库文档与 `inspect` 签名 | PSF-2.0 | 摘录英文 docstring 首段与签名，中文释义为本项目原创 |
| Pillow / aiohttp / beautifulsoup4 / click / Flask / httpx / Jinja2 / joblib / keyring / librosa / matplotlib / numpy / openpyxl / pandas / psutil / pydantic / PyWavelets / requests / rich / scipy / scikit-learn / SQLAlchemy / sympy / tqdm / PyYAML（**共 25 个**，按本机实际扫描结果） | 各自开源许可：MIT / BSD / Apache-2.0 / PSF / ISC / MIT-CMU / MPL-2.0，**无 GPL/AGPL**（逐库版本与许可可自行用 `pip show` 核对） | 仅摘录函数签名与 docstring 首段用于离线查词；中文说明为本项目原创 |

**署名方式**：每条词条都带 `module` 字段标明来源模块或库（如 `os`、`pandas`），
第三方骨架条目的 `module` 即其来源库。本项目**未在词条中记录逐条库版本**，
核对签名时请以该库官方文档中对应版本的说明为准。
若某库要求特定署名格式，请在 Issue 中告知，本项目会按其要求补齐。

### 版权口径（重要）

- 词条的 **中文释义是本项目面向教学目的改写的摘要**，不是官方文档的原文转录，也不是官方中文译本的复制；
  单个词条的释义通常为 10–60 字，不含原文段落。
- 英文 `docstring` 首段仅作为**函数签名与用途的机器提取结果**用于离线检索，未做整章搬运。
- 各 API 的著作权归原作者（Python Software Foundation 及各第三方库作者），本项目不主张对这些内容的权利。
- **权利人异议通道**：若您认为某条内容侵犯了您的权利，请在
  [Issues](https://github.com/yosei-restart/devdict/issues) 说明具体词条，
  本项目核实后会**在 7 日内修改或删除**该内容。

## 字体与图标

| 项 | 许可 |
|---|---|
| 界面字体 | 显式指定系统黑体 `SimHei`，不随包分发字体文件 |
| 应用图标 | 本项目原创绘制（`devdict/app.py::_make_icon` 程序生成），随本项目许可 |

## 未使用的内容

- 未使用任何 GPL/AGPL 代码或数据。
- 未内嵌任何商业字体、商业图标库。
- 词库不包含第三方库的完整源码，只包含签名与文档摘要。

---

最后更新：2026-12-31
