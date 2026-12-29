# -*- coding: utf-8 -*-
"""多库路由：`project add --db` 路径判定 + 项目成员清单。用临时目录，不碰真数据。"""
from __future__ import annotations

import gc
import json
import os
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                              # noqa: E402
from adapters.multi_store import MultiStore                         # noqa: E402
from adapters.workspaces import Workspaces                          # noqa: E402
from core.items.use_case import ItemBoard                           # noqa: E402
from core.projects.model import Project                             # noqa: E402


def _store(td: str) -> MultiStore:
    return MultiStore(Workspaces(os.path.join(td, "workspaces.json")))


def _close(ms: MultiStore) -> None:
    """Windows：sqlite 连接靠 GC 关闭；临时目录删除前先回收，否则报文件占用。"""
    ms._cache.clear()
    gc.collect()


def _add(ms: MultiStore, code: str, db_path: str | None = None) -> str:
    if db_path is None:                       # 测试绝不落到真实数据目录
        db_path = os.path.join(os.path.dirname(ms.ws.path), "projects", code)
    return ms.add_project(Project(code=code, name=code), db_path=db_path)


def test_db_path_without_extension_is_treated_as_folder():
    """--db 指向还不存在的文件夹名（无扩展名）时，先建目录，再在里面建 issues.db。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        target = os.path.join(td, "notyet")
        db = _add(ms, "probe", target)

        want = os.path.join(target, "issues.db")
        assert db == os.path.abspath(want), (db, want)
        assert os.path.isdir(target), "无扩展名路径应该建成文件夹，不是库文件"
        assert os.path.isfile(want)
        assert ms.ws_row("probe")["db"] == db
        _close(ms)


def test_db_path_with_extension_is_treated_as_file():
    """带扩展名的路径按库文件处理，父目录不存在就补建。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        target = os.path.join(td, "deep", "custom.db")
        db = _add(ms, "probe", target)

        assert db == os.path.abspath(target)
        assert os.path.isfile(target)
        assert not os.path.isdir(target)
        _close(ms)


def test_existing_folder_and_existing_file_still_work():
    """已存在的目录 → 目录/issues.db；已存在的文件（老用法）→ 原样当库文件。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        folder = os.path.join(td, "already")
        os.makedirs(folder)
        db1 = _add(ms, "probe", folder)
        assert db1 == os.path.join(folder, "issues.db") and os.path.isfile(db1)

        legacy = os.path.join(td, "legacy.db")
        with open(legacy, "wb") as f:
            f.write(b"")
        db2 = _add(ms, "legacy", legacy)
        assert db2 == os.path.abspath(legacy) and os.path.isfile(legacy)
        _close(ms)


def test_members_add_list_remove_and_owner_kept():
    """仓库成员从用户池里加 / 减；删成员不改已有卡片的 owner（只是从下拉建议里消失）。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add(ms, "probe")
        ms.add_user("张三")
        ms.add_user("Rook", "agent")

        ms.add_member("probe", "张三")
        ms.add_member("probe", "Rook")
        ms.add_member("probe", "张三")                  # 重复加 = 幂等
        # pos 排序：先加的在前；类型取自用户池
        assert [(m["name"], m["kind"]) for m in ms.list_members("probe")] == [
            ("张三", "user"), ("Rook", "agent")]

        board = ItemBoard(ms, lambda: "2026-12-05T10:00:00")
        board.create("probe", "指派给张三", owner="张三")
        assert ms.list_members("probe")[0]["count"] == 1

        ms.remove_member("probe", "张三")
        assert [m["name"] for m in ms.list_members("probe")] == ["Rook"]
        assert ms.get("#1", "probe").owner == "张三"

        try:
            ms.remove_member("probe", "张三")
        except KeyError:
            pass
        else:
            raise AssertionError("删不存在的成员应报 KeyError")
        # 每个仓库至少保留一个成员（最后一个不能移除）
        try:
            ms.remove_member("probe", "Rook")
        except ValueError as e:
            assert "至少保留一个成员" in str(e), e
        else:
            raise AssertionError("最后一个成员不应该能移除")
        _close(ms)


