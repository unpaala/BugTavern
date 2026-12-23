# -*- coding: utf-8 -*-
"""#15：AGENTS.md 自动注入 / 移除 + 项目链接。用临时目录，不碰真仓库。"""
from __future__ import annotations

import gc
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from adapters import ledger_inject                                    # noqa: E402
from adapters.multi_store import MultiStore                           # noqa: E402
from adapters.workspaces import Workspaces                            # noqa: E402
from core.projects.model import Project                               # noqa: E402


def test_inject_is_idempotent_and_remove_preserves_content():
    with tempfile.TemporaryDirectory() as td:
        fp = os.path.join(td, "AGENTS.md")
        original = "# 项目说明\n\n原有内容，不许动。\n"
        with open(fp, "w", encoding="utf-8") as f:
            f.write(original)

        ledger_inject.inject(fp, "demo", "D:/x/issues.db")
        text = open(fp, encoding="utf-8").read()
        assert text.startswith("# 项目说明") and "原有内容" in text
        assert text.count(ledger_inject.BEGIN) == 1
        assert "`demo`" in text and "D:/x/issues.db" in text

        # 再注入一次（换 code）→ 原位替换，不叠第二块
        ledger_inject.inject(fp, "demo2", "")
        text2 = open(fp, encoding="utf-8").read()
        assert text2.count(ledger_inject.BEGIN) == 1
        assert "`demo2`" in text2 and "`demo`" not in text2

        assert ledger_inject.remove(fp) is True
        text3 = open(fp, encoding="utf-8").read()
        assert ledger_inject.BEGIN not in text3 and ledger_inject.END not in text3
        assert "原有内容，不许动" in text3
        assert ledger_inject.remove(fp) is False          # 没有块了


def test_inject_directory_and_file_validation():
    with tempfile.TemporaryDirectory() as td:
        fp = ledger_inject.inject(td, "demo")             # 传目录 → 目录/AGENTS.md
        assert fp == os.path.join(td, "AGENTS.md") and os.path.isfile(fp)
        try:
            ledger_inject.inject(os.path.join(td, "x.txt"), "demo")
        except ValueError:
            pass
        else:
            raise AssertionError("非 .md 路径应拒绝")


def test_link_unlink_and_remove_project_removes_injection():
    with tempfile.TemporaryDirectory() as td:
        repo = os.path.join(td, "repo")
        os.makedirs(repo)
        fp = os.path.join(repo, "AGENTS.md")
        with open(fp, "w", encoding="utf-8") as f:
            f.write("# Repo\n\nkeep me\n")

        ws = Workspaces(os.path.join(td, "workspaces.json"))
        ms = MultiStore(ws)
        db = ms.add_project(Project(code="demo", name="demo"),
                            db_path=os.path.join(td, "projects", "demo"))
        res = ms.link_agents("demo", repo=repo)
        assert res["agents_md"] == fp and res["injected"] is True
        assert ledger_inject.has_block(fp)
        assert ms.ws_row("demo")["agents_md"] == fp
        assert os.path.isfile(db)

        ms.unlink_agents("demo")
        assert not ledger_inject.has_block(fp)
        assert "keep me" in open(fp, encoding="utf-8").read()

        # 再链接后移除项目 → 注入块也删掉，库文件不动
        ms.link_agents("demo", agents_md=fp)
        assert ledger_inject.has_block(fp)
        ms.remove_project("demo")
        assert not ledger_inject.has_block(fp)
        assert os.path.isfile(db), "移除项目只摘清单，库文件必须还在"
        assert ms.ws_row("demo") is None

        ms._cache.clear()
        gc.collect()


def test_reinject_over_existing_block_with_windows_paths():
    """#18：块里有 D:\Demo 反斜杠路径时再次注入，不能被 re.sub 当成正则转义。"""
    with tempfile.TemporaryDirectory() as td:
        fp = os.path.join(td, "AGENTS.md")
        with open(fp, "w", encoding="utf-8") as f:
            f.write("# Repo\n")
        db = r"D:\Demo\demo\issues.db"
        ledger_inject.inject(fp, "demo", db)
        ledger_inject.inject(fp, "demo", db)          # 第二次走替换分支
        text = open(fp, encoding="utf-8").read()
        assert text.count(ledger_inject.BEGIN) == 1
        assert db in text and "# Repo" in text


