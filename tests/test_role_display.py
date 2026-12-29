# -*- coding: utf-8 -*-
""" 角色显示：
 · 角色短标徽标样式统一；
 · 名字旁默认仍显示最高角色（系管 > 仓管 > 成员 > AI）；
 · 仓库设置「我的角色」写清当前用户在本仓库同时具备的全部角色（如 系统管理员 · 仓库管理员）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STYLE_CSS = os.path.join(ROOT, "adapters", "ui", "style.css")
APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")
I18N_JSON = os.path.join(ROOT, "adapters", "ui", "i18n.json")

NODE = shutil.which("node")


def _css_rule(src, selector):
    m = re.search(r"(?m)^%s\s*\{([^}]*)\}" % re.escape(selector), src)
    assert m, "找不到 CSS 规则：%s" % selector
    return m.group(1)


def test_role_badges_share_one_geometry_and_colors():
    css = open(STYLE_CSS, encoding="utf-8").read()
    base = _css_rule(css, ".ukind")
    for prop in ("display:inline-block", "font-size:10px", "line-height:15px",
                 "padding:0 5px", "border-radius:4px", "font-weight:600",
                 "border:1px solid", "white-space:nowrap"):
        assert prop in base, "统一角色徽标基础样式缺 %s：%s" % (prop, base)
    # 各角色只换配色，不能再各自覆盖半径 / 字号 / 内边距
    for role in ("sysadmin", "admin", "member", "user", "agent"):
        rule = _css_rule(css, ".ukind.%s" % role)
        for bad in ("border-radius", "padding", "font-size", "line-height"):
            assert bad not in rule, ".ukind.%s 不应单独覆盖 %s：%s" % (role, bad, rule)
    # 旧版重复的 .ukind.admin 规则已清除（只应出现一次）
    assert css.count(".ukind.admin{") == 1, css.count(".ukind.admin{")
    assert css.count(".ukind.sysadmin{") == 1 and css.count(".ukind.member{") == 1
    # 主界面顶部用户切换框已删除，对应 .userpill 样式一并清掉
    assert ".userpill" not in css


def test_repo_role_list_shows_all_roles_and_ui_wiring():
    src = open(APP_JS, encoding="utf-8").read()
    assert "function repoRoleList(p)" in src
    assert "dataset.roles" in src and "roleFull(r)" in src
    assert 'class="rolesep"' in src and "·" in src
    block = src[src.index("function refreshRepoRoleLabels("):src.index("/*设置页「界面语言」下拉")]
    assert "repoRoleList(p)" in block and "names.map(" in block
    assert 'roleBadgeHtml("repo_admin")' in block  # 仓库管理员字段仍按仓管徽标显示

    # 真实跑 JS：各种角色组合
    node = NODE
    if not node:
        return
    m = re.search(r"function repoRoleList\(p\)\s*\{.*?\n\}\n", src, re.S)
    assert m, "找不到 repoRoleList"
    script = "\n".join([
        "let state = {};",
        m.group(0),
        "const cases = [",
        "  [{userName:'unpaala', isSystemAdmin:true, users:[]},",
        "   {role:'system_admin', is_system_admin:true, admin:'unpaala', is_member:true}],",
        "  [{userName:'unpaala', isSystemAdmin:true, users:[]},",
        "   {role:'system_admin', is_system_admin:true, admin:'bob', is_member:true}],",
        "  [{userName:'unpaala', isSystemAdmin:true, users:[]},",
        "   {role:'system_admin', is_system_admin:true, admin:'bob', is_member:false}],",
        "  [{userName:'bob', isSystemAdmin:false, users:[]},",
        "   {role:'repo_admin', is_system_admin:false, admin:'bob', is_member:true}],",
        "  [{userName:'bob', isSystemAdmin:false, users:[]},",
        "   {role:'member', is_system_admin:false, admin:'alice', is_member:true}],",
        "  [{userName:'Hera', isSystemAdmin:false, users:[]},",
        "   {role:'agent', is_system_admin:false, admin:'alice', is_member:true}],",
        "];",
        "const out = cases.map(([s, p]) => { state = s; return repoRoleList(p); });",
        "console.log(JSON.stringify(out));",
    ])
    r = subprocess.run([node, "-"], input=script, capture_output=True, text=True,
                       encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got == [
        ["system_admin", "repo_admin"],
        ["system_admin", "member"],
        ["system_admin"],
        ["repo_admin"],
        ["member"],
        ["agent"],
    ], got


def test_role_labels_trilingual_full_names_exist():
    i18n = json.load(open(I18N_JSON, encoding="utf-8"))
    for loc in ("zh-CN", "zh-TW", "en"):
        for k in ("role.systemAdmin", "role.repoAdmin", "role.member", "role.agent",
                  "role.user", "role.short.systemAdmin", "role.short.repoAdmin",
                  "role.short.member", "role.short.agent", "role.short.user"):
            assert i18n[loc].get(k), (loc, k)
    assert i18n["zh-CN"]["role.systemAdmin"] == "系统管理员"
    assert i18n["zh-CN"]["role.repoAdmin"] == "仓库管理员"
    # 名字旁仍是最高角色短标（userChipHtml 源里按 m.role 显示）
    src = open(APP_JS, encoding="utf-8").read()
    chip = src[src.index("function userChipHtml("):src.index("function userMenuTarget(")]
    assert 'data-role="${esc(role)}"' in chip
    assert "m.role ||" in chip
    assert 'class="ukind ${r[2]}"' in chip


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
