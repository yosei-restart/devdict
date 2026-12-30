"""标识符归一化。纯函数，无 IO，无副作用。"""

from __future__ import annotations

import re

MAX_QUERY_LEN = 200

_WRAP = "\"'`“”‘’《》<>()[]{}（）【】"
_TRAILING = "，。；：、,;:。！？!?）)】]》>;、=（("
_LEADING = "（(【[《<{，,、;；:：= "
_CALL_ARGS = re.compile(r"\([^()]*\)\s*$")
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")

# 标识符：允许点号分段（os.path.join、pd.read_csv）
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_SIMPLE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")

# 提取候选时要跳过的语法噪声（不是“要查的词”）
KEYWORDS = frozenset(
    """False None True and as assert async await break class continue def del elif else except
    finally for from global if import in is lambda nonlocal not or pass raise return try while with
    yield self cls""".split()
)


def clean(raw: str) -> str:
    """去包裹引号/括号、去尾部标点、压缩空白、截断。"""
    if not raw:
        return ""
    s = raw.strip()
    for _ in range(3):
        if len(s) >= 2 and s[0] in _WRAP and s[-1] in _WRAP:
            s = s[1:-1].strip()
        else:
            break
    s = re.sub(r"\s+", " ", s)
    # 反复剥两端边缘垃圾：'sorted(' / '(sorted' / 'sorted，' / '= sorted'
    for _ in range(4):
        before = s
        s = s.strip().lstrip(_LEADING).rstrip(_TRAILING).strip()
        if s == before:
            break
    return s[:MAX_QUERY_LEN]


def split_identifier(name: str) -> list[str]:
    """驼峰/下划线/点号拆分。

    >>> split_identifier("getUserName")
    ['get', 'User', 'Name']
    >>> split_identifier("os.path.join")
    ['os', 'path', 'join']
    """
    parts: list[str] = []
    for chunk in re.split(r"[._\-\s/:]+", name or ""):
        if not chunk:
            continue
        found = _WORD.findall(chunk)
        parts.extend(found or [chunk])
    return parts


def query_variants(raw: str) -> list[str]:
    """生成检索候选（保序去重，最多 6 条）。

    规则：原文 → 去调用参数 → 末段 → 末两段 → 去空白（中文查询用）。
    """
    s = (raw or "").strip()
    if not s:
        return []
    out: list[str] = [clean(s)]

    # 去调用参数：必须在 clean 之前用原文判断（clean 会吃掉右括号）
    no_args = clean(re.sub(r"\s*\(.*\)\s*$", "", s, flags=re.S))
    out.append(no_args or clean(s))

    segs = [x for x in no_args.split(".") if x]
    if len(segs) > 1:
        # 先试“最后两段”（Series.apply），再试“最后一段”（apply），避免误命中同名函数
        out.append(".".join(segs[-2:]))
        out.append(segs[-1])

    squeezed = re.sub(r"\s+", "", no_args)
    if squeezed and squeezed != no_args:
        out.append(squeezed)

    out.append(clean(s).lower())

    seen: set[str] = set()
    result: list[str] = []
    for v in out:
        v = v.strip()
        if v and v.lower() not in seen:
            seen.add(v.lower())
            result.append(v)
    return result[:6]


def is_simple_identifier(text: str) -> bool:
    """整串就是一个标识符（可带点号），用于判断“要不要走候选提取”。

    >>> is_simple_identifier("os.path.join")
    True
    >>> is_simple_identifier("tuple(sorted(")
    False
    """
    return bool(_SIMPLE_IDENT.match((text or "").strip()))


def extract_identifiers(text: str, limit: int = 8) -> list[str]:
    """从一段选区里按出现顺序提取候选标识符（去重、跳过关键字与单字符）。

    >>> extract_identifiers("tuple(sorted(info.channels)) for info in infos")
    ['tuple', 'sorted', 'info.channels', 'info', 'infos']
    """
    out: list[str] = []
    seen: set[str] = set()
    for m in _IDENT.finditer(text or ""):
        name = m.group(0)
        if len(name) < 2 or name in KEYWORDS:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(name)
        if len(out) >= limit:
            break
    return out

