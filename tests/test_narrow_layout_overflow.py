# -*- coding: utf-8 -*-
"""窄窗口下整页与台账列表不横向滚动。

 390×760、480×800 及中间宽度下整页不得横向滚动，顶栏与台账列表不得横向越界；
 最小响应式布局解决，不整体裁切 / 不隐藏滚动条 / 不删除功能；操作可用、长内容可读、
 垂直滚动正常；三语与普通 / 宽模式详情；900 / 1400 桌面布局不变。

验证：源码 CSS / HTML 检查 +（有 node + Edge 时）真实 WebUI 布局 / 交互实测，全部隔离临时数据。
"""
from __future__ import annotations

import gc
import io
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                               # noqa: E402
from _ui_layout_common import (edge_path, make_base_fixture,     # noqa: E402
                               run_ui_driver)
from core.projects.model import Project                           # noqa: E402

UI = os.path.join(ROOT, "adapters", "ui")
INDEX_HTML = os.path.join(UI, "index.html")
STYLE_CSS = os.path.join(UI, "style.css")
DRIVER = os.path.join(HERE, "_ui_narrow_driver.js")

LOCALES = ["zh-CN", "zh-TW", "en"]
WIDTHS = [(1400, 900), (900, 700), (840, 760), (700, 760), (560, 800), (480, 800), (390, 760)]
DESKTOP_WIDTHS = {900, 1400}

LONG_PROJECT = "芯片系统测试与验证平台项目"
TAG_CJK = "性能基准与内存占用分析"
TAG_LONG = "超长标签名称用于验证窄窗口换行显示测试项"
TAG_EN_LONG = "LongTagNameForNarrow"
LONG_TITLE = ("超长标题用于验证窄窗口下标题读得清不截断" * 4)[:120]
LONG_TOKEN = "LongUnbrokenTokenWithoutAnySpaces" + "X" * 80
LONG_OWNER = "很长的负责人姓名用于布局测试"
LONG_COMMENT = ("进展：长路径 C:/Users/example/AppData/Local/Programs/BugTavern/adapters/ui/style.css "
                "以及 " + "Z" * 110 + " 结束")


def _responsive_css():
    css = io.open(STYLE_CSS, encoding="utf-8").read()
    idx = css.find("/* ---------- 窄窗口与响应式布局")
    assert idx > 0, "找不到响应式样式段"
    start = css.rfind("/*", 0, idx)
    block = re.sub(r"/\*.*?\*/", "", css[start:], flags=re.S)
    return css, block


def test_css_uses_responsive_layout_not_hidden_overflow_or_removed_controls():
    css, block = _responsive_css()
    assert css.count("{") == css.count("}")
    assert css.count("/*") == css.count("*/")
    # 新响应式段不能用 overflow-x:hidden / 隐藏滚动条 / 整体裁切来“解决”越界
    assert "overflow-x:hidden" not in block and "overflow-x: hidden" not in block
    assert "scrollbar-width:none" not in block and "::-webkit-scrollbar{display:none}" not in block
    # 顶栏换行 + 搜索/新建成组 + 窄列表堆叠 + 侧栏让宽 + 详情 / 表单兼容
    for needle in (
        ".top-actions{", "flex-wrap:wrap", ".top-actions{flex:1 1 100%",
        ".colhead{display:none}",
        'grid-template-areas:"cid cid own" "title title title" "tags tags tags" "status prio upd"',
        ".row .title{grid-area:title;display:block;white-space:normal",
        ".row .tags{grid-area:tags;flex-wrap:wrap;overflow:visible;white-space:normal",
        ".detail{max-width:100%}",
        ".dmeta{flex-wrap:wrap;overflow:visible}",
        "@media (max-width: 840px)", "@media (max-width: 520px)",
        "grid-template-columns:120px minmax(0,1fr) 0",
        "minmax(min(172px,100%),1fr)",
    ):
        assert needle in block, "响应式段缺少：%s" % needle
    # 桌面原有列宽 / 布局规则仍在（900 / 1400 不变）
    assert "grid-template-columns:190px minmax(0,1fr) 0" in css
    assert "grid-template-columns:168px minmax(0,1fr) 0" in css
    assert "grid-template-columns:150px minmax(0,1fr) 76px 62px 120px 138px 90px" in css

    html = io.open(INDEX_HTML, encoding="utf-8").read()
    header = html[html.index('<header class="top">'):html.index("</header>")]
    for keep in ('id="q"', 'id="newBtn"', 'data-view="board"', 'data-view="mine"',
                 'data-view="week"', 'class="top-actions"'):
        assert keep in header, "顶栏控件 / 分组成组缺失：%s" % keep
    assert "hidden" not in re.search(r'<button id="newBtn"[^>]*>', header).group(0)
    assert 'id="settingsBtn"' in html and 'id="projects"' in html and 'id="statuses"' in html


