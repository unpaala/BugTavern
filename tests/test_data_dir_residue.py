# -*- coding: utf-8 -*-
"""自定义数据目录后默认位置只留 location.json。

 · 默认未迁移：日志 / 重启日志仍在默认位置（旧行为不变）；
 · 迁移到自定义目录后：启动、CLI、HTTP、桌面壳日志、便携日志路径、重启等待器都写自定义目录，
 默认位置只保留 location.json；
 · 迁移不自动删除默认位置里已有的日志 / evidence / 未登记库 / 私有文件；
 · 数据目录路径失效：日志回落默认位置、命令给出明确错误（不裸 traceback），恢复后重新跟随；
 · 恢复默认：location.json 删除、日志回到默认位置；BT_DATA_DIR 时默认位置不产生文件。

全部隔离临时目录 + 合成数据（临时 LOCALAPPDATA / BT_DATA_DIR / BT_REPOSITORY_ROOT）。
"""
from __future__ import annotations

import contextlib
import gc
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)


@contextlib.contextmanager
def _isolated(*, data_dir: bool = False):
    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR",
            "BT_WEBVIEW2_LOG"]
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_data_dir_") as root:
        os.environ["LOCALAPPDATA"] = os.path.join(root, "localappdata")
        os.makedirs(os.environ["LOCALAPPDATA"], exist_ok=True)
        os.environ["BT_REPOSITORY_ROOT"] = os.path.join(root, "repos")
        os.makedirs(os.environ["BT_REPOSITORY_ROOT"], exist_ok=True)
        for k in ("BT_DATA_DIR", "BT_ACTOR", "BT_WEBVIEW2_LOG"):
            os.environ.pop(k, None)
        if data_dir:
            os.environ["BT_DATA_DIR"] = os.path.join(root, "data")
            os.makedirs(os.environ["BT_DATA_DIR"], exist_ok=True)
        try:
            yield root
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            gc.collect()


def _snap(base: str) -> dict:
    """目录内容指纹：文件相对路径 → sha256；目录记为 None。"""
    out = {}
    if not os.path.isdir(base):
        return out
    for dp, dn, fn in os.walk(base):
        rel = os.path.relpath(dp, base)
        if rel != ".":
            out[os.path.normcase(rel) + "/"] = None
        for f in fn:
            p = os.path.join(dp, f)
            with open(p, "rb") as fh:
                out[os.path.normcase(os.path.join(rel, f))] = hashlib.sha256(
                    fh.read()).hexdigest()
    return out


def _cli(argv, env=None, timeout=30):
    e = dict(os.environ)
    e["PYTHONUTF8"] = "1"
    if env:
        e.update(env)
    return subprocess.run([sys.executable, os.path.join(ROOT, "main.py")] + list(argv),
                          cwd=ROOT, env=e, capture_output=True, text=True,
                          encoding="utf-8", timeout=timeout)


def _seed_default(name="alice"):
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from adapters.multi_store import MultiStore
    from adapters import data_dir as dd
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    us = UserSettings()
    us.save(user_name=name)
    ms = MultiStore(Workspaces(), settings=us)
    default = dd.default_data_dir()
    ms.add_project(Project(code="A", name="A"),
                   db_path=os.path.join(default, "projects", "A"), creator=name)
    board = ItemBoard(ms, lambda: "2026-12-26T10:00:00")
    board.create("A", "原始卡", actor=name, owner=name)
    ms.clear_cache()
    gc.collect()
    return default


def _frozen_paths_custom(custom: str):
    """冻结（便携）模式下所有日志路径都应落在自定义数据目录。"""
    from adapters import runtime
    had = hasattr(sys, "frozen")
    old = getattr(sys, "frozen", None)
    sys.frozen = True
    try:
        paths = {
            "ui": runtime.ui_log_path(),
            "backend": runtime.backend_log_path(),
            "restart": runtime.restart_log_path(),
            "child": runtime.restart_child_log_path(),
            "stdio": runtime.backend_env().get("BT_STDIO_LOG"),
        }
    finally:
        if had:
            sys.frozen = old
        elif hasattr(sys, "frozen"):
            del sys.frozen
    for key, p in paths.items():
        assert os.path.normcase(os.path.abspath(p)).startswith(
            os.path.normcase(os.path.abspath(custom)) + os.sep), (key, p)
    return paths


