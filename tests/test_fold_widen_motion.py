# -*- coding: utf-8 -*-
"""详情加宽双向动画 + 全应用展开条统一双向展开 / 收起。

说明：
 1. 详情头部「↔」只切 .wide 样式（不重绘内容）：读当前实际宽度 → 取消旧动画 → 切目标 → 从当前宽度
 WAAPI 动画 width 到切换后实测目标宽（受 max-width 限制），EASE_INOUT 220ms，fill both；
 快速连点从当前宽度直接反向接续，不跳回；
 2. 通用 setCollapseOpen：.foldsec 的 .foldbody 与详情头 .dmore 展开 / 收起都从当前高度 / 透明度 /
 padding / margin / border-top 接续到目标，EASE_INOUT 200ms，fill both；收尾清 inline 交还自然布局
 （动态内容不被固定高度裁切）；收 / 开真正到 0 / 自然高，不残留 padding；
 3. 详情三块（update / timeline / desc）折叠 / 展开 / 最大化 / 还原：只给有变化的卡片动画 flex-grow
 （folding 期间卡身仍显示，min-height 兜住卡头），其它打开卡片按原 flex 权重补位；相邻 splitter
 同步高度 / 透明度收放；折叠前保存卡内滚动、展开还原；
 4. 减少动态效果（prefers-reduced-motion: reduce）或切换用户（MOTION.suppress）瞬时完成；
 只改显示样式，不重绘、不重置表单、不动焦点；旧列表 / 浮窗动效保持不变。
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
UI = os.path.join(ROOT, "adapters", "ui")
APP_JS = os.path.join(UI, "app.js")
STYLE_CSS = os.path.join(UI, "style.css")
INDEX_HTML = os.path.join(UI, "index.html")


def _src():
    return open(APP_JS, encoding="utf-8").read()


def _fn(src, sig, end="\n}\n"):
    a = src.index(sig)
    b = src.index(end, a)
    return src[a:b]


def test_durations_and_easing_reuse_existing_motion():
    src = _src()
    assert "const DUR_FOLD = 200, DUR_WIDE = 220;" in src
    for needle in ('const EASE_INOUT = "cubic-bezier(.45,.05,.25,1)"',
                   "function motionAllowed()", "if (MOTION.suppress) return false;",
                   "(prefers-reduced-motion: reduce)"):
        assert needle in src
    # 旧 动效常量一个没改
    assert 'const DUR = {tab: 240, list: 200, menu: 150, detailIn: 200, detailOut: 160, detailSwap: 240,' in src
    assert "modalIn: 240, modalOut: 180};" in src


def test_detail_widen_is_bidirectional_and_continuous():
    src = _src()
    fn = _fn(src, "function toggleDetailWide(force)")
    assert "const curW = box.getBoundingClientRect().width;" in fn
    assert "stopDetailWidth(box);" in fn
    assert "state.detailWide = want;" in fn and "applyDetailWideUi(box, want);" in fn
    assert "const targetW = box.getBoundingClientRect().width;" in fn
    assert '{width: curW + "px"}, {width: targetW + "px"}' in fn
    assert "{duration: DUR_WIDE, easing: EASE_INOUT, fill: \"both\"}" in fn
    assert "if (!motionAllowed() || typeof box.animate !== \"function\") return;" in fn
    assert "if (box._wmo !== a) return;" in fn and "box._wmo = null;" in fn
    # 只切样式不重绘：点击入口只调 toggleDetailWide；renderDetail 不再手写 class/title
    render = src[src.index("function renderDetail("):src.index("function toggleSection(")]
    assert "wideBtn.onclick = () => toggleDetailWide();" in render
    assert "state.detailWide = !state.detailWide;" not in render
    assert "applyDetailWideUi(box, !!state.detailWide)" in render
    # 卡切换带状态重置时若旧宽度动画方向不一致要取消，避免旧动画盖住新状态
    assert "if (box._wmo && box.classList.contains(\"wide\") !== !!state.detailWide) stopDetailWidth(box);" in render


def test_unified_collapse_helper_handles_dynamic_height_and_reverse():
    src = _src()
    fn = _fn(src, "function setCollapseOpen(el, open, animate)")
    for needle in (
        "const cur = curVisible ? collapseProps(el) : {h: 0, op: 0, pt: 0, pb: 0, mt: 0, bt: 0};",
        "stopCollapseMo(el);", "clearCollapseInline(el);", "el._cOpen = open;",
        "el.hidden = false;", "tgt = collapseProps(el);",
        "tgt = {h: 0, op: 0, pt: 0, pb: 0, mt: 0, bt: 0};",
        "if (!animate || !motionAllowed() || typeof el.animate !== \"function\" || same)",
        "{duration: DUR_FOLD, easing: EASE_INOUT, fill: \"both\"}",
        "if (el._cmo === a) finishCollapseEl(el, open);",
    ):
        assert needle in fn, "展开条统一动画缺失：%s" % needle
    for prop in ("height", "opacity", "paddingTop", "paddingBottom", "marginTop", "borderTopWidth"):
        assert prop + ": cur." in fn and prop + ": tgt." in fn, "收放需走完 %s，避免末尾跳变" % prop
    fin = _fn(src, "function finishCollapseEl(el, open)")
    assert "stopCollapseMo(el);" in fin and "clearCollapseInline(el);" in fin
    assert "el.hidden = !open;" in fin and "el._cOpen = !!open;" in fin
    assert "el.style.height = \"\";" in _fn(src, "function clearCollapseInline(el)")
    # 快速反向读当前状态再取消旧动画
    assert fn.index("const cur =") < fn.index("stopCollapseMo(el)") < fn.index("const same")
    # foldsec 绑定与弹窗复位走统一入口；dmore 也接上
    assert "head.onclick = () => setFoldSection(sec, !body._cOpen, true);" in src
    assert 'document.querySelectorAll("#projForm .foldsec[data-fold]").forEach(sec => setFoldSection(sec, false, false));' in src
    assert "if (more) setCollapseOpen(more, state.dinfoOpen, true);" in src
    assert "if (more) more.hidden = !state.dinfoOpen;" not in src


def test_detail_sections_animate_flex_with_scroll_and_splitters():
    src = _src()
    fn = _fn(src, "function setDetailFoldState(nextMap, animate)")
    for needle in (
        "clearResizeStyles();",
        "saveDetailScrolls(card)", "card._foldScroll = st.scrolls;", "restoreCardScroll(card);",
        "const animOn = !!animate && motionAllowed() && typeof cards[0].animate === \"function\";",
        "card.classList.add(\"folding\");", "card.style.minHeight = minH + \"px\";",
        "[{flexGrow: String(fromG)}, {flexGrow: String(toG)}]",
        "{duration: DUR_FOLD, easing: EASE_INOUT, fill: \"both\"}",
        "card.classList.remove(\"folding\");", "card.style.minHeight = \"\";",
        "cb._foldMo", "sp._foldMo", "sp.hidden = !o.show;",
    ):
        assert needle in fn, "详情折叠动画缺失：%s" % needle
    # 反向：先读当前 flex-grow / 透明度 / 折叠状态，再取消旧动画、切目标态
    assert fn.index("getComputedStyle(card).flexGrow") < fn.index("stopCardFold(card)") < fn.index("card.classList.toggle(\"collapsed\", toCollapsed)")
    # 折叠前保存滚动、展开时还原
    assert "if (toCollapsed && !st.wasCollapsed) card._foldScroll = st.scrolls;" in fn
    assert "if (!toCollapsed) restoreCardScroll(card);" in fn
    # toggleSection / toggleMaximize 走同一状态入口
    ts = _fn(src, "function toggleSection(sec)")
    assert "setDetailFoldState(next, true);" in ts and "state.maxSec = null;" in ts
    tm = _fn(src, "function toggleMaximize(sec)")
    assert "setDetailFoldState(next, true);" in tm
    # 清缓存 / 切用户时收尾为瞬时
    cu = src[src.index("function clearUserCaches("):]
    cu = cu[:cu.index("\nfunction ", 10)]
    assert "settleAllFoldMotion();" in cu and "stopDetailWidth($(\"#detail\"));" in cu
    assert "MOTION.suppress++" in cu


def test_folding_css_keeps_body_visible_and_clamped_to_header():
    css = open(STYLE_CSS, encoding="utf-8").read()
    for rule in (
        ".card.folding > .cb{display:block}",
        ".card.folding > .cb.tlcb{display:flex}",
        ".detail .card.folding > .cb{display:block}",
        ".detail .card.folding > .cb.tlcb{display:flex}",
        ".detail .card.collapsed.folding{flex:0 0 0px}",
    ):
        assert rule in css, "缺少折叠中间态样式：%s" % rule
    # 旧的折叠隐藏规则保留（终态不变）
    assert ".card.collapsed > .cb{display:none}" in css
    assert ".detail .card.collapsed > .cb,\n.detail .card.collapsed > .cb.tlcb{display:none}" in css
    # 减少动态效果时折叠箭头 / 更多信息箭头也不转（新展开条沿用偏好）
    # .foldsec .fold 原规则具体度 0,2，媒体查询必须同等具体度覆盖
    assert ".foldsec .fold,.fold,.dmore-btn{transition:none}" in css
    rule_at = css.index(".foldsec .fold,.fold,.dmore-btn{transition:none}")
    media_at = css.rfind("@media (prefers-reduced-motion: reduce){", 0, rule_at)
    assert media_at > 0, "减少动态效果规则必须在媒体查询内"
    assert rule_at > css.index(".foldsec .fold{"), "媒体查询规则需写在原 .foldsec .fold 规则之后才能覆盖"


def test_update_grid_columns_follow_actual_width_not_wide_class():
    """ 不能随 .wide 在加宽动画开头瞬间切 4 列，也不能靠隐藏溢出掩盖。"""
    css = open(STYLE_CSS, encoding="utf-8").read()
    assert ".detail.wide .upgrid" not in css, "禁止 .wide 瞬间切四列（窄面板 430px 会挤压 / 裁切 / 横向滚动）"
    assert ".detail .card[data-sec=\"update\"] .upgrid{grid-template-columns:repeat(auto-fit,minmax(172px,1fr))}" in css
    # 172px 下限：窄态 430px（含 15px 纵向滚动条时内容 ~364px）仍稳 2 列、宽态 860px 稳 4 列；
    # 同时字段 .cb 仍保持 overflow:auto，不靠隐藏溢出掩盖
    assert ".detail .card > .cb{flex:1 1 auto;min-height:0;overflow:auto}" in css
    assert ".upgrid .upv{flex:1;min-width:0;display:block}" in css


def test_inventory_covers_all_expand_bars():
    html = open(INDEX_HTML, encoding="utf-8").read()
    # 全应用 6 个静态 foldsec：设置 3（用户管理 / 模板 / 管理员日志）+ 新建仓库 1 + 仓库设置 2
    assert html.count('class="foldsec') == 6
    labels = re.findall(r'<div class="foldsec[^"]*"[^>]*>\s*<button[^>]*class="foldhead"[^>]*>\s*<span[^>]*>([^<]*)</span>', html)
    assert len(labels) == 6, labels
    # 新建卡片弹窗本身没有展开条（inventory 实测 0），其余展开条在详情动态 DOM / 设置 / 弹窗里
    new_modal = html[html.index('<div id="modal"'):html.index('<!-- 新建仓库')]
    assert "foldsec" not in new_modal and "foldbody" not in new_modal
    src = _src()
    for fn in ("function setCollapseOpen(", "function setFoldSection(", "function setDetailFoldState(",
               "function toggleDetailWide(", "function toggleSection(", "function toggleMaximize("):
        assert fn in src


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
