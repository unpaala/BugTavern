# -*- coding: utf-8 -*-
"""台账 #86 续：AGENTS.md 三语注入 + 切语言同步（只改可确认的自动生成内容）。

全用临时目录里的合成仓库；不访问真实用户项目。
直接跑：python tests/test_ledger_i18n_sync.py
"""
from __future__ import annotations

import codecs
import gc
import io
import json
import os
import stat
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from adapters import ledger_inject, ledger_text                       # noqa: E402
from adapters.multi_store import MultiStore                           # noqa: E402
from adapters.user_settings import UserSettings                       # noqa: E402
from adapters.web_api import Api                                      # noqa: E402
from adapters.workspaces import Workspaces                            # noqa: E402
from core.locales import LOCALES                                      # noqa: E402
from core.projects.model import Project                               # noqa: E402

REQUIRED_PLACEHOLDERS = ("{code}", "{db}", "{cmd}", "{api}", "{owner}", "{catalog}")


def _j(b):
    return json.loads(b.decode("utf-8"))


def _close(ms):
    ms._cache.clear()
    gc.collect()


def _store(td):
    us = UserSettings(os.path.join(td, "settings.json"))
    us.save(user_name="unpaala")
    ms = MultiStore(Workspaces(os.path.join(td, "workspaces.json")), settings=us)
    return ms, us


def _add(ms, td, code):
    db = os.path.join(td, "projects", code, "issues.db")
    ms.add_project(Project(code=code, name=code), db_path=db)
    return db


def _api(ms):
    api = Api(ms)
    api.settings = ms.settings
    return api


def _save_locale(api, locale):
    st, body = api.post("/api/settings", {"locale": locale})
    assert st == 200, (st, body)
    return _j(body)


def _read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def _write_bytes(path, data):
    with open(path, "wb") as f:
        f.write(data)


# ---------- 1. 三语内置模板 / 清单 / 预览 / 自定义模板原样 ----------
def test_default_template_trilingual_and_tokens_preserved():
    types = [{"name": "BUG", "description": "Defect or unexpected behaviour"}]
    tags = [{"name": "UI", "description": "User interface"}]
    new_rules = {
        "zh-CN": [
            "清理名下遗留只处理本人获派未闭卡",
            "按既有优先级顺序",
            "等验收 / 等确认",
            "缺材料 / 需决定无法继续",
            "转 `blocked` 并用 `--owner unpaala`",
            "不关闭也不停下等待",
            "直到没有可做的",
        ],
        "zh-TW": [
            "清理名下遺留只處理本人獲派未關閉卡片",
            "按既有優先級順序",
            "等驗收 / 等確認",
            "缺資料 / 需決定無法繼續",
            "轉 `blocked` 並用 `--owner unpaala`",
            "不關閉也不停下來等待",
            "直到沒有可做的",
        ],
        "en": [
            "Clearing your own backlog covers only open cards assigned to you",
            "in the existing priority order",
            "Awaiting acceptance / confirmation",
            "missing materials / needing a decision and unable to continue",
            "move it to `blocked` and hand it back with `--owner unpaala`",
            "do not close it and do not stop to wait",
            "until none are left",
        ],
    }
    for loc in LOCALES:
        tpl = ledger_inject.default_template(loc)
        for ph in REQUIRED_PLACEHOLDERS:
            assert ph in tpl, (loc, ph)
        block = ledger_inject.render_block(
            "demo", "D:/x/db.sqlite", owner="unpaala", types=types, tags=tags, locale=loc)
        for token in ("`demo`", "D:/x/db.sqlite", "unpaala", "--as", "--owner", "in_progress",
                      "blocked", "close", "`user`", "bt reattribute", "--image",
                      "ls -p demo", "inbox", "P0 > P1 > P2 > P3", "`BUG`",
                      "Defect or unexpected behaviour", "`UI`", "User interface"):
            assert token in block, (loc, token)
        # 遇阻交回、继续下一张：三语默认模板都要有，且每条只写一次
        for phrase in new_rules[loc]:
            assert phrase in block, (loc, phrase)
            assert block.count(phrase) == 1, (loc, phrase, block.count(phrase))
        assert "{code}" not in block and "{owner}" not in block and "{catalog}" not in block
        assert ledger_inject.BEGIN in block and ledger_inject.END in block
    en = ledger_inject.render_block("demo", "", owner="unpaala", types=types, tags=tags, locale="en")
    assert "## BugTavern iteration ledger" in en
    assert "no priority (unset)" in en
    assert "Card types" in en and "Tags" in en and "Priority order" in en
    assert not any("\u4e00" <= ch <= "\u9fff" for ch in en), "英文内置块不能夹带中文"
    tw = ledger_inject.render_block("demo", "", owner="unpaala", types=types, tags=tags, locale="zh-TW")
    assert "## BugTavern 迭代台帳" in tw and "無優先級" in tw
    assert "卡片類型" in tw and "標籤" in tw and "優先級順序" in tw
    assert "用户" not in tw and "项目" not in tw and "标签" not in tw  # 繁体不混简体
    # owner / db 空占位也按语言
    for loc, owner_word, db_word in (
            ("zh-CN", "用户的名字", "见项目设置"),
            ("zh-TW", "使用者的名字", "見專案設定"),
            ("en", "the user's name", "see project settings")):
        b = ledger_inject.render_block("demo", "", owner="", locale=loc)
        assert owner_word in b and db_word in b, (loc, owner_word, db_word)
    # 未知语言回落简体
    assert ledger_inject.default_template("fr-FR") == ledger_text.DEFAULT_TEMPLATES["zh-CN"]


