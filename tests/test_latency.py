# -*- coding: utf-8 -*-
"""业务操作内的凭证检查、system.db 只读缓存与周报批量事件。

只验证正确性（缓存不串操作、写入后立即失效、凭证仍按库保护、周报重开说明不变）。
全部隔离临时目录 + 合成数据，不碰真实配置 / 台账。
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from _isolation import isolated_env                               # noqa: E402


def test_guard_safe_cache_is_scoped_to_one_operation():
    from adapters import data_dir as dd
    with isolated_env(data_dir=True, repo_root=True) as root:
        fake = os.path.join(root, "vault", "A", "issues.db")
        calls = []
        orig = dd._resolve_open_credential

        def counting(path):
            calls.append(path)
            return orig(path)

        dd._resolve_open_credential = counting
        try:
            with dd.hold_current_data_dir():
                dd.guard_open_credential(fake)
                dd.guard_open_credential(fake)
                dd.guard_open_credential(os.path.normcase(fake))
            assert len(calls) == 1, calls           # 同一操作内只扫一次
            dd.guard_open_credential(fake)
            assert len(calls) == 2, calls           # 操作外不缓存
        finally:
            dd._resolve_open_credential = orig


def test_new_credential_is_still_enforced_in_next_operation():
    from adapters import data_dir as dd
    with isolated_env(data_dir=True, repo_root=True) as root:
        target = os.path.join(root, "credroot")
        folder = os.path.join(target, "projects", "A")
        os.makedirs(folder)
        db = os.path.join(folder, "issues.db")
        with open(db, "wb") as f:
            f.write(b"sqlite placeholder")
        with dd.hold_current_data_dir():
            dd.guard_open_credential(db)          # 无凭证 → 本次操作缓存 safe
        cred = {"version": 1, "id": "test-cred", "from": root,
                "dbs": ["projects/A/issues.db"]}
        with open(os.path.join(target, dd.OPEN_CREDENTIAL), "w", encoding="utf-8") as f:
            json.dump(cred, f, ensure_ascii=False)
        side = db + "-journal"
        with open(side, "wb") as f:
            f.write(b"\x00" * 8 + b"private")
        with dd.hold_current_data_dir():
            try:
                dd.guard_open_credential(db)
            except ValueError as e:
                assert "未归属" in str(e)
            else:
                raise AssertionError("新凭证 + 私有侧车必须在下一个操作仍被拒绝")
        with open(side, "rb") as f:
            assert f.read().endswith(b"private")
        os.remove(side)
        with dd.hold_current_data_dir():
            dd.guard_open_credential(db)          # 无侧车放行


def test_system_db_read_cache_scoped_and_invalidated_by_writes():
    from adapters import data_dir as dd
    from adapters import system_db as sdb
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    with isolated_env(data_dir=True, repo_root=True) as root:
        with dd.hold_current_data_dir():
            us = UserSettings()
            us.save(user_name="alice")
        calls = {"n": 0}
        orig = sdb._connect

        def counting(path):
            calls["n"] += 1
            return orig(path)

        sdb._connect = counting
        try:
            with dd.hold_current_data_dir():
                a = sdb.SystemDB().settings_all()
                n1 = calls["n"]
                b = sdb.SystemDB().settings_all()
                assert calls["n"] == n1, "同一操作内第二次读取应命中缓存"
                assert a is not b and a == b
                a["_mutated"] = True
                assert "_mutated" not in sdb.SystemDB().settings_all(), "缓存不能被调用方改动污染"
                UserSettings().save(locale="en")
                assert UserSettings().load()["locale"] == "en", "写入后缓存必须立即失效"
                ws = Workspaces()
                before = [r["code"] for r in ws.load()]
                ws.add("P", "P", os.path.join(root, "repoP", "issues.db"))
                assert "P" in [r["code"] for r in Workspaces().load()]
                assert "P" not in before
            n_after_op = calls["n"]
            sdb.SystemDB().settings_all()
            assert calls["n"] > n_after_op, "操作锁外不应复用 system.db 缓存"
        finally:
            sdb._connect = orig


def test_week_report_reopened_uses_bulk_events_and_keeps_semantics():
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from core.items.use_case import ItemBoard
    from core.projects.model import Project
    from core.reports.use_case import Reporter
    with isolated_env(data_dir=True, repo_root=True):
        us = UserSettings()
        us.save(user_name="alice")
        ms = MultiStore()
        with ms.actor_scope("alice"):
            ms.add_project(Project(code="A", name="A"))
        now = {"t": "2026-12-01T10:00:00"}
        board = ItemBoard(ms, lambda: now["t"])
        it = board.create("A", "reopen me", actor="alice", owner="alice")
        now["t"] = "2026-12-02T10:00:00"
        board.move(it.id, "closed", actor="alice", project="A")
        now["t"] = "2026-12-03T10:00:00"
        board.move(it.id, "new", actor="alice", project="A")
        with ms.actor_scope("alice"):
            rep = Reporter(ms).week("2026-12-01", "2026-12-07", project="A",
                                    as_of="2026-12-07")
            assert [i.id for i in rep.reopened] == [it.id]
            rep_all = Reporter(ms).week("2026-12-01", "2026-12-07", as_of="2026-12-07")
            assert [i.id for i in rep_all.reopened] == [it.id]
            other = Reporter(ms).week("2026-12-10", "2026-12-16")
            assert other.reopened == []
            rows = ms.events_between("2026-12-01", "2026-12-07", project="A",
                                     kinds=["status"])
            assert any(iid == it.id and ev.kind == "status" for _p, iid, ev in rows)


def test_events_for_items_matches_single_item_events():
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from core.items.use_case import ItemBoard
    from core.projects.model import Project
    with isolated_env(data_dir=True, repo_root=True):
        us = UserSettings()
        us.save(user_name="alice")
        ms = MultiStore()
        ms.add_user("bob")
        with ms.actor_scope("alice"):
            ms.add_project(Project(code="A", name="A"))
            ms.add_member("A", "bob")
        now = {"t": "2026-12-01T10:00:00"}
        board = ItemBoard(ms, lambda: now["t"])
        a = board.create("A", "card one", actor="alice", owner="alice")
        b = board.create("A", "card two", actor="alice", owner="alice")
        board.comment(a.id, "note a", actor="bob", project="A")
        board.comment(b.id, "note b", actor="bob", project="A")
        with ms.actor_scope("alice"):
            bulk = ms.events_for_items([a, b])
            for it in (a, b):
                assert bulk[(it.project, it.id)] == ms.events(it.id, project=it.project)
            assert (a.project, "#999") not in bulk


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
