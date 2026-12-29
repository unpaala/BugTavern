# -*- coding: utf-8 -*-
"""启动时不再先停在登录页询问，默认以上次退出的身份登录。

说明：
 1. 有效会话直接复用；没有会话时，本机记住的上次登录用户（未显式退出、仍是池内普通用户、
 未设置登录密码）由 /api/auth/status 的 auto_login 给出，界面仍走正式 /api/auth/login
 自动进入（拿会话令牌 / Cookie），不绕过认证；
 2. 受保护账户须密码、首次 / 空池、已显式退出登录、记住的用户已失效 → auto_login 为空，
 回落原登录页按原路径验证；
 3. 重启（新 Api 实例，旧会话令牌失效）后仍以上次登录身份自动进入；显式退出后重启也不自动进；
 4. 权限 / 显式退出语义不变。

全部隔离临时目录 + 合成数据。
"""
from __future__ import annotations

import contextlib
import gc
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")
WEB_API = os.path.join(ROOT, "adapters", "web_api.py")


@contextlib.contextmanager
def _env():
    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR",
            "BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT"]
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_auto_login_") as root:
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


def _fixture():
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.web_api import Api
    from adapters.workspaces import Workspaces
    from core.projects.model import Project

    us = UserSettings()
    us.save(user_name="alice")
    ms = MultiStore(Workspaces(), settings=us)
    ms.add_user("bob")
    ms.add_user("carol", "agent")
    with ms.actor_scope("alice"):
        ms.add_project(Project(code="A", name="A"), creator="alice")
        ms.add_member("A", "bob")
        ms.add_project(Project(code="B", name="B"), creator="alice")
    api = Api(ms)
    return ms, us, api


def _status(api, cookie=""):
    hdrs = {"Cookie": cookie} if cookie else None
    st, body = api.handle("/api/auth/status", headers=hdrs)
    assert st == 200, (st, body)
    return _j(body)


def _login(api, name, password=None):
    body = {"name": name}
    if password is not None:
        body["password"] = password
    rsp = api.post("/api/auth/login", body)
    data = _j(rsp[1])
    hdr = rsp[3] if len(rsp) > 3 else None
    cookie = hdr["Set-Cookie"].split(";")[0] if hdr and "Set-Cookie" in hdr else ""
    return rsp[0], data, cookie


def test_fresh_start_offers_auto_login_and_normal_login_issues_session():
    with _env():
        ms, _us, api = _fixture()
        st = _status(api)
        assert st["authenticated"] is False and st["auto_login"] == "alice", st
        assert st["last_user"] == "alice", st
        # 界面按普通登录接口进入（不绕过认证）：拿到正式会话 Cookie，权限照常
        code, data, ck = _login(api, st["auto_login"])
        assert code == 200 and data["authenticated"] is True and data["user"] == "alice" and ck, data
        st2 = _status(api, ck)
        assert st2["authenticated"] is True and st2["auto_login"] == "", st2
        code, body = api.handle("/api/projects", headers={"Cookie": ck})
        assert code == 200 and [p["code"] for p in _j(body)] == ["A", "B"], body
        # 切换用户后的身份成为下次启动的默认身份
        code, data, ck_b = _login(api, "bob")
        assert code == 200 and data["user"] == "bob", data
        code, body = api.handle("/api/projects", headers={"Cookie": ck_b})
        assert code == 200 and [p["code"] for p in _j(body)] == ["A"], "权限仍按当前身份"
        assert _status(api)["auto_login"] == "bob"


def test_restart_new_instance_auto_logs_last_user_and_ignores_stale_cookie():
    with _env():
        ms, us, api = _fixture()
        _code, _data, ck = _login(api, "bob")
        # 模拟重启：新 Api / 新连接，旧会话令牌（绑定旧服务实例）失效
        from adapters.web_api import Api
        api2 = Api(ms)
        st = _status(api2, ck)
        assert st["authenticated"] is False, "旧会话令牌重启后必须失效"
        assert st["auto_login"] == "bob", "重启后默认以上次退出的身份（bob）自动进入"
        code, data, ck2 = _login(api2, st["auto_login"])
        assert code == 200 and data["user"] == "bob" and ck2 and ck2 != ck, data


