# -*- coding: utf-8 -*-
"""新建 / 变更指派给必须是本仓库当前成员 + 前端默认指派/仓库隔离。

全部隔离临时目录 + 合成数据；不碰真实配置与真实台账。
"""
from __future__ import annotations

import base64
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
def _env():
    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR",
            "BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT"]
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_user_owner_") as root:
        os.environ["LOCALAPPDATA"] = os.path.join(root, "localappdata")
        os.makedirs(os.environ["LOCALAPPDATA"], exist_ok=True)
        os.environ["BT_DATA_DIR"] = os.path.join(root, "data")
        os.makedirs(os.environ["BT_DATA_DIR"], exist_ok=True)
        os.environ["BT_REPOSITORY_ROOT"] = os.path.join(root, "repos")
        os.makedirs(os.environ["BT_REPOSITORY_ROOT"], exist_ok=True)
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


def _close(ms) -> None:
    if ms is not None:
        ms.clear_cache()
    gc.collect()


def _fixture(saved="bob"):
    """A 仓库成员只有 bob（创建人/管理员）和 Hera；alice 只在用户池 / 别的仓库里。"""
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    us = UserSettings()
    us.save(user_name=saved)
    ms = MultiStore(Workspaces(), settings=us)
    for name, kind in (("alice", "user"), ("bob", "user"), ("Hera", "agent")):
        try:
            ms.add_user(name, kind)
        except ValueError:
            pass
    ms.add_project(Project(code="A", name="A"), creator="bob")
    ms.add_member("A", "Hera")
    board = ItemBoard(ms, lambda: "2026-12-26T10:00:00")
    return us, ms, board


def _j(body):
    return json.loads(body.decode("utf-8"))


def _folder_files(db_path: str) -> list[str]:
    folder = os.path.join(os.path.dirname(db_path), "attachments", "1")
    return os.listdir(folder) if os.path.isdir(folder) else []


# ---------- 1. core：新建 / 变更 / 历史兼容 / Spark 合法取消指派 ----------
def test_core_owner_membership_and_history_compat():
    from core.items.use_case import ItemBoard

    with _env():
        _us, ms, board = _fixture()
        b = ItemBoard(ms, lambda: "2026-12-26T10:00:00")

        # 新建指派给非成员：拒绝，不发号、不落库、不写事件
        for bad in ("alice", "没这人"):
            try:
                board.create("A", "坏指派 " + bad, actor="bob", owner=bad)
            except ValueError as e:
                assert "成员" in str(e) and "指派" in str(e), e
            else:
                raise AssertionError("新建给非成员应当被拒：%s" % bad)
        assert ms.query(project="A") == []
        assert [e for e in ms.feed() if e.get("project") == "A"] == []

        card = board.create("A", "给 Hera", actor="bob", owner="Hera")
        assert ms.get(card.id, "A").owner == "Hera" and card.id == "#1", "被拒的建卡不能消耗编号"

        # 变更指派给非成员：update / journal 都拒绝且不改字段、不追加事件
        evs_before = len(ms.events(card.id, project="A"))
        for fn, kw in ((board.update, {"priority": "P1", "owner": "alice"}),
                       (board.journal, {"text": "改指派", "owner": "alice"})):
            try:
                fn(card.id, actor="bob", project="A", **kw)
            except ValueError as e:
                assert "成员" in str(e), e
            else:
                raise AssertionError("变更给非成员应当被拒：%r" % (kw,))
        cur = ms.get(card.id, "A")
        assert cur.owner == "Hera" and cur.priority == ""
        assert len(ms.events(card.id, project="A")) == evs_before

        # 合法变更给成员可以；改回非成员拒绝
        card = board.update(card.id, actor="bob", project="A", priority="P1", owner="bob")
        assert card.owner == "bob" and card.priority == "P1"
        card = board.update(card.id, actor="bob", project="A", owner="Hera")
        assert card.owner == "Hera"

        # 成员被移除后：旧卡原 owner 保留；无关编辑 / 原值不变提交照常；改成别人（成员）可以
        ms.remove_member("A", "Hera")
        cur = ms.get(card.id, "A")
        assert cur.owner == "Hera"
        evs_before = len(ms.events(card.id, project="A"))
        cur = board.update(card.id, actor="bob", project="A", priority="P2")
        assert cur.owner == "Hera" and cur.priority == "P2"
        cur = board.update(card.id, actor="bob", project="A", title="旧卡改名", owner="Hera")
        assert cur.owner == "Hera" and cur.title == "旧卡改名"
        board.journal(card.id, actor="bob", project="A", text="无关进展")
        assert ms.get(card.id, "A").owner == "Hera"
        assert len(ms.events(card.id, project="A")) == evs_before + 3
        # 改成新成员可以；再次改成已退出成员拒绝
        board.update(card.id, actor="bob", project="A", owner="bob")
        assert ms.get(card.id, "A").owner == "bob"
        for fn, kw in ((board.update, {"owner": "Hera"}),
                       (board.journal, {"text": "再给退出成员", "owner": "Hera"})):
            try:
                fn(card.id, actor="bob", project="A", **kw)
            except ValueError as e:
                assert "成员" in str(e), e
            else:
                raise AssertionError("改成已退出成员应当被拒")
        assert ms.get(card.id, "A").owner == "bob"

        # 非 Spark 清空指派仍拒绝；Spark 合法取消指派保留
        try:
            board.update(card.id, actor="bob", project="A", owner="")
        except ValueError as e:
            assert "指派" in str(e), e
        else:
            raise AssertionError("非 Spark 清空指派应被拒")
        sp = board.create("A", "点子", actor="bob", spark=True, owner="alice")
        assert sp.status == "spark" and sp.owner == ""
        sp = board.update(sp.id, actor="bob", project="A", owner="bob")
        assert sp.owner == "bob"
        sp = board.update(sp.id, actor="bob", project="A", owner="")
        assert sp.owner == "", "Spark 应允许合法取消指派"
        sp = board.update(sp.id, actor="bob", project="A", owner="bob")
        sp_id = sp.id
        board.journal(sp_id, actor="bob", project="A", text="Spark 清空", owner="")
        assert ms.get(sp_id, "A").owner == "", "Spark 更新也可合法取消指派"
        _close(ms)