# ---------- 1. 默认未迁移：旧行为不变 ----------
def test_default_unmigrated_log_paths_unchanged():
    from adapters import runtime, gui, webview2
    import main as main_mod

    with _isolated() as root:
        default = _seed_default()
        assert not os.path.exists(os.path.join(default, "location.json"))
        assert runtime.user_dir() == default
        assert runtime.restart_log_path() == os.path.join(default, "log", "restart.log")
        assert runtime.restart_child_log_path() == os.path.join(default, "log", "restart_child.log")
        assert runtime.log_dir() == os.path.join(default, "log")

        gui._restart_log("默认-ui")
        main_mod._boot_log("默认-top")
        os.environ["BT_WEBVIEW2_LOG"] = "1"
        webview2._append_log("默认-webview2")
        os.environ.pop("BT_WEBVIEW2_LOG", None)
        assert "默认-ui" in open(os.path.join(default, "log", "restart.log"), encoding="utf-8").read()
        assert "[main] 默认-top" in open(os.path.join(default, "log", "restart.log"),
                                        encoding="utf-8").read()
        assert os.path.isfile(os.path.join(default, "log", "webview2.log"))

        had = hasattr(sys, "frozen")
        old = getattr(sys, "frozen", None)
        sys.frozen = True
        try:
            assert runtime.ui_log_path() == os.path.join(default, "log", "ui.log")
            assert runtime.backend_log_path() == os.path.join(default, "log", "backend.log")
            assert runtime.backend_env()["BT_STDIO_LOG"] == os.path.join(
                default, "log", "backend.log")
        finally:
            if had:
                sys.frozen = old
            elif hasattr(sys, "frozen"):
                del sys.frozen

        p = _cli(["ls"])
        assert p.returncode == 0, (p.returncode, p.stdout, p.stderr)
        assert os.path.isfile(os.path.join(default, "system.db"))
        assert os.path.isdir(os.path.join(default, "projects", "A"))
        assert os.path.isdir(os.path.join(root, "repos"))


