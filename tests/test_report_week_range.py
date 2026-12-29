# -*- coding: utf-8 -*-
"""周报默认显示本周，可手动选择时间段看统计。

说明：
 1. 每次点进周报（顶部页签，switchView resetFilters）复位为本周：state.weekStart / weekEnd 清空；
 2. 页头两个日期框（#wkStart / #wkEnd）可手动选起止（含首尾），改后带 start / end 重新请求；
 3. 起晚于结束：前端提示并还原当前范围；服务端同样 400；两个日期要么都给要么都不给；
 4. 自定义时页头标「自定义时间段」并出现「本周」按钮；「本周」/ 清空日期回到本周；
 5. 周报内改仓库筛选 / 刷新 / 切语言保留所选时间段（state 保存，不由 resetFilterState 清）。
"""
from __future__ import annotations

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
I18N_JSON = os.path.join(ROOT, "adapters", "ui", "i18n.json")


def _node(fn_src_parts, cases):
    node = shutil.which("node")
    if not node:
        return None
    script = ("\n".join(fn_src_parts) + "\nconst cases = " + json.dumps(cases, ensure_ascii=False) + ";\n"
              + "console.log(JSON.stringify(cases.map(([fn, args]) => weekQuery(...args))));\n")
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True,
                         encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_week_query_pure_with_range():
    src = open(APP_JS, encoding="utf-8").read()
    m = re.search(r"function weekQuery\([^)]*\)\s*\{.*?\n\}\n", src, re.S)
    assert m, "找不到 weekQuery"
    got = _node([m.group(0)], [
        ("weekQuery", ["", "", ""]),
        ("weekQuery", ["WY", "", ""]),
        ("weekQuery", ["", "2026-12-01", "2026-12-15"]),
        ("weekQuery", ["a b", "2026-12-01", "2026-12-15"]),
        ("weekQuery", ["WY", "2026-12-01", ""]),       # 只给一半：不带时间段
    ])
    if got is None:
        return
    assert got == [
        "",
        "?project=WY",
        "?start=2026-12-01&end=2026-12-15",
        "?project=a%20b&start=2026-12-01&end=2026-12-15",
        "?project=WY",
    ], got


def test_ui_wiring_default_this_week_and_controls():
    src = open(APP_JS, encoding="utf-8").read()
    # 每次点顶部页签（resetFilters）复位时间段
    sw = src[src.index("function switchView(view, opts = {})"):src.index("function leaveSettings()")]
    rf = sw[sw.index("if (opts.resetFilters)"):sw.index("state.view = view;")]
    assert "resetFilterState(state)" in rf
    assert 'state.weekStart = ""; state.weekEnd = ""' in rf, "点页签进周报要回默认本周"
    lw = src[src.index("async function loadWeek()"):src.index("/* 侧栏状态计数按当前仓库刷新")]
    assert 'api("/api/week" + weekQuery(state.project, state.weekStart, state.weekEnd))' in lw
    wr = src[src.index("function wireWeekRange(r)"):src.index("async function loadWeek()")]
    for needle in ('id="wkStart"', 'id="wkEnd"', 'id="wkThisWeek"', "wireWeekRange(r)",
                   'state.weekStart = ""; state.weekEnd = ""', 'toast(T("week.rangeErr"), true)',
                   'T("week.custom")', 'T("week.thisWeek")', "seq !== state.weekSeq",
                   'T(custom ? "week.newRange" : "week.new")',
                   'T(custom ? "week.closedRange" : "week.closed")',
                   'T(custom ? "week.closedSectionRange" : "week.closedSection")'):
        assert needle in (lw + wr), "周报时间段控件缺少：%s" % needle
    # resetFilterState 纯函数保持原样（不加键，node 测试 test_view_filters 依赖）
    rf_fn = src[src.index("function resetFilterState(s)"):src.index("async function loadProjects()")]
    assert rf_fn.strip() == "function resetFilterState(s) {\n  s.project = \"\"; s.status = \"\"; s.q = \"\"; s.tag = \"\";\n}", rf_fn
    # 周报内改仓库（state.project 变化）只调 loadWeek，不动时间段
    assert "state.weekStart" not in src[src.index("function resetFilterState(s)"):src.index("async function loadProjects()")]


def test_i18n_keys_present():
    table = json.load(open(I18N_JSON, encoding="utf-8"))
    for key in ("week.thisWeek", "week.custom", "week.rangeLabel", "week.from", "week.to",
                "week.rangeErr", "week.newRange", "week.closedRange", "week.closedSectionRange"):
        for loc in ("zh-CN", "zh-TW", "en"):
            assert table[loc].get(key), (loc, key)