# ---------- 2. CLI：add / set / comment 校验成员，拒绝时无部分写入 ----------
def test_cli_owner_rejections_leave_no_partial_writes():
    from adapters import cli

    with _env():
        _us, ms, board = _fixture(saved="bob")
        # 先建一张合法卡，供 set / comment 测试
        card = board.create("A", "原卡", actor="bob", owner="bob")
        db = ms.ws_row("A")["db"]

        # add：非成员 owner + 新标签 → 拒绝且标签 / 卡 / 事件 / 编号都不落
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = cli.main(["--as", "bob", "add", "坏卡", "-p", "A", "--owner", "alice",
                           "--tag", "NeverTag", "--tag-desc", "NeverTag=不该建"])
        assert rc != 0 and "成员" in err.getvalue(), (rc, err.getvalue())
        ms.clear_cache()
        assert [t["name"] for t in ms.list_tags("A")] == [], "被拒建卡不能留下新标签"
        assert [i.title for i in ms.query(project="A")] == ["原卡"]
        assert len(ms.events(card.id, project="A")) == 1
        assert len(ms.list_attachments(card.id, project="A")) == 0

        # 合法 add 仍默认给设置里的用户名（bob，成员）
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            assert cli.main(["--as", "bob", "add", "好卡", "-p", "A", "--tag", "OkTag",
                             "--tag-desc", "OkTag=可建"]) == 0
        ms.clear_cache()
        good = [i for i in ms.query(project="A") if i.title == "好卡"][0]
        assert good.id == "#2" and good.owner == "bob" and good.tags == ("OkTag",)

        # set：改给非成员拒绝，字段 / 事件不变
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = cli.main(["--as", "bob", "set", card.id, "priority=P1", "owner=alice", "-p", "A"])
        assert rc != 0 and "成员" in err.getvalue(), (rc, err.getvalue())
        ms.clear_cache()
        cur = ms.get(card.id, "A")
        assert cur.owner == "bob" and cur.priority == "" and len(ms.events(card.id, project="A")) == 1

        # comment 带非成员 owner + 附件：拒绝且附件文件 / 元数据 / 事件都不落
        with tempfile.TemporaryDirectory() as ftd:
            fp = os.path.join(ftd, "shot.png")
            with open(fp, "wb") as f:
                f.write(b"PNGDATA")
            for extra in (["--owner", "alice"], ["--owner", ""]):
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    rc = cli.main(["--as", "bob", "comment", card.id, "带附件更新",
                                   "-p", "A", "--image", fp] + extra)
                assert rc != 0 and "指派" in err.getvalue(), (extra, rc, err.getvalue())
                ms.clear_cache()
                assert ms.get(card.id, "A").owner == "bob"
                assert len(ms.events(card.id, project="A")) == 1
                assert ms.list_attachments(card.id, project="A") == []
                assert _folder_files(db) == []
        _close(ms)


