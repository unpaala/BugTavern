# -*- coding: utf-8 -*-
"""卡片正文 / 评论里的相对 `#N` 引用解析。

历史卡片被正式转移到别的仓库后，旧描述 / 旧评论里的 `#1` 仍指向**来源仓库**的 #1；
目标仓库里之后新写的内容则指向目标仓库自己的 #1。具体引用指向哪个项目、当前读卡人
有没有权限看那个项目、目标卡是否还存在，由 adapters 在服务端解析；这里只负责找出
文本里的相对编号（纯函数，不碰 IO）。
"""
from __future__ import annotations

import re
from typing import Iterable

# 与 UI（adapters/ui/app.js 的 mdRender）保持同一说明：
# 卡片引用 `#N` 前面不能紧挨着字母 / 数字 / 下划线 / `#`，
# 后面不能再跟数字。
REF_RE = re.compile(r"(?<![A-Za-z0-9_#])#(\d+)(?!\d)")


def canonical_ref(token) -> str:
    """把 `#01` / `#1` / `1` 归一成 `#1`；认不出返回空串。"""
    raw = str(token or "").strip()
    if raw.startswith("#"):
        raw = raw[1:]
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    return "#%d" % n


def find_relative_refs(text: str | None) -> list[str]:
    """按出现顺序返回去重后的规范相对引用。"""
    s = str(text or "")
    out: list[str] = []
    seen: set[str] = set()
    for m in REF_RE.finditer(s):
        token = canonical_ref(m.group(1))
        if token and token not in seen:
            seen.add(token)
            out.append(token)
    return out


def resolve_keys(tokens: Iterable[str]) -> dict[str, str]:
    """给 UI / API 用的 `#01` → `#1` 映射（保持输入顺序）。"""
    out: dict[str, str] = {}
    for raw in tokens or ():
        tok = canonical_ref(raw)
        if tok:
            out[str(raw)] = tok
    return out
