# -*- coding: utf-8 -*-
"""切换视图时的筛选复位与周报仓库筛选。

 顶部页签「台账 / 工作台 / 周报」切换视图时，筛选复位为「全部仓库 / 全部状态」；
 周报跟随左侧仓库筛选（切到周报先回全部仓库，在周报内改仓库筛选立即生效）。

app.js 里的 resetFilterState / weekQuery 是纯函数：从源码抠出来交给 node 实测；
另外直接调 /api/week 验证后端按 project 过滤（UI 传的就是这个参数）。
没装 node 时跳过 JS 实测（不拖累纯 Python 环境）。
"""
import gc
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")


def _run_node(*cases):
    """cases: (fn_name, arg) -> [result, ...]。没装 node 返回 None。"""
    src = open(APP_JS, encoding="utf-8").read()
    parts = []
    for fn in ("resetFilterState", "weekQuery"):
        m = re.search(r"function %s\([^)]*\)\s*\{.*?\n\}\n" % fn, src, re.S)
        assert m, "app.js 里找不到 %s 函数" % fn
        parts.append(m.group(0))
    node = shutil.which("node")
    if not node:
        return None
    script = (
        "\n".join(parts)
        + "\nconst cases = " + json.dumps(cases, ensure_ascii=False) + ";\n"
        + "const fns = {resetFilterState, weekQuery};\n"
        + "console.log(JSON.stringify(cases.map(([fn, arg]) => {\n"
        + "  if (fn === 'resetFilterState') {\n"
        + "    const s = Object.assign({}, arg); resetFilterState(s); return s;\n"
        + "  }\n"
        + "  return fns[fn](arg);\n"
        + "})));\n"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True,
                         text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_top_tab_switch_resets_all_filters():
    got = _run_node(("resetFilterState", {
        "project": "WY", "status": "open", "q": "崩溃", "tag": "导出", "keep": 1}))
    if got is None:
        return
    (s,) = got
    assert s == {"project": "", "status": "", "q": "", "tag": "", "keep": 1}, s


def test_week_query_carries_project_filter():
    got = _run_node(
        ("weekQuery", ""),
        ("weekQuery", "WY"),
        ("weekQuery", "a b"),
        ("weekQuery", "雾隐谷"),
    )
    if got is None:
        return
    empty, wy, spaced, cn = got
    assert empty == ""
    assert wy == "?project=WY"
    assert spaced == "?project=a%20b"
    assert cn == "?project=" + "%E9%9B%BE%E9%9A%90%E8%B0%B7"


def test_ui_wiring_for_both_cards():
    src = open(APP_JS, encoding="utf-8").read()
    # 顶部页签按钮带 resetFilters；switchView 复位并同步侧栏
    assert "switchView(b.dataset.view, {resetFilters: true})" in src
    assert "if (opts.resetFilters)" in src and "resetFilterState(state)" in src
    assert "refreshStatusCounts()" in src
    # 周报请求带 project；左侧仓库点击在周报里会重算
    # 周报请求同时带可选时间段（state.weekStart / state.weekEnd）
    assert 'api("/api/week" + weekQuery(state.project, state.weekStart, state.weekEnd))' in src
    assert re.search(r'if \(state\.view === "mine"\) loadMine\(\);[^\n]*\n\s*'
                     r'else if \(state\.view === "week"\) loadWeek\(\);', src)


def test_api_week_filters_by_project():
    """后端 /api/week?project= 只返回所选仓库的数据（没传 = 全部仓库）。"""
    from adapters import web_api
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    with tempfile.TemporaryDirectory() as td:
        # 接口需要登录身份（本机记住的用户名）；仓库创建人是成员 + 管理员
        UserSettings(os.path.join(td, "settings.json")).save(user_name="owner")
        ms = MultiStore(Workspaces(os.path.join(td, "workspaces.json")))
        for code in ("A", "B"):
            ms.add_project(Project(code=code, name=code),
                           db_path=os.path.join(td, "projects", code))
        board = ItemBoard(ms, lambda: "2026-12-19T10:00:00")
        board.create("A", "甲仓库的卡", owner="owner")
        board.create("B", "乙仓库的卡", owner="owner")

        orig = web_api.UserSettings
        web_api.UserSettings = lambda: orig(os.path.join(td, "settings.json"))
        try:
            api = web_api.Api(ms)
            q = "start=2000-01-01&end=2099-12-31&as_of=2099-12-31"

            code, raw = api.handle("/api/week?" + q + "&project=A")
            assert code == 200
            rep_a = json.loads(raw)
            assert rep_a["project"] == "A"
            assert [i["title"] for i in rep_a["new"]] == ["甲仓库的卡"]
            assert rep_a["kpi"]["new"] == 1

            code, raw = api.handle("/api/week?" + q)
            rep_all = json.loads(raw)
            assert sorted(i["title"] for i in rep_all["new"]) == sorted(["甲仓库的卡", "乙仓库的卡"])
        finally:
            web_api.UserSettings = orig
            ms._cache.clear()
            gc.collect()


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    if not shutil.which("node"):
        print("（没装 node，JS 实测部分已跳过）")
    print("全部通过")