# Python 关键字的中文说明（选中关键字时直接给这个，比命中 ast.If 骨架有用）
KEYWORD_ZH: dict[str, str] = {
    "if": "条件判断：条件为真才执行下面的代码块",
    "elif": "否则如果：接在 if 后面，再判断一个条件",
    "else": "否则：if / for / while / try 都不成立时执行",
    "for": "循环：遍历可迭代对象（列表、range、文件行…）",
    "while": "循环：条件为真就一直执行",
    "break": "跳出当前循环",
    "continue": "跳过本次循环剩余部分，进入下一次",
    "pass": "占位语句，什么都不做（保持语法完整）",
    "def": "定义函数（含 return 的返回类型注解）",
    "return": "从函数返回值（不写则返回 None）",
    "yield": "生成器产出一个值，函数变成生成器",
    "lambda": "匿名函数：lambda x: x + 1",
    "class": "定义类（面向对象）",
    "import": "导入模块，如 import os",
    "from": "从模块导入名字，如 from pathlib import Path",
    "as": "起别名，如 import numpy as np",
    "with": "上下文管理器：进入/退出时自动处理资源（如文件自动关闭）",
    "try": "异常处理：配合 except / finally",
    "except": "捕获指定异常",
    "finally": "无论是否异常都执行（常用于清理）",
    "raise": "主动抛异常",
    "assert": "断言：条件为假就抛 AssertionError（调试用）",
    "and": "逻辑与（短路：左边为假就不再算右边）",
    "or": "逻辑或（短路：左边为真就不再算右边）",
    "not": "逻辑非",
    "in": "成员判断：x in y；也用于 for 循环",
    "is": "身份判断：a is b（比 == 严格，判断是否同一对象）",
    "None": "空值（没有值），判断用 x is None",
    "True": "布尔真",
    "False": "布尔假",
    "global": "声明使用模块级变量",
    "nonlocal": "声明使用外层函数变量",
    "del": "删除名字或对象引用",
    "async": "声明异步函数（async def）",
    "await": "等待异步操作完成（只能在 async 函数内）",
}


def is_python_keyword(text: str) -> bool:
    """是否是 Python 关键字（大小写敏感，'If' 不算、'if' 算）。"""
    return (text or "").strip() in KEYWORD_ZH


# 关键字怎么写（语法骨架，4 空格缩进表示代码块）
KEYWORD_SYNTAX: dict[str, str] = {
    "if": "if 条件:\n    代码块",
    "elif": "if 条件:\n    代码块\nelif 另一个条件:\n    代码块",
    "else": "if 条件:\n    代码块\nelse:\n    代码块",
    "for": "for 变量 in 可迭代对象:\n    代码块",
    "while": "while 条件:\n    代码块",
    "break": "for x in 可迭代对象:\n    if 条件:\n        break",
    "continue": "for x in 可迭代对象:\n    if 条件:\n        continue",
    "pass": "def 函数名():\n    pass",
    "def": "def 函数名(参数):\n    代码块\n    return 值",
    "return": "def 函数名():\n    return 值",
    "yield": "def 生成器():\n    yield 值",
    "lambda": "lambda 参数1, 参数2: 表达式",
    "class": "class 类名(父类):\n    def __init__(self):\n        self.属性 = 值",
    "import": "import 模块\nimport 模块 as 别名",
    "from": "from 模块 import 名字",
    "as": "import 模块 as 别名\nfrom 模块 import 名字 as 别名",
    "with": 'with open("文件.txt", encoding="utf-8") as f:\n    代码块',
    "try": "try:\n    代码块\nexcept 异常类型 as e:\n    处理",
    "except": "try:\n    代码块\nexcept 异常类型 as e:\n    处理",
    "finally": "try:\n    代码块\nfinally:\n    清理",
    "raise": 'raise ValueError("出错说明")',
    "assert": 'assert 条件, "条件不成立时的提示"',
    "and": "if a and b:\n    代码块",
    "or": "if a or b:\n    代码块",
    "not": "if not 条件:\n    代码块",
    "in": "for x in 序列:\n    代码块\n\nif x in 序列:",
    "is": "if a is None:\n    代码块",
    "None": "x is None\nx = None",
    "True": "x = True\nif x:",
    "False": "x = False",
    "global": "变量 = 0\n\ndef 函数():\n    global 变量",
    "nonlocal": "def 外层():\n    变量 = 1\n\n    def 内层():\n        nonlocal 变量",
    "del": "del 名字\ndel 列表[下标]",
    "async": "async def 函数():\n    await 异步操作",
    "await": "async def 函数():\n    结果 = await 异步操作",
}


