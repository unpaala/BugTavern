# -*- coding: utf-8 -*-
"""重新设计用户名系统。

 · 用户先登记进**全局用户池**（设置 → 个人信息 → 用户管理），分 普通用户 / AI Agent 两种；
 · 仓库成员只能从池子里加 / 减，不能在仓库里凭空建新名字；
 · 每个仓库至少保留一个成员；新建仓库默认把当前用户（设置里的用户名）加进去；
 · 设置里的用户名一定是池子里的普通用户，不能删、不能改成 AI Agent；
 · 只有 AI Agent 用户右键才有「查看提示词」；
 · 在池子里改名 = 所有仓库的成员 + 卡片的指派一起换；改成已有名字 = 合并（同标签 / 类型说明）；
 · 升级时把各仓库已有成员并进池子（按名字去重），老库照常可用。

全部用临时目录，不碰真实配置 / 真库。既可以直接跑（python tests/test_user_pool.py），
函数也可以被 pytest 挨个挑着跑。
"""
from __future__ import annotations

import gc
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from core.projects import members as mem                              # noqa: E402
from core.items.use_case import ItemBoard                             # noqa: E402
from core.projects.model import Project                               # noqa: E402


def _expect_error(fn, *args, needle: str = "", **kw):
    """fn 应当抛 ValueError（或 KeyError），且报错里带 needle；不抛 / 抛错种类不对都算失败。"""
    try:
        fn(*args, **kw)
    except (ValueError, KeyError) as e:
        assert needle in str(e), "报错里应该有 %r：%s" % (needle, e)
        return e
    raise AssertionError("应该拒绝：%r %r" % (args, kw))


# ---------- 1. 纯规则（core，不碰 IO） ----------
def test_core_pool_normalize_and_merge():
    """池子规整：名字 / 类型不合法的丢掉，重名去重；用户名那位一定是普通用户且一定在池子里。"""
    pool = mem.normalize_pool([
        {"name": "unpaala", "kind": "agent"},        # 用户名却是 AI Agent → 拉回普通用户
        {"name": " Reviewer ", "kind": "agent"},
        {"name": "Reviewer", "kind": "agent"},           # 重名（去掉首尾空白后相同）→ 去重
        {"name": "x" * 41},                          # 名字不合法 → 丢
        {"name": "", "kind": "agent"},               # 空名 → 丢
        {"name": "张三", "kind": "robot"},           # 类型不认识 → 按普通用户
        "李四",                                      # 裸字符串也认（普通用户）
    ], self_name="unpaala")
    assert [(u.name, u.kind) for u in pool] == [
        ("unpaala", "user"), ("Reviewer", "agent"), ("张三", "user"), ("李四", "user")], pool

    # 用户名不在池子里 → 补一个普通用户；没设用户名就不补
    pool2 = mem.normalize_pool([{"name": "Reviewer", "kind": "agent"}], self_name="me")
    assert [(u.name, u.kind) for u in pool2] == [("Reviewer", "agent"), ("me", "user")]
    assert [u.name for u in mem.normalize_pool(None)] == []
    assert [u.name for u in mem.normalize_pool([], self_name="")] == []

    # 升级迁移：各仓库成员按名字并进池子（缺的才加、先见在前），已有的类型不动
    pool = mem.normalize_pool([{"name": "unpaala", "kind": "user"}, {"name": "Reviewer", "kind": "agent"}])
    merged, added = mem.merge_pool(pool, ["unpaala", "Rook", "Scout", "Reviewer", "Rook"])
    assert added == 2, added
    assert [(u.name, u.kind) for u in merged] == [
        ("unpaala", "user"), ("Reviewer", "agent"), ("Rook", "user"), ("Scout", "user")]
    # 幂等：再并一次什么都没加；入参不被改
    again, added2 = mem.merge_pool(merged, ["unpaala", "Rook", "Scout", "Reviewer"])
    assert added2 == 0 and again == merged
    assert len(pool) == 2

    # 给仓库成员标类型：池子里没有的名字按普通用户（升级中途 / 手改过配置）
    assert mem.member_kinds(merged, ["Reviewer", "Scout", "陌生人"]) == {
        "Reviewer": "agent", "Scout": "user", "陌生人": "user"}
    assert mem.kind_label("agent") == "AI Agent" and mem.kind_label("user") == "普通用户"


def _kinds(pool):
    return [(u.name, u.kind) for u in pool]


