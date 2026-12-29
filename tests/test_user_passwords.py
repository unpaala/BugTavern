# -*- coding: utf-8 -*-
"""可选登录密码、会话失效、受保护身份拦截、CLI 交互、改名/改类型/删除/合并。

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

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)


@contextlib.contextmanager
def _env():
    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR",
            "BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT"]
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_user_pw_") as root:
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
    else:
        sys.stdin = io.StringIO("")                # 无输入：受保护账户应直接失败，不会挂起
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
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    us = UserSettings()
    us.save(user_name="alice")
    ms = MultiStore(Workspaces(), settings=us)
    ms.add_user("bob")
    ms.add_user("Hera", "agent")
    with ms.actor_scope("bob"):
        ms.add_project(Project(code="A", name="A"))
        ms.add_member("A", "Hera")
        ms.add_member("A", "alice")
    board = ItemBoard(ms, lambda: "2026-12-26T10:00:00")
    card = board.create("A", "保护测试卡", actor="bob", owner="bob")
    return us, ms, card


def _login(api, name, password=None):
    body = {"name": name}
    if password is not None:
        body["password"] = password
    st, data, _ct, hdr = api.post("/api/auth/login", body)
    assert st == 200, (name, st, data)
    return _cookie(hdr), hdr, _j(data)


def _set_password(api, cookie, new, old=None, path="/api/password/set"):
    body = {"new_password": new}
    if old is not None:
        body["current_password"] = old
    st, data, _ct, hdr = api.post(path, body, headers={"Cookie": cookie})
    assert st == 200, (st, data)
    return _cookie(hdr), hdr, _j(data)


def test_password_scrypt_lifecycle_and_session_invalidation():
    from adapters import auth as auth_mod
    from adapters import data_dir as data_dir_mod
    from adapters.web_api import Api

    with _env():
        us, ms, card = _fixture()
        api = Api(ms)
        ck1, hdr1, status = _login(api, "alice")
        assert hdr1["Set-Cookie"].count("HttpOnly") == 1, hdr1["Set-Cookie"]
        assert status["has_password"] is False

        # 没登录 / 仅凭 actor 声明不能设置密码
        st, body = api.post("/api/password/set", {"new_password": "x"})[:2]
        assert st == 401, (st, body)
        st, body = api.post("/api/password/set", {"new_password": "x", "actor": "alice"})[:2]
        assert st == 401, (st, body)
        st, body = api.post("/api/password/change",
                            {"current_password": "x", "new_password": "y"})[:2]
        assert st == 401, (st, body)
        st, body = api.post("/api/password/cancel", {"current_password": "x"})[:2]
        assert st == 401, (st, body)
        # 未设置密码时不能改 / 取消
        st, body = api.post("/api/password/change",
                            {"current_password": "x", "new_password": "y"},
                            headers={"Cookie": ck1})[:2]
        assert st == 400 and "还没设置密码" in _j(body)["error"], (st, body)
        st, body = api.post("/api/password/cancel", {"current_password": "x"},
                            headers={"Cookie": ck1})[:2]
        assert st == 400 and "还没设置密码" in _j(body)["error"], (st, body)
        # 新密码校验（空 / 非字符串 / 控制字符 / 过长）
        for bad in ("", 123, "a\nb", "x" * 129, None):
            st, body = api.post("/api/password/set", {"new_password": bad},
                                headers={"Cookie": ck1})[:2]
            assert st == 400, (bad, st, body)
        assert us.has_password("alice") is False

        # 设置密码：只存 scrypt 派生记录；旧会话失效并换发新令牌
        secret1 = "Pass9zq1xa2m"
        ck2, hdr2, res = _set_password(api, ck1, secret1)
        token2 = _cookie_value(hdr2)
        assert res["has_password"] is True
        assert "HttpOnly" in hdr2["Set-Cookie"]
        st, body = api.handle("/api/projects", headers={"Cookie": ck1})
        assert st == 401, "密码变更后旧会话应失效"
        st, body = api.handle("/api/projects", headers={"Cookie": ck2})
        assert st == 200, body
        rec = us.password_get("alice")
        assert rec and rec["algo"] == "scrypt" and set(rec) == {
            "algo", "n", "r", "p", "dklen", "salt", "hash"}, rec
        assert all(c in "0123456789abcdef" for c in rec["salt"] + rec["hash"])
        assert len(bytes.fromhex(rec["salt"])) == 16
        assert len(bytes.fromhex(rec["hash"])) == 32
        assert auth_mod.verify_password(secret1, rec) is True
        assert auth_mod.verify_password(secret1 + "x", rec) is False

        # 列表只暴露 has_password 布尔值；设置页不吐派生记录
        st, body = api.handle("/api/users", headers={"Cookie": ck2})
        users = {u["name"]: u for u in _j(body)}
        assert users["alice"]["has_password"] is True and users["bob"]["has_password"] is False
        assert rec["salt"] not in body.decode("utf-8") and rec["hash"] not in body.decode("utf-8")
        st, body = api.handle("/api/settings", headers={"Cookie": ck2})
        d = _j(body)
        assert d["has_password"] is True and d["system"]["has_password"] is True
        assert rec["salt"] not in body.decode("utf-8") and rec["hash"] not in body.decode("utf-8")
        st, body = api.handle("/api/auth/users")
        au = {u["name"]: u for u in _j(body)["users"]}
        assert au["alice"]["has_password"] is True and au["bob"]["has_password"] is False

        # 受保护账户登录 / 切换必须验证密码
        for body, code, needle in (
            ({"name": "alice"}, 400, "请输入密码"),
            ({"name": "alice", "password": "wrong"}, 403, "密码不正确"),
            ({"name": "alice", "password": ""}, 400, "请输入密码"),
        ):
            st, data = api.post("/api/auth/login", body)[:2]
            assert st == code and needle in _j(data)["error"], (body, st, data)
            st, data = api.post("/api/auth/switch", body)[:2]
            assert st == code and needle in _j(data)["error"], (body, st, data)
        # 失败的切换不动当前会话
        ck_b, _h, _d = _login(api, "bob")
        st, _body = api.post("/api/auth/switch", {"name": "alice"}, headers={"Cookie": ck_b})[:2]
        assert st == 400
        st, _body = api.handle("/api/projects", headers={"Cookie": ck_b})
        assert st == 200, "切换失败不应清掉 bob 当前会话"
        ck_login, _h, login_status = _login(api, "alice", secret1)
        assert login_status["has_password"] is True
        st, body, _ct, hdr = api.post("/api/auth/switch", {"name": "alice", "password": secret1},
                                      headers={"Cookie": ck_b})
        assert st == 200 and _j(body)["user"] == "alice", (st, body)

        # 改密码：必须验证原密码；成功后旧会话全部失效（包括当前请求用的旧令牌）
        st, body = api.post("/api/password/change", {"new_password": "new"},
                            headers={"Cookie": ck2})[:2]
        assert st == 400 and "请输入原密码" in _j(body)["error"], (st, body)
        st, body = api.post("/api/password/change",
                            {"current_password": "bad", "new_password": "new"},
                            headers={"Cookie": ck2})[:2]
        assert st == 403 and "原密码不正确" in _j(body)["error"], (st, body)
        st, body = api.post("/api/password/change",
                            {"current_password": secret1, "new_password": ""},
                            headers={"Cookie": ck2})[:2]
        assert st == 400, (st, body)
        secret2 = "Pass2fn7h5m9"
        ck3, hdr3, res = _set_password(api, ck2, secret2, old=secret1,
                                       path="/api/password/change")
        assert res["has_password"] is True
        for old_ck in (ck2, ck_login, _cookie(hdr)):
            st, _b = api.handle("/api/settings", headers={"Cookie": old_ck})
            assert st == 401, "旧会话 / 旧登录令牌应已失效"
        st, body = api.handle("/api/settings", headers={"Cookie": ck3})
        assert st == 200, body
        st, body = api.post("/api/auth/login", {"name": "alice", "password": secret1})[:2]
        assert st == 403, (st, body)
        _ck_now, _h, _d = _login(api, "alice", secret2)

        # 取消密码：验证原密码；取消后旧会话失效，可重新免密码登录
        st, body = api.post("/api/password/cancel", {"current_password": "bad"},
                            headers={"Cookie": ck3})[:2]
        assert st == 403 and "原密码不正确" in _j(body)["error"], (st, body)
        st, body, _ct, hdr4 = api.post("/api/password/cancel",
                                       {"current_password": secret2},
                                       headers={"Cookie": ck3})
        assert st == 200 and _j(body)["has_password"] is False, (st, body)
        ck4 = _cookie(hdr4)
        st, _b = api.handle("/api/settings", headers={"Cookie": ck3})
        assert st == 401, "取消密码后旧令牌也应失效"
        st, _b = api.handle("/api/settings", headers={"Cookie": ck4})
        assert st == 200
        assert us.has_password("alice") is False
        _ck_free, _h, st_free = _login(api, "alice")
        assert st_free["has_password"] is False

        # 已设置密码时重复设置被拒
        secret3 = "Passsamepw123"
        ck5, _h, _d = _set_password(api, ck4, secret3)
        st, body = api.post("/api/password/set", {"new_password": "again"},
                            headers={"Cookie": ck5})[:2]
        assert st == 400 and "已经设置" in _j(body)["error"], (st, body)

        # 相同密码不同用户：盐 / 哈希不同
        ck_b2, _h, _d = _login(api, "bob")
        _set_password(api, ck_b2, secret3)
        rec_b = us.password_get("bob")
        assert rec_b and rec_b["algo"] == "scrypt"
        assert rec_b["salt"] != us.password_get("alice")["salt"]
        assert rec_b["hash"] != us.password_get("alice")["hash"]
        _login(api, "bob", secret3)

        # 日志无密码 / 哈希 / 盐 / 令牌；系统库无明文密码，只存令牌哈希
        rows = us.admin_log(limit=1000)
        actions = [r["action"] for r in rows]
        for act in ("password.set", "password.change", "password.cancel"):
            assert act in actions, actions
        blob = json.dumps(rows, ensure_ascii=False)
        rec_a = us.password_get("alice")
        for needle in (secret1, secret2, secret3, token2, rec_a["salt"], rec_a["hash"],
                       auth_mod.token_hash(token2), "scrypt"):
            assert needle not in blob, "日志泄漏敏感值：%r" % needle
        _ck_b3, hdr_b3, _d = _login(api, "bob", secret3)
        token_b3 = _cookie_value(hdr_b3)
        raw_db = open(data_dir_mod.system_db_path(), "rb").read()
        for s in (secret1, secret2, secret3):
            assert s.encode("utf-8") not in raw_db, "系统库不能存明文密码"
        assert token_b3.encode("utf-8") not in raw_db, "系统库不能存原始会话令牌"
        assert auth_mod.token_hash(token_b3).encode("utf-8") in raw_db, "会话只存令牌哈希"


def test_protected_identity_blocked_across_channels_sessions_restart_and_cli():
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from adapters.web_api import Api

    with _env():
        us, ms, card = _fixture()
        api = Api(ms)
        ck0, _h, _d = _login(api, "alice")
        secret = "Passprotect9"
        ck_a, hdr_pw, _res = _set_password(api, ck0, secret)
        ck_b, _h, _d = _login(api, "bob")

        # 记住用户名 / 显式 actor / X-BT-Actor / 查询参数 / 请求体声明，都不能仅凭名字获得受保护身份
        us.save(user_name="alice")                 # 模拟重启后「记住上次用户名」
        for path, headers in (
            ("/api/projects", None),
            ("/api/projects?actor=alice", None),
            ("/api/board?project=A", {"X-BT-Actor": "alice"}),
            ("/api/members?project=A&actor=alice", None),
            ("/api/admin_log", None),
            ("/api/projects", {"Cookie": "bt_user=alice"}),
            ("/api/projects", {"Cookie": "bt_user=nobody"}),
        ):
            st, body = api.handle(path, headers=headers)
            assert st == 401, (path, headers, st, body)
        for path, payload, headers in (
            ("/api/item", {"project": "A", "title": "冒名", "actor": "alice"}, None),
            ("/api/item/comment", {"id": card.id.lstrip("#"), "project": "A",
                                   "text": "冒名", "actor": "alice"}, None),
            ("/api/settings", {"user_name": "alice"}, None),
            ("/api/settings", {"ledger_template": "x"}, {"Cookie": "bt_user=alice"}),
            ("/api/system_admin/transfer", {"name": "bob"}, None),
            ("/api/system_admin/transfer", {"name": "bob", "actor": "alice"}, None),
        ):
            st, data = api.post(path, payload, headers=headers)[:2]
            assert st == 401, (path, payload, headers, st, data)
        # 旧用户名 Cookie + 显式 actor：按会话无效 / 冒充拦下（403，同样拿不到受保护身份）
        st, data = api.post("/api/system_admin/transfer",
                            {"name": "bob", "actor": "alice"},
                            headers={"Cookie": "bt_user=alice"})[:2]
        assert st == 403, (st, data)
        assert us.load()["system_admin"] == "alice"

        # 设置入口：不能把记住的登录名改成受保护账户（即使操作人是无密码普通用户）
        st, body = api.post("/api/settings", {"user_name": "alice"},
                            headers={"Cookie": ck_b})[:2]
        assert st == 403 and "不能把设置用户名改成" in _j(body)["error"], (st, body)
        st, body = api.post("/api/settings", {"user_name": "alice", "actor": "bob"})[:2]
        assert st == 403 and "不能只改设置用户名来登录" in _j(body)["error"], (st, body)
        assert us.load()["user_name"] == "alice"

        # 受保护身份可正常验证登录 / 切换
        ck_ok, _h, st_ok = _login(api, "alice", secret)
        assert st_ok["is_system_admin"] is True and st_ok["has_password"] is True

        # 受保护系统管理员的设置 / 移交入口：有有效会话可用；无 Cookie / 旧用户名 Cookie 被拒
        st, body = api.post("/api/settings", {"ledger_template": "自定义"},
                            headers={"Cookie": ck_ok})[:2]
        assert st == 200, (st, body)
        # 再登录一次拿两个有效会话：改密后两个旧会话都应失效
        ck_s1, _h, _d = _login(api, "alice", secret)
        ck_s2, _h, _d = _login(api, "alice", secret)
        st, _b = api.handle("/api/settings", headers={"Cookie": ck_s1})
        st2, _b2 = api.handle("/api/settings", headers={"Cookie": ck_s2})
        assert st == 200 and st2 == 200
        secret_new = "PassprotectB"
        ck_new, _h, _d = _set_password(api, ck_s2, secret_new, old=secret,
                                       path="/api/password/change")
        for stale in (ck_s1, ck_s2, ck_a, ck_ok):
            st, _b = api.handle("/api/settings", headers={"Cookie": stale})
            assert st == 401, "改密后旧会话仍有效"
        st, _b = api.handle("/api/settings", headers={"Cookie": ck_new})
        assert st == 200

        # 重启（新实例 / 新连接）：旧会话失效，记住用户名仍不免验，密码登录恢复
        ms2 = MultiStore(Workspaces(), settings=UserSettings())
        api2 = Api(ms2)
        st, _b = api2.handle("/api/settings", headers={"Cookie": ck_new})
        assert st == 401, "重启后旧令牌应失效"
        us2 = UserSettings()
        us2.save(user_name="alice")
        st, body = api2.handle("/api/projects")
        assert st == 401, "重启后记住用户名不能免验"
        st, body = api2.handle("/api/projects", headers={"Cookie": "bt_user=alice"})
        assert st == 401, "重启后旧用户名 Cookie 不能免验"
        st, body = api2.post("/api/auth/login", {"name": "alice"})[:2]
        assert st == 400, (st, body)
        st, body = api2.post("/api/auth/login", {"name": "alice", "password": secret})[:2]
        assert st == 403, (st, body)
        ck_after, _h, _d = _login(api2, "alice", secret_new)
        st, body = api2.handle("/api/settings", headers={"Cookie": ck_after})
        assert st == 200 and _j(body)["system"]["is_system_admin"] is True
        # 受保护的系管移交入口仍可经有效会话完成
        st, body = api2.post("/api/system_admin/transfer", {"name": "bob"},
                             headers={"Cookie": ck_after})[:2]
        assert st == 200 and us2.load()["system_admin"] == "bob", (st, body)

        # 受保护系管移交后，原身份（有会话）仍能作为普通用户使用但不带系统特权
        st, body = api2.handle("/api/users", headers={"Cookie": ck_after})
        assert st == 403, (st, body)
        st, body = api2.handle("/api/settings", headers={"Cookie": ck_after})
        assert st == 200 and _j(body)["system"]["is_system_admin"] is False

        # CLI：保护账户交互验证（stdin / getpass），不接受密码参数；AI / 无密码兼容
        title = "保护测试卡"
        rc, out, err = _cli(["--as", "alice", "ls", "-p", "A"])
        assert rc == 2 and "需要密码验证" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "alice", "ls", "-p", "A"], stdin_text="wrong\n")
        assert rc == 2 and "需要密码验证" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "alice", "ls", "-p", "A"], stdin_text=secret_new + "\n")
        assert rc == 0 and title in out, (rc, out, err)
        rc, out, err = _cli(["--as", "alice", "--password", secret_new, "ls", "-p", "A"])
        assert rc != 0 and secret_new not in out, (rc, out, err)
        rc, out, err = _cli(["--as", "alice", "password", "set", secret_new])
        assert rc != 0 and "unrecognized" in err, (rc, out, err)
        # AI 与无密码用户照旧，无需密码
        rc, out, err = _cli(["--as", "Hera", "ls", "-p", "A"])
        assert rc == 0 and title in out, (rc, out, err)
        rc, out, err = _cli(["--as", "bob", "ls", "-p", "A"])
        assert rc == 0 and title in out, (rc, out, err)

        # CLI 给自己设置 / 更改 / 取消密码；一律交互输入，错误旧密码不改密码、不写成功日志
        rc, out, err = _cli(["--as", "Hera", "password", "set"], stdin_text="x\n")
        assert rc == 2 and "只属于普通用户" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "bob", "password", "set"], stdin_text="bobpw1\n")
        assert rc == 0 and us2.has_password("bob") is True, (rc, out, err)
        assert "bobpw1" not in out + err
        rc, out, err = _cli(["--as", "bob", "ls", "-p", "A"])
        assert rc == 2 and "需要密码验证" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "bob", "ls", "-p", "A"], stdin_text="bobpw1\n")
        assert rc == 0 and title in out, (rc, out, err)
        n_before = len(us2.admin_log(limit=1000))
        rc, out, err = _cli(["--as", "bob", "password", "change"],
                            stdin_text="wrongold\nnewpw\n")
        assert rc == 2 and "需要密码验证" in err, (rc, out, err)
        assert len(us2.admin_log(limit=1000)) == n_before, "旧密码错误不应写成功日志"
        assert us2.has_password("bob") is True
        rc, out, err = _cli(["--as", "bob", "password", "change"],
                            stdin_text="bobpw1\nbobpw2\n")
        assert rc == 0, (rc, out, err)
        st, body = api2.post("/api/auth/login", {"name": "bob", "password": "bobpw1"})[:2]
        assert st == 403, (st, body)
        _login(api2, "bob", "bobpw2")
        rc, out, err = _cli(["--as", "bob", "password", "cancel"],
                            stdin_text="bobpw2\n")
        assert rc == 0 and us2.has_password("bob") is False, (rc, out, err)
        rc, out, err = _cli(["--as", "bob", "ls", "-p", "A"])
        assert rc == 0 and title in out, (rc, out, err)

        # CLI 日志同样不泄漏任何密码
        blob = json.dumps(us2.admin_log(limit=1000), ensure_ascii=False)
        for pw in (secret, secret_new, "bobpw1", "bobpw2", "newpw"):
            assert pw not in blob, "CLI 管理员日志泄漏密码：%r" % pw
        _close(ms)
        _close(ms2)


def test_password_record_follows_rename_kind_remove_merge():
    from adapters.web_api import Api

    with _env():
        us, ms, card = _fixture()
        api = Api(ms)
        ck_a, _h, _d = _login(api, "alice")
        ck_a, _h, _d = _set_password(api, ck_a, "PassadminPw")

        # bob 设置密码并拿到会话
        ck_b, _h, _d = _login(api, "bob")
        ck_b, _h, _d = _set_password(api, ck_b, "PassbobPw")
        assert us.has_password("bob") is True

        # 改名：密码随用户名走；旧会话失效；旧名不能登录，新名须密码
        st, body = api.post("/api/user/rename", {"name": "bob", "new_name": "robert"},
                            headers={"Cookie": ck_a})[:2]
        assert st == 200 and _j(body)["name"] == "robert", (st, body)
        st, _b = api.handle("/api/projects", headers={"Cookie": ck_b})
        assert st == 401, "改名后旧会话应失效"
        assert us.has_password("bob") is False and us.has_password("robert") is True
        st, body = api.post("/api/auth/login", {"name": "bob"})[:2]
        assert st == 400, (st, body)
        st, body = api.post("/api/auth/login", {"name": "robert"})[:2]
        assert st == 400 and "请输入密码" in _j(body)["error"], (st, body)
        _login(api, "robert", "PassbobPw")

        # 改成 AI Agent：清掉密码记录与旧会话；AI 不能登录；改回普通用户后无密码可登
        # （robert 是 A 的仓库管理员，先把 A 管理员移交给另一位普通用户）
        st, body = api.post("/api/user", {"name": "holder"}, headers={"Cookie": ck_a})[:2]
        assert st == 200, (st, body)
        st, body = api.post("/api/member", {"project": "A", "name": "holder"},
                            headers={"Cookie": ck_a})[:2]
        assert st == 200, (st, body)
        st, body = api.post("/api/member/transfer_admin", {"project": "A", "name": "holder"},
                            headers={"Cookie": ck_a})[:2]
        assert st == 200, (st, body)
        # 改名前 bob 登录把「我的用户名」改成了 bob → 改名后成为 robert；先登录 robert 拿会话，
        # 再登录 alice 让当前记住的用户名回到 alice，才能把 robert 改成 AI Agent（不能改自己）
        ck_r, _h, _d = _login(api, "robert", "PassbobPw")
        ck_a, _h, _d = _login(api, "alice", "PassadminPw")
        st, body = api.post("/api/user/kind", {"name": "robert", "kind": "agent"},
                            headers={"Cookie": ck_a})[:2]
        assert st == 200 and _j(body)["user"]["kind"] == "agent", (st, body)
        assert us.has_password("robert") is False
        st, _b = api.handle("/api/projects", headers={"Cookie": ck_r})
        assert st == 401
        st, body = api.post("/api/auth/login", {"name": "robert"})[:2]
        assert st == 400 and "AI Agent" in _j(body)["error"], (st, body)
        st, body = api.post("/api/user/kind", {"name": "robert", "kind": "user"},
                            headers={"Cookie": ck_a})[:2]
        assert st == 200 and _j(body)["user"]["has_password"] is False, (st, body)
        ck_r2, _h, _d = _login(api, "robert")

        # 删除有密码的用户：密码记录删除、会话失效、不能再登录
        st, body = api.post("/api/user", {"name": "carol"},
                            headers={"Cookie": ck_a})[:2]
        assert st == 200, (st, body)
        ck_c, _h, _d = _login(api, "carol")
        ck_c, _h, _d = _set_password(api, ck_c, "PasscarolPw")
        assert us.has_password("carol") is True
        # carol 刚才登录成了「我的用户名」；重新登录 alice（受保护，须密码）后再删 carol
        ck_a, _h, _d = _login(api, "alice", "PassadminPw")
        st, body = api.post("/api/user/remove", {"name": "carol"},
                            headers={"Cookie": ck_a})[:2]
        assert st == 200, (st, body)
        assert us.has_password("carol") is False
        st, _b = api.handle("/api/projects", headers={"Cookie": ck_c})
        assert st == 401
        st, body = api.post("/api/auth/login", {"name": "carol"})[:2]
        assert st == 400 and "不在用户池" in _j(body)["error"], (st, body)

        # 合并：旧名有密码、目标名没有 → 密码迁到目标名，旧会话失效
        for name in ("dave", "erin"):
            st, body = api.post("/api/user", {"name": name}, headers={"Cookie": ck_a})[:2]
            assert st == 200, (st, body)
        ck_d, _h, _d = _login(api, "dave")
        ck_d, _h, _d = _set_password(api, ck_d, "PassdavePw")
        ck_e, _h, _d = _login(api, "erin")
        st, body = api.post("/api/user/rename", {"name": "dave", "new_name": "erin"},
                            headers={"Cookie": ck_a})[:2]
        assert st == 200 and _j(body)["merged"] is True, (st, body)
        assert us.has_password("dave") is False and us.has_password("erin") is True
        for old_ck in (ck_d, ck_e):
            st, _b = api.handle("/api/projects", headers={"Cookie": old_ck})
            assert st == 401, "合并后旧会话应失效"
        st, body = api.post("/api/auth/login", {"name": "erin"})[:2]
        assert st == 400, (st, body)
        _login(api, "erin", "PassdavePw")

        # 合并：目标名已有密码 → 保留目标密码；被合并名的密码不覆盖目标
        st, body = api.post("/api/user", {"name": "frank"}, headers={"Cookie": ck_a})[:2]
        assert st == 200, (st, body)
        ck_f, _h, _d = _login(api, "frank")
        ck_f, _h, _d = _set_password(api, ck_f, "PassfrankPw")
        ck_f2, _h, _d = _login(api, "frank", "PassfrankPw")
        st, body = api.post("/api/user/rename", {"name": "erin", "new_name": "frank"},
                            headers={"Cookie": ck_a})[:2]
        assert st == 200 and _j(body)["merged"] is True, (st, body)
        assert us.has_password("erin") is False and us.has_password("frank") is True
        st, body = api.handle("/api/projects", headers={"Cookie": ck_f2})
        assert st == 200, "目标用户自己的有效会话不应因并入而失效"
        st, body = api.post("/api/auth/login", {"name": "frank", "password": "PassdavePw"})[:2]
        assert st == 403, (st, body)
        _login(api, "frank", "PassfrankPw")

        # 日志覆盖改名 / 合并 / 改类型 / 删除 / 密码，且无任何密码明文
        rows = us.admin_log(limit=1000)
        actions = {r["action"] for r in rows}
        assert {"user.rename", "user.merge", "user.kind", "user.remove",
                "password.set"} <= actions, actions
        blob = json.dumps(rows, ensure_ascii=False)
        for pw in ("PassadminPw", "PassbobPw", "PasscarolPw",
                   "PassdavePw", "PassfrankPw"):
            assert pw not in blob, pw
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