def test_template_tokens_and_settings_roundtrip():
    """#20：模板占位符替换；main/api 从 BT 安装位置推导，不是写死的 D:\\Demo。"""
    from adapters.user_settings import UserSettings
    with tempfile.TemporaryDirectory() as td:
        block = ledger_inject.render_block(
            "demo", "D:/x/db", template="Code={code} Db={db} Main={main} Api={api} Owner={owner}",
            owner="unpaala")
        assert "Code=demo" in block and "Db=`D:/x/db`" in block
        assert "Owner=unpaala" in block
        assert "{code}" not in block and "{main}" not in block and "{owner}" not in block
        # main/api 从 BT 安装位置推导（ROOT），不是写死的字符串
        assert ledger_inject.MAIN in block and ledger_inject.API_DOC in block
        assert ledger_inject.MAIN.startswith(ledger_inject.ROOT.replace("\\", "/"))

        # 模板存取：设置里保存的模板由调用方带进 render_block（空 = 内置默认）
        st = UserSettings(os.path.join(td, "settings.json"))
        st.save(ledger_template="自定义 {code} @ {main}")
        saved = st.load()["ledger_template"]
        assert "自定义" in saved
        block2 = ledger_inject.render_block("demo2", "", template=saved)
        assert "自定义 demo2 @" in block2 and "Code=" not in block2
        st.save(last_attach_dir="D:/pics")               # #45：附件目录记忆
        assert st.load()["last_attach_dir"] == "D:/pics"
        st.save(user_name="tester")
        assert st.load()["last_attach_dir"] == "D:/pics", "保存用户名不能丢掉上次目录"
        st.save(ledger_template="")
        block3 = ledger_inject.render_block("demo3", "")
        assert "## BugTavern 迭代台账" in block3                # 空 = 内置默认

        # #36 二轮：默认模板要有「署名」规则（--as 你的名字，且 --as 在子命令前）
        assert "署名" in block3 and "--as 你的名字" in block3
        assert "--as 名字 comment" in block3
        # 2026-12-07：模板里不写台账编号 / 轮次这类和 agent 无关的话
        assert "台账 #" not in block3 and "二轮" not in block3
        # 2026-12-08 #40：不只卡住才指派；汇报对象 = 设置里的用户名
        assert "需要用户看 / 确认 / 拍板就指派给用户" in block3
        assert "收尾自检" in block3 and "留在自己名下 = 没交付" in block3
        # 台账 #83：汇报对象不再单独一条，并在「指派给用户」里
        assert "汇报对象 `用户的名字`" in block3          # owner 传空时的占位
        assert "--owner 用户的名字" in block3
        block4 = ledger_inject.render_block("demo4", "", owner="unpaala")
        assert "汇报对象 `unpaala`" in block4 and "--owner unpaala" in block4


