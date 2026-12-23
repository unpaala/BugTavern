# -*- coding: utf-8 -*-
"""台账 #79 / #86 续：「给成员的 Agent 提示词」要写全身份 + 卡片纪律，且随界面语言三语。

memberAgentPrompt 是 adapters/ui/app.js 里的纯函数（没有 DOM / state 依赖）：
从源码里抠出函数体，交给 node 执行（装真三语键表），实测仓库模式 / 全局模式 / 三语结果。
没装 node 时跳过（不拖累纯 Python 环境）。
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
I18N_JS = os.path.join(ROOT, "adapters", "ui", "i18n.js")
I18N_JSON = os.path.join(ROOT, "adapters", "ui", "i18n.json")
CJK = re.compile(r"[一-鿿]")


def _run_prompt(*cases):
    """cases: (name, code, globalUse, userName) 或 (locale, name, code, globalUse, userName)。
    返回 [text, ...]；没装 node 返回 None。"""
    src = open(APP_JS, encoding="utf-8").read()
    m = re.search(r"function memberAgentPrompt\([^)]*\)\s*\{.*?\n\}\n", src, re.S)
    assert m, "app.js 里找不到 memberAgentPrompt 函数"
    node = shutil.which("node")
    if not node:
        return None
    norm = [list(c) if len(c) == 5 else ["zh-CN"] + list(c) for c in cases]
    script = (
        "const I = require(" + json.dumps(I18N_JS) + ");\n"
        + "I.install(JSON.parse(require('fs').readFileSync(" + json.dumps(I18N_JSON) + ", 'utf8')));\n"
        + "const T = I.t;\n"
        + m.group(0)
        + "\nconst cases = " + json.dumps(norm, ensure_ascii=False) + ";\n"
        + "console.log(JSON.stringify(cases.map(c => { I.setLocale(c[0]);"
        + " return memberAgentPrompt(c[1], c[2], c[3], c[4]); })));\n"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True,
                         text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_member_prompt_repo_mode_lists_card_discipline():
    got = _run_prompt(("翠鸟", "demo", False, "unpaala"))
    if got is None:
        return
    (repo,) = got
    # 身份 / 指令文件位置 / 作用范围
    assert "你是 BugTavern 台账里的「翠鸟」。" in repo
    assert "Claude Code 是全局 CLAUDE.md" in repo and "其它 agent 用各自的 profile / SOUL.md / 系统提示文件" in repo
    assert "在仓库「demo」里写卡" in repo and "这个名字只用于仓库「demo」" in repo
    # 署名 --as 在子命令前
    assert "一律带 --as 翠鸟，--as 放在子命令前" in repo
    assert 'bt --as 翠鸟 comment 12 "改了什么" -p demo' in repo
    assert "会被当成用户发言" in repo
    # 接活 / 开工 / 清遗留只处理本人获派未闭卡
    assert "bt --as 翠鸟 inbox -p demo" in repo and "bt ls -p demo" in repo
    assert "in_progress" in repo
    assert "清理名下遗留只处理本人获派未闭卡（bt ls -p demo --owner 翠鸟）" in repo
    assert "按既有优先级顺序" in repo
    # 类型只读 / 标签优先复用且新建带描述 / 优先级顺序
    assert "卡片类型只读" in repo and "只能从仓库已有类型里选" in repo
    assert "不能新建 / 改名 / 删 / 改描述 / 应用模板" in repo
    assert "标签优先复用已有" in repo and "新建卡片时建一个并带一句描述" in repo
    assert "不改已有卡片的标签" in repo
    assert "P0 > P1 > P2 > P3 > 无优先级" in repo
    # 交活：改动 + 验证 + 提交 hash；UI / 显示类附截图或实测
    assert "comment 写清改了什么 + 怎么验证的（实测输出）+ 提交 hash" in repo
    assert "UI / 显示类改动附截图或实测数据" in repo
    # 交回用户：用户名取设置里的 user_name；等验收 in_progress / 遇阻 blocked + 继续下一张
    assert "汇报对象是 unpaala" in repo
    assert "--owner unpaala" in repo
    assert "等验收 / 等确认保持 in_progress" in repo
    assert "缺材料 / 需决定无法继续时，在原卡 comment 写明原因和所需材料或决定" in repo
    assert "转 blocked 并用 --owner unpaala 交回用户" in repo
    assert "不关闭也不停下等待，继续做下一张自己名下可做的卡，直到没有可做的" in repo
    assert "不要留在自己名下等" in repo and "不要自己 close" in repo
    # 避免重复：新规则各只写一次
    assert repo.count("清理名下遗留只处理本人获派未闭卡") == 1
    assert repo.count("不关闭也不停下等待") == 1
    assert repo.count("直到没有可做的") == 1
    # 收尾自检
    assert "收尾自检" in repo and "bt ls -p demo" in repo
    assert "必须已经用 --owner unpaala 指派给用户" in repo
    # 硬规矩
    assert "事件只追加" in repo and "bt reattribute" in repo


def test_member_prompt_global_mode_and_owner_fallback():
    got = _run_prompt(
        ("翠鸟", "demo", True, "unpaala"),
        ("翠鸟", "demo", False, ""),
        ("翠鸟", "", False, "unpaala"),      # 软件设置里取消勾选全局但没选仓库：不能出现「仓库「」」
    )
    if got is None:
        return
    glob, fallback, no_code = got
    # 全局模式：对所有仓库生效，命令里用 <仓库> 占位，不再说只用于仓库 demo
    assert "在所有 BugTavern 仓库里写卡" in glob
    assert "这个名字在所有 BugTavern 仓库通用" in glob
    assert "不必再往各个仓库的 AGENTS.md 里重复写" in glob
    assert "这个名字只用于仓库" not in glob
    assert "bt --as 翠鸟 inbox -p <仓库>" in glob
    assert "--owner unpaala" in glob
    # 全局作用域也带新规则
    assert "清理名下遗留只处理本人获派未闭卡（bt ls -p <仓库> --owner 翠鸟）" in glob
    assert "等验收 / 等确认保持 in_progress" in glob
    assert "转 blocked 并用 --owner unpaala 交回用户" in glob
    assert "不关闭也不停下等待，继续做下一张自己名下可做的卡" in glob
    # 设置里没保存用户名 → 按现有口径用「用户的名字」占位
    assert "汇报对象是 用户的名字" in fallback
    assert "--owner 用户的名字" in fallback
    assert "unpaala" not in fallback
    # 没给仓库代码时用占位文字，不拼出空仓库名
    assert "仓库「」" not in no_code
    assert "bt --as 翠鸟 inbox -p <仓库>" in no_code
    assert "这个名字只用于你指定的那个仓库" in no_code


def test_member_prompt_trilingual():
    """台账 #86 续：英文 / 繁体完整覆盖动态文案、规则与说明；命令标志与状态码保留。"""
    cases = [
        ("en", "Owl", "demo", False, "unpaala"),
        ("en", "Owl", "demo", True, ""),
        ("en", "Owl", "", False, "unpaala"),
        ("zh-TW", "Owl", "demo", False, "unpaala"),
        ("zh-TW", "Owl", "demo", True, ""),
        ("zh-TW", "Owl", "", False, "unpaala"),
    ]
    got = _run_prompt(*cases)
    if got is None:
        return
    en_repo, en_glob, en_none, tw_repo, tw_glob, tw_none = got
    for text in (en_repo, en_glob, en_none):
        assert not CJK.search(text), "英文提示词不能留中文：" + text[:80]
        assert 'You are "Owl" in the BugTavern ledger.' in text
        assert "CLAUDE.md" in text and "SOUL.md" in text
        # 命令标志 / 状态码 / 优先级顺序保留
        assert "--as Owl" in text and "comment 12" in text
        assert "bt --as Owl inbox -p " in text and "bt ls -p " in text
        assert "in_progress" in text and "blocked" in text and "close" in text
        assert "--owner " in text and "bt reattribute" in text
        assert "P0 > P1 > P2 > P3 > no priority" in text
        # 规则与说明都在
        assert "Card types are read-only" in text
        assert "reuse existing tags first" in text
        assert "Hard rules" in text
        assert "ask me once" in text
        # 新规则（两种作用域都要有，且不重复）
        assert "clearing your own backlog covers only open cards assigned to you" in text
        assert "existing priority order" in text
        assert "awaiting acceptance / confirmation stays in_progress" in text
        assert "missing materials / needing a decision and unable to continue" in text
        assert "comment on the original card with the reason and the materials or decision needed" in text
        assert "move it to blocked and hand it back with --owner " in text
        assert "do not close it and do not stop to wait" in text
        assert "until none are left" in text
        assert text.count("do not close it and do not stop to wait") == 1
        assert text.count("clearing your own backlog covers only open cards assigned to you") == 1
    assert "repository “demo”" in en_repo and "all BugTavern repositories" in en_glob
    assert "This name is only for repository “demo”" in en_repo
    assert "This name is only for repository" not in en_glob
    assert "The repository you specify" not in en_none   # 英文句首大写不出现；下面查小写动态文案
    assert "the repository you specify" in en_none and "repository “”" not in en_none
    assert "-p <repo>" in en_glob and "-p <repo>" in en_none and "-p demo" in en_repo
    assert "--owner unpaala" in en_repo
    # owner 为空 → 用本地化占位
    assert "--owner the user's name" in en_glob
    # 繁体：关键规则 / 动态文案 / 命令标志都在，且不是简体原文
    for text in (tw_repo, tw_glob, tw_none):
        assert "你是 BugTavern 台帳裡的「Owl」" in text
        assert "--as Owl" in text and "comment 12" in text
        assert "in_progress" in text and "blocked" in text and "close" in text
        assert "--owner " in text and "bt reattribute" in text
        assert "P0 > P1 > P2 > P3 > 無優先級" in text
        assert "卡片類型唯讀" in text and "標籤優先沿用已有" in text
        assert "硬規矩" in text and "先問我一次" in text
        assert "身份与署名" not in text
        # 新规则（两种作用域都要有，且不重复）
        assert "清理名下遺留只處理本人獲派未關閉卡片" in text
        assert "按既有優先級順序" in text
        assert "等驗收 / 等確認保持 in_progress" in text
        assert "缺資料 / 需決定無法繼續時，在原卡 comment 寫明原因和所需資料或決定" in text
        assert "轉 blocked 並用 --owner " in text and "交回使用者" in text
        assert "不關閉也不停下來等待，繼續做下一張自己名下可做的卡" in text
        assert "直到沒有可做的" in text
        assert text.count("不關閉也不停下來等待") == 1
        assert text.count("清理名下遺留只處理本人獲派未關閉卡片") == 1
    assert "倉庫「demo」" in tw_repo and "所有 BugTavern 倉庫" in tw_glob
    assert "你指定的那個倉庫" in tw_none and "倉庫「」" not in tw_none
    assert "-p <倉庫>" in tw_glob and "-p <倉庫>" in tw_none
    assert "--owner 使用者的名字" in tw_glob


