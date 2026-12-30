# 🧠 DevDict

### 取词气泡 — 光标旁浮出一条中文注解，看懂 Python 标识符的含义、参数与读音

[![License](https://img.shields.io/badge/License-%E9%9D%9E%E5%95%86%E4%B8%9A-orange.svg?style=flat-square)](LICENSE) [![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg?style=flat-square&logo=python&logoColor=white)](https://www.python.org) [![PySide6](https://img.shields.io/badge/UI-PySide6%206.11-41CD52.svg?style=flat-square&logo=qt&logoColor=white)](https://doc.qt.io/qtforpython/) [![Platform](https://img.shields.io/badge/Platform-Windows%2010%2B-0078D4.svg?style=flat-square&logo=windows&logoColor=white)](https://www.microsoft.com/windows) [![Offline](https://img.shields.io/badge/%E7%A6%BB%E7%BA%BF-%E9%9B%B6%E8%81%94%E7%BD%91-lightgrey.svg?style=flat-square)](#-隐私与安全) [![Version](https://img.shields.io/badge/Version-1.0.1-blue.svg?style=flat-square)](https://github.com/yosei-restart/devdict/releases)

**划词即查 · 中文释义 · 参数级说明 · IPA 音标 + 中文谐音 · 完全离线**

[功能特性](#-功能特性) · [快速开始](#-快速开始) · [使用方式](#️-使用方式三种取词) · [配置说明](#️-配置说明) · [词库数据](#-词库数据) · [目录结构](#-目录结构) · [许可证](#-许可证)

---

## 📖 项目简介

**DevDict** 是一款运行在 **Windows 桌面**上的取词工具。你在任何编辑器、浏览器、终端里选中一个英文标识符，按下热键（或直接拖选松手），光标旁就会浮出一条气泡，告诉你：

- 这个词 **中文是什么意思**（`serializer` → 序列化器）
- 它的 **参数** 怎么传、**返回** 什么、会抛什么 **异常**
- 它 **怎么读**（IPA `/ˈsɜːrtɪd/` + 中文谐音「索提德」）

词库 12,804 条，全部内置，**不联网、不调用任何 AI、不上传任何内容**。

### 💡 为什么不用搜索引擎 / 官方文档 / 问 AI？

| 传统方式 | DevDict |
|---|---|
| 复制 → 切浏览器 → 搜索 → 翻文档，来回四五次 | **选中 + 一个热键**，气泡原地弹出，视线不离开代码 |
| 官方文档全英文，一个词看五分钟 | **中文一句话**说清它是干什么的 |
| 只告诉你「这个函数干什么」，不告诉你参数怎么填 | **参数级说明**：每个参数类型、是否必填、默认值 |
| 不会读，跟同事讨论时念错 | **IPA + 中文谐音**，照着念就对 |
| 在线词典要联网，内网 / 断网环境用不了 | **完全离线**，词库随包分发 |
| 问 AI 方便，但会把你的代码发到别人服务器 | **零联网**，进程不发一个字节 |

### 🎯 目标用户

- **Python 初学者**：查文档看不懂英文，需要一个「中文缓冲层」
- **跨语言开发者**：写 Python 但母语不是英语，读标准库签名费劲
- **非英语母语工程师**：开会、讲代码时不想把 `iterator` 念成「以特rator」
- **内网 / 涉密环境开发者**：不能联网，也不能把代码贴给在线 AI
- **需要长时间专注的人**：不想为查一个词切走注意力

---

## 📸 界面截图

| 划词查词 | 参数级说明 |
|---|---|
| ![气泡](docs/assets/bubble_preview.png) | ![参数](docs/assets/param_open.png) |

| 设置窗口（含 AI 补全双页签） | 控制台（概览 / 查询日志 / 错误日志 / 设置） |
|---|---|
| ![设置](docs/assets/screen_settings.png) | ![控制台](docs/assets/screen_console.png) |

| 分组聚合（pandas groupby） | 读表（pandas read_csv） |
|---|---|
| ![groupby](docs/assets/screen_groupby.png) | ![read_csv](docs/assets/screen_readcsv.png) |

| 关键字语法卡（for） | 模块词条一览 |
|---|---|
| ![关键字](docs/assets/screen_keyword.png) | ![模块](docs/assets/screen_module.png) |

---

## ✨ 功能特性

### 🔍 取词气泡

**选中即查，原地浮出，不打断思路**

- 💬 **光标旁弹出**：气泡跟随鼠标位置，自动避让屏幕边缘
- 🖱 **四种关闭方式各自可开关**：单击关闭、双击复制全文、`Esc` 关闭、点外部关闭
- 🧭 **三段信息**：中文释义 → 参数与返回 → 读音，一眼扫完
- 🧭 **选区里挑词**：拖选时自动提取标识符，带点号的优先、处于调用位置的优先（`result = pd.read_csv("a.csv")` 会挑出 `pd.read_csv`）
- 📋 **能复制气泡里的文字**：关掉「单击关闭」后拖选文字，松手即自动复制（气泡不抢键盘焦点，所以 `Ctrl+C` 对它无效）

### 🗣 读音（IPA + 中文谐音）

**不会英语也能照着念**

- 🔤 **IPA 国际音标**：`/ˈsɔːrtɪd/`，标准和词典一致
- 🀄 **中文谐音**：`索提德`，按音节给，不是一个音素一个字
- ✅ **全量覆盖**：12,804 条**全部**有读音，读音表 5,769 条

### 📚 词库与中文释义

**12,804 条，分三层来源，不编造**

| 层 | 条数 | 中文 |
|---|---|---|
| 人工精编（Python 内置 + 常用库） | 2,623 | ✅ 全有 |
| 批量精编（规则 + 词条特征） | 3,109 | ✅ 全有 |
| 第三方库骨架（只抓签名） | 6,094 | ❌ 无（显式标注「未收录」，不糊弄） |
| 标准库骨架（只抓签名） | 978 | ❌ 无（同上） |

### ⌨️ 三种取词方式

- ⌨️ **全局热键**：默认 `Ctrl+Alt+1`，可自定义，**不需要管理员权限**；万一钩子启动失败会自动退到 `Ctrl+Alt+Shift+1`；被别的软件占用时只在托盘提示一句（走键盘钩子不独占，两个程序会同时响应，仍能取词）
- 🖱 **划选自动查**：鼠标拖选后松手即查，只认**单个函数**——纯中文、超过 200 字符、拖选多行（2 个以上函数调用）、英文散文一律丢弃不弹；**取到的内容会留在剪贴板里**，可以直接 `Ctrl+V` 粘贴
- 📋 **复制即查**：**默认关闭**（剪贴板里常有密码），需要可在设置里打开
- 🚫 **截图不取词**：松手后观察 250 ms 剪贴板，若被换成新图片就判定为截图，直接放弃，连 `Ctrl+C` 都不发（不猜任何窗口属性，实测 ShareX 松手后 63 ms 才写板）
- ⏸ **暂停取词**：托盘菜单一键停 10 分钟（再点立即恢复），也可在设置里配一个暂停热键（默认不占键）；暂停期间三条通道都不查、也不注入按键

### ⚙️ 设置、托盘与控制台

- 🧷 **托盘常驻**：右键菜单含控制台、添加词条、设置、暂停取词、打开日志/数据目录、导出诊断包、清除查询记录、清空本地数据
- 🖥 **控制台**：概览 KPI / 查询日志 / 错误日志 / 集中设置 四个页签，2 秒自动刷新；设置页带「撤销修改」与「恢复默认值」，改错了不用逐项改回去
- 💾 **设置持久化**：`%LOCALAPPDATA%\DevDict\settings.json`
- 🔁 **配置迁移**：升级时自动把「复制即查」重置为关闭，之后你自己开就不再动
- 🧪 **自检命令**：`DevDict.exe --selftest` 会建库、跑查询、渲染气泡并截图

### 🤖 AI 补全（可选，自带 Key）

- 🔗 **默认不存在**：地址 / Key / 模型三项任一为空，气泡里就不会出现「AI 补全」入口，绝不偷偷发请求、绝不花钱
- 🧩 **常用提供商预设**：DeepSeek / Kimi / 智谱 GLM / 通义 / 硅基流动 / OpenAI / Ollama，选中后地址与候选模型自动填好
- 🧪 **测试连接**：只探一次 `/models` 列可用模型，不发补全请求、不产生 token 费用
- 🏷 **结果可溯源**：补全写入本地词库并标记「AI 生成·未验证」，示例代码只展示不执行

### 🛡 隐私与边界

- 🔌 **零网络**：程序不发任何请求，不需要账号
- 📂 **本地存储**：只写 `%LOCALAPPDATA%\DevDict\` 下的配置与索引
- 🙈 **不读剪贴板**（默认）：只有你主动打开「复制即查」才会读

---

## 🚀 快速开始

### 方式一：直接下载（推荐，零配置）

1. 到 [Releases](https://github.com/yosei-restart/devdict/releases) 下载 `DevDict-v1.0.1-windows-x64.zip`
2. 解压到任意目录（不要放在 `C:\Program Files`，那里需要管理员权限）
3. 双击 `DevDict.exe`，托盘出现图标即启动成功
4. 随便打开一个编辑器，选中 `sorted`，按 `Ctrl+Alt+1`

> 无代码签名，首次运行 Windows SmartScreen 会提示，点「更多信息 → 仍要运行」。

### 方式二：源码运行

```bat
:: 1. 克隆仓库
git clone https://github.com/yosei-restart/devdict.git
cd devdict

:: 2. 建虚拟环境并装依赖
python -m venv .venv
.venv\Scripts\activate
pip install -e .

:: 3. 启动
python -m devdict
```

### 方式三：自己打包 exe

```bat
pip install pyinstaller
python build_exe.py

:: 产物
:: dist\DevDict\DevDict.exe
```

打包细节与踩坑记录见 [BUILD.md](BUILD.md)。

---

## ⌨️ 使用方式（三种取词）

| 方式 | 操作 | 默认状态 | 说明 |
|---|---|---|---|
| 热键取词 | 选中文本 → `Ctrl+Alt+1` | **开** | 最可靠，任何能选中文字的地方都能用（纯中文选区会被丢弃） |
| 划选自动查 | 鼠标拖选 → 松手 | **开** | 只认单个函数：纯中文、超 200 字符、多行多函数、英文散文都直接丢弃；截图拉框会被识别并跳过 |
| 复制即查 | `Ctrl+C` | **关** | 剪贴板可能含密码，默认不偷看 |

热键冲突时启动会托盘提示，可在设置里换。**不需要管理员权限**：实际触发走 pynput 键盘钩子（不会独占组合键，别的软件仍能响应），`RegisterHotKey` 只在启动时探一次占用情况。

---

## ⚙️ 配置说明

配置文件：`%LOCALAPPDATA%\DevDict\settings.json`

| 字段 | 默认 | 含义 |
|---|---|---|
| `hotkey` | `<ctrl>+<alt>+1` | 全局热键 |
| `fallback_hotkey` | `<ctrl>+<alt>+<shift>+1` | 热键钩子启动失败时的备用键（占用不会触发切换，只会托盘提示） |
| `pause_hotkey` | `""`（空 = 不占键） | 暂停/恢复取词的热键，与取词键重复时保存会被拦 |
| `drag_lookup` | `true` | 划选松手自动查 |
| `clipboard_watch` | `false` | 复制即查（隐私默认关） |
| `auto_hide_ms` | `25000` | 气泡自动关闭时间（毫秒），0 = 不自动隐藏 |
| `bubble_width` | `500` | 气泡宽度（像素） |
| `capture_timeout_ms` | `400` | 取词超时（拿不到选中文本就放弃） |
| `max_results` | `3` | 一次最多返回几条候选（选区太宽时显示候选清单） |
| `log_level` | `INFO` | 日志级别 |
| `log_query_text` | `false` | 日志是否记录查询词原文（默认只记词名不记上下文） |
| `api_base` | `""` | OpenAI 兼容接口地址，如 `https://api.deepseek.com/v1` |
| `api_key` | `""` | 你自己的 Key，只写本机，不外发 |
| `api_model` | `""` | 模型名，如 `deepseek-chat` |
| `api_provider` | `""` | 选中的提供商预设 id，空 = 自定义地址 |
| `api_protocol` | `openai-chat` | 接口协议，目前只实现 OpenAI Chat Completions |
| `api_timeout_s` | `30` | 单次补全请求超时（秒） |
| `click_close` | `true` | 单击气泡（含卡片边缘）就关闭；关掉后可拖选气泡里的文字，**松手即自动复制到剪贴板** |
| `dblclick_copy` | `true` | 双击气泡复制全文并关闭；关掉后双击不复制也不关闭，交给正常选词 |
| `esc_close` | `true` | 按 `Esc` 关闭气泡（全局监听） |
| `outside_close` | `true` | 点击气泡以外的区域关闭 |

> 四条关闭开关默认全开，等于加开关前的行为；但保存时至少要求留一条，四条全关会被拦下（否则气泡只能退出程序才消失）。自动隐藏时长 `auto_hide_ms` 是第五条关闭路径，设 0 表示不自动隐藏。

### 命令行开关

| 参数 | 作用 |
|---|---|
| `--selftest` | 自检：建库、查 3 个词、试反射、渲染气泡并截图，最后一行 `[selftest] PASS` |
| `--lookup 词` | 命令行查词，打印释义与读音 |
| `--build-kb` | 强制重建本地索引 |
| `--import-entries 路径` | 把 JSONL 词条导入本地用户词库并重建 |
| `--export-md 路径` | 导出 Markdown 词库手册（配 `--only-curated` 只导有中文的） |
| `--export-module 模块` | 只导出某个模块，如 `os.path` |
| `--version` | 版本号 |

---

## 📚 词库数据

| 指标 | 数值 |
|---|---|
| 词条总数 | **12,804** |
| 中文释义覆盖 | 5,732 条（44.8%） |
| 读音覆盖 | **12,804 / 12,804（100%）** |
| 读音表条目 | 5,769 条（由 CMU 发音词典离线生成） |
| 参数级词条 | 10,452 条带参数信息；其中人工层 5,732 条另有返回值与可运行示例 |
| 数据来源 | Python 标准库（978 条）+ 25 个第三方库（6,094 条）：numpy / pandas / scipy / matplotlib / scikit-learn / Pillow / sympy / requests / SQLAlchemy / Jinja2 / flask / httpx / bs4 / pydantic / openpyxl / rich / click / tqdm / psutil / joblib / keyring / librosa / PyWavelets / PyYAML / aiohttp |

中文释义缺口集中在第三方库骨架（只抓签名，不写中文）——**这是设计选择，不是缺陷**：宁可标注「未收录」，也不编造假释义。

### 数据来源与版权

- **中文释义是本项目为教学目的改写的摘要**（单条约 10–60 字），不是官方文档原文转录，也不是官方中文译本的复制。
- 英文 `docstring` 首段只是机器提取的签名与用途说明，用于离线检索，未整章搬运。
- IPA 音标由 CMU 发音词典离线转换，中文谐音为本项目原创。
- 各 API 的著作权归原作者（Python Software Foundation 及各第三方库作者），本项目不主张对其的权利。
- **权利人异议**：若认为某条内容侵权，请提 [Issue](https://github.com/yosei-restart/devdict/issues) 指明词条，核实后 7 日内修改或删除。详见 [licenses/NOTICE.md](licenses/NOTICE.md)。

---

## 📁 目录结构

```
devdict/
├── devdict/                 # 应用代码
│   ├── app.py               # 托盘、热键、主循环
│   ├── bubble.py            # 取词气泡窗口
│   ├── kb.py                # SQLite FTS5 词库与三级检索
│   ├── config.py            # 配置读写与迁移
│   ├── normalize.py         # 查询归一化与变体
│   └── data/                # 随包数据（12,804 词条）
│       ├── seed_entries.jsonl
│       ├── stdlib_index.jsonl
│       ├── thirdparty_index.jsonl
│       ├── pronounce.jsonl  # 读音表
│       └── param_docs.jsonl # 参数中文说明
├── docs/                    # 文件总览 + 界面截图
├── assets/icon.ico          # 程序图标
├── build_exe.py             # PyInstaller 打包（spec 由它自动生成，不入库）
```

---

## 📊 环境要求

| 项 | 要求 |
|---|---|
| 系统 | Windows 10 1809+ / Windows 11（x64） |
| 运行 exe | 无需安装 Python，无需管理员权限 |
| 源码运行 | Python 3.11+、PySide6 6.11、pynput 1.8 |
| 网络 | **不需要**（全程离线） |

---

## ⚠️ 已知限制（诚实清单）

| 限制 | 说明 |
|---|---|
| 中文释义只覆盖 44.8% | 第三方库骨架层 7,072 条没有中文，气泡会明确显示「未收录中文释义（骨架）」 |
| 中文查词只能用命令行 | 取词气泡**一律丢弃纯中文选区**（中文不是代码）；中文释义检索只能用 `devdict --lookup 排序`。该检索按首尾二字片段 AND 匹配：`读取文件` 能命中 `read_text`，`排序方法` 实测 0 条 |
| 读音只保证「能听回原词」 | 判据是机器往返识别，不是母语者听感；个别长词重音位置可能有争议 |
| 无代码签名 | SmartScreen 会拦一次 |
| 只支持 Windows | 未做 macOS / Linux 适配 |
| 划选只认单个函数 | 拖选超过 200 字符、含 2 个以上函数调用、或纯中文的选区一律丢弃不弹（一次只展示一个函数，多个时展示哪个都是猜）；要查长代码里的某个函数，请只选那一个名字 |
| 气泡不跟随滚动 | 气泡固定弹出位置，滚动页面需重新取词 |

---

## 🔒 隐私与安全

| 项 | 事实 |
|---|---|
| 联网 | **零**。代码里没有任何 HTTP 客户端调用 |
| 上传 | **零**。查询内容、选中文本、剪贴板都不出本机 |
| 数据落盘 | 仅 `%LOCALAPPDATA%\DevDict\`：配置、SQLite 索引、查询日志（仅记词名，不记上下文） |
| 剪贴板 | 默认**不读**；打开「复制即查」后才读取，可随时关闭 |
| 权限 | 普通用户权限运行，不装服务、不改注册表、不开机自启（除非你在设置里开） |

---

## 📖 文档索引

| 文档 | 内容 |
|---|---|
| [USAGE.md](USAGE.md) | **使用说明**：三个取词入口、气泡操作、托盘与全部设置项 |
| [BUILD.md](BUILD.md) | 自己打包成 exe 的步骤与踩坑 |
| [docs/29_文件架构总览.md](docs/29_文件架构总览.md) | 每个文件干什么、数据怎么流转 |

---

## 🤝 贡献

欢迎提 Issue 报问题（附上：什么软件里划的什么词、期望看到什么、实际看到什么）。数据修正类 PR 请说明**依据**（官方文档链接 / 词典音标），不接受「我觉得应该是这样」。

---

## 📄 许可证

**代码：[PolyForm Noncommercial 1.0.0](LICENSE)（非商业许可，源码可见）**

| 使用场景 | 是否允许 | 说明 |
|---|---|---|
| 个人学习、研究、做实验、业余项目、自用 | ✅ 允许 | 可使用、修改、再分发 |
| 学校、慈善机构、公共研究机构、公立医院、政府机构 | ✅ 允许 | 不问经费来源 |
| 公司/企业业务目的（含内部自用工具） | ⚠️ **需事先书面授权** | 邮件 295238021@qq.com 说明用途 |
| 再分发（任何场景） | ✅ 允许 | 须随附许可全文或官方 URL + 全部 `Required Notice` 行 |

> 本许可**不是** OSI 认证的开源许可证，属于「源码可见」（source-available）。
> 一句话：**随便学、随便用、随便改；拿去做生意要先问一声。**

- **随包 Qt / PySide6**：LGPL-3.0，允许替换，详见包内 `licenses/` 与 [licenses/NOTICE.md](licenses/NOTICE.md)
- **词库数据**：由公开词典与官方文档整理，仅供学习参考，不保证与最新版本完全一致

---

## 📧 联系方式

- **商用授权**：295238021@qq.com
- **GitHub Issues**：[提交 Issue](https://github.com/yosei-restart/devdict/issues)
