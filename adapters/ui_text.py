# -*- coding: utf-8 -*-
"""☆外部：界面文案取词 —— 读三语键表 `adapters/ui/i18n.json`，给桌面壳用
（窗口标题 / 托盘菜单 / 选文件过滤器 / 壳自己报的错）。

台账 #85（2026-12-21 用户定）：界面文案只有这一张键表；网页界面由 `adapters/ui/i18n.js`
读同一个文件，Python 侧（gui.py / tray.py）经这里取。占位符写法与 JS 侧一致：
`{name}` 直接填、`{names:list}` 把「、」连接的清单按语言重排；值是 {one, other} 时按 `n` 分单复数。
支持哪些语言、缺省、回落这些规则在 core/locales.py。
"""
from __future__ import annotations

import json
import os
import re
import threading

from core.locales import DEFAULT_LOCALE, normalize_locale

TABLE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "i18n.json")
_PLACEHOLDER = re.compile(r"\{(\w+)(?::(\w+))?\}")
_ESCAPED = re.compile(r"\{\{(\w+)\}\}")
_ESCAPED_BACK = re.compile("\u0001(\\w+)\u0002")
_LIST_SEP = {"zh-CN": "、", "zh-TW": "、", "en": ", "}
_lock = threading.Lock()
_cache: dict[str, tuple[tuple[int, int], dict]] = {}


def table(path: str = TABLE_PATH) -> dict:
    """键表 {语言: {键: 文案}}；文件没改（mtime / 大小）就用上次读的。
    读不到 / 不是 JSON → {}：文案回落成键名，但程序照常起。"""
    try:
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    with _lock:
        hit = _cache.get(path)
    if hit is not None and hit[0] == sig:
        return hit[1]
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    with _lock:
        _cache[path] = (sig, data)
    return data


def _format(tpl: str, locale: str, params: dict) -> str:
    def sub(m):
        name, spec = m.group(1), m.group(2)
        if name not in params:
            return m.group(0)
        val = params[name]
        if val is None:
            return ""
        if spec == "list":
            parts = [x for x in str(val).split("、") if x]
            return _LIST_SEP.get(locale, ", ").join(parts) if parts else str(val)
        return str(val)
    # 要原样显示花括号时写两道 {{code}} → {code}（与 i18n.js 同一套写法）
    out = _ESCAPED.sub("\u0001\\1\u0002", tpl)
    out = _PLACEHOLDER.sub(sub, out)
    return _ESCAPED_BACK.sub("{\\1}", out)


def text(locale, key: str, **params) -> str:
    """取一句界面文案：这种语言没写 → 回落简体 → 再没有就原样给键名（看得见是哪条没写）。"""
    code = normalize_locale(locale)
    data = table()
    val = (data.get(code) or {}).get(key)
    if isinstance(val, dict):                       # {one, other}：英文分单复数
        val = val.get("one" if params.get("n") == 1 else "other")
    if val is None:
        val = (data.get(DEFAULT_LOCALE) or {}).get(key)
    if val is None:
        return key
    return _format(str(val), code, params)


def product_title(locale) -> str:
    """窗口标题 / 托盘提示：`BugTavern · 虫子酒馆`（前缀 BugTavern 三种语言都一样 ——
    gui.py 按它找窗口、判单实例，别改顺序）。"""
    return text(locale, "product.title")