def test_explicit_logout_disables_auto_login_even_after_restart():
    with _env():
        ms, us, api = _fixture()
        _code, _data, ck = _login(api, "alice")
        rsp = api.post("/api/auth/logout", {}, headers={"Cookie": ck})
        d = _j(rsp[1])
        assert rsp[0] == 200 and d["authenticated"] is False and d["auto_login"] == "", d
        assert d["last_user"] == "alice", "退出后仍记住上次用户名，只用于登录页预选"
        assert us.load()["user_name"] == "", "显式退出清空 user_name"
        from adapters.web_api import Api
        api2 = Api(ms)
        st2 = _status(api2)
        assert st2["authenticated"] is False and st2["auto_login"] == "" and st2["last_user"] == "alice", st2
        # 退出后重新手动登录，恢复自动进入
        code, data, _ck = _login(api2, "alice")
        assert code == 200 and data["user"] == "alice"
        assert _status(Api(ms))["auto_login"] == "alice"


def test_protected_account_never_auto_logs_in():
    with _env():
        ms, us, api = _fixture()
        _code, _data, ck = _login(api, "alice")
        st, body, _ct, hdr = api.post("/api/password/set", {"new_password": "secret1"},
                                      headers={"Cookie": ck})
        assert st == 200, (st, body)
        ck = hdr["Set-Cookie"].split(";")[0] if hdr and "Set-Cookie" in hdr else ck
        api.post("/api/auth/logout", {}, headers={"Cookie": ck})
        # 重新登录一次让 user_name 重新记住 alice（此时是受保护账户）
        code, _d, _ck2 = _login(api, "alice", "secret1")
        assert code == 200
        from adapters.web_api import Api
        api2 = Api(ms)                      # 重启
        st = _status(api2)
        assert st["authenticated"] is False and st["has_password"] is False, st
        assert st["auto_login"] == "", "受保护账户不能自动登录，必须输密码"
        assert st["last_user"] == "alice"
        code, data, _ = _login(api2, "alice")
        assert code == 400, "不带密码的自动登录被拒"
        # 也绝不靠显式 actor / 记住的用户名取得受保护身份
        code, body = api2.handle("/api/projects", headers={"X-BT-Actor": "alice"})
        assert code in (401, 403), (code, body)


def test_stale_remembered_user_falls_back_to_login_screen():
    with _env():
        ms, us, api = _fixture()
        cur = us.load()
        cur["user_name"] = "bad,name"        # 记住的用户名已失效（非法名 / 历史脏数据）
        us._db.settings_replace(cur)
        st = _status(api)
        assert st["authenticated"] is False and st["auto_login"] == "" and st["user"] == "", st
        # 空池（首次启动）：没有可自动进入的用户
        cur = us.load()
        cur["user_name"] = ""
        cur["members"] = []
        cur["system_admin"] = ""
        us._db.settings_replace(cur)
        st = _status(api)
        assert st["pool_empty"] is True and st["auto_login"] == "", st


def test_source_contract_boot_uses_formal_login_and_keeps_do_login():
    src = open(APP_JS, encoding="utf-8").read()
    boot = src[src.index("async function boot()"):src.index("/*代码更新提示条")]
    assert "st.auto_login" in boot and 'doLogin(st.auto_login, "")' in boot, "启动应按 auto_login 走正式登录"
    assert boot.index("st.auto_login") < boot.index("await showLogin()"), "自动进入失败 / 不可用才回登录页"
    assert "if (!st.authenticated)" in boot
    assert 'api("/api/auth/login", body)' in src
    # 切换用户仍只打开选择层；退出登录不自动再进
    assert "showLogin({switch: true})" in src
    api_src = open(WEB_API, encoding="utf-8").read()
    block = api_src[api_src.index("def _auth_status("):api_src.index("def _names(")]
    assert '"auto_login": auto' in block
    assert "not self._has_password(me)" in block, "自动登录必须排除受保护账户"
    assert "not logged and me" in block, "已有有效会话 / 已退出（me 为空）时不提供自动登录"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
