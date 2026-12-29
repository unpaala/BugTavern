# -*- coding: utf-8 -*-
"""跨仓库转移卡片的业务说明。

纯规则：不碰 SQLite / 文件 / HTTP —— 读写与事务在 adapters。
 · 源项目旧号永久保留（源卡只读历史），目标分配目标自己的下一个新号；
 · 普通操作者：源 / 目标均有成员读取与新建权限（AI 按既有成员规则）、
 源仓当前最大编号、不可变 `created` 事件 actor 为本人（不看可被 reattribute 改写的 author）；
 · 双管理员例外只给「同时是源、目标两仓仓库管理员」的普通用户；
 · 系统管理员按既有全仓权限体系；
 · 目标兼容性先校验：负责人须为目标成员、类型与全部标签须在目标清单，不兼容明确报错。
"""
from __future__ import annotations

import dataclasses
from typing import Any, Iterable, Mapping, Sequence

from ..projects import permissions as perm_rules
from .model import Event, Item, format_item_id, seq_of

TRANSFER_EVENT_KIND = "transfer"


def created_actor(events: Sequence[Event]) -> str:
    """不可变的建卡人：最早一条 created 事件的 actor；没有 created 事件返回空串。"""
    for ev in events or ():
        if str(getattr(ev, "kind", "")) == "created":
            return str(getattr(ev, "actor", "") or "").strip()
    return ""


def item_is_moved_out(item: Item) -> bool:
    """源卡是否已经正式转移出去（源卡之后只读历史）。"""
    return bool(str(item.moved_to_project or "").strip() or str(item.moved_to_id or "").strip())


def item_is_moved_in(item: Item) -> bool:
    """是否是从别的仓库转进来的目标卡。"""
    return bool(str(item.moved_from_project or "").strip() or str(item.moved_from_id or "").strip())


def reference_project(item: Item) -> str:
    """这张卡当前内容里相对 `#N` 引用该按哪个项目解析。

 原始卡 = 所在项目；转进来的目标卡 = 来源项目（旧内容仍按来源项目解析，
 之后新写的内容归目标项目——调用方可用事件的 origin_project 区分）。
    """
    src = str(item.moved_from_project or "").strip()
    return src or str(item.project or "").strip()


def moved_ref(item: Item) -> str:
    """给报错 / 提示用的 `项目#编号` 引用。"""
    return "%s%s" % (item.moved_to_project or item.project,
                     item.moved_to_id or item.id)


