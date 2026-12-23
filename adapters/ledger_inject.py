# -*- coding: utf-8 -*-
"""☆外部：把「BugTavern 迭代台账」说明自动注入项目仓库的 AGENTS.md。

口径（2026-12-06 用户 #15）：
  · 项目设置里可链接某个仓库的 AGENTS.md；链接时注入一段带标记的说明，创建项目时可以顺手注入一次；
  · 移除项目（或解除链接）时把注入的那段删掉，**不动文件里的其它内容**；
  · 有些项目不需要 AI 迭代，可以不链接（agents_md 为空即可）；
  · 注入是用标记块做的，重复注入 = 原位替换，不会叠出多份；手工改块内内容会在下次注入时被覆盖。
  · 台账 #75（2026-12-19）：块里还要带上当前仓库的卡片类型（含描述）、标签（含描述）、
    优先级顺序；类型 / 标签变动时由 MultiStore 自动原位重写这个块。
  · 台账 #83（2026-12-20 用户：模板冗余，优先级一条讲了 3 遍）：默认模板每条规则只写一次 ——
    优先级顺序、类型规则、标签规则各留在清单自己的那一行，汇报对象并入「指派给用户」、
    例证并入交活 comment；规则内容一条不少。顺带把 `inbox` 命令补上 `--as`：
    它靠署名判断「不是自己写的」，不带会按 `user` 算，列出来的是等用户回的卡（方向反了）。
  · 台账 #86 续（2026-12-23 用户）：内置默认模板、清单标题与规则说明支持 zh-CN / zh-TW / en
    （文案在 `ledger_text.py`）；切语言时只把可确认是软件自动生成的默认注入块同步到新语言，
    只替换成对标记之间的内容，保留块外字节 / 换行 / 编码；手改 / 异常 / 只读 / 冲突时保留原文并报原因。
  · 台账 #86 续增补（2026-12-23 用户）：默认模板与提示词补「遇阻交回、继续下一张」；
    切语言同步把上一版内置默认模板的渲染也算作可确认自动生成（旧版块安全升级，手改旧块仍保留）。
  · 2026-12-23 复核：命令参数位置对含空格的项目名 / 汇报对象 / 源码与便携路径加引号，
    便携 exe 区分 PowerShell（& 调用运算符）与 cmd / Git Bash；展示文本原样，旧版块仍可切语言升级。
"""
from __future__ import annotations

import os
import re
import stat
import time

from adapters import runtime
from adapters import ledger_text
from core.locales import LOCALES, normalize_locale
from core.projects.catalog import PRIORITY_ORDER_TEXT

BEGIN = "<!-- BUGTAVERN:LEDGER:BEGIN (auto-generated, do not edit) -->"
END = "<!-- BUGTAVERN:LEDGER:END -->"
_BLOCK_RE = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", re.S)

# BT 主程序自己的位置（adapters/ 的上一层）；注入内容里的路径都从它推导，
# 换电脑 / 换目录后重新注入一次就是新机器的正确路径（2026-12-06 #20）。
# 台账 #86：便携 exe 没有系统 Python —— 命令改用 exe 自身路径（含空格加引号），{api} 指向随包文档。
# 2026-12-23 复核：路径 / 项目名 / 成员名 / 汇报对象含空格时，命令参数位置必须加引号；
# 便携 exe 在 PowerShell 里要以 `&` 调用运算符开头（cmd / Git Bash 不加 `&`）。
ROOT = runtime.resource_root()
FROZEN = runtime.is_frozen()
_UNSAFE_ARG_RE = re.compile(r"""[\s"'&|<>()^%!;$`*?\[\]{}#~\\]""")


def quote_arg(value) -> str:
    """把值放到 cmd / PowerShell / Git Bash 的命令参数位置；含空格或 shell 特殊字符时加双引号。
    普通值保持原样（源码模式无空格路径 / 普通项目名输出不变，旧注入块仍能逐字匹配）。"""
    s = str(value if value is not None else "")
    if s and not _UNSAFE_ARG_RE.search(s):
        return s
    return '"' + s.replace('"', '\\"') + '"'