# ---------- 3. HTTP：create / update / comment 校验成员，拒绝时无部分写入 ----------
def test_http_owner_rejections_leave_no_partial_writes_and_history():
    from adapters.web_api import Api

    with _env():
        # 全局记住的是 alice（不在 A）；bob 用 Cookie 会话操作 A，默认 owner 必须是会话身份 bob
        _us, ms, board = _fixture(saved="alice")
        api = Api(ms)
        st, body, _ct, hdr = api.post("/api/auth/login", {"name": "bob"})
        assert st == 200, body
        ck_b = hdr["Set-Cookie"].split(";")[0]
        db = ms.ws_row("A")["db"]
        png = base64.b64encode(b"PNGDATA").decode("ascii")

        # create：非成员 owner + 新标签 + 附件 → 400，标签 / 卡 / 附件 / 事件都不落
        st, body = api.post("/api/item", {
            "project": "A", "title": "坏卡", "owner": "alice",
            "tags": ["NeverTag"], "tag_descriptions": {"NeverTag": "不该建"},
            "files": [{"name": "shot.png", "data": png}],
        }, headers={"Cookie": ck_b})
        d = _j(body)
        assert st == 400 and "成员" in d["error"], (st, d)
        ms.clear_cache()
        assert ms.query(project="A") == []
        assert ms.list_tags("A") == []
        assert _folder_files(db) == []
        assert [e for e in ms.feed() if e.get("project") == "A"] == []

        # 未传 owner 的合法建卡：Cookie 会话默认给 bob（不是全局 alice），编号仍是 #1
        st, body = api.post("/api/item", {"project": "A", "title": "默认指派"},
                            headers={"Cookie": ck_b})
        d = _j(body)
        assert st == 200 and d["owner"] == "bob" and d["id"] == "#1", d

        # update：非成员拒绝；字段 / 事件不变
        evs_before = len(ms.events(d["id"], project="A"))
        st, body = api.post("/api/item/update", {
            "id": d["id"], "project": "A", "priority": "P1", "owner": "alice",
        }, headers={"Cookie": ck_b})
        assert st == 400 and "成员" in _j(body)["error"], (st, body)
        ms.clear_cache()
        cur = ms.get(d["id"], "A")
        assert cur.owner == "bob" and cur.priority == "" and len(ms.events(d["id"], project="A")) == evs_before

        # comment：带非成员 owner / 非法清空 + 附件 → 400，附件文件和元数据都不落
        for owner in ("alice", ""):
            st, body = api.post("/api/item/comment", {
                "id": d["id"], "project": "A", "text": "带附件更新",
                "changes": {"owner": owner},
                "files": [{"name": "shot.png", "data": png}],
            }, headers={"Cookie": ck_b})
            assert st == 400 and "指派" in _j(body)["error"], (owner, st, body)
            ms.clear_cache()
            assert ms.get(d["id"], "A").owner == "bob"
            assert ms.list_attachments(d["id"], project="A") == []
            assert _folder_files(db) == []
            assert len(ms.events(d["id"], project="A")) == evs_before

        # 合法指派 + 评论带附件成功
        st, body = api.post("/api/item/comment", {
            "id": d["id"], "project": "A", "text": "给 Hera",
            "changes": {"owner": "Hera"},
        }, headers={"Cookie": ck_b})
        assert st == 200 and ms.get(d["id"], "A").owner == "Hera", (st, body)
        st, body = api.post("/api/item/comment", {
            "id": d["id"], "project": "A", "text": "正常附件",
            "files": [{"name": "ok.png", "data": png}],
        }, headers={"Cookie": ck_b})
        assert st == 200 and len(ms.list_attachments(d["id"], project="A")) == 1, (st, body)

        # 移除 Hera 后：旧卡原 owner 保留；无关编辑 / 附件更新可以；改成非成员 / 退出成员拒绝
        ms.remove_member("A", "Hera")
        ms.clear_cache()
        assert ms.get(d["id"], "A").owner == "Hera"
        st, body = api.post("/api/item/update", {
            "id": d["id"], "project": "A", "priority": "P2",
        }, headers={"Cookie": ck_b})
        assert st == 200 and ms.get(d["id"], "A").owner == "Hera", (st, body)
        st, body = api.post("/api/item/comment", {
            "id": d["id"], "project": "A", "text": "旧卡无关更新",
            "files": [{"name": "old.png", "data": png}],
        }, headers={"Cookie": ck_b})
        assert st == 200 and ms.get(d["id"], "A").owner == "Hera", (st, body)
        st, body = api.post("/api/item/update", {
            "id": d["id"], "project": "A", "owner": "alice",
        }, headers={"Cookie": ck_b})
        assert st == 400 and "成员" in _j(body)["error"], (st, body)
        # 未改动旧卡原指派（仍写 Hera）视为无变化，保留旧值
        st, body = api.post("/api/item/update", {
            "id": d["id"], "project": "A", "owner": "Hera",
        }, headers={"Cookie": ck_b})
        assert st == 200 and ms.get(d["id"], "A").owner == "Hera", (st, body)
        # 改给当前成员 bob 可以；之后再改回已退出成员 Hera 拒绝
        st, body = api.post("/api/item/update", {
            "id": d["id"], "project": "A", "owner": "bob",
        }, headers={"Cookie": ck_b})
        assert st == 200 and ms.get(d["id"], "A").owner == "bob", (st, body)
        st, body = api.post("/api/item/update", {
            "id": d["id"], "project": "A", "owner": "Hera",
        }, headers={"Cookie": ck_b})
        assert st == 400 and "成员" in _j(body)["error"], (st, body)
        _close(ms)