def test_core_pool_edit_rules():
    """池子的增 / 改名 / 改类型 / 删，和「我的用户名」的不变量（全部是纯规则）。"""
    base = [{"name": "unpaala", "kind": "user"}, {"name": "Reviewer", "kind": "agent"}]
    me = {"self_name": "unpaala"}

    # 新增：默认普通用户，可指定 AI Agent；重名 / 只差大小写 / 名字不合法 / 类型不认识都拒
    pool = mem.normalize_pool(base, self_name="unpaala")
    pool = mem.add_user(pool, "Scout")
    pool = mem.add_user(pool, " Rook ", "agent")
    assert _kinds(pool) == [("unpaala", "user"), ("Reviewer", "agent"),
                            ("Scout", "user"), ("Rook", "agent")]
    assert len(base) == 2 and base[0] == {"name": "unpaala", "kind": "user"}, "入参不被改"
    _expect_error(mem.add_user, pool, "Reviewer", needle="Reviewer")
    _expect_error(mem.add_user, pool, "reviewer", needle="Reviewer")          # 只差大小写也算重名
    _expect_error(mem.add_user, pool, "", needle="1–40")
    _expect_error(mem.add_user, pool, "a,b", needle="逗号")
    _expect_error(mem.add_user, pool, "张三", "robot", needle="AI Agent")
    assert mem.to_dicts(pool)[1] == {"name": "Reviewer", "kind": "agent"}  # 出口才转 dict

    # 改名：原位换成新名字（位置、类型不变）
    pool, merged = mem.rename_user(pool, "Scout", "Kass")
    assert merged is False
    assert _kinds(pool) == [("unpaala", "user"), ("Reviewer", "agent"),
                            ("Kass", "user"), ("Rook", "agent")]
    # 改成已有名字 = 合并：被改名的删掉，已有的位置 / 类型不变
    merged_pool, merged = mem.rename_user(pool, "Kass", "Reviewer")
    assert merged is True
    assert _kinds(merged_pool) == [("unpaala", "user"), ("Reviewer", "agent"), ("Rook", "agent")]
    # 改成同名 = 空操作；只差大小写的已有名字 / 不合法 / 不存在 都拒
    same, merged = mem.rename_user(pool, "Kass", "Kass")
    assert merged is False and same == pool and same is not pool
    _expect_error(mem.rename_user, pool, "Kass", "reviewer", needle="Reviewer")
    _expect_error(mem.rename_user, pool, "Kass", "a,b", needle="逗号")
    _expect_error(mem.rename_user, pool, "不存在", "x", needle="不存在")

    # 我的用户名改名：原位跟着换；并进已有的普通用户 = 合并；并进 AI Agent = 拒
    mine, merged = mem.rename_user(pool, "unpaala", "boss", **me)
    assert merged is False and _kinds(mine)[0] == ("boss", "user") and len(mine) == 4
    mine, merged = mem.rename_user(pool, "unpaala", "Kass", **me)
    assert merged is True and _kinds(mine) == [("Reviewer", "agent"), ("Kass", "user"),
                                               ("Rook", "agent")], "被并掉的删掉，其余位置不变"
    _expect_error(mem.rename_user, pool, "unpaala", "Reviewer", needle="普通用户", **me)
    # 别人并进「我」：可以，我还是普通用户
    mine, merged = mem.rename_user(pool, "Rook", "unpaala", **me)
    assert merged is True and _kinds(mine) == [("unpaala", "user"), ("Reviewer", "agent"),
                                               ("Kass", "user")]

    # 改类型：我的用户名不能改成 AI Agent；类型只认 user / agent
    flipped = mem.set_user_kind(pool, "Kass", "agent", **me)
    assert _kinds(flipped)[2] == ("Kass", "agent") and _kinds(pool)[2] == ("Kass", "user")
    mem.set_user_kind(pool, "Reviewer", "user", **me)                    # AI Agent 改回普通用户：可以
    _expect_error(mem.set_user_kind, pool, "unpaala", "agent", needle="普通用户", **me)
    _expect_error(mem.set_user_kind, pool, "Kass", "robot", needle="AI Agent", **me)
    _expect_error(mem.set_user_kind, pool, "不存在", "agent", needle="不存在", **me)

    # 删除：我的用户名不能删；还被仓库引用的不能删（报错里列出是哪些仓库）；没引用的才能删
    _expect_error(mem.remove_user, pool, "unpaala", needle="不能删除", **me)
    _expect_error(mem.remove_user, pool, "Reviewer", needle="2 个仓库", **me,
                  in_projects=("DemoApp", "BugTavern"))
    _expect_error(mem.remove_user, pool, "Reviewer", needle="DemoApp、BugTavern", **me,
                  in_projects=("DemoApp", "BugTavern"))
    _expect_error(mem.remove_user, pool, "不存在", needle="不存在", **me)
    gone = mem.remove_user(pool, "Reviewer", in_projects=(), **me)
    assert [u.name for u in gone] == ["unpaala", "Kass", "Rook"] and len(pool) == 4

    # 用户名框 = 切换「我是谁」：不在池子里就建一个普通用户；旧名字留在池子里当普通用户；
    # 是 AI Agent 的名字不能当我的用户名；清空用户名不动池子
    switched = mem.set_self(pool, "新来的")
    assert _kinds(switched) == _kinds(pool) + [("新来的", "user")]
    assert mem.set_self(pool, "Kass") == pool
    assert mem.set_self(pool, "") == pool
    _expect_error(mem.set_self, pool, "Reviewer", needle="普通用户")

    # 仓库成员：最后一个不能移除（报错里带仓库名）；多于一个时可以
    _expect_error(mem.check_removable, ["unpaala"], "unpaala", "probe", needle="至少保留一个成员")
    _expect_error(mem.check_removable, ["unpaala"], "unpaala", "probe", needle="probe")
    mem.check_removable(["unpaala", "Reviewer"], "Reviewer", "probe")


# ---------- 2. 存盘：settings.json 里的用户池 ----------
def test_settings_keep_pool_and_self_invariant():
    """用户池 / 偏好存在数据目录 system.db 的 settings 表（旧 settings.json 自动迁入）；
 首个普通用户 = 系统管理员；登录用户名一定是池里的普通用户。"""
    from adapters.system_db import SystemDB
    from adapters.user_settings import UserSettings

    def _names(d):
        return [(m["name"], m["kind"]) for m in d["members"]]

    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "settings.json")
        us = UserSettings(path)
        assert us.db_path == os.path.join(td, "system.db")
        # 老配置（没有 members）：读出来池子是空的，程序照常起
        assert us.load()["members"] == [] and us.load()["user_name"] == ""
        us.save(user_name="unpaala", last_attach_dir=r"D:\附件")
        d = us.load()
        assert d["members"] == [{"name": "unpaala", "kind": "user"}], "首个普通用户自动进池子"
        assert d["user_name"] == "unpaala" and d["last_attach_dir"] == r"D:\附件"
        assert d["system_admin"] == "unpaala", "首个普通用户成为系统管理员"
        assert SystemDB(us.db_path).settings_all()["members"] == [
            {"name": "unpaala", "kind": "user"}], "落盘在 system.db"
        assert not os.path.exists(path), "新库不再写旧 settings.json"

        # 存池子：裸字符串 / 没写类型都按普通用户；其它键不丢
        us.save(members=[{"name": "unpaala", "kind": "user"},
                         {"name": "Reviewer", "kind": "agent"}, "李四"])
        d = us.load()
        assert _names(d) == [("unpaala", "user"), ("Reviewer", "agent"), ("李四", "user")]
        assert d["last_attach_dir"] == r"D:\附件"
        us.save(ledger_template="模板 {owner}")
        d = us.load()
        assert d["ledger_template"] == "模板 {owner}" and len(d["members"]) == 3

        # 不变量：我的用户名不能从池子里删掉、不能改成 AI Agent；被拒时库里一个字不动
        before = SystemDB(us.db_path).settings_all()
        _expect_error(us.save, members=[{"name": "Reviewer", "kind": "agent"}],
                      needle="不能从用户池里删掉")
        _expect_error(us.save, members=[{"name": "unpaala", "kind": "agent"},
                                        {"name": "Reviewer", "kind": "agent"}], needle="普通用户")
        assert SystemDB(us.db_path).settings_all() == before

        # 登录用户名只能是池里的普通用户；非首个普通用户不能直接登录，得先由系统管理员加进池子
        _expect_error(us.save, user_name="Reviewer", needle="普通用户")
        _expect_error(us.save, user_name="新名字", needle="不在用户池里")
        us.save(members=[{"name": "unpaala", "kind": "user"},
                         {"name": "Reviewer", "kind": "agent"},
                         {"name": "李四", "kind": "user"},
                         {"name": "新名字", "kind": "user"}])
        us.save(user_name="新名字")
        d = us.load()
        assert d["user_name"] == "新名字" and len(d["members"]) == 4
        us.save(user_name="")
        d = us.load()
        assert d["user_name"] == "" and len(d["members"]) == 4
        _expect_error(us.save, user_name="a,b", needle="逗号")

        # 系统管理员保护：不能从池子删、不能改成 AI Agent
        _expect_error(us.save, members=[{"name": "新名字", "kind": "user"}],
                      needle="不能从用户池删除")
        _expect_error(us.save, members=[{"name": "unpaala", "kind": "agent"},
                                        {"name": "新名字", "kind": "user"}], needle="普通用户")

        # 换管理员：显式交接 system_admin（MultiStore.rename_user 也会同步）
        us.save(members=[{"name": "老板", "kind": "user"}, {"name": "Reviewer", "kind": "agent"}],
                user_name="老板", system_admin="老板")
        d = us.load()
        assert d["user_name"] == "老板" and d["system_admin"] == "老板"
        assert _names(d) == [("老板", "user"), ("Reviewer", "agent")]

        # 旧 settings.json 里的坏数据：程序照样起得来（坏条目丢掉，用户名标成 AI Agent 的拉回普通用户）
        td2 = os.path.join(td, "corrupt")
        os.makedirs(td2)
        p2 = os.path.join(td2, "settings.json")
        with open(p2, "w", encoding="utf-8") as f:
            json.dump({"user_name": "me", "members": [{"name": "me", "kind": "agent"},
                                                      {"name": "ok"}, {"name": ""},
                                                      {"nope": 1}, {"name": "x" * 41},
                                                      None, ["x"]]}, f)
        us2 = UserSettings(p2)
        d2 = us2.load()
        assert _names(d2) == [("me", "user"), ("ok", "user")], d2
        assert d2["system_admin"] == "me"
        assert not os.path.exists(p2), "迁移后旧 JSON 已删"