# ---------- 2. 自定义数据目录：BugTavern_System 文件夹整体迁移，默认位置只留指针 ----------
def test_custom_data_dir_moves_whole_folder_and_keeps_default_only_pointer():
    from adapters import data_dir as dd, runtime, gui, webview2
    from adapters.sqlite_repo import SqliteStore
    import main as main_mod

    with _isolated() as root:
        default = _seed_default()
        assert os.path.basename(default) == "BugTavern_System"
        # 文件夹里已有的其它内容（日志 / 空 evidence / 未登记库 / 私有文件）随文件夹整体搬走
        os.makedirs(os.path.join(default, "log"), exist_ok=True)
        with open(os.path.join(default, "log", "ui.log"), "w", encoding="utf-8") as f:
            f.write("old-ui")
        with open(os.path.join(default, "log", "backend.log"), "w", encoding="utf-8") as f:
            f.write("old-backend")
        with open(os.path.join(default, "log", "restart.log"), "w", encoding="utf-8") as f:
            f.write("old-restart")
        with open(os.path.join(default, "log", "restart_child.log"), "w", encoding="utf-8") as f:
            f.write("old-child")
        os.makedirs(os.path.join(default, "evidence"), exist_ok=True)
        unreg_db = os.path.join(default, "projects", "U", "issues.db")
        SqliteStore(unreg_db)
        gc.collect()
        with open(os.path.join(default, "private.txt"), "w", encoding="utf-8") as f:
            f.write("KEEP-ME")

        parent = os.path.join(root, "custom_data")
        custom = dd.resolve_target_dir(parent)
        res = dd.migrate_data_dir(parent, close_cb=lambda: None)
        assert res["ok"] is True and res["moved_projects"] == ["A"], res
        assert res["managed_folder"] is True and res["to"] == custom, res
        assert os.path.basename(custom) == "BugTavern_System"
        # 父目录只留指向自定义目录的 location.json；旧默认文件夹内容整体搬走（空目录清理）
        assert not os.path.exists(default), os.listdir(default)
        assert sorted(os.listdir(dd.parent_dir())) == ["location.json"]
        assert json.load(open(dd.location_file(), encoding="utf-8"))["data_dir"] == custom
        assert open(os.path.join(custom, "log", "restart.log"), encoding="utf-8").read() == "old-restart"
        assert open(os.path.join(custom, "log", "restart_child.log"),
                    encoding="utf-8").read() == "old-child"
        assert open(os.path.join(custom, "log", "ui.log"), encoding="utf-8").read() == "old-ui"
        assert os.path.isdir(os.path.join(custom, "evidence"))
        assert os.path.isfile(os.path.join(custom, "projects", "U", "issues.db"))
        assert open(os.path.join(custom, "private.txt"), encoding="utf-8").read() == "KEEP-ME"
        assert not os.path.exists(os.path.join(default, "system.db"))

        before = _snap(dd.parent_dir())

        # 迁移后启动 / 写入来源：全部应落在 custom，父目录一个字节都不变
        runtime.rotate_logs_on_startup()
        gui._restart_log("custom-ui")
        main_mod._boot_log("custom-top")
        os.environ["BT_WEBVIEW2_LOG"] = "1"
        webview2._append_log("custom-webview2")
        os.environ.pop("BT_WEBVIEW2_LOG", None)
        frozen = _frozen_paths_custom(custom)
        for p in frozen.values():
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write("frozen\n")
        assert runtime.log_dir() == os.path.join(custom, "log")

        # 源码版重启等待器：内嵌路径跟随自定义目录，不再写死 LOCALAPPDATA
        launcher = gui._source_restart_launcher()
        assert repr(os.path.join(custom, "log", "restart.log")) in launcher
        assert repr(os.path.join(custom, "log", "restart_child.log")) in launcher
        assert "LOCALAPPDATA" not in launcher
        if os.name == "nt":
            spawned = subprocess.run(
                [sys.executable, "-c", launcher, ROOT, "999999",
                 sys.executable, "-c", "print('child-ok')"],
                cwd=ROOT, capture_output=True, text=True, timeout=20)
            assert spawned.returncode == 0, spawned.stderr
            assert "child-ok" in open(os.path.join(custom, "log", "restart_child.log"),
                                      encoding="utf-8").read()
            log_text = open(os.path.join(custom, "log", "restart.log"), encoding="utf-8").read()
            assert "spawned new instance" in log_text and "custom-ui" in log_text

        # CLI 读写（新进程）
        p = _cli(["--as", "alice", "ls"])
        assert p.returncode == 0, (p.returncode, p.stderr)
        p = _cli(["--as", "alice", "add", "迁移后新卡", "-p", "A"])
        assert p.returncode == 0, (p.returncode, p.stderr)
        assert "新卡" in _cli(["--as", "alice", "ls", "-p", "A", "--all"]).stdout

        # HTTP 服务启动（新进程）
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        srv = subprocess.Popen([sys.executable, os.path.join(ROOT, "main.py"), "serve",
                                "--port", str(port)], cwd=ROOT, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            health = None
            for _ in range(100):
                try:
                    with urllib.request.urlopen(
                            "http://127.0.0.1:%d/api/health" % port, timeout=1) as r:
                        health = json.loads(r.read().decode("utf-8"))
                    break
                except Exception:                  # noqa: BLE001
                    time.sleep(0.1)
            assert health and os.path.normcase(health["data_dir"]) == os.path.normcase(
                os.path.abspath(custom)), health
        finally:
            srv.terminate()
            try:
                srv.wait(5)
            except Exception:                      # noqa: BLE001
                srv.kill()

        # 父目录：只有指针未被改动，没有新文件
        assert _snap(dd.parent_dir()) == before, _snap(dd.parent_dir())
        # 新写入都在自定义数据目录
        assert os.path.isfile(os.path.join(custom, "system.db"))
        assert os.path.isfile(os.path.join(custom, "log", "ui.log"))
        assert os.path.isfile(os.path.join(custom, "log", "backend.log"))
        assert os.path.isfile(os.path.join(custom, "log", "webview2.log"))
        assert "custom-ui" in open(os.path.join(custom, "log", "restart.log"),
                                   encoding="utf-8").read()


# ---------- 2b. 旧布局数据目录（%LOCALAPPDATA%\BugTavern）：只迁软件数据，未知文件原位保留 ----------
def test_legacy_layout_source_keeps_unknown_files():
    from adapters import data_dir as dd
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from adapters.multi_store import MultiStore
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    with _isolated() as root:
        legacy = dd.legacy_default_data_dir()
        os.makedirs(os.path.join(legacy, "logs"), exist_ok=True)
        with open(os.path.join(legacy, "logs", "ui.log"), "w", encoding="utf-8") as f:
            f.write("old-ui")
        with open(os.path.join(legacy, "private.txt"), "w", encoding="utf-8") as f:
            f.write("KEEP")
        os.makedirs(os.path.join(legacy, "projects", "U"), exist_ok=True)
        unreg = os.path.join(legacy, "projects", "U", "issues.db")
        with open(unreg, "w", encoding="utf-8") as f:
            f.write("not-touched")
        # 造一个旧版默认目录（system.db + 已登记内部仓库）
        os.environ["BT_DATA_DIR"] = legacy
        try:
            us = UserSettings()
            us.save(user_name="alice")
            ms = MultiStore(Workspaces(), settings=us)
            ms.add_project(Project(code="A", name="A"),
                           db_path=os.path.join(legacy, "projects", "A"), creator="alice")
            ItemBoard(ms, lambda: "2026-12-26T10:00:00").create(
                "A", "旧卡", actor="alice", owner="alice")
            ms.clear_cache()
            gc.collect()
        finally:
            os.environ.pop("BT_DATA_DIR", None)
        assert dd.data_dir_info()["mode"] == "legacy"
        assert dd.resolve_data_dir() == legacy

        parent = os.path.join(root, "newplace")
        target = dd.resolve_target_dir(parent)
        res = dd.migrate_data_dir(parent)
        assert res["ok"] is True and res["managed_folder"] is False, res
        assert res["to"] == target and os.path.basename(target) == "BugTavern_System"
        assert os.path.isfile(os.path.join(target, "system.db"))
        assert os.path.isfile(os.path.join(target, "projects", "A", "issues.db"))
        # 旧布局未知文件 / 未登记库原位保留；程序日志迁入目标 log/
        assert open(os.path.join(legacy, "private.txt"), encoding="utf-8").read() == "KEEP"
        assert open(os.path.join(target, "log", "ui.log"), encoding="utf-8").read() == "old-ui"
        assert not os.path.exists(os.path.join(legacy, "logs"))
        assert os.path.isfile(unreg)
        assert not os.path.exists(os.path.join(legacy, "system.db"))
        assert dd.resolve_data_dir() == target
        assert dd.data_dir_info()["mode"] == "custom"


# ---------- 3. 恢复默认：删指针，日志回到默认位置 ----------
def test_restore_default_removes_pointer_and_logs_return():
    from adapters import data_dir as dd, runtime, gui

    with _isolated() as root:
        default = _seed_default()
        parent = os.path.join(root, "custom_data")
        custom = dd.resolve_target_dir(parent)
        res = dd.migrate_data_dir(parent, close_cb=lambda: None)
        assert res["ok"] is True and res["to"] == custom
        gui._restart_log("在自定义目录")
        assert "在自定义目录" in open(os.path.join(custom, "log", "restart.log"),
                                      encoding="utf-8").read()

        res2 = dd.restore_default(close_cb=lambda: None)
        assert res2["ok"] is True and res2["restored_default"] is True, res2
        ptr2 = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr2["data_dir"]) == os.path.normcase(default)
        assert sorted(os.listdir(dd.parent_dir())) == ["BugTavern_System", "location.json"]
        assert not os.path.exists(custom), "整体迁移成功后源 BugTavern_System 文件夹已清理"
        assert "在自定义目录" in open(os.path.join(default, "log", "restart.log"),
                                      encoding="utf-8").read(), "自定义目录的 log 随文件夹整体迁回"
        assert runtime.user_dir() == default
        assert os.path.isfile(os.path.join(default, "system.db"))
        # 恢复后新日志写回默认位置，不再动旧自定义位置
        parent_before = _snap(parent)
        gui._restart_log("恢复默认后")
        assert "恢复默认后" in open(os.path.join(default, "log", "restart.log"),
                                   encoding="utf-8").read()
        assert _snap(parent) == parent_before
        assert os.path.isfile(os.path.join(default, "projects", "A", "issues.db"))


