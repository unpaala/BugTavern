# -*- coding: utf-8 -*-
""" 便携版运行形态的纯函数测试：端口环境变量、源码/冻结的路径与命令。
不启动真实 GUI、不写用户目录（只用临时目录）。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from adapters import runtime                                          # noqa: E402


def test_default_port_env_and_fallback():
    old = os.environ.get("BT_PORT")
    try:
        os.environ.pop("BT_PORT", None)
        assert runtime.default_port() == 8791
        os.environ["BT_PORT"] = "8899"
        assert runtime.default_port() == 8899
        os.environ["BT_PORT"] = "not-a-port"
        assert runtime.default_port() == 8791
        os.environ["BT_PORT"] = "99999"
        assert runtime.default_port() == 8791
    finally:
        if old is None:
            os.environ.pop("BT_PORT", None)
        else:
            os.environ["BT_PORT"] = old


def test_backend_argv_source_and_frozen():
    old_argv = runtime.backend_argv(8791)
    assert old_argv[0].lower().endswith(("python.exe", "pythonw.exe"))
    assert old_argv[1:] == ["-m", "adapters.http", "--port", "8791"]
    had = hasattr(sys, "frozen")
    old = getattr(sys, "frozen", None)
    try:
        sys.frozen = True
        argv = runtime.backend_argv(8811)
        assert argv == [os.path.abspath(sys.executable), "serve", "--port", "8811"], argv
        assert runtime.is_frozen() is True
    finally:
        if had:
            sys.frozen = old
        else:
            del sys.frozen


def test_user_logs_go_under_localappdata(monkeypatch=None):
    old = os.environ.get("LOCALAPPDATA")
    td = os.path.join(ROOT, "temp", "bt86", "portable", "unit-local")
    os.makedirs(td, exist_ok=True)
    try:
        os.environ["LOCALAPPDATA"] = td
        assert runtime.user_dir() == os.path.join(td, "BugTavern", "BugTavern_System")
        assert runtime.restart_log_path() == os.path.join(
            td, "BugTavern", "BugTavern_System", "log", "restart.log")
        assert runtime.restart_child_log_path() == os.path.join(
            td, "BugTavern", "BugTavern_System", "log", "restart_child.log")
    finally:
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old


def test_source_ledger_command_unchanged():
    from adapters import ledger_inject
    assert ledger_inject.CMD == "python " + ledger_inject.MAIN
    block = ledger_inject.render_block("demo")
    assert ("`python %s ls -p demo`" % ledger_inject.MAIN) in block
    assert "`%s type ls -p demo`" % ledger_inject.CMD in block


if __name__ == "__main__":
    test_default_port_env_and_fallback()
    print("✓ test_default_port_env_and_fallback")
    test_backend_argv_source_and_frozen()
    print("✓ test_backend_argv_source_and_frozen")
    test_user_logs_go_under_localappdata()
    print("✓ test_user_logs_go_under_localappdata")
    test_source_ledger_command_unchanged()
    print("✓ test_source_ledger_command_unchanged")