def keyword_syntax(text: str) -> str:
    """关键字的语法骨架；没有收录返回空串。"""
    return KEYWORD_SYNTAX.get((text or "").strip(), "")


# 关键字的“参数”（语法槽位）：写法同词条参数，作用/怎么填/例/填错
KEYWORD_PARAMS: dict[str, list[dict]] = {
    "for": [
        {"name": "变量", "type": "任意名字", "role": "每一轮把当前元素装进这个变量",
         "how": "自己起名，如 ch / item / i", "example": "for ch in \"abc\":",
         "wrong": "循环里改它只影响本轮，下一轮会被新元素覆盖"},
        {"name": "可迭代对象", "type": "iterable", "role": "能被逐个取出的东西",
         "how": "列表、元组、字符串、dict、range()、文件对象、生成器",
         "example": "for i in range(3):", "wrong": "直接写数字 3 → TypeError: not iterable"},
    ],
    "while": [
        {"name": "条件", "type": "bool", "role": "为真就再进一轮",
         "how": "任何表达式，注意循环体里要能把它改成假", "example": "while n > 0:\n    n -= 1",
         "wrong": "条件恒真且没 break → 死循环"},
    ],
    "if": [
        {"name": "条件", "type": "bool", "role": "为真才执行冒号下面的代码块",
         "how": "比较/成员/in/is/and/or/not 组合", "example": "if score >= 60:"},
    ],
    "elif": [
        {"name": "条件", "type": "bool", "role": "前面的 if 不成立时才轮到它判断",
         "how": "可写多个 elif，顺序自上而下匹配", "example": "elif score >= 80:"},
    ],
    "def": [
        {"name": "函数名", "type": "标识符", "role": "以后调用就用这个名字",
         "how": "小写+下划线，动词开头", "example": "def load_data():", "wrong": "别用关键字/内置名（如 list）"},
        {"name": "参数", "type": "括号里的名字", "role": "调用时传进来的值",
         "how": "普通参数、默认值 name=\"x\"、*args、**kwargs", "example": "def f(a, b=2):"},
    ],
    "class": [
        {"name": "类名", "type": "标识符", "role": "创建类对象",
         "how": "首字母大写的驼峰，如 Student", "example": "class Student:"},
        {"name": "父类", "type": "class", "role": "继承它的属性与方法",
         "how": "括号里写父类名，多个用逗号；不写默认 object", "example": "class Dog(Animal):"},
    ],
    "return": [
        {"name": "值", "type": "任意", "role": "把结果交回给调用方",
         "how": "可返回多个：return a, b（实际是元组）", "example": "return total",
         "wrong": "不写 return 就返回 None"},
    ],
    "yield": [
        {"name": "值", "type": "任意", "role": "产出一个值并暂停，下次调用继续往下走",
         "how": "写在函数内，函数就变成生成器", "example": "yield n",
         "wrong": "生成器函数里别混用 return 值（3.3+ 会报错）"},
    ],
    "with": [
        {"name": "表达式", "type": "上下文管理器", "role": "进入时自动准备、退出时自动清理",
         "how": "open(...)、锁、数据库连接", "example": "with open(\"a.txt\") as f:",
         "wrong": "不用 with 就得自己 close()，忘写会漏资源"},
        {"name": "as 变量", "type": "名字", "role": "接收表达式的返回值", "how": "可省略，直接 with 表达式:",
         "example": "with open(\"a.txt\") as f:"},
    ],
    "try": [
        {"name": "代码块", "type": "语句", "role": "可能出错的代码放这里",
         "how": "范围越小越好，别把无关代码一起塞进去", "example": "try:\n    x = int(s)"},
        {"name": "except 分支", "type": "异常类", "role": "出错时接住并处理",
         "how": "写具体异常，别裸 except", "example": "except ValueError as e:"},
    ],
    "except": [
        {"name": "异常类型", "type": "Exception 子类", "role": "只捕获这一类错误",
         "how": "ValueError / KeyError / OSError…多个用括号", "example": "except (ValueError, TypeError):",
         "wrong": "裸 except: 会吞掉 Ctrl+C 等所有异常"},
        {"name": "as e", "type": "名字", "role": "拿到异常对象（看 e.args / str(e)）", "how": "可省略",
         "example": "except OSError as e:"},
    ],
    "finally": [
        {"name": "代码块", "type": "语句", "role": "无论成功失败都执行", "how": "放清理逻辑：关文件、解锁",
         "example": "finally:\n    f.close()"},
    ],
    "import": [
        {"name": "模块", "type": "str（模块路径）", "role": "把整个模块拿进来",
         "how": "import 包.子模块；多个用逗号", "example": "import os.path",
         "wrong": "import os.path 之后要用 os.path.join，不能直接 join"},
        {"name": "as 别名", "type": "名字", "role": "给模块换个短名字", "how": "可省略",
         "example": "import numpy as np"},
    ],
    "from": [
        {"name": "模块", "type": "str（模块路径）", "role": "从哪个模块里取",
         "how": "from 包 import 名字", "example": "from pathlib import Path"},
        {"name": "名字", "type": "标识符或 *", "role": "具体要取的对象/函数/类",
         "how": "多个用逗号；尽量避免 import *", "example": "from os.path import join, exists"},
    ],
    "as": [
        {"name": "原名", "type": "模块/对象名", "role": "被导入或捕获的东西",
         "how": "import 模块 as 别名 / from m import 名字 as 别名 / except E as e",
         "example": "import pandas as pd"},
        {"name": "别名", "type": "标识符", "role": "之后代码里用这个名字",
         "how": "见社区习惯：np/pd/plt/f", "example": "import matplotlib.pyplot as plt"},
    ],
    "raise": [
        {"name": "异常类型", "type": "Exception 子类", "role": "主动抛出错误",
         "how": "写成 类(说明) 或 类", "example": "raise ValueError(\"年龄不能为负\")"},
    ],
    "assert": [
        {"name": "条件", "type": "bool", "role": "为假就抛 AssertionError",
         "how": "只用于自检/调试，别当正式校验", "example": "assert n > 0"},
        {"name": "提示", "type": "str", "role": "断言失败时显示的说明", "how": "可选，逗号后面写",
         "example": "assert n > 0, \"n 必须为正\""},
    ],
    "lambda": [
        {"name": "参数", "type": "逗号分隔", "role": "和 def 一样，但只能一行",
         "how": "可无参，也可有默认值", "example": "lambda x: x + 1"},
        {"name": "表达式", "type": "任意", "role": "返回值就是它算出来的结果",
         "how": "不能写语句（不能 if/for 语句块，只能用三元表达式）",
         "example": "sorted(xs, key=lambda p: p.age)"},
    ],
    "in": [
        {"name": "元素", "type": "任意", "role": "要判断/遍历的那个值", "how": "for x in 序列 / x in 序列",
         "example": "if key in d:"},
        {"name": "容器", "type": "可迭代对象", "role": "被找的范围", "how": "list/tuple/dict/set/str",
         "example": "\"a\" in {\"a\": 1}"},
    ],
    "is": [
        {"name": "左对象", "type": "任意", "role": "身份比较（是不是同一个对象）",
         "how": "常用于 x is None / y is not None", "example": "if x is None:",
         "wrong": "比较数值/字符串别用 is，用 =="},
        {"name": "右对象", "type": "任意", "role": "被比较的另一方", "how": "单例：None/True/False",
         "example": "if f is not None:"},
    ],
    "and": [
        {"name": "左操作数", "type": "bool", "role": "为假就短路，直接返回它", "how": "任何表达式",
         "example": "if 0 < n and n < 10:"},
        {"name": "右操作数", "type": "bool", "role": "左边为真才计算", "how": "非 bool 时返回原值",
         "example": "name = user and user.name"},
    ],
    "or": [
        {"name": "左操作数", "type": "bool", "role": "为真就短路，直接返回它", "how": "任何表达式",
         "example": "port = cfg.port or 8080"},
        {"name": "右操作数", "type": "bool", "role": "左边为假才计算", "how": "常写默认值",
         "example": "name = input() or \"匿名\""},
    ],
    "not": [
        {"name": "操作数", "type": "bool", "role": "取反", "how": "not 条件 / not in / is not",
         "example": "if not items:"},
    ],
    "global": [
        {"name": "变量名", "type": "标识符", "role": "声明这次赋值改的是模块级变量",
         "how": "写在函数体开头", "example": "global counter"},
    ],
    "nonlocal": [
        {"name": "变量名", "type": "标识符", "role": "声明改的是外层函数的变量",
         "how": "用在嵌套函数里", "example": "nonlocal total"},
    ],
    "del": [
        {"name": "名字/下标", "type": "标识符或下标", "role": "删掉这个名字的引用或容器元素",
         "how": "del x / del lst[0] / del d[\"k\"]", "example": "del items[0]",
         "wrong": "只删引用，不等于释放内存"},
    ],
    "async": [
        {"name": "函数名/代码块", "type": "语句", "role": "声明协程或异步块",
         "how": "async def f(): / async with / async for", "example": "async def fetch():"},
    ],
    "await": [
        {"name": "可等待对象", "type": "awaitable", "role": "在这里等它完成，期间让出控制权",
         "how": "只能写在 async def 里", "example": "data = await fetch()",
         "wrong": "普通函数里写 await → SyntaxError"},
    ],
}


