# -*- coding: utf-8 -*-
"""命令引用含空格值 / 便携 PowerShell 调用运算符 / 旧块升级回归。

三语内置注入命令与成员提示词把含空格的 Bakery Row 原样插进 `-p Bakery Row`，
CLI 报 unrecognized arguments Row；便携版带引号 exe 路径在 PowerShell 里缺 `&` 报 UnexpectedToken。
这里不碰真实数据：只用临时目录与纯渲染 / 同步函数。
直接跑：python tests/test_shell_quoting.py
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                              # noqa: E402
from adapters import ledger_inject, ledger_text                       # noqa: E402
from adapters.cli import build_parser                                 # noqa: E402
from core.locales import LOCALES                                      # noqa: E402

TYPES = [{"name": "BUG", "description": "Defect or unexpected behaviour"}]
TAGS = [{"name": "UI", "description": "User interface"}]


def test_quote_arg_only_quotes_when_needed():
    q = ledger_inject.quote_arg
    assert q("demo") == "demo" and q("unpaala") == "unpaala"
    assert q("雾隐谷") == "雾隐谷" and q("图.png") == "图.png"
    assert q("Bakery Row") == '"Bakery Row"'
    assert q("Agent Owl") == '"Agent Owl"'
    assert q("Big Boss") == '"Big Boss"'
    assert q("a&b") == '"a&b"' and q("a(1)") == '"a(1)"'
    assert q('a"b') == '"a\\"b"'
    assert q("") == '""'


def test_builtin_template_quotes_commands_not_display_text():
    block = ledger_inject.render_block(
        "Bakery Row", "D:/x/db", owner="Big Boss", types=TYPES, tags=TAGS, locale="zh-CN")
    # 展示文本原样：项目 code / 汇报对象 / 路径不加引号
    assert "- 项目 code：`Bakery Row`" in block
    assert "汇报对象 `Big Boss`" in block
    assert "库文件：`D:/x/db`" in block
    # 命令参数位置加引号（含 catalog 查询命令与收尾自检）
    assert 'ls -p "Bakery Row"' in block
    assert 'inbox -p "Bakery Row"' in block
    assert 'comment 12 "…" -p "Bakery Row"' in block
    assert 'comment <编号> "改了什么 / 怎么验证的 / 提交哈希" -p "Bakery Row"' in block
    assert '--owner "Big Boss"' in block
    assert "`BUG`" in block and "`UI`" in block
    none = ledger_inject.render_block("Bakery Row", "D:/x/db", owner="Big Boss")
    assert 'type ls -p "Bakery Row"' in none and 'tag ls -p "Bakery Row"' in none
    assert "-p Bakery Row" not in block and "--owner Big Boss" not in block
    assert "--as 你的名字" in block          # 无空格占位保持原样
    # 三语都守同样的说明
    for loc, (head, owner_word) in {
            "zh-TW": ("## BugTavern 迭代台帳", "回報對象"),
            "en": ("## BugTavern iteration ledger", "report-to user is")}.items():
        b = ledger_inject.render_block(
            "Bakery Row", "D:/x/db", owner="Big Boss", types=TYPES, tags=TAGS, locale=loc)
        assert head in b and f"{owner_word} `Big Boss`" in b
        assert 'ls -p "Bakery Row"' in b and '--owner "Big Boss"' in b
        assert "-p Bakery Row" not in b and "--owner Big Boss" not in b
    # 模板里给的命令按 shell 规则拆词后真的能解析（--as 在子命令前、项目名不被拆成多个参数）
    m = re.search(r'`([^`]*ls -p "Bakery Row"[^`]*)`', block)
    assert m, "注入块里找不到带引号的 ls 命令"
    toks = shlex.split(m.group(1))
    i = toks.index("ls")
    a = build_parser().parse_args(toks[i:])
    assert (a.fn.__name__, a.project) == ("cmd_ls", "Bakery Row")
    a2 = build_parser().parse_args(
        ["--as", "Agent Owl", "comment", "12", "改了什么", "-p", "Bakery Row",
         "--owner", "Big Boss"])
    assert (a2.as_, a2.project, a2.owner, a2.fn.__name__) == (
        "Agent Owl", "Bakery Row", "Big Boss", "cmd_comment")
    # 无空格值的源码模式输出与旧版逐字一致（旧块切语言不会被误判手改）
    for loc in LOCALES:
        new = ledger_inject.render_block(
            "demo", "D:/x/db", owner="unpaala", types=TYPES, tags=TAGS, locale=loc)
        old = ledger_inject.render_legacy_block(
            "demo", "D:/x/db", template=ledger_text.PREVIOUS_DEFAULT_TEMPLATES[loc],
            owner="unpaala", types=TYPES, tags=TAGS, locale=loc)
        assert new == old, loc


def test_source_path_with_spaces_quoted():
    old = (ledger_inject.MAIN, ledger_inject._MAIN_Q, ledger_inject.CMD,
           ledger_inject.CMD_PS, ledger_inject.API_DOC, ledger_inject._LEGACY_CMD)
    try:
        main = "C:/Some Folder/BugTavern/main.py"
        ledger_inject.MAIN = main
        ledger_inject._MAIN_Q = ledger_inject.quote_arg(main)
        ledger_inject.CMD = "python " + ledger_inject._MAIN_Q
        ledger_inject.CMD_PS = ledger_inject.CMD
        ledger_inject.API_DOC = "C:/Some Folder/BugTavern/AGENT_API.md"
        ledger_inject._LEGACY_CMD = "python " + main
        block = ledger_inject.render_block(
            "Bakery Row", "C:/Some Folder/db.sqlite", owner="Big Boss")
        assert '`python "C:/Some Folder/BugTavern/main.py" ls -p "Bakery Row"`' in block
        assert '`python "C:/Some Folder/BugTavern/main.py" --as 你的名字 inbox -p "Bakery Row"`' in block
        assert "python C:/Some Folder/BugTavern/main.py" not in block
        # 源码形态不需要 PowerShell 提示（python 开头的命令三种 shell 通用）
        assert "PowerShell 命令前缀" not in block
    finally:
        (ledger_inject.MAIN, ledger_inject._MAIN_Q, ledger_inject.CMD,
         ledger_inject.CMD_PS, ledger_inject.API_DOC, ledger_inject._LEGACY_CMD) = old


def test_portable_command_and_powershell_call_operator():
    exe = r"C:\Some Folder\BugTavern\BugTavern.exe"
    meipass = r"C:\Some Folder\BugTavern\_internal"
    code = (
        "import sys, json\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "sys.frozen = True\n"
        "sys.executable = sys.argv[2]\n"
        "sys._MEIPASS = sys.argv[3]\n"
        "import adapters.ledger_inject as li\n"
        "block = li.render_block('Bakery Row', r'C:\\Data\\db.sqlite', owner='Big Boss', locale='zh-CN')\n"
        "en = li.render_block('Bakery Row', owner='Big Boss', locale='en')\n"
        "custom = li.render_block('Bakery Row', template='X={cmd_ps}\\npython {main}')\n"
        "print(json.dumps({'cmd': li.CMD, 'cmd_ps': li.CMD_PS, 'main': li.MAIN,"
        " 'block': block, 'en': en, 'custom': custom}, ensure_ascii=False))\n"
    )
    p = subprocess.run([sys.executable, "-c", code, ROOT, exe, meipass],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr
    d = json.loads(p.stdout)
    assert d["cmd"] == '"%s"' % exe
    assert d["cmd_ps"] == '& "%s"' % exe
    assert d["main"] == exe
    b = d["block"]
    # 命令本身保持 cmd / Git Bash 可粘贴（不加 &），并补 PowerShell 前缀提示
    assert '`%s ls -p "Bakery Row"`' % d["cmd"] in b
    assert '`%s --as 你的名字 inbox -p "Bakery Row"`' % d["cmd"] in b
    assert ('PowerShell 命令前缀用 `& "%s"`' % exe) in b
    assert ('cmd / Git Bash 用 `"%s"`' % exe) in b
    assert "& %s ls" % d["cmd"] not in b          # 不在命令前直接加 &（cmd / Git Bash 会坏）
    # 展示文本原样
    assert "- 项目 code：`Bakery Row`" in b and "汇报对象 `Big Boss`" in b
    assert "库文件：`C:\\Data\\db.sqlite`" in b
    # 英文版同样有 shell 提示
    e = d["en"]
    assert "In PowerShell use the command prefix `& \"%s\"`" % exe in e
    assert 'ls -p "Bakery Row"' in e and '--owner "Big Boss"' in e
    # 自定义模板里的 {cmd_ps} 与旧写法 python {main}（便携版转成直接调 exe）
    assert 'X=& "%s"' % exe in d["custom"]
    assert 'python ' not in d["custom"] and '"%s"' % exe in d["custom"]


def test_legacy_current_and_previous_blocks_upgrade_with_spaces():
    db = r"D:\台账 目录\Bakery Row\issues.db"
    with tempfile.TemporaryDirectory() as td:
        for loc in LOCALES:
            for idx, label in ((0, "oldest"), (1, "previous-current")):
                tpl = ledger_text.LEGACY_DEFAULT_TEMPLATES[loc][idx]
                old_block = ledger_inject.render_legacy_block(
                    "Bakery Row", db, template=tpl, owner="Big Boss",
                    types=TYPES, tags=TAGS, locale=loc)
                # 旧版确实是未加引号的原始插值（回归基线）
                assert '-p Bakery Row' in old_block and '--owner Big Boss' in old_block
                fp = os.path.join(td, "%s-%d.md" % (loc, idx))
                prefix = "外部内容 keep-me\r\n\r\n"
                suffix = "\r\n\r\n尾部内容 tail\r\n"
                orig = (prefix + old_block + suffix).encode("utf-8")
                with open(fp, "wb") as f:
                    f.write(orig)
                res = ledger_inject.sync_block_locale(
                    fp, "Bakery Row", db, owner="Big Boss", types=TYPES, tags=TAGS,
                    target_locale="en")
                assert res == {"ok": True, "changed": True, "reason": "ok"}, (loc, label, res)
                now = open(fp, "rb").read()
                assert now.startswith(prefix.encode("utf-8"))
                assert now.endswith(suffix.encode("utf-8"))
                inner = now.decode("utf-8")
                assert "## BugTavern iteration ledger" in inner
                assert 'ls -p "Bakery Row"' in inner and '--owner "Big Boss"' in inner
                assert "-p Bakery Row" not in inner and "--owner Big Boss" not in inner
                # 切回简体也能认出新版块并更新
                res2 = ledger_inject.sync_block_locale(
                    fp, "Bakery Row", db, owner="Big Boss", types=TYPES, tags=TAGS,
                    target_locale="zh-CN")
                assert res2 == {"ok": True, "changed": True, "reason": "ok"}, (loc, label, res2)
                back = open(fp, encoding="utf-8").read()
                assert "## BugTavern 迭代台账" in back and '-p "Bakery Row"' in back

        # 旧块手改过 → 保留原文并报 manual_edit（不误升级）
        tpl = ledger_text.LEGACY_DEFAULT_TEMPLATES["zh-CN"][1]
        old_block = ledger_inject.render_legacy_block(
            "Bakery Row", db, template=tpl, owner="Big Boss",
            types=TYPES, tags=TAGS, locale="zh-CN")
        edited = old_block.replace("硬规矩：事件只追加", "手改过的旧块规则")
        fp = os.path.join(td, "manual.md")
        with open(fp, "wb") as f:
            f.write(edited.encode("utf-8"))
        before = open(fp, "rb").read()
        res = ledger_inject.sync_block_locale(
            fp, "Bakery Row", db, owner="Big Boss", types=TYPES, tags=TAGS,
            target_locale="en")
        assert res == {"ok": False, "changed": False, "reason": "manual_edit"}
        assert open(fp, "rb").read() == before


def test_custom_template_placeholders_preserved_and_quoted_variants_available():
    tpl = "MY {code} / {owner} / {main}\nkeep 手写原文"
    block = ledger_inject.render_block(
        "Bakery Row", template=tpl, owner="Big Boss")
    # 自定义模板老占位符原样插值，不被新规则重写 / 加引号
    assert "MY Bakery Row / Big Boss /" in block and "keep 手写原文" in block
    assert 'MY "Bakery Row"' not in block and 'MY Bakery Row / Big Boss' in block
    # 新占位符可选：自定义模板想自己控制 shell 引用时可用
    b2 = ledger_inject.render_block(
        "Bakery Row", template="C={code_q} O={owner_q} PS={cmd_ps}", owner="Big Boss")
    assert 'C="Bakery Row" O="Big Boss"' in b2
    assert "PS=" in b2 and "{cmd_ps}" not in b2


def test_docs_cover_quoting_and_powershell_pointer():
    api = open(os.path.join(ROOT, "AGENT_API.md"), encoding="utf-8").read()
    assert '--as "Agent Owl"' in api and '--owner "Big Boss"' in api
    guide = open(os.path.join(ROOT, "GUIDE.md"),
                 encoding="utf-8").read()
    for text in (api, guide):
        assert '& "C:\\My Apps\\BugTavern\\BugTavern.exe"' in text
        assert '-p "Bakery Row"' in text and '--as "Agent Owl"' in text
    assert "AGENT_API.md" in guide and "section 1" in guide


def test_portable_docs_match_source():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    from build_portable import copy_public_docs
    with TemporaryDirectory() as dest:
        copy_public_docs(ROOT, dest)
        for name in ("GUIDE.md", "AGENT_API.md", "THIRD_PARTY_NOTICES.md", "LICENSE"):
            doc = Path(dest) / name
            assert doc.read_bytes() == (Path(ROOT) / name).read_bytes()
            for link in re.findall(r"\[[^\]]*\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
                if not link.startswith("#") and "://" not in link:
                    assert (Path(dest) / link.split("#")[0]).is_file(), link


def test_public_docs_english_and_exported():
    root = ROOT
    sys.path.insert(0, os.path.join(root, "tools"))
    import export_public_source as exp
    files = exp.collect_files(root)
    for name in ("GUIDE.md", "THIRD_PARTY_NOTICES.md"):
        assert [p for p in files if os.path.basename(p) == name] == [name]
    assert not any(p.endswith(("GUIDE.txt", "THIRD_PARTY_NOTICES.txt")) for p in files)
    assert "ARCHITECTURE.md" in files
    docs = {}
    for name in files:
        if name.endswith((".md", ".txt")) and name not in ("README.md", "README.SC.md", "README.TC.md"):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                docs[name] = f.read()
    docs["RELEASE_NOTES.md"] = exp.release_notes("0.1.0", __file__, "0" * 64)
    for name, text in docs.items():
        assert not re.search(r"[\u3400-\u9fff\uf900-\ufaff]", name + text), name
        assert "GUIDE.txt" not in text and "THIRD_PARTY_NOTICES.txt" not in text, name
    link_re = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
    for name in ("GUIDE.md", "THIRD_PARTY_NOTICES.md", "AGENT_API.md", "ARCHITECTURE.md",
                 "README.md", "README.SC.md", "README.TC.md"):
        text = open(os.path.join(root, name), encoding="utf-8").read()
        for target in link_re.findall(text):
            if "://" in target or target.startswith("#"):
                continue
            path = target.split("#", 1)[0]
            assert os.path.exists(os.path.join(root, path)), (name, target)


def test_guide_fresh_repository():
    from pathlib import Path
    repo_root = os.path.join(ROOT, "REPOSITORY")
    repo_existed = os.path.exists(repo_root)
    with isolated_env():
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "settings.json").write_text('{"user_name":"Alex"}', encoding="utf8")
            repos = os.path.join(tmp, "repos")
            os.makedirs(repos, exist_ok=True)
            env = dict(os.environ, BT_DATA_DIR=tmp, BT_REPOSITORY_ROOT=repos,
                       PYTHONUTF8="1")
            guide = (Path(ROOT) / "GUIDE.md").read_text(encoding="utf8")
            commands = guide.split("## Try a card from a source checkout")[1].split("```powershell\n")[1].split("```")[0]
            for line in commands.strip().splitlines():
                assert line.startswith(".\\bt.cmd ")
                subprocess.run([sys.executable, os.path.join(ROOT, "main.py"), *shlex.split(line)[1:]],
                               cwd=tmp, env=env, check=True, capture_output=True, timeout=25)
            assert (data / "weekly-report.md").stat().st_size > 0
            if not repo_existed:
                assert not os.path.exists(repo_root), \
                    "默认仓库父目录必须隔离到临时目录，不能在源码根生成 REPOSITORY"


def test_api_examples_and_bundled_license():
    from pathlib import Path
    import hashlib
    from unittest.mock import patch
    doc = (Path(ROOT) / "AGENT_API.md").read_text(encoding="utf8")
    assert "/api/items" not in doc and "agent:owl" not in doc
    example = doc.split("```python\n")[-1].split("```")[0]
    with patch("urllib.request.urlopen") as request:
        request.return_value.__enter__.return_value.read.return_value = b"[]"
        exec(example, {})
        assert request.call_count == 1
        arg = request.call_args.args[0]
        url = getattr(arg, "full_url", arg)      # 例子用 Request 带 X-BT-Actor 身份头
        assert "/api/feed?" in url
    lic = Path(ROOT) / "packaging/portable/licenses_extra/proxy-tools-LICENSE.txt"
    assert hashlib.sha256(lic.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == (
        "a428fb8a2e762af3eb0a6edbbb88e9b42ccfee80fd9b423958bcacf9b9abbfe4")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
