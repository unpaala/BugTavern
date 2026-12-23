# -*- coding: utf-8 -*-
"""CLI 参数契约：文档里写的写法必须真的能跑（只解析参数，不碰任何库）。

2026-12-05 三个主力项目接入 BugTavern 时发现：`AGENT_API.md` 的示例
照抄下来会报「unrecognized arguments」—— 文档和 CLI 对不上，agent 按文档写必踩。
"""
from __future__ import annotations

import contextlib
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from adapters.cli import build_parser                       # noqa: E402


def _parse(argv):
    return build_parser().parse_args(argv)


def test_add_accepts_type_flag():
    """`bt add "标题" --type Bug`（AGENT_API.md 的写法）与 `-k / --kind` 是同一个参数。"""
    cases = (
        (["add", "标题", "-p", "DemoApp", "--type", "Add"], "Add"),
        (["add", "标题", "-p", "DemoApp", "-k", "Improve"], "Improve"),
        (["add", "标题", "-p", "DemoApp", "--kind", "Delete"], "Delete"),
        (["add", "标题", "-p", "DemoApp"], "Bug"),          # 不写 = 默认 Bug
    )
    for argv, want in cases:
        got = _parse(argv).kind
        assert got == want, "%s → kind=%r，期望 %r" % (argv, got, want)


def test_comment_type_flag_matches_add():
    """更新时改类型也是 `--type`：建卡和更新用同一个词，agent 不用记两套。"""
    a = _parse(["comment", "12", "改了", "-p", "DemoApp", "--type", "Bug"])
    assert a.kind == "Bug"


def test_project_remove_accepts_rm():
    """AGENT_API.md 写 `bt project rm 项目`，也有人写 `bt project remove 项目`：两种都要认。"""
    for action in ("remove", "rm"):
        got = _parse(["project", action, "DemoApp"]).action
        assert got == action, (action, got)
    for action in ("add", "ls", "rename", "import"):
        assert _parse(["project", action]).action == action


def test_project_import_accepts_name_flag():
    """AGENT_API.md：`bt project import D:\\某目录 --alias xx --name 项目名`（显示名可省）。"""
    a = _parse(["project", "import", r"D:\某目录", "--alias", "tt", "--name", "DemoApp"])
    assert (a.name, a.alias, a.display) == (r"D:\某目录", "tt", "DemoApp")
    b = _parse(["project", "import", r"D:\某目录"])
    assert b.display == ""


def test_member_command_parses():
    """仓库成员：`bt member add/rm/ls -p 项目`（只能是用户池里已有的名字，台账 #84）。"""
    a = _parse(["member", "add", "张 三", "-p", "DemoApp"])
    assert (a.action, a.name, a.project) == ("add", "张 三", "DemoApp")
    assert _parse(["member", "ls", "-p", "DemoApp"]).action == "ls"
    assert _parse(["member", "rm", "张 三", "-p", "DemoApp"]).action == "rm"


def test_user_command_parses():
    """台账 #84：全局用户池 `bt user ls / add [--agent] / rm / rename --to / kind user|agent`。"""
    a = _parse(["user", "add", "Reviewer", "--agent"])
    assert (a.action, a.name, a.agent) == ("add", "Reviewer", True)
    b = _parse(["user", "add", "张三"])
    assert (b.action, b.name, b.agent) == ("add", "张三", False)
    c = _parse(["user", "kind", "Reviewer", "agent"])
    assert (c.action, c.name, c.kind) == ("kind", "Reviewer", "agent")
    d = _parse(["user", "rename", "旧名", "--to", "新名"])
    assert (d.action, d.name, d.to) == ("rename", "旧名", "新名")
    assert _parse(["user", "rm", "张三"]).action == "rm"
    assert _parse(["user", "ls"]).fn.__name__ == "cmd_user"


def _rejects(argv):
    """argparse 拒绝时会往 stderr 打一段 usage，测试里收掉，免得看着像报错。"""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stderr(buf):
            _parse(argv)
    except SystemExit:
        return True
    return False


def test_unknown_flags_still_rejected():
    """别名只加这两个：别的没登记的参数照旧报错，别把拼错的参数悄悄吞掉。"""
    assert _rejects(["add", "标题", "--types", "Add"])
    assert _rejects(["project", "delete", "DemoApp"])


def test_tag_type_rename_and_project_link_args():
    """#14/#15：tag/type rename --to、project link/unlink --agents 都能解析。"""
    a = _parse(["tag", "rename", "旧", "--to", "新", "-p", "T"])
    assert (a.action, a.name, a.to) == ("rename", "旧", "新")
    b = _parse(["type", "rename", "旧", "--to", "新", "-p", "T"])
    assert (b.action, b.name, b.to) == ("rename", "旧", "新")
    c = _parse(["project", "link", "T", "--repo", r"D:\repo", "--agents", r"D:\repo\AGENTS.md"])
    assert (c.action, c.name, c.repo, c.agents) == ("link", "T", r"D:\repo", r"D:\repo\AGENTS.md")
    assert _parse(["project", "unlink", "T"]).action == "unlink"