if FROZEN:
    # 便携 exe：用 Windows 反斜杠路径并始终加引号（Git Bash 里未加引号的反斜杠会被当转义）
    MAIN = runtime.exe_path()
    _MAIN_Q = '"%s"' % MAIN
    CMD = _MAIN_Q
    CMD_PS = "& " + _MAIN_Q
    API_DOC = runtime.agent_api_path()
else:
    MAIN = ROOT.replace("\\", "/") + "/main.py"
    _MAIN_Q = quote_arg(MAIN)
    CMD = "python " + _MAIN_Q
    CMD_PS = CMD
    API_DOC = ROOT.replace("\\", "/") + "/AGENT_API.md"
# 旧版内置块（切语言同步识别用）：恢复旧版未加引号的源码命令 / 原样 {main}。
_LEGACY_CMD = ('"%s"' % MAIN) if FROZEN else ("python " + MAIN)

# 注入模板：占位符 {code} {db} {main} {api} {owner} {catalog}（{types} {tags} {priorities} 也可单独用）；
# 设置页可改（settings.json 的 ledger_template），留空 = 用这份默认（2026-12-06 #20）。
# {owner} = 设置里保存的用户名（agent 的汇报对象）。
# 台账 #75：自定义模板里没写 {catalog}/{types}/{tags}/{priorities} 时，清单会自动附在块尾。
DEFAULT_TEMPLATE = ledger_text.DEFAULT_TEMPLATES["zh-CN"]

_CATALOG_KEYS = ("{catalog}", "{types}", "{tags}", "{priorities}")


def default_template(locale="zh-CN") -> str:
    """内置默认模板（按语言）；未知 / 空 = 简体。"""
    return ledger_text.template(locale)


def resolve(path: str) -> str:
    """传目录 → 目录/AGENTS.md；传文件 → 原样。相对路径按当前工作目录展开。"""
    path = os.path.abspath(os.path.expanduser(str(path or "").strip()))
    if os.path.isdir(path):
        return os.path.join(path, "AGENTS.md")
    return path


def _types_text(types, code: str = "", locale: str = "zh-CN", legacy: bool = False) -> str:
    txt = ledger_text.for_locale(locale)
    head = txt["types_head"]
    cmd = _LEGACY_CMD if legacy else CMD
    code_arg = str(code) if legacy else quote_arg(code)
    if types is None:
        return "%s`%s type ls -p %s`" % (head, cmd, code_arg)
    lines = [head]
    if not types:
        lines.append(txt["types_empty"])
    for t in types:
        desc = str(t.get("description") or "").strip() or txt["type_no_desc"]
        lines.append("  - `%s` — %s" % (t.get("name", ""), desc))
    return "\n".join(lines)


def _tags_text(tags, code: str = "", locale: str = "zh-CN", legacy: bool = False) -> str:
    txt = ledger_text.for_locale(locale)
    head = txt["tags_head"]
    cmd = _LEGACY_CMD if legacy else CMD
    code_arg = str(code) if legacy else quote_arg(code)
    if tags is None:
        return "%s`%s tag ls -p %s`" % (head, cmd, code_arg)
    lines = [head]
    if not tags:
        lines.append(txt["tags_empty"])
    for t in tags:
        desc = str(t.get("description") or "").strip() or txt["tag_no_desc"]
        lines.append("  - `%s` — %s" % (t.get("name", ""), desc))
    return "\n".join(lines)


def _priorities_text(locale: str = "zh-CN") -> str:
    txt = ledger_text.for_locale(locale)
    # 顺序口径取 core 的同一份（/api/meta 的 priority_order 也是它），这里不再手抄一遍；
    # 只有语言文案走 ledger_text，P0 > P1 > P2 > P3 这部分三种语言一致。
    order = PRIORITY_ORDER_TEXT if normalize_locale(locale) == "zh-CN" else txt["priority_order"]
    return txt["priority_line"] % order


