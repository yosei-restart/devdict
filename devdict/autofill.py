"""未收录词条的 AI 补全：固定提示词 → 用户自己的 OpenAI 兼容接口 → 结构化词条。

三条铁律：
1. 只发标识符名，不发用户选中的代码上下文（不给第三方送源码）。
2. 绝不执行模型返回的代码，`example_result` 恒为空——没跑就没有真值，不填。
3. 关键字段缺失就放弃写入，不猜测、不用编造内容补位。

调用方负责把 `request_entry()` 放到后台线程里跑（它会阻塞直到超时）。
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from pathlib import Path

from . import config

log = logging.getLogger(config.APP_NAME)

# 只补这些字段。ipa / read_as 不补：本地读音表已覆盖，问模型只会引入错误读音。
FIELDS = ("zh", "module", "kind", "signature", "usage", "example", "params", "returns", "raises")
KINDS = ("function", "class", "method", "property", "module")

PROMPT = """你是 Python 词库编辑。请为标识符 `{name}` 输出一个 JSON 对象。
只输出 JSON 本身，不要解释文字，不要 markdown 代码块。

键与要求：
- zh：中文释义，不超过 20 字
- module：所属模块或库名，不确定就给空字符串
- kind：function / class / method / property / module 之一
- signature：函数签名，例如 sorted(iterable, key=None, reverse=False)
- usage：一句话说明什么时候用它
- params：数组，每项含 name / type / required / role / spec 五个字符串键
- returns：对象，含 type / desc 两个字符串键
- raises：数组，每项含 type / when 两个字符串键
- example：一行可直接运行的示例代码

任何一项没有把握就给空字符串或空数组，绝对不要编造。
"""

NAME_RE = re.compile(r"^[A-Za-z_][\w.]{0,59}$")

# 常用提供商预设：设置页"常用提供商"下拉用，选中即自动填地址与候选模型。
# 只列真实存在的地址与模型名；模型名写错的代价是 404，所以每个都附"可编辑"提示。
PROVIDERS = (
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base": "https://api.deepseek.com/v1",
        "models": ("deepseek-chat", "deepseek-reasoner"),
    },
    {
        "id": "moonshot",
        "name": "Moonshot Kimi",
        "base": "https://api.moonshot.cn/v1",
        "models": ("moonshot-v1-8k", "moonshot-v1-32k"),
    },
    {
        "id": "zhipu",
        "name": "智谱 GLM",
        "base": "https://open.bigmodel.cn/api/paas/v4",
        "models": ("glm-4-flash", "glm-4-plus"),
    },
    {
        "id": "dashscope",
        "name": "通义千问（百炼）",
        "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ("qwen-plus", "qwen-turbo"),
    },
    {
        "id": "siliconflow",
        "name": "硅基流动",
        "base": "https://api.siliconflow.cn/v1",
        "models": ("Qwen/Qwen2.5-7B-Instruct",),
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "base": "https://api.openai.com/v1",
        "models": ("gpt-4o-mini",),
    },
    {
        "id": "ollama",
        "name": "Ollama（本机）",
        "base": "http://127.0.0.1:11434/v1",
        "models": ("qwen2.5", "llama3.1"),
    },
)

# 协议下拉的取值；supported=False 的在界面上置灰，保存时也会被拦。
PROTOCOLS = (
    ("openai-chat", "OpenAI Chat Completions", True),
    ("openai-responses", "OpenAI Responses（暂未支持）", False),
    ("anthropic", "Anthropic Messages（暂未支持）", False),
    ("gemini", "Google Gemini（暂未支持）", False),
)


def provider_by_id(pid: str) -> dict | None:
    for p in PROVIDERS:
        if p["id"] == (pid or "").strip():
            return p
    return None


def protocol_supported(pid: str) -> bool:
    for key, _label, ok in PROTOCOLS:
        if key == (pid or "").strip():
            return ok
    return False


class AutofillError(Exception):
    """补全失败。消息本身就是给用户看的中文原因 + 下一步。"""


def is_valid_name(name: str) -> bool:
    """只补单个标识符。整段代码、含空格/括号/中文的选区一律拒绝。"""
    return bool(NAME_RE.match((name or "").strip()))


def build_prompt(name: str) -> str:
    return PROMPT.format(name=name.strip())


def extract_json(text: str) -> dict:
    """从模型回复里挖出 JSON：容忍 ```json 围栏与前后废话。"""
    body = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.+?)\s*```", body, re.S)
    if m:
        body = m.group(1).strip()
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        raise AutofillError("模型没按 JSON 返回 → 换更听话的模型（如 deepseek-chat）再试")
    try:
        data = json.loads(body[start:end + 1])
    except json.JSONDecodeError as exc:
        raise AutofillError(f"模型返回的 JSON 不完整 → 重试一次或换模型（{exc.msg}）") from exc
    if not isinstance(data, dict):
        raise AutofillError("模型返回的不是 JSON 对象 → 换模型再试")
    return data


def _str_list(raw, keys: tuple[str, ...]) -> list[dict]:
    out = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        row = {k: str(item.get(k) or "").strip() for k in keys}
        if any(row.values()):
            out.append(row)
    return out