def _make_fixture():
    ms, board = make_base_fixture()
    with ms.actor_scope("alice"):
        ms.add_user(LONG_OWNER)
        ms.add_project(Project(code=LONG_PROJECT, name=LONG_PROJECT), creator="alice")
        for p in ("Demo", LONG_PROJECT):
            ms.add_tag(p, "回归测试", "回归")
            ms.add_tag(p, TAG_CJK, "性能")
            ms.add_tag(p, TAG_LONG, "窄窗口长标签换行")
            ms.add_tag(p, TAG_EN_LONG, "长英文标签")
            ms.add_tag(p, "UI", "界面")
            ms.add_member(p, LONG_OWNER)
        titles = [LONG_TITLE, LONG_TOKEN, "普通标题一", "普通标题二", "关闭的卡片",
                  "进行中的卡片", "阻塞的卡片", "又一张普通卡片", "另一张普通卡片",
                  "长标签卡片", "再一张普通卡片", "最后一张普通卡片"]
        for p in ("Demo", LONG_PROJECT):
            for i, t in enumerate(titles):
                tags = ["回归测试", TAG_CJK, TAG_LONG, TAG_EN_LONG, "UI"]
                if i == 9:
                    tags = [TAG_LONG, TAG_EN_LONG]
                owner = LONG_OWNER if i == 4 else "alice"
                c = board.create(p, t, kind="Bug" if i % 2 else "Add", actor="alice",
                                 owner=owner, description="窄窗口长内容布局", tags=tags)
                if i == 1:
                    board.update(c.id, actor="alice", project=p, priority="P1")
                    board.comment(c.id, LONG_COMMENT, actor="alice", project=p)
                if i == 2:
                    board.update(c.id, actor="alice", project=p, status="closed")
                if i == 3:
                    board.update(c.id, actor="alice", project=p, priority="P2")
    return ms, board


