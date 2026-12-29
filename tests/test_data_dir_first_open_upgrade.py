# -*- coding: utf-8 -*-
"""真实 CLI 首次打开旧布局时的自动升级与日志归并。

 1. 真实 CLI 首开两种旧布局：入口先升级再拿数据目录锁（同线程目录锁重入兜底），
 单进程和并发启动都能迁入新默认并由后到进程读取同一已迁移目录；
 2. 历史日志统一归入 log/：上一默认目录根与 logs/ 的日志、Windows 大小写同名日志
 保留两份不覆盖；故障回滚后重试成功、再次升级幂等；
 3. 只有旧 workspaces.json（无 system.db）时，JSON 登记的内部库与附件随迁并改写
 登记路径，外部路径、未登记库与未知文件原位保留。

全部隔离临时目录 + 合成数据，不碰真实配置 / 台账。
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from test_data_dir_default_layout import _isolated, _write, _read, _seed, _assert_pointer  # noqa: E402


def _child_env():
    e = {k: v for k, v in os.environ.items() if not k.startswith("BT_")}
    if os.environ.get("BT_REPOSITORY_ROOT"):
        e["BT_REPOSITORY_ROOT"] = os.environ["BT_REPOSITORY_ROOT"]
    return e


def _cli(env=None, *args, timeout=60):
    e = _child_env()
    if env:
        e.update(env)
    return subprocess.run([sys.executable, os.path.join(ROOT, "main.py"), *map(str, args)],
                          cwd=ROOT, env=e, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def test_real_cli_first_open_previous_and_legacy_layouts_parallel():
    from adapters import data_dir as dd

    for layout in ("previous", "legacy"):
        # 单进程真实 CLI
        with _isolated():
            src = dd.previous_default_data_dir() if layout == "previous" \
                else dd.legacy_default_data_dir()
            _seed(src)
            default = dd.default_data_dir()
            t0 = time.monotonic()
            p = _cli(None, "show", "1", "-p", "A")
            elapsed = time.monotonic() - t0
            assert p.returncode == 0 and "初始卡" in p.stdout, (p.returncode, p.stdout, p.stderr)
            assert elapsed < 30.0, "真实 CLI 首开不应等待锁超时：%.1fs" % elapsed
            assert os.path.isfile(os.path.join(default, "system.db"))
            assert dd.resolve_data_dir() == default
            _assert_pointer(dd, default)
            if layout == "previous":
                assert not os.path.exists(src), "上一默认文件夹应整体迁走"

        # 并发真实 CLI：全部读同一已迁移目录，不再有后到进程报忙
        with _isolated():
            src = dd.previous_default_data_dir() if layout == "previous" \
                else dd.legacy_default_data_dir()
            _seed(src)
            default = dd.default_data_dir()
            procs = [subprocess.Popen(
                [sys.executable, os.path.join(ROOT, "main.py"), "show", "1", "-p", "A"],
                cwd=ROOT, env=_child_env(),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace") for _ in range(6)]
            outs = [proc.communicate(timeout=60) for proc in procs]
            for proc, (out, err) in zip(procs, outs):
                assert proc.returncode == 0 and "初始卡" in out, (layout, proc.returncode, out, err)
            assert os.path.isfile(os.path.join(default, "system.db"))
            assert dd.resolve_data_dir() == default
            _assert_pointer(dd, default)
            if layout == "previous":
                assert not os.path.exists(src)


def test_managed_previous_logs_normalized_into_log():
    from adapters import data_dir as dd

    with _isolated():
        prev = dd.previous_default_data_dir()
        _seed(prev)
        _write(os.path.join(prev, "log", "restart.log"), "current restart")
        _write(os.path.join(prev, "restart.log"), "older root restart")
        _write(os.path.join(prev, "logs", "ui.log"), "older ui")
        res = dd.upgrade_default_layout()
        assert res["ok"] is True and res["upgraded"] is True
        default = dd.default_data_dir()
        assert not os.path.exists(prev)
        logs = {}
        for dp, _dn, fn in os.walk(default):
            for n in fn:
                if n.lower().endswith(".log") or ".log." in n.lower():
                    rel = os.path.relpath(os.path.join(dp, n), default)
                    assert rel.split(os.sep)[0] == "log", rel
                    logs[rel] = _read(os.path.join(dp, n))
        assert set(logs.values()) == {"current restart", "older root restart", "older ui"}, logs
        assert os.path.isfile(os.path.join(default, "log", "restart.log"))
        assert "current restart" in _read(os.path.join(default, "log", "restart.log"))


def test_windows_case_log_collision_preserved_rollback_retry_idempotent():
    from adapters import data_dir as dd

    with _isolated():
        parent = dd.legacy_default_data_dir()
        _seed(parent)
        a = os.path.join(parent, "log", "ui.log")
        b = os.path.join(parent, "logs", "UI.LOG")
        _write(a, "lower case log")
        _write(b, "upper case log")
        default = dd.default_data_dir()

        # 故障注入：提交前失败 → 源完整、目标回滚、不写指针
        orig = dd._verify_migration

        def boom(*args, **kw):
            raise RuntimeError("模拟日志冲突升级失败")

        dd._verify_migration = boom
        try:
            try:
                dd.upgrade_default_layout()
            except ValueError as e:
                assert "已回滚" in str(e), e
            else:
                raise AssertionError("故障应中止升级")
        finally:
            dd._verify_migration = orig
        assert _read(a) == "lower case log" and _read(b) == "upper case log"
        assert not os.path.exists(dd.location_file())
        assert not os.path.exists(default) or not os.listdir(default)

        # 重试成功：两份都归入 log/，Windows 大小写不覆盖
        res = dd.upgrade_default_layout()
        assert res["ok"] is True and res["upgraded"] is True
        assert sorted(os.listdir(parent)) == ["BugTavern_System", "location.json"]
        logdir = os.path.join(default, "log")
        got = {n: _read(os.path.join(logdir, n)) for n in os.listdir(logdir)}
        assert set(got.values()) == {"lower case log", "upper case log"}, got
        assert len(got) == 2
        assert not os.path.exists(a) and not os.path.exists(b)
        assert _read(os.path.join(logdir, "ui.log")) == "lower case log"

        # 幂等：再次升级不改动，不产生重复副本
        again = dd.upgrade_default_layout()
        assert again["ok"] is True and again["upgraded"] is False
        assert sorted(os.listdir(logdir)) == sorted(got.keys())


def test_legacy_json_registered_internal_repo_and_attachment_move():
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces

    with _isolated() as root:
        parent = dd.legacy_default_data_dir()
        seed_dir = os.path.join(root, "seed")
        ext_dir = os.path.join(root, "external", "Outside")
        ext_db = os.path.join(ext_dir, "issues.db")
        _seed(seed_dir, external_db=ext_db)
        # 旧 JSON 登记：Inside 是旧的内部库，Ext 是外部库
        shutil.copytree(os.path.join(seed_dir, "projects"), os.path.join(parent, "projects"))
        new_inside_db_old = os.path.join(parent, "projects", "Inside", "issues.db")
        os.rename(os.path.join(parent, "projects", "A"), os.path.join(parent, "projects", "Inside"))
        _write(os.path.join(parent, "projects", "Inside", "attachments", "1", "note.txt"),
               "attachment fixture")
        # 直接按 seed 的 system.db 构造旧 workspaces.json 行（不依赖环境里的真实数据）
        sd = sqlite3.connect(os.path.join(seed_dir, "system.db"))
        try:
            raw_rows = sd.execute("SELECT code, name, db FROM projects").fetchall()
        finally:
            sd.close()
        projects = []
        for code, name, db in raw_rows:
            if code == "A":
                projects.append({"code": "Inside", "name": "Inside", "alias": "",
                                 "db": new_inside_db_old, "color": "", "repo": "",
                                 "agents_md": ""})
            else:
                row = {"code": code, "name": name, "alias": "", "db": db, "color": "",
                       "repo": "", "agents_md": ""}
                if code == "Ext":
                    row["db"] = ext_db
                projects.append(row)
        _write(os.path.join(parent, "workspaces.json"),
               json.dumps({"version": 2, "projects": projects, "removed": []},
                          ensure_ascii=False, indent=2))
        _write(os.path.join(parent, "settings.json"),
               json.dumps({"user_name": "alice"}, ensure_ascii=False))
        # 未登记库 / 未知文件原位保留；外部库内容不变
        unreg = os.path.join(parent, "projects", "Unregistered", "issues.db")
        _write(unreg, "unregistered-not-bugtavern")
        _write(os.path.join(parent, "unknown.txt"), "keep me")
        with open(ext_db, "rb") as f:
            ext_before = f.read()

        # 先注入一次提交前失败：JSON / 旧内部库 / 附件 / 外部库都原样保留，无指针、无半截目标
        default = dd.default_data_dir()
        orig = dd._verify_migration

        def boom(*args, **kw):
            raise RuntimeError("模拟旧 JSON 布局升级失败")

        dd._verify_migration = boom
        try:
            try:
                dd.upgrade_default_layout()
            except ValueError as e:
                assert "已回滚" in str(e), e
            else:
                raise AssertionError("故障应中止升级")
        finally:
            dd._verify_migration = orig
        with open(os.path.join(parent, "workspaces.json"), encoding="utf-8") as f:
            assert json.load(f)["projects"]
        assert os.path.isfile(new_inside_db_old)
        assert _read(os.path.join(parent, "projects", "Inside", "attachments", "1", "note.txt")) \
            == "attachment fixture"
        assert _read(unreg) == "unregistered-not-bugtavern"
        assert not os.path.exists(dd.location_file())
        assert not os.path.exists(default) or not os.listdir(default)

        default = dd.ensure_data_dir()          # 触发自动升级 + SystemDB 首开导入
        # 系统库从改写后的 workspaces.json 建立；内部库指向新数据目录
        ws = Workspaces()
        loaded = {r["code"]: r["db"] for r in ws.load()}
        expected_inside = os.path.join(default, "projects", "Inside", "issues.db")
        assert os.path.normcase(loaded["Inside"]) == os.path.normcase(expected_inside), loaded
        assert os.path.normcase(loaded["Ext"]) == os.path.normcase(os.path.abspath(ext_db))
        assert os.path.isfile(expected_inside)
        assert _read(os.path.join(default, "projects", "Inside", "attachments", "1", "note.txt")) \
            == "attachment fixture"
        assert not os.path.exists(os.path.join(parent, "projects", "Inside"))
        assert not os.path.exists(os.path.join(parent, "system.db"))
        assert not os.path.exists(os.path.join(parent, "workspaces.json"))
        assert _read(unreg) == "unregistered-not-bugtavern"
        assert _read(os.path.join(parent, "unknown.txt")) == "keep me"
        with open(ext_db, "rb") as f:
            assert f.read() == ext_before
        assert sorted(os.listdir(parent)) == ["BugTavern_System", "location.json",
                                              "projects", "unknown.txt"]
        # 卡片与历史可读
        ms = MultiStore()
        try:
            with ms.actor_scope("alice"):
                assert ms.get(1, "Inside").title == "初始卡"
        finally:
            ms.clear_cache()
        assert UserSettings().load()["user_name"] == "alice"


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