# ---------- 4. 路径失效：日志回落、错误明确、可恢复 ----------
def test_invalid_location_path_falls_back_and_recovers():
    from adapters import data_dir as dd, runtime, gui
    import main as main_mod

    with _isolated() as root:
        default = dd.default_data_dir()
        # 1) 指针指向不可用路径（父路径是文件）
        blocked = os.path.join(root, "blocked_file")
        with open(blocked, "w", encoding="utf-8") as f:
            f.write("x")
        bad = os.path.join(blocked, "bt")
        dd.write_location(bad)
        assert dd.resolve_data_dir() == os.path.abspath(bad)      # 解析说明不变
        try:
            dd.ensure_data_dir()
        except ValueError as e:
            assert "数据目录不可用" in str(e), e
        else:
            raise AssertionError("不可用数据目录应给明确错误")
        # 日志回落到默认位置，不崩、不往坏路径写
        assert runtime.user_dir() == default
        assert runtime.log_dir() == os.path.join(default, "log")
        gui._restart_log("失效回落")
        main_mod._boot_log("失效-top")
        text = open(os.path.join(default, "log", "restart.log"), encoding="utf-8").read()
        assert "失效回落" in text and "[main] 失效-top" in text
        assert not os.path.exists(bad)
        # --help 导入期不崩；数据命令给明确错误而不是裸 traceback
        hp = _cli(["--help"])
        assert hp.returncode == 0, (hp.returncode, hp.stderr)
        p = _cli(["ls"])
        assert p.returncode != 0
        assert "数据目录不可用" in p.stderr and "Traceback" not in p.stderr, p.stderr

        # 2) location.json 坏了 → 回落默认位置（兼容旧说明）
        with open(dd.location_file(), "w", encoding="utf-8") as f:
            f.write("{bad json")
        assert dd.resolve_data_dir() == default
        assert runtime.user_dir() == default
        assert dd.data_dir_info()["mode"] == "default"

        # 3) 恢复：指向新的可用目录 / 回默认
        good = os.path.join(root, "good_custom")
        os.makedirs(good)
        dd.write_location(good)
        assert runtime.user_dir() == os.path.abspath(good)
        assert runtime.log_dir() == os.path.join(good, "log")
        default_before = _snap(default)
        gui._restart_log("恢复后")
        assert "恢复后" in open(os.path.join(good, "log", "restart.log"), encoding="utf-8").read()
        assert _snap(default) == default_before
        dd.write_location(default)
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)
        assert runtime.user_dir() == default


