# -*- coding: utf-8 -*-
"""给软件加轻量动效（顶部页签滑块 / 侧栏选中框 / 下拉菜单选中框 /
详情浮层进退与切卡 / 浮窗从点击源展开收回）。

兼顾减少动态效果偏好、快速连续操作及性能，避免顺手引入额外动画。

说明：
 1. 只动 transform / opacity（WAAPI，合成器动画），每帧不跑 JS；
 2. 缓动：滑块 / 选中框 / 详情切卡 EASE_INOUT（先加速再减速）；浮窗展开 EASE_OUT、收回 EASE_IN；
 时长：页签 240ms、列表 / 菜单选中框 200 / 150ms、详情进 200 / 退 160 / 切卡 240ms、浮窗进 240 / 退 180ms；
 3. prefers-reduced-motion: reduce 或切换用户 / 退出登录（MOTION.suppress）→ 一律瞬时完成、不播动画；
 4. 快速连续操作：play 先取消同一元素上一段（从当前位置接着来）；
 5. flipRect 用「基准盒（去掉 transform）→ 目标」绝对关键帧，WAAPI transform 才能盖住内联 transform；
 6. 浮窗没收完 / 展开途中又打开：记下当前实际可视矩形与透明度，取消旧动画后从当前状态续接，
 不回到点击源矩形重来、也不收成 hidden；展开途中按 Esc / 取消：退出首帧的窗体透明度取当前计算值
 （中途关键帧按当前值等比），遮罩透明度也取当前值，几何与合成透明度都从当前帧连续走；
 收回基准用「取消旧动画后现量的当前布局矩形」而不是展开时记下的旧 st.rest —— 展开后描述框自动
 增高 / 缩小 / 手工拉高 / 窗口尺寸变化后，不能按旧高度再缩放一次；
 减少动态效果时直接停在静止原位；
 7. 冷启动首次打开详情：飞虫去掉 will-change / filter（避免被 DirectComposition 挑成 overlay，
 冷启动首次 Present 阻塞约 100ms）；boot 起就在后台用同结构的 1% 不透明度预热层
 以独立合成层滑入并预热 GPU 渲染管线，减少首次打开时的卡顿。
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


def _motion_src():
    src = open(APP_JS, encoding="utf-8").read()
    a = src.index("/* ----------界面动效")
    b = src.index("/* ----------登录 / 切换用户 / 清缓存", a)
    return src[a:b], src


def test_motion_constants_and_helpers():
    blk, _src = _motion_src()
    for needle in (
        'const EASE_INOUT = "cubic-bezier(.45,.05,.25,1)"',
        'const EASE_OUT = "cubic-bezier(.2,.8,.3,1)"',
        'const EASE_IN = "cubic-bezier(.5,0,.75,.25)"',
        "tab: 240, list: 200, menu: 150, detailIn: 200, detailOut: 160, detailSwap: 240",
        "modalIn: 240, modalOut: 180",
        "function motionAllowed()",
        "(prefers-reduced-motion: reduce)",
        "if (MOTION.suppress) return false;",
        "function stopAnim(el)",
        "function play(el, frames, opts, onDone)",
        "el._mo.cancel()",
        "el.animate(frames, opts)",
        "a.finished.then(",
    ):
        assert needle in blk, "动效基础缺失：%s" % needle
    # play 只动 transform / opacity 关键帧
    plays = re.findall(r"play\([^,]+,\s*\[(.*?)\]", blk, re.S)
    assert plays, "应有 play(...) 调用"
    for frames in plays:
        for prop in re.findall(r"\{?\s*([a-zA-Z]+)\s*:", frames):
            if prop in ("transform", "opacity", "offset"):
                continue
            raise AssertionError("关键帧里出现非 transform / opacity 属性：%s" % prop)


def test_flip_rect_uses_base_rect_absolute_keyframes():
    blk, _ = _motion_src()
    fn = blk[blk.index("function flipRect("):blk.index("/* ---- 顶栏页签滑块")]
    assert 'el.style.transform = "none";' in fn and "base = el.getBoundingClientRect();" in fn
    assert 'el.style.transformOrigin = "0 0";' in fn
    assert "translate(${endX + dx}px,${endY + dy}px)" in fn and "translate(${endX}px,${endY}px)" in fn
    assert "scale(${esx * sx},${esy * sy})" in fn


def test_widgets_cover_tabs_lists_menu_detail_modals():
    blk, src = _motion_src()
    for fn in ("function setupTabs()", "function syncTabThumb(animate)", "function frameBefore(box)",
               "function frameList(box, key, from, animating)", "function frameMenu(menu, from, animate)",
               "function modalEnter(el, explicit, fallback)", "function modalExit(el, done)",
               "function finishModalExit(el, fromEnter)", "function detailSwapDir(id, project)",
               "function slideDetailContent(box, old, dir)", "function detailPanelIn()",
               "function detailPanelOut()", "function clickSource(explicit, fallback)"):
        assert fn in blk or fn in src, "缺少动效函数：%s" % fn
    # 页签滑块 / 列表选中框 / 下拉菜单都在各自渲染函数里接上
    assert "syncTabThumb(true)" in src and "setupTabs()" in src
    assert src.count("frameList(box,") >= 2, "项目 / 状态两处列表选中框"
    assert "flipRect(frame, from, DUR.menu, EASE_INOUT)" in blk
    # 减少动态效果偏好写进 CSS：过渡也关
    css = open(STYLE_CSS, encoding="utf-8").read()
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert ".tabs.has-thumb button,.plist.framed .it,.selmenu.framed button,.ownmenu.framed button{transition:none}" in css
    # 切换用户 / 退出清缓存时不播动效
    clear = src[src.index("function clearUserCaches("):]
    clear = clear[:clear.index("\nfunction ", 10)]
    assert "MOTION.suppress++" in clear and "MOTION.suppress--" in clear


def test_detail_direction_follows_list_order():
    _blk, src = _motion_src()
    fn = src[src.index("function detailSwapDir("):src.index("function detailPanelIn()")]
    assert "const rows = [...box.querySelectorAll" in fn
    assert 'return to < from ? "down" : "up";' in fn
    assert "if (to === from) return \"\";" in fn and 'return "fade";' in fn
    slide = src[src.index("function slideDetailContent("):src.index("async function openDetail(")]
    assert 'dir === "fade"' in slide and "dghost" in slide and "line-top" in slide and "line-bottom" in slide
    assert "DUR.detailSwap" in slide
    # 打开详情时先按列表顺序定方向；切卡新内容按方向滑入、旧内容滑出
    od = src[src.index("async function openDetail("):src.index("function closeDetail(")]
    assert "detailSwapDir(id, project)" in od and "slideDetailContent(box, old, dir)" in od


def test_modal_reopen_during_exit_stays_visible():
    blk, _ = _motion_src()
    ent = blk[blk.index("function modalEnter("):blk.index("function finishModalExit(")]
    assert "if (st.exit) finishModalExit(el, true);" not in ent, "收回途中重开不能先收尾成 hidden"
    assert "el.hidden = false;" in ent
    # 取消旧动画前先记下此刻实际的可视矩形 / 透明度，再从当前状态续着长回原位
    for needle in ("liveRect(sheet)", "getComputedStyle(sheet).opacity", "getComputedStyle(el).opacity",
                   "stopAnim(sheet)", "st.exit = null;", "st.done = null;",
                   "el.classList.remove(\"leaving\")",
                   "translate(${start.dx}px,${start.dy}px) scale(${start.sx},${start.sy})",
                   "translate(0px,0px) scale(1,1)", "return;"):
        assert needle in ent, "浮窗快速重开缺少：%s" % needle
    # 减少动态效果：先清掉旧动画 / leaving / 透明度，再在 motionAllowed 处直接返回（停在静止原位）
    gate = ent.index("if (!motionAllowed() || typeof el.animate !== \"function\") return;")
    assert ent.index("stopAnim(sheet)") < gate and ent.index("el.style.opacity = \"\"") < gate
    # 连点 / 展开途中再点：捕获条件覆盖 el._mo / sheet._mo
    assert "el._mo || sheet._mo || st.exit" in ent
    # 续接时没给新点击源就保留原来的收回目标
    assert "if (src || !wasExit || !st.from)" in ent


def test_bug_flier_not_overlay_promoted():
    css = open(STYLE_CSS, encoding="utf-8").read()
    fl = css[css.index(".bug-flier{"):]
    fl = fl[:fl.index("}")]
    assert "will-change" not in fl, "固定层 + will-change 会被 DirectComposition 挑成 overlay，冷启动 Present 卡 ~100ms"
    assert "filter" not in fl, "drop-shadow 滤镜同样会让飞虫走独立 render pass，冷启动首次 Present ~9ms"


def test_detail_prewarm_wired():
    src = open(APP_JS, encoding="utf-8").read()
    fn = src[src.index("function prewarmDetail()"):src.index("function saveDetailScrolls(")]
    for needle in ('id = "detailPrewarm"', 'className = "detail mine"', 'setAttribute("aria-hidden", "true")',
                   'setAttribute("inert", "")', "appendChild(host)", "n.remove()",
                   "tabindex=\"-1\""):
        assert needle in fn, "详情冷启动预热缺少：%s" % needle
    # 只读预热：不调 API、不写 state、不碰真实 #detail
    assert "api(" not in fn and "state." not in fn and '"#detail"' not in fn
    boot = src[src.index("async function boot()"):src.index("/*代码更新提示条")]
    assert "prewarmDetail();" in boot and boot.index("prewarmDetail();") < boot.index("fetchAuthStatus()")
    ea = src[src.index("async function enterApp()"):src.index("async function boot()")]
    assert "prewarmDetail();" not in ea, "预热只做一次（boot 起跑），切用户不用重来"
    css = open(STYLE_CSS, encoding="utf-8").read()
    rule = css[css.index("#detailPrewarm{"):]
    rule = rule[:rule.index("}")]
    assert "opacity:.01" in rule and "pointer-events:none" in rule and "position:absolute" in rule
    assert "host.animate(" in fn


def test_modal_exit_continues_mid_enter_opacity():
    """展开途中按 Esc / 取消：退出首帧的窗体透明度必须用当前计算值，不能固定 1。"""
    blk, _ = _motion_src()
    ex = blk[blk.index("function modalExit("):]
    for needle in ("liveRect(sheet)", "getComputedStyle(sheet).opacity", "getComputedStyle(el).opacity",
                   "sheetOp", "backOp", "opacity: sheetOp, offset: 0", "opacity: sheetOp * 0.5, offset: 0.55",
                   "[{opacity: backOp}, {opacity: 0}]"):
        assert needle in ex, "modalExit 缺少：%s" % needle
    # 先取样（几何 + 两层透明度），再取消 / 换动画
    sample = ex.index("getComputedStyle(sheet).opacity")
    assert sample < ex.index("play(sheet,") and sample < ex.index("stopAnim(sheet)")
    assert ex.index("getComputedStyle(el).opacity") < ex.index("play(el,")
    assert "opacity: 1, offset: 0" not in ex, "退出首帧不能把窗体透明度写死成 1"
    assert "{opacity: 0.5, offset: 0.55}" not in ex, "中途透明度要按当前透明度等比例，不能高于起始值"


def test_modal_exit_remeasures_layout_base():
    """展开后内容变高 / 缩小 / 拉高 / 窗口尺寸变化：退出基准必须是当前布局，不能用旧 st.rest 高度。"""
    blk, _ = _motion_src()
    ex = blk[blk.index("function modalExit("):]
    assert "let rest = st.rest;" not in ex, "不能把展开时记下的旧静止高度当退出基准"
    assert "if (sheet) { stopAnim(sheet); sheet.style.transformOrigin = \"\"; }" in ex
    assert "const rest = sheet ? (liveRect(sheet) || st.rest) : null;" in ex, "取消旧变换后现量当前布局矩形（st.rest 只作兜底）"
    assert "st.rest = rest;" in ex
    # 现量基准必须在取消旧动画之后、算 a0 / 目标矩形 t 之前
    i_stop = ex.index("stopAnim(sheet)")
    i_rest = ex.index("const rest = sheet ?")
    i_a0 = ex.index("const a0 =")
    i_t = ex.index("const t = f")
    assert i_stop < i_rest < i_a0 < i_t
    # a0 与目标 t 都以现量 rest（当前宽度 / 高度）为分母，目标位置用实时 rest 与当前点击源矩形
    assert "sx: cur.width / rest.width, sy: cur.height / rest.height" in ex
    assert "sx: Math.max(0.02, f.width / rest.width), sy: Math.max(0.02, f.height / rest.height)" in ex
    assert "dx: f.left - rest.left, dy: f.top - rest.top" in ex
    # 透明度取样仍在取消旧动画之前
    assert ex.index("getComputedStyle(sheet).opacity") < i_stop
    assert ex.index("getComputedStyle(el).opacity") < i_stop


def test_modal_exit_waits_for_done_before_reset():
    src = open(APP_JS, encoding="utf-8").read()
    settle = src[src.index("function settleDialog(ok)"):src.index("function askText(")]
    assert 'modalExit($("#dialog"), () => {' in settle
    assert '"#dlgListWrap").hidden = true' in settle and '"#dlgOk").hidden = false' in settle
    close_new = src[src.index("function closeNew()"):src.index("/*新建卡片的灵感开关")]
    assert 'modalExit($("#modal"), () => {' in close_new and '$("#form").reset()' in close_new


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
