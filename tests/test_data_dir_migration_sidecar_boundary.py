# -*- coding: utf-8 -*-
"""发布、指针切换与首次业务打开全边界的侧车保护。

跨进程注入（独立 Python 子进程在目标目录写入同名私有 -wal / -shm / -journal）：
 1. change（默认 → 自定义）在 switching 标记写入时 / 切指针前 / 切指针后注入：
 迁移判冲突失败、回退指针并回滚本次目标文件；私有侧车字节保持；读原库成功；
 移除外来侧车后重试迁移成功；
 2. restore（自定义 → 默认）同样三个时点注入：保留原自定义库可读，重试恢复默认成功；
 3. 迁移成功返回后再注入、首次业务打开（新进程 CLI 读卡）：打开路径拒绝并原样保留
 侧车字节，移除外来侧车后打开成功；项目库侧车同样受保护；
 4. 合法 SQLite 热日志（真实 killed 写事务留下的 magic 日志）与活跃 WAL（独立进程
 持有 WAL 连接期间读卡）仍正常打开 / 恢复，不被守卫误拒。

全部隔离临时目录 + 合成数据，不碰真实数据 / 服务。
"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from test_data_dir_migration_safety import _isolated, _seed, _write  # noqa: E402

_WRITER = (
    "import pathlib, sys\n"
    "p = pathlib.Path(sys.argv[1])\n"
    "for s in ('wal', 'shm', 'journal'):\n"
    "    (p / ('system.db-' + s)).write_text('foreign:' + s)\n"
)


def _fresh() -> tuple[str, bool, str]:
    code = ("from adapters import data_dir as d; from pathlib import Path; import json; "
            "p=Path(d.resolve_data_dir()); "
            "print(json.dumps([str(p),(p/'system.db').is_file(),d.data_dir_info()['mode']]))")
    out = subprocess.check_output([sys.executable, "-c", code], cwd=ROOT, text=True)
    p, hasdb, mode = json.loads(out)
    return p, hasdb, mode


def _card(project="A", item_id=1, actor="alice") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "main.py", "--as", actor, "show", str(item_id),
                           "-p", project], cwd=ROOT, capture_output=True, text=True)


def _inject_foreign_sidecars(target: str) -> None:
    r = subprocess.run([sys.executable, "-c", _WRITER, target],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, (r.stdout, r.stderr)


def _sidecars(target: str) -> dict[str, bytes]:
    out = {}
    for s in ("wal", "shm", "journal"):
        p = os.path.join(target, "system.db-" + s)
        if os.path.isfile(p):
            with open(p, "rb") as f:
                out[s] = f.read()
    return out


def _has_sys(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "system.db"))


def _run_boundary_case(restore: bool, where: str) -> None:
    from adapters import data_dir as dd
    with _isolated() as root:
        src = _seed()
        target = os.path.join(root, "remote", "BugTavern_System")
        if restore:
            custom = dd.migrate_data_dir(target)["to"]
            target, src = src, custom
        injected: list[str] = []
        orig_marker = dd._write_marker
        orig_pointer = dd.write_location

        def marker_hook(root_dir, data):
            orig_marker(root_dir, data)
            if data.get("phase") == "switching" and not injected:
                injected.append(where)
                _inject_foreign_sidecars(target)

        def pointer_hook(path):
            if where == "before_pointer" and not injected:
                injected.append(where)
                _inject_foreign_sidecars(target)
            result = orig_pointer(path)
            if where == "after_pointer" and not injected:
                injected.append(where)
                _inject_foreign_sidecars(target)
            return result

        patches = []
        if where == "switching_marker":
            patches.append(patch.object(dd, "_write_marker", marker_hook))
        else:
            patches.append(patch.object(dd, "write_location", pointer_hook))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            try:
                if restore:
                    dd.restore_default()
                else:
                    dd.migrate_data_dir(target)
            except ValueError as ex:
                msg = str(ex)
            else:
                raise AssertionError("未归属侧车应导致冲突失败")
        assert injected == [where]
        assert "侧车" in msg and "冲突" in msg, msg
        # 私有侧车字节原样保留
        assert _sidecars(target) == {s: ("foreign:" + s).encode("ascii")
                                     for s in ("wal", "shm", "journal")}
        # 仍解析 / 读取原库，读卡成功
        assert _fresh()[:2] == (src, True), (where, restore, _fresh(), src)
        assert _card().returncode == 0
        assert _has_sys(src)
        assert not _has_sys(target)
        # 清掉外来侧车后重试迁移成功
        for s in ("wal", "shm", "journal"):
            os.remove(os.path.join(target, "system.db-" + s))
        if restore:
            dd.restore_default()
        else:
            dd.migrate_data_dir(target)
        assert _fresh()[:2] == (target, True)
        assert _card().returncode == 0
        assert not _has_sys(src)
        assert not os.path.isfile(dd._marker_path(target))


def test_change_cross_process_sidecar_conflict_at_all_boundaries():
    for where in ("switching_marker", "before_pointer", "after_pointer"):
        _run_boundary_case(False, where)


def test_restore_cross_process_sidecar_conflict_at_all_boundaries():
    for where in ("switching_marker", "before_pointer", "after_pointer"):
        _run_boundary_case(True, where)


def test_first_open_rejects_foreign_sidecars_and_retries_after_removal():
    from adapters import data_dir as dd
    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        target = dd.resolve_target_dir(os.path.join(root, "remote"))
        dd.migrate_data_dir(target)
        _inject_foreign_sidecars(target)
        want = {s: ("foreign:" + s).encode("ascii") for s in ("wal", "shm", "journal")}
        assert _fresh()[:2] == (target, True)
        r = _card()
        assert r.returncode != 0, (r.returncode, r.stdout, r.stderr)
        assert "未归属" in (r.stderr + r.stdout) and "拒绝打开" in (r.stderr + r.stdout)
        assert _sidecars(target) == want, "首次业务打开必须保留私有侧车字节"
        assert _has_sys(target)
        for s in ("wal", "shm", "journal"):
            os.remove(os.path.join(target, "system.db-" + s))
        assert _card().returncode == 0
        assert _fresh()[:2] == (target, True)
        assert not _has_sys(default)


def test_first_open_guard_covers_project_repository_sidecars():
    from adapters import data_dir as dd
    with _isolated() as root:
        _seed()
        target = dd.resolve_target_dir(os.path.join(root, "remote"))
        dd.migrate_data_dir(target)
        repo_db = os.path.join(target, "projects", "A", "issues.db")
        sidecar = repo_db + "-wal"
        _write(sidecar, b"foreign-project-wal")
        r = _card()
        assert r.returncode != 0, (r.returncode, r.stdout, r.stderr)
        assert "未归属" in (r.stderr + r.stdout)
        with open(sidecar, "rb") as f:
            assert f.read() == b"foreign-project-wal"
        os.remove(sidecar)
        assert _card().returncode == 0


def test_first_open_allows_active_wal_connection_and_recovery():
    from adapters import data_dir as dd
    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        db = os.path.join(default, "system.db")
        child_code = (
            "import sqlite3, sys, time\n"
            "c = sqlite3.connect(sys.argv[1])\n"
            "c.execute('PRAGMA journal_mode=WAL')\n"
            "c.execute(\"INSERT OR REPLACE INTO settings(k, v) VALUES('wal_probe', '1')\")\n"
            "c.commit()\n"
            "c.execute('SELECT COUNT(*) FROM settings').fetchone()\n"
            "print('ready', flush=True)\n"
            "time.sleep(40)\n"
        )
        child = subprocess.Popen([sys.executable, "-c", child_code, db],
                                 cwd=ROOT, stdout=subprocess.PIPE, text=True)
        try:
            assert child.stdout.readline().strip() == "ready"
            assert os.path.isfile(db + "-wal") and os.path.isfile(db + "-shm")
            with open(db + "-wal", "rb") as f:
                assert len(f.read(4)) == 4
            r = _card()
            assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
            # 活跃 WAL 连接期间读卡不得删掉合法 WAL / SHM
            assert os.path.isfile(db + "-wal") and os.path.isfile(db + "-shm")
        finally:
            child.kill()
            child.wait(timeout=10)
        # 连接被杀后遗留的合法 WAL 仍可正常恢复读取
        r2 = _card()
        assert r2.returncode == 0, (r2.returncode, r2.stdout, r2.stderr)
        c = sqlite3.connect(db)
        try:
            assert c.execute("SELECT v FROM settings WHERE k='wal_probe'").fetchone()[0] == "1"
        finally:
            c.close()


def test_first_open_recovers_legitimate_hot_journal():
    from adapters import data_dir as dd
    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        db = os.path.join(default, "system.db")
        child_code = (
            "import sqlite3, sys, time\n"
            "c = sqlite3.connect(sys.argv[1])\n"
            "c.execute('PRAGMA cache_size=1')\n"
            "c.execute('PRAGMA synchronous=FULL')\n"
            "c.execute('BEGIN IMMEDIATE')\n"
            "for i in range(2000):\n"
            "    c.execute('INSERT INTO settings(k, v) VALUES(?, ?)', ('hot_%d' % i, 'x'))\n"
            "print('ready', flush=True)\n"
            "time.sleep(40)\n"
        )
        child = subprocess.Popen([sys.executable, "-c", child_code, db],
                                 cwd=ROOT, stdout=subprocess.PIPE, text=True)
        try:
            assert child.stdout.readline().strip() == "ready"
            journal = db + "-journal"
            assert os.path.isfile(journal)
            with open(journal, "rb") as f:
                assert f.read(8) == bytes.fromhex("d9d505f920a163d7")
        finally:
            child.kill()
            child.wait(timeout=10)
        assert os.path.isfile(db + "-journal")
        r = _card()
        assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
        # SQLite 正常恢复并清掉合法热日志
        assert not os.path.exists(db + "-journal")
        c = sqlite3.connect(db)
        try:
            row = c.execute("SELECT 1 FROM settings WHERE k='hot_0'").fetchone()
            assert row is None, "未提交事务应被热日志回滚"
            assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            c.close()
        assert _card().returncode == 0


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
