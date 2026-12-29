# -*- coding: utf-8 -*-
"""卡片类型 / 标签的描述、仅用户可改类型、模板、Agent 规则、注入块。

全部用临时目录，不碰真实配置 / 真库。
"""
from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from adapters import ledger_inject                                        # noqa: E402
from adapters.multi_store import MultiStore                                # noqa: E402
from adapters.user_settings import UserSettings                            # noqa: E402
from adapters.web_api import Api                                           # noqa: E402
from adapters.workspaces import Workspaces                                 # noqa: E402
from core.items.use_case import ItemBoard                                  # noqa: E402
from core.projects import catalog as cat                                   # noqa: E402
from core.projects.model import Project                                    # noqa: E402


def _close(ms: MultiStore) -> None:
    ms._cache.clear()
    gc.collect()


def _setup(td: str, code: str = "probe"):
    ws = Workspaces(os.path.join(td, "workspaces.json"))
    us = UserSettings(os.path.join(td, "settings.json"))
    ms = MultiStore(ws, settings=us)
    ms.add_project(Project(code=code, name=code),
                   db_path=os.path.join(td, "projects", code))
    return ms, us


def _api(ms, us, user="unpaala"):
    api = Api(ms)
    api.settings = us
    if user is not None:
        us.save(user_name=user)
    return api


def _j(body):
    return json.loads(body.decode("utf-8"))


# ---------- 纯规则（core） ----------
def test_core_catalog_rules():
    tpl = cat.default_template()
    assert tpl["builtin"] is True and tpl["name"] == cat.DEFAULT_TEMPLATE_NAME
    assert [t["name"] for t in tpl["types"]] == ["Bug", "Add", "Imp", "Del"]
    assert all(t["description"] for t in tpl["types"])
    assert "P0" in cat.PRIORITY_ORDER_TEXT and "无优先级" in cat.PRIORITY_ORDER_TEXT

    # 描述：折成单行、限长、必填
    assert cat.clean_description("  导出一句话 \n 说明 ", required=True) == "导出一句话 说明"
    for bad, kw in (("", {"required": True}), ("x" * 121, {}), ("a\x01b", {})):
        try:
            cat.clean_description(bad, **kw)
        except ValueError:
            continue
        raise AssertionError("描述应该被拒：%r" % bad)
    assert cat.clean_type_name(" BUG ") == "BUG"
    assert cat.clean_tag_name("导出") == "导出"
    for fn, bad in ((cat.clean_type_name, "a,b"), (cat.clean_type_name, ""),
                    (cat.clean_tag_name, "a b"), (cat.clean_tag_name, "x" * 21)):
        try:
            fn(bad)
        except ValueError:
            continue
        raise AssertionError("名字应该被拒：%r" % bad)

    # 模板应用：已有同名（完全一致）跳过，其余追加
    add, skipped = cat.types_to_add(["Bug", "自定义"],
                                    tpl["types"])
    assert [t["name"] for t in add] == ["Add", "Imp", "Del"]
    assert skipped == ["Bug"]
    add2, skipped2 = cat.types_to_add([], tpl["types"])
    assert len(add2) == 4 and skipped2 == []

    # 自定义模板校验：默认模板名不可占；最多 64 个；类型必须带描述且不重名
    for bad in ("", cat.DEFAULT_TEMPLATE_NAME, "x" * 41):
        try:
            cat.clean_template(bad, [{"name": "X", "description": "说明"}])
        except ValueError:
            continue
        raise AssertionError("模板名应该被拒：%r" % bad)
    for types in ([], [{"name": "X", "description": ""}],
                  [{"name": "X", "description": "a"}, {"name": "X", "description": "b"}]):
        try:
            cat.clean_template("我的模板", types)
        except ValueError:
            continue
        raise AssertionError("模板内容应该被拒：%r" % (types,))
    good = [{"name": "T%d" % i,
             "types": [{"name": "X", "description": "类型 %d" % i}]} for i in range(64)]
    assert len(cat.clean_custom_templates(good)) == 64
    try:
        cat.clean_custom_templates(good + [{"name": "T64", "types": [{"name": "X",
                                                                       "description": "x"}]}])
    except ValueError as e:
        assert "64" in str(e)
    else:
        raise AssertionError("超过 64 个自定义模板应该被拒")

    # 用户 / Agent 判定
    assert cat.is_agent_actor("agent:owl", "unpaala") is True
    assert cat.is_agent_actor("Scout", "unpaala") is True
    assert cat.is_agent_actor("unpaala", "unpaala") is False
    assert cat.is_agent_actor("user", "unpaala") is False
    assert cat.is_agent_actor("user", "") is False
    assert cat.is_agent_actor("Scout", "") is True
    assert cat.is_agent_actor("", "unpaala") is False


