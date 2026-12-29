# -*- coding: utf-8 -*-
"""总览卡片视图中 closed 卡片的优先级 / 标签等也变灰。

说明：
 1. closed 行内：编号 / 更新时间 / 指派给 /
 优先级（chip）/ 状态（st）/ 类型（kindtag）/ 标签（tag）/ 转移标记（movedtag）统一用
 --closed-ink（与标题同色），去掉 p0–p3 / st-* 彩色色条与标签暖黄底；
 2. 规则放在行内其它样式之后，同权重 / 更高权重覆盖，不影响未闭行；
 3. 对比度对主题底 / 行 hover / 选中行 / 标签底 ≥ 4.5（WCAG AA 正文）。
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

UI = os.path.join(ROOT, "adapters", "ui")
APP_JS = os.path.join(UI, "app.js")
STYLE_CSS = os.path.join(UI, "style.css")


def _luminance(hex_color):
    h = hex_color.lstrip("#")
    rgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a, b):
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _css_var(src, name):
    m = re.search(r"--%s\s*:\s*(#[0-9a-fA-F]{6})" % re.escape(name), src)
    assert m, "--%s 未定义" % name
    return m.group(1)


def test_closed_dim_rules_cover_all_row_columns():
    src = open(STYLE_CSS, encoding="utf-8").read()
    closed = _css_var(src, "closed-ink")
    title = ".row.row-closed .title{color:var(--closed-ink)}"
    assert title in src
    tail = src[src.index(title):]
    for sel in (".row.row-closed .cid,.row.row-closed .upd,.row.row-closed .own{color:var(--closed-ink)}",
                ".row.row-closed .chip,.row.row-closed .st{color:var(--closed-ink);border-left-color:#4a443c}",
                ".row.row-closed .kindtag,.row.row-closed .tag{color:var(--closed-ink);background:#191512;border-color:#312b25}",
                ".row.row-closed .movedtag"):
        assert sel in tail, "closed 行弱化规则缺失：%s" % sel
    # 行渲染里确有这些类（chip / st / kindtag / tag / cid / upd / own）
    app = open(APP_JS, encoding="utf-8").read()
    row = app[app.index("function rowHTML(i)"):app.index("function bindRowClicks(")]
    for cls in ("cid", "title", "kindtag", "tag", "upd", "own", "prioCls(i.priority)", "stCls(i.status)"):
        assert cls in row, "rowHTML 缺列：%s" % cls
    assert 'i.status === "closed" ? " row-closed" : ""' in row
    # 弱化规则必须在原彩色规则（.p0 / .st-blocked / .row .kindtag / .row .tag）之后，才盖得住
    for earlier in (".p0{color:#e58573", ".st-blocked{color:#e2a298", ".row .kindtag{", ".row .tag{"):
        assert src.index(earlier) < src.index(".row.row-closed .chip,.row.row-closed .st{"), earlier
    # 新规则里不再出现彩色值（全是 closed-ink / 中性灰）
    block = src[src.index("/*总览卡片视图里 closed 行不只标题变灰"):]
    assert "#e58573" not in block and "#ffd98a" not in block and "#d6b04a" not in block and "#e2a298" not in block
    assert closed in ("#8d8172",)


def test_closed_dim_contrast_on_rows_and_tags():
    src = open(STYLE_CSS, encoding="utf-8").read()
    closed = _css_var(src, "closed-ink")
    # 页面底 / 卡片 / hover / 选中行 / closed 标签与类型底
    for bg in ("#100c09", "#14100d", "#171310", "#1b1511", "#191512"):
        ratio = _contrast(closed, bg)
        assert ratio >= 4.5, "closed 弱化色 %s 对 %s 只有 %.2f:1" % (closed, bg, ratio)
    # 未闭行的彩色优先级 / 标签规则保持原样
    assert ".p0{color:#e58573" in src and ".row .kindtag{" in src


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
