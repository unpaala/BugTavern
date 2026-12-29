# -*- coding: utf-8 -*-
"""条目用例：建、改、迁移状态、看板查询。所有说明都在这一层。"""
from __future__ import annotations

import dataclasses

from typing import Callable, Iterable, Sequence

from .model import DEFAULT_KIND, EDITABLE, PRIORITIES, Event, Item
from .repository import ItemRepository
from .states import HIDDEN_BY_DEFAULT, LABELS, NEEDS_EVIDENCE, TERMINAL, check_move

PRIORITY_RANK = {p: i for i, p in enumerate(PRIORITIES)}          # P0 最前
# 只有已结束沉底；未结束的几种状态不再参与排序，让「逾期 → 优先级 → 更新时间」的规则生效
STATUS_RANK = {"closed": 9}


class ItemBoard:
    def __init__(self, repo: ItemRepository, now: Callable[[], str]):
        self.repo = repo
        self.now = now

    # ---------- 建 ----------
    def create(self, project: str, title: str, kind: str = DEFAULT_KIND,
               actor: str = "user", spark: bool = False, **fields) -> Item:
        title = (title or "").strip()
        if not title:
            raise ValueError("标题不能为空")
        kind = (kind or "").strip() or DEFAULT_KIND
        self._validate_fields({"kind": kind})
        self._validate_fields(fields)
        fields = dict(fields)
        if "owner" in fields:
            fields["owner"] = str(fields.get("owner") or "").strip()
        ts = self.now()
        # 灵感卡只留仓库 / 标题 / 描述，其它字段不写。
        if spark:
            fields = {"description": str(fields.get("description") or "")}
            kind = DEFAULT_KIND
        else:
            # 除 Spark 外必须有指派对象；
            # 新建指派给的人必须是本仓库当前成员（在 save / 发号之前校验）。
            fields["owner"] = self.check_new_owner(project, fields.get("owner"))
        item = Item(id=self.repo.next_id(project), project=project, kind=kind, title=title,
                    author=(actor or "").strip(), status=("spark" if spark else "new"),
                    created_at=ts, updated_at=ts, **fields)
        self.repo.save(item)
        self.repo.add_event(item.id, Event(at=ts, kind="created", actor=actor,
                                           payload={"title": title, "kind": kind}),
                            project=project)
        return item

    # ---------- 改字段 ----------
    def update(self, item_id: str, actor: str = "user", project: str | None = None,
               **changes) -> Item:
        item = self._must_get(item_id, project)
        self._ensure_mutable(item)
        if "status" in changes:
            return self.move(item_id, changes.pop("status"), actor=actor,
                             note=changes.pop("note", ""), project=item.project)
        if not changes:
            return item
        if "owner" in changes:
            changes["owner"] = str(changes["owner"] or "").strip()
        self._validate_fields(changes)
        clean = {k: v for k, v in changes.items() if getattr(item, k) != v}
        if not clean:
            return item
        # 非 Spark 卡片不能把指派给清空（Spark 灵感卡可以留空）
        if "owner" in clean and not clean["owner"] and item.status != "spark":
            raise ValueError("卡片必须指派给某人（只有 Spark 灵感卡可以不指派）")
        # 变更指派给也必须指向本仓库当前成员；旧卡原 owner 未改动时不校验
        if "owner" in clean and clean["owner"]:
            self._require_owner_member(item.project, clean["owner"])
        ts = self.now()
        new = item.with_changes(updated_at=ts, **clean)
        self.repo.update(new)
        self.repo.add_event(item_id, Event(at=ts, kind="changed", actor=actor,
                                           payload={k: self._plain(v) for k, v in clean.items()}),
                            project=item.project)
        return new

    # ---------- 状态迁移 ----------
    def move(self, item_id: str, to: str, actor: str = "user", note: str = "",
             evidence: Sequence[str] = (), project: str | None = None) -> Item:
        item = self._must_get(item_id, project)
        self._ensure_mutable(item)
        check_move(item.status, to)
        # Spark 转成正式卡片（不再是 Spark）前必须先把指派给填上
        if item.status == "spark" and to != "spark" and not (item.owner or "").strip():
            raise ValueError("Spark 转成正式卡片前先指派给谁（指派给不能空着）")
        if (item.status, to) in NEEDS_EVIDENCE and not (evidence or note):
            raise ValueError("%s → %s 要留验证依据：加注释或证据" %
                             (LABELS[item.status], LABELS[to]))
        ts = self.now()
        closed_at = ts if to in TERMINAL else ""
        new = item.with_changes(status=to, updated_at=ts, closed_at=closed_at)
        self.repo.update(new)
        self.repo.add_event(item_id, Event(at=ts, kind="status", actor=actor,
                                           payload={"from": item.status, "to": to, "note": note,
                                                    "evidence": list(evidence)}),
                            project=item.project)
        return new

    # ---------- 注释 / 更新（Redmine journal 说明）----------
    def note(self, item_id: str, text: str, actor: str = "user",
             project: str | None = None) -> None:
        text = (text or "").strip()
        if not text:
            raise ValueError("注释不能为空")
        item = self._must_get(item_id, project)
        self._ensure_mutable(item)
        self.repo.add_event(item_id, Event(at=self.now(), kind="note", actor=actor,
                                           payload={"text": text}),
                            project=item.project)

    def comment(self, item_id: str, text: str = "", actor: str = "user",
                attachments: Sequence[dict] = (), project: str | None = None) -> Event:
        """记一条「更新」：一段文字 + N 个附件（附件已由 adapters 落盘，这里只记元数据）。

 文字和附件至少要有一样 —— 空更新只是噪音。
        """
        text = (text or "").strip()
        atts = [dict(a) for a in attachments]
        if not text and not atts:
            raise ValueError("更新要有文字或附件，不能全空")
        item = self._must_get(item_id, project)
        self._ensure_mutable(item)
        ts = self.now()
        ev = Event(at=ts, kind="comment", actor=actor,
                   payload={"text": text, "attachments": atts})
        self.repo.add_event(item_id, ev, project=item.project)
        # 一条更新也算「有动静」，把条目的 updated_at 推一下（不写 changed 事件，免得时间线噪音）
        self.repo.update(item.with_changes(updated_at=ts))
        return ev

    def reattribute(self, item_id: str, reason: str = "", project: str | None = None,
                    actor: str | None = None) -> Event:
        """更正**署名**：只追加一条 `correction` 事件，历史事件一个字都不改。

 为什么要这么绕：events 表由 SQLite 触发器守着「只追加」，
 改历史会让整本台账失去可信度（能改历史 = 谁都能赖账）。所以署名写错了：
 · 追加一条 correction，payload 记 {old_actor, new_actor, reason}；
 · 条目的 author（当前状态，不是历史）跟着改成新署名；
 · 老事件的 actor 保持原样 —— 「当时是谁写的」仍然是可查的事实。
        """
        item = self._must_get(item_id, project)
        self._ensure_mutable(item)
        new_actor = (actor or "").strip()
        if not new_actor:
            raise ValueError("更正署名要给出新的署名（谁改的）")
        old_actor = (item.author or "").strip()
        if old_actor == new_actor:
            raise ValueError("署名已经是「%s」，不用更正" % new_actor)
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("更正署名要写清原因（写给以后看的人）")
        ts = self.now()
        # 用 dataclasses.replace 绕过 EDITABLE 白名单：署名只能走 reattribute 改，
        # 不许从 `bt set author=…` 这条通用改字段的口子绕进来。
        self.repo.update(dataclasses.replace(item, author=new_actor, updated_at=ts))
        ev = Event(at=ts, kind="correction", actor=new_actor,
                   payload={"old_actor": old_actor, "new_actor": new_actor,
                            "reason": reason})
        self.repo.add_event(item_id, ev, project=item.project)
        return ev

    # ---------- Redmine journal：字段 + 状态 + 进展一起提交 ----------
    def journal(self, item_id: str, project: str | None = None, actor: str = "user",
                text: str = "", attachments: Sequence[dict] = (),
                evidence: Sequence[str] = (), **changes) -> Event:
        """一次提交可以同时改状态 / 字段 + 写进展；文字可以为空，只要字段有变。

 时间线上记一条 `comment`，payload 里带 `changes={字段: [旧, 新]}`；
 状态变更另记一条 `status`（报告里的关闭 / 重开统计仍从 status 事件算）。
        """
        item = self._must_get(item_id, project)
        self._ensure_mutable(item)
        text = (text or "").strip()
        atts = [dict(a) for a in attachments]
        status = changes.pop("status", None)
        if "owner" in changes:
            changes["owner"] = str(changes["owner"] or "").strip()
        self._validate_fields(changes)

        def norm(v):
            return list(v) if isinstance(v, (list, tuple)) else v

        changed = {}
        for k, v in changes.items():
            if norm(getattr(item, k)) != norm(v):
                changed[k] = tuple(v) if k in ("tags", "links") and isinstance(v, (list, tuple)) else v
        # 非 Spark 卡片不能把指派给清空
        if "owner" in changed and not changed["owner"] and item.status != "spark":
            raise ValueError("卡片必须指派给某人（只有 Spark 灵感卡可以不指派）")
        # 评论 / 更新里改指派给，同样必须是本仓库当前成员
        if "owner" in changed and changed["owner"]:
            self._require_owner_member(item.project, changed["owner"])
        status_change = bool(status and status != item.status)
        if status_change:
            check_move(item.status, status)
            # Spark 转成正式卡片前必须先把指派给填上（这次一起改的也算）
            if item.status == "spark" and status != "spark" \
                    and not str(changed.get("owner", item.owner) or "").strip():
                raise ValueError("Spark 转成正式卡片前先指派给谁（指派给不能空着）")
            if (item.status, status) in NEEDS_EVIDENCE and not (evidence or text):
                raise ValueError("%s → %s 要留验证依据：加注释或证据" %
                                 (LABELS[item.status], LABELS[status]))
        if not changed and not status_change and not text and not atts:
            raise ValueError("没有改动：改点字段，或者写一段进展")

        ts = self.now()
        updates = dict(changed)
        if status_change:
            updates["status"] = status
            updates["closed_at"] = ts if status in TERMINAL else ""
        new = item.with_changes(updated_at=ts, **updates)
        self.repo.update(new)

        changes_payload = {}
        for k, v in changed.items():
            changes_payload[k] = [self._plain(getattr(item, k)), self._plain(v)]
        if status_change:
            changes_payload["status"] = [item.status, status]
            self.repo.add_event(item_id, Event(
                at=ts, kind="status", actor=actor,
                payload={"from": item.status, "to": status, "note": text,
                         "evidence": list(evidence)}),
                project=item.project)
        ev = Event(at=ts, kind="comment", actor=actor,
                   payload={"text": text, "attachments": atts,
                            "changes": changes_payload})
        self.repo.add_event(item_id, ev, project=item.project)
        return ev

    # ---------- 写入指派前的统一校验（CLI / HTTP 也可先调，避免先落附件 / 标签）----------
    def check_new_owner(self, project: str, owner, spark: bool = False) -> str:
        """校验新建卡片的指派给，返回规整后的 owner；Spark 不指派（恒为空）。"""
        if spark:
            return ""
        name = str(owner or "").strip()
        if not name:
            raise ValueError("卡片必须指派给某人（只有 Spark 灵感卡可以不指派）")
        self._require_owner_member(project, name)
        return name

    def check_owner_change(self, item_id: str, project: str | None = None,
                           owner="") -> str:
        """校验变更后的指派给（写附件 / 更新前预检）；旧卡未改 owner 时不校验历史值。"""
        item = self._must_get(item_id, project)
        self._ensure_mutable(item)
        name = str(owner or "").strip()
        if name == (item.owner or "").strip():
            return name
        if not name:
            if item.status != "spark":
                raise ValueError("卡片必须指派给某人（只有 Spark 灵感卡可以不指派）")
            return name
        self._require_owner_member(item.project, name)
        return name

    def _require_owner_member(self, project: str, owner: str) -> None:
        """仓储有成员表（实现 is_member）时，写入的指派对象必须是本仓库当前成员。"""
        is_member = getattr(self.repo, "is_member", None)
        if callable(is_member) and not is_member(project, owner):
            raise ValueError("指派对象「%s」不是仓库 %s 的成员" % (owner, project))

    # ---------- 查 ----------
    def show(self, item_id: str, project: str | None = None) -> tuple[Item, list[Event]]:
        item = self._must_get(item_id, project)
        return item, self.repo.events(item.id, project=item.project)

    def board(self, project: str | None = None, kind: str | None = None,
              statuses: Iterable[str] | None = None, owner: str | None = None,
              text: str | None = None, tag: str | None = None,
              include_closed: bool = False, limit: int | None = None) -> list[Item]:
        # Spark 只有显式筛它才出现；「全部 / 含已结束」都不带它。
        sts = list(statuses) if statuses else [
            s for s in LABELS
            if s not in HIDDEN_BY_DEFAULT and (include_closed or s not in TERMINAL)]
        items = self.repo.query(project=project, kind=kind, statuses=sts,
                                owner=owner, text=text, limit=None)
        if tag:
            items = [i for i in items if tag in i.tags]
        self._sort_items(items)
        return items[:limit] if limit else items

    def stats(self, project: str | None = None) -> dict[str, int]:
        out = {s: 0 for s in LABELS}
        # 显式列全部状态：Spark 也要有计数（侧边栏显示），只是不进默认列表。
        for it in self.board(project=project, include_closed=True, statuses=list(LABELS)):
            out[it.status] = out.get(it.status, 0) + 1
        out["open"] = sum(v for s, v in out.items() if s not in TERMINAL and s != "spark")
        return out

    # ---------- 内部 ----------
    @staticmethod
    def _ensure_mutable(item: Item) -> None:
        """源卡正式转移后只读历史：任何编辑 / 评论 / 加附件 / 改署名都拒绝。"""
        if str(item.moved_to_project or "").strip() or str(item.moved_to_id or "").strip():
            raise ValueError(
                "卡片 %s 已正式转移到 %s%s，源卡仅作只读历史，不能再修改；请到目标仓库操作"
                % (item.id, item.moved_to_project, item.moved_to_id))

    def _must_get(self, item_id: str, project: str | None = None) -> Item:
        item = self.repo.get(item_id, project=project)
        if item is None:
            raise KeyError("找不到条目 %s%s" % (
                item_id, ("（项目 %s）" % project) if project else ""))
        return item

    @staticmethod
    def _validate_fields(fields: dict) -> None:
        bad = set(fields) - set(EDITABLE)
        if bad:
            raise ValueError("不能改的字段：%s" % "、".join(sorted(bad)))
        if "kind" in fields:
            kind = str(fields.get("kind") or "").strip()
            if not kind:
                raise ValueError("卡片类型不能为空")
            if len(kind) > 40:
                raise ValueError("卡片类型不要超过 40 字")
        if fields.get("priority") and fields["priority"] not in PRIORITIES:
            raise ValueError("priority 只能是 %s（留空 = 未定）" % "/".join(PRIORITIES))

    @staticmethod
    def _plain(v):
        return list(v) if isinstance(v, tuple) else v

    def _sort_items(self, items: list[Item]) -> None:
        """总览顺序。

 · 状态只分「已结束 / 未结束」两档，已结束一律沉底（无论优先级多高）；
 · 未结束：优先级高在前（P0→P3，未定排最后），同优先级按更新时间倒序；
 · 已结束：只看更新时间倒序；
 · 逾期不再参与排序（周报里照旧标逾期）。
 今天由 adapters 注入的 now 给出，core 不自己取时间。
        """
        # 先按更新时间倒序打底，再用稳定排序分档；同档内自然保持「新的在前」。
        items.sort(key=lambda it: it.updated_at or "", reverse=True)

        def rank(it: Item):
            if it.status in TERMINAL:
                return (1, 0)              # 已结束：只沉底，同档保持更新时间倒序
            return (0, PRIORITY_RANK.get(it.priority, 9))

        items.sort(key=rank)