def keyword_params(text: str) -> list[dict]:
    """关键字的语法槽位（参数级说明）；没有收录返回空列表。"""
    return KEYWORD_PARAMS.get((text or "").strip(), [])




def keyword_help(text: str) -> str:
    """关键字的中文说明；不是关键字返回空串。"""
    return KEYWORD_ZH.get((text or "").strip(), "")

# 双下划线协议方法的中文说明（选中 __init__ 这类时直接给解释，
# 而不是匹到别的库里同名的 init / call）
DUNDER_ZH: dict[str, str] = {
    "__init__": "构造方法：创建实例时自动调用，用来初始化属性",
    "__new__": "真正创建实例的方法，比 __init__ 更早执行（单例/不可变类型常用）",
    "__call__": "让实例可以像函数一样调用：obj(...)",
    "__enter__": "with 语句进入时调用，返回值绑定到 as 后的变量",
    "__exit__": "with 语句退出时调用（含异常路径），负责清理",
    "__iter__": "返回迭代器，让对象可用于 for 循环",
    "__next__": "取下一个元素，取完抛 StopIteration",
    "__len__": "返回长度，支持 len(obj)",
    "__getitem__": "支持下标访问 obj[key]",
    "__setitem__": "支持下标赋值 obj[key] = v",
    "__delitem__": "支持 del obj[key]",
    "__contains__": "支持 in 运算",
    "__getattr__": "属性不存在时才调用（兜底取属性）",
    "__getattribute__": "所有属性访问都会先经过它（慎用，影响性能）",
    "__setattr__": "属性赋值时调用",
    "__delattr__": "删除属性时调用",
    "__repr__": "给开发者看的表示（调试/日志）",
    "__str__": "给用户看的字符串（print 时用）",
    "__format__": "f-string 里的格式说明符由它处理",
    "__eq__": "== 比较；定义后通常要同时定义 __hash__",
    "__ne__": "!= 比较",
    "__lt__": "< 比较，排序依赖它",
    "__le__": "<= 比较",
    "__gt__": "> 比较",
    "__ge__": ">= 比较",
    "__hash__": "哈希值，放进 dict/set 需要它",
    "__bool__": "真值判断（if obj:）",
    "__add__": "+ 运算",
    "__sub__": "- 运算",
    "__mul__": "* 运算",
    "__truediv__": "/ 运算",
    "__floordiv__": "// 运算",
    "__mod__": "% 运算",
    "__pow__": "** 运算",
    "__neg__": "-obj 取负",
    "__abs__": "abs(obj)",
    "__dict__": "实例/类的属性字典",
    "__class__": "所属的类",
    "__slots__": "限定实例可有的属性（省内存）",
    "__name__": "模块/函数/类的名字",
    "__doc__": "文档字符串",
    "__file__": "模块对应的文件路径",
    "__all__": "from module import * 时导出的名字",
    "__import__": "内置函数：动态导入模块（一般用 importlib 更清晰）",
    "__main__": "脚本直接运行时 __name__ 的值",
    "__annotations__": "类型注解字典",
    "__module__": "定义该对象的模块名",
    "__qualname__": "限定名（含类路径）",
    "__getstate__": "pickle 序列化时取状态",
    "__setstate__": "pickle 反序列化时恢复状态",
    "__reduce__": "pickle 的自定义归约方式",
    "__copy__": "copy.copy 的钩子",
    "__deepcopy__": "copy.deepcopy 的钩子",
}