# ---------- 3. 多库路由：升级迁移 / 仓库成员 / 池子联动 ----------
def _close(store) -> None:
    """Windows：sqlite 连接靠 GC 关闭；临时目录删除前先回收，否则报文件占用。"""
    store._cache.clear()
    gc.collect()


def _add(store, code: str, td: str) -> None:
    store.add_project(Project(code=code, name=code), db_path=os.path.join(td, "projects", code))


def _names(store, code: str) -> list[str]:
    return [m["name"] for m in store.list_members(code)]


def test_upgrade_merges_repo_members_into_pool():
    """升级：各仓库已有成员按名字去重并进全局用户池（默认普通用户，不猜类型）；
 没有成员的老仓库补上当前用户；幂等、不碰不在的库文件。"""
    from adapters.multi_store import MultiStore
    from adapters.sqlite_repo import SqliteStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces

    with tempfile.TemporaryDirectory() as td:
        # 升级前的样子：settings.json 里只有 user_name，成员各仓库自己管
        ws = Workspaces(os.path.join(td, "workspaces.json"))
        for code, names in (("alpha", ["unpaala", "Rook", "Scout"]),
                            ("beta", ["Scout", "unpaala", "Reviewer"]),
                            ("gamma", [])):
            db = os.path.join(td, "projects", code, "issues.db")
            st = SqliteStore(db)
            for n in names:
                st.add_member(n)
            ws.add(code, code, db)
            del st
        gc.collect()
        spath = os.path.join(td, "settings.json")
        with open(spath, "w", encoding="utf-8") as f:
            json.dump({"user_name": "unpaala", "ledger_template": "我的模板"}, f)

        us = UserSettings(spath)
        ms = MultiStore(ws, settings=us)
        users = {u["name"]: u for u in ms.list_users()}
        assert list(users) == ["unpaala", "Rook", "Scout", "Reviewer"], "按名字去重，先见的在前"
        assert all(u["kind"] == "user" for u in users.values()), "存量成员默认按普通用户迁入，不猜类型"
        assert users["unpaala"]["self"] is True, "用户名那一位标成「我」"
        assert not any(users[n]["self"] for n in ("Rook", "Scout", "Reviewer"))
        assert users["unpaala"]["kind_label"] == "普通用户"
        assert users["Rook"]["projects"] == ["alpha"]
        assert users["Scout"]["projects"] == ["alpha", "beta"]
        assert users["Reviewer"]["projects"] == ["beta"]
        assert _names(ms, "alpha") == ["unpaala", "Rook", "Scout"], "仓库自己的清单和顺序原样"
        assert _names(ms, "gamma") == ["unpaala"], "没有成员的老仓库补上当前用户"
        raw = us.load()
        assert raw["ledger_template"] == "我的模板", "配置里别的键不丢"
        assert [m["name"] for m in raw["members"]] == ["unpaala", "Rook", "Scout", "Reviewer"]
        assert not os.path.exists(spath), "旧 settings.json 已合并进 system.db"
        assert users["unpaala"]["system_admin"] is True, "本机原用户名接管系统管理员"

        # 老卡片照常可用：升级前指派给谁还是谁
        board = ItemBoard(ms, lambda: "2026-12-01T10:00:00")
        old = board.create("alpha", "升级前就有的卡", actor="Scout", owner="Scout")
        assert ms.get(old.id, "alpha").owner == "Scout"

        # 用户把 Reviewer 改成 AI Agent → 重启后类型还在；删掉的（没被仓库引用）不会被加回来
        ms.set_user_kind("Reviewer", "agent")
        ms.add_user("临时")
        ms.remove_user("临时")
        _close(ms)
        ms2 = MultiStore(ws, settings=us)
        assert [(u["name"], u["kind"]) for u in ms2.list_users()] == [
            ("unpaala", "user"), ("Rook", "user"), ("Scout", "user"), ("Reviewer", "agent")]
        assert {m["name"]: m["kind"] for m in ms2.list_members("beta")} == {
            "Scout": "user", "unpaala": "user", "Reviewer": "agent"}, "仓库成员的类型跟着池子"

        # 再启动一次什么都没变：设置快照一致
        before = us.load()
        _close(ms2)
        ms3 = MultiStore(ws, settings=us)
        assert us.load() == before

        # 库文件不在了（仓库目录被挪走 / 盘没挂上）：跳过它，不报错、也不偷偷建一个空库
        gone = ws.get("gamma")["db"]
        _close(ms3)                                  # 先放手，Windows 才让删文件
        os.remove(gone)
        ms4 = MultiStore(ws, settings=us)
        assert not os.path.exists(gone)
        assert [u["name"] for u in ms4.list_users()] == ["unpaala", "Rook", "Scout", "Reviewer"]
        _close(ms4)


