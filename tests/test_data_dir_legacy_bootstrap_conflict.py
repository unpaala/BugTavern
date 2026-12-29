# -*- coding: utf-8 -*-
"""旧单库拆库（bugtavern.db → projects/<项目>/issues.db）冲突保护。

 · 目标 `projects/TT/issues.db` 已有有效未登记库（同编号不同内容）→ 拒绝覆盖、不误注册、不误报成功；
 · 同名未登记库文件哈希与附件目录原样不动，源库 bugtavern.db 不丢不改，下次启动仍可重试；
 · 多项目部分冲突：冲突的跳过，其它项目照常拆库；冲突解除后重试补齐；
 · 正常拆库与重复启动幂等；
 · 并发启动 / 并发发布只成功一次，绝不覆盖；
 · 注册失败时收回刚发布的库，不阻断后续重试。

全部隔离临时目录 + 合成数据（临时 LOCALAPPDATA / APPDATA / USERPROFILE / 数据路径）。
"""
from __future__ import annotations

import gc
import hashlib
import os
import sqlite3
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env, snapshot_tree                 # noqa: E402
from adapters.multi_store import MultiStore                         # noqa: E402
from adapters.sqlite_repo import SqliteStore                        # noqa: E402
from adapters.workspaces import Workspaces                          # noqa: E402
from core.items.model import Item                                   # noqa: E402


