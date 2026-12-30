"""PyInstaller 入口：只做一件事——调用 devdict 的 main()。

独立成文件，避免把 app.py 当脚本直接跑（那样相对导入会失败）。
"""

from devdict.app import main

if __name__ == "__main__":
    raise SystemExit(main())
