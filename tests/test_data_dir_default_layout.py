# -*- coding: utf-8 -*-
"""默认系统数据目录迁到 `%LOCALAPPDATA%\\BugTavern\\BugTavern_System`。

说明：
 · 默认 `%LOCALAPPDATA%\\BugTavern\\BugTavern_System`；父目录只保留 BugTavern_System 与
 一个路径指针 `location.json`（默认 / 自定义都写；恢复默认写回默认目录）；
 · 日志全部在当前数据目录 `log/`（源码版 ui.log 同此），迁移随数据目录整体搬走；
 · 首次使用自动升级旧默认布局：上一默认 `%LOCALAPPDATA%\\BugTavern_System` 整文件夹迁入；
 更早旧布局 `%LOCALAPPDATA%\\BugTavern` 直放数据只迁程序拥有数据（已登记仓库 / 附件 /
 日志 / evidence / 旧配置等），未知文件 / 未登记库原位保留；旧指针兼容并迁移；
 · 失败回滚、可重试；BT_DATA_DIR 覆盖不碰默认位置；外部仓库路径保留。

全部隔离临时目录 + 合成数据（临时 LOCALAPPDATA / BT_REPOSITORY_ROOT）。
"""
from __future__ import annotations

import contextlib
import gc
import json
import os
import shutil
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)


@contextlib.contextmanager
def _isolated():
    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR",
            "BT_WEBVIEW2_LOG"]
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_default_layout_") as root:
        os.environ["LOCALAPPDATA"] = os.path.join(root, "localappdata")
        os.makedirs(os.environ["LOCALAPPDATA"], exist_ok=True)
        os.environ["BT_REPOSITORY_ROOT"] = os.path.join(root, "repos")
        os.makedirs(os.environ["BT_REPOSITORY_ROOT"], exist_ok=True)
        for k in ("BT_DATA_DIR", "BT_ACTOR", "BT_WEBVIEW2_LOG"):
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


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _ptr_info(dd):
    with open(dd.location_file(), encoding="utf-8") as f:
        return json.load(f)


def _assert_pointer(dd, target: str) -> None:
    assert os.path.isfile(dd.location_file())
    p = _ptr_info(dd)
    assert os.path.normcase(os.path.abspath(p["data_dir"])) == \
        os.path.normcase(os.path.abspath(target)), p


def _seed(base_dir: str, *, user_name="alice", external_db=None):
    """在指定数据目录（借 BT_DATA_DIR）建 alice / 仓库 A / 卡片 #1；可加外部仓库 Ext。"""
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    os.makedirs(base_dir, exist_ok=True)
    os.environ["BT_DATA_DIR"] = base_dir
    try:
        us = UserSettings()
        us.save(user_name=user_name)
        ws = Workspaces()
        ms = MultiStore(ws, settings=us)
        ms.set_actor(user_name)
        ms.add_project(Project(code="A", name="A"),
                       db_path=os.path.join(base_dir, "projects", "A"), creator=user_name)
        if external_db:
            ms.add_project(Project(code="Ext", name="Ext"), db_path=external_db,
                           creator=user_name)
        board = ItemBoard(ms, lambda: "2026-12-27T10:00:00")
        board.create("A", "初始卡", actor=user_name, owner=user_name)
        ms.clear_cache()
    finally:
        os.environ.pop("BT_DATA_DIR", None)
    gc.collect()
    return base_dir


# ---------- 1. 全新布局：BugTavern\BugTavern_System + 父目录一个指针 + 日志在 log/ ----------
def test_fresh_default_layout_parent_has_only_system_dir_and_pointer():
    from adapters import data_dir as dd, runtime, gui
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from adapters.multi_store import MultiStore

    with _isolated():
        default = dd.default_data_dir()
        assert os.path.normcase(default) == os.path.normcase(
            os.path.join(os.environ["LOCALAPPDATA"], "BugTavern", "BugTavern_System"))
        assert dd.resolve_data_dir() == default
        assert dd.data_dir_info()["mode"] == "default"
        assert not os.path.exists(dd.previous_default_data_dir())

        UserSettings().save(user_name="alice")
        ms = MultiStore(Workspaces())
        ms.clear_cache()
        gc.collect()
        assert sorted(os.listdir(dd.parent_dir())) == ["BugTavern_System", "location.json"]
        _assert_pointer(dd, default)
        assert os.path.isfile(os.path.join(default, "system.db"))

        # 源码 / 便携日志都在当前数据目录 log/
        assert runtime.ui_log_path() == os.path.join(default, "log", "ui.log")
        assert runtime.restart_log_path() == os.path.join(default, "log", "restart.log")
        gui._restart_log("全新-ui")
        assert "全新-ui" in _read(os.path.join(default, "log", "restart.log"))