def test_custom_template_original_preserved_and_not_reset():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store(td)
        _add(ms, td, "demo")
        api = _api(ms)
        custom = "MY CUSTOM TEMPLATE {code} / {owner} / {main}\nkeep 手写原文"
        st, body = api.post("/api/settings", {"user_name": "unpaala", "ledger_template": custom})
        assert st == 200 and _j(body)["ledger_template"] == custom and _j(body)["user_name"] == "unpaala"
        repo = os.path.join(td, "repo")
        os.makedirs(repo)
        fp = os.path.join(repo, "AGENTS.md")
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Repo\n")
        st, body = api.post("/api/project/link_agents", {
            "code": "demo", "repo": repo, "agents_md": fp})
        assert st == 200, body
        text = io.open(fp, encoding="utf-8").read()
        assert "MY CUSTOM TEMPLATE demo / unpaala" in text and "keep 手写原文" in text
        before = _read_bytes(fp)
        # 切语言：自定义模板不重置、文件不改写、sync 明确 skipped_custom
        res = _save_locale(api, "en")
        assert res["locale"] == "en"
        assert res["locale_sync"]["skipped_custom"] is True
        assert us.load()["ledger_template"] == custom
        assert _read_bytes(fp) == before
        # 预览（API）也保持自定义模板原文 + 英文清单
        st, body = api.handle("/api/settings")
        s = _j(body)
        assert s["ledger_template"] == custom and "iteration ledger" in s["ledger_default"]
        st, body = api.handle("/api/projects")
        proj = [p for p in _j(body) if p["code"] == "demo"][0]
        assert "MY CUSTOM TEMPLATE demo / unpaala" in proj["agents_text"]
        assert "Card types" in proj["agents_text"]
        _close(ms)


def test_preview_follows_locale_and_custom_defaults_do_not_reset():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store(td)
        _add(ms, td, "demo")
        ms.add_type("demo", "BUG2", "Second type")
        ms.add_tag("demo", "UI2", "User interface")
        repo = os.path.join(td, "repo")
        os.makedirs(repo)
        fp = os.path.join(repo, "AGENTS.md")
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Repo\n")
        api = _api(ms)
        st, body = api.post("/api/project/link_agents", {"code": "demo", "repo": repo, "agents_md": fp})
        assert st == 200, body
        for loc, needle in (("en", "iteration ledger"), ("zh-TW", "迭代台帳"), ("zh-CN", "迭代台账")):
            res = _save_locale(api, loc)
            assert res["locale"] == loc and res["locale_sync"]["failed"] == []
            st, body = api.handle("/api/projects")
            proj = [p for p in _j(body) if p["code"] == "demo"][0]
            assert needle in proj["agents_text"], (loc, proj["agents_text"][:80])
            assert "BUG2" in proj["agents_text"] and "Second type" in proj["agents_text"]
            st, body = api.handle("/api/settings")
            assert needle in _j(body)["ledger_default"]
        _close(ms)