def test_removed_project_not_resurrected_by_legacy_single_db():
    """旧单库 bootstrap 会把清单里没有的项目加回来；用户移除后要留 tombstone，不能再冒出来。

旧单库拆库必须落在本清单所在临时目录（不能写到外层真实默认目录的 TT 库）。
    """
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        c = sqlite3.connect(old)
        c.executescript(
            "CREATE TABLE projects (code TEXT PRIMARY KEY, name TEXT);"
            "CREATE TABLE items (id TEXT PRIMARY KEY, project TEXT, kind TEXT, title TEXT,"
            " status TEXT, tags TEXT DEFAULT '[]', links TEXT DEFAULT '[]', seq INTEGER);")
        c.execute("INSERT INTO projects (code, name) VALUES ('TT', 'TT')")
        c.execute("INSERT INTO items (id, project, kind, title, status, seq)"
                  " VALUES ('BT-TT-001','TT','bug','测试','closed',1)")
        c.commit()
        c.close()

        ws = Workspaces(os.path.join(td, "workspaces.json"))
        ms = MultiStore(ws)
        assert ms.ws_row("TT"), "首次启动应把旧单库里的 TT 拆出来"
        legacy_db = os.path.join(td, "projects", "TT", "issues.db")
        assert os.path.isfile(legacy_db), "拆库目标应在临时清单目录，不在真实数据目录"
        assert os.path.normcase(ws.db_for("TT")) == os.path.normcase(legacy_db)
        ms.remove_project("TT")
        ms._cache.clear()
        gc.collect()
        assert "tt" in ws.removed_codes()

        # 再启动一次：旧单库还在，但 TT 不该被加回来
        ms2 = MultiStore(ws)
        assert ms2.ws_row("TT") is None, "移除过的项目被旧单库 bootstrap 又加回来了"
        _close(ms2)

        # 显式重新 add 同名项目 = 撤销 tombstone；以后再次 bootstrap 不再受旧库影响
        row = ws.add("TT", "TT", legacy_db)
        assert row["code"] == "TT"
        assert "tt" not in ws.removed_codes()


def test_member_name_validation():
    """名字的规矩在用户池新增时查；仓库里只能加池子里已有的名字。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add(ms, "probe")
        assert ms.add_user("张 三")["name"] == "张 三"   # 允许空格
        for bad in ("", "   ", "a,b", "a，b", "x" * 41):
            try:
                ms.add_user(bad)
            except ValueError:
                continue
            raise AssertionError("应该拒绝成员名：%r" % bad)
        try:
            ms.add_member("probe", "没在池子里")
        except ValueError as e:
            assert "用户池" in str(e), e
        else:
            raise AssertionError("不在用户池里的名字不应该能加进仓库")
        assert ms.add_member("probe", "张 三") == "张 三"
        _close(ms)


def _add_single_type_project(ms):
    _add(ms, "probe")
    for name in ("Add", "Imp", "Del"):
        ms.remove_type("probe", name)


def test_catalog_reorder_persists_and_new_entries_append():
    """类型 / 标签 / 成员按 pos 排序；reorder 落库；新增的排在末尾。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add_single_type_project(ms)
        # 新项目自带默认 Bug（pos=0）；随后新增的依次排后面
        for t in ("Add", "Improve", "Delete"):
            ms.add_type("probe", t, "类型说明")
        assert [t["name"] for t in ms.list_types("probe")] == ["Bug", "Add", "Improve", "Delete"]

        order = ms.reorder_types("probe", ["Bug", "Improve", "Add", "Delete"])
        assert order == ["Bug", "Improve", "Add", "Delete"]
        assert [t["name"] for t in ms.list_types("probe")] == order

        ms.add_type("probe", "Story", "故事类需求")                    # 新类型排到末尾，不重排旧的
        assert [t["name"] for t in ms.list_types("probe")][:4] == order
        assert [t["name"] for t in ms.list_types("probe")][4] == "Story"

        for tag in ("导出", "播放", "解析"):
            ms.add_tag("probe", tag, "标签说明")
        assert ms.reorder_tags("probe", ["播放", "导出", "解析"]) == ["播放", "导出", "解析"]
        assert [t["name"] for t in ms.list_tags("probe")] == ["播放", "导出", "解析"]

        ms.add_user("Alice")
        ms.add_user("Bob")
        ms.add_member("probe", "Alice")
        ms.add_member("probe", "Bob")
        assert ms.reorder_members("probe", ["Bob", "Alice"]) == ["Bob", "Alice"]

        # 顺序清单必须正好是现有全量，多 / 少 / 拼错都拒绝
        for bad in (["Bug"], order, ["Bug", "Improve", "Add", "Delete", "X"]):
            try:
                ms.reorder_types("probe", bad)
            except ValueError:
                continue
            raise AssertionError("应该拒绝非法顺序清单：%r" % bad)
        _close(ms)