def render_catalog(types=None, tags=None, code: str = "", locale: str = "zh-CN") -> str:
    return "\n".join([_types_text(types, code, locale), _tags_text(tags, code, locale),
                      _priorities_text(locale)])


def _shell_note(loc: str) -> str:
    """便携形态下在注入块里补一句 shell 前缀提示（源码 `python ...` 三种 shell 通用，不补）。"""
    if not FROZEN:
        return ""
    return "\n  " + (ledger_text.for_locale(loc)["shell_note"] % (CMD_PS, CMD))


def _render_block(code: str, db_path: str = "", template: str = "", owner: str = "",
                  types=None, tags=None, locale: str = "zh-CN", legacy: bool = False) -> str:
    loc = normalize_locale(locale)
    txt = ledger_text.for_locale(loc)
    tpl = (template or "").strip("\n")
    if not tpl:
        tpl = ledger_text.template(loc)
    db = ("`%s`" % db_path) if db_path else txt["db_fallback"]
    types_txt = _types_text(types, code, loc, legacy=legacy)
    tags_txt = _tags_text(tags, code, loc, legacy=legacy)
    prio_txt = _priorities_text(loc)
    catalog = "\n".join([types_txt, tags_txt, prio_txt])
    code_raw = str(code)
    owner_raw = str(owner or "").strip() or txt["owner_fallback"]
    if legacy:
        # 旧版自动生成块：未加引号的命令 / 原样值，只用于切语言同步时逐字确认。
        cmd, cmd_ps, main, api_doc = _LEGACY_CMD, _LEGACY_CMD, MAIN, API_DOC
        code_arg, owner_arg, shell_note = code_raw, owner_raw, ""
    else:
        cmd, cmd_ps, main, api_doc = CMD, CMD_PS, _MAIN_Q, API_DOC
        code_arg, owner_arg, shell_note = quote_arg(code_raw), quote_arg(owner_raw), _shell_note(loc)
    body = (tpl.replace("{cmd_ps}", cmd_ps)
               .replace("{cmd}", cmd)
               .replace("{code_q}", code_arg)
               .replace("{code}", code_raw)
               .replace("{db}", db)
               .replace("{main}", main)
               .replace("{api}", api_doc)
               .replace("{owner_q}", owner_arg)
               .replace("{owner}", owner_raw)
               .replace("{shell_note}", shell_note)
               .replace("{catalog}", catalog)
               .replace("{types}", types_txt)
               .replace("{tags}", tags_txt)
               .replace("{priorities}", prio_txt))
    if FROZEN:
        # 旧自定义模板里写死的 `python {main}` → 便携版没有系统 Python，改成直接调 exe
        body = body.replace("python " + cmd, cmd)
    if not any(k in tpl for k in _CATALOG_KEYS):
        body = body.rstrip("\n") + "\n\n" + catalog
    body = body.replace(BEGIN, "").replace(END, "").strip("\n")
    return "\n".join([BEGIN, body, END, ""])


def render_block(code: str, db_path: str = "", template: str = "", owner: str = "",
                 types=None, tags=None, locale: str = "zh-CN") -> str:
    """按模板渲染注入块；template 空 = 内置默认（按 locale 取三语默认）。

    模板由调用方传（web_api / CLI 会把设置页保存的 ledger_template 带进来），
    这一层不读配置 —— 保持纯函数好测（2026-12-06 #20）。
    owner：汇报对象（设置里的用户名，2026-12-08 #40）；空 = 用「用户的名字」（按语言）占位。
    types / tags：当前项目的清单（含 description）；None = 没传清单，只给查询命令。
    2026-12-23：内置模板只在命令参数位置用 {code_q} / {owner_q}（含空格时加引号），
    展示文本仍用 {code} / {owner} 原样；自定义模板里的旧占位符保持原样。
    """
    return _render_block(code, db_path, template, owner=owner, types=types, tags=tags,
                         locale=locale, legacy=False)