# ---------- 存储：描述 + 迁移 ----------
def test_new_repository_types_follow_template_once():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _setup(td)
        rows = ms.list_types("probe")
        assert [r["name"] for r in rows] == ["Bug", "Add", "Imp", "Del"], rows
        assert [(r["name"], r["description"]) for r in rows] == list(cat.DEFAULT_TEMPLATE_TYPES)
        ms.add_type("probe", "Story", "Custom")
        for row in rows:
            ms.remove_type("probe", row["name"])
        _close(ms)
        reopened = MultiStore(Workspaces(os.path.join(td, "workspaces.json")), settings=us)
        assert [r["name"] for r in reopened.list_types("probe")] == ["Story"]
        _close(reopened)


def test_type_and_tag_descriptions_persist_and_migrate():
    with tempfile.TemporaryDirectory() as td:
        ms, _us = _setup(td)
        # 新建类型必须带描述
        for args in (("BUG", ""), ("BUG", "  ")):
            try:
                ms.add_type("probe", *args)
            except ValueError as e:
                assert "描述" in str(e)
            else:
                raise AssertionError("缺描述的类型应该被拒")
        ms.add_type("probe", "BUG", "缺陷、故障或不符合预期的事件")
        ms.add_type("probe", "ADD", "新增的功能 / 特性")
        rows = ms.list_types("probe")
        byname = {r["name"]: r for r in rows}
        assert byname["BUG"]["description"] == "缺陷、故障或不符合预期的事件"
        assert byname["ADD"]["description"] == "新增的功能 / 特性"
        assert byname["Bug"]["description"] == cat.DEFAULT_TEMPLATE_TYPES[0][1]
        ms.set_type_description("probe", "Bug", "修 bug 用")
        assert {r["name"]: r["description"] for r in ms.list_types("probe")}["Bug"] == "修 bug 用"
        try:
            ms.set_type_description("probe", "不存在", "x")
        except KeyError:
            pass
        else:
            raise AssertionError("不存在的类型改描述应报 KeyError")

        # 标签：新建要描述；可补描述
        try:
            ms.add_tag("probe", "导出")
        except ValueError as e:
            assert "描述" in str(e)
        else:
            raise AssertionError("缺描述的标签应该被拒")
        ms.add_tag("probe", "导出", "负责导出功能")
        tags = {r["name"]: r for r in ms.list_tags("probe")}
        assert tags["导出"]["description"] == "负责导出功能"
        ms.set_tag_description("probe", "导出", "导出与生成报告")
        assert {r["name"]: r["description"] for r in ms.list_tags("probe")}["导出"] == "导出与生成报告"
        try:
            ms.set_tag_description("probe", "不存在", "x")
        except KeyError:
            pass
        else:
            raise AssertionError("不存在的标签改描述应报 KeyError")

        db = ms.ws_row("probe")["db"]
        _close(ms)
        ms2 = MultiStore(Workspaces(os.path.join(td, "workspaces.json")),
                         settings=UserSettings(os.path.join(td, "settings.json")))
        assert {r["name"]: r["description"] for r in ms2.list_types("probe")}["BUG"] == \
            "缺陷、故障或不符合预期的事件"
        assert {r["name"]: r["description"] for r in ms2.list_tags("probe")}["导出"] == \
            "导出与生成报告"
        _close(ms2)
        assert os.path.isfile(db)

    # 老库（types / tags 没有 description 列）打开后补列，已有行描述为空
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "issues.db")
        c = sqlite3.connect(path)
        c.executescript("""
CREATE TABLE tags (name TEXT PRIMARY KEY, pos INTEGER);
CREATE TABLE types (name TEXT PRIMARY KEY, pos INTEGER);
INSERT INTO tags (name, pos) VALUES ('旧标签', 0);
INSERT INTO types (name, pos) VALUES ('旧类型', 0);
""")
        c.commit()
        c.close()
        from adapters.sqlite_repo import SqliteStore
        st = SqliteStore(path)
        assert st.list_type_entries() == [{"name": "旧类型", "description": ""}]
        assert st.list_tag_entries() == [{"name": "旧标签", "description": ""}]
        st.add_type("新类型", "带描述")
        assert {e["name"]: e["description"] for e in st.list_type_entries()}["新类型"] == "带描述"
        del st
        gc.collect()


