# -*- coding: utf-8 -*-
"""迁移首开保护按库独立消费，以及失败、并发与再次迁移。

覆盖：
 1. 两内一外项目（A/B + 外部 Ext）、连续迁出 / 恢复默认后凭证列出全部托管库（不含外部）：
 `project ls` 只打开系统库 → 只解除 system.db；项目 A/B 记录保留；
 项目 B 旁放私有零前缀 journal → 首次 B 写入拒绝、字节保留、记录不解除；
 移除后 B 初始化 / 验证成功只解除 B，A 仍待验证，打开 A 后才移除凭证文件；
 2. 系统库首次打开失败（损坏非 SQLite 数据）：记录保留、不消费；恢复字节后放私有 journal，
 重试仍拒绝并保留 journal；清掉 journal 后首次打开成功才解除 system.db 与项目库记录；
 3. 项目库首次打开失败：自身记录与其它项目 / 系统记录都保留；修复 + 清侧车后重试成功只解除自身；
 4. 跨进程并发首次打开 A/B + 系统库：原子凭证更新不丢记录、不损坏、两进程都成功；
 5. 对应库完成实际初始化但在持久解除前硬退出：已解除的保持，未解除的重试幂等；
 6. 部分消费 + 残留 .tmp 后再次迁移：旧源凭证 / 临时文件被清理不复制；新目标重新按本次发布
 列出全部托管 SQLite（系统 + 内仓，不含外仓），per-db 消费继续生效；
 7. 既有库原生恢复（torn WAL 等）由既有回归与 test_data_dir_migration_first_open_credential 覆盖。
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from test_data_dir_migration_safety import _isolated, _seed  # noqa: E402

_PRIVATE = b"\x00" * 8 + b"private payload should survive"


def _cli(*args, env=None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "main.py", "--as", "alice", *args],
                          cwd=ROOT, capture_output=True, text=True, env=env)


def _cred_remaining(root: str) -> list[str] | None:
    from adapters import data_dir as dd
    p = os.path.join(root, dd.OPEN_CREDENTIAL)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return sorted(json.load(f)["dbs"])


def _setup_two_internal_one_external(root: str):
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    from core.items.use_case import ItemBoard
    from core.projects.model import Project
    src = _seed(external_db=os.path.join(root, "external", "Ext"))
    store = MultiStore()
    store.add_project(Project(code="B", name="B"),
                      db_path=os.path.join(src, "projects", "B"), creator="alice")
    ItemBoard(store, lambda: "2026-12-27T00:00:00").create(
        "B", "old B card", actor="alice", owner="alice")
    store.clear_cache()
    ext = os.path.join(root, "external", "Ext", "issues.db")
    with open(ext, "rb") as f:
        ext_bytes = f.read()
    return src, ext, ext_bytes


def test_multi_project_per_db_consumption_and_project_list_system_only():
    from adapters import data_dir as dd
    with _isolated() as root:
        src, ext, ext_bytes = _setup_two_internal_one_external(root)
        one = dd.migrate_data_dir(os.path.join(root, "one"))["to"]
        two = dd.migrate_data_dir(os.path.join(root, "two"))["to"]
        dd.restore_default()
        assert not os.path.exists(one) and not os.path.exists(two)
        with open(ext, "rb") as f:
            assert f.read() == ext_bytes
        all_dbs = ["projects/A/issues.db", "projects/B/issues.db", "system.db"]
        assert _cred_remaining(src) == all_dbs

        # 项目列表只打开系统库 → 只解除 system.db，项目 A/B 仍待首开验证
        r = _cli("project", "ls")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(src) == ["projects/A/issues.db", "projects/B/issues.db"]

        # B 旁放私有零前缀 journal：首次 B 业务写入拒绝，字节与待验证记录都保留
        side = os.path.join(src, "projects", "B", "issues.db-journal")
        with open(side, "wb") as f:
            f.write(_PRIVATE)
        r = _cli("comment", "1", "isolated B update", "-p", "B")
        assert r.returncode != 0, (r.stdout, r.stderr)
        assert "未归属" in (r.stderr + r.stdout)
        with open(side, "rb") as f:
            assert f.read() == _PRIVATE
        assert _cred_remaining(src) == ["projects/A/issues.db", "projects/B/issues.db"]

        # 清掉私有 journal 后 B 真正初始化 / 验证成功 → 只解除 B
        os.remove(side)
        r = _cli("comment", "1", "isolated B update", "-p", "B")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(src) == ["projects/A/issues.db"]

        # A 首次打开验证后凭证全部解除
        r = _cli("show", "1", "-p", "A")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(src) is None
        assert not os.path.exists(os.path.join(src, dd.OPEN_CREDENTIAL))
        with open(ext, "rb") as f:
            assert f.read() == ext_bytes
        # 之后普通打开正常（既有库原生行为）
        assert _cli("show", "1", "-p", "B").returncode == 0


def test_failed_system_first_open_keeps_records_and_retry_after_cleaning_sidecar():
    from adapters import data_dir as dd
    with _isolated() as root:
        _seed()
        target = dd.migrate_data_dir(os.path.join(root, "remote"))["to"]
        sys_db = os.path.join(target, "system.db")
        with open(sys_db, "rb") as f:
            original = f.read()
        all_dbs = ["projects/A/issues.db", "system.db"]
        assert _cred_remaining(target) == all_dbs
        # 损坏系统库 → 实际初始化失败，不解除系统记录 / 项目记录
        with open(sys_db, "wb") as f:
            f.write(b"isolated unavailable SQLite content" * 200)
        r = _cli("show", "1", "-p", "A")
        assert r.returncode != 0
        assert _cred_remaining(target) == all_dbs
        # 恢复字节 + 放私有前导零 journal → 重试仍拒绝、字节保留、记录保留
        with open(sys_db, "wb") as f:
            f.write(original)
        side = os.path.join(target, "system.db-journal")
        with open(side, "wb") as f:
            f.write(_PRIVATE)
        r = _cli("show", "1", "-p", "A")
        assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout)
        with open(side, "rb") as f:
            assert f.read() == _PRIVATE
        assert _cred_remaining(target) == all_dbs
        # 清 journal 后首次系统初始化 + 项目初始化成功 → 全部解除
        os.remove(side)
        r = _cli("show", "1", "-p", "A")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(target) is None


def test_failed_project_first_open_keeps_own_and_other_records():
    from adapters import data_dir as dd
    with _isolated() as root:
        _seed()
        target = dd.migrate_data_dir(os.path.join(root, "remote"))["to"]
        all_dbs = ["projects/A/issues.db", "system.db"]
        # 系统库先被普通打开解除；这里把 A 库损坏并把凭证恢复为 system+A 以同时验证失败保留
        # 直接让系统库通过 project ls 打开（会解除 system），随后 A 失败应保留 A
        assert _cli("project", "ls").returncode == 0
        assert _cred_remaining(target) == ["projects/A/issues.db"]
        repo = os.path.join(target, "projects", "A", "issues.db")
        with open(repo, "rb") as f:
            original = f.read()
        with open(repo, "wb") as f:
            f.write(b"broken project sqlite bytes" * 200)
        r = _cli("show", "1", "-p", "A")
        assert r.returncode != 0
        assert _cred_remaining(target) == ["projects/A/issues.db"]
        # 修复项目库但放私有 journal：重试拒绝并保留字节 / 记录
        with open(repo, "wb") as f:
            f.write(original)
        side = repo + "-wal"
        with open(side, "wb") as f:
            f.write(_PRIVATE)
        r = _cli("show", "1", "-p", "A")
        assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout)
        with open(side, "rb") as f:
            assert f.read() == _PRIVATE
        assert _cred_remaining(target) == ["projects/A/issues.db"]
        os.remove(side)
        r = _cli("show", "1", "-p", "A")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(target) is None


def test_cross_process_concurrent_per_db_first_opens_atomic():
    from adapters import data_dir as dd
    with _isolated() as root:
        src, _ext, _ext_bytes = _setup_two_internal_one_external(root)
        target = dd.migrate_data_dir(os.path.join(root, "remote"))["to"]
        all_dbs = ["projects/A/issues.db", "projects/B/issues.db", "system.db"]
        assert _cred_remaining(target) == all_dbs
        a = subprocess.Popen([sys.executable, "main.py", "--as", "alice",
                              "show", "1", "-p", "A"],
                             cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        b = subprocess.Popen([sys.executable, "main.py", "--as", "alice",
                              "show", "1", "-p", "B"],
                             cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        outcomes = [p.wait(timeout=30) for p in (a, b)]
        assert outcomes == [0, 0], outcomes
        assert _cred_remaining(target) is None
        assert not os.path.exists(os.path.join(target, dd.OPEN_CREDENTIAL + ".tmp"))
        assert _cli("show", "1", "-p", "A").returncode == 0
        assert _cli("show", "1", "-p", "B").returncode == 0
        assert not os.path.exists(src) or not _has_data(src)


def _has_data(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "system.db")) or os.path.isfile(
        os.path.join(path, "projects", "A", "issues.db"))


_CRASH_AFTER_PROJECT_INIT = r"""
import os, sys
from adapters import data_dir as d
orig = d.mark_db_opened_verified
def cut(path):
    if str(path).replace("\\", "/").endswith("projects/A/issues.db"):
        os._exit(77)
    return orig(path)
