# -*- coding: utf-8 -*-
"""报告说明：只从条目 + 事件流现算，不落第二份事实。"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from core.items.model import Item
from core.items.repository import ItemRepository
from core.items.states import LABELS, TERMINAL


@dataclass(frozen=True)
class WeekReport:
    start: str
    end: str
    project: str | None = None
    as_of: str = ""                      # 逾期按哪天算（默认 = end；本周报告应传「今天」）
    new: list[Item] = field(default_factory=list)
    closed: list[Item] = field(default_factory=list)
    reopened: list[Item] = field(default_factory=list)
    open_items: list[Item] = field(default_factory=list)
    blocked: list[Item] = field(default_factory=list)
    overdue: list[Item] = field(default_factory=list)

    # ---------- 汇总 ----------
    def by_project(self) -> list[tuple[str, int]]:
        return sorted(Counter(i.project for i in self.open_items).items())

    def by_owner(self) -> list[tuple[str, int]]:
        return sorted(Counter(i.owner or "未指派" for i in self.open_items).items())

    def by_priority(self) -> list[tuple[str, int]]:
        return sorted(Counter(i.priority or "未定" for i in self.open_items).items())

    def kpi(self) -> dict:
        return {
            "new": len(self.new), "closed": len(self.closed),
            "open": len(self.open_items), "blocked": len(self.blocked),
            "overdue": len(self.overdue), "reopened": len(self.reopened),
        }

    def to_dict(self) -> dict:
        return {
            "start": self.start, "end": self.end, "project": self.project,
            "as_of": self.as_of, "kpi": self.kpi(),
            "new": [i.to_dict() for i in self.new],
            "closed": [i.to_dict() for i in self.closed],
            "reopened": [i.to_dict() for i in self.reopened],
            "open": [i.to_dict() for i in self.open_items],
            "blocked": [i.to_dict() for i in self.blocked],
            "overdue": [i.to_dict() for i in self.overdue],
            "by_project": self.by_project(), "by_owner": self.by_owner(),
            "by_priority": self.by_priority(),
        }

    # ---------- 人读 ----------
    def to_markdown(self) -> str:
        def line(i: Item) -> str:
            bits = [i.project, i.id, i.priority or "未定", LABELS.get(i.status, i.status), i.title]
            return "- " + " · ".join(bits) + (("（%s）" % i.owner) if i.owner else "")

        out = ["# 周报 %s ~ %s%s" % (self.start, self.end,
                                     (" · " + self.project) if self.project else ""), ""]
        k = self.kpi()
        out.append("本周新增 **%d** · 关闭 **%d** · 未闭 **%d** · 受阻 **%d** · 逾期 **%d** · 重开 **%d**"
                   % (k["new"], k["closed"], k["open"], k["blocked"], k["overdue"], k["reopened"]))
        for title, rows in (("本周新增", self.new), ("本周关闭", self.closed),
                            ("重开", self.reopened), ("受阻", self.blocked),
                            ("逾期", self.overdue)):
            if not rows:
                continue
            out += ["", "## " + title] + [line(i) for i in rows]
        if self.open_items:
            out += ["", "## 未闭（按优先级）", ""]
            out.append("| 项目 | 计数 |")
            out.append("|---|---|")
            out += ["| %s | %d |" % (p, n) for p, n in self.by_project()]
            out += ["", "| 指派给 | 计数 |", "|---|---|"]
            out += ["| %s | %d |" % (o, n) for o, n in self.by_owner()]
        return "\n".join(out) + "\n"


class Reporter:
    def __init__(self, repo: ItemRepository):
        self.repo = repo

    def week(self, start: str, end: str, project: str | None = None,
             as_of: str | None = None) -> WeekReport:
        # 逾期说明：**截止日早于 as_of（默认 end）** 才算逾期。
        # 查历史周报时 as_of 就是那周的周日；查本周时调用方传「今天」，
        # 否则「本周内但还没到期」的条目会被误算成逾期。
        cutoff = (as_of or end)[:10]
        items = self.repo.query(project=project)
        new = [i for i in items if start <= i.created_at[:10] <= end]
        closed = [i for i in items if i.closed_at and start <= i.closed_at[:10] <= end]
        open_items = [i for i in items if i.status not in TERMINAL]
        blocked = [i for i in open_items if i.status == "blocked"]
        overdue = [i for i in open_items if i.due and i.due[:10] < cutoff]
        bulk = getattr(self.repo, "events_between", None)
        if callable(bulk):
            reopened_keys = set()
            for proj, iid, e in bulk(start, end, project=project, kinds=["status"]):
                if e.kind == "status" and e.payload.get("to") == "new" \
                        and e.payload.get("from") in TERMINAL \
                        and start <= e.at[:10] <= end:
                    reopened_keys.add((proj, iid))
            reopened = [i for i in items if (i.project, i.id) in reopened_keys]
        else:
            reopened = []
            for i in items:
                for e in self.repo.events(i.id, project=i.project):
                    if e.kind == "status" and e.payload.get("to") == "new" \
                            and e.payload.get("from") in TERMINAL \
                            and start <= e.at[:10] <= end:
                        reopened.append(i)
                        break
        open_items.sort(key=lambda i: (i.priority or "P9", i.id))
        return WeekReport(start=start, end=end, project=project, as_of=cutoff,
                          new=new, closed=closed,
                          reopened=reopened, open_items=open_items, blocked=blocked,
                          overdue=overdue)
