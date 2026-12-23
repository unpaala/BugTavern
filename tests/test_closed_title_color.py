# -*- coding: utf-8 -*-
"""台账 #82（2026-12-20 用户）：closed 卡片标题文字改为灰色（暖调褐灰）。

卡片总览（台账）里 closed 行的标题置灰；周报「本周已结束」同理。
这里做静态断言 + 对比度实测，保证：
  1. 只有 closed 行拿到 row-closed / wk-closed，其它状态不受影响；
  2. 颜色走 CSS 变量 --closed-ink，规则在 .row.unread 之后（避免被覆盖）；
  3. 对主题底色（#100c09）、卡片、hover、选中行对比度都 ≥ 4.5（WCAG AA 正文）；
  4. 明显比正常标题 --ink 暗。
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


def test_board_row_marks_only_closed():
    src = open(APP_JS, encoding="utf-8").read()
    assert 'i.status === "closed" ? " row-closed" : ""' in src, "卡片总览行未按 closed 打标记"
    assert 'i.status === "closed" ? " wk-closed" : ""' in src, "周报行未按 closed 打标记"


def test_css_rule_and_order():
    src = open(STYLE_CSS, encoding="utf-8").read()
    assert ".row.row-closed .title{color:var(--closed-ink)}" in src
    assert ".wk-row.wk-closed .t{color:var(--closed-ink)}" in src
    unread = src.index(".row.unread .title{color:var(--ink)}")
    closed = src.index(".row.row-closed .title{color:var(--closed-ink)}")
    assert closed > unread, "closed 规则须放在 unread 之后，同权重时才不会被覆盖"


def test_closed_ink_contrast_and_distinct_from_ink():
    src = open(STYLE_CSS, encoding="utf-8").read()
    closed = _css_var(src, "closed-ink")
    ink = _css_var(src, "ink")
    # 主题深底：页面底 / 卡片 / 行 hover / 选中行（含左侧高亮底）/ 旧选中底
    for bg in ("#100c09", "#14100d", "#171310", "#1b1511", "#221910"):
        ratio = _contrast(closed, bg)
        assert ratio >= 4.5, "closed 标题色 %s 对 %s 只有 %.2f:1，低于 AA 4.5" % (closed, bg, ratio)
    # 比正常标题明显暗（一眼能区分），但本身仍是低饱和暖灰
    assert _contrast(ink, "#100c09") - _contrast(closed, "#100c09") >= 6.0


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
