# -*- coding: utf-8 -*-
"""台账 #84（2026-12-20 用户）：用户池 / 仓库成员的界面 —— 纯函数用 node 实测 + 源码接线检查。

  · 只有 AI Agent 用户右键才有「查看提示词…」（普通用户没有）；
  · 我的用户名没有「改类型」，仓库最后一个成员没有「从本仓库移除」；
  · chip 上带类型标记（AI / 我）、最后一个成员没有 × 删除按钮；
  · 设置页「我的用户名」下面有可折叠的「用户管理」条；仓库成员只能从池子里挑；
  · 输入框按 Enter 提交要避开中文输入法选字的 Enter（isComposing）。

没装 node 时跳过 JS 实测（不拖累纯 Python 环境）。
"""
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")
INDEX_HTML = os.path.join(ROOT, "adapters", "ui", "index.html")
STYLE_CSS = os.path.join(ROOT, "adapters", "ui", "style.css")
I18N_JS = os.path.join(ROOT, "adapters", "ui", "i18n.js")
I18N_JSON = os.path.join(ROOT, "adapters", "ui", "i18n.json")


def _run_js(*cases):
    """cases: (fn_name, [args...]) -> [result, ...]。没装 node 返回 None。
    台账 #85 起 app.js 的文案走三语键表（T = BTI18N.t）：这里按缺省简体装同一份运行时 + 键表。"""
    src = open(APP_JS, encoding="utf-8").read()
    esc = re.search(r"^const esc = .*$", src, re.M)
    assert esc, "app.js 里找不到 esc"
    parts = [esc.group(0),
             "const __bt = require(%s);" % json.dumps(I18N_JS),
             "__bt.install(JSON.parse(require('fs').readFileSync(%s, 'utf8')));" % json.dumps(I18N_JSON),
             "__bt.setLocale('zh-CN');",
             "const T = __bt.t;"]
    fns = sorted({c[0] for c in cases})
    for fn in fns:
        m = re.search(r"function %s\([^)]*\)\s*\{.*?\n\}\n" % re.escape(fn), src, re.S)
        assert m, "app.js 里找不到 %s 函数" % fn
        parts.append(m.group(0))
    node = shutil.which("node")
    if not node:
        return None
    script = (
        "\n".join(parts)
        + "\nconst cases = " + json.dumps(cases, ensure_ascii=False) + ";\n"
        + "const fns = {" + ", ".join(fns) + "};\n"
        + "console.log(JSON.stringify(cases.map(([fn, args]) => fns[fn](...args))));\n"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True,
                         text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_user_menu_acts_only_agents_get_prompt():
    got = _run_js(
        ("userMenuActs", ["user", {}]),
        ("userMenuActs", ["agent", {}]),
        ("userMenuActs", ["user", {"self": True, "inRepo": True, "last": True}]),
        ("userMenuActs", ["agent", {"inRepo": True, "last": False}]),
        ("userMenuActs", ["user", {"inRepo": True, "last": False}]),
        ("userMenuActs", ["user", {"inRepo": True, "last": True}]),
        ("userMenuActs", ["agent", {"inRepo": True, "last": True}]),
        ("userMenuActs", ["user", {"self": True}]),
    )
    if got is None:
        return
    user, agent, selflast, agentrepo, userrepo, userlast, agentlast, selfpool = got
    assert "prompt" not in user, "普通用户右键没有「查看提示词」"
    assert "prompt" not in selfpool, "「我」是普通用户：同样没有「查看提示词」"
    # 软件设置 → 用户管理：改名 / 改类型（「我」不能改）/ 管理所在仓库…
    assert user == ["rename", "kind", "repos"], user
    assert agent == ["prompt", "rename", "kind", "repos"], agent
    assert selfpool == ["rename", "repos"], selfpool
    # 仓库设置 → 仓库成员：2026-12-20 23:13 用户定 —— 只留「查看提示词…」（仅 AI Agent）与「从本仓库移除」
    assert selflast == [], "仓库里最后一位普通成员：没有可做的操作"
    assert userlast == []
    assert agentlast == ["prompt"], "仓库里最后一位 AI Agent：只剩查看提示词"
    assert agentrepo == ["prompt", "unassign"], agentrepo
    assert userrepo == ["unassign"], userrepo
    for repo_acts in (selflast, agentrepo, userrepo, userlast, agentlast):
        for only_pool in ("rename", "kind", "repos"):
            assert only_pool not in repo_acts, "仓库设置的右键菜单里不能出现 %s：%s" % (only_pool, repo_acts)
    for pool_acts in (user, agent, selfpool):
        assert "repos" in pool_acts, "软件设置里右键用户才有「管理所在仓库…」"


def test_prompt_global_default_by_source():
    """台账 #84 跟进：仓库设置打开提示词默认不勾全局；软件设置（用户管理）打开默认勾全局。"""
    got = _run_js(
        ("promptGlobalDefault", ["repo"]),
        ("promptGlobalDefault", ["user"]),
        ("promptGlobalDefault", [""]),
    )
    if got is None:
        return
    assert got[0] is False, "仓库设置里右键打开：默认不勾选「全局使用该身份」"
    assert got[1] is True, "软件设置用户管理里右键打开：默认勾选"
    assert got[2] is True


def test_repo_remove_block_reason_frontend_guard():
    """界面先拦「移除会让仓库空成员」：成员数 > 1 才放行，否则给出带仓库名 + 用户名的提示。"""
    got = _run_js(
        ("repoRemoveBlockReason", [2, "probe", "Reviewer"]),
        ("repoRemoveBlockReason", [1, "probe", "Reviewer"]),
        ("repoRemoveBlockReason", [0, "空仓", "Reviewer"]),
    )
    if got is None:
        return
    ok, only, empty = got
    assert ok == "", ok
    assert "仓库「probe」至少保留一个成员" in only and "Reviewer" in only, only
    assert "空仓" in empty and "至少保留一个成员" in empty, empty


def test_user_chip_html_marks_kind_and_hides_last_remove():
    got = _run_js(
        ("userChipHtml", [{"name": "Reviewer", "kind": "agent", "count": 3},
                          {"inRepo": True, "last": False}]),
        ("userChipHtml", [{"name": "unpaala", "kind": "user", "self": True},
                          {"inRepo": True, "last": True}]),
        ("userChipHtml", [{"name": "未<x>", "kind": "user", "projects": ["A", "B"]}, {}]),
    )
    if got is None:
        return
    reviewer, me, other = got
    assert 'data-name="Reviewer"' in reviewer and 'class="ukind agent"' in reviewer and ">AI<" in reviewer
    assert 'class="rmtype rmmember"' in reviewer and "在用 3 条" in reviewer
    assert 'class="ukind me"' in me and ">我<" in me
    assert "rmmember" not in me and "rmuser" not in me, "我的用户名没有 × 删除按钮"
    assert "未&lt;x&gt;" in other and "所在仓库：A、B" in other
    assert "ukind agent" not in other and "rmmember" not in other
    assert 'class="rmtype rmuser"' in other, "用户池里别人的 chip 有 × 删除按钮"


def test_ui_wiring_for_user_pool():
    html = open(INDEX_HTML, encoding="utf-8").read()
    src = open(APP_JS, encoding="utf-8").read()
    css = open(STYLE_CSS, encoding="utf-8").read()

    # 设置页：用户名下面一条可折叠展开的「用户管理」（在个人信息组里、AGENTS.md 模板前面）
    i_user = html.index('id="saveUserName"')
    i_fold = html.index('<div class="foldsec users-fold"')
    i_tpl = html.index("AGENTS.md 注入模板")
    assert i_user < i_fold < i_tpl, "用户管理条要放在「我的用户名」下面"
    seg = html[i_fold:i_tpl]
    assert 'data-fold' in seg and 'id="usersTitle"' in seg and 'id="setUsers"' in seg
    assert 'id="addUser"' in seg
    assert re.search(r'<div class="foldsec users-fold"[^>]*>\s*<button[^>]*class="foldhead"[^>]*>'
                     r'.*?</button>\s*<div class="foldbody" hidden>', seg, re.S), "默认折叠"

    # 仓库成员：＋ 是从用户池里挑（不再手写新名字）
    assert 'id="addMember"' in html and "从用户池添加已有用户" in html
    assert "pickMemberFromPool" in src and 'askPick(T("member.pickTitle")' in src
    assert "addMemberInline" not in src, "仓库里不再能凭空新建用户名"

    # 右键菜单：用户 / 成员按 userMenuActs 显示项；提示词只在 AI Agent 时出现
    for act in ("prompt", "rename", "kind", "repos", "unassign", "desc"):
        assert 'data-act="%s"' % act in html, act
    assert 'data-act="repos"' in html and "管理所在仓库" in html
    assert 'id="userReposDlg"' in html and 'id="reposList"' in html and 'id="reposClose"' in html
    assert 'id="reposErr"' in html
    assert 'openChipMenu(ev, "user"' in src and 'openChipMenu(ev, "member"' in src
    assert "userMenuActs(" in src and "userMenuActs(t.userKind" in src
    # 提示词默认勾选按来源定；仓库设置的成员右键传 "repo"，软件设置的传 "user"
    assert "promptGlobalDefault(" in src
    assert 'openMemberPrompt(t.name, t.inRepo ? "repo" : "user")' in src
    assert 'api("/api/member"' in src and 'api("/api/member/remove"' in src
    assert "openUserRepos(t.name)" in src and "repoRemoveBlockReason(" in src
    assert "closeUserRepos" in src and "toggleUserRepo" in src and "refreshUserRepos" in src
    assert "/api/member/rename" not in src, "成员改名去用户池（/api/user/rename）"
    assert 'api("/api/user/rename"' in src and 'api("/api/user/kind"' in src
    assert 'api("/api/user/remove"' in src and 'api("/api/user"' in src
    assert 'api("/api/users")' in src

    # 新增用户对话框：名字 + 类型二选一（原生 radio + accent-color）
    assert 'id="dlgChoice"' in html and 'id="dlgList"' in html
    # 普通用户 / AI Agent 的文案在键表里（#85 三语）；对话框按 userkind.* 取词
    table = json.load(open(I18N_JSON, encoding="utf-8"))
    assert table["zh-CN"]["userkind.user"] == "普通用户" and table["zh-CN"]["userkind.agent"] == "AI Agent"
    assert 'name="dlgChoice"' in src and '"userkind.user"' in src and '"userkind.agent"' in src
    assert "accent-color" in css and ".ukind.agent" in css and ".users-fold" in css

    # 中文输入法：按 Enter 选字不算提交对话框 / 保存用户名
    assert "isComposing" in src and "229" in src

    # 折叠条同步 aria-expanded
    assert 'setAttribute("aria-expanded"' in src


def test_prompt_dialog_still_has_discipline_hint():
    html = open(INDEX_HTML, encoding="utf-8").read()
    m = re.search(r'<div id="promptdlg".*?</div>\s*</div>', html, re.S)
    assert m and "台账规则" in m.group(0) and 'id="promptText"' in m.group(0)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print("✓", fn.__name__)
    if not shutil.which("node"):
        print("（没装 node，JS 实测部分已跳过）")
    print("全部通过：%d 条" % len(fns))
