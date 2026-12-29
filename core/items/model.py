# -*- coding: utf-8 -*-
"""条目模型：bug / task / 自定义类型都是同一种东西，只有 kind 不同。

不认识的：SQLite、HTTP、文件、时间函数 —— 这些都在 adapters。

编号说明：**每个项目内**从 `#1` 开始递增；跨项目可以重号，
所以「哪条」必须带项目上下文（UI 带 project；CLI `-p`；HTTP `project=`）。
跨仓库转移：源项目旧号永久保留（源卡留作只读历史），
目标仓库分配自己的下一个新号；源 / 目标的移动关系存在条目的 `moved_*` 字段里。
"""
from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass, field
from typing import Any

DEFAULT_KIND = "Bug"
PRIORITIES = ("P0", "P1", "P2", "P3")

# 事件种类：created / changed / status / comment（更新 = 文字 + 附件）/ correction（署名更正）
# / transfer。
# 事件规则：events 表**只追加**，SQLite 触发器禁止 UPDATE / DELETE；
# 署名写错不许改历史，只能追加一条 correction 事件（bt reattribute）。
EVENT_KINDS = ("created", "changed", "status", "comment", "correction", "transfer")

# 允许被批量修改的字段（白名单）
# 环境 / 复现 / 期望 / 实际合并成 description；模块改由 tags 承担。
# area / env / repro / expected / actual 只留给旧数据读取，不再可写。
EDITABLE = (
    "title", "kind", "priority", "description", "owner", "due", "tags", "links",
)

_ID_RE = re.compile(r"^#(\d+)$")
_BARE_RE = re.compile(r"^(?:#|bt-?)?(\d+)$", re.IGNORECASE)
_LEGACY_RE = re.compile(r"^BT-([A-Za-z0-9_\u4e00-\u9fff]+)-(\d+)$", re.IGNORECASE)


def format_item_id(seq: int) -> str:
    return "#%d" % int(seq)


def seq_of(item_id: str) -> int | None:
    """`#12` → 12；老编号或怪东西 → None。"""
    m = _ID_RE.match(str(item_id or "").strip())
    return int(m.group(1)) if m else None


def norm_item_id(raw: Any) -> str:
    """把用户 / agent 能给的各种写法归一成 `#n`。

 `12`、`#12`、`BT-12`、`bt12` → `#12`；老编号 `BT-WY-001` 原样大写保留（兼容旧数据）。
    """
    s = str(raw if raw is not None else "").strip()
    if not s:
        raise ValueError("条目编号不能为空")
    m = _BARE_RE.match(s)
    if m:
        return "#%d" % int(m.group(1))
    if _LEGACY_RE.match(s):
        return s.upper()
    raise ValueError("不认识的条目编号：%r（形如 #12，也可直接写 12）" % s)


@dataclass(frozen=True)
class Item:
    id: str
    project: str
    kind: str = DEFAULT_KIND
    title: str = ""
    author: str = ""            # 建卡人（创建时的 actor；之后不再改）
    status: str = "new"
    priority: str = ""
    description: str = ""
    # 以下五个是旧字段：只为读旧库 / 迁移保留，新条目不再写。
    area: str = ""
    env: str = ""
    repro: str = ""
    expected: str = ""
    actual: str = ""
    owner: str = ""
    due: str = ""
    tags: tuple[str, ...] = ()
    links: tuple[str, ...] = ()
    created_at: str = ""
    updated_at: str = ""
    closed_at: str = ""
    # 跨仓库转移：源卡记 moved_to_* 并只读；目标卡记 moved_from_*。
    moved_from_project: str = ""
    moved_from_id: str = ""
    moved_to_project: str = ""
    moved_to_id: str = ""
    moved_at: str = ""
    moved_by: str = ""

    def with_changes(self, **changes: Any) -> "Item":
        unknown = set(changes) - set(EDITABLE) - {"status", "closed_at", "updated_at"}
        if unknown:
            raise ValueError("不能改的字段：%s" % "、".join(sorted(unknown)))
        return dataclasses.replace(self, **changes)

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        d["tags"] = list(self.tags)
        d["links"] = list(self.links)
        return d


@dataclass(frozen=True)
class Event:
    """时间线上的一件事：创建 / 改字段 / 注释 / 状态迁移 / 转移。"""

    at: str
    kind: str
    actor: str = "user"
    payload: dict[str, Any] = field(default_factory=dict)
    # 跨仓库转移复制的历史事件：记录内容最初属于哪个项目 / 原编号（相对 #编号按它解析）。
    origin_project: str = ""
    origin_item_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = {"at": self.at, "kind": self.kind, "actor": self.actor,
             "payload": dict(self.payload)}
        if self.origin_project or self.origin_item_id:
            d["origin_project"] = self.origin_project
            d["origin_item_id"] = self.origin_item_id
        return d