def test_link_agents_in_english_writes_english():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store(td)
        us.save(locale="en")
        _add(ms, td, "demo")
        repo = os.path.join(td, "repo")
        os.makedirs(repo)
        fp = os.path.join(repo, "AGENTS.md")
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Repo\n")
        ms.link_agents("demo", repo=repo, owner="unpaala", locale="en")
        txt = io.open(fp, encoding="utf-8").read()
        assert "## BugTavern iteration ledger (auto-generated)" in txt
        assert "iteration 台账" not in txt and "台账（自动注入）" not in txt
        _close(ms)


# ---------- 2. 切语言同步：字节 / 换行 / 编码保留 ----------
def test_switch_updates_default_block_preserving_bytes_eol_bom():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store(td)
        _add(ms, td, "demo")
        api = _api(ms)
        repo = os.path.join(td, "repo")
        os.makedirs(repo)
        fp = os.path.join(repo, "AGENTS.md")
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Repo\n")
        ms.link_agents("demo", repo=repo, owner="unpaala", locale="zh-CN")
        # 造一个 UTF-8 BOM + CRLF 的手写文件（块本身也是 CRLF），块外内容保持不变
        block = ledger_inject.render_block(
            "demo", ms.ws_row("demo")["db"], owner="unpaala",
            types=ms.list_types("demo"), tags=ms.list_tags("demo"), locale="zh-CN")
        prefix = "# 项目说明 保留\r\n\r\n外部内容 keep-me\r\n\r\n"
        suffix = "\r\n\r\n尾部内容 tail\r\n"
        orig = codecs.BOM_UTF8 + (prefix + block + suffix).replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")
        _write_bytes(fp, orig)
        res = _save_locale(api, "en")
        assert res["locale_sync"]["failed"] == [] and "demo" in res["locale_sync"]["updated"]
        now = _read_bytes(fp)
        begin_b = ledger_inject.BEGIN.encode("utf-8")
        end_b = ledger_inject.END.encode("utf-8")
        orig_bi, orig_ei = orig.find(begin_b), orig.find(end_b)
        now_bi, now_ei = now.find(begin_b), now.find(end_b)
        assert now.startswith(codecs.BOM_UTF8)
        # 标记本身和块外每个字节都不变
        assert now[:now_bi + len(begin_b)] == orig[:orig_bi + len(begin_b)]
        assert now[now_ei:] == orig[orig_ei:]
        inner = now[now_bi + len(begin_b):now_ei].decode("utf-8")
        assert "## BugTavern iteration ledger" in inner and "## BugTavern 迭代台账" not in inner
        assert "\r\n" in inner and "\n" not in inner.replace("\r\n", "")
        # 切到繁体、再切回简体 → 字节回到原样
        _save_locale(api, "zh-TW")
        tw = _read_bytes(fp).decode("utf-8")
        assert "迭代台帳" in tw and "迭代台账" not in tw and "iteration ledger" not in tw
        _save_locale(api, "zh-CN")
        assert _read_bytes(fp) == orig, "切回简体应与原文件逐字节一致（含 BOM / CRLF / 块外字节）"
        _close(ms)


def test_switch_updates_utf16_block_preserving_prefix_suffix():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store(td)
        _add(ms, td, "wide")
        api = _api(ms)
        repo = os.path.join(td, "repo")
        os.makedirs(repo)
        fp = os.path.join(repo, "AGENTS.md")
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Repo\n")
        ms.link_agents("wide", repo=repo, owner="unpaala", locale="zh-CN")
        block = ledger_inject.render_block(
            "wide", ms.ws_row("wide")["db"], owner="unpaala",
            types=ms.list_types("wide"), tags=ms.list_tags("wide"), locale="zh-CN")
        prefix = "# 宽字符文件\r\n外部内容\r\n\r\n"
        suffix = "\r\n结尾\r\n"
        text = prefix + block.replace("\n", "\r\n") + suffix
        orig = codecs.BOM_UTF16_LE + text.encode("utf-16-le")
        _write_bytes(fp, orig)
        res = _save_locale(api, "en")
        assert res["locale_sync"]["failed"] == [] and "wide" in res["locale_sync"]["updated"]
        now = _read_bytes(fp)
        assert now.startswith(codecs.BOM_UTF16_LE)
        # 粗校验：BOM 保留、utf-16-le 可解、英文块写入、块外文字仍在
        decoded = now[2:].decode("utf-16-le")
        assert "iteration ledger" in decoded
        assert "# 宽字符文件" in decoded and "外部内容" in decoded and "结尾" in decoded
        # 标记前后字节与原文一致（按字符比较块外）
        assert decoded.startswith(prefix + ledger_inject.BEGIN)
        assert decoded.endswith(ledger_inject.END + "\r\n" + suffix)
        _close(ms)