# ---------- 4. UI：默认指派记忆 + 仓库隔离、忽略旧共享值与已退出成员 ----------
def test_ui_owner_memory_scoped_source_contract():
    src = open(APP_JS, encoding="utf-8").read()

    def block(start, end):
        a = src.index(start)
        b = src.index(end, a + len(start))
        return src[a:b]

    # 不再读写旧共享 bt_new_owner（只允许 removeItem 清理）
    assert 'localStorage.getItem("bt_new_owner")' not in src
    assert 'localStorage.setItem("bt_new_owner"' not in src
    assert 'localStorage.removeItem("bt_new_owner")' in src
    helpers = block("function newOwnerMemoryKey(", "/*指派给下拉里的一项")
    for needle in ("bt_new_owner:v2:", "encodeURIComponent(u)", "encodeURIComponent(p)",
                   'localStorage.removeItem("bt_new_owner")'):
        assert needle in helpers, "owner 记忆隔离 helper 缺少：%s" % needle
    open_new = block("function openNew()", "\nfunction closeNew()")
    assert "applyNewOwnerDefault(form)" in open_new
    submit = block("async function submitNew(", "\n/* ---------- 绑定")
    assert "writeNewOwnerMemory(state.userName, it.project || body.project, body.owner)" in submit
    assert 'localStorage.setItem("bt_new_owner"' not in submit
    change = block('$("#form").project.addEventListener("change"', '\n  $("#cancelProj")')
    assert "applyNewOwnerDefault($(\"#form\"))" in change
    members = block("async function refreshNewMembers(", "\n/*筛选后只剩一两行时")
    for needle in ("ownerNamesFromMembers(list)", "names.includes(state.newOwnerAuto)",
                   "state.newOwnerAuto", "state.userName", "localStorage.removeItem"):
        assert needle in members, "成员清单回来后的失效默认值处理缺少：%s" % needle
    clear = block("function clearUserCaches()", "function sessionStale")
    assert 'localStorage.removeItem("bt_new_owner")' in clear
    assert "state.newOwnerAuto = \"\"" in clear


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