def normalize(raw: dict, name: str) -> dict:
    """把模型返回清洗成一条词库记录；缺关键字段就放弃。"""
    zh = str(raw.get("zh") or "").strip()
    if not zh:
        raise AutofillError("模型没给中文释义（zh）→ 已放弃写入，不猜测")
    kind = str(raw.get("kind") or "").strip()
    returns = raw.get("returns")
    return {
        "name": name.strip(),
        "module": str(raw.get("module") or "").strip()[:60],
        "kind": kind if kind in KINDS else "function",
        "zh": zh[:60],
        "ipa": "",
        "read_as": "",
        "signature": str(raw.get("signature") or "").strip()[:200],
        "usage": str(raw.get("usage") or "").strip()[:300],
        "example": str(raw.get("example") or "").strip()[:500],
        "example_out": "",
        # 不执行模型给的代码 → 没有真实运行结果，这一项永远留空
        "example_result": "",
        "params": _str_list(raw.get("params"), ("name", "type", "required", "role", "spec")),
        "returns": {
            "type": str((returns or {}).get("type") or "").strip(),
            "desc": str((returns or {}).get("desc") or "").strip(),
        } if isinstance(returns, dict) else {},
        "raises": _str_list(raw.get("raises"), ("type", "when")),
        "aliases": [],
        "source": "ai-autofill",
        "confidence": 0.4,
    }


def request_entry(name: str, settings: config.Settings | None = None) -> dict:
    """同步调用用户配置的接口，返回清洗后的词条。失败抛 AutofillError。"""
    s = settings or config.load_settings()
    base, key, model = (s.api_base or "").strip(), (s.api_key or "").strip(), (s.api_model or "").strip()
    if not (base and key and model):
        raise AutofillError("还没配 AI 补全 → 到设置页填 API 地址、Key、模型名")
    if not is_valid_name(name):
        raise AutofillError("选区不是单个标识符 → 请只选中函数名或类名再试")

    url = base.rstrip("/") + "/chat/completions"
    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": build_prompt(name)}],
            "temperature": 0.2,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    timeout = max(5, int(s.api_timeout_s or 30))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise AutofillError("Key 无效或没有权限（401/403）→ 检查设置页的 API Key") from exc
        if exc.code == 429:
            raise AutofillError("额度用尽或被限流（429）→ 充值或稍后再试") from exc
        if exc.code == 404:
            raise AutofillError(f"接口地址 404 → api_base 通常要带 /v1（当前 {base}）") from exc
        raise AutofillError(f"接口返回 {exc.code} → 检查 api_base 与 api_model 是否匹配") from exc
    except urllib.error.URLError as exc:
        raise AutofillError(f"连不上接口 → 检查网络与 api_base（{exc.reason}）") from exc
    except (TimeoutError, OSError) as exc:
        raise AutofillError(f"{timeout} 秒内没响应 → 检查网络，或在设置里调大超时") from exc

    try:
        text = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AutofillError("接口返回结构异常 → 确认 api_base 是 OpenAI 兼容接口") from exc
    return normalize(extract_json(text), name)


def test_connection(settings: config.Settings | None = None, limit: int = 8) -> list[str]:
    """探一次 GET {base}/models，确认地址与 Key 能用；返回可用模型名（最多 limit 个）。

    只列模型、不发补全请求，不产生 token 费用。失败抛 AutofillError，消息即原因 + 下一步。
    """
    s = settings or config.load_settings()
    base, key = (s.api_base or "").strip(), (s.api_key or "").strip()
    if not base:
        raise AutofillError("还没填 API 地址 → 先选一个提供商，或手填地址（通常带 /v1）")
    url = base.rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    timeout = max(5, int(s.api_timeout_s or 30))
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise AutofillError("Key 无效或没有权限（401/403）→ 检查 API Key") from exc
        if exc.code == 404:
            raise AutofillError(
                f"地址 404 → 接口地址要带 /v1 且不要带 /chat/completions（当前 {base}）"
            ) from exc
        raise AutofillError(f"接口返回 {exc.code} → 该地址可能不是 OpenAI 兼容接口") from exc
    except urllib.error.URLError as exc:
        raise AutofillError(f"连不上 → 检查网络/代理与地址（{exc.reason}）") from exc
    except (TimeoutError, OSError) as exc:
        raise AutofillError(f"{timeout} 秒内没响应 → 检查网络，或把超时调大") from exc

    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise AutofillError("返回结构异常 → 确认是 OpenAI 兼容接口（应返回 {data:[{id:...}]}）")
    names = [str(r.get("id")) for r in rows if isinstance(r, dict) and r.get("id")]
    return names[: max(1, limit)]


def save_entry(entry: dict, path: Path | None = None) -> Path:
    """追加一条到用户词库；同名同模块的旧行被替换，其余行原样保留。"""
    p = Path(path) if path else config.user_entries_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    keep: list[str] = []
    if p.exists():
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                keep.append(line)  # 手改坏的行原样留着，不吞用户数据
                continue
            same = (
                isinstance(d, dict)
                and str(d.get("name", "")).strip().lower() == entry["name"].lower()
                and str(d.get("module", "")) == entry["module"]
            )
            if not same:
                keep.append(line)
    keep.append(json.dumps(entry, ensure_ascii=False))
    p.write_text("\n".join(keep) + "\n", encoding="utf-8")
    log.info("AI 补全写入 %s（module=%s）", entry["name"], entry["module"] or "-")
    return p