def _store_in(td: str, user_name: str = "unpaala"):
    """临时目录里的一份 MultiStore（设置和仓库都落在 td，不碰真实配置）。"""
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    us = UserSettings(os.path.join(td, "settings.json"))
    if user_name:
        us.save(user_name=user_name)
    return MultiStore(Workspaces(os.path.join(td, "workspaces.json")), settings=us), us


def test_repo_members_come_from_pool_and_last_one_stays():
    """仓库成员只能从用户池里加 / 减；新建仓库默认带当前用户；最后一个成员不能移除。"""
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store_in(td)
        _add(ms, "probe", td)
        # 新建仓库默认把「我的用户名」加进成员（普通用户）
        assert ms.list_members("probe") == [{"name": "unpaala", "kind": "user",
                                             "kind_label": "普通用户", "admin": True,
                                             "system_admin": True, "role": "system_admin",
                                             "count": 0}]
        # 不能在仓库里凭空建新名字：名字得先在用户池里
        _expect_error(ms.add_member, "probe", "张三", needle="用户池")
        assert _names(ms, "probe") == ["unpaala"]
        ms.add_user("张三")
        ms.add_user("Reviewer", "agent")
        assert ms.add_member("probe", "张三") == "张三"
        ms.add_member("probe", "Reviewer")
        ms.add_member("probe", "张三")              # 重复加 = 幂等
        assert [(m["name"], m["kind"]) for m in ms.list_members("probe")] == [
            ("unpaala", "user"), ("张三", "user"), ("Reviewer", "agent")]
        # 池子里新加的人不会自动进任何仓库
        ms.add_user("李四")
        assert _names(ms, "probe") == ["unpaala", "张三", "Reviewer"]

        # 卡片指派给张三；移除成员只是从下拉清单摘掉，卡片 owner 原文保留
        assert [m["admin"] for m in ms.list_members("probe")] == [True, False, False]
        board = ItemBoard(ms, lambda: "2026-12-20T10:00:00")
        card = board.create("probe", "指派给张三", owner="张三")
        assert ms.list_members("probe")[1]["count"] == 1
        _expect_error(ms.remove_member, "probe", "不存在", needle="不存在")
        ms.remove_member("probe", "Reviewer")
        assert _names(ms, "probe") == ["unpaala", "张三"]
        ms.remove_member("probe", "张三")
        assert _names(ms, "probe") == ["unpaala"]
        assert ms.get(card.id, "probe").owner == "张三"
        # 最后一个不能移除（报错带仓库名）
        _expect_error(ms.remove_member, "probe", "unpaala", needle="至少保留一个成员")
        _expect_error(ms.remove_member, "probe", "unpaala", needle="probe")
        assert _names(ms, "probe") == ["unpaala"]
        # 拖动排序照旧
        ms.add_member("probe", "张三"); ms.add_member("probe", "Reviewer")
        assert ms.reorder_members("probe", ["Reviewer", "unpaala", "张三"]) == ["Reviewer", "unpaala", "张三"]
        _close(ms)

        # 没设用户名：新建仓库没有默认成员，也不崩；显式建项目要用户名的检查在 CLI / API 层
        td2 = os.path.join(td, "no-me")
        os.makedirs(td2)
        ms2, _us2 = _store_in(td2, user_name="")
        _add(ms2, "bare", td2)
        assert ms2.list_members("bare") == []
        _close(ms2)


def test_pool_rename_cascades_to_repos_and_cards():
    """池子里改名 = 所有仓库成员 + 所有卡片指派一起换；改成已有名字 = 合并；我的用户名跟着走。"""
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store_in(td)
        for code in ("A", "B", "C"):
            _add(ms, code, td)
        for n, k in (("Reviewer", "agent"), ("Scout", "user"), ("Kass", "user")):
            ms.add_user(n, k)
        ms.add_member("A", "Scout")
        ms.add_member("A", "Kass")
        ms.add_member("A", "Reviewer")
        ms.add_member("B", "Scout")
        ms.add_member("C", "Scout")
        board = ItemBoard(ms, lambda: "2026-12-20T11:00:00")
        a1 = board.create("A", "A 里给 Scout", owner="Scout")
        a2 = board.create("A", "A 里给 Kass", owner="Kass")
        b1 = board.create("B", "B 里给 Scout", owner="Scout")
        c1 = board.create("C", "C 里给 Scout", owner="Scout")
        # C 后来移除了 Scout，旧卡保留原指派（历史 owner）；池里改名仍要级联这张旧卡
        ms.remove_member("C", "Scout")
        assert ms.get(c1.id, "C").owner == "Scout"

        # 改名：所有仓库的成员 + 指派一起换；成员位置 / 类型不变
        assert ms.rename_user("Scout", "Claude") == {"name": "Claude", "merged": False}
        assert _names(ms, "A") == ["unpaala", "Claude", "Kass", "Reviewer"]
        assert _names(ms, "B") == ["unpaala", "Claude"]
        assert _names(ms, "C") == ["unpaala"]
        assert ms.get(a1.id, "A").owner == "Claude"
        assert ms.get(b1.id, "B").owner == "Claude"
        assert ms.get(c1.id, "C").owner == "Claude", "不是成员、只是被指派的也一起换"
        assert ms.get(a2.id, "A").owner == "Kass"
        assert [(u["name"], u["kind"]) for u in ms.list_users()] == [
            ("unpaala", "user"), ("Reviewer", "agent"), ("Claude", "user"), ("Kass", "user")]

        # 改成已有的名字 = 合并：被改名的删掉；已有的位置 / 类型不变，成员和指派并过去
        assert ms.rename_user("Claude", "Kass") == {"name": "Kass", "merged": True}
        assert _names(ms, "A") == ["unpaala", "Kass", "Reviewer"]
        assert _names(ms, "B") == ["unpaala", "Kass"]
        assert ms.get(a1.id, "A").owner == "Kass" and ms.get(b1.id, "B").owner == "Kass"
        assert ms.get(c1.id, "C").owner == "Kass"
        assert [u["name"] for u in ms.list_users()] == ["unpaala", "Reviewer", "Kass"]

        # 同名 = 空操作；AI Agent 改名后还是 AI Agent
        assert ms.rename_user("Kass", "Kass") == {"name": "Kass", "merged": False}
        ms.rename_user("Reviewer", "Athena")
        assert [m["kind"] for m in ms.list_members("A") if m["name"] == "Athena"] == ["agent"]
        # 只差大小写 / 不存在 / 名字不合法都拒，池子不变
        _expect_error(ms.rename_user, "Kass", "kass", needle="Kass")
        _expect_error(ms.rename_user, "不存在", "x", needle="不存在")
        _expect_error(ms.rename_user, "Kass", "a,b", needle="逗号")
        assert [u["name"] for u in ms.list_users()] == ["unpaala", "Athena", "Kass"]

        # 我的用户名在池子里改名 → 设置里的用户名跟着换，仓库成员一起换
        assert ms.rename_user("unpaala", "老板") == {"name": "老板", "merged": False}
        assert us.load()["user_name"] == "老板"
        assert _names(ms, "A") == ["老板", "Kass", "Athena"]
        assert [u for u in ms.list_users() if u["self"]][0]["name"] == "老板"
        # 我的用户名不能并进 AI Agent
        _expect_error(ms.rename_user, "老板", "Athena", needle="普通用户")
        assert us.load()["user_name"] == "老板"
        # 并进已有的普通用户：用户名跟着改成那个，仓库里已有的那位位置不动
        ms.add_user("合伙人")
        assert ms.rename_user("老板", "合伙人") == {"name": "合伙人", "merged": True}
        assert us.load()["user_name"] == "合伙人"
        assert _names(ms, "A") == ["合伙人", "Kass", "Athena"]
        assert _names(ms, "C") == ["合伙人"]
        _close(ms)


