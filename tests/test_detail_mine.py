# -*- coding: utf-8 -*-
"""指派给当前登录用户且未 closed 的卡片，在卡片详情界面中强调显示。

 金条需跨行间分隔线连续绘制，同时不得侵入相邻普通行、不得破坏选中内框。

说明：
 1. 只强调 owner == 当前登录用户 且 status != "closed" 的卡（未登录 / 用户名不匹配 / 已 closed 不强调）；
 详情与卡片总览（#rows / #mineRows 的 rowHTML）共用 isMyOpenCard 这一个说明；
 2. 详情：头部左侧 3px 琥珀细条（inset，不改布局）+ 自左向右渐淡的暖色底 + 指派给后「我的 / Mine」小徽标；
 3. 总览行：金色左条用独立伪元素固定 left:0 / width:3px / top:0 / bottom:0，连续行同 x 同宽等缝，
 不随选中态 border / padding 或行高变化；配渐淡暖底与「我的 / Mine」小徽标；
 4. 选中态改用非金色中性暖灰整行内框（inset box-shadow，不改 border / padding，不偏移裁切），
 不再占用金色左条；仅选中、仅本人未闭、选中且本人未闭、hover 四态分明；本人未闭的金条 / 暖底 /
 徽标在未选中与选中两态都保留；closed / 别人的行不命中；
 5. 真实浏览器实测（连续 7 行同 x 同宽等缝、滚动 / 重排、详情遮挡、切用户 / 改派 / 关闭重开 /
 筛选 / 三语 / 两缩放，见报告）。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

UI = os.path.join(ROOT, "adapters", "ui")
APP_JS = os.path.join(UI, "app.js")
STYLE_CSS = os.path.join(UI, "style.css")
I18N_JSON = os.path.join(UI, "i18n.json")


def _fn(src, sig):
    a = src.index(sig)
    b = src.index("\n}\n", a)
    return src[a:b]


def test_mine_condition_shared_by_detail_and_rows():
    src = open(APP_JS, encoding="utf-8").read()
    helper = _fn(src, "function isMyOpenCard(i)")
    assert 'return !!(state.userName && i && i.owner === state.userName && i.status !== "closed");' in helper
    render = src[src.index("function renderDetail("):src.index("function toggleSection(")]
    assert "const isMine = isMyOpenCard(d);" in render, "详情与总览共用同一规则"
    assert 'box.classList.toggle("mine", isMine)' in render
    assert 'isMine ? `<span class="minebadge"' in render, "详情只有我的未闭卡才出徽标"
    assert 'T("detail.mineBadge")' in render
    # 徽标紧跟「指派给」之后
    own_pos = render.index('class="dm own"')
    badge_pos = render.index("minebadge")
    assert own_pos < badge_pos and badge_pos - own_pos < 600


def test_row_html_marks_mine_unclosed_cards():
    src = open(APP_JS, encoding="utf-8").read()
    row = _fn(src, "function rowHTML(i)")
    assert "const mine = isMyOpenCard(i);" in row
    assert 'mine ? " row-mine" : ""' in row, "总览行按同一规则打 row-mine"
    assert 'i.status === "closed" ? " row-closed" : ""' in row, "closed 行仍走 row-closed"
    # 「我的」徽标挂在指派给（.own）后；其它列不动
    assert '<span class="own"><span class="ownname">${esc(i.owner || "—")}</span>' in row
    assert 'mine ? `<span class="minebadge" title="${esc(T("detail.mineBadge"))}">${esc(T("detail.mineBadge"))}</span>` : ""' in row
    own_pos = row.index('class="own"')
    assert row.index("minebadge") > own_pos
    # 渲染入口：台账与工作台都用 rowHTML（同一行结构）
    assert 'box.innerHTML = state.items.map(rowHTML).join("");' in src
    assert 'box.innerHTML = state.mine.map(rowHTML).join("");' in src


def test_i18n_badge_keys():
    table = json.load(open(I18N_JSON, encoding="utf-8"))
    assert table["zh-CN"]["detail.mineBadge"] == "我的"
    assert table["zh-TW"]["detail.mineBadge"] == "我的"
    assert table["en"]["detail.mineBadge"] == "Mine"


def test_css_accent_is_subtle_and_theme_colored():
    css = open(STYLE_CSS, encoding="utf-8").read()
    block = css[css.index("/*指派给当前登录用户且未 closed 的卡片，详情头部轻量强调"):]
    block = block[:block.index("/*详情冷启动预热层")]
    # 详情
    assert ".detail.mine .dhead{" in block
    assert "rgba(240,201,78,.085)" in block, "沿用主题琥珀的渐淡暖底"
    assert "box-shadow:inset 3px 0 0 var(--amber)" in block, "左侧细条用 inset，不改变布局"
    assert ".dmeta .minebadge{" in block and "color:#f0c94e" in block and "border:1px solid #6a4a22" in block
    # 总览行：content-visibility:auto 的 paint containment 会把子伪元素裁在 padding box，
    # 金条也伸不进相邻行。本人未闭行放开 paint containment，金条伪元素固定 left:0 / top:0 / bottom:0 /
    # width:3px（止于本行 padding box，不越界）；仅当上一行也是本人未闭行时，本行伪元素 top:-2px
    # 向上盖住前一行下边线并封住分数像素混缝（抗锯齿边缘落在前一行内部）；
    # 首行 / 末行邻接普通行时不扩展，绝不侵入普通行。
    # 不改行高 / border / padding，选中内框不变。 */
    assert ".row{position:relative}" in block
    assert "#rows .row.row-mine,#mineRows .row.row-mine{content-visibility:visible}" in block
    assert '.row.row-mine::before{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;' in block
    assert "background:var(--amber);pointer-events:none;z-index:1" in block
    assert ".row.row-mine + .row.row-mine::before{top:-2px}" in block, "只在两条本人未闭行之间向上叠 2px 封缝"
    assert ".row.row-mine{background:linear-gradient(90deg,rgba(240,201,78,.085)" in block
    assert ".row.row-mine:hover{background:linear-gradient(90deg,rgba(240,201,78,.13)" in block
    # 选中态：非金色中性暖灰整行内框，不占金条，不改 border / padding；本人未闭暖底 + 徽标两态保留
    assert ".row.on{" in block and "box-shadow:inset 0 0 0 1px #6f6253" in block
    assert "border-left:0" in block and "padding-left:16px" in block, "选中不改布局、无横向偏移"
    assert ".row.on:hover{" in block and "background:#281f17" in block
    assert ".row.row-mine.on{background:linear-gradient(90deg,rgba(240,201,78,.085)" in block, \
        "选中且我的未闭：保留暖底 / 金条 / 徽标，仅叠加中性内框"
    assert ".row.row-mine.on:hover{background:linear-gradient(90deg,rgba(240,201,78,.13)" in block, \
        "选中且我的未闭 hover 仍稍亮且保留内框"
    assert ".row .minebadge{flex:none;" in block and "color:#f0c94e" in block and "border:1px solid #6a4a22" in block
    assert ".row .own{display:flex;align-items:center;gap:4px;min-width:0}" in block
    assert ".row .own .ownname{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}" in block
    # 没有别的卡（非 mine）也吃到这些样式：规则全部挂在 .detail.mine / .row.row-mine / .row.on 下
    for line in block.splitlines():
        s = line.strip()
        if s.startswith(".detail") and "mine" not in s.split("{")[0]:
            raise AssertionError("非 mine 范围的选择器：%s" % s)
        if s.startswith(".row") and "mine" not in s.split("{")[0] and ".row.on" not in s.split("{")[0] \
                and not s.startswith(".row .own") and not s.startswith(".row .minebadge") \
                and s != ".row{position:relative}":
            raise AssertionError("总览行无关范围的选择器：%s" % s)
    # 行高不被徽标撑高： 的 content-visibility 固定行高仍按 19.5px 内容盒
    assert ".row .minebadge{" in block and "line-height:14px" in block
    # 徽标对比度
    def lum(c):
        h = c.lstrip("#")
        rgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
        lin = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    la, lb = sorted((lum("#f0c94e"), lum("#241b0d")), reverse=True)
    assert (la + 0.05) / (lb + 0.05) >= 4.5


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