# ---------- 5. BT_DATA_DIR：日志跟环境变量目录，默认位置完全不产生文件 ----------
def test_bt_data_dir_logs_follow_env_dir_and_default_stays_clean():
    from adapters import data_dir as dd, runtime, gui
    from adapters.user_settings import UserSettings
    import main as main_mod

    with _isolated(data_dir=True) as root:
        env_dir = os.path.abspath(os.environ["BT_DATA_DIR"])
        default = dd.default_data_dir()
        UserSettings().save(user_name="alice")
        assert runtime.user_dir() == env_dir
        assert runtime.log_dir() == os.path.join(env_dir, "log")
        gui._restart_log("env-ui")
        main_mod._boot_log("env-top")
        assert "env-ui" in open(os.path.join(env_dir, "log", "restart.log"),
                                encoding="utf-8").read()
        _frozen_paths_custom(env_dir)
        p = _cli(["ls"])
        assert p.returncode == 0, (p.returncode, p.stderr)
        assert not os.path.exists(default) or not os.listdir(default), os.listdir(default)


# ---------- 6. 可创建的新目录（BT_DATA_DIR / location.json）：首启日志也写新目录，不碰默认位置 ----------
def test_bt_data_dir_creatable_new_dir_does_not_touch_default():
    from adapters import runtime, gui
    import main as main_mod

    with _isolated() as root:
        default = runtime._default_user_dir()
        env_dir = os.path.join(root, "fresh_data")      # 尚不存在，但父目录可写
        os.environ["BT_DATA_DIR"] = env_dir
        assert not os.path.exists(env_dir)
        # 首启在 ensure_data_dir 之前调用 _boot_log：也应落到可创建的新数据目录
        main_mod._boot_log("新目录-top")
        gui._restart_log("新目录-ui")
        assert os.path.isdir(env_dir), "可创建的新数据目录应由启动路径建出"
        assert os.path.normcase(runtime.user_dir()) == os.path.normcase(env_dir)
        assert runtime.log_dir() == os.path.join(env_dir, "log")
        text = open(os.path.join(env_dir, "log", "restart.log"), encoding="utf-8").read()
        assert "[main] 新目录-top" in text and "新目录-ui" in text
        assert not os.path.exists(default) or not os.listdir(default), \
            "默认位置不该产生文件：%r" % (os.listdir(default) if os.path.exists(default) else None)
        _frozen_paths_custom(env_dir)


