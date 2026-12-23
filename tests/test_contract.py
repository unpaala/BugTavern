# -*- coding: utf-8 -*-
"""契约测试：守「内外分离」+ 状态机 + 报告口径。纯标准库，不碰真库。"""
from __future__ import annotations

import ast
import dataclasses
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from core.items.model import EDITABLE, Event, Item, format_item_id, norm_item_id   # noqa: E402
from core.items.states import InvalidTransition, TERMINAL                # noqa: E402
from core.items.use_case import ItemBoard                               # noqa: E402
from core.projects.use_case import ProjectBook                          # noqa: E402
from core.reports.use_case import Reporter                              # noqa: E402

FORBIDDEN = {"sqlite3", "requests", "httpx", "subprocess", "socket", "urllib", "http",
             "adapters", "tkinter", "webview", "json"}


class FakeRepo:
    """内存实现：证明 core 不依赖具体存储。

    编号按项目从 #1 起，所以内部用 (project, id) 做键。
    """

    def __init__(self):
        self.items: dict[tuple[str, str], Item] = {}
        self.evs: dict[tuple[str, str], list[Event]] = {}
        self.seq: dict[str, int] = {}
        self.projs: dict[str, object] = {}

    def next_id(self, project):
        self.seq[project] = self.seq.get(project, 0) + 1
        return format_item_id(self.seq[project])

    def _find(self, item_id, project=None):
        if project is not None:
            return (project, item_id)
        for key in self.items:
            if key[1] == item_id:
                return key
        return None

    def save(self, item):
        self.items[(item.project, item.id)] = item

    def update(self, item):
        self.items[(item.project, item.id)] = item

    def get(self, item_id, project=None):
        key = self._find(item_id, project)
        return self.items.get(key) if key else None

    def query(self, project=None, kind=None, statuses=None, owner=None, text=None, limit=None):
        out = list(self.items.values())
        if project:
            out = [i for i in out if i.project == project]
        if kind:
            out = [i for i in out if i.kind == kind]
        if statuses:
            out = [i for i in out if i.status in statuses]
        if owner:
            out = [i for i in out if i.owner == owner]
        if text:
            out = [i for i in out if text in i.title]
        return out

    def add_event(self, item_id, event, project=None):
        key = self._find(item_id, project)
        if key is None:
            raise KeyError(item_id)
        self.evs.setdefault(key, []).append(event)

    def events(self, item_id, project=None):
        key = self._find(item_id, project)
        return list(self.evs.get(key, [])) if key else []

    def projects(self):
        return []

    # 项目仓储（内存版）
    def add_project(self, p, db_path=None):
        self.projs[p.code] = p

    def get_project(self, code):
        return self.projs.get(code)

    def list_projects(self):
        return list(self.projs.values())

    def rename_project(self, code, name):
        p = self.projs.get(code)
        if p is not None:
            self.projs[code] = dataclasses.replace(p, name=name)

    def remove_project(self, code):
        self.projs.pop(code, None)


def clock_at(ts):
    return lambda: ts


