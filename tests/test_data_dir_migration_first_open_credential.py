# -*- coding: utf-8 -*-
"""迁移归属凭证与既有库 SQLite 原生恢复。

覆盖：
 1. 迁移刚发布、尚未首次业务打开：归属凭证列出本次 SQLite 路径；其旁出现任意私有
 侧车（含前 8 字节为零的二进制 journal）→ 拒绝打开、字节原样保留、凭证保留；
 重启后仍拒绝；移除私有侧车 → 首次打开成功、凭证移除、普通写入正常；
 change 与 restore 两个目标方向均覆盖；凭证损坏安全失败且重启保持；
 2. 既有库（无迁移归属凭证）保持 SQLite 原生恢复：崩溃 WAL 末尾被截断（torn final
 frame）时 SQLite 可恢复前一条已提交记录，BugTavern 读卡 rc=0 且数据完整；
 真实合法热日志 / 活跃 WAL 正常恢复；
 3. 真实并发：独立进程反复打开 / 关闭 WAL 连接的同时新进程读卡正常；
 4. 迁移事务未提交时（凭证已写但指针未切 / 已切未清源）冲突回退会清掉本次凭证，
 重试成功后新目标才有凭证。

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

from test_data_dir_migration_safety import _isolated, _seed, _seed_legacy, _write  # noqa: E402


def _fresh() -> tuple[str, bool, str]:
    code = ("from adapters import data_dir as d; from pathlib import Path; import json; "
            "p=Path(d.resolve_data_dir()); "
            "print(json.dumps([str(p),(p/'system.db').is_file(),d.data_dir_info()['mode']]))")
    out = subprocess.check_output([sys.executable, "-c", code], cwd=ROOT, text=True)
    p, hasdb, mode = json.loads(out)
    return p, hasdb, mode


def _run(project="A", item_id=1, actor="alice", action="show", *extra,
         env=None) -> subprocess.CompletedProcess:
    args = [sys.executable, "main.py", "--as", actor, action, str(item_id)]
    args.extend(extra)
    args.extend(["-p", project])
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, env=env)


def _card() -> subprocess.CompletedProcess:
    return _run()


def _has_sys(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "system.db"))


def _write_sidecar(target: str, name: str, data: bytes) -> str:
    p = os.path.join(target, name)
    _write(p, data)
    return p


def test_zero_prefix_private_journal_rejected_on_pending_first_open_and_restart():
    from adapters import data_dir as dd
    for restore in (False, True):
        with _isolated() as root:
            original = _seed()
            custom = os.path.join(root, "remote", "BugTavern_System")
            if restore:
                target = dd.migrate_data_dir(custom)["to"]
                src = target
                pending = original
            else:
                src = original
                pending = dd.migrate_data_dir(custom)["to"]
                target = pending
            if restore:
                # 回到“迁移刚发布、尚未首次业务打开”的默认目标状态（先不读卡，以免消费凭证）
                dd.restore_default()
                pending = dd.default_data_dir()
                target = pending
            cred = os.path.join(pending, dd.OPEN_CREDENTIAL)
            assert os.path.isfile(cred) and _fresh()[:2] == (pending, True)
            expected = b"\x00" * 8 + b"PRIVATE BINARY CONTENT SHOULD SURVIVE"
            side = _write_sidecar(pending, "system.db-journal", expected)
            for _attempt in range(2):                # 两次新进程 = 重启验证
                r = _card()
                assert r.returncode != 0, (restore, r.returncode, r.stdout, r.stderr)
                assert "未归属" in (r.stderr + r.stdout) and "首次打开" in (r.stderr + r.stdout)
                assert os.path.isfile(side)
                with open(side, "rb") as f:
                    assert f.read() == expected, "私有侧车字节必须原样保留"
                assert os.path.isfile(cred), "未成功首开前归属凭证应保留"
            os.remove(side)
            r = _card()
            assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
            assert not os.path.exists(cred), "首次打开成功后应移除归属凭证"
            w = _run("A", 1, "alice", "comment", "synthetic update")
            # comment 参数位置：main.py --as alice comment 1 "synthetic update" -p A
            assert w.returncode == 0, (w.returncode, w.stdout, w.stderr)
            assert not os.path.exists(cred)


def test_corrupted_credential_fails_safe_and_persists_across_restart():
    from adapters import data_dir as dd
    with _isolated() as root:
        _seed()
        target = dd.migrate_data_dir(os.path.join(root, "remote"))["to"]
        cred = os.path.join(target, dd.OPEN_CREDENTIAL)
        assert os.path.isfile(cred)
        _write(cred, b"{not-json")
        before = open(cred, "rb").read()
        for _attempt in range(2):
            r = _card()
            assert r.returncode != 0 and "凭证" in (r.stderr + r.stdout)
            assert open(cred, "rb").read() == before
        os.remove(cred)
        assert _card().returncode == 0


def test_credential_cleaned_by_failed_migration_rollback_and_created_on_retry():
    from adapters import data_dir as dd
    for where in ("switching", "after_pointer"):
        with _isolated() as root:
            src = _seed()
            target = os.path.join(root, "remote", "BugTavern_System")
            injected = []
            orig_marker = dd._write_marker
            orig_pointer = dd.write_location

            def marker(root_dir, data):
                orig_marker(root_dir, data)
                if data.get("phase") == "switching" and where == "switching" and not injected:
                    injected.append(1)
                    _write_sidecar(target, "system.db-wal", b"foreign:wal")

            def pointer(path):
                result = orig_pointer(path)
                if where == "after_pointer" and not injected:
                    injected.append(1)
                    _write_sidecar(target, "system.db-wal", b"foreign:wal")
                return result

            patches = [patch.object(dd, "_write_marker", marker)] if where == "switching" \
                else [patch.object(dd, "write_location", pointer)]
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                try:
                    dd.migrate_data_dir(target)
                except ValueError:
                    pass
                else:
                    raise AssertionError("注入应导致冲突失败")
            assert injected
            assert not os.path.exists(os.path.join(target, dd.OPEN_CREDENTIAL)), \
                "未提交回滚不得留下首次打开凭证"
            assert _fresh()[:2] == (src, True)
            os.remove(os.path.join(target, "system.db-wal"))
            dd.migrate_data_dir(target)
            assert os.path.isfile(os.path.join(target, dd.OPEN_CREDENTIAL))
            assert _card().returncode == 0
            assert not os.path.exists(os.path.join(target, dd.OPEN_CREDENTIAL))


def test_torn_final_wal_frame_uses_native_sqlite_recovery():
    """既有库（无迁移凭证）：WAL 末尾残缺，SQLite 原生恢复已提交记录，BugTavern 正常读卡。"""
    from test_data_dir_migration_safety import _isolated as iso
    with iso() as root:
        data_dir = os.path.join(root, "torn-data")
        os.makedirs(data_dir)
        env = dict(os.environ)
        env["BT_DATA_DIR"] = data_dir
        # 用 BT_DATA_DIR 直接建既有库（不是迁移目标，不存在归属凭证）
        old = os.environ.get("BT_DATA_DIR")
        os.environ["BT_DATA_DIR"] = data_dir
        try:
            _seed(base_dir=data_dir)
        finally:
            if old is None:
                os.environ.pop("BT_DATA_DIR", None)
            else:
                os.environ["BT_DATA_DIR"] = old
        db = os.path.join(data_dir, "system.db")
        writer = (
            "import sqlite3, sys, os\n"
            "c = sqlite3.connect(sys.argv[1])\n"
            "c.execute('PRAGMA journal_mode=WAL')\n"
            "c.execute('PRAGMA wal_autocheckpoint=0')\n"
            "c.execute('CREATE TABLE audit_probe(v)')\n"
            "c.execute(\"INSERT INTO audit_probe VALUES ('survives')\")\n"
            "c.commit()\n"
            "c.execute(\"INSERT INTO audit_probe VALUES ('torn_commit')\")\n"
            "c.commit()\n"
            "os._exit(77)\n"
        )
        rc = subprocess.run([sys.executable, "-c", writer, db]).returncode
        assert rc == 77
        wal = db + "-wal"
        orig = open(wal, "rb").read()
        with open(wal, "r+b") as f:
            f.truncate(len(orig) - 13)
        # 普通 SQLite 的预期作为对照（复制一份，不用污染原库）
        probe_dir = os.path.join(root, "native")
        os.makedirs(probe_dir)
        ndb = os.path.join(probe_dir, "system.db")
        with open(db, "rb") as f:
            _write(ndb, f.read())
        with open(wal, "rb") as f:
            _write(wal.replace(db, ndb), f.read())
        c = sqlite3.connect(ndb)
        try:
            assert c.execute("SELECT v FROM audit_probe").fetchall() == [("survives",)]
            assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            c.close()
        r = _run(env=env)
        assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
        c2 = sqlite3.connect(db)
        try:
            assert c2.execute("SELECT v FROM audit_probe").fetchall() == [("survives",)]
            assert c2.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            c2.close()


def test_real_concurrent_wal_close_does_not_break_normal_open():
    """既有库：独立进程反复打开 / 关闭 WAL 连接时，新进程读卡始终正常（无外形分类竞态）。"""
    from adapters import data_dir as dd
    with _isolated() as root:
        _seed()
        db = os.path.join(dd.default_data_dir(), "system.db")
        setup = (
            "import sqlite3, sys\n"
            "c = sqlite3.connect(sys.argv[1])\n"
            "c.execute('PRAGMA journal_mode=WAL')\n"
            "c.execute('PRAGMA wal_autocheckpoint=0')\n"
            "c.execute('CREATE TABLE IF NOT EXISTS wal_probe(v)')\n"
            "c.commit(); c.close()\n"
        )
        assert subprocess.run([sys.executable, "-c", setup, db]).returncode == 0
        toggle = (
            "import sqlite3, sys, time\n"
            "end = time.time() + 1.2\n"
            "while time.time() < end:\n"
            "    c = sqlite3.connect(sys.argv[1], timeout=10)\n"
            "    c.execute('SELECT COUNT(*) FROM settings').fetchone()\n"
            "    c.close()\n"
        )
        child = subprocess.Popen([sys.executable, "-c", toggle, db])
        try:
            for _ in range(2):
                r = _card()
                assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
        finally:
            child.wait(timeout=20)
        assert dd.guard_open_credential(db) is None, "既有库不得有外形分类式拒绝"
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
