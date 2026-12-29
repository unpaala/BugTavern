# -*- coding: utf-8 -*-
"""卡片进入新排序位置时本行与受影响行连续移动。

状态变化或优先级变化后，卡片从原位置移动到新的排序位置；其它被这次排序影响的卡片
也一起移动到各自的新位置。

说明：
 1. 更新接口返回后先记下重建前几何，重建后同一任务
 里不再量布局；新位置按「列表顶端 + 各行高度」推出来，只给可视区上下各多留一屏的行播动画；
 2. 行只动 transform（translateY 回 0），EASE_INOUT，DUR_ROW = 340ms；受影响行同样滑一行高度；
 3. 用户刚改的那张卡落到可视区外 / 压进列标题时列表平滑跟滚（同一缓动、同一时间线，读被跟行动画的 currentTime），
 用户滚轮 / 触摸 / 方向键立即让出控制；
 4. 半路重建（软刷新 / 未读变化 / 连续两次提交）：落点没变的行沿用原起止点与时长，负延迟 + 把 startTime 钉回原
 动画曲线零点，位置 / 速度都接得上（不顿帧、不跳）；跟滚也接着走完；
 5. 「减少动态效果」或切用户（MOTION.suppress）瞬时到位；换筛选 / 换视图 dropRowMotion；
 6. 行列表的 content-visibility 占位高度 = 真实行高 40.17（auto 19.5px 内容盒），离屏行重建不再虚高 / 抖动；
 7. 长列表跟滚只给「起步这一屏 + 慢速起步多滚进来的 1/4 屏」和「被跟的那张卡」播位移动画，
 落点那边等视口飞到跟前动画已走完八九成，中段全速掠过的行不播，以控制同时挂着的动画 / 合成层数量；
 在飞的行一建立动画就加 .row-warm 解开 content-visibility 跳过（避免离屏行动画每帧触发整页布局），
 跟滚结束 / 被接管 / 被新重建顶掉一段时间后撤掉标记；跟滚写 scrollTop 时曲线还没起步就不写，
 不逼出重建那一帧的全量布局。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

UI = os.path.join(ROOT, "adapters", "ui")
APP_JS = os.path.join(UI, "app.js")
STYLE_CSS = os.path.join(UI, "style.css")


def _fn(src, sig, end="\n}\n"):
    a = src.index(sig)
    b = src.index(end, a)
    return src[a:b]


def test_row_move_helpers_present():
    src = open(APP_JS, encoding="utf-8").read()
    for needle in (
        "const DUR_ROW = 340;",
        "const EASE_INOUT_FN = rowEase(.45, .05, .25, 1);",
        "function cancelRowFollow()",
        "function dropRowMotion()",
        "function planRowFollow(prev, top, h, maxScroll)",
        "function inRowWin(win, y)",
        "function startRowFollow(sc, from, to, dur, animEl, base, warm)",
        "function rowSnapshot(box)",
        "function rowModelTop(p, k)",
        "function markRowsBuilt()",
        "function startRowMove(box, prev, opts)",
    ):
        assert needle in src, "缺少行移动动画构件：%s" % needle
    snap = _fn(src, "function rowSnapshot(box)")
    assert "rowMove.settled" in snap and "getBoundingClientRect()" in snap
    assert "rowModelTop(p, k)" in snap and "exact: true" in snap and "exact: false" in snap
    top = _fn(src, "function rowModelTop(p, k)")
    assert "a.cut || 0" in top, "负延迟的接续段按 active time 算进度"
    assert "EASE_INOUT_FN(" in top


def test_render_rows_rebuilds_without_measuring_layout_and_keeps_motion():
    src = open(APP_JS, encoding="utf-8").read()
    rr = _fn(src, "function renderRows(opts)")
    assert "if (opts.fresh) dropRowMotion();" in rr
    assert "const keep = !opts.fresh && (animate || (inFlight && opts.keepMotion !== false));" in rr
    assert "const prev = keep ? rowSnapshot(box) : null;" in rr
    i_build = rr.index('box.innerHTML = state.items.map(rowHTML).join("");')
    i_mark = rr.index("markRowsBuilt();")
    i_move = rr.index("if (keep) startRowMove(box, prev, opts);")
    assert i_build < i_mark < i_move
    mid = rr[i_build:i_move]
    assert "getBoundingClientRect" not in mid and "offsetHeight" not in mid, "重建后同一任务里不再量布局"
    assert "rowMove.plan = null; rowMove.until = 0;" in rr


def test_start_row_move_translates_rows_and_animates_affected_rows():
    src = open(APP_JS, encoding="utf-8").read()
    mv = _fn(src, "function startRowMove(box, prev, opts)")
    assert "const allow = !!prev && motionAllowed();" in mv
    assert "if (animate && opts.follow" in mv
    assert "translateY(${dy}px)" in mv and "translateY(0px)" in mv
    assert "{duration: dur, easing: EASE_INOUT}" in mv
    assert "lo = S - prev.clientH; hi = S + 2 * prev.clientH;" in mv
    assert "if (Math.abs(dy) < 0.5) continue;                         // 没动" in mv
    # 没跟滚时按可视区上下各一屏；跟滚飞行只按「起步慢速区」窗口 + 被跟的那张卡
    assert "if (plan.win ? (!inRowWin(plan.win, to) && k !== plan.followKey) : (to < lo || to > hi)) continue;" in mv
    assert "const c = prev.clientH, T = follow.target, up = T < S, slow = c * 0.25;" in mv
    assert "plan.win = up ? [[S - slow, S + c]] : [[S, S + c + slow]];" in mv
    # 在飞的行加 .row-warm 解开 content-visibility 跳过（c-v:auto 的离屏行动画 tick 每帧解锁 / 回收一次）
    assert 'el.classList.add("row-warm"); f.warmed.push(el);' in src
    assert 'el.classList.remove("row-warm")' in src
    assert "}, 140);" in _fn(src, "function cancelRowFollow()")
    assert 'el.classList.add("row-status-changed")' in mv and 'el.classList.add("row-updated")' in mv
    assert "rowMove.plan = plan;" in mv and "rowMove.until = moved ? now + dur : 0;" in mv
    # 新位置按「列表顶端 + 各行高度」推，不改排序规则
    assert "top.set(k, y); hNew.set(k, h);" in mv and "y += h; sumNew += h;" in mv
    assert "const known = prev.h.get(k);" in mv


def test_continuation_keeps_curve_position_and_velocity():
    src = open(APP_JS, encoding="utf-8").read()
    mv = _fn(src, "function startRowMove(box, prev, opts)")
    assert "const oldPlan = moving ? rowMove.plan : null;" in mv
    assert "if (oa && Math.abs(oa.to - to) < 0.01) {" in mv
    assert "elapsed = Number(om.currentTime) - dl;" in mv, "active time（负延迟段要把已播的加回来）"
    assert "zero = om.startTime + dl;" in mv, "曲线零点 = startTime + delay"
    assert "plan.anim.set(k, {el, from: oa.from, to, dur: oa.dur, cut});" in mv
    assert "{duration: oa.dur, easing: EASE_INOUT, delay: -cut}" in mv
    assert "if (ca && zero != null) ca.startTime = zero + cut;" in mv, "startTime 钉回原曲线，接续帧不丢、不跳"
    # 半路接续的跟滚：没落进可视区就接着把剩下的路走完；用户一动就让出控制
    fl = _fn(src, "function startRowFollow(sc, from, to, dur, animEl, base, warm)")
    assert "const e0 = base > 0 ? EASE_INOUT_FN(base / dur) : 0;" in fl
    assert "p = Math.max(0, Math.min(1, (ct + base) / dur));" in fl
    assert "const next = span > 0.0001 ? from + (to - from) * (e - e0) / span : to;" in fl
    assert "if (p >= 1 || Math.abs(next - last) > 0.01) { sc.scrollTop = next; last = next; }" in fl, \
        "首帧曲线还没起步就别写 scrollTop（写了会在重建那一帧逼出全量布局）"
    assert 'sc.addEventListener("wheel", stop, {passive: true});' in fl
    assert 'sc.addEventListener("touchmove", stop, {passive: true});' in fl
    assert 'window.addEventListener("keydown", onKey);' in fl
    assert 'if (rowMove.plan) rowMove.plan.followKey = "";' in fl
    assert "const contKey = !follow && moving && oldPlan && oldPlan.followKey ? oldPlan.followKey : \"\";" in mv
    assert "startRowFollow(box.parentElement, prev.scrollTop, follow.target, fa ? fa.dur : dur, fa ? fa.el : null, fa ? fa.cut : 0, warm);" in mv


def test_update_paths_reorder_with_follow_and_suppression_hooks():
    src = open(APP_JS, encoding="utf-8").read()
    lb = _fn(src, "async function loadBoard(opts)")
    assert "renderRows({animate, prevItems, prevUnread, follow: opts.follow});" in lb
    assert "refreshUnread();" in lb
    pc = _fn(src, "async function postComment()")
    assert "loadBoard({animate: true, follow: `${project}:${id}`})" in pc
    sd = _fn(src, "async function saveDescription()")
    assert "loadBoard({animate: true, follow: `${d.project}:${d.id}`})" in sd
    assert src.count('if (sig() !== before) renderRows();') >= 2, "未读没变不重建行列表，别打断正在移动的行"
    rs = _fn(src, "function resetListScroll()")
    assert rs.splitlines()[1].strip().startswith("dropRowMotion();") or "dropRowMotion();" in rs[:300]
    cu = src[src.index("function clearUserCaches("):]
    cu = cu[:cu.index("\nfunction ", 10)]
    assert "dropRowMotion();" in cu and "MOTION.suppress++" in cu
    assert "motionAllowed()" in src


def test_rows_intrinsic_size_matches_real_row_height():
    css = open(STYLE_CSS, encoding="utf-8").read()
    assert "#rows .row,#mineRows .row{content-visibility:auto;contain-intrinsic-size:auto 19.5px}" in css, \
        "离屏行占位高度 = 内容盒 19.5px（加内边距 / 边框 = 真实行高 40.17px）；写成 40px 会虚高成 60.67px"
    assert "contain-intrinsic-size:auto 40px" not in css
    assert "#rows .row.row-warm,#mineRows .row.row-warm{content-visibility:visible}" in css, \
        "在飞的行预热：解开 content-visibility 跳过，动画 tick 不再每帧解锁 / 回收"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
