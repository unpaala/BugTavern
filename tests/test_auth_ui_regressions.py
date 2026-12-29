# -*- coding: utf-8 -*-
"""会话 Cookie 权威、唯一身份、弹窗过期响应、默认根私有文件共存与 CLI 坏清单提示。

全部隔离临时目录 + 合成数据；不碰真实配置与真实台账。
"""
from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")


@contextlib.contextmanager
def _env(*, data_dir=False):
    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR",
            "BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT"]
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_auth_ui_") as root:
        os.environ["LOCALAPPDATA"] = os.path.join(root, "localappdata")
        os.makedirs(os.environ["LOCALAPPDATA"], exist_ok=True)
        os.environ["BT_REPOSITORY_ROOT"] = os.path.join(root, "repos")
        os.makedirs(os.environ["BT_REPOSITORY_ROOT"], exist_ok=True)
        if data_dir:
            os.environ["BT_DATA_DIR"] = os.path.join(root, "data")
            os.makedirs(os.environ["BT_DATA_DIR"], exist_ok=True)
        else:
            os.environ.pop("BT_DATA_DIR", None)
        for k in ("BT_ACTOR", "BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT"):
            os.environ.pop(k, None)
        try:
            yield root
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            gc.collect()


def _j(body):
    return json.loads(body.decode("utf-8"))


def _session_fixture():
    """bob 是 A 的创建人/管理员，alice 是 B 的创建人/管理员；两人都不是对方仓库成员。"""
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    us = UserSettings()
    us.save(user_name="alice")
    ws = Workspaces()
    ms = MultiStore(ws, settings=us)
    ms.add_user("bob")
    ms.add_user("Hera", "agent")
    ms.add_project(Project(code="A", name="A"), creator="bob")
    ms.add_project(Project(code="B", name="B"), creator="alice")
    ms.add_member("A", "Hera")
    ms.add_member("B", "Hera")
    board = ItemBoard(ms, lambda: "2026-01-01T10:00:00")
    ca = board.create("A", "A 仓库卡片", actor="bob", owner="bob")
    cb = board.create("B", "Bsecret", actor="alice", owner="alice")
    board.comment(ca.id, "PrivateCommentA", actor="Hera", project="A")
    board.comment(cb.id, "PrivateCommentB", actor="Hera", project="B")
    return us, ms, ca, cb