def _max_seq(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def check_transfer_authorized(*, actor: str, pool, system_admin: str,
                              source_code: str, target_code: str,
                              source_members: Iterable[str], source_admin: str,
                              target_members: Iterable[str], target_admin: str,
                              item: Item, source_events: Sequence[Event],
                              source_max_seq: int) -> str:
    """授权判定；返回 "system_admin" / "both_admin" / "ordinary"，不通过抛错。"""
    a = str(actor or "").strip()
    if not a:
        raise perm_rules.LoginRequired("请先登录后再转移卡片")
    if perm_rules.actor_kind(pool, a) is None:
        raise perm_rules.AccessDenied("「%s」不在用户池里，不能转移卡片" % a)
    src = str(source_code or "").strip()
    dst = str(target_code or "").strip()
    if not dst:
        raise ValueError("缺目标仓库")
    if src == dst:
        raise ValueError("不能把卡片转移到同一个仓库（%s）" % src)
    if item_is_moved_out(item):
        raise ValueError("卡片 %s 已正式转移到 %s%s，源卡仅作只读历史，不能再次转移"
                         % (item.id, item.moved_to_project, item.moved_to_id))

    # 系统管理员：按既有全仓权限体系（无需是这两仓成员）
    if perm_rules.is_system_admin(pool, system_admin, a):
        return "system_admin"

    src_members = [str(x) for x in (source_members or ())]
    dst_members = [str(x) for x in (target_members or ())]
    # 双管理员例外：普通用户且同时是源、目标两仓管理员（管理员本身须是成员）
    if (perm_rules.is_regular(pool, a)
            and perm_rules.is_repo_admin(source_admin, a)
            and perm_rules.is_repo_admin(target_admin, a)
            and perm_rules.is_member(src_members, a)
            and perm_rules.is_member(dst_members, a)):
        return "both_admin"

    # 普通操作者（含 AI Agent，按既有成员身份规则；无额外提权）
    if not perm_rules.is_member(src_members, a):
        raise perm_rules.AccessDenied("「%s」不是源仓库「%s」的成员，不能转移卡片" % (a, src))
    if not perm_rules.is_member(dst_members, a):
        raise perm_rules.AccessDenied("「%s」不是目标仓库「%s」的成员，不能把卡片转移到该仓库"
                                      % (a, dst))
    my_seq = seq_of(item.id)
    mx = _max_seq(source_max_seq)
    if my_seq is None or my_seq != mx:
        raise perm_rules.AccessDenied(
            "普通操作者只能转移源仓库当前最大编号的卡片（源仓最大 #%d；本卡 %s）"
            % (mx, item.id))
    created = created_actor(source_events)
    if created != a:
        raise perm_rules.AccessDenied(
            "普通操作者只能转移由自己创建的卡片（created 事件 actor=%s；操作者=%s）"
            % (created or "（无）", a))
    return "ordinary"


def check_target_compatible(item: Item, *, target_members: Iterable[str],
                            target_types: Iterable[str],
                            target_tags: Iterable[str]) -> None:
    """目标仓库兼容性预检；任何不兼容先抛 ValueError，调用方保证源卡零改动。"""
    members = {str(x) for x in (target_members or ())}
    types = {str(x) for x in (target_types or ())}
    tags = {str(x) for x in (target_tags or ())}
    owner = str(item.owner or "").strip()
    if not owner and str(item.status or "") != "spark":
        raise ValueError("非 Spark 卡片必须有指派对象；请先在源仓库把负责人指派给目标仓库成员")
    if owner and owner not in members:
        raise ValueError("目标仓库没有负责人「%s」（负责人必须是目标仓库当前成员）；"
                         "请先在目标仓库加成员或调整源卡的指派" % owner)
    kind = str(item.kind or "").strip()
    if kind not in types:
        raise ValueError("目标仓库的卡片类型清单里没有「%s」；请先在目标仓库添加该类型"
                         % (kind or "（空）"))
    missing = [str(t) for t in (item.tags or ()) if str(t) not in tags]
    if missing:
        raise ValueError("目标仓库的标签清单缺少：%s；请先在目标仓库创建这些标签（带描述）"
                         % "、".join(missing))


def remap_attachments(payload: Mapping[str, Any],
                      att_map: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    """把事件 payload 里的附件元数据换到目标附件 id / URL（源事件本身不改）。

 att_map：旧附件 id → 目标附件元数据（至少含 id / url）。找不到映射的附件保留原样，
 不静默丢掉。
    """
    out = dict(payload or {})
    atts = out.get("attachments")
    if isinstance(atts, list):
        mapped = []
        for a in atts:
            if not isinstance(a, dict):
                mapped.append(a)
                continue
            try:
                old_id = int(a.get("id"))
            except (TypeError, ValueError):
                mapped.append(dict(a))
                continue
            new = att_map.get(old_id)
            if not new:
                mapped.append(dict(a))
                continue
            item = dict(a)
            item["id"] = int(new["id"])
            if new.get("url"):
                item["url"] = new["url"]
            if new.get("name"):
                item["name"] = new["name"]
            mapped.append(item)
        out["attachments"] = mapped
    return out


def target_item_from_source(source: Item, *, new_id: str, target_project: str,
                            now: str, actor: str) -> Item:
    """目标仓库的新卡：复制当前字段，记 moved_from_*，updated_at = 转移时刻。"""
    return dataclasses.replace(
        source,
        id=format_item_id(seq_of(new_id) or 0),
        project=target_project,
        updated_at=now,
        moved_from_project=source.project,
        moved_from_id=source.id,
        moved_to_project="",
        moved_to_id="",
        moved_at=now,
        moved_by=actor,
    )


def moved_out_item(source: Item, *, target_project: str, target_id: str,
                   now: str, actor: str) -> Item:
    """源卡：内容原样保留，只记下转移目标（只读历史 + 明确跳转）。"""
    return dataclasses.replace(
        source,
        moved_to_project=target_project,
        moved_to_id=target_id,
        moved_at=now,
        moved_by=actor,
    )


def transfer_event_payload(*, direction: str, source_code: str, source_id: str,
                           target_code: str, target_id: str) -> dict[str, Any]:
    return {
        "direction": direction,
        "from_project": source_code,
        "from_id": source_id,
        "to_project": target_code,
        "to_id": target_id,
    }
