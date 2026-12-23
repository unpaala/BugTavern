# -*- coding: utf-8 -*-
"""界面语言的口径（纯规则，不碰 IO）：支持哪几种语言、缺省是哪种、不认识的值怎么回落。

台账 #85（2026-12-21 用户定）：软件设置提供 简体中文 / 繁體中文 / English 三种界面语言，
首版默认简体中文；旧配置和异常值都要安全回落。这里只认语言码 ——
存盘在 adapters/user_settings.py，文案键表在 adapters/ui/i18n.json。
"""
from __future__ import annotations

LOCALES = ("zh-CN", "zh-TW", "en")
DEFAULT_LOCALE = "zh-CN"

# 读配置时认得的写法（语言子标签，已转小写、下划线换成连字符）→ 规范码。
# 只做「认得出就归一」；长的排前面，zh-tw 不能被泛写的 zh 抢先。认不出一律回缺省。
_ALIASES = (
    ("zh-hant", "zh-TW"), ("zh-hk", "zh-TW"), ("zh-mo", "zh-TW"), ("zh-tw", "zh-TW"),
    ("zh-hans", DEFAULT_LOCALE), ("zh-sg", DEFAULT_LOCALE), ("zh-cn", DEFAULT_LOCALE),
    ("zh", DEFAULT_LOCALE),
    ("en", "en"),
)


def _tag(raw) -> str:
    """语言码的宽松写法：去首尾空白、下划线当连字符、不分大小写；不是字符串 = 空。"""
    if not isinstance(raw, str):
        return ""
    return raw.strip().replace("_", "-").lower()


def normalize_locale(raw) -> str:
    """读配置用（宽容）：认得出的写法归一成规范码；空的 / 类型不对 / 不认识 → 缺省。永不抛错。"""
    tag = _tag(raw)
    if not tag:
        return DEFAULT_LOCALE
    for prefix, code in _ALIASES:
        if tag == prefix or tag.startswith(prefix + "-"):
            return code
    return DEFAULT_LOCALE


def check_locale(raw) -> str:
    """存配置用（严格）：只收三个规范码（大小写 / 下划线不计）；None / 空 = 恢复缺省；
    别的抛 ValueError（调用方别写盘）。"""
    if raw is None:
        return DEFAULT_LOCALE
    tag = _tag(raw)
    if not tag and isinstance(raw, str):
        return DEFAULT_LOCALE
    for code in LOCALES:
        if tag == code.lower():
            return code
    raise ValueError("不支持的语言：%s（可选：zh-CN / zh-TW / en）" % str(raw).strip()[:40])
