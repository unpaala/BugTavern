# -*- coding: utf-8 -*-
"""系统管理员全仓权限、角色标识、操作日志与系统管理员移交。

全部使用临时目录 + 合成数据；不读写真实配置 / 密码 / 台账。
"""
from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")
INDEX_HTML = os.path.join(ROOT, "adapters", "ui", "index.html")
I18N_JSON = os.path.join(ROOT, "adapters", "ui", "i18n.json")


@contextlib.contextmanager
def _env():
    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR",
            "BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT"]
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_sysadmin_") as root:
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


def _j(body):
    return json.loads(body.decode("utf-8"))


def _cookie(hdr):
    return hdr["Set-Cookie"].split(";")[0]


def _cookie_value(hdr):
    return _cookie(hdr).split("=", 1)[1]


def _cli(argv, stdin_text=None):
    from adapters import cli
    out, err = io.StringIO(), io.StringIO()
    old_stdin = sys.stdin
    if stdin_text is not None:
        sys.stdin = io.StringIO(stdin_text)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = cli.main(argv)
            except SystemExit as e:
                rc = int(e.code or 0)
    finally:
        sys.stdin = old_stdin
    return rc, out.getvalue(), err.getvalue()


def _fixture():
    """alice = 系统管理员（B 管理员/成员，不是 A/C 成员）；bob = A 管理员+成员；
 carol = A 普通成员 + C 管理员/成员；Hera = AI Agent，仅 A 成员。"""
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    us = UserSettings()
    us.save(user_name="alice")
    ms = MultiStore(Workspaces(), settings=us)
    ms.add_user("bob")
    ms.add_user("carol")
    ms.add_user("Hera", "agent")
    with ms.actor_scope("bob"):
        ms.add_project(Project(code="A", name="A"))
        ms.add_member("A", "carol")
        ms.add_member("A", "Hera")
    with ms.actor_scope("alice"):
        ms.add_project(Project(code="B", name="B"))
    with ms.actor_scope("carol"):
        ms.add_project(Project(code="C", name="C"))
    board = ItemBoard(ms, lambda: "2026-12-26T10:00:00")
    ca = board.create("A", "A 卡", actor="bob", owner="bob")
    board.comment(ca.id, "A 评论", actor="carol", project="A")
    cb = board.create("B", "B 卡", actor="alice", owner="alice")
    return us, ms, ca, cb


def _login(api, name, password=None):
    body = {"name": name}
    if password is not None:
        body["password"] = password
    st, data, _ct, hdr = api.post("/api/auth/login", body)
    assert st == 200, (name, st, data)
    return _cookie(hdr), hdr