def render_legacy_block(code: str, db_path: str = "", template: str = "", owner: str = "",
                        types=None, tags=None, locale: str = "zh-CN") -> str:
    """旧版内置块渲染（未加引号 / 旧命令前缀），仅供切语言同步识别与回归测试。"""
    return _render_block(code, db_path, template, owner=owner, types=types, tags=tags,
                         locale=locale, legacy=True)


def inject(path: str, code: str, db_path: str = "", template: str = "", owner: str = "",
           types=None, tags=None, locale: str = "zh-CN") -> str:
    """把标记块写进 AGENTS.md（已有就原位替换，没有就追加），返回实际文件路径。"""
    fp = resolve(path)
    if not fp:
        raise ValueError("缺 AGENTS.md 路径")
    if not fp.lower().endswith(".md"):
        raise ValueError("AGENTS.md 路径要以 .md 结尾：%s" % fp)
    os.makedirs(os.path.dirname(fp), exist_ok=True)
    text = ""
    if os.path.isfile(fp):
        with open(fp, encoding="utf-8") as f:
            text = f.read()
    block = render_block(code, db_path, template, owner=owner, types=types, tags=tags, locale=locale)
    if BEGIN in text and END in text:
        # 2026-12-06 #18：替换串必须用函数传 —— 块里有 Windows 路径（D:\Demo...），
        # 直接当 repl 会被当成正则转义（\P → re.error: bad escape）
        text = _BLOCK_RE.sub(lambda _m: block, text, count=1)
    else:
        text = text.rstrip("\n")
        text = (text + "\n\n" if text else "") + block
    _atomic_write(fp, text)
    return fp


def remove(path: str) -> bool:
    """删掉注入的标记块，其它内容原样保留；没有块 / 文件不存在返回 False。"""
    fp = resolve(path)
    if not fp or not os.path.isfile(fp):
        return False
    with open(fp, encoding="utf-8") as f:
        text = f.read()
    if BEGIN not in text or END not in text:
        return False
    new = _BLOCK_RE.sub("", text, count=1)
    new = re.sub(r"\n{3,}", "\n\n", new).strip("\n") + "\n"
    _atomic_write(fp, new)
    return True


def has_block(path: str) -> bool:
    fp = resolve(path)
    if not fp or not os.path.isfile(fp):
        return False
    try:
        with open(fp, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeError):
        return False
    return BEGIN in text and END in text


# ---------- 切语言同步（#86 续）：只动成对标记之间可确认的自动生成内容 ----------

def _expected_inner(code: str, db_path: str, owner: str, types, tags, locale: str,
                    template: str = "", legacy: bool = False) -> str:
    block = _render_block(code, db_path, template=template, owner=owner, types=types,
                          tags=tags, locale=locale, legacy=legacy)
    a = block.index(BEGIN) + len(BEGIN)
    b = block.index(END)
    return block[a:b]


def _norm_nl(s: str) -> str:
    return s.replace("\r\n", "\n").replace("\r", "\n")


def _detect_codec(data: bytes):
    """识别文本编码（返回 codec 名；只看 BOM / 严格解码，不改字节）。认得：UTF-8（含 BOM）、
    UTF-16 LE/BE（带 BOM）、GB18030；都认不出返回 None（按异常处理、保留原文）。"""
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8"
    if data.startswith(b"\xff\xfe"):
        return "utf-16-le"
    if data.startswith(b"\xfe\xff"):
        return "utf-16-be"
    for codec in ("utf-8", "gb18030"):
        try:
            data.decode(codec)
            return codec
        except UnicodeDecodeError:
            continue
    return None