def test_location_json_creatable_new_dir_does_not_touch_default():
    from adapters import data_dir as dd, runtime, gui
    import main as main_mod

    with _isolated() as root:
        default = dd.default_data_dir()
        new_dir = os.path.join(root, "fresh_custom")    # 尚不存在，但父目录可写
        dd.write_location(new_dir)
        before = _snap(default)                         # 只有 location.json
        assert not os.path.exists(new_dir)
        main_mod._boot_log("location-top")
        gui._restart_log("location-ui")
        assert os.path.isdir(new_dir), "可创建的新自定义目录应由启动路径建出"
        assert os.path.normcase(runtime.user_dir()) == os.path.normcase(os.path.abspath(new_dir))
        text = open(os.path.join(new_dir, "log", "restart.log"), encoding="utf-8").read()
        assert "[main] location-top" in text and "location-ui" in text
        assert _snap(default) == before, "默认位置不该多写 restart.log"
        _frozen_paths_custom(new_dir)


# ---------- 7. logs 被普通文件占用：留在有效数据目录内，不回落默认位置 ----------
def test_logs_occupied_by_file_stays_in_active_dir():
    from adapters import runtime, gui, webview2

    with _isolated(data_dir=True) as root:
        env_dir = os.path.abspath(os.environ["BT_DATA_DIR"])
        default = runtime._default_user_dir()
        logs_file = os.path.join(env_dir, "log")
        with open(logs_file, "w", encoding="utf-8") as f:
            f.write("occupied-by-file")
        os.environ["BT_WEBVIEW2_LOG"] = "1"
        logd = runtime.log_dir()
        assert os.path.normcase(os.path.abspath(logd)).startswith(
            os.path.normcase(env_dir) + os.sep) or os.path.normcase(
                os.path.abspath(logd)) == os.path.normcase(env_dir), \
            "logs 被占用时也必须留在有效数据目录内：%s" % logd
        webview2._append_log("占用测试")
        os.environ.pop("BT_WEBVIEW2_LOG", None)
        gui._restart_log("占用重启日志")
        frozen = _frozen_paths_custom(env_dir)
        for key, p in frozen.items():
            assert os.path.normcase(os.path.abspath(p)).startswith(
                os.path.normcase(env_dir) + os.sep), (key, p)
            os.makedirs(os.path.dirname(p), exist_ok=True)
        assert open(logs_file, encoding="utf-8").read() == "occupied-by-file", "占用文件不能被改"
        assert not os.path.exists(default) or not os.listdir(default), \
            "有效自定义目录下不得回落默认位置写 logs：%r" % (
                os.listdir(default) if os.path.exists(default) else None)
        # log 被普通文件占用：重启日志留在有效数据目录根下
        assert "占用重启日志" in open(os.path.join(env_dir, "restart.log"),
                                      encoding="utf-8").read()

    with _isolated() as root:
        # location.json 指向有效自定义目录、其中 logs 同样是文件
        from adapters import data_dir as dd
        default = dd.default_data_dir()
        custom = os.path.join(root, "custom")
        os.makedirs(custom)
        with open(os.path.join(custom, "log"), "w", encoding="utf-8") as f:
            f.write("file")
        dd.write_location(custom)
        before = _snap(default)
        logd = runtime.log_dir()
        assert os.path.normcase(os.path.abspath(logd)).startswith(
            os.path.normcase(os.path.abspath(custom)) + os.sep) or os.path.normcase(
                os.path.abspath(logd)) == os.path.normcase(os.path.abspath(custom)), logd
        os.environ["BT_WEBVIEW2_LOG"] = "1"
        webview2._append_log("location-占用")
        os.environ.pop("BT_WEBVIEW2_LOG", None)
        _frozen_paths_custom(custom)
        assert _snap(default) == before