def _check_board_view(v, loc):
    label = v["label"]
    w = v["vp"]["w"]
    vw = v["vp"]["w"]
    # 整页无横向滚动（且窄窗口没有把顶栏换行变成整页纵向滚动）
    doc = v["doc"]
    assert doc["sw"] <= doc["cw"], "%s 整页横向滚动：%s" % (label, doc)
    assert doc["maxScrollX"] == 0, "%s 整页还能横向滚：%d" % (label, doc["maxScrollX"])
    assert doc["bodySW"] <= doc["bodyCW"], "%s body 横向越界：%s" % (label, doc)
    if w <= 840:
        assert doc["sh"] <= doc["ch"] + 1, "%s 整页被顶栏撑出纵向滚动：%s" % (label, doc)

    # 顶栏：不横向越界、控件都还在且没被压扁
    top = v["top"]
    assert top, label
    assert top["sw"] <= top["cw"], "%s 顶栏横向溢出：%s" % (label, top)
    assert top["bad"] == [], "%s 顶栏元素越界：%s" % (label, top["bad"][:5])
    for key in ("brand", "tabs", "q", "newBtn"):
        r = top[key]
        assert r and r["width"] > 0 and r["height"] > 0, (label, key, r)
        assert r["left"] >= -1 and r["right"] <= vw + 1, (label, key, r)
    assert top["q"]["width"] >= 90, (label, top["q"])
    assert 24 <= top["q"]["height"] <= 40, (label, top["q"])
    assert top["newBtn"]["height"] <= 40 and top["newBtn"]["width"] >= 35, (label, top["newBtn"])
    assert top["newText"].strip(), (label, top["newText"])
    if w <= 840:
        # 搜索 / 新建成组换到独立一行（窄到一行放不下时不允许横向挤压）
        assert top["q"]["top"] >= top["brand"]["bottom"] - 2 or top["q"]["top"] >= top["tabs"]["bottom"] - 2, (
            label, top["q"], top["brand"], top["tabs"])
        assert abs(top["q"]["top"] - top["newBtn"]["top"]) <= 4, (label, top["q"], top["newBtn"])
        assert top["height"] <= 100, (label, top["height"])
    else:
        # 桌面：品牌 / 页签 / 搜索 / 新建同在一行
        assert top["height"] <= 62, (label, top["height"])
        assert top["q"]["top"] < top["brand"]["bottom"], (label, top["q"], top["brand"])
        assert top["newBtn"]["top"] < top["q"]["bottom"], (label, top["newBtn"], top["q"])

    # 侧栏：可收窄但不横向溢出；仓库 / 状态 / 设置入口还在
    side = v["side"]
    assert side and side["sw"] <= side["cw"], "%s 侧栏横向溢出：%s" % (label, side)
    assert side["maxSL"] == 0, (label, side["maxSL"])
    assert side["bad"] == [], "%s 侧栏元素越界：%s" % (label, side["bad"][:5])
    sb = side["settingsBtn"]
    assert sb and sb["width"] > 0 and sb["height"] > 0, (label, sb)
    assert sb["left"] >= side["left"] - 1 and sb["right"] <= side["right"] + 1, (label, sb, side)
    assert sb["bottom"] <= v["vp"]["h"] + 1, (label, sb, v["vp"])
    assert side["addProj"]["right"] <= side["right"] + 1, (label, side["addProj"])
    assert side["projectCount"] >= 3 and side["statusCount"] >= 5, (label, side)
    if w <= 520:
        assert side["width"] <= 130, (label, side["width"])
    if 840 >= w >= 560:
        assert abs(side["width"] - 168) <= 3, (label, side["width"])

    # 内容区 / 列表 / 筛选 / 底部条：全部无横向滚动
    content = v["content"]
    assert content and content["sw"] <= content["cw"], "%s 内容区横向滚动：%s" % (label, content)
    assert content["maxSL"] == 0, (label, content["maxSL"])
    assert content["v"]["canScroll"] is True, (label, content["v"])
    fb = v["filterbar"]
    assert fb["sw"] <= fb["cw"] + 1, (label, fb)
    foot = v["foot"]
    assert foot["sw"] <= foot["cw"], (label, foot)
    rows = v["rows"]
    assert rows and rows["sw"] <= rows["cw"], "%s 列表横向滚动：%s" % (label, rows)
    assert rows["count"] == 24, (label, rows["count"])
    assert rows["kidBad"] == [], "%s 行内元素越出行边界：%s" % (label, rows["kidBad"][:5])
    assert v["bad"] == [], "%s 有元素越出视口：%s" % (label, v["bad"][:5])
    if v.get("tagbar") and not v["tagbar"].get("hidden", True):
        assert v["tagbar"]["sw"] <= v["tagbar"]["cw"] + 1, (label, v["tagbar"])

    # 长标题 / 长标签内容完整、桌面与窄窗口各自可读
    assert LONG_TITLE in rows["titles"], label
    assert LONG_TOKEN in rows["titles"], label
    assert rows["titleLong"], label
    long_ok = [t for t in rows["titleLong"] if t["len"] >= 40]
    assert long_ok, (label, rows["titleLong"][:2])
    if w <= 840:
        assert v["colhead"]["display"] == "none", (label, v["colhead"])
        assert rows["title0WhiteSpace"] == "normal", (label, rows["title0WhiteSpace"])
        assert rows["title0Overflow"] == "visible", (label, rows["title0Overflow"])
        for t in long_ok:
            assert t["whiteSpace"] == "normal" and t["overflow"] == "visible", (label, t)
            assert t["overflowWrap"] in ("anywhere", "break-word"), (label, t)
            assert t["lines"] >= 2, (label, t)
            assert t["sw"] <= t["cw"] + 1, (label, t)
            assert t["right"] <= t["rowRight"] + 1, (label, t)
        assert rows["multiLine"] >= 2, (label, rows["multiLine"])
        assert rows["tagBad"] == [], "%s 窄窗口标签越界 / 被截断：%s" % (label, rows["tagBad"][:5])
        # 贴到最大 20 字的长标签完整保留、在行内换行不被裁切
        long_tags = [x for x in rows["tagChecks"] if x["text"] in (TAG_LONG, TAG_EN_LONG)]
        assert long_tags, (label, "列表里没有长标签")
        for x in long_tags:
            assert x["bad"] is False, (label, x)
            assert x["whiteSpace"] == "normal", (label, x)
            assert x["overflow"] != "hidden", (label, x)
            assert x["right"] <= x["rowRight"] + 1, (label, x)
    else:
        # 桌面布局不变：七列网格、标题单行省略、行高 40 左右、列头可见
        assert v["colhead"]["display"] != "none", (label, v["colhead"])
        assert len([x for x in rows["row0Cols"].split(" ") if x]) == 7, (label, rows["row0Cols"])
        assert rows["title0WhiteSpace"] == "nowrap", (label, rows["title0WhiteSpace"])
        assert rows["row0"]["height"] <= 60, (label, rows["row0"])
        assert rows["multiLine"] == 0, (label, rows["multiLine"])
        assert abs(side["width"] - (190 if w == 1400 else 168)) <= 4, (label, side["width"])
        if w == 1400:
            assert 205 <= top["q"]["width"] <= 235, (label, top["q"])
        if w == 900:
            assert 165 <= top["q"]["width"] <= 195, (label, top["q"])