# ---------- 模板应用 ----------
def test_apply_template_adds_missing_and_skips_same_name():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _setup(td)
        ms.set_type_description("probe", "Bug", "用户自己的 bug 说明")
        for name in ("Add", "Imp", "Del"):
            ms.remove_type("probe", name)
        res = ms.apply_type_template("probe", "默认模板")
        assert res["added"] == ["Add", "Imp", "Del"]
        assert res["skipped"] == ["Bug"]
        byname = {t["name"]: t for t in ms.list_types("probe")}
        assert byname["Bug"]["description"] == "用户自己的 bug 说明", "已有同名类型不覆盖描述"
        assert byname["Add"]["description"] == "新增的功能 / 特性"
        assert byname["Del"]["description"] == "删除的功能 / 特性"
        assert byname["Imp"]["description"] == "对现有功能 / 特性的改进"
        # 再应用一次：全部同名跳过
        res2 = ms.apply_type_template("probe", "默认模板")
        assert res2["added"] == [] and res2["skipped"] == ["Bug", "Add", "Imp", "Del"]
        try:
            ms.apply_type_template("probe", "不存在的模板")
        except KeyError:
            pass
        else:
            raise AssertionError("不存在的模板应报 KeyError")
        _close(ms)


# ---------- HTTP API：描述 / Agent 拦截 / 模板 ----------
def test_api_descriptions_and_agent_guards():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _setup(td)
        api = _api(ms, us, user="unpaala")
        board = ItemBoard(ms, lambda: "2026-12-19T10:00:00")
        # AI Agent 与普通成员都必须在用户池 + 仓库成员里；管理员是创建人 unpaala
        ms.add_user("Hera", "agent")
        ms.add_user("Bob")
        ms.add_member("probe", "unpaala")
        ms.add_member("probe", "Hera")
        ms.add_member("probe", "Bob")

        # 仓库管理员（默认身份 unpaala）建类型：必须带描述
        st, body = api.post("/api/type", {"project": "probe", "name": "BUG"})
        assert st == 400 and "描述" in _j(body)["error"], body
        st, body = api.post("/api/type", {"project": "probe", "name": "BUG",
                                          "description": "缺陷、故障或不符合预期的事件"})
        assert st == 200, body
        # AI Agent 不能改仓库 / 类型 / 全局模板；普通非管理员成员也不能改仓库配置
        agent_calls = [
            ("/api/type", {"project": "probe", "name": "X", "description": "x"}),
            ("/api/type/rename", {"project": "probe", "name": "BUG", "new_name": "Bug"}),
            ("/api/type/remove", {"project": "probe", "name": "BUG"}),
            ("/api/type/description", {"project": "probe", "name": "BUG", "description": "改"}),
            ("/api/type/reorder", {"project": "probe", "order": ["BUG", "Bug"]}),
            ("/api/type/template/apply", {"project": "probe", "name": "默认模板"}),
            ("/api/type/template/save", {"name": "T", "types": [{"name": "X", "description": "x"}]}),
            ("/api/type/template/remove", {"name": "T"}),
        ]
        for path, body_in in agent_calls:
            st, body = api.post(path, dict(body_in, actor="Hera"))
            assert st == 403 and "AI Agent" in _j(body)["error"], (path, st, body)
            st, body = api.post(path, dict(body_in, actor="Bob"))
            assert st == 403 and "管理员" in _j(body)["error"], (path, st, body)
        assert [t["name"] for t in ms.list_types("probe")] == ["Bug", "Add", "Imp", "Del", "BUG"]
        assert ms.list_types("probe")[-1]["description"] == "缺陷、故障或不符合预期的事件"

        # 仓库管理员改描述 OK
        st, body = api.post("/api/type/description", {"project": "probe", "name": "BUG",
                                                      "description": "新的说明"})
        assert st == 200 and _j(body)["description"] == "新的说明", body

        # 标签：Agent 成员可以创建（必须带描述）；不能改已有标签清单
        st, body = api.post("/api/tag", {"project": "probe", "name": "导出", "actor": "Hera"})
        assert st == 400 and "描述" in _j(body)["error"], body
        st, body = api.post("/api/tag", {"project": "probe", "name": "导出",
                                         "description": "负责导出功能", "actor": "Hera"})
        assert st == 200, body
        tags = {t["name"]: t for t in ms.list_tags("probe")}
        assert tags["导出"]["description"] == "负责导出功能"
        for path, body_in in (
                ("/api/tag/rename", {"project": "probe", "name": "导出", "new_name": "导出2"}),
                ("/api/tag/remove", {"project": "probe", "name": "导出"}),
                ("/api/tag/description", {"project": "probe", "name": "导出", "description": "x"}),
                ("/api/tag/reorder", {"project": "probe", "order": ["导出"]})):
            st, body = api.post(path, dict(body_in, actor="Hera"))
            assert st == 403 and "AI Agent" in _j(body)["error"], (path, st, body)

        # 建卡：Agent 成员用已有标签 OK；新标签必须带描述；Agent 不能改已有卡片的标签
        st, body = api.post("/api/item", {"project": "probe", "title": "A", "actor": "Hera",
                                          "tags": ["导出"]})
        assert st == 200, body
        card = _j(body)
        st, body = api.post("/api/item", {"project": "probe", "title": "B", "actor": "Hera",
                                          "tags": ["新标签"]})
        assert st == 400 and "新标签" in _j(body)["error"], body
        st, body = api.post("/api/item", {"project": "probe", "title": "B", "actor": "Hera",
                                          "tags": ["新标签"],
                                          "tag_descriptions": {"新标签": "新加的标签说明"}})
        assert st == 200, body
        assert {t["name"]: t["description"] for t in ms.list_tags("probe")}["新标签"] == \
            "新加的标签说明"
        st, body = api.post("/api/item/update", {"id": card["id"], "project": "probe",
                                                 "tags": ["新标签"], "actor": "Hera"})
        assert st == 403 and "标签" in _j(body)["error"], body
        st, body = api.post("/api/item/comment", {"id": card["id"], "project": "probe",
                                                  "text": "改标签", "actor": "Hera",
                                                  "changes": {"tags": ["新标签"]}})
        assert st == 403 and "标签" in _j(body)["error"], body
        assert ms.get(card["id"], "probe").tags == ("导出",)
        # 仓库管理员改标签 OK
        st, body = api.post("/api/item/update", {"id": card["id"], "project": "probe",
                                                 "tags": ["新标签"]})
        assert st == 200 and ms.get(card["id"], "probe").tags == ("新标签",), body
        _close(ms)