def is_dunder(text: str) -> bool:
    """是否是 __xxx__ 形式的协议方法名。"""
    return bool(re.fullmatch(r"__\w+__", (text or "").strip()))


def dunder_help(text: str) -> str:
    """协议方法的中文说明；不认识返回空串。"""
    return DUNDER_ZH.get((text or "").strip(), "")


_CJK = re.compile(r"[\u4e00-\u9fff]")
_LATIN = re.compile(r"[A-Za-z_]")


def is_chinese_only(text: str) -> bool:
    """全中文判定：含汉字，且不含任何拉丁字母或下划线（标点、数字、空白不影响）。

    `这是一段说明文字` → True（不是代码，直接丢弃）
    `使用 sorted 排序` → False（含 sorted，照常查）
    `https://example.com/path` → False（没有汉字）
    """
    t = text or ""
    return bool(_CJK.search(t)) and _LATIN.search(t) is None


_CALL = re.compile(r"[A-Za-z_]\w*(?:\.\w+)*\s*\(")


def is_multi_symbol(text: str, max_idents: int = 3) -> bool:
    """选区里符号太多——拖选了几行代码或一段散文，不该猜用户想查哪一个。

    判据（任一成立即算）：
    - 提取出的标识符 > max_idents（英文散文动辄 5 个以上）
    - 处于调用位置的名字 >= 2 个（`for i in range(3): print(i)` 就是两个函数）

    单行调用不算：`result = pd.read_csv("a.csv")` 标识符 3 个、调用 1 个 → 照常查。
    程序一次只展示一个函数，多个函数时展示哪个都是猜。
    """
    t = text or ""
    if len(extract_identifiers(t)) > max_idents:
        return True
    return len(_CALL.findall(t)) >= 2