def _check_detail(m, loc, w, wide):
    label = m["label"]
    d = m["detail"]
    vw = m["vp"]["w"]
    assert d["hidden"] is False, (label, d)
    assert d["wide"] is wide, (label, d["wide"])
    assert d["left"] >= -1 and d["right"] <= vw + 1, "%s 详情超出视口：%s" % (label, d)
    assert d["width"] <= vw + 1, (label, d)
    assert d["sw"] <= d["cw"] + 1, "%s 详情横向滚动：%s" % (label, d)
    assert m["doc"]["sw"] <= m["doc"]["cw"], "%s 打开详情后整页横向滚动：%s" % (label, m["doc"])
    assert m["doc"]["sh"] <= m["doc"]["ch"] + 1, (label, m["doc"])
    assert m["bad"] == [], "%s 详情内元素越出详情 / 视口：%s" % (label, m["bad"][:6])
    assert m["scrollerBad"] == [], "%s 详情容器横向滚动：%s" % (label, m["scrollerBad"])
    # 窄普通模式不再向左溢出：宽度吃满视口且从 0 开始
    if not wide and w == 390:
        assert d["left"] >= -1 and d["width"] >= w - 2, (label, d)
    # 头部：元信息换行，更新时间 / 更多信息按钮可见且在详情内
    assert m["dmeta"] and m["dmeta"]["wrap"] == "wrap", (label, m["dmeta"])
    for key in ("dmore", "upd", "dwide"):
        r = m[key]
        assert r, (label, key)
        assert r["left"] >= d["left"] - 1 and r["right"] <= d["right"] + 1, (label, key, r, d)
        assert r["width"] > 0 and r["height"] > 0, (label, key, r)
    assert m["title"]["right"] <= d["right"] + 1, (label, m["title"], d)
    # 卡片 / 更新表单 / 时间线 / 描述：都不横向滚动；更新表单已展开
    cards = {c["sec"]: c for c in m["cards"]}
    assert set(cards) >= {"update", "timeline", "desc"}, (label, cards)
    assert cards["update"]["collapsed"] is False, (label, cards["update"])
    for sec in ("update", "timeline", "desc"):
        c = cards[sec]
        assert c["sw"] <= c["cw"] + 1, (label, sec, c)
        assert c["cbSw"] <= c["cbCw"] + 1, (label, sec, c)
    assert cards["update"]["gridSw"] <= cards["update"]["gridCw"] + 1, (label, cards["update"])
    # 日期占位完整落在更新表单内，不越界不裁切
    due = m["due"]
    if due and due["visible"]:
        assert due["right"] <= due["cbRight"] + 1, (label, due)
        assert due["sw"] <= due["cw"] + 1, (label, due)
        assert due["left"] >= d["left"] - 1, (label, due)
    # 时间线换行不横滚、 时间线容器不横滚
    tl = m["tl"]
    assert tl, label
    assert tl["sw"] <= tl["cw"], "%s 时间线横向滚动：%s" % (label, tl)
    assert tl["maxSL"] == 0, (label, tl["maxSL"])
    assert tl["bad"] == [], "%s 时间线内元素越界：%s" % (label, tl["bad"])
    assert tl["cmtWrap"] == "anywhere", (label, tl["cmtWrap"])
    assert tl["cmtText"], (label, tl)