def test_api_templates_crud_limit_and_readonly_default():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _setup(td)
        api = _api(ms, us, user="unpaala")

        st, body = api.handle("/api/type/templates")
        d = _j(body)
        assert st == 200 and d["templates"][0]["builtin"] is True
        assert d["templates"][0]["name"] == "默认模板"
        assert d["max_custom"] == 64

        # 用户建自定义模板
        tpl = {"name": "芯片测试", "types": [
            {"name": "FAIL", "description": "测试失败"},
            {"name": "PASS", "description": "测试通过"}]}
        st, body = api.post("/api/type/template/save", tpl)
        assert st == 200 and _j(body)["name"] == "芯片测试", body
        st, body = api.handle("/api/type/templates")
        names = [t["name"] for t in _j(body)["templates"]]
        assert names == ["默认模板", "芯片测试"]

        # 默认模板不能改名 / 删除 / 覆盖
        for path, body_in in (
                ("/api/type/template/save", {"name": "默认模板", "types":
                    [{"name": "X", "description": "x"}]}),
                ("/api/type/template/remove", {"name": "默认模板"})):
            st, body = api.post(path, body_in)
            assert st == 400, (path, body)

        # 编辑自定义模板（带 original）
        st, body = api.post("/api/type/template/save", {
            "original": "芯片测试", "name": "芯片测试 v2",
            "types": [{"name": "FAIL", "description": "测试失败（含告警）"}]})
        assert st == 200, body
        st, body = api.handle("/api/type/templates")
        tpls = {t["name"]: t for t in _j(body)["templates"]}
        assert "芯片测试" not in tpls and tpls["芯片测试 v2"]["types"][0]["description"] == \
            "测试失败（含告警）"

        # 应用自定义模板到项目：追加 FAIL
        st, body = api.post("/api/type/template/apply", {"project": "probe",
                                                         "name": "芯片测试 v2"})
        d = _j(body)
        assert st == 200 and d["added"] == ["FAIL"], body
        assert {t["name"]: t["description"] for t in ms.list_types("probe")}["FAIL"] == \
            "测试失败（含告警）"
        # 再应用：同名跳过
        st, body = api.post("/api/type/template/apply", {"project": "probe",
                                                         "name": "芯片测试 v2"})
        assert _j(body)["added"] == [] and _j(body)["skipped"] == ["FAIL"]

        # 删除自定义模板
        st, body = api.post("/api/type/template/remove", {"name": "芯片测试 v2"})
        assert st == 200, body
        st, body = api.handle("/api/type/templates")
        assert [t["name"] for t in _j(body)["templates"]] == ["默认模板"]

        # 最多 64 个自定义模板
        many = [{"name": "T%02d" % i,
                 "types": [{"name": "X", "description": "说明"}]} for i in range(64)]
        us.save(type_templates=many)
        st, body = api.post("/api/type/template/save", {
            "name": "第65个", "types": [{"name": "X", "description": "说明"}]})
        assert st == 400 and "64" in _j(body)["error"], body
        _close(ms)