# ---------- 2. 升级上一默认 %LOCALAPPDATA%\BugTavern_System（含日志 / 父目录旧残留 / 外部仓库） ----------
def test_upgrade_previous_default_moves_folder_logs_and_cleans_parent_leftovers():
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    from adapters.workspaces import Workspaces

    with _isolated() as root:
        prev = dd.previous_default_data_dir()
        parent = dd.parent_dir()
        ext_db = os.path.join(root, "ext", "issues.db")
        os.makedirs(os.path.dirname(ext_db))
        _seed(prev, external_db=ext_db)
        ext_mtime = os.path.getmtime(ext_db)
        # 旧默认文件夹里的私有文件 / 日志随整文件夹迁移
        _write(os.path.join(prev, "log", "restart.log"), "PREV-SYS-RESTART")
        _write(os.path.join(prev, "log", "ui.log"), "PREV-SYS-UI")
        _write(os.path.join(prev, "private_in_system.txt"), "PRIVATE-SYS")
        # 父目录更早旧布局残留（程序日志 / evidence / 未知文件 / 未登记库）
        _write(os.path.join(parent, "logs", "ui.log"), "OLD-UI")
        _write(os.path.join(parent, "log", "restart.log"), "OLD-LOG-RESTART")
        _write(os.path.join(parent, "restart.log"), "OLD-ROOT-RESTART")
        _write(os.path.join(parent, "restart_child.log"), "OLD-ROOT-CHILD")
        _write(os.path.join(parent, "evidence", "e.txt"), "OLD-EVIDENCE")
        _write(os.path.join(parent, "unknown.txt"), "KEEP-UNKNOWN")
        unreg = os.path.join(parent, "projects", "U", "issues.db")
        os.makedirs(os.path.dirname(unreg), exist_ok=True)
        shutil.copy2(ext_db, unreg)                 # 未登记库：原样保留
        unreg_mtime = os.path.getmtime(unreg)

        default = dd.default_data_dir()
        res = dd.upgrade_default_layout()
        assert res["ok"] is True and res["upgraded"] is True, res
        assert res["data_dir"] == default
        assert not os.path.exists(prev), "旧默认文件夹应整体迁走并清理"
        assert not os.path.exists(os.path.join(parent, "logs"))
        assert not os.path.exists(os.path.join(parent, "log"))
        assert not os.path.exists(os.path.join(parent, "restart.log"))
        assert not os.path.exists(os.path.join(parent, "restart_child.log"))
        assert not os.path.exists(os.path.join(parent, "evidence"))
        # 父目录只剩系统数据目录 + 指针 + 未知文件 / 未登记库
        assert sorted(os.listdir(parent)) == ["BugTavern_System", "location.json",
                                              "projects", "unknown.txt"]
        assert _read(os.path.join(parent, "unknown.txt")) == "KEEP-UNKNOWN"
        assert os.path.isfile(unreg) and os.path.getmtime(unreg) == unreg_mtime
        _assert_pointer(dd, default)
        assert dd.resolve_data_dir() == default
        assert dd.data_dir_info()["mode"] == "default"

        # 数据 / 私有文件 / 日志都到新默认；同名冲突日志两份都保留
        assert os.path.isfile(os.path.join(default, "system.db"))
        assert _read(os.path.join(default, "private_in_system.txt")) == "PRIVATE-SYS"
        assert _read(os.path.join(default, "log", "ui.log")) == "PREV-SYS-UI"
        assert _read(os.path.join(default, "log", "restart.log")) == "PREV-SYS-RESTART"
        log_names = os.listdir(os.path.join(default, "log"))
        assert any("OLD-UI" == _read(os.path.join(default, "log", n))
                   for n in log_names if n.endswith(".log"))
        assert any("OLD-ROOT-CHILD" == _read(os.path.join(default, "log", n))
                   for n in log_names if n.endswith(".log"))
        assert _read(os.path.join(default, "evidence", "e.txt")) == "OLD-EVIDENCE"
        assert os.path.isfile(os.path.join(default, "projects", "A", "issues.db"))

        # 内部仓库路径改写；外部仓库路径与文件不变
        c = sqlite3.connect(os.path.join(default, "system.db"))
        try:
            rows = {r[0]: r[1] for r in c.execute("SELECT code, db FROM projects")}
        finally:
            c.close()
        assert os.path.normcase(os.path.abspath(rows["A"])) == os.path.normcase(
            os.path.join(default, "projects", "A", "issues.db"))
        assert os.path.normcase(rows["Ext"]) == os.path.normcase(os.path.abspath(ext_db))
        assert os.path.isfile(ext_db) and os.path.getmtime(ext_db) == ext_mtime
        ms = MultiStore()
        try:
            with ms.actor_scope("alice"):
                assert ms.get(1, "A").title == "初始卡"
        finally:
            ms.clear_cache()
            gc.collect()

        # 再次调用幂等：不再改动
        again = dd.upgrade_default_layout()
        assert again["ok"] is True and again["upgraded"] is False
        assert sorted(os.listdir(parent)) == ["BugTavern_System", "location.json",
                                              "projects", "unknown.txt"]