# ---- 台账 BugTavern #24：正文写在选项之后也得认（2026-12-06）--------------------

def test_comment_text_after_options():
    """`bt comment 12 -p X "改了啥"` 原来报 unrecognized arguments，现在要把正文拼回去。"""
    a = _compat(["comment", "12", "-p", "BugTavern", "改了 啥"])
    assert (a.text, a.project) == ("改了 啥", "BugTavern")
    b = _compat(["comment", "12", "前置正文", "-p", "BugTavern", "后置正文"])
    assert (b.text, b.project) == ("前置正文 后置正文", "BugTavern")
    c = _compat(["comment", "12", "-p", "BugTavern", "--status", "in_progress", "开工"])
    assert (c.text, c.status) == ("开工", "in_progress")


def test_note_text_after_options():
    """`bt note 12 -p X "注释"` 同理（原来 note 的正文是必填位置参数，直接解析失败）。"""
    a = _compat(["note", "12", "-p", "BugTavern", "一条 注释"])
    assert (a.text, a.project) == ("一条 注释", "BugTavern")


def test_unknown_tokens_still_rejected_for_other_commands():
    """只给 comment/note 开这个口子，别的命令多出来的词照样报错。"""
    assert _rejects_compat(["show", "12", "-p", "BugTavern", "多余"])
    assert _rejects_compat(["comment", "12", "-p", "BugTavern", "--bogus"])
    assert _rejects_compat(["note", "12", "--bogus"])


def test_main_survives_none_streams():
    """台账 #54 根因回归（2026-12-09 实测）。

    无控制台的进程（pythonw 启动器）拉起子进程、又没给它接 stdio 时，子进程里
    sys.stdout / sys.stderr 是 None。main() 第一句就 .isatty() → AttributeError，
    而 traceback 无处可写 → 新实例静默 rc=1：设置页点「重启」窗口就不回来。
    流是 None 必须跳过，不能炸。
    """
    from adapters import cli

    class _Reached(Exception):
        pass

    def _boom(argv):
        raise _Reached()

    orig_parse = cli.parse_args_compat
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = None
    try:
        cli.parse_args_compat = _boom
        try:
            cli.main([])
        except _Reached:
            pass                                   # 走过了流处理那一段 = 通过
        else:
            raise AssertionError("没走到参数解析")
    finally:
        sys.stdout, sys.stderr = old_out, old_err
        cli.parse_args_compat = orig_parse


def _compat(argv):
    from adapters.cli import parse_args_compat
    return parse_args_compat(argv)


def _rejects_compat(argv):
    buf = io.StringIO()
    try:
        with contextlib.redirect_stderr(buf):
            _compat(argv)
    except SystemExit:
        return True
    return False


def test_read_json_output():
    import json
    from types import SimpleNamespace
    from unittest.mock import patch
    from adapters import cli
    with patch.object(cli, "_ctx") as ctx, patch.object(cli.rs, "mark_read", return_value="now") as mark:
        ctx.return_value = (None, SimpleNamespace(show=lambda *args, **kw: (SimpleNamespace(project="Demo"), [])), None)
        for argv in (["--json", "read", "1"], ["read", "1", "--json"]):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                assert cli.cmd_read(_parse(["--as", "Scout"] + argv)) == 0
            assert json.loads(output.getvalue()) == {
                "ok": True, "project": "Demo", "id": "#1", "actor": "Scout", "at": "now"}
            mark.assert_called_with("Scout", "Demo", "#1", at=None)


def test_help_uses_member_name():
    help_text = build_parser().format_help()
    assert "--as Scout" in help_text and "agent:" not in help_text


def test_shared_flags_preserve_global_values():
    correction = ["reattribute", "1", "Reason", "-p", "Demo"]
    assert _parse(["--as", "Scout"] + correction).as_ == "Scout"
    assert _parse(correction + ["--as", "Scout"]).as_ == "Scout"
    assert _parse(correction).as_ == ""
    for args in (correction, ["read", "1"], ["unread"], ["inbox"]):
        assert _parse(["--json"] + args).json is True, args
        assert _parse(args + ["--json"]).json is True, args
        assert _parse(args).json is False, args


