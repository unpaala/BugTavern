# -*- coding: utf-8 -*-
"""卡片类型 / 标签目录的口径（纯规则，不碰 IO）。

台账 #75（2026-12-19 用户）：
  · 类型 / 标签创建时都要写一句简短描述（≤120 字，单行）；
  · 卡片类型只能由用户维护，AI Agent 不能新建 / 修改 / 删除 / 排序 / 应用模板；
  · 标签可由 Agent 创建（必须带描述），但只在新卡时选 / 建，不改已有卡片的标签；
  · 默认卡片类型模板内置且不可修改，用户自定义模板最多 64 个；
    应用模板 = 只追加缺少的类型，同名（完全一致）跳过。
"""
from __future__ import annotations

import re

MAX_DESCRIPTION = 120
MAX_TEMPLATE_NAME = 40
MAX_CUSTOM_TEMPLATES = 64

TYPE_NAME_RE = re.compile(r"^[^,，]{1,20}$")
TAG_NAME_RE = re.compile(r"^[^\s,，]{1,20}$")

DEFAULT_TEMPLATE_NAME = "默认模板"
DEFAULT_TEMPLATE_TYPES = (
    ("Bug", "缺陷、故障或不符合预期的事件"),
    ("Add", "新增的功能 / 特性"),
    ("Imp", "对现有功能 / 特性的改进"),
    ("Del", "删除的功能 / 特性"),
)

# 优先级顺序（写进 AGENTS.md 注入块与 AGENT_API.md）
PRIORITY_ORDER_TEXT = "P0 > P1 > P2 > P3 > 无优先级（未定）"


def clean_type_name(name: str) -> str:
    s = str(name or "").strip()
    if not TYPE_NAME_RE.match(s):
        raise ValueError("卡片类型 1–20 字，不能带逗号")
    return s


def clean_tag_name(name: str) -> str:
    s = str(name or "").strip()
    if not TAG_NAME_RE.match(s):
        raise ValueError("标签名 1–20 字，不能带空格 / 逗号")
    return s


def clean_description(desc: str, required: bool = False, what: str = "描述") -> str:
    """一句简短描述：去掉首尾空白、折成单行（不保留换行）、限长 120 字。"""
    s = str(desc or "").replace("\r\n", "\n").replace("\r", "\n")
    if any(ord(c) < 32 and c not in "\n\t" for c in s):
        raise ValueError("%s不能含控制字符" % what)
    s = " ".join(s.split())
    if len(s) > MAX_DESCRIPTION:
        raise ValueError("%s不要超过 %d 字" % (what, MAX_DESCRIPTION))
    if required and not s:
        raise ValueError("%s要写一句简短描述（说明它是干什么的）" % what)
    return s


def default_template() -> dict:
    return {
        "name": DEFAULT_TEMPLATE_NAME,
        "builtin": True,
        "types": [{"name": n, "description": d} for n, d in DEFAULT_TEMPLATE_TYPES],
    }


def clean_template(name: str, types) -> dict:
    """校验并规整一个自定义模板（名字 + 至少一种带描述的类型）。"""
    name = str(name or "").strip()
    if not name:
        raise ValueError("模板名不能为空")
    if len(name) > MAX_TEMPLATE_NAME:
        raise ValueError("模板名不要超过 %d 字" % MAX_TEMPLATE_NAME)
    if any(ord(c) < 32 for c in name):
        raise ValueError("模板名不能含控制字符")
    if name == DEFAULT_TEMPLATE_NAME:
        raise ValueError("「%s」是内置模板，不能修改或重名" % DEFAULT_TEMPLATE_NAME)
    if not isinstance(types, (list, tuple)) or not types:
        raise ValueError("模板里至少要有一个卡片类型")
    seen: set[str] = set()
    out: list[dict] = []
    for item in types:
        if not isinstance(item, dict):
            raise ValueError("模板里的卡片类型格式不对")
        tn = clean_type_name(item.get("name"))
        if tn in seen:
            raise ValueError("模板里的卡片类型「%s」重复了" % tn)
        seen.add(tn)
        td = clean_description(item.get("description", item.get("desc", "")),
                               required=True, what="类型「%s」的描述" % tn)
        out.append({"name": tn, "description": td})
    return {"name": name, "types": out}


def clean_custom_templates(items) -> list[dict]:
    """校验整份自定义模板清单（最多 64 个，模板名唯一）。"""
    if items is None:
        return []
    if not isinstance(items, (list, tuple)):
        raise ValueError("自定义模板清单格式不对")
    if len(items) > MAX_CUSTOM_TEMPLATES:
        raise ValueError("自定义模板最多 %d 个" % MAX_CUSTOM_TEMPLATES)
    seen: set[str] = set()
    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("自定义模板格式不对")
        tpl = clean_template(item.get("name"), item.get("types"))
        if tpl["name"] in seen:
            raise ValueError("模板名重复：%s" % tpl["name"])
        seen.add(tpl["name"])
        out.append(tpl)
    return out


def all_templates(custom_templates=None) -> list[dict]:
    """默认模板（内置、第一个）+ 自定义模板（标 builtin=False）。"""
    out = [default_template()]
    for t in custom_templates or []:
        if not isinstance(t, dict):
            continue
        out.append({"name": str(t.get("name") or ""), "builtin": False,
                    "types": [dict(x) for x in (t.get("types") or []) if isinstance(x, dict)]})
    return out


def find_template(name: str, custom_templates=None) -> dict | None:
    want = str(name or "").strip()
    for t in all_templates(custom_templates):
        if t["name"] == want:
            return t
    return None


def types_to_add(existing_names, template_types) -> tuple[list[dict], list[str]]:
    """应用模板时要追加的类型 + 因重名跳过的类型（同名 = 完全一致，区分大小写）。"""
    seen = {str(n) for n in (existing_names or [])}
    add: list[dict] = []
    skipped: list[str] = []
    for t in template_types or []:
        name = str(t.get("name") or "").strip()
        if not name:
            continue
        if name in seen:
            skipped.append(name)
            continue
        seen.add(name)
        add.append({"name": name,
                    "description": clean_description(t.get("description", ""))})
    return add, skipped


def is_agent_actor(actor: str, user_name: str = "") -> bool:
    """按署名判断是不是 AI Agent。

    只有「用户身份」算人：设置里的用户名（user_name），或没署名时的默认 `user`；
    `agent:xxx` 以及任何其它署名（如 `Scout`）都按 Agent 处理。
    没设用户名时，除了默认 `user` 以外的具名署名都按 Agent 处理。
    """
    a = str(actor or "").strip()
    if not a:
        return False
    low = a.casefold()
    if low == "user":
        return False
    if low.startswith("agent:"):
        return True
    u = str(user_name or "").strip().casefold()
    if u:
        return low != u
    return True