# ---------- CLI：描述 / 仅用户 / Agent 建标签 ----------
def _cli(argv, env_dir=None):
    from adapters import cli
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue()


def test_cli_type_tag_rules_and_tag_desc():
    td = tempfile.mkdtemp(prefix="bt75_")
    old_env = os.environ.get("BT_DATA_DIR")
    old_repo_root = os.environ.get("BT_REPOSITORY_ROOT")
    os.environ["BT_DATA_DIR"] = td
    os.environ["BT_REPOSITORY_ROOT"] = os.path.join(td, "repos")
    try:
        UserSettings(os.path.join(td, "settings.json")).save(user_name="unpaala")
        rc, out, err = _cli(["project", "add", "probe"])
        assert rc == 0, err
        # Hera = 仓库成员里的 AI Agent；Bob = 普通成员（非管理员）
        assert _cli(["user", "add", "Hera", "--agent"])[0] == 0
        assert _cli(["user", "add", "Bob"])[0] == 0
        assert _cli(["member", "add", "Hera", "-p", "probe"])[0] == 0
        assert _cli(["member", "add", "Bob", "-p", "probe"])[0] == 0

        # AI Agent 不能建 / 改 / 删类型；普通成员也不能（只有仓库管理员）
        rc, out, err = _cli(["--as", "Hera", "type", "add", "BUG", "缺陷", "-p", "probe"])
        assert rc != 0 and "AI Agent" in err, (rc, err)
        rc, out, err = _cli(["--as", "Hera", "type", "rename", "Bug", "--to", "X", "-p", "probe"])
        assert rc != 0 and "AI Agent" in err, (rc, err)
        rc, out, err = _cli(["--as", "Hera", "type", "desc", "Bug", "x", "-p", "probe"])
        assert rc != 0 and "AI Agent" in err, (rc, err)
        rc, out, err = _cli(["--as", "Hera", "type", "apply", "默认模板", "-p", "probe"])
        assert rc != 0 and "AI Agent" in err, (rc, err)
        rc, out, err = _cli(["--as", "Bob", "type", "add", "BUG", "缺陷", "-p", "probe"])
        assert rc != 0 and "管理员" in err, (rc, err)

        # 仓库管理员建类型：必须带描述；ls 带 description
        rc, out, err = _cli(["type", "add", "BUG", "-p", "probe"])
        assert rc != 0 and "描述" in err, (rc, err)
        rc, out, err = _cli(["type", "add", "BUG", "缺陷、故障或不符合预期的事件", "-p", "probe"])
        assert rc == 0, err
        rc, out, err = _cli(["--json", "type", "ls", "-p", "probe"])
        rows = {t["name"]: t for t in json.loads(out)}
        assert rows["BUG"]["description"] == "缺陷、故障或不符合预期的事件"
        rc, out, err = _cli(["type", "desc", "BUG", "新的说明", "-p", "probe"])
        assert rc == 0, err
        rc, out, err = _cli(["type", "apply", "默认模板", "-p", "probe"])
        assert rc == 0 and "Add" in out and "Del" in out and "Imp" in out, (rc, out, err)

        # Agent 成员可以建标签（必须带描述），但不能改已有标签
        rc, out, err = _cli(["--as", "Hera", "tag", "add", "导出", "-p", "probe"])
        assert rc != 0 and "描述" in err, (rc, err)
        rc, out, err = _cli(["--as", "Hera", "tag", "add", "导出", "负责导出功能", "-p", "probe"])
        assert rc == 0, err
        rc, out, err = _cli(["--json", "tag", "ls", "-p", "probe"])
        tags = {t["name"]: t for t in json.loads(out)}
        assert tags["导出"]["description"] == "负责导出功能"
        for argv in (["--as", "Hera", "tag", "desc", "导出", "x", "-p", "probe"],
                     ["--as", "Hera", "tag", "rename", "导出", "--to", "x", "-p", "probe"]):
            rc, out, err = _cli(argv)
            assert rc != 0 and "AI Agent" in err, (argv, rc, err)
        rc, out, err = _cli(["tag", "desc", "导出", "导出与生成报告", "-p", "probe"])
        assert rc == 0, err

        # 建卡时 Agent 可用已有标签；新标签必须带 --tag-desc
        rc, out, err = _cli(["--as", "Hera", "add", "卡1", "-p", "probe", "--tag", "导出"])
        assert rc == 0, err
        rc, out, err = _cli(["--as", "Hera", "add", "卡2", "-p", "probe", "--tag", "新标签"])
        assert rc != 0 and "新标签" in err, (rc, err)
        rc, out, err = _cli(["--as", "Hera", "add", "卡2", "-p", "probe",
                             "--tag", "新标签", "--tag-desc", "新标签=新标签说明"])
        assert rc == 0, err
        rc, out, err = _cli(["--json", "tag", "ls", "-p", "probe"])
        assert {t["name"]: t["description"] for t in json.loads(out)}["新标签"] == "新标签说明"

        # Agent 不能改已有卡片的标签
        rc, out, err = _cli(["--as", "Hera", "set", "1", "tags=导出", "-p", "probe"])
        assert rc != 0 and "标签" in err, (rc, err)
        rc, out, err = _cli(["--as", "Hera", "comment", "1", "改标签", "-p", "probe",
                             "--tag", "新标签"])
        assert rc != 0 and "标签" in err, (rc, err)
        rc, out, err = _cli(["set", "1", "tags=新标签", "-p", "probe"])
        assert rc == 0, err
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

