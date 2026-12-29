# -*- coding: utf-8 -*-
"""切换用户不误退出。

 · 点「切换用户」只打开选择层，不结束会话、不刷新；取消 / 仍选当前用户保持原会话，
 不重新验证密码、不调登录或退出接口；
 · 只有真正切换到其他用户才重新鉴权（受保护账户须密码）并清缓存重进；
 · 显式「退出登录」仍是单独动作。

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
INDEX_HTML = os.path.join(ROOT, "adapters", "ui", "index.html")
APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")
I18N_JSON = os.path.join(ROOT, "adapters", "ui", "i18n.json")


@contextlib.contextmanager
def _env():
    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR",
            "BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT"]
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_switch_") as root:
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
    api = Api(ms)
    return ms, us, api


def _login(api, name, password=None, headers=None):
    body = {"name": name}
    if password is not None:
        body["password"] = password
    rsp = api.post("/api/auth/login", body, headers=headers)
    st, data = rsp[0], rsp[1]
    assert st == 200, (name, st, data)
    hdr = rsp[3] if len(rsp) > 3 else None
    cookie = hdr["Set-Cookie"].split(";")[0] if hdr and "Set-Cookie" in hdr else ""
    return st, _j(data), hdr, cookie


def test_same_user_switch_and_login_keep_session_without_refresh():
    with _env():
        ms, _us, api = _fixture()
        _st, _d, _h, ck = _login(api, "alice")
        # 给 alice 设密码：验证「同用户保持会话」不需要重新输密码，也不换发令牌
        st, body, _ct, hdr = api.post("/api/password/set", {"new_password": "secret1"},
                                      headers={"Cookie": ck})
        assert st == 200, (st, body)
        ck = hdr["Set-Cookie"].split(";")[0]
        token = ck.split("=", 1)[1]

        # 先访问一次，填充服务端仓库连接缓存
        st, body = api.handle("/api/projects", headers={"Cookie": ck})
        assert st == 200 and [p["code"] for p in _j(body)] == ["A"], body
        assert ms._cache, "先让缓存有内容"

        # /api/auth/switch 同一用户：保持原会话（无 Set-Cookie）、不清缓存、不要求密码
        rsp = api.post("/api/auth/switch", {"name": "alice"}, headers={"Cookie": ck})
        st, data = rsp[0], rsp[1]
        extra = rsp[3] if len(rsp) > 3 else None
        d = _j(data)
        assert st == 200 and d["user"] == "alice" and d.get("unchanged") is True, d
        assert "Set-Cookie" not in (extra or {}), "同用户不应重发 Cookie"
        assert ms._cache, "同用户切换不应清缓存"
        st2, body2 = api.handle("/api/projects", headers={"Cookie": ck})
        assert st2 == 200 and [p["code"] for p in _j(body2)] == ["A"], "原 Cookie 仍有效"

        # /api/auth/login 同一用户同样保持会话（不要求密码、不换令牌）
        rsp = api.post("/api/auth/login", {"name": "alice"}, headers={"Cookie": ck})
        assert rsp[0] == 200 and _j(rsp[1]).get("unchanged") is True
        assert len(rsp) < 4 or "Set-Cookie" not in (rsp[3] or {})
        assert ms._cache
        st2, _b = api.handle("/api/settings", headers={"Cookie": ck})
        assert st2 == 200
        assert token in ck


def test_switching_to_another_user_still_requires_auth_and_clears_cache():
    with _env():
        ms, _us, api = _fixture()
        _s, _d, _h, ck_a = _login(api, "alice")
        st, body, _ct, hdr = api.post("/api/password/set", {"new_password": "secret1"},
                                      headers={"Cookie": ck_a})
        assert st == 200
        ck_a = hdr["Set-Cookie"].split(";")[0]

        _s, _d, _h, ck_b = _login(api, "bob")
        st, body = api.handle("/api/projects", headers={"Cookie": ck_b})
        assert st == 200 and [p["code"] for p in _j(body)] == ["A"]
        assert ms._cache

        # 切到受保护的 alice：缺密码 / 错密码仍拒绝，当前会话原样保留
        st, body = api.post("/api/auth/switch", {"name": "alice"}, headers={"Cookie": ck_b})[:2]
        assert st == 400 and "请输入密码" in _j(body)["error"], (st, body)
        st, body = api.post("/api/auth/switch", {"name": "alice", "password": "wrong"},
                            headers={"Cookie": ck_b})[:2]
        assert st == 403 and "密码不正确" in _j(body)["error"], (st, body)
        st, body = api.handle("/api/projects", headers={"Cookie": ck_b})
        assert st == 200, "切换失败不能清掉当前 bob 会话"

        # 正确密码切过去：正常登录并清缓存
        st, body, _ct, hdr = api.post("/api/auth/switch",
                                      {"name": "alice", "password": "secret1"},
                                      headers={"Cookie": ck_b})
        assert st == 200 and _j(body)["user"] == "alice", (st, body)
        assert ms._cache == {}, "真正切换他人后应清连接缓存"
        assert "Set-Cookie" in hdr and hdr["Set-Cookie"].split(";")[0] != ck_b
        ck_a2 = hdr["Set-Cookie"].split(";")[0]
        st, body = api.handle("/api/projects", headers={"Cookie": ck_a2})
        assert st == 200 and [p["code"] for p in _j(body)] == ["A"]

        # AI Agent 不能从登录页切换
        st, body = api.post("/api/auth/switch", {"name": "carol"}, headers={"Cookie": ck_a2})[:2]
        assert st == 400 and "AI Agent" in _j(body)["error"], (st, body)


def test_logout_still_ends_session():
    with _env():
        _ms, _us, api = _fixture()
        _s, _d, _h, ck = _login(api, "bob")
        st, body, _ct, hdr = api.post("/api/auth/logout", {}, headers={"Cookie": ck})
        assert st == 200 and _j(body)["authenticated"] is False, (st, body)
        st, _b = api.handle("/api/projects", headers={"Cookie": ck})
        assert st == 401


def test_ui_source_switch_flow():
    html = open(INDEX_HTML, encoding="utf-8").read()
    js = open(APP_JS, encoding="utf-8").read()
    i18n = json.load(open(I18N_JSON, encoding="utf-8"))

    # 登录层有取消按钮（切换模式才显示）；设置里「切换用户」「退出登录」分开两个按钮
    assert 'id="loginCancel"' in html and "hidden" in html[html.index('id="loginCancel"'):html.index('id="loginCancel"') + 160]
    assert 'id="switchUserSetting"' in html and 'id="logoutUser"' in html
    assert 'id="switchUserSetting"' in html and 'data-i18n="login.switch"' in html
    assert 'id="logoutUser"' in html and 'data-i18n="login.logout"' in html
    # 静态原文 == 键表（三语都有新键）
    for loc in ("zh-CN", "zh-TW", "en"):
        for k in ("login.switch", "login.logout", "login.switchGo", "login.currentTag",
                  "login.switchHint"):
            assert k in i18n[loc] and i18n[loc][k], (loc, k)

    # 打开切换层：不调用 logout / 不清缓存
    op = js[js.index("async function openSwitchUser("):js.index("/*取消切换 / 仍选当前用户")]
    assert "clearUserCaches" not in op
    assert 'api("/api/auth/logout"' not in op
    assert "showLogin({switch: true})" in op

    # 取消 / 仍选当前用户：只关选择层，保留状态，不调任何接口
    cancel = js[js.index("function cancelSwitchUser("):js.index("/*「退出登录」仍是单独的显式动作")]
    assert "clearUserCaches" not in cancel and "api(" not in cancel and "showLogin" not in cancel
    assert "state.loginSwitching = false" in cancel
    assert '$("#loginScreen")' in cancel and "hidden = true" in cancel

    # 登录层：同用户直接取消；受保护密码框在同用户时不显示
    enter = js[js.index("async function onLoginEnter("):js.index("async function doLogin(")]
    assert "state.loginSwitching && name === state.userName" in enter
    assert "cancelSwitchUser(); return;" in enter
    sync = js[js.index("function syncLoginPassword("):js.index("function renderLoginUsers(")]
    assert "state.loginSwitching && state.loginPicked === state.userName" in sync
    assert "u.has_password) && !isCurrent" in sync
    rl = js[js.index("function renderLoginUsers("):js.index("async function showLogin(")]
    assert 'data-current="${isCurrent ? "1" : "0"}"' in rl
    assert "login.currentTag" in rl

    # 只有真正切换到他人（doLogin 成功后）才清缓存并重进
    login = js[js.index("async function doLogin("):js.index("/*点「切换用户」只打开选择层")]
    assert login.index('api("/api/auth/login"') < login.index("clearUserCaches()") < login.index("await enterApp()")

    # 退出登录单独保留：先清缓存再 logout 再回登录页
    logout = js[js.index("async function logoutUser("):js.index("async function onChangeDataDir(")]
    assert logout.index("clearUserCaches()") < logout.index('api("/api/auth/logout"') < logout.index("await showLogin()")

    # 点击接线 + Esc 取消切换
    assert 'id="switchUserBtn"' not in html
    assert "$(\"#switchUserBtn\")" not in js
    assert "$(\"#switchUserSetting\").onclick = openSwitchUser" in js
    assert "$(\"#logoutUser\").onclick = logoutUser" in js
    assert "$(\"#loginCancel\").onclick = cancelSwitchUser" in js
    assert 'state.loginSwitching) { cancelSwitchUser(); return; }' in js
    assert "state.loginSwitching = false;" in js  # clearUserCaches / cancel 重置
    assert "syncLoginChrome" in js


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                      # noqa: BLE001
            import traceback
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
            traceback.print_exc()
    print("\n%d/%d 通过" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
