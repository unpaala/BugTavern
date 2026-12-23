# -*- coding: utf-8 -*-
"""状态机：全软件唯一的一套（CLI / UI / API 都调这里，不许各写一套判断）。"""
from __future__ import annotations

STATUSES = (
    "spark", "new", "in_progress", "blocked", "closed",
)

# 显示名用英文（用户 2026-11-30：先只放这 4 个）。
# 内部 key 仍用 new（不叫 open）——「未闭」的统计键 out["open"] 一直在用，
# 改名会连带改 cli/app.js/reports 三处，没必要。
LABELS = {
    "spark": "Spark",
    "new": "Open",
    "in_progress": "In Progress",
    "blocked": "Blocked",
    "closed": "Closed",
}

TERMINAL = frozenset({"closed"})

#: 默认列表 / AI inbox 里不出现；只有显式 `status=spark` 才查出来（台账 #73）。
HIDDEN_BY_DEFAULT = frozenset({"spark"})

# 一张表说清：从哪能到哪。改流程只改这里。
ALLOWED: dict[str, tuple[str, ...]] = {
    # 台账 #73（2026-12-12 用户）：灵感卡只能转成 Open，转过去就不能再变回 Spark。
    "spark": ("new",),
    "new": ("in_progress", "blocked", "closed"),
    "in_progress": ("blocked", "closed"),
    "blocked": ("in_progress", "closed"),
    "closed": ("new",),                 # 重开
}

# fixed → verified 那道「必须有验证依据」随 4 状态一起取消（没有 verified 了）
NEEDS_EVIDENCE = frozenset()


class InvalidTransition(ValueError):
    def __init__(self, src: str, dst: str):
        legal = "、".join("%s(%s)" % (s, LABELS.get(s, s)) for s in ALLOWED.get(src, ()))
        super().__init__("状态不能从 %s(%s) 直接到 %s(%s)；可去：%s"
                         % (src, LABELS.get(src, src), dst, LABELS.get(dst, dst), legal or "无"))


def can_move(src: str, dst: str) -> bool:
    return dst in ALLOWED.get(src, ())


def check_move(src: str, dst: str) -> None:
    if dst not in STATUSES:
        raise ValueError("未知状态 %s；可用：%s" % (dst, "、".join(STATUSES)))
    if not can_move(src, dst):
        raise InvalidTransition(src, dst)