def test_old_catalog_db_gets_pos_column_and_keeps_order():
    """旧库没有 pos 列：补列后按名字初始化顺序，之后 reorder 生效且重开不丢。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        db = _add(ms, "probe")
        ms._cache.clear()
        gc.collect()
        c = sqlite3.connect(db)
        c.executescript(
            "DROP TABLE tags; DROP TABLE types;"
            "CREATE TABLE tags (name TEXT PRIMARY KEY);"
            "CREATE TABLE types (name TEXT PRIMARY KEY);"
            "INSERT INTO tags (name) VALUES ('alpha'),('beta');"
            "INSERT INTO types (name) VALUES ('Bug'),('Task');")
        # 模拟老库：members 表也回到没有 pos 的形状
        c.execute("DROP TABLE members")
        c.execute("CREATE TABLE members (name TEXT PRIMARY KEY, added_at TEXT DEFAULT '')")
        c.execute("INSERT INTO members (name) VALUES ('Alice')")
        c.commit()
        c.close()

        ms2 = MultiStore(Workspaces(os.path.join(td, "workspaces.json")))
        assert ms2.list_tags("probe")[0]["name"] == "alpha"      # 老顺序 = 名字序
        assert ms2.list_types("probe")[0]["name"] == "Bug"
        assert ms2.reorder_tags("probe", ["beta", "alpha"]) == ["beta", "alpha"]

        ms3 = MultiStore(Workspaces(os.path.join(td, "workspaces.json")))
        assert [t["name"] for t in ms3.list_tags("probe")] == ["beta", "alpha"]  # 重开不丢
        _close(ms3)
        _close(ms2)


def test_create_item_with_attachments_via_api():
    """POST /api/item 带 files → 落盘 + 元数据入库 + 第一条更新记附件。"""
    import base64
    from adapters.web_api import Api

    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add(ms, "probe")
        from adapters.user_settings import UserSettings
        UserSettings(os.path.join(td, "settings.json")).save(user_name="Scout")
        api = Api(ms)
        png = base64.b64encode(b"\x89PNG fake image bytes").decode()
        st, body = api.post("/api/item", {
            "project": "probe", "title": "带附件的新卡", "actor": "Scout",
            "files": [{"name": "截图.png", "mime": "image/png", "data": png}],
        })
        assert st == 200, body
        item = json.loads(body.decode("utf-8"))
        assert len(item["attachments"]) == 1
        att = item["attachments"][0]
        assert att["name"] == "截图.png" and att["is_image"] is True

        from urllib.parse import quote
        st, body = api.handle("/api/item?id=%s&project=probe" % quote(item["id"]))
        d = json.loads(body.decode("utf-8"))
        kinds = [e["kind"] for e in d["events"]]
        assert kinds == ["created", "comment"], kinds
        comment = d["events"][-1]
        assert comment["actor"] == "Scout"
        assert comment["payload"]["attachments"][0]["name"] == "截图.png"

        # 真身落盘：库目录旁 attachments/1/01_截图.png
        folder = os.path.join(os.path.dirname(db_path_of(ms, "probe")), "attachments", "1")
        files = os.listdir(folder)
        assert len(files) == 1 and files[0].endswith(".png"), files
        _close(ms)


def test_duplicate_attachment_names_get_numbered():
    """同一次上传里的重名附件（三张都叫 image.png 的粘贴图）名字必须唯一，
 更新正文里的 [文件名] 才对得上唯一一个附件；每个文件真身都在，内容不串。"""
    from adapters.multi_store import MAX_FILE

    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add(ms, "probe")
        board = ItemBoard(ms, lambda: "2026-12-09T12:00:00")
        c = board.create("probe", "三张粘贴图", actor="Scout", owner="我")
        metas = ms.add_attachments(c.id, [
            {"name": "image.png", "mime": "image/png", "data": b"a"},
            {"name": "image.png", "mime": "image/png", "data": b"bb"},
            {"name": "image.png", "mime": "image/png", "data": b"ccc"},
        ], actor="Scout", at="2026-12-09T12:00:00", project="probe")
        assert [m["name"] for m in metas] == ["image.png", "image-2.png", "image-3.png"]
        assert [m["size"] for m in metas] == [1, 2, 3]
        folder = os.path.join(os.path.dirname(db_path_of(ms, "probe")), "attachments", "1")
        assert sorted(os.listdir(folder)) == ["01_image.png", "02_image-2.png", "03_image-3.png"]
        with open(os.path.join(folder, "03_image-3.png"), "rb") as fh:
            assert fh.read() == b"ccc"

        # 唯一的范围是「一条更新内」：下一条更新重新从原名起算
        again = ms.add_attachments(c.id, [{"name": "image.png", "data": b"dddd"}],
                                   actor="Scout", at="2026-12-09T12:01:00", project="probe")
        assert [m["name"] for m in again] == ["image.png"]
        assert os.path.isfile(os.path.join(folder, "04_image.png"))

        # 中途出错不留半截：第二个文件超限时，第一个也不落盘
        try:
            ms.add_attachments(c.id, [{"name": "ok.txt", "data": b"ok"},
                                      {"name": "big.bin", "data": b"x" * (MAX_FILE + 1)}],
                               actor="Scout", at="2026-12-09T12:02:00", project="probe")
            raise AssertionError("超限附件应当报错")
        except ValueError as e:
            assert "超过 20MB" in str(e), e
        assert not any(f.endswith("ok.txt") for f in os.listdir(folder))
        _close(ms)


def test_attachments_for_items_matches_single_queries():
    """总览批量取附件必须和逐条查结果一致（跨项目、无附件条目也在）。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add(ms, "probe")
        _add(ms, "other")
        board = ItemBoard(ms, lambda: "2026-12-11T10:00:00")
        a = board.create("probe", "带两张图", actor="Scout", owner="我")
        ms.add_attachments(a.id, [{"name": "a.png", "data": b"a"},
                                  {"name": "b.txt", "data": b"bb"}],
                           actor="Scout", at="2026-12-11T10:00:00", project="probe")
        b = board.create("other", "带一张图", actor="Scout", owner="我")
        ms.add_attachments(b.id, [{"name": "c.png", "data": b"ccc"}],
                           actor="Scout", at="2026-12-11T10:01:00", project="other")
        c = board.create("probe", "没有附件", actor="Scout", owner="我")
        items = [a, b, c]
        got = ms.attachments_for_items(items)
        for it in items:
            one = ms.list_attachments(it.id, project=it.project)
            many = got.get((it.project, it.id), [])
            assert [x["name"] for x in one] == [x["name"] for x in many], (it.id, one, many)
            assert [x["url"] for x in one] == [x["url"] for x in many]
        assert (c.project, c.id) not in got
        _close(ms)


