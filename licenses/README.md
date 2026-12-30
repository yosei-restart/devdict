# licenses/ · 许可文本

本目录存放**可独立核验的完整许可文本**，分发二进制时原样随包，不依赖联网。

| 文件 | 内容 | 来源 |
|---|---|---|
| `lgpl-3.0.txt` | LGPL-3.0 全文（PySide6 / pynput 使用） | https://www.gnu.org/licenses/lgpl-3.0.txt |
| `gpl-3.0.txt` | GPL-3.0 全文（LGPL-3.0 正文引用它） | https://www.gnu.org/licenses/gpl-3.0.txt |
| `NOTICE.md` | 本项目与第三方组件声明（唯一一份，根目录不再放副本） | 本项目 |
| `PySide6/` | Qt 发行包自带的许可声明（由 `--licenses` 从 dist-info 收进来） | PySide6 wheel |

> 根目录的 `LICENSE` 是本项目主许可（PolyForm Noncommercial 1.0.0），放在根目录才能被 GitHub 识别，同样只有一份。

## 打包时自动复制

```bat
python build_exe.py
```

打包成功后，`LICENSE`、`NOTICE.md` 与 `licenses/*.txt` 会**自动**复制到 `dist\DevDict\`，
打 ZIP 时把 `dist\DevDict\` 整个目录打进去即可，不需要手工搬许可文件。

## 刷新 Qt 许可声明

```bat
python build_exe.py --licenses
```

会把 `site-packages/pyside6*.dist-info/licenses/*.txt` 收进 `licenses/PySide6/`。
PySide6 6.11 的 wheel **没有** `PySide6/LICENSES/` 目录（早先版本才有），也不要指望 wheel 带 LGPL 全文——
全文由本目录的 `lgpl-3.0.txt` / `gpl-3.0.txt` 提供。

## 来源核对（可自行复核）

| 组件 | 官方地址 |
|---|---|
| LGPL-3.0 全文 | https://www.gnu.org/licenses/lgpl-3.0.txt（7,652 字节） |
| GPL-3.0 全文（LGPL 引用） | https://www.gnu.org/licenses/gpl-3.0.txt（35,149 字节） |
| PySide6 / Qt 许可与第三方清单 | https://wiki.qt.io/Qt_Licensing ｜ https://doc.qt.io/qt-6/licenses-used-in-qt.html |
| pynput | https://github.com/moses-palmer/pynput/blob/master/COPYING.LGPL |
| pywin32 | https://github.com/mhammond/pywin32/blob/main/LICENSE.txt |
| Python 3.11 | https://docs.python.org/3.11/license.html |

## 校验清单（发布前）

- [ ] `licenses/lgpl-3.0.txt`、`licenses/gpl-3.0.txt` 在位（字节数与上表一致）
- [ ] `licenses/NOTICE.md` 存在（仓库唯一一份，根目录不放副本）
- [ ] `dist\DevDict\` 内含 `LICENSE`、`NOTICE.md` 与两个 `.txt`（打包脚本自动复制，无需手工）
- [ ] README 的"许可证"一节与实际文件一致
