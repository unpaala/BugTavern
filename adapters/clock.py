# -*- coding: utf-8 -*-
"""☆外部：时钟。core 只接受 now() 字符串，不自己取时间。"""
from __future__ import annotations

import datetime as _dt


def now() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def today() -> str:
    return _dt.date.today().isoformat()


def week_range(day: str | None = None, back: int = 0) -> tuple[str, str]:
    """返回 (周一, 周日)；back=1 表示上周。"""
    d = _dt.date.fromisoformat(day) if day else _dt.date.today()
    monday = d - _dt.timedelta(days=d.weekday() + 7 * back)
    return monday.isoformat(), (monday + _dt.timedelta(days=6)).isoformat()