def db_path_of(ms: MultiStore, code: str) -> str:
    return ms.ws_row(code)["db"]


def test_rename_tag_and_type_updates_items():
    """标签 / 卡片类型改名 → 清单和所有条目同步替换；pos 顺序不变；重名 / 缺名报错。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add_single_type_project(ms)
        ms.reorder_types("probe", ["Bug"])                 # Bug(pos0) 已默认存在
        ms.add_type("probe", "Improve", "改进现有功能")
        ms.reorder_types("probe", ["Improve", "Bug"])      # 自定义顺序
        ms.add_tag("probe", "导出", "导出功能")                         # 标签先进清单（面板说明）
        ms.add_tag("probe", "性能", "性能问题")
        board = ItemBoard(ms, lambda: "2026-12-05T10:00:00")
        board.create("probe", "A", kind="Improve", tags=("导出", "性能"), owner="我")
        board.create("probe", "B", kind="Bug", tags=("性能",), owner="我")

        assert ms.rename_type("probe", "Improve", "Story") == "Story"
        assert [t["name"] for t in ms.list_types("probe")] == ["Story", "Bug"]   # pos 保留
        assert ms.get("#1", "probe").kind == "Story"
        assert ms.get("#2", "probe").kind == "Bug"

        assert ms.rename_tag("probe", "性能", "卡顿") == "卡顿"
        assert [t["name"] for t in ms.list_tags("probe")] == ["导出", "卡顿"]
        assert ms.get("#1", "probe").tags == ("导出", "卡顿")
        assert ms.get("#2", "probe").tags == ("卡顿",)

        for fn, args in ((ms.rename_tag, ("probe", "不存在", "x")),          # 缺名
                         (ms.rename_type, ("probe", "不存在", "x"))):        # 缺名
            try:
                fn(*args)
            except (ValueError, KeyError):
                continue
            raise AssertionError("应该拒绝：%r %r" % (fn, args))
        # 标签 / 卡片类型改成已有名字不再拒绝 → 两个合并
        assert ms.rename_tag("probe", "卡顿", "导出") == "导出"
        assert [t["name"] for t in ms.list_tags("probe")] == ["导出"]
        assert ms.get("#1", "probe").tags == ("导出",)
        assert ms.get("#2", "probe").tags == ("导出",)
        assert ms.rename_type("probe", "Bug", "Story") == "Story"
        assert [t["name"] for t in ms.list_types("probe")] == ["Story"]
        assert ms.get("#2", "probe").kind == "Story"
        _close(ms)


def test_rename_type_to_existing_name_merges():
    """ 追补：
 卡片类型改成已有的名字 → 两个类型合并：所有条目的旧类型换成那个已有类型，
 被改名的类型从清单删掉，已有类型的 pos 不变；条目在用但不在清单里的额外类型也认。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add_single_type_project(ms)
        ms.add_type("probe", "BUG", "缺陷")
        ms.reorder_types("probe", ["BUG", "Bug"])          # 已有类型在前、默认 Bug 在后
        board = ItemBoard(ms, lambda: "2026-12-15T22:00:00")
        board.create("probe", "A", kind="BUG", owner="我")
        board.create("probe", "B", kind="Bug", owner="我")
        board.create("probe", "C", kind="Bug", owner="我")

        assert ms.rename_type("probe", "Bug", "BUG") == "BUG"
        assert [t["name"] for t in ms.list_types("probe")] == ["BUG"], "被改名的删掉、已有类型 pos 不变"
        assert [t["count"] for t in ms.list_types("probe")] == [3]
        assert all(ms.get(i, "probe").kind == "BUG" for i in ("#1", "#2", "#3"))

        # 条目在用、清单里没有的额外类型并进已有类型
        board.create("probe", "D", kind="临时", owner="我")
        assert ms.rename_type("probe", "临时", "BUG") == "BUG"
        assert ms.get("#4", "probe").kind == "BUG"
        assert [t["name"] for t in ms.list_types("probe")] == ["BUG"]

        # 改成同名是空操作
        assert ms.rename_type("probe", "BUG", "BUG") == "BUG"
        assert [t["name"] for t in ms.list_types("probe")] == ["BUG"]
        _close(ms)


