# -*- coding: utf-8 -*-
"""去掉下拉框里多余的横向滚动条，同时保留长文本与纵向滚动的可用性。

说明：
 1. placeFrame 一律用 getBoundingClientRect 的浮点值定位选中框：宽高 = 选中项自身，位移 = 选中项相对容器
 内容盒原点（扣边框、加自身滚动偏移，含 scrollLeft）；frameList / frameMenu 都走它；
 2. 长文本：菜单项与下拉按钮的当前值可换行（overflow-wrap:anywhere，含不可断长串），选中框跟着变高的选中项走；
 3. 纵向滚动保持原样（菜单仍是 overflow:auto + max-height），不靠 overflow-x:hidden 把问题藏起来；
 4. 选中框跟着容器尺寸走：watchFrame 用 ResizeObserver 盯住每个挂选中框的容器
 （#projects / #statuses / 下拉菜单），尺寸一变就 placeFrame 重新贴住选中项。不重新渲染列表、不刷新页面也跟着变。
 5. 滑动途中缩窗也要对齐：容器尺寸一变，滑动中的选中框直接落到当前选中项（syncFrame：停掉动画 + 重新贴齐），
 之后切换照常重新起滑；容器尺寸没变的通知（刚重渲染、高度在贴齐时已算进去）不打断正在滑的动画。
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


def _fn(src, sig):
    a = src.index(sig)
    b = src.index("\n}\n", a)
    return src[a:b]


def test_place_frame_uses_fractional_rects():
    src = open(APP_JS, encoding="utf-8").read()
    fn = _fn(src, "function placeFrame(box, frame, on)")
    for needle in (
        "const br = box.getBoundingClientRect(), cs = getComputedStyle(box);",
        "const r = on.getBoundingClientRect();",
        "const padLeft = br.left + (parseFloat(cs.borderLeftWidth) || 0);",
        "const padTop = br.top + (parseFloat(cs.borderTopWidth) || 0);",
        'frame.style.left = "0px";',
        'frame.style.right = "";',
        'frame.style.width = r.width + "px";',
        'frame.style.height = r.height + "px";',
        "frame.style.transform = `translate(${r.left - padLeft + box.scrollLeft}px,${r.top - padTop + box.scrollTop}px)`;",
    ):
        assert needle in fn, "placeFrame 缺少：%s" % needle


def test_frame_list_and_menu_use_place_frame_not_offsets():
    src = open(APP_JS, encoding="utf-8").read()
    fl = _fn(src, "function frameList(box, key, from, animating)")
    fm = _fn(src, "function frameMenu(menu, from, animate)")
    assert "placeFrame(box, frame, on);" in fl
    assert "placeFrame(menu, frame, on);" in fm
    for fn in (fl, fm):
        for bad in ("on.offsetWidth", "on.offsetHeight", "on.offsetLeft", "on.offsetTop"):
            assert bad not in fn, "选中框不能用取整的 %s" % bad
    # 动效（选中框滑动）仍接在原位
    assert "flipRect(frame, from, DUR.list, EASE_INOUT)" in fl
    assert "flipRect(frame, from, DUR.menu, EASE_INOUT)" in fm
    # 两个滚动菜单的定位函数仍给菜单设宽度 / 最大高度（纵向可滚）
    assert 'm.style.maxHeight' in src or "maxHeight" in src


def test_selection_frame_follows_container_resize_without_rerender():
    src = open(APP_JS, encoding="utf-8").read()
    wf = _fn(src, "function watchFrame(box)")
    assert "new ResizeObserver(" in wf, "选中框要随容器尺寸变化重新贴合（ResizeObserver）"
    assert "b.hidden" in wf and 'b._frame.style.visibility === "hidden"' in wf
    assert "if (!r.width || !r.height) continue;" in wf, "容器没显示（display:none）时别写 0 尺寸，显示出来再贴"
    # 容器尺寸和上次贴齐时一样（比如刚重渲染、高度已算进去）→ 不打断正在滑的选中框
    assert "if (b._frameBoxW != null && Math.abs(r.width - b._frameBoxW) < 0.01 &&" in wf
    assert "Math.abs(r.height - b._frameBoxH) < 0.01) continue;" in wf
    assert "syncFrame(b);" in wf
    assert 'playState === "running") continue;' not in wf, \
        "不能「动画在跑就跳过、滑完也不再贴」：滑动途中缩窗会留着旧宽度"
    # 尺寸一变：滑动中的选中框直接落到当前选中项（停掉动画 + 重新贴齐），之后切换照常重新起滑
    sy = _fn(src, "function syncFrame(box)")
    assert "stopAnim(f);" in sy and "placeFrame(box, f, on);" in sy
    assert sy.index("stopAnim(f);") < sy.index("placeFrame(box, f, on);")
    assert 'b.querySelector(".it.on") || b.querySelector("button.on")' in wf or 'box.querySelector(".it.on") || box.querySelector("button.on")' in sy
    # placeFrame 记下这次贴齐时容器的边框盒尺寸
    pf = _fn(src, "function placeFrame(box, frame, on)")
    assert "box._frameBoxW = br.width; box._frameBoxH = br.height;" in pf
    assert "frameRO.observe(box);" in wf and "box._frameWatched" in wf, "同一容器只观察一次"
    # 侧栏清单与下拉菜单两处渲染都接上
    fl = _fn(src, "function frameList(box, key, from, animating)")
    fm = _fn(src, "function frameMenu(menu, from, animate)")
    assert "watchFrame(box);" in fl and "watchFrame(menu);" in fm
    # 真实更新（非刷新）：只重新 placeFrame，不重建列表 DOM
    assert "innerHTML" not in wf and "frameList(" not in wf and "innerHTML" not in sy


def test_css_long_text_wraps_and_scroll_menus_stay_auto():
    css = open(STYLE_CSS, encoding="utf-8").read()
    def block(sel):
        i = css.index(sel)
        j = css.index("}", i)
        return css[i:j]
    selmenu = block(".selmenu{")
    ownmenu = block(".ownmenu{")
    assert "overflow:auto" in selmenu and "max-height:240px" in selmenu
    assert "overflow:auto" in ownmenu
    assert "overflow-x" not in selmenu and "overflow-x" not in ownmenu, "不能靠 overflow-x:hidden 藏滚动条"
    assert ".selmenu button{" in css and "overflow-wrap:anywhere" in block(".selmenu button{")
    assert "overflow-wrap:anywhere" in block(".ownmenu button{")
    assert ".selbtn .seltxt{min-width:0;overflow-wrap:anywhere}" in css
    # 样式表结构完好（注释闭合、花括号配平）
    assert css.count("/*") == css.count("*/")
    assert css.count("{") == css.count("}")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