def _sha(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _make_old_db(path: str, projects: dict):
    """合成旧单库 bugtavern.db：projects {code: [(id, title), ...]}。"""
    c = sqlite3.connect(path)
    try:
        c.executescript(
            "CREATE TABLE projects (code TEXT PRIMARY KEY, name TEXT);"
            "CREATE TABLE items (id TEXT PRIMARY KEY, project TEXT, kind TEXT, title TEXT,"
            " status TEXT, tags TEXT DEFAULT '[]', links TEXT DEFAULT '[]', seq INTEGER);")
        for code, items in projects.items():
            c.execute("INSERT INTO projects (code, name) VALUES (?,?)", (code, code))
            for seq, (iid, title) in enumerate(items, 1):
                c.execute("INSERT INTO items (id, project, kind, title, status, seq)"
                          " VALUES (?,?,?,?,?,?)", (iid, code, "Bug", title, "new", seq))
        c.commit()
    finally:
        c.close()


def _make_target_db(path: str, title: str = "测试", item_id: str = "BT-TT-001"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    st = SqliteStore(path)
    st.save(Item(id=item_id, project="TT", kind="Bug", title=title, status="closed"))
    del st
    gc.collect()


def _close(ms):
    if ms is not None:
        ms.clear_cache()
    gc.collect()


# ---------- 1. 已有目标必须拒绝覆盖、不误注册、不误报成功、源库不丢 ----------
def test_existing_unregistered_target_refuses_overwrite_and_retry_works():
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        _make_old_db(old, {"TT": [("BT-TT-001", "哨兵迁移测试")]})
        target_dir = os.path.join(td, "projects", "TT")
        target_db = os.path.join(target_dir, "issues.db")
        _make_target_db(target_db, "测试")
        att_dir = os.path.join(target_dir, "attachments", "1")
        os.makedirs(att_dir)
        with open(os.path.join(att_dir, "01_note.txt"), "wb") as f:
            f.write(b"attachment-sentinel")
        old_sha = _sha(old)
        target_sha = _sha(target_db)
        dir_before = snapshot_tree(target_dir)

        ws_path = os.path.join(td, "workspaces.json")
        ms = MultiStore(Workspaces(ws_path))
        try:
            assert "TT" not in ms.migrated, "已存在的目标不能算拆库成功：%r" % (ms.migrated,)
            assert ms.ws_row("TT") is None, "目标已存在时不能误注册仓库"
            conflicts = list(ms.migration_conflicts)
        finally:
            _close(ms)
        assert any(c.get("code") == "TT" and c.get("reason") == "target_exists"
                   for c in conflicts), conflicts
        assert _sha(target_db) == target_sha, "同名未登记库文件不能被改写"
        assert snapshot_tree(target_dir) == dir_before, "附件 / 目录内容必须原样不动"
        assert _sha(old) == old_sha and os.path.isfile(old), "源旧库不能丢 / 不能改"
        assert SqliteStore(target_db).get("BT-TT-001").title == "测试", \
            "同编号不同内容不能被旧库覆盖"
        # 没留临时文件
        assert not [n for n in os.listdir(target_dir) if n.endswith(".tmp")], os.listdir(target_dir)

        # 冲突解除（用户把未登记目录移走）后，下次启动仍能重试并成功
        resolved = os.path.join(td, "resolved_unregistered")
        os.rename(target_dir, resolved)
        ms2 = MultiStore(Workspaces(ws_path))
        try:
            assert ms2.migrated == ["TT"], ms2.migrated
            assert ms2.ws_row("TT") is not None
        finally:
            _close(ms2)
        assert _sha(old) == old_sha, "源旧库仍原样保留"
        assert os.path.isfile(target_db), "重试应迁出目标库"
        assert SqliteStore(target_db).get("BT-TT-001").title == "哨兵迁移测试"
        moved_sha = _sha(target_db)

        # 重复启动：不重复迁移、不再改写库
        ms3 = MultiStore(Workspaces(ws_path))
        try:
            assert ms3.migrated == [], ms3.migrated
            assert ms3.ws_row("TT") is not None
        finally:
            _close(ms3)
        assert _sha(target_db) == moved_sha


# ---------- 2. 多项目部分冲突：其它项目照常拆库，冲突项解除后补齐 ----------
def test_multi_project_partial_conflict_and_retry():
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        _make_old_db(old, {
            "TT": [("BT-TT-001", "TT旧卡")],
            "BB": [("BT-BB-001", "BB旧卡")],
        })
        tt_dir = os.path.join(td, "projects", "TT")
        tt_db = os.path.join(tt_dir, "issues.db")
        _make_target_db(tt_db, "TT保留")
        tt_sha = _sha(tt_db)
        old_sha = _sha(old)

        ws_path = os.path.join(td, "workspaces.json")
        ms = MultiStore(Workspaces(ws_path))
        try:
            assert ms.migrated == ["BB"], ms.migrated
            assert ms.ws_row("BB") is not None and ms.ws_row("TT") is None
        finally:
            _close(ms)
        assert _sha(tt_db) == tt_sha and SqliteStore(tt_db).get("BT-TT-001").title == "TT保留"
        bb_db = os.path.join(td, "projects", "BB", "issues.db")
        assert os.path.isfile(bb_db)
        assert SqliteStore(bb_db).get("BT-BB-001").title == "BB旧卡"
        assert _sha(old) == old_sha

        # 再次启动：BB 不重复迁移，TT 仍冲突
        ms2 = MultiStore(Workspaces(ws_path))
        try:
            assert ms2.migrated == []
            assert ms2.ws_row("BB") is not None and ms2.ws_row("TT") is None
        finally:
            _close(ms2)
        assert _sha(tt_db) == tt_sha

        # 解除 TT 冲突后重试 → 只补 TT，BB 原样
        os.remove(tt_db)
        bb_sha = _sha(bb_db)
        ms3 = MultiStore(Workspaces(ws_path))
        try:
            assert ms3.migrated == ["TT"], ms3.migrated
            assert ms3.ws_row("TT") is not None and ms3.ws_row("BB") is not None
        finally:
            _close(ms3)
        assert _sha(bb_db) == bb_sha, "已迁移的 BB 不能因重试被改写"
        assert SqliteStore(tt_db).get("BT-TT-001").title == "TT旧卡"
        assert _sha(old) == old_sha


# ---------- 3. 正常拆库（无冲突）与重复启动 ----------
def test_normal_split_and_repeated_startup():
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        _make_old_db(old, {
            "TT": [("BT-TT-001", "TT卡一"), ("BT-TT-002", "TT卡二")],
            "CC": [("BT-CC-001", "CC卡")],
        })
        old_sha = _sha(old)
        ws_path = os.path.join(td, "workspaces.json")
        ms = MultiStore(Workspaces(ws_path))
        try:
            assert ms.migrated == ["CC", "TT"], ms.migrated
        finally:
            _close(ms)
        tt_db = os.path.join(td, "projects", "TT", "issues.db")
        cc_db = os.path.join(td, "projects", "CC", "issues.db")
        assert SqliteStore(tt_db).get("BT-TT-001").title == "TT卡一"
        assert SqliteStore(tt_db).get("BT-TT-002").title == "TT卡二"
        assert SqliteStore(cc_db).get("BT-CC-001").title == "CC卡"
        assert _sha(old) == old_sha
        tt_sha, cc_sha = _sha(tt_db), _sha(cc_db)

        ms2 = MultiStore(Workspaces(ws_path))
        try:
            assert ms2.migrated == []
        finally:
            _close(ms2)
        assert _sha(tt_db) == tt_sha and _sha(cc_db) == cc_sha
        assert not [n for n in os.listdir(os.path.dirname(tt_db)) if n.endswith(".tmp")]


# ---------- 4. 并发：原子发布不覆盖；并发启动只迁移一次 ----------
def test_publish_new_file_is_atomic_no_overwrite():
    from adapters.multi_store import _publish_new_file
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        target = os.path.join(td, "issues.db")
        with open(target, "wb") as f:
            f.write(b"KEEP")
        tmp = os.path.join(td, "new.tmp")
        with open(tmp, "wb") as f:
            f.write(b"NEW")
        assert _publish_new_file(tmp, target) is False
        assert open(target, "rb").read() == b"KEEP"
        os.remove(tmp)

        # 两个发布者同时抢同一个不存在的目标：只有一个成功，目标内容来自成功者
        target2 = os.path.join(td, "issues2.db")
        tmp_a = os.path.join(td, "a.tmp")
        tmp_b = os.path.join(td, "b.tmp")
        with open(tmp_a, "wb") as f:
            f.write(b"AAAA")
        with open(tmp_b, "wb") as f:
            f.write(b"BBBB")
        barrier = threading.Barrier(2)
        results = {}

        def pub(name, tmp_path):
            barrier.wait(5)
            results[name] = _publish_new_file(tmp_path, target2)

        threads = [threading.Thread(target=pub, args=("a", tmp_a)),
                   threading.Thread(target=pub, args=("b", tmp_b))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        assert sorted(results.values()) == [False, True], results
        winner = "AAAA" if results["a"] else "BBBB"
        assert open(target2, "rb").read() == winner.encode()


def test_concurrent_bootstrap_only_one_migrates():
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        _make_old_db(old, {"TT": [("BT-TT-001", "并发旧卡")]})
        old_sha = _sha(old)
        ws_path = os.path.join(td, "workspaces.json")
        barrier = threading.Barrier(2)
        out = {}

        def boot(name):
            barrier.wait(5)
            ms = MultiStore(Workspaces(ws_path))
            try:
                out[name] = list(ms.migrated)
                out[name + "_row"] = bool(ms.ws_row("TT"))
            finally:
                _close(ms)

        threads = [threading.Thread(target=boot, args=("a",)),
                   threading.Thread(target=boot, args=("b",))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert not any(t.is_alive() for t in threads), "并发启动不能卡死"
        all_migrated = sorted(out.get("a", []) + out.get("b", []))
        assert all_migrated == ["TT"], "并发时只应有一个进程报迁移成功：%r" % (out,)
        target_db = os.path.join(td, "projects", "TT", "issues.db")
        assert os.path.isfile(target_db)
        assert SqliteStore(target_db).get("BT-TT-001").title == "并发旧卡"
        assert _sha(old) == old_sha
        # 两个启动最终都应看到同一份登记
        assert out.get("a_row") is True and out.get("b_row") is True, out
        assert not [n for n in os.listdir(os.path.dirname(target_db)) if n.endswith(".tmp")]


# ---------- 5. 注册失败：收回刚发布的库、不误报成功、不阻断后续重试 ----------
def test_registration_failure_rolls_back_target_and_retry():
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        _make_old_db(old, {"TT": [("BT-TT-001", "重试旧卡")]})
        old_sha = _sha(old)
        ws_path = os.path.join(td, "workspaces.json")
        real_add = Workspaces.add
        calls = {"n": 0}

        def flaky_add(self, *a, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("模拟注册失败")
            return real_add(self, *a, **kw)

        Workspaces.add = flaky_add
        try:
            ms = MultiStore(Workspaces(ws_path))
            try:
                assert ms.migrated == [], "注册失败不能报迁移成功"
                assert ms.ws_row("TT") is None
                conflicts = list(ms.migration_conflicts)
            finally:
                _close(ms)
            assert any(c.get("code") == "TT" and c.get("reason") == "registration_failed"
                       for c in conflicts), conflicts
        finally:
            Workspaces.add = real_add
        target_db = os.path.join(td, "projects", "TT", "issues.db")
        assert not os.path.exists(target_db), "注册失败应收回刚发布的库，避免挡住重试"
        assert _sha(old) == old_sha
        # 重试正常
        ms2 = MultiStore(Workspaces(ws_path))
        try:
            assert ms2.migrated == ["TT"], ms2.migrated
            assert ms2.ws_row("TT") is not None
        finally:
            _close(ms2)
        assert SqliteStore(target_db).get("BT-TT-001").title == "重试旧卡"


# ---------- 6. 预存 WAL / SHM / journal 必须保护：判定目标被占用、不发布、不清哨兵 ----------
def test_preexisting_sidecars_are_protected_and_target_skipped():
    for suffix in ("-wal", "-shm", "-journal"):
        with isolated_env(), tempfile.TemporaryDirectory() as td:
            old = os.path.join(td, "bugtavern.db")
            _make_old_db(old, {"TT": [("BT-TT-001", "侧车哨兵测试")]})
            target_dir = os.path.join(td, "projects", "TT")
            os.makedirs(target_dir)
            sidecar = os.path.join(target_dir, "issues.db" + suffix)
            with open(sidecar, "wb") as f:
                f.write(("SIDECAR" + suffix).encode("utf-8"))
            att_dir = os.path.join(target_dir, "attachments", "1")
            os.makedirs(att_dir)
            with open(os.path.join(att_dir, "01_note.txt"), "wb") as f:
                f.write(b"att-sidecar")
            target_db = os.path.join(target_dir, "issues.db")
            old_sha = _sha(old)
            sidecar_sha = _sha(sidecar)
            dir_before = snapshot_tree(target_dir)
            calls = {"n": 0}
            real_add = Workspaces.add

            def should_not_add(self, *a, **kw):
                calls["n"] += 1
                raise RuntimeError("预存 sidecar 时不应发布 / 注册")

            Workspaces.add = should_not_add
            try:
                ms = MultiStore(Workspaces(os.path.join(td, "workspaces.json")))
                try:
                    assert ms.migrated == [], (suffix, ms.migrated)
                    assert ms.ws_row("TT") is None
                    conflicts = list(getattr(ms, "migration_conflicts", []))
                finally:
                    _close(ms)
            finally:
                Workspaces.add = real_add
            assert calls["n"] == 0, "预存 %s 时应在写入前拒绝" % suffix
            assert not os.path.exists(target_db), "预存 sidecar 时不能新建目标库"
            assert _sha(sidecar) == sidecar_sha, "预存 %s 哨兵必须原样保留" % suffix
            assert snapshot_tree(target_dir) == dir_before, "目标目录 / 附件 / 侧车必须原样不动"
            assert _sha(old) == old_sha, "源库必须原样保留"
            assert any(c.get("code") == "TT" and c.get("reason") == "target_sidecar_exists"
                       for c in conflicts), conflicts


# ---------- 7. add 期间已发布库被改名并放入替换库后抛错：替换库必须保留并报告冲突 ----------
def test_registration_replaced_target_is_preserved_and_reported():
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        _make_old_db(old, {"TT": [("BT-TT-001", "回滚前旧卡")]})
        target_dir = os.path.join(td, "projects", "TT")
        os.makedirs(target_dir)
        att_dir = os.path.join(target_dir, "attachments", "1")
        os.makedirs(att_dir)
        with open(os.path.join(att_dir, "01_note.txt"), "wb") as f:
            f.write(b"attachment-sentinel")
        target_db = os.path.join(target_dir, "issues.db")
        old_sha = _sha(old)
        att_before = snapshot_tree(os.path.join(target_dir, "attachments"))
        captured = {}
        real_add = Workspaces.add

        def sabotage_add(self, code, name, db, *a, **kw):
            if code != "TT":
                return real_add(self, code, name, db, *a, **kw)
            backup = db + ".moved-away"
            os.rename(db, backup)                    # 已发布库被改名走
            other = SqliteStore(db)                  # 原路径放入另一份有效合成库
            other.save(Item(id="BT-TT-001", project="TT", kind="Bug",
                            title="替换库", status="closed"))
            del other
            gc.collect()
            captured["backup"] = backup
            captured["replacement_sha"] = _sha(db)
            raise RuntimeError("模拟 add 期间替换已发布库后失败")

        Workspaces.add = sabotage_add
        try:
            ms = MultiStore(Workspaces(os.path.join(td, "workspaces.json")))
            try:
                assert ms.migrated == [], ms.migrated
                assert ms.ws_row("TT") is None
                conflicts = list(getattr(ms, "migration_conflicts", []))
            finally:
                _close(ms)
        finally:
            Workspaces.add = real_add
        assert os.path.isfile(target_db), "add 期间放入的替换库不能被回滚误删"
        assert _sha(target_db) == captured["replacement_sha"], "替换库内容必须原样保留"
        assert SqliteStore(target_db).get("BT-TT-001").title == "替换库"
        assert os.path.isfile(captured["backup"]), "被改名走的本次发布库也不能按路径误删 / 丢失"
        assert snapshot_tree(os.path.join(target_dir, "attachments")) == att_before
        assert _sha(old) == old_sha
        assert any(c.get("code") == "TT" and c.get("reason") in (
            "rollback_conflict", "rollback_target_replaced") for c in conflicts), conflicts
        assert not [n for n in os.listdir(target_dir)
                    if ".migrating-" in n or n.endswith(".tmp")], os.listdir(target_dir)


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