def test_type_rename_api_reports_merge():
    """ 追补：HTTP /api/type/rename 重名时同样返回 merged=true，条目同步。"""
    from adapters.web_api import Api
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add_single_type_project(ms)
        ms.add_type("probe", "BUG", "缺陷")
        board = ItemBoard(ms, lambda: "2026-12-15T22:00:00")
        card = board.create("probe", "A", kind="Bug", owner="我")
        from adapters.user_settings import UserSettings
        UserSettings(os.path.join(td, "settings.json")).save(user_name="unpaala")
        api = Api(ms)
        st, body = api.post("/api/type/rename", {"project": "probe", "name": "Bug", "new_name": "BUG"})
        d = json.loads(body.decode("utf-8"))
        assert st == 200 and d["name"] == "BUG" and d["merged"] is True, d
        assert ms.get(card.id, "probe").kind == "BUG"
        assert [t["name"] for t in ms.list_types("probe")] == ["BUG"]
        # 正常改名 merged=false
        st, body = api.post("/api/type/rename", {"project": "probe", "name": "BUG", "new_name": "Defect"})
        d = json.loads(body.decode("utf-8"))
        assert st == 200 and d["name"] == "Defect" and d["merged"] is False, d
        _close(ms)


def test_rename_tag_to_existing_name_merges():
    """标签改成一个已有的名字 → 两个标签合并：
 所有条目的旧标签换成那个已有标签（两个都打过的去重成一个），被改名的标签从清单删掉，
 已有标签的 pos 顺序不变。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add(ms, "probe")
        for n in ("导出", "性能", "卡顿"):
            ms.add_tag("probe", n, "标签说明")
        board = ItemBoard(ms, lambda: "2026-12-15T10:00:00")
        board.create("probe", "A", tags=("导出", "卡顿"), owner="我")
        board.create("probe", "B", tags=("卡顿",), owner="我")
        board.create("probe", "C", tags=("性能",), owner="我")

        assert ms.rename_tag("probe", "卡顿", "导出") == "导出"
        assert [t["name"] for t in ms.list_tags("probe")] == ["导出", "性能"], "被改名的删掉、已有标签 pos 不变"
        assert ms.list_tags("probe")[0]["count"] == 2 and ms.list_tags("probe")[1]["count"] == 1
        assert ms.get("#1", "probe").tags == ("导出",), "两个都打过的去重成一个"
        assert ms.get("#2", "probe").tags == ("导出",)
        assert ms.get("#3", "probe").tags == ("性能",), "别的标签不动"

        # 只在条目上的额外标签（清单里没有）并进已有标签
        board.create("probe", "D", tags=("临时", "性能"), owner="我")
        assert ms.rename_tag("probe", "临时", "性能") == "性能"
        assert ms.get("#4", "probe").tags == ("性能",)
        assert [t["name"] for t in ms.list_tags("probe")] == ["导出", "性能"]

        # 改成同名是空操作
        assert ms.rename_tag("probe", "导出", "导出") == "导出"
        assert [t["name"] for t in ms.list_tags("probe")] == ["导出", "性能"]
        _close(ms)


def test_tag_rename_api_reports_merge():
    """HTTP /api/tag/rename 重名时返回 merged=true，条目同步。"""
    from adapters.web_api import Api
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add(ms, "probe")
        ms.add_tag("probe", "导出", "导出功能")
        ms.add_tag("probe", "性能", "性能问题")
        board = ItemBoard(ms, lambda: "2026-12-15T10:00:00")
        card = board.create("probe", "A", tags=("性能",), owner="我")
        from adapters.user_settings import UserSettings
        UserSettings(os.path.join(td, "settings.json")).save(user_name="unpaala")
        api = Api(ms)
        st, body = api.post("/api/tag/rename", {"project": "probe", "name": "性能", "new_name": "导出"})
        d = json.loads(body.decode("utf-8"))
        assert st == 200 and d["name"] == "导出" and d["merged"] is True, d
        assert ms.get(card.id, "probe").tags == ("导出",)
        assert [t["name"] for t in ms.list_tags("probe")] == ["导出"]
        # 正常改名 merged=false
        st, body = api.post("/api/tag/rename", {"project": "probe", "name": "导出", "new_name": "交付"})
        d = json.loads(body.decode("utf-8"))
        assert st == 200 and d["name"] == "交付" and d["merged"] is False, d
        _close(ms)


def test_new_card_needs_owner_and_defaults_to_current_user():
    """除 Spark 外所有卡片必须有指派对象 ——
 建卡没给 owner 默认指派给当前用户（设置里的用户名），非 Spark 不能清空指派给，
 Spark 转 Open 前要先指派。"""
    from adapters.web_api import Api
    from adapters.user_settings import UserSettings
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add(ms, "probe")
        api = Api(ms)
        api.settings = UserSettings(os.path.join(td, "settings.json"))
        api.settings.save(user_name="unpaala")
        ms.add_user("Scout")
        ms.add_user("张三")
        ms.add_member("probe", "unpaala")
        ms.add_member("probe", "Scout")
        ms.add_member("probe", "张三")

        st, body = api.post("/api/item", {"project": "probe", "title": "没写指派", "actor": "Scout"})
        d = json.loads(body.decode("utf-8"))
        assert st == 200 and d["owner"] == "unpaala", d
        # 显式给了别人就用给的
        st, body = api.post("/api/item", {"project": "probe", "title": "给张三",
                                          "actor": "Scout", "owner": "张三"})
        assert st == 200 and json.loads(body.decode("utf-8"))["owner"] == "张三"
        # Spark 灵感卡不指派
        st, body = api.post("/api/item", {"project": "probe", "title": "点子",
                                          "actor": "Scout", "spark": True, "owner": "unpaala"})
        sp = json.loads(body.decode("utf-8"))
        assert st == 200 and sp["status"] == "spark" and sp["owner"] == "", sp

        # 非 Spark 卡片不能把指派给清空
        st, body = api.post("/api/item/update", {"id": d["id"], "project": "probe", "owner": ""})
        assert st == 400 and "指派" in json.loads(body.decode("utf-8"))["error"], body
        st, body = api.post("/api/item/comment", {"id": d["id"], "project": "probe",
                                                  "text": "清空指派", "changes": {"owner": ""}})
        assert st == 400 and "指派" in json.loads(body.decode("utf-8"))["error"], body
        assert ms.get(d["id"], "probe").owner == "unpaala"

        # Spark 转 Open：没指派被拒；一起带上指派给可以
        st, body = api.post("/api/item/comment", {"id": sp["id"], "project": "probe",
                                                  "changes": {"status": "new"}})
        assert st == 400 and "指派" in json.loads(body.decode("utf-8"))["error"], body
        st, body = api.post("/api/item/comment", {"id": sp["id"], "project": "probe",
                                                  "changes": {"status": "new", "owner": "unpaala"}})
        assert st == 200, body
        assert ms.get(sp["id"], "probe").status == "new" and ms.get(sp["id"], "probe").owner == "unpaala"

        # 没登录身份（没设用户名、也没操作人）→ 拒绝
        api.settings = UserSettings(os.path.join(td, "empty_settings.json"))
        st, body = api.post("/api/item", {"project": "probe", "title": "谁都不管"})
        assert st == 401 and "登录" in json.loads(body.decode("utf-8"))["error"], body
        _close(ms)


def test_cli_add_defaults_owner_to_saved_user_name():
    """CLI `bt add` 没给 --owner 时默认指派给设置里的用户名；不给就报错。"""
    import contextlib
    import io
    import shutil
    from adapters import cli
    td = tempfile.mkdtemp(prefix="bt77_")
    old_env = os.environ.get("BT_DATA_DIR")
    old_repo_root = os.environ.get("BT_REPOSITORY_ROOT")
    os.environ["BT_DATA_DIR"] = td
    os.environ["BT_REPOSITORY_ROOT"] = os.path.join(td, "repos")
    try:
        from adapters.user_settings import UserSettings
        UserSettings(os.path.join(td, "settings.json")).save(user_name="unpaala")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            assert cli.main(["project", "add", "probe"]) == 0
            assert cli.main(["user", "add", "Hera", "--agent"]) == 0
            assert cli.main(["user", "add", "张三"]) == 0
            assert cli.main(["member", "add", "Hera", "-p", "probe"]) == 0
            assert cli.main(["member", "add", "张三", "-p", "probe"]) == 0
            assert cli.main(["--as", "Hera", "add", "没写 owner 的卡", "-p", "probe"]) == 0
            assert cli.main(["add", "给张三的卡", "-p", "probe", "--owner", "张三"]) == 0
        cards = {i["title"]: i for i in _cli_items(cli, "probe", "--all")}
        assert cards["没写 owner 的卡"]["owner"] == "unpaala", cards["没写 owner 的卡"]
        assert cards["给张三的卡"]["owner"] == "张三"
        # 没有登录身份（没设用户名、也没 --as）→ 拒绝
        UserSettings(os.path.join(td, "settings.json")).save(user_name="")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = cli.main(["add", "没人管", "-p", "probe"])
        assert rc != 0 and "登录" in err.getvalue(), (rc, err.getvalue())
    finally:
        if old_env is None:
            os.environ.pop("BT_DATA_DIR", None)
        else:
            os.environ["BT_DATA_DIR"] = old_env
        if old_repo_root is None:
            os.environ.pop("BT_REPOSITORY_ROOT", None)
        else:
            os.environ["BT_REPOSITORY_ROOT"] = old_repo_root
        shutil.rmtree(td, ignore_errors=True)


def _cli_items(cli, project, *extra):
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert cli.main(["--json", "ls", "-p", project] + list(extra)) == 0
    return json.loads(buf.getvalue())


def test_rename_member_updates_catalog_and_owners():
    """成员改到用户池里改名 → 清单 + 条目 owner 一起换（pos 顺序不变）；
 改成已有名字 = 合并；缺名 / 名字不合法报错。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add(ms, "probe")
        for n in ("Scout", "owl"):
            ms.add_user(n)
            ms.add_member("probe", n)
        board = ItemBoard(ms, lambda: "2026-12-07T10:00:00")
        card = board.create("probe", "A", owner="Scout")
        assert ms.rename_user("Scout", "Kass") == {"name": "Kass", "merged": False}
        assert [m["name"] for m in ms.list_members("probe")] == ["Kass", "owl"]   # pos 保留
        assert ms.get(card.id, "probe").owner == "Kass"                            # owner 级联
        assert ms.rename_user("Kass", "owl") == {"name": "owl", "merged": True}
        assert [m["name"] for m in ms.list_members("probe")] == ["owl"]
        assert ms.get(card.id, "probe").owner == "owl"
        for fn, args in ((ms.rename_user, ("Kass", "x")),                       # 缺名
                         (ms.rename_user, ("owl", "o,w"))):                     # 名字不合法
            try:
                fn(*args)
            except (ValueError, KeyError):
                continue
            raise AssertionError("应该拒绝：%r" % (args,))
        _close(ms)