def sync_block_locale(path: str, code: str, db_path: str = "", owner: str = "",
                      types=None, tags=None, target_locale: str = "zh-CN") -> dict:
    """把已链接项目里「由软件管理的默认注入块」同步到 target_locale。

    只替换 BEGIN 与 END 两个标记之间的内容（标记本身与块外每个字节都不动，保留 BOM / 编码 /
    换行风格）。先确认现有块内容 == 软件在任一语言下按当前项目数据 / 默认模板渲染的结果
    （含上一版内置默认模板的渲染，旧版自动块也能安全升级）才替换；否则保留原文并返回原因码。

    返回：{ok: bool, changed: bool, reason: str}
      reason: ok / no_block / missing / unreadable / encoding / malformed / conflict /
              manual_edit / read_only / write_failed
    """
    fp = resolve(path) if path else ""
    if not fp or not os.path.isfile(fp):
        return {"ok": False, "changed": False, "reason": "missing"}
    try:
        st0 = os.stat(fp)
        with open(fp, "rb") as f:
            data = f.read()
    except OSError:
        return {"ok": False, "changed": False, "reason": "unreadable"}
    codec = _detect_codec(data)
    if not codec:
        return {"ok": False, "changed": False, "reason": "encoding"}
    try:
        begin_b = BEGIN.encode(codec)
        end_b = END.encode(codec)
    except UnicodeEncodeError:
        return {"ok": False, "changed": False, "reason": "encoding"}
    nb, ne = data.count(begin_b), data.count(end_b)
    if nb == 0 and ne == 0:
        return {"ok": True, "changed": False, "reason": "no_block"}
    if nb > 1 or ne > 1 or nb != ne:
        reason = "conflict" if (nb > 1 or ne > 1) else "malformed"
        return {"ok": False, "changed": False, "reason": reason}
    bi = data.find(begin_b)
    ei = data.find(end_b)
    if ei < bi + len(begin_b):
        return {"ok": False, "changed": False, "reason": "conflict"}
    inner_start = bi + len(begin_b)
    inner_end = ei
    try:
        inner_text = data[inner_start:inner_end].decode(codec)
    except UnicodeDecodeError:
        return {"ok": False, "changed": False, "reason": "encoding"}
    inner_norm = _norm_nl(inner_text)

    # 可确认自动生成：与任一语言的当前默认模板渲染一致，或与上一版默认模板渲染一致
    # （旧版升级保护：上一版自动写入的块在切语言时也要能升级，不能误报成手改）。
    expected_norms = set()
    for loc in LOCALES:
        expected_norms.add(_norm_nl(_expected_inner(code, db_path, owner, types, tags, loc)))
        for old_tpl in ledger_text.legacy_templates(loc):
            expected_norms.add(_norm_nl(
                _expected_inner(code, db_path, owner, types, tags, loc,
                                template=old_tpl, legacy=True)))
    if inner_norm not in expected_norms:
        return {"ok": False, "changed": False, "reason": "manual_edit"}

    loc = normalize_locale(target_locale)
    target_inner = _expected_inner(code, db_path, owner, types, tags, loc)
    if _norm_nl(target_inner) == inner_norm:
        return {"ok": True, "changed": False, "reason": "ok"}

    eol = "\r\n" if "\r\n".encode(codec) in data else "\n"
    new_inner_text = target_inner.replace("\r\n", "\n").replace("\n", eol)
    try:
        new_inner_b = new_inner_text.encode(codec)
    except UnicodeEncodeError:
        return {"ok": False, "changed": False, "reason": "encoding"}

    if not (st0.st_mode & stat.S_IWRITE):
        return {"ok": False, "changed": False, "reason": "read_only"}
    new_data = data[:inner_start] + new_inner_b + data[inner_end:]
    tmp = "%s.bt-sync-%d-%d.tmp" % (fp, os.getpid(), time.time_ns())
    try:
        with open(tmp, "wb") as f:
            f.write(new_data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        st1 = os.stat(fp)
        if (st1.st_mtime_ns, st1.st_size) != (st0.st_mtime_ns, st0.st_size):
            return {"ok": False, "changed": False, "reason": "conflict"}
        try:
            os.replace(tmp, fp)
        except PermissionError:
            return {"ok": False, "changed": False, "reason": "read_only"}
        except OSError:
            return {"ok": False, "changed": False, "reason": "write_failed"}
        return {"ok": True, "changed": True, "reason": "ok"}
    except OSError:
        return {"ok": False, "changed": False, "reason": "write_failed"}
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _atomic_write(fp: str, text: str) -> None:
    tmp = fp + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, fp)