def test_pool_delete_blocked_while_repo_member():
    """池子里删人：我的用户名不能删；还是仓库成员的不能删（报出仓库名）；删后卡片 owner 原文保留。"""
    with tempfile.TemporaryDirectory() as td:
        ms, _us = _store_in(td)
        _add(ms, "probe", td)
        ms.add_user("张三")
        ms.add_member("probe", "张三")
        board = ItemBoard(ms, lambda: "2026-12-20T12:00:00")
        card = board.create("probe", "给张三", owner="张三")
        _expect_error(ms.remove_user, "张三", needle="probe")
        _expect_error(ms.remove_user, "张三", needle="1 个仓库")
        _expect_error(ms.remove_user, "unpaala", needle="不能从用户池删除")
        _expect_error(ms.remove_user, "不存在", needle="不存在")
        assert [u["name"] for u in ms.list_users()] == ["unpaala", "张三"]
        ms.remove_member("probe", "张三")
        assert ms.remove_user("张三") == {"ok": True, "name": "张三"}
        assert [u["name"] for u in ms.list_users()] == ["unpaala"]
        assert ms.get(card.id, "probe").owner == "张三"
        _expect_error(ms.remove_user, "张三", needle="不存在")
        _close(ms)


def test_import_project_merges_members_and_adds_me_when_empty():
    """导入已有库：库里原有的成员并进用户池（默认普通用户）；一个成员都没有的补上当前用户。"""
    from adapters.sqlite_repo import SqliteStore
    with tempfile.TemporaryDirectory() as td:
        ms, _us = _store_in(td)
        folder = os.path.join(td, "ext1")
        os.makedirs(folder)
        st = SqliteStore(os.path.join(folder, "issues.db"))
        st.add_member("zhangsan")
        st.add_member("lisi")
        folder2 = os.path.join(td, "ext2")
        os.makedirs(folder2)
        st2 = SqliteStore(os.path.join(folder2, "issues.db"))
        del st, st2
        gc.collect()

        p1 = ms.import_project(folder)
        p2 = ms.import_project(folder2)
        pool = {u["name"]: u for u in ms.list_users()}
        assert list(pool) == ["unpaala", "zhangsan", "lisi"]
        assert pool["zhangsan"]["kind"] == "user" and pool["zhangsan"]["projects"] == [p1.code]
        assert _names(ms, p1.code) == ["zhangsan", "lisi", "unpaala"], "原成员保留，本机原用户接管管理员"
        admin1 = ms._store(p1.code).get_admin()
        assert admin1 == "unpaala", admin1
        assert _names(ms, p2.code) == ["unpaala"], "空成员的导入库补上当前用户"
        _close(ms)


# ---------- 4. HTTP API / CLI ----------
def _j(body):
    return json.loads(body.decode("utf-8"))


def _api(ms):
    from adapters.web_api import Api
    api = Api(ms)
    api.settings = ms.settings
    return api