def test_rename_tag_that_is_only_used_by_items():
    """条目在用但不在清单里的标签（extra）也能改名——改条目，清单不动。"""
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        _add(ms, "probe")
        board = ItemBoard(ms, lambda: "2026-12-06T10:00:00")
        board.create("probe", "A", tags=("cli",), owner="我")     # 没进过清单，直接打在条目上
        rows = ms.list_tags("probe")
        assert [(t["name"], t["count"], t["catalog"]) for t in rows] == [("cli", 1, False)]

        assert ms.rename_tag("probe", "cli", "CLI") == "CLI"
        it = ms.get("#1", "probe")
        assert it.tags == ("CLI",)
        assert ms.list_tags("probe")[0]["name"] == "CLI"

        try:
            ms.rename_tag("probe", "没这个", "x")     # 清单和条目都没有 → 照旧报不存在
        except KeyError:
            pass
        else:
            raise AssertionError("完全不存在的标签改名应该报 KeyError")
        _close(ms)


if __name__ == "__main__":
    test_db_path_without_extension_is_treated_as_folder()
    print("✓ test_db_path_without_extension_is_treated_as_folder")
    test_db_path_with_extension_is_treated_as_file()
    print("✓ test_db_path_with_extension_is_treated_as_file")
    test_existing_folder_and_existing_file_still_work()
    print("✓ test_existing_folder_and_existing_file_still_work")
    test_members_add_list_remove_and_owner_kept()
    print("✓ test_members_add_list_remove_and_owner_kept")
    test_removed_project_not_resurrected_by_legacy_single_db()
    print("✓ test_removed_project_not_resurrected_by_legacy_single_db")
    test_member_name_validation()
    print("✓ test_member_name_validation")
    test_catalog_reorder_persists_and_new_entries_append()
    print("✓ test_catalog_reorder_persists_and_new_entries_append")
    test_old_catalog_db_gets_pos_column_and_keeps_order()
    print("✓ test_old_catalog_db_gets_pos_column_and_keeps_order")
    test_create_item_with_attachments_via_api()
    print("✓ test_create_item_with_attachments_via_api")
    test_duplicate_attachment_names_get_numbered()
    print("✓ test_duplicate_attachment_names_get_numbered")
    test_attachments_for_items_matches_single_queries()
    print("✓ test_attachments_for_items_matches_single_queries")
    test_rename_tag_and_type_updates_items()
    print("✓ test_rename_tag_and_type_updates_items")
    test_rename_tag_to_existing_name_merges()
    print("✓ test_rename_tag_to_existing_name_merges")
    test_tag_rename_api_reports_merge()
    print("✓ test_tag_rename_api_reports_merge")
    test_rename_type_to_existing_name_merges()
    print("✓ test_rename_type_to_existing_name_merges")
    test_type_rename_api_reports_merge()
    print("✓ test_type_rename_api_reports_merge")
    test_new_card_needs_owner_and_defaults_to_current_user()
    print("✓ test_new_card_needs_owner_and_defaults_to_current_user")
    test_cli_add_defaults_owner_to_saved_user_name()
    print("✓ test_cli_add_defaults_owner_to_saved_user_name")
    test_rename_tag_that_is_only_used_by_items()
    print("✓ test_rename_tag_that_is_only_used_by_items")
    test_rename_member_updates_catalog_and_owners()
    print("✓ test_rename_member_updates_catalog_and_owners")