# ---------- 3. 升级更早旧布局（父目录直接放 system.db） ----------
def test_upgrade_legacy_parent_layout_moves_program_data_keeps_unknown():
    from adapters import data_dir as dd, runtime

    with _isolated():
        parent = dd.legacy_default_data_dir()
        _seed(parent)
        _write(os.path.join(parent, "logs", "ui.log"), "LEGACY-UI")
        _write(os.path.join(parent, "restart.log"), "LEGACY-RESTART")
        _write(os.path.join(parent, "evidence", "e.txt"), "LEGACY-EVIDENCE")
        _write(os.path.join(parent, "unknown.txt"), "KEEP-ME")
        assert dd.resolve_data_dir() == parent
        assert dd.data_dir_info()["mode"] == "legacy"

        default = dd.ensure_data_dir()          # 首次访问触发自动升级
        assert default == dd.default_data_dir()
        assert dd.resolve_data_dir() == default
        assert not os.path.exists(os.path.join(parent, "system.db"))
        assert not os.path.exists(os.path.join(parent, "logs"))
        assert not os.path.exists(os.path.join(parent, "evidence"))
        assert _read(os.path.join(parent, "unknown.txt")) == "KEEP-ME"
        assert sorted(os.listdir(parent)) == ["BugTavern_System", "location.json",
                                              "unknown.txt"]
        _assert_pointer(dd, default)
        assert os.path.isfile(os.path.join(default, "system.db"))
        assert os.path.isfile(os.path.join(default, "projects", "A", "issues.db"))
        assert _read(os.path.join(default, "log", "ui.log")) == "LEGACY-UI"
        assert _read(os.path.join(default, "log", "restart.log")) == "LEGACY-RESTART"
        assert _read(os.path.join(default, "evidence", "e.txt")) == "LEGACY-EVIDENCE"
        assert runtime.log_dir() == os.path.join(default, "log")


# ---------- 4. 旧指针（上一默认目录内 location.json）兼容并迁移到新指针 ----------
def test_old_pointer_in_previous_default_is_honored_and_migrated():
    from adapters import data_dir as dd

    with _isolated() as root:
        custom = os.path.join(root, "custom_old", "BugTavern_System")
        _seed(custom)
        _write(os.path.join(custom, "log", "restart.log"), "CUSTOM-LOG")
        prev = dd.previous_default_data_dir()
        os.makedirs(prev, exist_ok=True)
        with open(dd.legacy_location_file(), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "data_dir": custom}, f)
        _write(os.path.join(prev, "log", "restart.log"), "PREV-LEFT-LOG")
        assert dd.resolve_data_dir() == os.path.abspath(custom)

        # 访问时把旧指针迁移到新位置并清理旧默认目录
        d = dd.ensure_data_dir()
        assert os.path.normcase(d) == os.path.normcase(os.path.abspath(custom))
        _assert_pointer(dd, custom)
        assert not os.path.exists(dd.legacy_location_file())
        assert not os.path.exists(prev)
        # 旧默认日志迁入当前数据目录 log/，原日志保留
        assert _read(os.path.join(custom, "log", "restart.log")) == "CUSTOM-LOG"
        assert any("PREV-LEFT-LOG" == _read(os.path.join(custom, "log", n))
                   for n in os.listdir(os.path.join(custom, "log")))
        assert dd.data_dir_info()["mode"] == "custom"


# ---------- 5. 自定义迁移 / 恢复默认：指针写回默认、日志随迁 ----------
def test_custom_migration_and_restore_keep_pointer_and_move_logs():
    from adapters import data_dir as dd, runtime

    with _isolated() as root:
        default = dd.ensure_data_dir()
        _seed(default)
        _write(os.path.join(default, "log", "restart.log"), "LOG-BEFORE")
        parent = os.path.join(root, "custom")
        custom = dd.resolve_target_dir(parent)
        res = dd.migrate_data_dir(parent)
        assert res["ok"] is True and res["to"] == custom
        assert sorted(os.listdir(dd.parent_dir())) == ["location.json"]
        _assert_pointer(dd, custom)
        assert runtime.log_dir() == os.path.join(custom, "log")
        assert _read(os.path.join(custom, "log", "restart.log")) == "LOG-BEFORE"

        res2 = dd.restore_default()
        assert res2["ok"] is True and res2["restored_default"] is True
        assert sorted(os.listdir(dd.parent_dir())) == ["BugTavern_System", "location.json"]
        _assert_pointer(dd, default)
        assert not os.path.exists(custom)
        assert _read(os.path.join(default, "log", "restart.log")) == "LOG-BEFORE"
        assert runtime.log_dir() == os.path.join(default, "log")