def test_system_admin_sees_and_manages_all_repos_without_membership():
    from adapters.web_api import Api

    with _env():
        us, ms, ca, cb = _fixture()
        api = Api(ms)
        ck_a, _ = _login(api, "alice")

        # 全部已登记仓库可见，角色标为 system_admin；不是 A/C 成员，也不自动进成员表 / 替换仓管
        st, body = api.handle("/api/projects", headers={"Cookie": ck_a})
        assert st == 200, body
        ps = {p["code"]: p for p in _j(body)}
        assert set(ps) == {"A", "B", "C"}, ps
        for code in ("A", "B", "C"):
            assert ps[code]["role"] == "system_admin" and ps[code]["is_admin"] is True, ps[code]
            assert ps[code]["is_system_admin"] is True, ps[code]
        assert ps["A"]["admin"] == "bob" and ps["A"]["is_member"] is False, ps["A"]
        assert ps["B"]["admin"] == "alice" and ps["B"]["is_member"] is True, ps["B"]
        assert ps["C"]["admin"] == "carol" and ps["C"]["is_member"] is False, ps["C"]

        st, body = api.handle("/api/members?project=A", headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        rows = _j(body)
        assert [(m["name"], m["role"], m["admin"]) for m in rows] == [
            ("bob", "repo_admin", True), ("carol", "member", False), ("Hera", "agent", False)], rows
        assert all(m["name"] != "alice" for m in rows), "系统管理员不会被自动写进成员表"

        # 非成员系统管理员可像仓管一样增减成员；仓管仍是 bob，系统管理员不加入
        st, body = api.post("/api/member", {"project": "C", "name": "bob"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.handle("/api/members?project=C", headers={"Cookie": ck_a})
        rows = _j(body)
        assert [(m["name"], m["role"], m["admin"]) for m in rows] == [
            ("carol", "repo_admin", True), ("bob", "member", False)], rows
        st, body = api.post("/api/member/remove", {"project": "C", "name": "bob"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)

        # 仓库设置（改名 / 别名）、卡片类型、标签
        st, body = api.post("/api/project/update", {
            "code": "C", "new_name": "C 改名", "alias": "c-alias"},
            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        d = _j(body)
        assert d["name"] == "C 改名" and d["alias"] == "c-alias", d
        st, body = api.post("/api/type", {"project": "A", "name": "Hotfix",
                                          "description": "紧急修复"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.post("/api/tag", {"project": "A", "name": "urgent",
                                         "description": "紧急处理"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)

        # 非成员系统管理员建卡：未显式指派 → 回退到 A 仓库管理员 bob；显式指派给非成员仍拒
        st, body = api.post("/api/item", {
            "project": "A", "title": "系管建的卡", "kind": "Bug",
            "description": "不破坏成员指派约束"}, headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        assert _j(body)["owner"] == "bob", _j(body)
        st, body = api.post("/api/item", {
            "project": "A", "title": "坏指派", "kind": "Bug", "owner": "alice"},
            headers={"Cookie": ck_a})
        assert st == 400 and "不是仓库 A 的成员" in _j(body)["error"], (st, body)
        # 卡片操作（评论 / 更新）也可在非成员仓库进行
        st, body = api.post("/api/item/comment", {
            "id": ca.id.lstrip("#"), "project": "A", "text": "系管评论",
            "changes": {"priority": "P1"}}, headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        assert ms.get(ca.id, "A").priority == "P1"
        assert all(m["name"] != "alice" for m in ms.list_members("A"))

        # 低权拒绝：carol 此刻仍是 A 普通成员 / C 管理员，不能跨到 B，也管不了 A 的类型 / 成员 / 设置
        ck_c, _ = _login(api, "carol")
        for path in ("/api/board?project=B", "/api/members?project=B", "/api/users"):
            st, body = api.handle(path, headers={"Cookie": ck_c})
            assert st == 403, (path, st, body)
        st, body = api.post("/api/type", {"project": "A", "name": "X", "description": "x"},
                            headers={"Cookie": ck_c})
        assert st == 403, (st, body)
        st, body = api.post("/api/member", {"project": "A", "name": "bob"},
                            headers={"Cookie": ck_c})
        assert st == 403, (st, body)
        st, body = api.post("/api/settings", {"ledger_template": "x"}, headers={"Cookie": ck_c})
        assert st == 403, (st, body)

        # 系统管理员可把仓库管理员移交给本库另一位普通用户；原仓管降为成员，系统管理员不进成员表
        st, body = api.post("/api/member/transfer_admin", {
            "project": "A", "name": "carol"}, headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        d = _j(body)
        assert d["previous"] == "bob" and d["admin"] == "carol", d
        assert [(m["name"], m["admin"]) for m in ms.list_members("A")] == [
            ("bob", False), ("carol", True), ("Hera", False)]
        # 原仓管 bob 降为普通成员后失去管理权；新仓管 carol 可以管理 A
        ck_b, _ = _login(api, "bob")
        st, body = api.post("/api/type", {"project": "A", "name": "BobNo",
                                          "description": "no"}, headers={"Cookie": ck_b})
        assert st == 403, (st, body)
        st, body = api.post("/api/type", {"project": "A", "name": "CarolOk",
                                          "description": "ok"}, headers={"Cookie": ck_c})
        assert st == 200, (st, body)

        # AI Agent：A 成员可读 / 可评论，但不能管仓库 / 建仓 / 管池
        st, body = api.handle("/api/board?project=A", headers={"X-BT-Actor": "Hera"})
        assert st == 200, (st, body)
        for payload, path in (({"project": "A", "name": "X", "description": "x"}, "/api/type"),
                              ({"name": "新仓"}, "/api/project"),
                              ({"name": "dave"}, "/api/user")):
            st, body = api.post(path, dict(payload, actor="Hera"))
            assert st == 403, (path, st, body)
        _close(ms)


def test_admin_log_append_only_scoped_redacted_and_consistent():
    import sqlite3
    from adapters import data_dir as data_dir_mod
    from adapters import auth as auth_mod
    from adapters.web_api import Api

    with _env():
        us, ms, ca, cb = _fixture()
        api = Api(ms)
        ck_a, hdr_login = _login(api, "alice")
        login_token = _cookie_value(hdr_login)

        def n_log():
            return len(us.admin_log(limit=1000))

        # 失败的尝试不产生日志
        n0 = n_log()
        st, body = api.post("/api/user", {"name": "alice"}, headers={"Cookie": ck_a})
        assert st in (400, 409), (st, body)
        st, body = api.post("/api/system_admin/transfer", {"name": "Hera"},
                            headers={"Cookie": ck_a})
        assert st == 400, (st, body)
        assert n_log() == n0, "失败操作不应写管理员日志"

        # 用户池 / 成员 / 仓库设置 / 类型 / 标签 / 两级移交 / 密码
        st, body = api.post("/api/user", {"name": "dave"}, headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.post("/api/user/kind", {"name": "dave", "kind": "agent"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.post("/api/user/kind", {"name": "dave", "kind": "user"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.post("/api/user/rename", {"name": "dave", "new_name": "dave2"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.post("/api/member", {"project": "A", "name": "dave2"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        # dave2 是 A 普通成员、不是管理员
        ck_d, hdr_d = _login(api, "dave2")
        st, body = api.handle("/api/admin_log", headers={"Cookie": ck_d})
        assert st == 403, (st, body)
        st, body = api.post("/api/member/remove", {"project": "A", "name": "dave2"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.post("/api/type", {"project": "A", "name": "Hotfix",
                                          "description": "紧急修复"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.post("/api/tag", {"project": "A", "name": "urgent",
                                         "description": "紧急处理"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.post("/api/project/update", {
            "code": "A", "new_name": "A 改名", "alias": "a-alias"},
            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.post("/api/member/transfer_admin", {
            "project": "A", "name": "carol"}, headers={"Cookie": ck_a})
        assert st == 200, (st, body)

        # 仓库管理员 bob（移交前已是 A 管理员；这里先测 bob 视角再移交）
        # 注意：上面已经把 A 管理员移交给 carol，bob 已降为成员；改用 carol 验证仓管范围
        ck_c, _ = _login(api, "carol")
        st, body = api.handle("/api/admin_log", headers={"Cookie": ck_c})
        assert st == 200, (st, body)
        rows_c = _j(body)
        assert rows_c and {r["project"] for r in rows_c} <= {"A", "C"}, rows_c
        assert any(r["project"] == "A" for r in rows_c), rows_c
        actions_c = {r["action"] for r in rows_c if r["project"] == "A"}
        assert {"member.add", "member.remove", "type.add", "tag.add",
                "repo.rename", "repo.update", "repo_admin.transfer"} <= actions_c, actions_c
        assert not any(r["action"].startswith(("user.", "password.", "system_admin."))
                       for r in rows_c), "仓库管理员看不到全局用户池 / 密码 / 系管移交日志"
        # carol 是 C 管理员但不能看 A 以外仓库；C 的日志她能看到（空/仅 C），查 B 被拒
        st, body = api.handle("/api/admin_log?project=B", headers={"Cookie": ck_c})
        assert st == 403, (st, body)
        st, body = api.handle("/api/admin_log?project=C", headers={"Cookie": ck_c})
        assert st == 200 and all(r["project"] == "C" for r in _j(body)), body
        # 普通成员（dave2 已被移出；用 Hera AI Agent）和未登录都看不到日志
        st, body = api.handle("/api/admin_log", headers={"X-BT-Actor": "Hera"})
        assert st == 403, (st, body)
        us.save(user_name="")                     # 清掉本机记住的上次登录用户名，模拟真正未登录
        st, body = api.handle("/api/admin_log")
        assert st == 401, (st, body)
        st, body = api.handle("/api/admin_log", headers={"Cookie": "bt_user=nobody"})
        assert st == 401, (st, body)

        # 密码：设置后日志只记动作，不记密码 / 哈希 / 盐 / 令牌
        secret = "S3cret-Pass-xyz-89"
        st, body, _ct, hdr_pw = api.post("/api/password/set", {"new_password": secret},
                                         headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        ck_a = _cookie(hdr_pw)                       # 会话已换发，旧令牌失效
        pw_token = _cookie_value(hdr_pw)
        rec = us.password_get("alice")
        assert rec and rec["algo"] == "scrypt" and set(rec) == {
            "algo", "n", "r", "p", "dklen", "salt", "hash"}, rec
        assert secret not in json.dumps(rec, ensure_ascii=False)
        assert rec["hash"] != secret and rec["salt"] != secret

        # 系统管理员移交（两级移交的另一级）：原子改 settings + 记日志
        st, body = api.post("/api/system_admin/transfer", {"name": "bob"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        assert us.load()["system_admin"] == "bob"

        # 新系统管理员 bob（无密码）看全局日志
        ck_b, _ = _login(api, "bob")
        st, body = api.handle("/api/admin_log?limit=500", headers={"Cookie": ck_b})
        assert st == 200, (st, body)
        rows = _j(body)
        actions = {r["action"] for r in rows}
        assert {"user.add", "user.kind", "user.rename", "member.add", "member.remove",
                "type.add", "tag.add", "repo.rename", "repo.update",
                "repo_admin.transfer", "password.set",
                "system_admin.transfer"} <= actions, actions
        assert all(r["project"] in ("", "A", "B", "C") for r in rows), rows
        globals_ = [r for r in rows if r["project"] == ""]
        assert any(r["action"] == "system_admin.transfer" and r["target"] == "bob"
                   and r["actor"] == "alice" and r["changes"].get("from") == "alice"
                   and r["changes"].get("to") == "bob" for r in globals_), globals_
        assert any(r["action"] == "password.set" and r["target"] == "alice" for r in globals_)

        # 日志不含密码、盐 / 哈希、令牌；数据库里也不存明文密码 / 原始令牌
        blob = json.dumps(rows, ensure_ascii=False)
        for needle in (secret, login_token, pw_token, rec["salt"], rec["hash"],
                       auth_mod.token_hash(pw_token), "scrypt", "password_hash"):
            assert needle not in blob, "日志泄漏敏感值：%r" % needle
        sysdb = data_dir_mod.system_db_path()
        raw_db = open(sysdb, "rb").read()
        assert secret.encode("utf-8") not in raw_db, "系统库不能存明文密码"
        assert pw_token.encode("utf-8") not in raw_db, "系统库不能存原始会话令牌"
        assert auth_mod.token_hash(pw_token).encode("utf-8") in raw_db, "会话只存令牌哈希"

        # 只追加：直接 UPDATE / DELETE 被触发器拒绝
        con = sqlite3.connect(sysdb)
        try:
            for sql in ("UPDATE admin_log SET action='x' WHERE id=1",
                        "DELETE FROM admin_log WHERE id=1"):
                try:
                    con.execute(sql)
                    con.commit()
                    raise AssertionError("应被只追加触发器拒绝：" + sql)
                except sqlite3.DatabaseError as e:
                    assert "只追加" in str(e), e
        finally:
            con.close()
        _close(ms)


def test_system_admin_transfer_validation_sessions_restart_and_cas():
    from adapters import data_dir as data_dir_mod
    from adapters.multi_store import MultiStore
    from adapters.system_db import SystemDB
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from adapters.web_api import Api

    with _env():
        us, ms, ca, cb = _fixture()
        api = Api(ms)
        ck_a, hdr_a = _login(api, "alice")
        ck_b_before, _ = _login(api, "bob")

        # 拒绝：空 / 自己 / AI / 不存在 / 非系管
        for body, needle in (
            ({"name": ""}, "缺新系统管理员"),
            ({"name": "alice"}, "自己"),
            ({"name": "Hera"}, "AI Agent"),
            ({"name": "不存在"}, "不在用户池"),
        ):
            st, data = api.post("/api/system_admin/transfer", body,
                                headers={"Cookie": ck_a})[:2]
            assert st == 400 and needle in _j(data)["error"], (body, st, data)
        st, data = api.post("/api/system_admin/transfer", {"name": "carol"},
                            headers={"Cookie": ck_b_before})[:2]
        assert st == 403, (st, data)
        assert us.load()["system_admin"] == "alice"
        assert not any(r["action"] == "system_admin.transfer"
                       for r in us.admin_log(limit=100))

        # CLI 同样校验；成功后输出 previous/admin
        rc, out, err = _cli(["--as", "bob", "sysadmin", "transfer", "carol"])
        assert rc != 0 and "只有现任系统管理员" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "alice", "sysadmin", "transfer", "Hera"])
        assert rc != 0 and "AI Agent" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "alice", "--json", "sysadmin", "transfer", "bob"])
        assert rc == 0, (rc, out, err)
        res = json.loads(out)
        assert res == {"ok": True, "previous": "alice", "admin": "bob"}, res
        assert UserSettings().load()["system_admin"] == "bob"

        # 仓库身份独立保留：A 管理员仍是 bob，B 管理员仍是 alice；不自动互加成员
        assert ms._store("A").get_admin() == "bob"
        assert ms._store("B").get_admin() == "alice"
        assert ms._store("C").get_admin() == "carol"
        assert set(ms._store("A").list_members()) == {"bob", "carol", "Hera"}
        assert set(ms._store("B").list_members()) == {"alice"}
        assert "bob" not in ms._store("B").list_members()

        # 跨会话立即生效：alice 旧 Cookie 失去系统特权（仍是 B 仓管），bob 旧 Cookie 立即获得
        st, body = api.handle("/api/settings", headers={"Cookie": ck_a})
        d = _j(body)
        assert st == 200 and d["system"]["is_system_admin"] is False, d
        assert d["system"]["role"] == "user", d
        st, body = api.post("/api/settings", {"ledger_template": "x"},
                            headers={"Cookie": ck_a})
        assert st == 403, (st, body)
        st, body = api.handle("/api/users", headers={"Cookie": ck_a})
        assert st == 403, (st, body)
        st, body = api.handle("/api/projects", headers={"Cookie": ck_a})
        ps = {p["code"]: p for p in _j(body)}
        assert set(ps) == {"B"}, "原系管现只按成员 / 仓管身份看到 B"
        assert ps["B"]["admin"] == "alice" and ps["B"]["role"] == "repo_admin", ps["B"]
        st, body = api.handle("/api/admin_log?limit=200", headers={"Cookie": ck_a})
        assert st == 200 and all(r["project"] == "B" for r in _j(body)), body

        st, body = api.handle("/api/users", headers={"Cookie": ck_b_before})
        assert st == 200, (st, body)
        assert {u["name"]: u["role"] for u in _j(body)}["bob"] == "system_admin"
        st, body = api.handle("/api/admin_log?limit=200", headers={"Cookie": ck_b_before})
        assert st == 200, (st, body)
        assert any(r["action"] == "system_admin.transfer"
                   for r in _j(body)), "新系管可看全局日志（含移交记录）"
        # 新系管可管理非成员仓库 C，且不会成为 C 成员 / 替代仓管
        st, body = api.post("/api/type", {"project": "C", "name": "FromBob",
                                          "description": "新系管添加"},
                            headers={"Cookie": ck_b_before})
        assert st == 200, (st, body)
        assert ms._store("C").get_admin() == "carol"
        assert "bob" not in ms._store("C").list_members()

        # 重启：新进程 / 新实例后 system_admin 持久化，旧会话失效，重新登录仍有效
        ms2 = MultiStore(Workspaces(), settings=UserSettings())
        api2 = Api(ms2)
        st, body = api2.handle("/api/users", headers={"Cookie": ck_b_before})
        assert st == 401, "重启后旧会话令牌失效"
        st, body, _ct, hdr = api2.post("/api/auth/login", {"name": "bob"})
        assert st == 200 and _j(body)["is_system_admin"] is True, body
        ck_b2 = _cookie(hdr)
        st, body = api2.handle("/api/users", headers={"Cookie": ck_b2})
        assert st == 200 and {u["name"]: u["role"] for u in _j(body)}["bob"] == "system_admin"

        # 并发 CAS：两个同期望值的移交只有一个成功，且只追加一条日志
        db_path = data_dir_mod.system_db_path()
        dbs = [SystemDB(db_path), SystemDB(db_path)]
        barrier = threading.Barrier(2)
        results = []

        def worker(idx, target):
            barrier.wait()
            entry = {"at": "2026-12-26T12:00:00", "actor": "bob",
                     "action": "system_admin.transfer", "project": "",
                     "target": target, "changes": {"from": "bob", "to": target}}
            ok = dbs[idx].transfer_system_admin_cas("bob", target, entry)
            results.append((target, ok))

        before = len([r for r in us.admin_log(limit=1000)
                      if r["action"] == "system_admin.transfer"])
        th = [threading.Thread(target=worker, args=(0, "alice")),
              threading.Thread(target=worker, args=(1, "carol"))]
        for t in th:
            t.start()
        for t in th:
            t.join()
        wins = [t for t, ok in results if ok]
        assert len(wins) == 1, results
        assert UserSettings().load()["system_admin"] == wins[0]
        after_rows = [r for r in us.admin_log(limit=1000)
                      if r["action"] == "system_admin.transfer"]
        assert len(after_rows) == before + 1, after_rows
        newest = after_rows[0]
        assert newest["actor"] == "bob" and newest["target"] == wins[0], newest
        assert newest["changes"] == {"from": "bob", "to": wins[0]}, newest
        _close(ms)
        _close(ms2)


def test_role_data_cli_parity_and_ui_contracts():
    from adapters.web_api import Api

    with _env():
        us, ms, ca, cb = _fixture()
        api = Api(ms)

        ck_a, _ = _login(api, "alice")
        st, body = api.handle("/api/auth/users", headers={"Cookie": ck_a})
        au = _j(body)
        roles = {u["name"]: u["role"] for u in au["users"]}
        assert roles == {"alice": "system_admin", "bob": "user", "carol": "user"}, roles
        assert all(u["has_password"] is False for u in au["users"])
        st, body = api.handle("/api/users", headers={"Cookie": ck_a})
        users = {u["name"]: u for u in _j(body)}
        assert users["alice"]["role"] == "system_admin"
        assert users["bob"]["role"] == "user" and users["bob"]["projects"] == ["A"]
        assert users["carol"]["role"] == "user" and users["carol"]["projects"] == ["A", "C"]
        assert users["Hera"]["role"] == "agent"
        st, body = api.handle("/api/members?project=B", headers={"Cookie": ck_a})
        rows = _j(body)
        assert [(m["name"], m["role"], m["system_admin"], m["admin"]) for m in rows] == [
            ("alice", "system_admin", True, True)], rows

        # 仓库上下文：仓管 / 成员 / AI；非仓库上下文普通用户（含仓管）是 user
        ck_b, _ = _login(api, "bob")
        st, body = api.handle("/api/projects", headers={"Cookie": ck_b})
        ps = {p["code"]: p for p in _j(body)}
        assert ps["A"]["role"] == "repo_admin" and ps["A"]["is_admin"] is True, ps
        st, body = api.handle("/api/settings", headers={"Cookie": ck_b})
        assert _j(body)["system"]["role"] == "user", body
        st, body = api.handle("/api/members?project=A", headers={"Cookie": ck_b})
        assert [(m["name"], m["role"]) for m in _j(body)] == [
            ("bob", "repo_admin"), ("carol", "member"), ("Hera", "agent")], body
        ck_c, _ = _login(api, "carol")
        st, body = api.handle("/api/projects", headers={"Cookie": ck_c})
        ps = {p["code"]: p for p in _j(body)}
        assert ps["A"]["role"] == "member" and ps["C"]["role"] == "repo_admin", ps
        st, body = api.handle("/api/projects", headers={"X-BT-Actor": "Hera"})
        assert st == 200 and [(p["code"], p["role"]) for p in _j(body)] == [("A", "agent")], body

        # CLI 同权：角色数据一致；系管可管理非成员仓库；非成员系统管理员建卡默认回退仓管
        rc, out, err = _cli(["--as", "alice", "--json", "member", "ls", "-p", "A"])
        assert rc == 0, (rc, out, err)
        assert [(m["name"], m["role"]) for m in json.loads(out)] == [
            ("bob", "repo_admin"), ("carol", "member"), ("Hera", "agent")], out
        rc, out, err = _cli(["--as", "bob", "--json", "project", "ls"])
        assert rc == 0 and [(p["code"], p["role"]) for p in json.loads(out)] == [
            ("A", "repo_admin")], (rc, out, err)
        rc, out, err = _cli(["--as", "carol", "--json", "project", "ls"])
        assert rc == 0 and [(p["code"], p["role"]) for p in json.loads(out)] == [
            ("A", "member"), ("C", "repo_admin")], (rc, out, err)
        rc, out, err = _cli(["--as", "Hera", "--json", "project", "ls"])
        assert rc == 0 and [(p["code"], p["role"]) for p in json.loads(out)] == [
            ("A", "agent")], (rc, out, err)
        # 非成员系管建卡：没有显式 owner 时回退到本仓管理员 bob（清掉本机记住的登录名，
        # 避免它恰好是本仓成员 carol 而按「默认当前用户」命中）
        us.save(user_name="")
        rc, out, err = _cli(["--as", "alice", "add", "系管 CLI 卡", "-p", "A"])
        assert rc == 0, (rc, out, err)
        rc, out, err = _cli(["--as", "alice", "add", "坏指派卡", "-p", "A",
                             "--owner", "alice"])
        assert rc != 0 and "不是仓库 A 的成员" in err, (rc, out, err)
        st, body = api.handle("/api/board?project=A", headers={"Cookie": ck_a})
        items = {i["title"]: i for i in _j(body)}
        assert items["系管 CLI 卡"]["owner"] == "bob", items["系管 CLI 卡"]
        assert "坏指派卡" not in items

        # UI 契约：角色短标/完整名三语、密码输入、系统管理员移交需确认、操作日志入口
        src = io.open(APP_JS, encoding="utf-8").read()
        html = io.open(INDEX_HTML, encoding="utf-8").read()
        i18n = json.load(io.open(I18N_JSON, encoding="utf-8"))
        for key in ("role.short.systemAdmin", "role.short.repoAdmin",
                    "role.short.member", "role.short.agent", "role.short.user",
                    "role.systemAdmin", "role.repoAdmin", "role.member",
                    "role.agent", "role.user"):
            assert key in i18n["zh-CN"], key
        assert [i18n["zh-CN"]["role.short." + k] for k in
                ("systemAdmin", "repoAdmin", "member", "agent", "user")] == [
            "系管", "仓管", "成员", "AI", "用户"]
        assert [i18n["zh-TW"]["role.short." + k] for k in
                ("systemAdmin", "repoAdmin", "member", "agent", "user")] == [
            "系管", "倉管", "成員", "AI", "使用者"]
        assert [i18n["en"]["role.short." + k] for k in
                ("systemAdmin", "repoAdmin", "member", "agent", "user")] == [
            "SysAdmin", "RepoAdmin", "Member", "AI", "User"]
        for needle in ("function roleShort", "function roleFull", "function roleBadgeHtml",
                       "function renderLoginUsers", "function syncLoginPassword",
                       "function openPasswordModal", "function submitPasswordModal",
                       "function transferSysAdminInline", "function loadAdminLog",
                       "function canViewAdminLog", "sysadmin.transferConfirm",
                       "password.changeMsg"):
            assert needle in src, needle
        # 主界面顶部用户切换框（updateUserPill / currentContextRole）已删除
        assert "function updateUserPill" not in src
        assert "function currentContextRole" not in src
        assert 'id="loginPassword"' in html and 'type="password"' in html
        assert 'data-i18n-aria-label="login.passwordLabel"' in html
        assert 'id="pwdModal"' in html and 'id="adminLogGroup"' in html
        assert 'id="transferSysAdmin"' in html
        _close(ms)


def test_project_update_admin_log_only_real_changes():
    """POST /api/project/update 只在显示名实际变化时记 repo.rename，
 只改别名 / 重复保存不记多余记录；真实改名与别名同时变更两条都记；code 与当前显示名不同也按显示名比较。"""
    from adapters.web_api import Api
    from core.projects.model import Project

    with _env():
        us, ms, ca, cb = _fixture()
        with ms.actor_scope("alice"):
            ms.add_project(Project(code="North", name="North"))
            ms.add_project(Project(code="north-code", name="North Display"))
        api = Api(ms)
        ck_a, _ = _login(api, "alice")

        def all_logs():
            st, body = api.handle("/api/admin_log?limit=1000", headers={"Cookie": ck_a})
            assert st == 200, (st, body)
            return _j(body)

        def project_logs(code):
            st, body = api.handle("/api/admin_log?project=%s&limit=500" % code,
                                  headers={"Cookie": ck_a})
            assert st == 200, (st, body)
            return _j(body)

        def post_update(payload):
            st, body = api.post("/api/project/update", payload,
                                headers={"Cookie": ck_a})
            assert st == 200, (payload, st, body)
            return _j(body)

        def new_entries(before_all, after_all, code):
            old_ids = {e["id"] for e in before_all}
            fresh = [e for e in after_all if e["id"] not in old_ids and e["project"] == code]
            return list(reversed(fresh))          # 按时间正序（旧 → 新）

        def assert_history_preserved(before_all, after_all):
            old = {e["id"]: e for e in before_all}
            now = {e["id"]: e for e in after_all}
            assert set(old) <= set(now), "只追加历史不能丢记录"
            for i, e in old.items():
                # project_name 是读取时按当前显示名投影的；落库字段（时间 / 操作者 / 动作 / 仓库 code / 对象 / 变更）不可改写
                a = {k: v for k, v in e.items() if k != "project_name"}
                b = {k: v for k, v in now[i].items() if k != "project_name"}
                assert b == a, ("历史日志被改写", i, a, b)

        base_north = project_logs("North")
        assert [e["action"] for e in base_north] == ["project.add"], base_north

        # 1. 仅改别名：code / new_name 都等于当前显示名 North → 只记一条 repo.update，不记 rename
        before = all_logs()
        d = post_update({"code": "North", "new_name": "North", "alias": "NN"})
        assert d["code"] == "North" and d["name"] == "North" and d["alias"] == "NN", d
        after = all_logs()
        assert_history_preserved(before, after)
        assert len(after) - len(before) == 1, (len(before), len(after), after[:3])
        fresh = new_entries(before, after, "North")
        assert len(fresh) == 1 and fresh[0]["action"] == "repo.update", fresh
        assert fresh[0]["target"] == "North", fresh[0]
        assert fresh[0]["changes"] == {"alias": {"from": "", "to": "NN"}}, fresh[0]

        # 2. 重复保存同一组值：不新增任何日志
        before = all_logs()
        d = post_update({"code": "North", "new_name": "North", "alias": "NN"})
        assert d["name"] == "North" and d["alias"] == "NN", d
        after = all_logs()
        assert len(after) == len(before), (len(before), len(after), after[:3])
        assert_history_preserved(before, after)

        # 3. 真实改名（不改别名）：只记一条 repo.rename 旧显示名 → 新显示名
        before = all_logs()
        d = post_update({"code": "North", "new_name": "North2"})
        assert d["code"] == "North" and d["name"] == "North2" and d["alias"] == "NN", d
        after = all_logs()
        assert_history_preserved(before, after)
        assert len(after) - len(before) == 1, (len(before), len(after), after[:4])
        fresh = new_entries(before, after, "North")
        assert [e["action"] for e in fresh] == ["repo.rename"], fresh
        assert fresh[0]["target"] == "North2" and fresh[0]["changes"] == {
            "from": "North", "to": "North2"}, fresh[0]

        # 4. 名称与别名同时变更：先 repo.rename 再 repo.update，两条都在且顺序正确
        before = all_logs()
        d = post_update({"code": "North", "new_name": "North3", "alias": "N3"})
        assert d["code"] == "North" and d["name"] == "North3" and d["alias"] == "N3", d
        after = all_logs()
        assert_history_preserved(before, after)
        assert len(after) - len(before) == 2, (len(before), len(after), after[:5])
        fresh = new_entries(before, after, "North")
        assert [e["action"] for e in fresh] == ["repo.rename", "repo.update"], fresh
        assert fresh[0]["target"] == "North3" and fresh[0]["changes"] == {
            "from": "North2", "to": "North3"}, fresh[0]
        assert fresh[1]["target"] == "North3" and fresh[1]["changes"] == {
            "alias": {"from": "NN", "to": "N3"}}, fresh[1]
        # 同时变更后再重复保存：仍不新增
        before = all_logs()
        post_update({"code": "North", "new_name": "North3", "alias": "N3"})
        after = all_logs()
        assert len(after) == len(before), (len(before), len(after))
        assert_history_preserved(before, after)

        # 5. code 与当前显示名不同：按显示名判断（north-code / North Display，保存同名只记别名更新）
        before = all_logs()
        d = post_update({"code": "north-code", "new_name": "North Display", "alias": "ND"})
        assert d["code"] == "north-code" and d["name"] == "North Display" and d["alias"] == "ND", d
        after = all_logs()
        assert_history_preserved(before, after)
        assert len(after) - len(before) == 1, (len(before), len(after), after[:3])
        fresh = new_entries(before, after, "north-code")
        assert [e["action"] for e in fresh] == ["repo.update"], fresh
        assert fresh[0]["changes"] == {"alias": {"from": "", "to": "ND"}}, fresh[0]
        # 该仓库真实改名：按显示名比较，记 repo.rename 旧显示名 → 新显示名
        before = all_logs()
        d = post_update({"code": "north-code", "new_name": "North Display 2"})
        assert d["code"] == "north-code" and d["name"] == "North Display 2", d
        after = all_logs()
        assert_history_preserved(before, after)
        assert len(after) - len(before) == 1, (len(before), len(after), after[:4])
        fresh = new_entries(before, after, "north-code")
        assert [e["action"] for e in fresh] == ["repo.rename"], fresh
        assert fresh[0]["changes"] == {
            "from": "North Display", "to": "North Display 2"}, fresh[0]
        _close(ms)


def _close(ms):
    try:
        ms.clear_cache()
    except Exception:                              # noqa: BLE001
        pass


def _main():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                     # noqa: BLE001
            import traceback
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
            traceback.print_exc()
    print("\n%d/%d 通过" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    _main()
