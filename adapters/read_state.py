# -*- coding: utf-8 -*-
"""☆外部：未读标记。

说明：
 · 每个 actor 一份「我读到哪了」：{卡片 key: 最后已读时间}，存数据目录 system.db 的
 read_markers 表（原 read_markers.json 首次启动校验迁移）。
 · 卡片 key = "项目:编号"（跨项目不重号）。
 · 未读 = 该卡片上**晚于自己标记**的事件（comment/status/changed/reattribute；自己写的
 事件不算）；closed 卡片不再算未读。
"""
from __future__ import annotations

from . import data_dir as data_dir_mod
from .system_db import SystemDB

UNREAD_KINDS = ("comment", "status", "changed", "reattribute", "note")
MAX_ACTORS = 64          # 防止被塞爆；够所有 agent + 人用


def _db() -> SystemDB:
    return SystemDB(data_dir_mod.system_db_path())


def _load() -> dict:
    try:
        return _db().read_markers_all()
    except Exception:                        # noqa: BLE001 坏了当没有（读标记丢了无害）
        return {}


def mark_read(actor: str, project: str, item_id: str, at: str | None = None) -> str:
    """把某张卡标记为「已读到 at」（缺省 = 现在）。返回写入的时间戳。"""
    actor = (actor or "").strip()
    if not actor:
        raise ValueError("未读标记要有 actor（--as 谁）")
    ts = at or ""
    if not ts:
        from . import clock
        ts = clock.now()
    key = "%s:%s" % (project, item_id)
    db = _db()
    data = db.read_markers_all()
    if len(data) > MAX_ACTORS and actor not in data:
        items = sorted(((str(v.get("_t") or ""), k) for k, v in data.items()),
                       key=lambda x: x[0])
        keep = {k for _, k in items[-MAX_ACTORS + 1:]}
        data = {k: v for k, v in data.items() if k in keep}
    mine = data.get(actor) or {}
    mine[key] = ts
    mine["_t"] = ts                       # actor 级时间戳（裁剪用）
    db.read_markers_set(actor, mine)
    return ts


def last_read(actor: str, project: str, item_id: str) -> str:
    """某张卡自己的最后已读时间（没读过 = 空串）。"""
    data = _load()
    return str(((data.get(actor) or {}).get("%s:%s" % (project, item_id))) or "")


def unread_events(actor: str, events_by_item: dict, limit: int = 50) -> list[dict]:
    """挑出 actor 的未读事件（说明不变；已读标记从 system.db 读）。"""
    data = _load()
    mine = data.get(actor) or {}
    out = []
    for key, info in events_by_item.items():
        if str(info.get("status") or "") == "closed":
            continue                          # closed 不再显示未读
        since = str(mine.get(key) or "")
        for ev in info.get("events") or []:
            if str(ev.get("kind") or "") not in UNREAD_KINDS:
                continue
            if str(ev.get("origin_project") or "").strip() or ev.get("origin_hidden"):
                continue                      # 目标卡复制的原卡历史不算新未读
            if (ev.get("actor") or "") == actor:
                continue                      # 自己写的不提醒自己
            at = str(ev.get("at") or "")
            if since and at <= since:
                continue
            p = ev.get("payload") or {}
            out.append({"project": info.get("project"), "id": info.get("id"),
                        "status": info.get("status"), "title": info.get("title"),
                        "at": at, "actor": ev.get("actor") or "", "kind": ev.get("kind"),
                        "text": str(p.get("text") or p.get("note") or "")})
    out.sort(key=lambda r: r["at"], reverse=True)
    return out[: max(0, int(limit))]