def test_member_prompt_quotes_values_with_spaces():
    """2026-12-23 复核：项目名 / 助手名 / 汇报对象含空格时命令参数加双引号，展示文本保持原样。"""
    got = _run_prompt(
        ("zh-CN", "Agent Owl", "Bakery Row", False, "Big Boss"),
        ("zh-TW", "Agent Owl", "Bakery Row", False, "Big Boss"),
        ("en", "Agent Owl", "Bakery Row", False, "Big Boss"),
        ("zh-CN", "Agent Owl", "Bakery Row", True, "Big Boss"),
        ("en", "Agent Owl", "Bakery Row", True, "Big Boss"),
    )
    if got is None:
        return
    zh, tw, en, zh_glob, en_glob = got
    for text in (zh, tw, en):
        # 命令参数位置全部加引号
        assert '--as "Agent Owl"' in text and "-p \"Bakery Row\"" in text
        assert '--owner "Big Boss"' in text and '--owner "Agent Owl"' in text
        assert "-p Bakery Row" not in text and "--as Agent Owl" not in text
        assert "--owner Big Boss" not in text and "--owner Agent Owl" not in text
        # 展示文本保持原样（不把名字 / 项目 / 汇报对象包进引号）
        if text is en:
            assert 'You are "Agent Owl"' in text and "repository “Bakery Row”" in text
        else:
            assert "「Agent Owl」" in text and "「Bakery Row」" in text
        assert "Big Boss" in text and '"Big Boss"' not in text.replace('--owner "Big Boss"', "")
        assert "Bakery Row" in text and '"Bakery Row"' not in text.replace('-p "Bakery Row"', "")
    assert "仓库「Bakery Row」" in zh and "倉庫「Bakery Row」" in tw
    assert 'repository “Bakery Row”' in en
    assert "汇报对象是 Big Boss" in zh and "回報對象是 Big Boss" in tw
    assert "Report to Big Boss" in en
    # 全局身份：仓库是占位符，不加引号；名字 / 汇报对象仍按需加引号
    for text in (zh_glob, en_glob):
        assert '--as "Agent Owl"' in text and '--owner "Big Boss"' in text
        assert '--owner "Agent Owl"' in text
        assert '-p "Bakery Row"' not in text
    assert "bt ls -p <仓库>" in zh_glob and "bt ls -p <repo>" in en_glob
    assert "-p <仓库>" in zh_glob and "-p <repo>" in en_glob
    # 普通无空格值保持原样（不引入多余引号）
    plain = _run_prompt(("zh-CN", "翠鸟", "demo", False, "unpaala"))
    if plain is not None:
        assert "--as 翠鸟" in plain[0] and "-p demo" in plain[0] and "--owner unpaala" in plain[0]
        assert '"翠鸟"' not in plain[0] and '"demo"' not in plain[0]


def test_prompt_dialog_hint_mentions_card_discipline():
    html = open(INDEX_HTML, encoding="utf-8").read()
    m = re.search(r'<div id="promptdlg".*?</div>\s*</div>', html, re.S)
    assert m, "index.html 里找不到 #promptdlg"
    dlg = m.group(0)
    assert "台账规则" in dlg and "全局指令文件" in dlg
    assert "接活开工" in dlg and "交回用户" in dlg
    assert 'id="promptGlobal"' in dlg and 'id="promptText"' in dlg


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    if not shutil.which("node"):
        print("（没装 node，实测部分已跳过）")
    print("全部通过：5 条")