def test_api_pool_and_repo_members():
    """HTTP：用户池 / 仓库成员按新说明；池子只由系统管理员维护；AI / 非管理员 403。"""
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store_in(td)
        api = _api(ms)
        _add(ms, "probe", td)

        st, body = api.handle("/api/users")
        assert st == 200 and _j(body) == [
            {"name": "unpaala", "kind": "user", "kind_label": "普通用户",
             "self": True, "system_admin": True, "role": "system_admin",
             "has_password": False,
             "projects": ["probe"], "admin_projects": ["probe"]}], body

        # 新增用户：默认普通用户，可指定 AI Agent（默认身份 = 系统管理员 unpaala）
        st, body = api.post("/api/user", {"name": "Reviewer", "kind": "agent"})
        assert st == 200 and _j(body)["ok"] is True and _j(body)["user"]["kind"] == "agent", body
        st, body = api.post("/api/user", {"name": "张三"})
        d = _j(body)
        assert st == 200 and d["user"]["kind"] == "user" and d["user"]["self"] is False, body
        assert [u["name"] for u in _j(api.handle("/api/users")[1])] == ["unpaala", "Reviewer", "张三"]

        # 用户池只由系统管理员维护：AI Agent / 普通非管理员 / 不在池里 一律 403
        for path, payload in (("/api/user", {"name": "X"}),
                              ("/api/user/rename", {"name": "张三", "new_name": "X"}),
                              ("/api/user/kind", {"name": "张三", "kind": "agent"}),
                              ("/api/user/remove", {"name": "张三"})):
            for actor, needle in (("Reviewer", "AI Agent"), ("张三", "只有系统管理员"),
                                  ("agent:owl", "不在用户池")):
                st, body = api.post(path, dict(payload, actor=actor))
                assert st == 403 and needle in _j(body)["error"], (path, actor, st, body)
        assert [u["name"] for u in _j(api.handle("/api/users")[1])] == ["unpaala", "Reviewer", "张三"]

        # 重名 / 登录用户不能是 AI Agent / 系统管理员不能删
        st, body = api.post("/api/user", {"name": "Reviewer"})
        assert st == 400 and "已经在用户池" in _j(body)["error"], body
        st, body = api.post("/api/settings", {"user_name": "Reviewer"})
        assert st == 400 and "普通用户" in _j(body)["error"] and us.load()["user_name"] == "unpaala"
        st, body = api.post("/api/user/remove", {"name": "unpaala"})
        assert st == 400 and "不能从用户池删除" in _j(body)["error"], body
        # GET /api/settings 也带着池子（面板用）
        assert [m["name"] for m in _j(api.handle("/api/settings")[1])["members"]] == [
            "unpaala", "Reviewer", "张三"]

        # 仓库成员：只能从池子里加（不能在仓库里凭空建新名字）；/api/members 带类型 + 管理员标记
        st, body = api.post("/api/member", {"project": "probe", "name": "没这人"})
        assert st == 400 and "用户池" in _j(body)["error"], body
        st, body = api.post("/api/member", {"project": "probe", "name": "Reviewer"})
        d = _j(body)
        assert st == 200 and d["ok"] is True and d["kind"] == "agent", body
        st, body = api.handle("/api/members?project=probe")
        assert [(m["name"], m["kind"], m["kind_label"], m["admin"]) for m in _j(body)] == [
            ("unpaala", "user", "普通用户", True),
            ("Reviewer", "agent", "AI Agent", False)], body

        # 管理员不能移除自己；普通成员可以移除；非管理员不能增减成员
        st, body = api.post("/api/member/remove", {"project": "probe", "name": "unpaala"})
        assert st == 400 and "管理员不能移除自己" in _j(body)["error"], body
        st, body = api.post("/api/member/remove",
                            {"project": "probe", "name": "Reviewer", "actor": "Reviewer"})
        assert st == 403 and "AI Agent" in _j(body)["error"], body
        st, body = api.post("/api/member/remove", {"project": "probe", "name": "Reviewer"})
        assert st == 200, body
        assert [m["name"] for m in _j(api.handle("/api/members?project=probe")[1])] == ["unpaala"]
        st, body = api.post("/api/member", {"project": "probe", "name": "Reviewer"})
        assert st == 200, body

        # 改名去池子（/api/member/rename 已下线）；改类型 / 合并 / 删除
        st, body = api.post("/api/member/rename", {"project": "probe", "from": "Reviewer", "to": "X"})
        assert st == 404, (st, body)
        board = ItemBoard(ms, lambda: "2026-12-20T13:00:00")
        card = board.create("probe", "给 Reviewer", owner="Reviewer")
        st, body = api.post("/api/user/kind", {"name": "Reviewer", "kind": "user"})
        assert st == 200 and _j(body)["user"]["kind"] == "user", body
        st, body = api.post("/api/user/rename", {"name": "Reviewer", "new_name": "Athena"})
        assert st == 200 and _j(body)["name"] == "Athena" and _j(body)["merged"] is False, body
        assert ms.get(card.id, "probe").owner == "Athena"
        assert [m["name"] for m in _j(api.handle("/api/members?project=probe")[1])] == ["unpaala", "Athena"]
        st, body = api.post("/api/user/rename", {"name": "Athena", "new_name": "张三"})
        assert st == 200 and _j(body)["merged"] is True, body
        assert ms.get(card.id, "probe").owner == "张三"
        # 还是仓库成员 → 不能删；先从仓库移除 张三，再从池子删
        st, body = api.post("/api/user/remove", {"name": "张三"})
        assert st == 400 and "probe" in _j(body)["error"], body
        st, body = api.post("/api/member/remove", {"project": "probe", "name": "张三"})
        assert st == 200, body
        st, body = api.post("/api/user/remove", {"name": "张三"})
        assert st == 200 and _j(body)["ok"] is True, body
        assert [u["name"] for u in _j(api.handle("/api/users")[1])] == ["unpaala"]
        _close(ms)

def test_api_user_repo_membership_management():
    """ +：所在仓库管理、管理员不能移除自己 / 退出、可原子移交管理员；
 普通成员可自行退出；最后一位管理员始终保留。"""
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store_in(td)
        api = _api(ms)
        for code in ("p1", "p2", "p3"):
            _add(ms, code, td)
        ms.add_user("Reviewer", "agent")
        ms.add_user("普通乙")

        def users():
            return {u["name"]: u for u in _j(api.handle("/api/users")[1])}

        names = [p["name"] for p in _j(api.handle("/api/projects")[1])]
        assert names == ["p1", "p2", "p3"], names
        assert users()["Reviewer"]["projects"] == []
        assert users()["unpaala"]["projects"] == ["p1", "p2", "p3"]
        assert users()["unpaala"]["admin_projects"] == ["p1", "p2", "p3"]

        # 加进 p1 / p2；管理员不能把自己从仓库移除，但可以移除普通成员
        for code in ("p1", "p2"):
            st, body = api.post("/api/member", {"project": code, "name": "Reviewer"})
            assert st == 200, body
        assert [(m["name"], m["admin"]) for m in _j(api.handle("/api/members?project=p2")[1])] == [
            ("unpaala", True), ("Reviewer", False)]
        st, body = api.post("/api/member/remove", {"project": "p2", "name": "unpaala"})
        assert st == 400 and "管理员不能移除自己" in _j(body)["error"], (st, body)
        st, body = api.post("/api/member/remove", {"project": "p2", "name": "Reviewer"})
        assert st == 200, body
        assert [m["name"] for m in _j(api.handle("/api/members?project=p2")[1])] == ["unpaala"]
        assert users()["Reviewer"]["projects"] == ["p1"]

        # 普通成员可自行退出（Reviewer 先加回 p2，再自己 leave）
        st, body = api.post("/api/member", {"project": "p2", "name": "Reviewer"})
        assert st == 200, body
        st, body = api.post("/api/member/leave", {"project": "p2", "actor": "Reviewer"})
        assert st == 200 and _j(body)["name"] == "Reviewer", body
        assert [m["name"] for m in _j(api.handle("/api/members?project=p2")[1])] == ["unpaala"]
        assert users()["Reviewer"]["projects"] == ["p1"]

        # AI 不能任管理员；普通乙加入 p3 后原子移交
        st, body = api.post("/api/member", {"project": "p3", "name": "Reviewer"})
        assert st == 200, body
        st, body = api.post("/api/member", {"project": "p3", "name": "普通乙"})
        assert st == 200, body
        st, body = api.post("/api/member/transfer_admin", {"project": "p3", "name": "Reviewer"})
        assert st == 400 and "AI Agent" in _j(body)["error"], (st, body)
        st, body = api.post("/api/member/transfer_admin", {"project": "p3", "name": "普通乙"})
        d = _j(body)
        assert st == 200 and d["previous"] == "unpaala" and d["admin"] == "普通乙", body
        assert users()["普通乙"]["admin_projects"] == ["p3"]
        assert users()["unpaala"]["admin_projects"] == ["p1", "p2"]
        # 移交给普通乙后：原管理员降为成员、可自行退出；新管理员移交前不能退出
        st, body = api.post("/api/member/leave", {"project": "p3", "actor": "普通乙"})
        assert st == 400 and "移交" in _j(body)["error"], (st, body)
        st, body = api.post("/api/member/leave", {"project": "p3", "actor": "unpaala"})
        assert st == 200, body
        assert users()["unpaala"]["projects"] == ["p1", "p2"]
        # unpaala 是系统管理员，退出成员后仍可查看 / 管理 p3（但成员表与管理员不变）
        st, body = api.handle("/api/members?project=p3")
        assert st == 200, (st, body)
        st, body = api.handle("/api/members?project=p3", headers={"X-BT-Actor": "普通乙"})
        assert [(m["name"], m["admin"]) for m in _j(body)] == [
            ("Reviewer", False), ("普通乙", True)], body

        # 我的用户名不能是 AI Agent / 系统管理员不能删（既有规则不被破坏）
        st, body = api.post("/api/settings", {"user_name": "Reviewer"})
        assert st == 400 and "普通用户" in _j(body)["error"] and us.load()["user_name"] == "unpaala"
        st, body = api.post("/api/user/remove", {"name": "unpaala"})
        assert st == 400 and "不能从用户池删除" in _j(body)["error"], body
        # 池内改名：所在仓库跟着换名
        st, body = api.post("/api/user/rename", {"name": "Reviewer", "new_name": "雅典娜"})
        assert st == 200 and _j(body)["name"] == "雅典娜", body
        # 系统管理员可见全部仓库：映射包含 p3；成员 / 管理员归属仍按各自成员表与 meta.admin
        assert users()["雅典娜"]["projects"] == ["p1", "p3"]
        assert users()["普通乙"]["admin_projects"] == ["p3"]
        assert [m["name"] for m in _j(api.handle("/api/members?project=p2")[1])] == ["unpaala"]
        _close(ms)