# ---------- 8. BT_DATA_DIR 不可用：回落默认位置并给明确错误，恢复后重新跟随 ----------
def test_bt_data_dir_invalid_falls_back_and_recovers():
    from adapters import data_dir as dd, runtime, gui
    import main as main_mod

    with _isolated() as root:
        default = runtime._default_user_dir()
        blocked = os.path.join(root, "blocked_file")
        with open(blocked, "w", encoding="utf-8") as f:
            f.write("x")
        bad = os.path.join(blocked, "data")
        os.environ["BT_DATA_DIR"] = bad
        main_mod._boot_log("env失效-top")
        gui._restart_log("env失效-ui")
        assert runtime.user_dir() == default
        assert not os.path.exists(bad)
        text = open(os.path.join(default, "log", "restart.log"), encoding="utf-8").read()
        assert "[main] env失效-top" in text and "env失效-ui" in text
        try:
            dd.ensure_data_dir()
        except ValueError as e:
            assert "数据目录不可用" in str(e), e
        else:
            raise AssertionError("不可用 BT_DATA_DIR 应给明确错误")
        hp = _cli(["--help"])
        assert hp.returncode == 0, (hp.returncode, hp.stderr)
        p = _cli(["ls"])
        assert p.returncode != 0 and "数据目录不可用" in p.stderr and "Traceback" not in p.stderr

        # 恢复：换成可创建的新目录 → 日志回新目录，默认位置不再增长
        good = os.path.join(root, "recovered_data")
        os.environ["BT_DATA_DIR"] = good
        default_before = _snap(default)
        gui._restart_log("env恢复后")
        assert "env恢复后" in open(os.path.join(good, "log", "restart.log"),
                                   encoding="utf-8").read()
        assert _snap(default) == default_before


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
