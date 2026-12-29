# -*- coding: utf-8 -*-
"""旧单库拆库登记与撤销移除标记同一事务；失败后核实持久层再决定回滚。

全部隔离临时目录 + 合成数据（临时 LOCALAPPDATA / APPDATA / USERPROFILE / 数据路径）。
"""
from __future__ import annotations

import gc
import hashlib
import os
import sqlite3
import sys
import tempfile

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


def _make_old_db(path: str, projects: dict):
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


def _close(ms):
    if ms is not None:
        ms.clear_cache()
    gc.collect()


def _sha(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _seed_source_attachments(td: str) -> dict:
    """旧单库时代同目录的源附件：全程必须原样保留。"""
    att = os.path.join(td, "attachments", "1")
    os.makedirs(att, exist_ok=True)
    with open(os.path.join(att, "note.txt"), "wb") as f:
        f.write(b"source-attachment-keep")
    return snapshot_tree(os.path.join(td, "attachments"))


def _source_attachments(td: str) -> dict:
    return snapshot_tree(os.path.join(td, "attachments"))


def _same_db(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(str(a or ""))) == \
        os.path.normcase(os.path.abspath(str(b or "")))


def _assert_registered(ws_path: str, code: str, db: str) -> dict:
    """从持久层核实登记（不能用会顺手建空库的查询代替）。"""
    row = Workspaces(ws_path).get(code)
    assert row is not None, "持久层未登记项目 %s" % code
    assert _same_db(row.get("db"), db), (row.get("db"), db)
    return row


def _assert_card(ws_path: str, code: str, db: str, item_id: str, title: str) -> None:
    """先验证持久登记与库文件存在，再查询卡片内容，避免查询生成空库掩盖故障。"""
    _assert_registered(ws_path, code, db)
    assert os.path.isfile(db), "已登记项目缺少库文件：%s" % db
    item = SqliteStore(db).get(item_id)
    assert item is not None and item.title == title, (item and item.title, title)


def test_removed_remove_injection_never_leaves_registered_row_without_db():
    """复现 场景：Workspaces.add 先 save 后 removed_remove，注入后者异常后
 旧代码留下 row=True / db=False，重启永远跳过；修复后不得出现该孤儿状态。"""
    from adapters import system_db as sd
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        _make_old_db(old, {"TT": [("BT-TT-001", "注册原子旧卡")]})
        ws_path = os.path.join(td, "workspaces.json")
        real = sd.SystemDB.removed_remove

        def boom(self, code):
            raise RuntimeError("注入 removed_remove 异常")

        sd.SystemDB.removed_remove = boom
        try:
            ms = MultiStore(Workspaces(ws_path))
            try:
                row = ms.ws_row("TT")
                migrated = list(ms.migrated)
            finally:
                _close(ms)
        finally:
            sd.SystemDB.removed_remove = real
        target_db = os.path.join(td, "projects", "TT", "issues.db")
        if row is not None:
            assert os.path.isfile(target_db), "已登记项目不能指向被回滚删掉的库"
            assert migrated == ["TT"], migrated
            assert SqliteStore(target_db).get("BT-TT-001").title == "注册原子旧卡"
        else:
            assert not os.path.exists(target_db)
        # 重启后必须可查（不能登记了却没库、永远跳过）
        ms2 = MultiStore(Workspaces(ws_path))
        try:
            assert ms2.ws_row("TT") is not None, "重启后项目应已登记"
            assert ms2.migrated == [] and ms2.migration_conflicts == []
        finally:
            _close(ms2)
        _assert_card(ws_path, "TT", target_db, "BT-TT-001", "注册原子旧卡")


# ---------- 事务前抛错：未登记 → 安全回收库文件；重启可重试 ----------
def test_failure_before_transaction_reclaims_and_retries():
    from adapters import system_db as sd
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        _make_old_db(old, {"TT": [("BT-TT-001", "事务前旧卡")]})
        old_sha = _sha(old)
        att_before = _seed_source_attachments(td)
        ws_path = os.path.join(td, "workspaces.json")
        target_db = os.path.join(td, "projects", "TT", "issues.db")
        real = sd.SystemDB.projects_replace_with_removed

        def fail_before_tx(self, *a, **kw):
            raise RuntimeError("事务开始前抛错")

        sd.SystemDB.projects_replace_with_removed = fail_before_tx
        try:
            ms = MultiStore(Workspaces(ws_path))
            try:
                assert ms.migrated == [], ms.migrated
                conflicts = list(ms.migration_conflicts)
            finally:
                _close(ms)
        finally:
            sd.SystemDB.projects_replace_with_removed = real
        assert any(c.get("code") == "TT" and c.get("reason") == "registration_failed"
                   for c in conflicts), conflicts
        assert Workspaces(ws_path).get("TT") is None, "事务前失败不能留下登记"
        assert not os.path.exists(target_db), "确定未登记且确认本次文件后应回收"
        assert _sha(old) == old_sha and _source_attachments(td) == att_before
        target_dir = os.path.dirname(target_db)
        if os.path.isdir(target_dir):
            assert not [n for n in os.listdir(target_dir)
                        if ".migrating-" in n or n.endswith(".tmp")], os.listdir(target_dir)

        # 重试成功、卡片内容可查、再次启动幂等
        ms2 = MultiStore(Workspaces(ws_path))
        try:
            assert ms2.migrated == ["TT"], ms2.migrated
            assert ms2.migration_conflicts == [], ms2.migration_conflicts
        finally:
            _close(ms2)
        _assert_card(ws_path, "TT", target_db, "BT-TT-001", "事务前旧卡")
        ms3 = MultiStore(Workspaces(ws_path))
        try:
            assert ms3.migrated == [] and ms3.migration_conflicts == []
        finally:
            _close(ms3)
        _assert_card(ws_path, "TT", target_db, "BT-TT-001", "事务前旧卡")
        assert _sha(old) == old_sha and _source_attachments(td) == att_before


# ---------- 事务中抛错：项目清单与移除标记一起回滚；未登记 → 回收库文件 ----------
def test_failure_inside_transaction_rolls_back_rows_and_tombstone_and_retries():
    from adapters import system_db as sd
    for hook_name in ("_projects_replace_rows", "_removed_remove_rows"):
        with isolated_env(), tempfile.TemporaryDirectory() as td:
            old = os.path.join(td, "bugtavern.db")
            _make_old_db(old, {"TT": [("BT-TT-001", "事务中旧卡")]})
            old_sha = _sha(old)
            att_before = _seed_source_attachments(td)
            ws_path = os.path.join(td, "workspaces.json")
            target_db = os.path.join(td, "projects", "TT", "issues.db")
            aa_db = os.path.join(td, "projects", "AA", "issues.db")

            seed = Workspaces(ws_path)
            seed.add("AA", "AA", aa_db)
            seed._db.removed_add("OTHER")
            real_hook = getattr(sd, hook_name)

            def fail_in_tx(c, *a, _name=hook_name, **kw):
                raise RuntimeError("事务中抛错：" + _name)

            setattr(sd, hook_name, fail_in_tx)
            try:
                ms = MultiStore(Workspaces(ws_path))
                try:
                    assert ms.migrated == [], (hook_name, ms.migrated)
                    conflicts = list(ms.migration_conflicts)
                finally:
                    _close(ms)
            finally:
                setattr(sd, hook_name, real_hook)
            assert any(c.get("code") == "TT" and c.get("reason") == "registration_failed"
                       for c in conflicts), (hook_name, conflicts)
            check = Workspaces(ws_path)
            assert [r["code"] for r in check.load()] == ["AA"], \
                (hook_name, "事务回滚必须恢复原有项目清单", check.load())
            assert check.get("TT") is None
            assert "other" in check.removed_codes(), "事务里不能丢掉既有移除标记"
            assert not os.path.exists(target_db), (hook_name, "未登记应回收本次发布的库")
            assert _sha(old) == old_sha and _source_attachments(td) == att_before

            # 重试成功：TT 补登记，AA 与 OTHER 标记原样，卡片可查
            ms2 = MultiStore(Workspaces(ws_path))
            try:
                assert ms2.migrated == ["TT"], (hook_name, ms2.migrated)
                assert ms2.migration_conflicts == [], (hook_name, ms2.migration_conflicts)
            finally:
                _close(ms2)
            after = Workspaces(ws_path)
            assert {r["code"] for r in after.load()} == {"AA", "TT"}
            assert "other" in after.removed_codes()
            _assert_card(ws_path, "TT", target_db, "BT-TT-001", "事务中旧卡")
            assert _sha(old) == old_sha and _source_attachments(td) == att_before


# ---------- 提交后抛错：持久层已登记 → 保留可查询的库，不误删 ----------
def test_failure_after_commit_keeps_queryable_db():
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        _make_old_db(old, {"TT": [("BT-TT-001", "提交后旧卡")]})
        old_sha = _sha(old)
        att_before = _seed_source_attachments(td)
        ws_path = os.path.join(td, "workspaces.json")
        target_db = os.path.join(td, "projects", "TT", "issues.db")
        w = Workspaces(ws_path)
        real_add = w.add

        def add_then_raise(*a, **kw):
            real_add(*a, **kw)               # 登记事务已提交
            raise RuntimeError("提交后抛错")

        w.add = add_then_raise
        ms = MultiStore(w)
        try:
            assert ms.migrated == ["TT"], ms.migrated
            assert ms.migration_conflicts == [], ms.migration_conflicts
            _assert_card(ws_path, "TT", target_db, "BT-TT-001", "提交后旧卡")
            assert [(i.id, i.title) for i in ms.query(project="TT")] == \
                [("BT-TT-001", "提交后旧卡")]
        finally:
            _close(ms)
        assert _sha(old) == old_sha and _source_attachments(td) == att_before
        moved_sha = _sha(target_db)

        ms2 = MultiStore(Workspaces(ws_path))
        try:
            assert ms2.migrated == [] and ms2.migration_conflicts == []
        finally:
            _close(ms2)
        _assert_card(ws_path, "TT", target_db, "BT-TT-001", "提交后旧卡")
        assert _sha(target_db) == moved_sha
        assert _sha(old) == old_sha and _source_attachments(td) == att_before


# ---------- 复查失败：状态不明 → 保留文件并报告 registration_unknown ----------
def test_recheck_failure_after_commit_preserves_file_and_reports_unknown():
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        _make_old_db(old, {"TT": [("BT-TT-001", "复查失败旧卡")]})
        old_sha = _sha(old)
        att_before = _seed_source_attachments(td)
        ws_path = os.path.join(td, "workspaces.json")
        target_db = os.path.join(td, "projects", "TT", "issues.db")
        w = Workspaces(ws_path)
        real_add = w.add

        def add_then_raise(*a, **kw):
            real_add(*a, **kw)
            raise RuntimeError("提交后抛错")

        def broken_get(*a, **kw):
            raise RuntimeError("复查持久层失败")

        w.add = add_then_raise
        w.get = broken_get
        ms = MultiStore(w)
        try:
            assert ms.migrated == [], ms.migrated
            conflicts = list(ms.migration_conflicts)
        finally:
            _close(ms)
        del w.get
        assert any(c.get("code") == "TT" and c.get("reason") == "registration_unknown"
                   for c in conflicts), conflicts
        # 状态不明时必须保留文件；先核实持久登记与文件存在，再查卡片
        _assert_card(ws_path, "TT", target_db, "BT-TT-001", "复查失败旧卡")
        assert _sha(old) == old_sha and _source_attachments(td) == att_before

        ms2 = MultiStore(Workspaces(ws_path))
        try:
            assert ms2.migrated == [] and ms2.migration_conflicts == []
        finally:
            _close(ms2)
        _assert_card(ws_path, "TT", target_db, "BT-TT-001", "复查失败旧卡")


def test_recheck_failure_before_commit_preserves_file_and_reports_unknown():
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        old = os.path.join(td, "bugtavern.db")
        _make_old_db(old, {"TT": [("BT-TT-001", "复查前旧卡")]})
        old_sha = _sha(old)
        att_before = _seed_source_attachments(td)
        ws_path = os.path.join(td, "workspaces.json")
        target_db = os.path.join(td, "projects", "TT", "issues.db")
        w = Workspaces(ws_path)

        def fail_add(*a, **kw):
            raise RuntimeError("登记未提交前抛错")

        def broken_get(*a, **kw):
            raise RuntimeError("复查持久层失败")

        w.add = fail_add
        w.get = broken_get
        ms = MultiStore(w)
        try:
            assert ms.migrated == [], ms.migrated
            conflicts = list(ms.migration_conflicts)
        finally:
            _close(ms)
        del w.get
        assert any(c.get("code") == "TT" and c.get("reason") == "registration_unknown"
                   for c in conflicts), conflicts
        assert Workspaces(ws_path).get("TT") is None, "未登记仍应为未登记"
        assert os.path.isfile(target_db), "状态不明不能按路径误删，应保留文件"
        assert SqliteStore(target_db).get("BT-TT-001").title == "复查前旧卡"
        target_sha = _sha(target_db)
        assert _sha(old) == old_sha and _source_attachments(td) == att_before

        # 重启：目标仍被占用，跳过该冲突项并原样保留文件与源库
        ms2 = MultiStore(Workspaces(ws_path))
        try:
            assert ms2.migrated == [], ms2.migrated
            conflicts2 = list(ms2.migration_conflicts)
            assert ms2.ws_row("TT") is None
        finally:
            _close(ms2)
        assert any(c.get("code") == "TT" and c.get("reason") == "target_exists"
                   for c in conflicts2), conflicts2
        assert _sha(target_db) == target_sha
        assert _sha(old) == old_sha and _source_attachments(td) == att_before


# ---------- 旧误删场景回归：发布库被替换 / 改写后回滚不得按路径误删 ----------
def test_rollback_preserves_replaced_or_edited_target_legacy_scenarios():
    for mode in ("replaced", "edited"):
        with isolated_env(), tempfile.TemporaryDirectory() as td:
            old = os.path.join(td, "bugtavern.db")
            _make_old_db(old, {"TT": [("BT-TT-001", "被替换前旧卡")]})
            old_sha = _sha(old)
            att_before = _seed_source_attachments(td)
            ws_path = os.path.join(td, "workspaces.json")
            target_dir = os.path.join(td, "projects", "TT")
            target_db = os.path.join(target_dir, "issues.db")
            captured = {}
            real_add = Workspaces.add

            def sabotage_add(self, code, name, db, *a, **kw):
                if code != "TT":
                    return real_add(self, code, name, db, *a, **kw)
                if mode == "replaced":
                    backup = db + ".moved-away"
                    os.rename(db, backup)
                    other = SqliteStore(db)
                    other.save(Item(id="BT-TT-001", project="TT", kind="Bug",
                                    title="替换库", status="closed"))
                    del other
                    gc.collect()
                    captured["backup"] = backup
                else:
                    with open(db, "wb") as f:
                        f.write(b"new contents")
                captured["expected_sha"] = _sha(db)
                raise RuntimeError("旧误删复现：" + mode)

            Workspaces.add = sabotage_add
            try:
                ms = MultiStore(Workspaces(ws_path))
                try:
                    assert ms.migrated == [], (mode, ms.migrated)
                    conflicts = list(ms.migration_conflicts)
                    assert ms.ws_row("TT") is None
                finally:
                    _close(ms)
            finally:
                Workspaces.add = real_add
            assert any(c.get("code") == "TT" and c.get("reason") == "rollback_conflict"
                       for c in conflicts), (mode, conflicts)
            assert os.path.isfile(target_db), (mode, "替换 / 改写后的目标不能被误删")
            assert _sha(target_db) == captured["expected_sha"]
            if mode == "replaced":
                assert os.path.isfile(captured["backup"])
                assert SqliteStore(target_db).get("BT-TT-001").title == "替换库"
            else:
                with open(target_db, "rb") as f:
                    assert f.read() == b"new contents"
            assert _sha(old) == old_sha and _source_attachments(td) == att_before
            assert not [n for n in os.listdir(target_dir)
                        if ".migrating-" in n or n.endswith(".tmp")], os.listdir(target_dir)


# ---------- 正常新增 / 移除仓库回归：清单与 removed 标记同一事务 ----------
def test_normal_add_project_regression_and_atomic_tombstone():
    from adapters import system_db as sd
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        ws_path = os.path.join(td, "workspaces.json")
        db1 = os.path.join(td, "repo", "AA", "issues.db")
        w = Workspaces(ws_path)
        w.add("AA", "甲", db1, alias="a", color="#123", repo="r")
        row = Workspaces(ws_path).get("AA")
        assert row is not None and row["name"] == "甲"
        assert _same_db(row["db"], db1)
        assert row["alias"] == "a" and row["repo"] == "r"
        assert w.remove("AA") is True
        w2 = Workspaces(ws_path)
        assert w2.get("AA") is None and "aa" in w2.removed_codes()
        w2.add("AA", "甲二", db1)
        w3 = Workspaces(ws_path)
        assert w3.get("AA")["name"] == "甲二"
        assert "aa" not in w3.removed_codes(), "重新加回必须撤销移除标记"

        # 正常 add 时事务中抛错：登记与撤销标记一起回滚，不留半截状态
        assert w3.remove("AA") is True               # 重新挂上墓碑
        real_remove_rows = sd._removed_remove_rows

        def fail_clear(c, code):
            raise RuntimeError("撤销移除标记失败")

        sd._removed_remove_rows = fail_clear
        try:
            try:
                w3.add("AA", "甲三", db1)
                raise AssertionError("应向上抛错")
            except RuntimeError:
                pass
        finally:
            sd._removed_remove_rows = real_remove_rows
        w4 = Workspaces(ws_path)
        assert w4.get("AA") is None, "事务失败后不能留下已登记项目"
        assert "aa" in w4.removed_codes(), "事务失败后不能提前撤掉移除标记"
        w4.add("AA", "甲三", db1)
        w5 = Workspaces(ws_path)
        assert w5.get("AA")["name"] == "甲三"
        assert "aa" not in w5.removed_codes()


def test_workspaces_remove_tombstone_rolls_back_together():
    from adapters import system_db as sd
    with isolated_env(), tempfile.TemporaryDirectory() as td:
        ws_path = os.path.join(td, "workspaces.json")
        db1 = os.path.join(td, "repo", "AA", "issues.db")
        w = Workspaces(ws_path)
        w.add("AA", "甲", db1)
        real_add_row = sd._removed_add_row

        def fail_add(c, code):
            raise RuntimeError("落移除标记失败")

        sd._removed_add_row = fail_add
        try:
            try:
                w.remove("AA")
                raise AssertionError("应向上抛错")
            except RuntimeError:
                pass
        finally:
            sd._removed_add_row = real_add_row
        w2 = Workspaces(ws_path)
        assert w2.get("AA") is not None, "落标记失败时不能提前摘掉项目"
        assert "aa" not in w2.removed_codes()
        assert w2.remove("AA") is True
        w3 = Workspaces(ws_path)
        assert w3.get("AA") is None
        assert "aa" in w3.removed_codes()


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