def test_api_and_cli_project_creation_needs_current_user():
    """HTTP 需登录（首个普通用户 = 系统管理员）才能新建仓库；创建人任管理员 + 成员。
 CLI 需要登录用户名（设置里记住的用户名）或 --as 池内成员。"""
    old_repo_root = os.environ.get("BT_REPOSITORY_ROOT")
    with tempfile.TemporaryDirectory() as td:
        os.environ["BT_REPOSITORY_ROOT"] = os.path.join(td, "repos")
        ms, us = _store_in(td, user_name="")
        api = _api(ms)
        st, body = api.post("/api/project", {"name": "没主的仓库"})
        assert st == 401 and "登录" in _j(body)["error"], (st, body)
        assert ms.ws_row("没主的仓库") is None
        st, body = api.handle("/api/projects")
        assert st == 401, (st, body)
        # 登录页选首个普通用户 → 自动进池子并成为系统管理员
        st, body, _ct, hdr = api.post("/api/auth/login", {"name": "老板"})
        d = _j(body)
        assert st == 200 and d["user"] == "老板" and d["is_system_admin"] is True, body
        cookie = hdr["Set-Cookie"].split(";")[0]
        st, body = api.post("/api/project", {"name": "有主的仓库"}, headers={"Cookie": cookie})
        assert st == 200, body
        mem = ms.list_members("有主的仓库")
        assert [(m["name"], m["admin"]) for m in mem] == [("老板", True)], mem
        # 只给仓库名时建在默认父目录 REPOSITORY 下，文件夹名 = 仓库名
        j = _j(body)
        assert j["db"] == os.path.join(os.environ["BT_REPOSITORY_ROOT"], "有主的仓库", "issues.db"), j
        assert os.path.isfile(j["db"])
        # 登录页不能再凭空建第二个普通用户（只能由系统管理员加进池子）
        st, body = api.post("/api/auth/login", {"name": "陌生人"})
        assert st == 400 and "不在用户池" in _j(body)["error"], (st, body)
        _close(ms)
        if old_repo_root is None:
            os.environ.pop("BT_REPOSITORY_ROOT", None)
        else:
            os.environ["BT_REPOSITORY_ROOT"] = old_repo_root

    td = tempfile.mkdtemp(prefix="bt_user_")
    old_env = os.environ.get("BT_DATA_DIR")
    os.environ["BT_DATA_DIR"] = td
    os.environ["BT_REPOSITORY_ROOT"] = os.path.join(td, "repos")
    try:
        from adapters.user_settings import UserSettings
        rc, out, err = _cli(["project", "add", "p0"])
        assert rc != 0 and "登录" in err, (rc, out, err)
        UserSettings(os.path.join(td, "settings.json")).save(user_name="unpaala")
        rc, out, err = _cli(["project", "add", "p1"])
        assert rc == 0 and "默认成员：unpaala（管理员）" in out, (rc, out, err)
        rc, out, err = _cli(["--json", "member", "ls", "-p", "p1"])
        rows = json.loads(out)
        assert [(m["name"], m["kind"], m["admin"]) for m in rows] == [
            ("unpaala", "user", True)], rows
    finally:
        if old_env is None:
            os.environ.pop("BT_DATA_DIR", None)
        else:
            os.environ["BT_DATA_DIR"] = old_env
        if old_repo_root is None:
            os.environ.pop("BT_REPOSITORY_ROOT", None)
        else:
            os.environ["BT_REPOSITORY_ROOT"] = old_repo_root
        import shutil
        shutil.rmtree(td, ignore_errors=True)

def _cli(argv):
    import contextlib
    import io
    from adapters import cli
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue()