# ---------- 6. 升级失败回滚 + 重试 ----------
def test_upgrade_failure_rolls_back_old_layout_and_retry_succeeds():
    from adapters import data_dir as dd

    with _isolated():
        prev = dd.previous_default_data_dir()
        _seed(prev)
        _write(os.path.join(prev, "log", "restart.log"), "KEEP-LOG")
        before = sorted(os.listdir(prev))
        default = dd.default_data_dir()
        orig = dd._verify_whole_folder

        def boom(*args, **kw):
            raise RuntimeError("模拟升级校验失败")

        dd._verify_whole_folder = boom
        try:
            try:
                dd.upgrade_default_layout()
            except ValueError as e:
                assert "已回滚" in str(e) and "旧数据原样保留" in str(e), e
            else:
                raise AssertionError("校验失败应回滚")
            assert os.path.isfile(os.path.join(prev, "system.db"))
            assert sorted(os.listdir(prev)) == before
            assert not os.path.exists(default) or not os.listdir(default)
            assert not os.path.exists(dd.location_file())
            assert dd.resolve_data_dir() == prev
            # 降级服务：升级继续失败时仍留在旧布局可读，不写错误指针
            assert dd.ensure_data_dir() == prev
            assert not os.path.exists(dd.location_file())
        finally:
            dd._verify_whole_folder = orig

        # 重试成功
        res = dd.upgrade_default_layout()
        assert res["ok"] is True and res["upgraded"] is True
        assert dd.resolve_data_dir() == default
        assert _read(os.path.join(default, "log", "restart.log")) == "KEEP-LOG"
        assert not os.path.exists(prev)
        _assert_pointer(dd, default)


# ---------- 7. BT_DATA_DIR 覆盖：不创建 / 不迁移默认位置，日志跟随环境目录 ----------
def test_bt_data_dir_override_leaves_default_layout_untouched():
    from adapters import data_dir as dd, runtime

    with _isolated() as root:
        prev = dd.previous_default_data_dir()
        _seed(prev)
        env_dir = os.path.join(root, "env_data")
        os.makedirs(env_dir)
        os.environ["BT_DATA_DIR"] = env_dir
        try:
            assert dd.resolve_data_dir() == env_dir
            assert dd.ensure_data_dir() == env_dir
            assert runtime.log_dir() == os.path.join(env_dir, "log")
            assert dd.data_dir_info()["mode"] == "env"
            assert os.path.isfile(os.path.join(prev, "system.db"))
            assert not os.path.exists(dd.parent_dir())
            assert not os.path.exists(dd.default_data_dir())
            assert not os.path.exists(dd.location_file())
        finally:
            os.environ.pop("BT_DATA_DIR", None)


# ---------- 8. 旧布局安全处置：已登记仓库 / 附件 / 旧 JSON 迁移，未登记与未知保留 ----------
def test_legacy_layout_migrates_registered_and_preserves_unregistered_and_unknown():
    from adapters import data_dir as dd

    with _isolated():
        parent = dd.legacy_default_data_dir()
        _seed(parent)
        att = os.path.join(parent, "projects", "A", "attachments", "1")
        _write(os.path.join(att, "note.txt"), "ATTACHMENT")
        unreg = os.path.join(parent, "projects", "U", "issues.db")
        _write(unreg, "not-a-bugtavern-db")
        _write(os.path.join(parent, "unknown_dir", "note.txt"), "UNKNOWN")
        default = dd.default_data_dir()
        res = dd.migrate_data_dir(default, _nested_upgrade=True)
        assert res["ok"] is True and res["managed_folder"] is False
        assert os.path.isfile(os.path.join(default, "system.db"))
        assert os.path.isfile(os.path.join(default, "projects", "A", "issues.db"))
        assert _read(os.path.join(default, "projects", "A", "attachments", "1", "note.txt")) \
            == "ATTACHMENT"
        # 未登记库 / 未知目录原位保留，不搬不删
        assert _read(unreg) == "not-a-bugtavern-db"
        assert _read(os.path.join(parent, "unknown_dir", "note.txt")) == "UNKNOWN"
        assert not os.path.exists(os.path.join(default, "projects", "U"))
        assert not os.path.exists(os.path.join(default, "unknown_dir"))


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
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