def test_two_independent_cookie_sessions_are_isolated_and_membership_checked():
    from adapters import read_state
    from adapters.web_api import Api

    with _env():
        us, ms, ca, cb = _session_fixture()
        api = Api(ms)
        st, body, _ct, hdr = api.post("/api/auth/login", {"name": "bob"})
        assert st == 200, body
        ck_b = hdr["Set-Cookie"].split(";")[0]
        st, body, _ct, hdr = api.post("/api/auth/login", {"name": "alice"})
        assert st == 200, body
        ck_a = hdr["Set-Cookie"].split(";")[0]
        # 全局记住的上次登录用户只剩 alice；bob 的会话设置仍必须显示 bob
        assert us.load()["user_name"] == "alice"
        st, body = api.handle("/api/settings", headers={"Cookie": ck_b})
        sb = _j(body)
        assert st == 200 and sb["user_name"] == "bob" and sb["system"]["actor"] == "bob", sb
        assert sb["system"]["is_system_admin"] is False, sb
        st, body = api.handle("/api/settings", headers={"Cookie": ck_a})
        sa = _j(body)
        assert st == 200 and sa["user_name"] == "alice" and sa["system"]["actor"] == "alice", sa
        assert sa["system"]["is_system_admin"] is True, sa
        st, body = api.handle("/api/auth/status", headers={"Cookie": ck_b})
        stb = _j(body)
        assert st == 200 and stb["authenticated"] is True and stb["user"] == "bob" and stb["last_user"] == "bob", stb

        # 两个 Cookie 各按自己身份取可见仓库：bob 普通用户只见 A；alice 系统管理员可见已登记 A、B
        st, body = api.handle("/api/projects", headers={"Cookie": ck_b})
        assert st == 200 and [p["code"] for p in _j(body)] == ["A"], body
        st, body = api.handle("/api/projects", headers={"Cookie": ck_a})
        assert st == 200 and [p["code"] for p in _j(body)] == ["A", "B"], body
        for path in ("/api/board?actor=alice", "/api/feed?actor=alice",
                     "/api/unread?actor=alice", "/api/board?project=B",
                     "/api/item?id=1&project=B", "/api/tags?project=B",
                     "/api/types?project=B", "/api/members?project=B",
                     "/api/stats?project=B"):
            st, body = api.handle(path, headers={"Cookie": ck_b})
            assert st == 403, (path, st, body)
        st, body = api.handle("/api/board?actor=bob", headers={"Cookie": ck_a})
        assert st == 403, (st, body)

        # 未读：bob 只拿 A 的；alice（系统管理员）能看到 A、B 两边未读；bob 带 actor=alice 仍 403
        st, body = api.handle("/api/unread?actor=bob", headers={"Cookie": ck_b})
        assert st == 200, (st, body)
        blob_b = body.decode("utf-8")
        assert "PrivateCommentA" in blob_b and "Bsecret" not in blob_b and "PrivateCommentB" not in blob_b, blob_b
        st, body = api.handle("/api/unread", headers={"Cookie": ck_b})
        blob_b2 = body.decode("utf-8")
        assert st == 200 and "PrivateCommentA" in blob_b2 and "Bsecret" not in blob_b2 and "PrivateCommentB" not in blob_b2, blob_b2
        st, body = api.handle("/api/unread?actor=alice", headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        blob_a = body.decode("utf-8")
        assert "Bsecret" in blob_a and "PrivateCommentB" in blob_a and "PrivateCommentA" in blob_a, blob_a

        # 已读写入：会话 Cookie 权威 + 成员校验；bob 不能借 actor=alice 标 alice 的卡或非成员仓库
        for payload in (
            {"id": cb.id.lstrip("#"), "project": "B", "actor": "bob"},
            {"id": cb.id.lstrip("#"), "project": "B", "actor": "alice"},
            {"id": ca.id.lstrip("#"), "project": "A", "actor": "alice"},
        ):
            st, body = api.post("/api/item/read", payload, headers={"Cookie": ck_b})
            assert st == 403, (payload, st, body)
        assert read_state.last_read("alice", "B", cb.id) == ""
        assert read_state.last_read("bob", "A", ca.id) == ""
        assert read_state.last_read("bob", "B", cb.id) == ""
        # bob 正常读自己的 A 卡 → 只写 bob 的读点，A 未读清除；B 的 alice 未读不受影响
        st, body = api.post("/api/item/read", {"id": ca.id.lstrip("#"), "project": "A", "actor": "bob"},
                            headers={"Cookie": ck_b})
        assert st == 200, (st, body)
        assert read_state.last_read("bob", "A", ca.id) != ""
        assert read_state.last_read("alice", "B", cb.id) == ""
        st, body = api.handle("/api/unread?actor=bob", headers={"Cookie": ck_b})
        assert st == 200 and _j(body) == [], body
        st, body = api.handle("/api/unread?actor=alice", headers={"Cookie": ck_a})
        assert st == 200 and "Bsecret" in body.decode("utf-8") and "PrivateCommentB" in body.decode("utf-8"), body
        # alice 读自己的 B 卡：B 未读清除，A 未读仍在（她的读点是分开的）
        st, body = api.post("/api/item/read", {"id": cb.id.lstrip("#"), "project": "B", "actor": "alice"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        assert read_state.last_read("alice", "B", cb.id) != ""
        st, body = api.handle("/api/unread?actor=alice", headers={"Cookie": ck_a})
        blob_a2 = body.decode("utf-8")
        assert st == 200 and "Bsecret" not in blob_a2 and "PrivateCommentA" in blob_a2, blob_a2
        # 系统管理员可标非成员仓库 A 的卡为已读（不因此加入 A 成员）
        st, body = api.post("/api/item/read", {"id": ca.id.lstrip("#"), "project": "A", "actor": "alice"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        assert [m["name"] for m in _j(api.handle("/api/members?project=A", headers={"Cookie": ck_a})[1])] == [
            "bob", "Hera"]
        st, body = api.handle("/api/unread?actor=alice", headers={"Cookie": ck_a})
        assert st == 200 and _j(body) == [], body

        # 写操作（默认 owner / 设置里的用户名）也按本会话身份，不拿另一会话的全局记住值
        st, body = api.post("/api/item", {"project": "A", "title": "bob 新卡"}, headers={"Cookie": ck_b})
        assert st == 200 and _j(body)["owner"] == "bob", body
        st, body = api.post("/api/settings", {"user_name": "alice"}, headers={"Cookie": ck_b})
        assert st == 403, (st, body)
        st, body = api.post("/api/settings", {"locale": "zh-TW"}, headers={"Cookie": ck_b})
        assert st == 200 and _j(body)["user_name"] == "bob" and _j(body)["locale"] == "zh-TW", body
        assert us.load()["user_name"] == "alice", "会话改设置不能覆盖记住的上次登录用户"
        st, body = api.post("/api/settings", {"user_name": "bob", "locale": "zh-CN"}, headers={"Cookie": ck_b})
        assert st == 200 and _j(body)["user_name"] == "bob", body
        assert us.load()["user_name"] == "alice"

        # bob 退出只影响自己的会话；记住的 last_user 是本会话 bob；alice 的 Cookie 仍正常
        st, body, _ct, hdr = api.post("/api/auth/logout", {}, headers={"Cookie": ck_b})
        dout = _j(body)
        assert st == 200 and dout["authenticated"] is False and dout["last_user"] == "bob", dout
        assert us.load()["user_name"] == ""
        st, body = api.handle("/api/projects")
        assert st == 401, (st, body)
        st, body = api.handle("/api/settings", headers={"Cookie": ck_a})
        assert st == 200 and _j(body)["user_name"] == "alice", body
        st, body = api.handle("/api/projects", headers={"Cookie": ck_a})
        assert st == 200 and [p["code"] for p in _j(body)] == ["A", "B"], body

        # 无效 Cookie 不退回记住的登录用户；无 Cookie 的显式 actor（AI / 脚本）仍可用
        st, body = api.handle("/api/projects", headers={"Cookie": "bt_user=nobody"})
        assert st == 401, (st, body)
        st, body = api.handle("/api/board?project=A", headers={"X-BT-Actor": "Hera"})
        assert st == 200, (st, body)

        # CLI --as 身份完全不被 HTTP 会话改动影响
        from adapters import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["--as", "Hera", "ls", "-p", "A"])
        assert rc == 0 and "A 仓库卡片" in out.getvalue(), (rc, out.getvalue(), err.getvalue())
        ms.clear_cache()
        gc.collect()


def test_ui_modal_cache_guards_for_stale_types_tags_members_and_detail():
    src = open(APP_JS, encoding="utf-8").read()

    def block(start, end):
        a = src.index(start)
        b = src.index(end, a + len(start))
        return src[a:b]

    for fn in ("refreshNewTypes", "refreshNewTags"):
        b = block("async function %s(" % fn, "\nasync function ")
        for needle in ("const ep = state.sessionEpoch", "const modalEp = state.newModalSeq",
                       "state.newTypesReq" if fn == "refreshNewTypes" else "state.newTagsReq",
                       "modalEp === state.newModalSeq", "sessionStale(ep)", 'form.project.value || "").trim() === token'):
            assert needle in b, "%s 缺少过期响应守卫：%s" % (fn, needle)
    b = block("async function refreshNewMembers(", "\n/*筛选后只剩一两行时")
    for needle in ("const ep = state.sessionEpoch", "const modalEp = state.newModalSeq",
                   "state.newMembersReq", "modalEp !== state.newModalSeq", "sessionStale(ep)",
                   'form.project.value || "").trim() !== token'):
        assert needle in b, "refreshNewMembers 缺少守卫：%s" % needle
    b = block("async function refreshDetailTags(", "\n/*筛选后只剩一两行时")
    for needle in ("const ep = state.sessionEpoch", "state.detailTagsReq", "state.cur !== d",
                   "sessionStale(ep)"):
        assert needle in b, "refreshDetailTags 缺少守卫：%s" % needle
    open_new = block("function openNew()", "\nfunction closeNew()")
    assert "state.newModalSeq = (state.newModalSeq || 0) + 1" in open_new
    close_new = block("function closeNew()", "\n/*新建卡片的灵感开关")
    assert "state.newModalSeq = (state.newModalSeq || 0) + 1" in close_new
    assert '"#newTypes"' in close_new or '"#newTypes"' in src[src.index("function clearUserCaches()"):src.index("function sessionStale")]
    # loadSettings 取会话 actor，不把全局记住的 user_name 当当前用户
    b = block("async function loadSettings()", "\n/*点顶部页签切换视图时")
    assert "state.userName = sys.actor || s.user_name" in b
    # openDetail / closeDetail 也有代际
    b = block("async function openDetail(", "\n/* 详情板块头")
    assert "state.detailSeq" in b and "const stale = () =>" in b
    b = block("function closeDetail(", "\n/* ---------- 更新")
    assert "state.detailSeq" in b and "state.detailTagsReq" in b


def test_restore_default_allows_private_files_and_still_blocks_real_conflicts():
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    from adapters.sqlite_repo import SqliteStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    with _env() as root:
        default = dd.default_data_dir()
        us = UserSettings()
        us.save(user_name="alice")
        ms = MultiStore(Workspaces(), settings=us)
        ms.set_actor("alice")
        # 要验证数据目录内旧布局仓库的迁移，显式建在默认数据目录下 projects/A
        ms.add_project(Project(code="A", name="A"),
                       db_path=os.path.join(default, "projects", "A"), creator="alice")
        board = ItemBoard(ms, lambda: "2026-01-01T10:00:00")
        board.create("A", "A 卡", actor="alice", owner="alice")
        ms.clear_cache()
        gc.collect()
        # 默认 BugTavern_System 文件夹里的其它内容随文件夹整体迁移（不删）
        with open(os.path.join(default, "private.txt"), "w", encoding="utf-8") as f:
            f.write("PRIVATE-KEEP")
        os.makedirs(os.path.join(default, "private_dir", "nested"), exist_ok=True)
        with open(os.path.join(default, "private_dir", "nested", "note.txt"), "w", encoding="utf-8") as f:
            f.write("PRIVATE-SUB")
        os.makedirs(os.path.join(default, "empty_private"), exist_ok=True)
        unreg = os.path.join(default, "projects", "U", "issues.db")
        SqliteStore(unreg)
        gc.collect()

        parent = os.path.join(root, "custom")
        custom = dd.resolve_target_dir(parent)
        res = dd.migrate_data_dir(parent, close_cb=lambda: None)
        assert res["ok"] is True and res["to"] == custom
        assert os.path.isfile(os.path.join(custom, "system.db"))
        assert open(os.path.join(custom, "private.txt"), encoding="utf-8").read() == "PRIVATE-KEEP"
        assert os.path.isdir(os.path.join(custom, "empty_private"))
        assert os.path.isfile(os.path.join(custom, "projects", "U", "issues.db"))
        assert not os.path.exists(default)
        assert sorted(os.listdir(dd.parent_dir())) == ["location.json"]

        # 恢复默认：整体迁回默认 BugTavern_System，文件夹内容（含私有文件 / 空目录）原样回来
        res2 = dd.restore_default(close_cb=lambda: None)
        assert res2["ok"] is True and res2["restored_default"] is True, res2
        assert dd.resolve_data_dir() == default
        assert os.path.normcase(json.load(open(dd.location_file(), encoding="utf-8"))["data_dir"]) == os.path.normcase(default)
        assert not os.path.exists(custom)
        assert open(os.path.join(default, "private.txt"), encoding="utf-8").read() == "PRIVATE-KEEP"
        assert open(os.path.join(default, "private_dir", "nested", "note.txt"), encoding="utf-8").read() == "PRIVATE-SUB"
        assert os.path.isdir(os.path.join(default, "empty_private")), "空目录随文件夹整体迁回"
        assert os.path.isfile(os.path.join(default, "system.db"))
        assert os.path.isfile(os.path.join(default, "projects", "A", "issues.db"))
        assert os.path.isfile(unreg)

        # 用户选的父目录里有无关文件（在 BugTavern_System 文件夹之外）允许迁移且原位保留
        custom2_parent = os.path.join(root, "custom_with_private")
        custom2 = dd.resolve_target_dir(custom2_parent)
        os.makedirs(custom2_parent)
        with open(os.path.join(custom2_parent, "private2.txt"), "w", encoding="utf-8") as f:
            f.write("TARGET-PRIVATE")
        res3 = dd.migrate_data_dir(custom2_parent, close_cb=lambda: None)
        assert res3["ok"] is True and dd.resolve_data_dir() == custom2
        assert open(os.path.join(custom2_parent, "private2.txt"), encoding="utf-8").read() == "TARGET-PRIVATE"
        assert os.path.isfile(os.path.join(custom2, "system.db"))
        assert open(os.path.join(custom2, "private.txt"), encoding="utf-8").read() == "PRIVATE-KEEP"

        # 真实冲突（目标 BugTavern_System 已有 system.db / 同路径仓库库）仍阻止且指针不动
        bad_parent = os.path.join(root, "real_conflict")
        bad = dd.resolve_target_dir(bad_parent)
        os.makedirs(bad)
        with open(os.path.join(bad, "system.db"), "w", encoding="utf-8") as f:
            f.write("x")
        try:
            dd.migrate_data_dir(bad_parent)
        except ValueError as e:
            assert "冲突" in str(e), e
        else:
            raise AssertionError("目标已有 system.db 应阻止")
        assert dd.resolve_data_dir() == custom2
        bad2_parent = os.path.join(root, "real_conflict2")
        bad2 = dd.resolve_target_dir(bad2_parent)
        os.makedirs(os.path.join(bad2, "projects", "A"))
        with open(os.path.join(bad2, "projects", "A", "issues.db"), "w", encoding="utf-8") as f:
            f.write("x")
        try:
            dd.migrate_data_dir(bad2_parent)
        except ValueError as e:
            assert "冲突" in str(e), e
        else:
            raise AssertionError("目标已有同项目库应阻止")
        assert dd.resolve_data_dir() == custom2


def _cli(argv):
    from adapters import cli
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue()


def test_cli_reports_corrupt_config_before_login_for_plain_and_as_commands():
    from adapters import data_dir as dd

    with _env(data_dir=True):
        legacy = os.environ["BT_DATA_DIR"]
        with open(os.path.join(legacy, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"user_name": "alice", "members": [{"name": "alice", "kind": "user"},
                                                         {"name": "Hera", "kind": "agent"}]}, f)
        with open(os.path.join(legacy, "workspaces.json"), "w", encoding="utf-8") as f:
            f.write('{"projects": [{"code": "A"')
        for argv in (["project", "ls"], ["--as", "Hera", "project", "ls"]):
            rc, out, err = _cli(argv)
            assert rc != 0, (argv, rc, out, err)
            assert "旧配置损坏" in err and "workspaces.json" in err, (argv, rc, out, err)
            assert "请先选择用户名登录" not in err, (argv, rc, out, err)
        assert not os.path.exists(os.path.join(legacy, "system.db"))
        assert os.path.isfile(os.path.join(legacy, "settings.json"))
        assert os.path.isfile(os.path.join(legacy, "workspaces.json"))
        assert dd.resolve_data_dir() == os.path.abspath(legacy)


def _main():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                                  # noqa: BLE001
            import traceback
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
            traceback.print_exc()
    print("\n%d/%d 通过" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    _main()