def test_cli_user_pool_and_member_commands():
    """CLI：bt user ls/add/rm/rename/kind；bt member add/rm/leave/transfer 按新权限说明。"""
    td = tempfile.mkdtemp(prefix="bt89_")
    old_env = os.environ.get("BT_DATA_DIR")
    old_repo_root = os.environ.get("BT_REPOSITORY_ROOT")
    os.environ["BT_DATA_DIR"] = td
    os.environ["BT_REPOSITORY_ROOT"] = os.path.join(td, "repos")
    try:
        from adapters.user_settings import UserSettings
        UserSettings(os.path.join(td, "settings.json")).save(user_name="unpaala")
        rc, out, err = _cli(["project", "add", "probe"])
        assert rc == 0, (out, err)
        rc, out, err = _cli(["user", "add", "Reviewer", "--agent"])
        assert rc == 0, err
        rc, out, err = _cli(["user", "add", "张三"])
        assert rc == 0, err

        # 池子只由系统管理员维护：AI Agent / 普通非管理员 / 不在池里 都拒
        for argv, needle in (
            (["--as", "Reviewer", "user", "add", "X"], "AI Agent"),
            (["--as", "张三", "user", "add", "X"], "只有系统管理员"),
            (["--as", "agent:owl", "user", "add", "X"], "不在用户池"),
            (["--as", "Reviewer", "user", "kind", "unpaala", "agent"], "AI Agent"),
            (["--as", "Reviewer", "user", "rm", "unpaala"], "AI Agent"),
            (["--as", "Reviewer", "user", "rename", "unpaala", "--to", "X"], "AI Agent"),
        ):
            rc, out, err = _cli(argv)
            assert rc != 0 and needle in err, (argv, rc, out, err)

        rc, out, err = _cli(["user", "add", "Reviewer"])
        assert rc != 0 and "已经在用户池" in err, (rc, err)
        rc, out, err = _cli(["--json", "user", "ls"])
        users = json.loads(out)
        assert [(u["name"], u["kind"], u["self"], u["system_admin"]) for u in users] == [
            ("unpaala", "user", True, True), ("Reviewer", "agent", False, False),
            ("张三", "user", False, False)], users
        rc, out, err = _cli(["user", "ls"])
        assert "AI Agent" in out and "普通用户" in out and "我" in out and "系统管理员" in out, out

        # 仓库成员：只能加池子里的；ls 带类型 + 管理员标记
        rc, out, err = _cli(["member", "add", "没这人", "-p", "probe"])
        assert rc != 0 and "用户池" in err, (rc, err)
        rc, out, err = _cli(["member", "add", "Reviewer", "-p", "probe"])
        assert rc == 0, err
        rc, out, err = _cli(["--json", "member", "ls", "-p", "probe"])
        rows = json.loads(out)
        assert [(m["name"], m["kind"], m["admin"]) for m in rows] == [
            ("unpaala", "user", True), ("Reviewer", "agent", False)], rows
        rc, out, err = _cli(["member", "ls", "-p", "probe"])
        assert "AI Agent" in out and "管理员" in out, out

        # 普通成员可自行退出；管理员不能移除自己；非管理员不能管理成员
        rc, out, err = _cli(["--as", "Reviewer", "member", leave_args := "leave", "-p", "probe"]) \
            if False else _cli(["--as", "Reviewer", "member", "leave", "-p", "probe"])
        assert rc == 0 and "已退出仓库" in out, (rc, out, err)
        rc, out, err = _cli(["member", "rm", "unpaala", "-p", "probe"])
        assert rc != 0 and "管理员不能移除自己" in err, (rc, err)
        rc, out, err = _cli(["--as", "Reviewer", "member", "add", "张三", "-p", "probe"])
        assert rc != 0 and "不是仓库" in err, (rc, out, err)   # 已退出：连访问都被拒
        rc, out, err = _cli(["member", "add", "Reviewer", "-p", "probe"])
        assert rc == 0, err

        # 移交给张三（本库普通用户成员）：原管理员降为成员并可退出；AI 不能接任 / 不能管成员
        rc, out, err = _cli(["--as", "Reviewer", "member", "add", "张三", "-p", "probe"])
        assert rc != 0 and "AI Agent" in err, (rc, out, err)
        rc, out, err = _cli(["member", "add", "张三", "-p", "probe"])
        assert rc == 0, err
        rc, out, err = _cli(["member", "transfer", "Reviewer", "-p", "probe"])
        assert rc != 0 and "AI Agent" in err, (rc, out, err)
        rc, out, err = _cli(["member", "transfer", "张三", "-p", "probe"])
        assert rc == 0 and "unpaala → 张三" in out, (rc, out, err)
        rc, out, err = _cli(["--as", "unpaala", "member", "leave", "-p", "probe"])
        assert rc == 0, (rc, out, err)
        # 系统管理员退出成员后仍可查看 / 管理该仓库，成员与管理员不变
        rc, out, err = _cli(["--json", "member", "ls", "-p", "probe"])
        assert rc == 0, (rc, out, err)
        rows = json.loads(out)
        assert [(m["name"], m["admin"]) for m in rows] == [
            ("Reviewer", False), ("张三", True)], rows
        rc, out, err = _cli(["--as", "张三", "--json", "member", "ls", "-p", "probe"])
        rows = json.loads(out)
        assert [(m["name"], m["admin"]) for m in rows] == [
            ("Reviewer", False), ("张三", True)], rows

        # 改类型 / 改名 / 删除：仓库管理员 / 系统管理员都不能从池子删；历史 owner 保留
        rc, out, err = _cli(["user", "kind", "Reviewer", "user"])
        assert rc == 0 and "普通用户" in out, (rc, out, err)
        rc, out, err = _cli(["user", "rename", "Reviewer", "--to", "Athena"])
        assert rc == 0 and "Athena" in out, (rc, out, err)
        rc, out, err = _cli(["--as", "张三", "--json", "member", "ls", "-p", "probe"])
        assert [m["name"] for m in json.loads(out)] == ["Athena", "张三"]
        rc, out, err = _cli(["user", "rm", "unpaala"])
        assert rc != 0 and "系统管理员" in err, (rc, err)
        rc, out, err = _cli(["user", "rm", "张三"])
        assert rc != 0 and "仓库管理员" in err, (rc, err)
        rc, out, err = _cli(["user", "rm", "Athena"])
        assert rc != 0 and "probe" in err, (rc, err)
        rc, out, err = _cli(["user", "add", "临时"])
        assert rc == 0, err
        rc, out, err = _cli(["user", "rm", "临时"])
        assert rc == 0, err
        rc, out, err = _cli(["--json", "user", "ls"])
        assert [u["name"] for u in json.loads(out)] == ["unpaala", "Athena", "张三"]
    finally:
        if old_env is None:
            os.environ.pop("BT_DATA_DIR", None)
        else:
            os.environ["BT_DATA_DIR"] = old_env
        if old_repo_root is None:
            os.environ.pop("BT_REPOSITORY_ROOT", None)
        else:
            os.environ["BT_REPOSITORY_ROOT"] = old_repo_root
        import shutil
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                                  # noqa: BLE001
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
    print("\n%d/%d 通过" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