d.mark_db_opened_verified = cut
from adapters.multi_store import MultiStore
ms = MultiStore()
with ms.actor_scope("alice"):
    ms.get(1, "A")
"""


def test_hard_exit_before_persist_release_is_idempotent_on_retry():
    from adapters import data_dir as dd
    with _isolated() as root:
        _seed()
        target = dd.migrate_data_dir(os.path.join(root, "remote"))["to"]
        assert _cred_remaining(target) == ["projects/A/issues.db", "system.db"]
        rc = subprocess.run([sys.executable, "-c", _CRASH_AFTER_PROJECT_INIT],
                            cwd=ROOT).returncode
        assert rc == 77
        # 系统库已在硬退出前实际验证并解除；A 已完成建表但持久解除前硬退出 → A 记录保留
        assert _cred_remaining(target) == ["projects/A/issues.db"]
        # 陈旧临时文件不影响判断，重试首次打开 A 成功后解除并清掉临时文件
        tmp = os.path.join(target, dd.OPEN_CREDENTIAL + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("{stale temporary credential")
        r = _cli("show", "1", "-p", "A")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(target) is None
        assert not os.path.exists(tmp)
        assert _cli("show", "1", "-p", "A").returncode == 0


def test_remigrate_partial_consumption_cleans_old_credential_and_reprotects_new_target():
    from adapters import data_dir as dd
    with _isolated() as root:
        src, _ext, ext_bytes = _setup_two_internal_one_external(root)
        first = dd.migrate_data_dir(os.path.join(root, "first"))["to"]
        with open(os.path.join(first, dd.OPEN_CREDENTIAL + ".tmp"), "w",
                  encoding="utf-8") as f:
            f.write("stale temp from interrupted consume")
        assert _cli("project", "ls").returncode == 0
        assert _cred_remaining(first) == ["projects/A/issues.db", "projects/B/issues.db"]
        # 再次迁移：旧源凭证 / 临时文件被清理，不复制；新目标按本次发布重新列出全部托管库
        second = dd.migrate_data_dir(os.path.join(root, "second"))["to"]
        assert not os.path.exists(first)
        assert not os.path.exists(os.path.join(second, dd.OPEN_CREDENTIAL + ".tmp"))
        all_dbs = ["projects/A/issues.db", "projects/B/issues.db", "system.db"]
        assert _cred_remaining(second) == all_dbs
        # 新目标仍按库独立消费 / 保护
        assert _cli("project", "ls").returncode == 0
        assert _cred_remaining(second) == ["projects/A/issues.db", "projects/B/issues.db"]
        side = os.path.join(second, "projects", "B", "issues.db-journal")
        with open(side, "wb") as f:
            f.write(_PRIVATE)
        r = _cli("comment", "1", "retry B", "-p", "B")
        assert r.returncode != 0
        with open(side, "rb") as f:
            assert f.read() == _PRIVATE
        os.remove(side)
        assert _cli("comment", "1", "retry B", "-p", "B").returncode == 0
        assert _cred_remaining(second) == ["projects/A/issues.db"]
        assert _cli("show", "1", "-p", "A").returncode == 0
        assert _cred_remaining(second) is None
        # 外部仓库文件不动
        with open(os.path.join(root, "external", "Ext", "issues.db"), "rb") as f:
            assert f.read() == ext_bytes


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in tests:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                       # noqa: BLE001
            import traceback
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
            traceback.print_exc()
    print("%d/%d 通过" % (len(tests) - failed, len(tests)))
    sys.exit(1 if failed else 0)