# ---------- 3. 手改 / 异常 / 冲突 / 只读 → 保留原文 + 原因 + 逐项重试 ----------
def test_manual_edit_keeps_original_and_retry_succeeds():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store(td)
        _add(ms, td, "manual")
        api = _api(ms)
        repo = os.path.join(td, "repo")
        os.makedirs(repo)
        fp = os.path.join(repo, "AGENTS.md")
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Repo\n")
        ms.link_agents("manual", repo=repo, owner="unpaala", locale="zh-CN")
        auto = _read_bytes(fp)
        # 手改块内内容（保留标记）：把一行规则换掉
        edited = auto.replace("硬规矩：事件只追加".encode("utf-8"), "手改过的一行".encode("utf-8"))
        assert edited != auto
        _write_bytes(fp, edited)
        res = _save_locale(api, "en")
        assert res["locale"] == "en"
        failed = res["locale_sync"]["failed"]
        assert len(failed) == 1 and failed[0]["code"] == "manual" and failed[0]["reason"] == "manual_edit"
        assert _read_bytes(fp) == edited, "手改块必须原样保留"
        # 逐项重试仍失败（手改还在）
        st, body = api.post("/api/agents/sync_locale", {"code": "manual"})
        assert st == 200 and _j(body)["failed"][0]["reason"] == "manual_edit"
        # 还原自动生成内容 → 重试成功并变英文
        _write_bytes(fp, auto)
        st, body = api.post("/api/agents/sync_locale", {"code": "manual"})
        out = _j(body)
        assert st == 200 and out["failed"] == [] and "manual" in out["updated"]
        assert "iteration ledger" in io.open(fp, encoding="utf-8").read()
        _close(ms)


def test_malformed_conflict_readonly_encoding_preserve_and_report():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store(td)
        _add(ms, td, "broken")
        _add(ms, td, "dup")
        _add(ms, td, "ro")
        api = _api(ms)
        files = {}
        for code in ("broken", "dup", "ro"):
            repo = os.path.join(td, "repo-" + code)
            os.makedirs(repo)
            fp = os.path.join(repo, "AGENTS.md")
            with open(fp, "w", encoding="utf-8", newline="\n") as f:
                f.write("# Repo\n")
            ms.link_agents(code, repo=repo, owner="unpaala", locale="zh-CN")
            files[code] = fp
        # broken：删掉 END
        fp = files["broken"]
        _write_bytes(fp, _read_bytes(fp).replace(ledger_inject.END.encode("utf-8"), b""))
        before_broken = _read_bytes(fp)
        # dup：复制一份块
        fp = files["dup"]
        data = _read_bytes(fp)
        _write_bytes(fp, data + b"\n" + data[data.find(ledger_inject.BEGIN.encode()):
                                          data.find(ledger_inject.END.encode()) + len(ledger_inject.END)])
        before_dup = _read_bytes(fp)
        # ro：只读
        fp = files["ro"]
        before_ro = _read_bytes(fp)
        os.chmod(fp, stat.S_IREAD)
        try:
            res = _save_locale(api, "en")
            by_code = {f["code"]: f["reason"] for f in res["locale_sync"]["failed"]}
            assert by_code.get("broken") == "malformed", by_code
            assert by_code.get("dup") == "conflict", by_code
            assert by_code.get("ro") == "read_only", by_code
            assert _read_bytes(files["broken"]) == before_broken
            assert _read_bytes(files["dup"]) == before_dup
            assert _read_bytes(files["ro"]) == before_ro
        finally:
            os.chmod(files["ro"], stat.S_IWRITE | stat.S_IREAD)

        # 编码坏掉：无效字节 → encoding，原文保留
        fp = os.path.join(td, "bad_encoding.md")
        _write_bytes(fp, b"\xff\xff\xff not utf8 and not gb18030 \xfe")
        out = ledger_inject.sync_block_locale(fp, "x", target_locale="en")
        assert out == {"ok": False, "changed": False, "reason": "encoding"}
        assert _read_bytes(fp) == b"\xff\xff\xff not utf8 and not gb18030 \xfe"
        # 不存在的文件 → missing；没有块 → no_block 不算失败
        assert ledger_inject.sync_block_locale(os.path.join(td, "nope.md"), "x")["reason"] == "missing"
        nope = os.path.join(td, "plain.md")
        io.open(nope, "w", encoding="utf-8").write("# plain\n")
        out = ledger_inject.sync_block_locale(nope, "x", target_locale="en")
        assert out["ok"] is True and out["reason"] == "no_block" and out["changed"] is False
        _close(ms)