# ---------- 1. core 不 import 外部世界 ----------
def test_core_has_no_io_imports():
    bad = []
    for dirpath, _, files in os.walk(os.path.join(ROOT, "core")):
        for f in files:
            if not f.endswith(".py"):
                continue
            path = os.path.join(dirpath, f)
            tree = ast.parse(open(path, encoding="utf-8").read(), path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                else:
                    continue
                for n in names:
                    if n.split(".")[0] in FORBIDDEN:
                        bad.append("%s: %s" % (os.path.relpath(path, ROOT), n))
    assert not bad, "core 里出现了外部依赖：" + "; ".join(bad)


def test_core_does_not_open_files():
    for dirpath, _, files in os.walk(os.path.join(ROOT, "core")):
        for f in files:
            if not f.endswith(".py"):
                continue
            path = os.path.join(dirpath, f)
            src = open(path, encoding="utf-8").read()
            for node in ast.walk(ast.parse(src, path)):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "open":
                    raise AssertionError("core 里不许 open()：%s" % path)


# ---------- 2. 用例只吃接口 ----------
def test_create_and_query_with_fake_repo():
    repo = FakeRepo()
    board = ItemBoard(repo, clock_at("2026-11-30T09:00:00"))
    it = board.create("WY", "夜巡记录导出偶发缺页", priority="P1", owner="我")
    assert it.id == "#1" and it.status == "new", it.id
    got = board.board(project="WY")
    assert len(got) == 1 and isinstance(got[0], Item), "接口要返回模型，不是 dict"
    assert board.stats("WY")["open"] == 1


def test_item_id_restarts_per_project():
    """2026-12-03 用户：编号按项目从 #1 起，跨项目可以重号。"""
    repo = FakeRepo()
    board = ItemBoard(repo, clock_at("2026-12-03T09:00:00"))
    a = board.create("雾隐谷", "A", owner="我")
    b = board.create("雾隐谷", "B", owner="我")
    c = board.create("月影工坊", "C", owner="我")
    assert (a.id, b.id, c.id) == ("#1", "#2", "#1"), (a.id, b.id, c.id)
    assert board.show("#1", project="雾隐谷")[0].title == "A"
    assert board.show("#1", project="月影工坊")[0].title == "C"


def test_norm_item_id_forms():
    assert norm_item_id("12") == norm_item_id("#12") == norm_item_id("BT-12") == "#12"
    assert norm_item_id("bt7") == "#7"
    assert norm_item_id("BT-WY-001") == "BT-WY-001"      # 老编号原样兼容
    for bad in ("", "abc", "#x12"):
        try:
            norm_item_id(bad)
        except ValueError:
            continue
        raise AssertionError("应该拒绝：%r" % bad)
    assert format_item_id(3) == "#3"


def test_repository_protocol_shape():
    repo = FakeRepo()
    for m in ("next_id", "save", "update", "get", "query", "add_event", "events"):
        assert callable(getattr(repo, m)), "仓储缺 %s" % m


# ---------- 3. 状态机 ----------
def test_illegal_transition_rejected():
    board = ItemBoard(FakeRepo(), clock_at("2026-11-30T09:00:00"))
    it = board.create("WY", "x", owner="我")
    board.move(it.id, "blocked")
    try:
        board.move(it.id, "new")             # Blocked 不能直接回 Open
    except InvalidTransition as e:
        assert "可去" in str(e)
    else:
        raise AssertionError("blocked → new 应该被拒绝")


def test_four_state_flow():
    """2026-11-30 状态精简为 4 个：Open / In Progress / Blocked / Closed。"""
    board = ItemBoard(FakeRepo(), clock_at("2026-11-30T09:00:00"))
    it = board.create("WY", "x", owner="我")
    board.move(it.id, "in_progress")
    board.move(it.id, "blocked")
    board.move(it.id, "in_progress")
    ok = board.move(it.id, "closed", note="回归 3 轮通过")
    assert ok.status == "closed" and ok.closed_at


def test_terminal_sets_closed_at_and_reopen():
    board = ItemBoard(FakeRepo(), clock_at("2026-11-30T09:00:00"))
    it = board.create("WY", "x", owner="我")
    done = board.move(it.id, "closed", note="需求取消")
    assert done.closed_at and done.status in TERMINAL
    back = board.move(it.id, "new", note="又要做了")
    assert back.status == "new" and back.closed_at == ""


# ---------- 4. 字段校验 ----------
def test_field_validation():
    board = ItemBoard(FakeRepo(), clock_at("2026-11-30T09:00:00"))
    it = board.create("WY", "x", owner="我")
    for bad in ({"priority": "P9"}, {"severity": "S9"}, {"nope": 1}):
        try:
            board.update(it.id, **bad)
        except ValueError:
            continue
        raise AssertionError("应该拒绝：%r" % bad)


def test_project_rules():
    """2026-12-01 用户 2 / 5：项目只要名字（中文英文都行），别名可选。"""
    pb = ProjectBook(FakeRepo(), clock_at("2026-12-01T09:00:00"))
    p = pb.add("雾隐谷 试炼场", alias="wy")
    assert p.code == p.name == "雾隐谷 试炼场" and p.alias == "wy"
    assert pb.resolve("wy").code == p.code           # 别名找得到
    assert pb.resolve("雾隐谷 试炼场") is not None
    assert pb.rename("wy", "雾隐谷 夜巡试炼").name == "雾隐谷 夜巡试炼"
    try:
        pb.add("bad/name", )
    except ValueError:
        pass
    else:
        raise AssertionError("名字里带路径分隔符应拒绝")
    try:
        pb.add("另一个", alias="wy")                  # 别名撞车
    except ValueError:
        pass
    else:
        raise AssertionError("别名重复应拒绝")


def test_project_ensure_creates_missing():
    """2026-12-02 回归：建卡时项目还没登记 → ensure 自动建（原先这里 500 / Failed to fetch）。"""
    pb = ProjectBook(FakeRepo(), clock_at("2026-12-02T09:00:00"))
    p = pb.ensure("雾隐谷")
    assert p.code == "雾隐谷" and pb.ensure("雾隐谷").code == "雾隐谷"


def test_severity_removed():
    """2026-12-02 用户：去掉严重度，只留优先级；旧数据字段不再接受 / 暴露。"""
    assert "severity" not in EDITABLE
    board = ItemBoard(FakeRepo(), clock_at("2026-12-02T09:00:00"))
    try:
        board.create("WY", "x", severity="S2", owner="我")
    except ValueError:
        pass
    else:
        raise AssertionError("severity 已经被去掉，应该拒绝")


def test_description_is_single_text_field():
    """2026-12-02 用户：环境 / 复现 / 期望 / 实际合并成 description；模块改用 tags。"""
    board = ItemBoard(FakeRepo(), clock_at("2026-12-02T09:00:00"))
    it = board.create("WY", "x", description="环境：Win11\n复现：点导出\n期望：完整", owner="我")
    assert it.description.startswith("环境：Win11")
    for legacy in ({"area": "导出"}, {"env": "Win11"}, {"repro": "点导出"},
                   {"expected": "完整"}, {"actual": "少一行"}):
        try:
            board.update(it.id, **legacy)
        except ValueError:
            continue
        raise AssertionError("旧字段已合并，应该拒绝：%r" % legacy)


def test_custom_card_kind_is_allowed():
    """2026-12-03 用户：卡片类型是项目自己的清单，core 不再写死 bug/task。"""
    board = ItemBoard(FakeRepo(), clock_at("2026-12-03T09:00:00"))
    it = board.create("WY", "x", kind="Feature", owner="我")
    assert it.kind == "Feature"
    assert board.update(it.id, project="WY", kind="Story").kind == "Story"


def test_journal_combines_fields_and_note():
    """更新 = 状态 / 字段 / 进展一起提交；changes 里记下改了什么。"""
    repo = FakeRepo()
    board = ItemBoard(repo, clock_at("2026-12-03T10:00:00"))
    it = board.create("WY", "x", priority="P1", tags=("a",), kind="Bug", owner="我")
    ev = board.journal(it.id, project="WY", actor="agent:owl", text="开始处理",
                       status="in_progress", priority="P0", kind="Feature",
                       tags=("a", "b"), owner="我")
    new = repo.get(it.id, "WY")
    assert new.status == "in_progress" and new.priority == "P0"
    assert new.kind == "Feature" and new.tags == ("a", "b") and new.owner == "我"
    ch = ev.payload["changes"]
    assert ch["status"] == ["new", "in_progress"]
    assert ch["priority"] == ["P1", "P0"]
    assert ch["tags"] == [["a"], ["a", "b"]]
    assert "status" in [e.kind for e in repo.events(it.id, "WY")]   # 报告仍能统计

    ev2 = board.journal(it.id, project="WY", priority="P2")          # 只改字段、不写进展
    assert ev2.payload["text"] == "" and ev2.payload["changes"]["priority"] == ["P0", "P2"]
    try:
        board.journal(it.id, project="WY")
    except ValueError as e:
        assert "没有改动" in str(e)
    else:
        raise AssertionError("空 journal 应拒绝")


def test_create_records_author_and_operations_keep_actor():
    """作者在建卡时定下、之后不变；操作人（修改人）按 actor 记进事件。"""
    repo = FakeRepo()
    board = ItemBoard(repo, clock_at("2026-12-03T10:11:12"))
    it = board.create("WY", "x", actor="demo-user", owner="我")
    assert it.author == "demo-user"
    upd = board.update(it.id, actor="agent:owl", project="WY", priority="P1")
    assert upd.author == "demo-user"                       # 作者不跟着改
    assert repo.events(it.id, "WY")[-1].actor == "agent:owl"


def test_board_tag_filter():
    """2026-12-02 用户：条目可勾选标签，看板能按标签筛。"""
    board = ItemBoard(FakeRepo(), clock_at("2026-12-02T09:00:00"))
    a = board.create("WY", "带导出标签", tags=("导出",), owner="我")
    board.create("WY", "没标签", owner="我")
    b = board.create("WY", "北门", tags=("北门", "导出"), owner="我")
    got = board.board(project="WY", tag="导出")
    assert {i.id for i in got} == {a.id, b.id}
    assert board.board(project="WY", tag="北门")[0].id == b.id


def test_comment_keeps_text_and_attachments():
    """更新 = 文字 + 附件元数据，进时间线；空更新要拒绝。"""
    repo = FakeRepo()
    board = ItemBoard(repo, clock_at("2026-12-01T10:00:00"))
    it = board.create("WY", "x", owner="我")
    ev = board.comment(it.id, "换了灯笼，还是漏记", actor="agent:owl",
                       attachments=[{"id": 1, "name": "shot.png", "size": 2048, "is_image": True}])
    assert ev.kind == "comment" and ev.actor == "agent:owl"
    assert ev.payload["text"].startswith("换了灯笼")
    assert ev.payload["attachments"][0]["name"] == "shot.png"
    assert repo.get(it.id).updated_at == "2026-12-01T10:00:00"
    try:
        board.comment(it.id, "   ")
    except ValueError:
        pass
    else:
        raise AssertionError("空更新应拒绝")


# ---------- 5. 报告口径 ----------
def test_week_report_counts():
    repo = FakeRepo()
    t = {"now": "2026-11-24T10:00:00"}
    board = ItemBoard(repo, lambda: t["now"])
    a = board.create("WY", "A 崩溃", owner="我")
    b = board.create("WY", "B 慢", owner="我")
    t["now"] = "2026-11-26T10:00:00"
    board.move(a.id, "closed", note="不修")
    t["now"] = "2026-11-29T10:00:00"
    board.create("WY", "C 新问题", owner="我")
    rep = Reporter(repo).week("2026-11-24", "2026-11-30")
    k = rep.kpi()
    assert k["new"] == 3, k
    assert k["closed"] == 1, k
    assert k["open"] == 2, k
    assert "周报" in rep.to_markdown()


def test_overdue_uses_as_of_not_week_end():
    """逾期 = 截止日早于 as_of（本周报告传「今天」），本周内还没到期的不算。"""
    repo = FakeRepo()
    board = ItemBoard(repo, clock_at("2026-12-01T09:00:00"))
    past = board.create("TT", "早到期", due="2026-11-30", owner="我")
    today = board.create("TT", "今天到期", due="2026-12-02", owner="我")
    later = board.create("TT", "本周内但没到期", due="2026-12-05", owner="我")
    rep = Reporter(repo).week("2026-11-30", "2026-12-06", as_of="2026-12-02")
    got = sorted(i.id for i in rep.overdue)
    assert got == [past.id], got
    assert rep.as_of == "2026-12-02"
    # 不传 as_of 时退回「截止早于周末」的旧口径（历史周报用）
    rep2 = Reporter(repo).week("2026-11-30", "2026-12-06")
    assert sorted(i.id for i in rep2.overdue) == sorted([past.id, today.id, later.id])


def test_board_order_overdue_priority_then_updated():
    """2026-12-09 #61 用户重定口径：状态只分 closed / 非 closed；
    非 closed 按「优先级高在前 → 更新时间倒序」排，closed 一律沉底只按更新时间排；
    逾期不参与排序（周报里照旧标）。"""
    class Clock:
        def __init__(self):
            self.t = "2026-12-01T08:00:00"

        def __call__(self):
            return self.t

    clock = Clock()
    repo = FakeRepo()
    board = ItemBoard(repo, clock)

    clock.t = "2026-12-01T08:00:00"
    a = board.create("WY", "不逾期 P1", priority="P1", due="2026-12-10", owner="我")
    clock.t = "2026-12-01T09:00:00"
    b = board.create("WY", "逾期 P3", priority="P3", due="2026-12-03", owner="我")
    clock.t = "2026-12-01T10:00:00"
    c = board.create("WY", "不逾期 P0", priority="P0", owner="我")
    clock.t = "2026-12-01T11:00:00"
    d = board.create("WY", "逾期 P0", priority="P0", due="2026-12-01", owner="我")
    clock.t = "2026-12-04T12:00:00"           # 今天是 12-04；12-03 及更早算逾期
    board.comment(a.id, "把 a 顶到最新", project="WY")
    clock.t = "2026-12-04T12:05:00"
    h = board.create("WY", "不逾期但在进行中 P3", priority="P3", owner="我")
    board.move(h.id, "in_progress", project="WY")
    clock.t = "2026-12-04T12:10:00"
    e = board.create("WY", "逾期但已结束", priority="P0", due="2026-12-01", owner="我")
    board.move(e.id, "closed", actor="tester", project="WY")

    got = [i.id for i in board.board(project="WY", include_closed=True)]
    # 逾期不再提前：P0 d,c → P1 a → P3 h,b（各自更新时间倒序）→ closed e
    assert got == [d.id, c.id, a.id, h.id, b.id, e.id], got
    # 同档内按更新时间倒序：两条 P2、都不逾期，后更新的在前
    clock.t = "2026-12-04T13:00:00"
    f = board.create("WY", "P2 旧", priority="P2", owner="我")
    clock.t = "2026-12-04T14:00:00"
    g = board.create("WY", "P2 新", priority="P2", owner="我")
    tail = [i.id for i in board.board(project="WY") if i.priority == "P2"]
    assert tail == [g.id, f.id], tail

    # 2026-12-08 #42：已结束的卡片不按优先级排，只按更新时间倒序
    clock.t = "2026-12-04T15:00:00"
    x = board.create("WY", "已结束 P0 较早", priority="P0", owner="我")
    clock.t = "2026-12-04T15:05:00"
    board.move(x.id, "closed", project="WY")
    clock.t = "2026-12-04T16:00:00"
    y = board.create("WY", "已结束 P3 较晚", priority="P3", owner="我")
    clock.t = "2026-12-04T16:05:00"
    board.move(y.id, "closed", project="WY")
    closed = [i.id for i in board.board(project="WY", include_closed=True) if i.status == "closed"]
    assert closed == [y.id, x.id, e.id], closed


def test_attachment_names_unique_within_one_update():
    """台账 #60 二轮：粘贴图全叫 image.png → 一条更新内附件名必须唯一，
    更新正文里的 [文件名] 指引标记才对得上唯一一个附件。"""
    from core.items.attachments import split_ext, unique_attachment_names
    assert unique_attachment_names(["image.png", "image.png", "image.png"]) == \
        ["image.png", "image-2.png", "image-3.png"]
    assert unique_attachment_names(["a.txt", "b.txt"]) == ["a.txt", "b.txt"]        # 不同名：原样
    assert unique_attachment_names(["Image.PNG", "image.png"]) == \
        ["Image.PNG", "image-2.png"]                                               # 比较不分大小写
    assert unique_attachment_names(["image.png", "image-2.png", "image.png"]) == \
        ["image.png", "image-2.png", "image-3.png"]                                # 跳过已被占用的序号
    assert unique_attachment_names(["日志", "日志"]) == ["日志", "日志-2"]           # 没有扩展名
    assert unique_attachment_names([".env", ".env"]) == [".env", ".env-2"]         # 前导点不算扩展名
    assert split_ext("a.tar.gz") == ("a.tar", ".gz") and split_ext("README") == ("README", "")


def test_spark_is_hidden_by_default_and_only_goes_to_open():
    """台账 #73（2026-12-12 用户）：灵感卡默认不出现，只有显式筛 spark 才查；
    Spark → Open 单向，转过去不能再回 Spark。"""
    board = ItemBoard(FakeRepo(), clock_at("2026-12-12T09:00:00"))
    s = board.create("WY", "一个想法", spark=True, description="先记着",
                     priority="P0", owner="someone", tags=("点子",))
    assert s.status == "spark"
    assert s.priority == "" and s.owner == "" and s.tags == ()
    assert s.kind == "Bug" and s.description == "先记着"
    # 默认 / 含已结束 / 全部，都不带 spark
    assert board.board(project="WY") == []
    assert board.board(project="WY", include_closed=True) == []
    assert [i.id for i in board.board(project="WY", statuses=["spark"])] == [s.id]
    st = board.stats("WY")
    assert st["spark"] == 1 and st["open"] == 0
    # Spark → Open（台账 #77：转成正式卡片前必须先把指派给填上）
    for call in (lambda: board.move(s.id, "new", project="WY"),
                 lambda: board.journal(s.id, project="WY", status="new")):
        try:
            call()
        except ValueError as e:
            assert "指派" in str(e), e
        else:
            raise AssertionError("Spark 没指派就转 Open 应该被拒")
    assert board.show(s.id, project="WY")[0].status == "spark"
    # 一起提交「转 Open + 指派给」可以；Spark 还在的时候也能先指派
    ev = board.journal(s.id, project="WY", status="new", owner="我")
    assert ev.payload["changes"]["status"] == ["spark", "new"]
    assert ev.payload["changes"]["owner"] == ["", "我"]
    assert [i.id for i in board.board(project="WY")] == [s.id]
    # 不能回 Spark
    try:
        board.move(s.id, "spark", project="WY")
    except InvalidTransition:
        pass
    else:
        raise AssertionError("Open 之后不能再变回 Spark")

    # 先单独指派给、再 mv 转 Open 也行
    s2 = board.create("WY", "另一个想法", spark=True)
    board.update(s2.id, project="WY", owner="张三")
    assert board.move(s2.id, "new", project="WY").status == "new"


def test_non_spark_card_needs_an_owner():
    """台账 #77（2026-12-15 用户）：除 Spark 外所有卡片必须有指派对象；非 Spark 不能把指派给清空。"""
    repo = FakeRepo()
    board = ItemBoard(repo, clock_at("2026-12-15T10:00:00"))
    for kw in ({}, {"owner": ""}, {"owner": "  "}):
        try:
            board.create("WY", "没指派的新卡", **kw)
        except ValueError as e:
            assert "指派" in str(e), e
        else:
            raise AssertionError("非 Spark 卡片没指派对象应该被拒：%r" % (kw,))
    it = board.create("WY", "有指派", owner="  unpaala ")
    assert it.owner == "unpaala", "首尾空白去掉"
    board.journal(it.id, project="WY", priority="P1")                 # 没碰 owner：照常
    for call in (lambda: board.update(it.id, project="WY", owner=""),
                 lambda: board.update(it.id, project="WY", owner="   "),
                 lambda: board.journal(it.id, project="WY", owner="")):
        try:
            call()
        except ValueError as e:
            assert "指派" in str(e), e
        else:
            raise AssertionError("非 Spark 卡片不能把指派给清空")
    assert board.show(it.id, project="WY")[0].owner == "unpaala"
    # 改成别人可以
    assert board.update(it.id, project="WY", owner="张三").owner == "张三"

def test_user_pool_rules_are_in_core():
    """台账 #84：用户池 / 仓库成员的规则在 core（纯规则、不碰 IO），adapters 只是存盘。
    「我的用户名」一定是普通用户且不能删；仓库至少保留一个成员；仓库成员只能引用池子。"""
    from core.projects import members as mem
    pool = mem.normalize_pool([{"name": "unpaala", "kind": "agent"}, "Reviewer"], self_name="unpaala")
    assert [(u.name, u.kind) for u in pool] == [("unpaala", "user"), ("Reviewer", "user")]
    pool = mem.add_user(pool, "bot", "agent")
    assert mem.find_user(pool, "bot").kind == "agent"
    for call, args, kw in (
            (mem.remove_user, (pool, "unpaala"), {"self_name": "unpaala"}),
            (mem.set_user_kind, (pool, "unpaala", "agent"), {"self_name": "unpaala"}),
            (mem.add_user, (pool, "bot"), {}),
            (mem.check_removable, (["unpaala"], "unpaala", "P"), {})):
        try:
            call(*args, **kw)
        except (ValueError, KeyError):
            continue
        raise AssertionError("应该被 core 规则拒绝：%r" % (args,))
    merged = mem.to_dicts(mem.merge_pool(pool, ["Reviewer", "Scout"])[0])
    assert [m["name"] for m in merged] == ["unpaala", "Reviewer", "bot", "Scout"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
    print("\n%d/%d 通过" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