def test_api_week_custom_range_and_validation():
    td = tempfile.mkdtemp(prefix="bt_week_")
    orig_us = None
    try:
        from adapters import web_api
        from adapters.multi_store import MultiStore
        from adapters.user_settings import UserSettings
        from adapters.workspaces import Workspaces
        from adapters import clock as clock_mod
        from core.items.use_case import ItemBoard
        from core.projects.model import Project

        us = UserSettings(os.path.join(td, "settings.json"))
        us.save(user_name="owner")
        ms = MultiStore(Workspaces(os.path.join(td, "workspaces.json")))
        ms.add_project(Project(code="A", name="A"), db_path=os.path.join(td, "projects", "A"))
        ms.add_project(Project(code="B", name="B"), db_path=os.path.join(td, "projects", "B"))
        now = {"t": "2020-01-15T10:00:00"}
        board = ItemBoard(ms, lambda: now["t"])
        board.create("A", "早先的卡", owner="owner")           
        now["t"] = clock_mod.today() + "T10:00:00"
        board.create("A", "本周的卡", owner="owner")           # 今天（必在本周）
        board.create("B", "B 仓本周的卡", owner="owner")       # 今天（B 仓）
        orig_us = web_api.UserSettings
        web_api.UserSettings = lambda: orig_us(os.path.join(td, "settings.json"))
        api = web_api.Api(ms)
        wk_start, wk_end = clock_mod.week_range()

        # 默认本周：日期等于本周范围，只含本周的卡
        code, raw = api.handle("/api/week")
        assert code == 200
        rep = json.loads(raw)
        assert (rep["start"], rep["end"]) == (wk_start, wk_end), rep
        assert sorted(i["title"] for i in rep["new"]) == ["B 仓本周的卡", "本周的卡"], rep["new"]
        # 项目过滤：缺省 / 自定义时间段都只算指定仓库
        code, raw = api.handle("/api/week?project=A")
        assert code == 200
        rep = json.loads(raw)
        assert (rep["start"], rep["end"]) == (wk_start, wk_end)
        assert [i["title"] for i in rep["new"]] == ["本周的卡"], rep["new"]
        code, raw = api.handle("/api/week?start=2020-01-15&end=2020-01-20&project=A")
        assert code == 200 and [i["title"] for i in json.loads(raw)["new"]] == ["早先的卡"]
        code, raw = api.handle("/api/week?start=2020-01-15&end=2020-01-20&project=B")
        assert code == 200 and json.loads(raw)["new"] == []
        # 自定义时间段（含首尾）：只含 2020-01-15 的卡
        code, raw = api.handle("/api/week?start=2020-01-15&end=2020-01-20")
        assert code == 200
        rep = json.loads(raw)
        assert (rep["start"], rep["end"]) == ("2020-01-15", "2020-01-20")
        assert [i["title"] for i in rep["new"]] == ["早先的卡"], rep["new"]
        assert rep["kpi"]["new"] == 1
        # 大范围：三张都算
        code, raw = api.handle("/api/week?start=2020-01-01&end=2099-12-31")
        assert code == 200 and json.loads(raw)["kpi"]["new"] == 3
        # 同日（start == end）合法；闰日合法、非闰年 2 月 29 日非法
        code, raw = api.handle("/api/week?start=2020-01-15&end=2020-01-15")
        assert code == 200 and json.loads(raw)["kpi"]["new"] == 1
        code, raw = api.handle("/api/week?start=2000-02-29&end=2000-02-29")
        assert code == 200 and json.loads(raw)["kpi"]["new"] == 0
        # 参数校验 → 400
        for qs in ("start=2026-12-01", "end=2026-12-05",
                   "start=2026-13-01&end=2026-12-05", "start=2026-12-01&end=not-a-date",
                   "start=2026-12-10&end=2026-12-01",
                   "start=2023-02-29&end=2023-03-01",
                   # 端点校验：严格 YYYY-MM-DD —— 紧凑写法 / 不补零 / ISO 周日期一律 400，不按空统计返回 200
                   "start=20261227&end=20261227",
                   "start=20261227&end=2026-12-27",
                   "start=2020-1-5&end=2020-01-20",
                   "start=2020-W03-1&end=2020-01-20",
                   "start=2020-01-15T00:00:00&end=2020-01-20",
                   "start=%EF%BC%922026-12-27&end=2026-12-27"):
            code, raw = api.handle("/api/week?" + qs)
            assert code == 400, (qs, code, raw)
            assert "error" in json.loads(raw), raw
        # 紧凑写法即使能解析成有效日期，也不能返回 200 空统计
        code, raw = api.handle("/api/week?start=20200115&end=20200115")
        assert code == 400 and "error" in json.loads(raw), (code, raw)
    finally:
        if orig_us is not None:
            web_api.UserSettings = orig_us
        gc.collect()
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