def test_default_template_states_each_rule_once():
    """台账 #83：默认模板去重 —— 每条规则只讲一次，但规则内容一条不少。"""
    from adapters.cli import build_parser
    from core.projects.catalog import PRIORITY_ORDER_TEXT
    types = [{"name": "BUG", "description": "缺陷、故障或不符合预期的事件"},
             {"name": "ADD", "description": ""}]
    tags = [{"name": "UI", "description": "界面 / 前端显示与交互"}]
    block = ledger_inject.render_block("demo", "D:/x/db", owner="unpaala", types=types, tags=tags)

    # 规则清单：一条都不能少（用户 2026-12-20 定的去重范围是「重复的话」，不是规则）
    rules = {
        "接活先看未闭卡片": "`python %s ls -p demo`" % ledger_inject.MAIN,
        "接活先跑 inbox（带 --as）": "`python %s --as 你的名字 inbox -p demo`" % ledger_inject.MAIN,
        "清遗留只处理本人获派未闭卡": "清理名下遗留只处理本人获派未闭卡（`python %s ls -p demo --owner 你的名字`），按既有优先级顺序" % ledger_inject.MAIN,
        "署名 --as 你的名字": "--as 你的名字",
        "--as 在子命令前（例）": "--as 名字 comment",
        "不带 --as = 记成用户发言": "缺省记成 `user`",
        "动手置 in_progress": "动手时置 `in_progress`",
        "交活写改动 / 验证 / 提交哈希": 'comment <编号> "改了什么 / 怎么验证的 / 提交哈希" -p demo',
        "交活附证据": "必须附截图或实测数据（`--image 图.png`）",
        "不自己 close": "**不要自己 close**：只有完全解决且不需要用户验证才 close",
        "需要用户看 / 确认 / 拍板就指派": "**需要用户看 / 确认 / 拍板就指派给用户**",
        "汇报对象 = {owner}": "汇报对象 `unpaala`",
        "等验收等确认保持 in_progress 交用户": "等验收 / 等确认：comment 后用 `--owner unpaala` 交回用户并保持 `in_progress`",
        "缺材料需决定在原卡写明原因和所需": "缺材料 / 需决定无法继续：在原卡 comment 写明原因和所需材料或决定",
        "blocked + --owner 交回指定用户": "转 `blocked` 并用 `--owner unpaala` 交回用户",
        "不关闭不停下等待继续下一张直至无可做": "不关闭也不停下等待，继续做下一张自己名下可做的卡，直到没有可做的",
        "不留在自己名下 / 不硬做后 close": "不要留在自己名下等，也不要硬做后 close",
        "收尾 ls 自检": "**收尾自检**：提交后跑一次 `ls -p demo`",
        "留在自己名下 = 没交付": "留在自己名下 = 没交付",
        "类型只读、只能用户维护": "**卡片类型**（只读，只能由用户维护；",
        "建卡从已有类型里选": "建卡必须从已有类型里选",
        "标签优先复用": "优先复用已有",
        "新标签只在建卡时建、带描述": "确实没有才在**新建卡片**时建一个并带一句描述",
        "不改已有卡片的标签": "不改已有卡片的标签",
        "优先级顺序": PRIORITY_ORDER_TEXT,
        "选卡 / 完成按优先级": "选卡 / 完成卡片按此顺序",
        "已结束的沉底不算": "已结束的沉底不算",
        "硬规矩：事件只追加": "事件只追加",
        "硬规矩：reattribute": "`bt reattribute`",
        "硬规矩：不擅删数据": "不擅删数据",
        "接口文档位置": ledger_inject.API_DOC,
    }
    for name, needle in rules.items():
        assert needle in block, "%s：默认模板里找不到 %r" % (name, needle)

    # 去重：优先级顺序原来讲了 3 遍，类型 / 标签规则原来在正文又复述一遍 —— 现在各只一处
    assert block.count("P0") == 1 and block.count("P3") == 1 and block.count("无优先级") == 1
    assert block.count(PRIORITY_ORDER_TEXT) == 1            # 顺序口径取 core 的同一份
    assert block.count("只能由用户维护") == 1 and block.count("优先复用已有") == 1
    assert block.count("--owner unpaala") == 3              # 等验收 / 卡住交回 / 收尾自检各 1 处
    assert block.count("清理名下遗留只处理本人获派未闭卡") == 1
    assert block.count("不关闭也不停下等待") == 1 and block.count("直到没有可做的") == 1
    assert "先 P0" not in block and "建卡前先看下面的" not in block and "汇报对象是" not in block

    # inbox 靠署名判断「不是自己写的」：不带 --as 会按 user 算，列出的是等用户回的卡。
    # 模板里给的写法要真能解析（--as 在子命令前）
    a = build_parser().parse_args(["--as", "owl", "inbox", "-p", "demo"])
    assert (a.as_, a.project, a.fn.__name__) == ("owl", "demo", "cmd_inbox")
    # 「清遗留只处理本人获派未闭卡」的命令写法（ls --owner）也要真能解析
    ls = build_parser().parse_args(["ls", "-p", "demo", "--owner", "owl"])
    assert (ls.project, ls.owner, ls.fn.__name__) == ("demo", "owl", "cmd_ls")

    # {types} {tags} {priorities} 可单独用；模板里写了清单占位符，块尾就不再自动附一份
    sep = ledger_inject.render_block("demo", template="T={types}\nG={tags}\nP={priorities}",
                                     owner="unpaala", types=types, tags=tags)
    assert "T=- **卡片类型**" in sep and "G=- **标签**" in sep and "P=- **优先级顺序**" in sep
    assert sep.count("优先级顺序") == 1 and sep.count("**卡片类型**") == 1

    # 没传清单 → 标题里留着规则 + 查询命令；空清单 → 规则同样在标题里
    none = ledger_inject.render_block("demo")
    assert "`python %s type ls -p demo`" % ledger_inject.MAIN in none
    assert "`python %s tag ls -p demo`" % ledger_inject.MAIN in none
    empty = ledger_inject.render_block("demo", types=[], tags=[])
    assert "（还没有卡片类型）" in empty and "（还没有标签）" in empty
    for b in (none, empty):
        assert "只能由用户维护" in b and "优先复用已有" in b and "不改已有卡片的标签" in b
        assert b.count(PRIORITY_ORDER_TEXT) == 1


if __name__ == "__main__":
    test_inject_is_idempotent_and_remove_preserves_content()
    print("✓ test_inject_is_idempotent_and_remove_preserves_content")
    test_inject_directory_and_file_validation()
    print("✓ test_inject_directory_and_file_validation")
    test_link_unlink_and_remove_project_removes_injection()
    print("✓ test_link_unlink_and_remove_project_removes_injection")
    test_reinject_over_existing_block_with_windows_paths()
    print("✓ test_reinject_over_existing_block_with_windows_paths")
    test_template_tokens_and_settings_roundtrip()
    print("✓ test_template_tokens_and_settings_roundtrip")
    test_default_template_states_each_rule_once()
    print("✓ test_default_template_states_each_rule_once")
