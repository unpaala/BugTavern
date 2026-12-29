# -*- coding: utf-8 -*-
"""删除主界面顶部用户切换框，切换只在「设置 → 个人信息」里进行。

 删除主界面顶部「用户名 + 角色短标 · 切换」切换框，切换只在「设置 → 个人信息」里进行。

说明：
 · 顶部切换框整体删除（不是只隐藏文字），不误删顶部页签 / 搜索框 / 新建卡片 / 侧栏设置入口；
 · 设置 → 个人信息的「切换用户」「退出登录」保留，取消 / Esc / 仍选当前用户保持原会话不刷新，
 改选其他普通用户才鉴权切换并清缓存；
 · 清掉仅属于顶部切换框的样式 / 文案键，避免留下死代码。

验证：源码检查 +（有 node + Edge 时）真实 WebUI 操作实测，全部隔离临时数据。
"""
from __future__ import annotations

import gc
import io
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                               # noqa: E402
from _ui_layout_common import (edge_path, make_base_fixture,     # noqa: E402
                               run_ui_driver)

UI = os.path.join(ROOT, "adapters", "ui")
INDEX_HTML = os.path.join(UI, "index.html")
APP_JS = os.path.join(UI, "app.js")
STYLE_CSS = os.path.join(UI, "style.css")
I18N_JSON = os.path.join(UI, "i18n.json")


def test_header_switch_control_removed_and_other_controls_kept():
    html = io.open(INDEX_HTML, encoding="utf-8").read()
    assert 'id="switchUserBtn"' not in html
    assert "userpill" not in html
    assert 'id="switchUserSetting"' in html and 'data-i18n="login.switch"' in html
    assert 'id="logoutUser"' in html and 'data-i18n="login.logout"' in html
    # 顶部其他控件与入口都还在
    header = html[html.index('<header class="top">'):html.index("</header>")]
    for keep in ('id="q"', 'id="newBtn"', 'data-view="board"', 'data-view="mine"',
                 'data-view="week"'):
        assert keep in header, "删除切换框时误删了顶部控件：%s" % keep
    assert 'id="settingsBtn"' in html

    js = io.open(APP_JS, encoding="utf-8").read()
    for gone in ("switchUserBtn", "updateUserPill", "currentContextRole",
                 "login.switchShort", "login.userPill"):
        assert gone not in js, "残留顶部切换框代码：%s" % gone
    assert '$("#switchUserSetting").onclick = openSwitchUser;' in js
    assert '$("#logoutUser").onclick = logoutUser;' in js
    op = js[js.index("async function openSwitchUser("):js.index("/*取消切换 / 仍选当前用户")]
    assert "showLogin({switch: true})" in op
    assert "clearUserCaches" not in op and '/api/auth/logout' not in op

    css = io.open(STYLE_CSS, encoding="utf-8").read()
    assert ".userpill" not in css and ".pillsep" not in css
    assert ".ukind" in css, "角色短标样式仍要保留给设置 / 成员 / 登录页使用"
    assert css.count("{") == css.count("}")

    table = json.load(io.open(I18N_JSON, encoding="utf-8"))
    assert set(table) == {"zh-CN", "zh-TW", "en"}
    for loc in table:
        for dead in ("login.switchTip", "login.userPill", "login.switchShort"):
            assert dead not in table[loc], (loc, dead)
        for keep in ("login.switch", "login.switchGo", "login.logout", "login.currentTag"):
            assert table[loc].get(keep), (loc, keep)


def test_real_browser_switch_only_in_settings_and_still_works():
    if not shutil.which("node") or not edge_path():
        print("（没装 node 或 Edge，UI 浏览器实测跳过）")
        return
    with isolated_env(data_dir=True, repo_root=True) as root:
        ms, board = make_base_fixture(with_bob=True)
        try:
            board.create("Demo", "验证设置内切换用户", kind="Bug",
                         actor="alice", owner="alice", description="顶部切换框移除")
            got = run_ui_driver("header", ms, root)
        finally:
            try:
                ms._cache.clear()
            except Exception:                         # noqa: BLE001
                pass
            gc.collect()

    h = got["header"]
    assert h["hasSwitchUserBtnDom"] is False, "主界面顶部切换按钮已删除"
    assert h["hasUserPillDom"] is False
    assert h["headerHasSwitchText"] is False, h
    assert len(h["tabs"]) == 3 and "台账" in "".join(h["tabs"]), h["tabs"]
    assert h["hasSearch"] and h["hasNewBtn"] and h["hasSettingsBtn"], h
    assert h["hasSwitchUserSetting"] and h["hasLogoutUser"], h
    assert h["switchSettingInSettings"] and h["hasLogoutInSettings"], h

    st = got["settings"]
    assert st["visible"] is True and st["text"] == "切换用户", st
    assert "alice" in st["currentInfo"], st

    layer = got["switchLayer"]
    assert layer["visible"] is True and layer["cancelVisible"] is True, layer
    assert "选择" in layer["hint"], layer
    users = {u["name"]: u["current"] for u in layer["users"]}
    assert users == {"alice": True, "bob": False}, users

    # 取消切换：保持原会话与页面（不刷新、不退出）
    assert got["afterCancel"]["loginHidden"] is True
    assert got["afterCancel"]["statusUser"] == "alice", got["afterCancel"]

    # 从设置真正切换到另一位普通用户
    sw = got["afterSwitch"]
    assert sw["statusUser"] == "bob", sw
    assert "bob" in sw["currentInfo"], sw
    assert sw["hasSwitchUserBtnDom"] is False and sw["hasNewBtn"] is True, sw


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
