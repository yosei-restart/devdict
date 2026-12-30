"""路径与配置。所有可调参数集中在此，禁止散落硬编码。"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_NAME = "DevDict"
__version__ = "1.0.1"

# 配置结构版本。改动「已有字段的默认值」时必须 +1，并在 _migrate 里写对应的迁移，
# 否则老 settings.json 里的旧值会盖掉新默认（文件优先）。
SETTINGS_VERSION = 2


def app_dir() -> Path:
    """%LOCALAPPDATA%\\DevDict（不存在则创建）。"""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    d = Path(base) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return app_dir() / "devdict.db"


def log_path() -> Path:
    return app_dir() / "devdict.log"


def settings_path() -> Path:
    return app_dir() / "settings.json"


def seed_path() -> Path:
    """内置词库文件（随包发布）。"""
    return Path(__file__).with_name("data") / "seed_entries.jsonl"


def param_docs_path() -> Path:
    """参数说明表（随包发布）：参数名 → 中文说明，气泡展开全部参数时用。"""
    return Path(__file__).with_name("data") / "param_docs.jsonl"


def user_entries_path() -> Path:
    """用户自己追加的词条（%LOCALAPPDATA%\\DevDict\\user_entries.jsonl）。

    和内置词库一样是一行一条 JSONL；同名同模块时覆盖内置词条。
    打包后的 exe 里内置词库是只读的，这是用户唯一能加词的入口。
    """
    return app_dir() / "user_entries.jsonl"


@dataclass
class Settings:
    hotkey: str = "<ctrl>+<alt>+1"
    fallback_hotkey: str = "<ctrl>+<alt>+<shift>+1"
    capture_timeout_ms: int = 400
    bubble_width: int = 500
    auto_hide_ms: int = 25000
    max_results: int = 3
    log_level: str = "INFO"
    # 详细记录：默认关。开启后命中时也把选中内容写进本地 query_log（仅本机 db，不联网）。
    # 关闭时命中不落文本、未命中才留词，用于补词条缺口分析。
    log_query_text: bool = False
    # 复制即查：任何软件里 Ctrl+C 复制到像标识符的文本就自动查（默认关：
    # 剪贴板里常有密码/无关内容，且与"手动按热键"的口径不同，交给用户自己开）
    clipboard_watch: bool = False
    # 划选即查：鼠标拖选后松手自动查（默认开；位移与时长都设了门槛防误触）
    drag_lookup: bool = True
    # 暂停/恢复取词的全局热键（pynput 写法）。空串 = 不占键，只用托盘菜单切换
    pause_hotkey: str = ""
    # 气泡关闭方式：四条独立开关，默认全开（与加开关前的行为完全一致）。
    # 关掉「单击关闭」后，可以用鼠标拖选气泡里的文字再 Ctrl+C 复制。
    click_close: bool = True      # 单击气泡（含卡片边缘）关闭
    dblclick_copy: bool = True    # 双击复制全文；关掉后双击不复制也不关闭，交给正常选词
    esc_close: bool = True        # 按 Esc 关闭（全局监听）
    outside_close: bool = True    # 点击气泡以外的区域关闭
    # 首次启动的“图标在托盘溢出区”提示是否已经显示过（只提示一次）
    tray_hint_shown: bool = False
    # AI 补全：用户自带的 OpenAI 兼容接口（DeepSeek/Moonshot/通义/Ollama/LM Studio 都兼容）。
    # 三项任一为空 → 气泡里不出现「AI 补全」入口，绝不偷偷发请求、绝不偷偷花钱。
    api_base: str = ""        # 例 https://api.deepseek.com/v1（要带 /v1）
    api_key: str = ""         # 只写本机 settings.json，不外发
    api_model: str = ""       # 例 deepseek-chat
    api_timeout_s: int = 30
    # 设置页里选中的提供商预设（见 autofill.PROVIDERS 的 id）；空串 = 自定义地址
    api_provider: str = ""
    # API 协议。本期只实现 OpenAI Chat Completions，其余在界面上置灰、保存时拦截
    api_protocol: str = "openai-chat"
    # 配置结构版本：用于一次性迁移（见 _migrate）。老配置文件没有这个键 → 视为 0。
    settings_version: int = SETTINGS_VERSION


def _migrate(s: Settings, raw: dict) -> bool:
    """按 settings_version 做一次性迁移，返回是否有改动（需回写）。

    v2（2026-12-14）：`clipboard_watch` 默认值从 true 改成 false（剪贴板里常有密码，
    不该默认偷看），但老 settings.json 里写着 true 会一直被采用——「文件优先」让新的
    隐私默认对老用户完全失效。这里迁移一次，之后用户自己开就不再被重置。
    """
    if raw.get("settings_version", 0) >= SETTINGS_VERSION:
        return False
    s.clipboard_watch = False
    s.settings_version = SETTINGS_VERSION
    return True


def load_settings() -> Settings:
    """读取配置；缺失/损坏时回退默认并重写文件。"""
    p = settings_path()
    changed = False
    try:
        # utf-8-sig：手工编辑/记事本另存可能带 BOM，带 BOM 会让 json 解析失败并把设置重置成默认
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        known = {k: v for k, v in data.items() if k in Settings.__dataclass_fields__}
        s = Settings(**known)
        changed = _migrate(s, data)
        # 兜底：手改 settings.json 把四条关闭方式全设为 false 时，气泡会再也关不掉
        # （只能退出程序）。界面保存时已拦一次，这里防的是直接改文件。
        if not (s.click_close or s.dblclick_copy or s.esc_close or s.outside_close):
            s.click_close = True
            changed = True
    except Exception:
        s = Settings()
        changed = True
    if changed or not p.exists():
        save_settings(s)
    return s


def save_settings(s: Settings) -> None:
    try:
        settings_path().write_text(
            json.dumps(asdict(s), ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


def setup_logging(level: str | None = None) -> logging.Logger:
    """本地轮转日志（1 MB × 3）。只记词条名与耗时，不记选中原文。"""
    logger = logging.getLogger(APP_NAME)
    if logger.handlers:
        return logger
    logger.setLevel(level or "INFO")
    h = RotatingFileHandler(log_path(), maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logger.addHandler(h)
    return logger


def clear_local_data(keep_settings: bool = True) -> list[str]:
    """删除本地数据文件，返回被删的文件名列表。

    - 默认保留 settings.json（用户配置），只删日志与词库；
    - keep_settings=False 时连设置一起删（回到首次运行状态）；
    - 词库是派生数据，删掉后下次启动自动重建。
    """
    removed: list[str] = []
    targets = [log_path(), log_path().with_suffix(".log.1"), log_path().with_suffix(".log.2"),
               db_path()]
    if not keep_settings:
        targets.append(settings_path())
    for path in targets:
        try:
            if path.exists():
                path.unlink()
                removed.append(path.name)
        except OSError:
            continue
    return removed


def is_first_run() -> bool:
    """settings.json 不存在即视为首次运行（用于显示一次隐私提示）。"""
    return not settings_path().exists()