def test_real_browser_narrow_layout_no_horizontal_overflow_and_controls_work():
    if not shutil.which("node") or not edge_path():
        print("（没装 node 或 Edge，UI 浏览器实测跳过）")
        return
    with isolated_env(data_dir=True, repo_root=True) as root:
        ms, board = _make_fixture()
        try:
            extra = None
            shot_dir = os.environ.get("BT_SHOT_DIR")
            if shot_dir:
                extra = {"BT_SHOT_DIR": shot_dir,
                         "BT_SHOT_PREFIX": os.environ.get("BT_SHOT_PREFIX", "after")}
            got = run_ui_driver("narrow", ms, root, driver=DRIVER, extra_env=extra, timeout=240)
        finally:
            try:
                ms._cache.clear()
            except Exception:                         # noqa: BLE001
                pass
            gc.collect()

    assert [L["locale"] for L in got["locales"]] == LOCALES, [L["locale"] for L in got["locales"]]
    expected_labels = ["board-%s-%dx%d" % (loc, w, h) for loc in LOCALES for w, h in WIDTHS]

    for L in got["locales"]:
        loc = L["locale"]
        board_views = [v for v in L["views"] if v["label"].startswith("board-")]
        want = ["board-%s-%dx%d" % (loc, w, h) for w, h in WIDTHS]
        assert [v["label"] for v in board_views[:len(want)]] == want, [v["label"] for v in board_views]
        for v in board_views:
            _check_board_view(v, loc)
        assert len(board_views) >= len(want)

        ix = L["interactions"]
        # 切换仓库（长仓库名）+ 标签条可见长标签换行可读
        ps = ix["projectSwitch"]
        assert ps["tagbarVisible"] is True and LONG_PROJECT in ps["filterText"], ps
        assert ps["contentSw"] <= ps["contentCw"] and ps["content"]["maxSL"] == 0, ps
        assert ps["tagBad"] == [], ps["tagBad"]
        assert ps["rowCount"] == 12, ps["rowCount"]
        texts = [t["text"] for t in ps["tags"]]
        assert any(TAG_LONG[:8] in t for t in texts) and any(TAG_EN_LONG in t for t in texts), texts
        for t in ps["tags"]:
            assert t["right"] <= ps["content"]["right"] + 1 and t["left"] >= ps["content"]["left"] - 1, t
            assert t["sw"] <= t["cw"] + 2, t
            if len(t["text"]) >= 15:
                assert t["whiteSpace"] == "normal" and t["overflow"] != "hidden", t
                assert t["height"] > 30, ("长标签没有换行而是被挤/裁：", t)

        # 标签筛选
        tf = ix["tagFilter"]
        assert tf["longTagText"], tf
        assert tf["longTagText"].split()[0][:8] in tf["filterText"], tf
        assert tf["rowCount"] >= 1, tf
        assert tf["contentSw"] <= tf["contentCw"] and tf["fbSw"] <= tf["fbCw"] + 1, tf
        assert tf["docSw"] <= tf["docCw"], tf

        # 状态筛选
        sf = ix["statusFilter"]
        assert "Closed" in sf["filterText"], sf
        assert sf["rowCount"] == 2 and all(s == "Closed" for s in sf["statuses"]), sf
        assert sf["contentSw"] <= sf["contentCw"] and sf["docSw"] <= sf["docCw"], sf

        # 搜索：有效词命中、超长无空格词也不横向溢出
        se = ix["search"]
        assert se["query"] == "LongUnbroken" and "LongUnbroken" in se["filterText"], se
        assert se["rowCount"] == 2 and se["emptyHidden"] is True, se
        assert se["contentSw"] <= se["contentCw"] and se["fbSw"] <= se["fbCw"] + 1, se
        assert se["docSw"] <= se["docCw"] and se["qRect"]["left"] >= -1 and se["qRect"]["right"] <= 391, se
        sl = ix["searchLong"]
        assert sl["rowCount"] == 0 and sl["fbSw"] <= sl["fbCw"] + 1, sl
        assert sl["contentSw"] <= sl["contentCw"] and sl["docSw"] <= sl["docCw"], sl

        # 新建卡片弹窗
        nm = ix["newModal"]
        assert nm["hidden"] is False, nm
        assert nm["sheet"]["left"] >= -1 and nm["sheet"]["right"] <= 391, nm["sheet"]
        assert nm["sheet"]["sw"] <= nm["sheet"]["cw"] + 1 and nm["sheet"]["maxSL"] == 0, nm["sheet"]
        assert nm["bad"] == [], nm["bad"]
        assert nm["titleInput"]["width"] >= 120 and nm["titleInput"]["height"] >= 24, nm
        assert nm["submit"]["right"] <= nm["sheet"]["right"] + 1, nm
        assert nm["doc"]["sw"] <= nm["doc"]["cw"], nm
        assert ix["newModalClosed"] is True

        # 设置页（390）：不横向溢出，切换用户 / 退出 / 用户名保存等控件可用
        st = ix["settings"]
        assert st["settings"]["sw"] <= st["settings"]["cw"] + 1, st["settings"]
        assert st["settings"]["maxSL"] == 0, st["settings"]
        assert st["bad"] == [], st["bad"]
        assert st["doc"]["sw"] <= st["doc"]["cw"], st["doc"]
        for key in ("switchUser", "logout", "userName", "saveUserName", "settingsBtn"):
            r = st[key]
            assert r and r["visible"] and r["width"] > 0 and r["height"] > 0, (key, r)
            assert r["left"] >= -1 and r["right"] <= 391, (key, r)
        assert st["switchUser"]["right"] <= st["settings"]["right"] + 1, st["switchUser"]

        # 列表条目点击打开详情：390 / 480 × 普通 / 宽模式
        assert ix["rowIndex"] >= 0
        _check_detail(ix["detail390"], loc, 390, False)
        _check_detail(ix["detail390Wide"], loc, 390, True)
        _check_detail(ix["detail480"], loc, 480, False)
        _check_detail(ix["detail480Wide"], loc, 480, True)

        # 垂直滚动正常，底部条仍可见
        vs = ix["verticalScroll"]
        assert vs["canScroll"] is True and vs["after"] > vs["before"] > -1, vs
        assert vs["after"] > 100, vs
        assert vs["footVisible"] is True, vs

        if loc == "zh-CN":
            nm4 = ix["newModal480"]
            assert nm4["hidden"] is False and nm4["sheet"]["right"] <= 481, nm4
            assert nm4["sheet"]["sw"] <= nm4["sheet"]["cw"] + 1 and nm4["bad"] == [], nm4
            st4 = ix["settings480"]
            assert st4["settings"]["sw"] <= st4["settings"]["cw"] + 1 and st4["bad"] == [], st4
            assert st4["doc"]["sw"] <= st4["doc"]["cw"], st4["doc"]

    # 便于时留证（设置 BT_SHOT_DIR / BT_SHOT_PREFIX 时由驱动写 PNG）
    if got.get("shots"):
        print("截图：" + "；".join(got["shots"]))
    assert sorted(expected_labels) == sorted(
        v["label"] for L in got["locales"] for v in L["views"] if v["label"].startswith("board-")
        and not v["label"].endswith("-interact"))


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