def test_missing_linked_file_reported_and_others_still_sync():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store(td)
        _add(ms, td, "gone")
        _add(ms, td, "ok")
        api = _api(ms)
        for code in ("gone", "ok"):
            repo = os.path.join(td, "repo-" + code)
            os.makedirs(repo)
            fp = os.path.join(repo, "AGENTS.md")
            with open(fp, "w", encoding="utf-8", newline="\n") as f:
                f.write("# Repo\n")
            ms.link_agents(code, repo=repo, owner="unpaala", locale="zh-CN")
        os.remove(os.path.join(td, "repo-gone", "AGENTS.md"))
        res = _save_locale(api, "en")
        reasons = {f["code"]: f["reason"] for f in res["locale_sync"]["failed"]}
        assert reasons == {"gone": "missing"}, reasons
        assert "ok" in res["locale_sync"]["updated"]
        _close(ms)


# ---------- 4. 旧版升级保护：上一版默认块切语言安全更新，手改 / 自定义模板保留 ----------
def test_legacy_default_block_upgrades_safely_on_locale_switch():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store(td)
        api = _api(ms)
        old = ledger_text.LEGACY_DEFAULT_TEMPLATES
        assert set(old) == set(LOCALES)
        for loc in LOCALES:
            assert old[loc] and "清理名下遗留" not in old[loc][0]
            assert "clearing your own backlog" not in old[loc][0]
        repos = {}
        for loc in LOCALES:
            code = "old-" + loc.replace("-", "").lower()
            _add(ms, td, code)
            repo = os.path.join(td, "repo-" + code)
            os.makedirs(repo)
            fp = os.path.join(repo, "AGENTS.md")
            with open(fp, "w", encoding="utf-8", newline="\n") as f:
                f.write("# Repo\n")
            ms.link_agents(code, repo=repo, owner="unpaala", locale="zh-CN")
            old_block = ledger_inject.render_block(
                code, ms.ws_row(code)["db"], template=old[loc][0], owner="unpaala",
                types=ms.list_types(code), tags=ms.list_tags(code), locale=loc)
            prefix = "# 项目说明 保留\r\n\r\n外部内容 keep-me\r\n\r\n"
            suffix = "\r\n\r\n尾部内容 tail\r\n"
            text = (prefix + old_block + suffix).replace("\r\n", "\n").replace("\n", "\r\n")
            data = codecs.BOM_UTF8 + text.encode("utf-8")
            _write_bytes(fp, data)
            old_marker = {
                "zh-CN": "等确认 `in_progress`，卡住 `blocked`",
                "zh-TW": "等確認 `in_progress`，卡住 `blocked`",
                "en": "`in_progress` while awaiting confirmation, `blocked` when stuck",
            }[loc]
            repos[code] = (fp, data, old_marker)

        res = _save_locale(api, "en")
        assert res["locale"] == "en"
        assert res["locale_sync"]["skipped_custom"] is False
        assert res["locale_sync"]["failed"] == [], res["locale_sync"]
        for code in repos:
            assert code in res["locale_sync"]["updated"], (code, res["locale_sync"])
        begin_b = ledger_inject.BEGIN.encode("utf-8")
        end_b = ledger_inject.END.encode("utf-8")
        for code, (fp, orig, old_marker) in repos.items():
            now = _read_bytes(fp)
            assert now.startswith(codecs.BOM_UTF8)
            ob, oe = orig.find(begin_b), orig.find(end_b)
            nb, ne = now.find(begin_b), now.find(end_b)
            assert ob >= 0 and nb >= 0
            # 标记本身与块外每个字节严格保持不变
            assert now[:nb + len(begin_b)] == orig[:ob + len(begin_b)]
            assert now[ne:] == orig[oe:]
            inner = now[nb + len(begin_b):ne].decode("utf-8")
            assert "## BugTavern iteration ledger" in inner
            assert "Clearing your own backlog covers only open cards assigned to you" in inner
            assert "do not close it and do not stop to wait" in inner
            assert old_marker not in inner
            assert "\r\n" in inner and "\n" not in inner.replace("\r\n", "")

        # 切回简体：已是新版简体（不是回到旧版），块外内容与 CRLF / BOM 仍在
        res2 = _save_locale(api, "zh-CN")
        assert res2["locale_sync"]["failed"] == []
        assert all(code in res2["locale_sync"]["updated"] for code in repos)
        for code, (fp, _orig, old_marker) in repos.items():
            now = _read_bytes(fp)
            assert now.startswith(codecs.BOM_UTF8)
            txt = now.decode("utf-8")
            assert "清理名下遗留只处理本人获派未闭卡" in txt
            assert "等验收 / 等确认：comment 后用 `--owner unpaala` 交回用户并保持 `in_progress`" in txt
            assert old_marker not in txt
            assert "外部内容 keep-me" in txt and "尾部内容 tail" in txt
            assert "\r\n" in txt
        _close(ms)