def _run_all():
    """逐条跑，✓ 一条打一条；入口块在文件尾（放中部会引用到后置函数）。"""
    test_read_json_output()
    test_help_uses_member_name()
    test_shared_flags_preserve_global_values()
    print("PASS shared flags")
    test_add_accepts_type_flag()
    print("✓ test_add_accepts_type_flag")
    test_comment_type_flag_matches_add()
    print("✓ test_comment_type_flag_matches_add")
    test_project_remove_accepts_rm()
    print("✓ test_project_remove_accepts_rm")
    test_project_import_accepts_name_flag()
    print("✓ test_project_import_accepts_name_flag")
    test_member_command_parses()
    print("✓ test_member_command_parses")
    test_user_command_parses()
    print("✓ test_user_command_parses")
    test_tag_type_rename_and_project_link_args()
    print("✓ test_tag_type_rename_and_project_link_args")
    test_unknown_flags_still_rejected()
    print("✓ test_unknown_flags_still_rejected")
    test_comment_text_after_options()
    print("✓ test_comment_text_after_options")
    test_note_text_after_options()
    print("✓ test_note_text_after_options")
    test_unknown_tokens_still_rejected_for_other_commands()
    print("✓ test_unknown_tokens_still_rejected_for_other_commands")
    test_main_survives_none_streams()
    print("✓ test_main_survives_none_streams")
    test_inbox_command_parses()
    print("✓ test_inbox_command_parses")
    test_inbox_returns_cards_whose_last_event_is_from_someone_else()
    print("✓ test_inbox_returns_cards_whose_last_event_is_from_someone_else")
    test_read_and_unread_parse()
    print("✓ test_read_and_unread_parse")
    test_unread_events_filtering()
    print("✓ test_unread_events_filtering")


def test_inbox_command_parses():
    """#33：清遗留前先跑 bt inbox（列出最后一条是用户发言的未闭卡片）。"""
    a = _parse(["inbox", "-p", "DemoApp"])
    assert a.project == "DemoApp"
    assert a.fn.__name__ == "cmd_inbox"


def test_inbox_returns_cards_whose_last_event_is_from_someone_else():
    """#33：最后一条事件不是自己写的 → 列出；自己写完的 → 不再列（不重复干活）。"""
    import tempfile as _tf
    from adapters.multi_store import MultiStore
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project
    with _tf.TemporaryDirectory() as td:
        ms = MultiStore(Workspaces(os.path.join(td, "workspaces.json")))
        ms.add_project(Project(code="probe", name="probe"),
                       db_path=os.path.join(td, "projects", "probe"))
        board = ItemBoard(ms, lambda: "2026-12-06T10:00:00")
        a = board.create("probe", "用户开的新卡", actor="unpaala", owner="我")
        b = board.create("probe", "我回过的卡", actor="unpaala", owner="我")
        board.comment(b.id, "我回过了", project="probe", actor="Scout")
        pending = []
        for it in board.board(project="probe"):
            _item, evs = board.show(it.id, project="probe")
            if evs and (evs[-1].actor or "") != "Scout":
                pending.append(it.id)
        assert a.id in pending and b.id not in pending
        ms._cache.clear()
        import gc
        gc.collect()


def test_read_and_unread_parse():
    """#36：bt read / bt unread 的参数能解析（未读机制的 CLI 入口）。"""
    a = _parse(["read", "12", "-p", "BugTavern", "--at", "2026-12-06T10:00:00"])
    assert (a.id, a.project, a.at) == ("12", "BugTavern", "2026-12-06T10:00:00")
    b = _parse(["unread", "-p", "BugTavern", "--limit", "20"])
    assert (b.project, b.limit) == ("BugTavern", 20)
    assert b.fn.__name__ == "cmd_unread"


def test_unread_events_filtering():
    """#36：晚于读点、非自己写的才算未读；closed 卡不算。"""
    from adapters import read_state
    from core.projects.model import Project
    import tempfile as _tf
    from adapters.multi_store import MultiStore
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    old_env = os.environ.get("BT_DATA_DIR")           # 读标记落 BT_DATA_DIR，测试里隔离
    os.environ["BT_DATA_DIR"] = _tf.mkdtemp(prefix="btrm_")
    try:
        with _tf.TemporaryDirectory() as td:
            ms = MultiStore(Workspaces(os.path.join(td, "workspaces.json")))
            ms.add_project(Project(code="probe", name="probe"),
                           db_path=os.path.join(td, "projects", "probe"))
            board = ItemBoard(ms, lambda: "2026-12-06T10:00:00")
            c1 = board.create("probe", "甲", actor="unpaala", owner="我")
            board.comment(c1.id, "owl 写的更新", project="probe", actor="owl")
            c2 = board.create("probe", "乙", actor="unpaala", owner="我")
            board.comment(c2.id, "owl 又写了", project="probe", actor="owl")
            board.move(c2.id, "closed", project="probe", actor="owl")
            info = {}
            for it in board.board(project="probe"):
                _item, evs = board.show(it.id, project="probe")
                info["probe:%s" % it.id] = {"project": "probe", "id": it.id,
                                            "status": it.status, "title": it.title,
                                            "events": [e.to_dict() for e in evs]}
            rows = read_state.unread_events("Scout", info, limit=50)
            assert [r["id"] for r in rows] == [c1.id]      # closed 的乙不算
            read_state.mark_read("Scout", "probe", c1.id, at="2026-12-06T23:00:00")
            rows2 = read_state.unread_events("Scout", info, limit=50)
            assert rows2 == []
            ms._cache.clear()
            import gc
            gc.collect()
    finally:
        if old_env is None:
            os.environ.pop("BT_DATA_DIR", None)
        else:
            os.environ["BT_DATA_DIR"] = old_env


if __name__ == "__main__":
    _run_all()