# ---------- AGENTS.md 注入：清单 + 自动同步 ----------
def test_agents_injection_has_catalog_and_auto_syncs():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _setup(td)
        us.save(user_name="unpaala")
        repo = os.path.join(td, "repo")
        os.makedirs(repo)
        fp = os.path.join(repo, "AGENTS.md")
        with open(fp, "w", encoding="utf-8") as f:
            f.write("# Repo\n\nkeep me outside\n")
        ms.add_type("probe", "BUG", "缺陷、故障或不符合预期的事件")
        ms.add_tag("probe", "导出", "负责导出功能")
        ms.link_agents("probe", repo=repo, template="", owner="unpaala")
        text = open(fp, encoding="utf-8").read()
        assert text.startswith("# Repo") and "keep me outside" in text
        assert text.count(ledger_inject.BEGIN) == 1
        assert "`BUG` — 缺陷、故障或不符合预期的事件" in text
        assert "`Bug` — 缺陷、故障或不符合预期的事件" in text
        assert "`导出` — 负责导出功能" in text
        assert "P0" in text and "P3" in text and "无优先级" in text
        assert "不能新建 / 修改卡片类型" in text or "只读" in text
        # 优先级顺序、类型 / 标签规则在块里各只讲一次（原来正文又复述了一遍）
        assert text.count("P0 > P1 > P2 > P3 > 无优先级（未定）") == 1
        assert text.count("只能由用户维护") == 1 and text.count("优先复用已有") == 1

        # 类型 / 标签变动 → 自动原位更新块，块外不动
        ms.remove_type("probe", "Add")
        ms.add_tag("probe", "性能", "性能问题")
        ms.set_type_description("probe", "Bug", "修 bug 用")
        ms.set_tag_description("probe", "导出", "导出与生成报告")
        ms.apply_type_template("probe", "默认模板")
        text = open(fp, encoding="utf-8").read()
        assert text.count(ledger_inject.BEGIN) == 1
        assert "keep me outside" in text
        assert "`Add` — 新增的功能 / 特性" in text
        assert "`性能` — 性能问题" in text
        assert "`Bug` — 修 bug 用" in text
        assert "`导出` — 导出与生成报告" in text
        assert "`Del` — 删除的功能 / 特性" in text and "`Imp` — 对现有功能 / 特性的改进" in text

        # 改名 / 删除 / 排序也同步
        ms.rename_tag("probe", "性能", "卡顿")
        ms.remove_type("probe", "Imp")
        ms.reorder_types("probe", ["BUG", "Add", "Del", "Bug"])
        text = open(fp, encoding="utf-8").read()
        assert "`卡顿` — 性能问题" in text and "`性能`" not in text
        assert "`Imp`" not in text
        lines = [ln for ln in text.splitlines() if ln.strip().startswith("- `")]
        names = [ln.strip().split("`")[1] for ln in lines]
        assert names.index("BUG") < names.index("Add") < names.index("Del") < names.index("Bug")

        # 自定义模板没写 {catalog} 也会自动附清单
        us.save(ledger_template="自定义模板 {code} / {owner}")
        ms.add_tag("probe", "新模块", "模块标签")
        text = open(fp, encoding="utf-8").read()
        assert "自定义模板 probe / unpaala" in text
        assert "`新模块` — 模块标签" in text and "P0" in text
        # 清单只附一份、且在块尾（老的自定义模板没写占位符也照旧）
        body = text.split(ledger_inject.BEGIN)[1].split(ledger_inject.END)[0]
        assert body.rstrip("\n").endswith("已结束的沉底不算。")
        assert text.count("P0 > P1 > P2 > P3 > 无优先级（未定）") == 1

        # 块被手工删掉后，清单变动不会偷偷加回来
        ledger_inject.remove(fp)
        before = open(fp, encoding="utf-8").read()
        ms.add_tag("probe", "手工删后", "不该再注入")
        after = open(fp, encoding="utf-8").read()
        assert before == after and ledger_inject.BEGIN not in after

        # API /api/projects 的 agents_text 预览也带当前清单
        ms.link_agents("probe", repo=repo, template="", owner="unpaala")
        api = _api(ms, us, user="unpaala")
        st, body = api.handle("/api/projects")
        d = [p for p in _j(body) if p["code"] == "probe"][0]
        assert "`BUG`" in d["agents_text"] and "`新模块` — 模块标签" in d["agents_text"]
        assert "优先级顺序" in d["agents_text"]
        _close(ms)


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