def test_legacy_edited_block_preserved_and_custom_template_untouched():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store(td)
        _add(ms, td, "oldhand")
        api = _api(ms)
        repo = os.path.join(td, "repo-oldhand")
        os.makedirs(repo)
        fp = os.path.join(repo, "AGENTS.md")
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Repo\n")
        ms.link_agents("oldhand", repo=repo, owner="unpaala", locale="zh-CN")
        old_tpl = ledger_text.LEGACY_DEFAULT_TEMPLATES["zh-CN"][0]
        old_block = ledger_inject.render_block(
            "oldhand", ms.ws_row("oldhand")["db"], template=old_tpl, owner="unpaala",
            types=ms.list_types("oldhand"), tags=ms.list_tags("oldhand"), locale="zh-CN")
        edited = old_block.replace("硬规矩：事件只追加", "手改过的旧块规则")
        assert edited != old_block
        _write_bytes(fp, edited.encode("utf-8"))
        before = _read_bytes(fp)
        res = _save_locale(api, "en")
        failed = res["locale_sync"]["failed"]
        assert len(failed) == 1 and failed[0]["code"] == "oldhand"
        assert failed[0]["reason"] == "manual_edit"
        assert _read_bytes(fp) == before, "手改过的旧版块必须原样保留"
        # 还原成旧版自动内容 → 重试成功并升级到新版英文
        _write_bytes(fp, old_block.encode("utf-8"))
        st, body = api.post("/api/agents/sync_locale", {"code": "oldhand"})
        out = _j(body)
        assert st == 200 and out["failed"] == [] and "oldhand" in out["updated"]
        txt = io.open(fp, encoding="utf-8").read()
        assert "Clearing your own backlog covers only open cards assigned to you" in txt
        assert "手改过的旧块规则" not in txt
        _close(ms)

    with tempfile.TemporaryDirectory() as td:
        ms, us = _store(td)
        _add(ms, td, "customrepo")
        api = _api(ms)
        st, body = api.post("/api/settings", {"ledger_template": "CUSTOM {code} keep"})
        assert st == 200
        repo = os.path.join(td, "repo-customrepo")
        os.makedirs(repo)
        fp = os.path.join(repo, "AGENTS.md")
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Repo\n")
        ms.link_agents("customrepo", repo=repo, owner="unpaala", locale="zh-CN")
        old_block = ledger_inject.render_block(
            "customrepo", ms.ws_row("customrepo")["db"],
            template=ledger_text.LEGACY_DEFAULT_TEMPLATES["zh-CN"][0], owner="unpaala",
            types=ms.list_types("customrepo"), tags=ms.list_tags("customrepo"), locale="zh-CN")
        _write_bytes(fp, old_block.encode("utf-8"))
        before = _read_bytes(fp)
        res = _save_locale(api, "en")
        assert res["locale_sync"]["skipped_custom"] is True
        assert res["locale_sync"]["updated"] == [] and res["locale_sync"]["failed"] == []
        assert _read_bytes(fp) == before, "自定义模板生效时不得改写任何注入块"
        _close(ms)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")