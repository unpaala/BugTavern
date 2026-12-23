# -*- coding: utf-8 -*-
"""☆外部：未读标记（台账 BugTavern #36，2026-12-06 用户定）。

口径：
  · 每个 actor 一份「我读到哪了」：{卡片 key: 最后已读时间}，存 read_markers.json（数据目录）。
  · 卡片 key = "项目:编号"（跨项目不重号）。
  · 未读 = 该卡片上**晚于自己标记**的事件（comment/status/changed/reattribute；自己写的
    事件不算——自己刚写完的不用提醒自己读）。closed 卡片不再算未读。
  · 标记到「现在」或到「某条事件的时间」。读标记不是台账事件——不进 events、不影响审计。
"""
from __future__ import annotations

import json
import os
import threading

from .sqlite_repo import data_dir

UNREAD_KINDS = ("comment", "status", "changed", "reattribute", "note")
MAX_ACTORS = 64          # 防止文件被塞爆；够所有 agent + 人用


def _path() -> str:
    return os.path.join(data_dir(), "read_markers.json")


_lock = threading.Lock()


def _load() -> dict:
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception:                        # noqa: BLE001  坏了当没有（读标记丢了无害）
        return {}


def _save(data: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(_path())), exist_ok=True)
    with open(_path(), "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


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
    with _lock:
        data = _load()
        mine = data.get(actor) or {}
        if len(data) > MAX_ACTORS and actor not in data:
            data = dict(sorted(data.items(), key=lambda kv: kv[1].get("_t", 0))[-MAX_ACTORS + 1:])
        mine[key] = ts
        mine["_t"] = ts                       # actor 级时间戳（裁剪用）
        data[actor] = mine
        _save(data)
    return ts


def last_read(actor: str, project: str, item_id: str) -> str:
    """某张卡自己的最后已读时间（没读过 = 空串）。"""
    data = _load()
    return str(((data.get(actor) or {}).get("%s:%s" % (project, item_id))) or "")


def unread_events(actor: str, events_by_item: dict, limit: int = 50) -> list[dict]:
    """挑出 actor 的未读事件。

    events_by_item: {item_key: {"project","id","status","title","events":[{at,actor,kind,payload}]}}
    返回按时间倒序的 [{"project","id","status","title","at","actor","kind","text"}]，最多 limit 条。
    """
    data = _load()
    mine = data.get(actor) or {}
    out = []
    for key, info in events_by_item.items():
        if str(info.get("status") or "") == "closed":
            continue                          # closed 不再显示未读（用户口径）
        since = str(mine.get(key) or "")
        for ev in info.get("events") or []:
            if str(ev.get("kind") or "") not in UNREAD_KINDS:
                continue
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
