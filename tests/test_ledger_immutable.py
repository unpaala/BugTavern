# -*- coding: utf-8 -*-
"""台账纪律（2026-12-05 用户定）：事件只追加 + 更正只走 reattribute + 移除项目不碰库文件。

三个都是**回归护栏**：以后谁想「批量改历史署名」或「删库文件抄近路」，这里先红。
用临时目录，不碰真数据。
"""
from __future__ import annotations

import contextlib
import gc
import os
import shutil
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from adapters.multi_store import MultiStore                          # noqa: E402
from adapters.workspaces import Workspaces                           # noqa: E402
from core.items.use_case import ItemBoard                            # noqa: E402
from core.projects.model import Project                              # noqa: E402


@contextlib.contextmanager
def _tmpdir():
    """临时目录：清理失败不算测试失败（Windows 上 sqlite 句柄回收慢是环境噪音）。"""
    td = tempfile.mkdtemp(prefix="bt_ledger_")
    try:
        yield td
    finally:
        shutil.rmtree(td, ignore_errors=True)


def _store(td: str) -> MultiStore:
    return MultiStore(Workspaces(os.path.join(td, "workspaces.json")))


def _close(ms: MultiStore) -> None:
    ms._cache.clear()
    gc.collect()


def _setup(td: str):
    ms = _store(td)
    db = ms.add_project(Project(code="ledger", name="台账纪律"),
                        db_path=os.path.join(td, "proj"))
    p = ms.ws_row("ledger") and type("P", (), {"code": "ledger", "name": "台账纪律"})()
    assert db and p
    board = ItemBoard(ms, lambda: "2026-12-05T10:00:00")
    item = board.create(p.code, "一条测试卡", actor="agent:Scout", owner="我")
    return ms, board, p, item


def test_events_cannot_be_updated():
    """UPDATE events 必须被触发器挡住（不许改写历史）。"""
    with _tmpdir() as td:
        ms, board, p, item = _setup(td)
        db = ms.ws_row(p.code)["db"]
        con = sqlite3.connect(db)
        try:
            try:
                con.execute("UPDATE events SET actor='Scout' WHERE actor='agent:Scout'")
                con.commit()
                raise AssertionError("UPDATE events 居然成功了 —— 触发器没生效")
            except sqlite3.Error as e:
                assert "只追加" in str(e), "报错文案要能一眼看懂：%s" % e
        finally:
            con.close()
            _close(ms)


def test_events_cannot_be_deleted():
    """DELETE events 同样被挡住（不许删历史）。"""
    with _tmpdir() as td:
        ms, board, p, item = _setup(td)
        db = ms.ws_row(p.code)["db"]
        con = sqlite3.connect(db)
        try:
            try:
                con.execute("DELETE FROM events WHERE item_id=?", (item.id,))
                con.commit()
                raise AssertionError("DELETE events 居然成功了 —— 触发器没生效")
            except sqlite3.Error as e:
                assert "只追加" in str(e), "报错文案要能一眼看懂：%s" % e
        finally:
            con.close()
            _close(ms)


def test_reattribute_appends_correction_and_keeps_history():
    """更正署名 = 追加 correction 事件；旧事件的 actor 一个字不改。"""
    with _tmpdir() as td:
        ms, board, p, item = _setup(td)
        item0, events0 = board.show(item.id, project=p.code)
        before = [(e.kind, e.actor) for e in events0]

        ev = board.reattribute(item.id, reason="署名口径统一：不带 agent: 前缀",
                               project=p.code, actor="Scout")
        assert ev.kind == "correction"
        assert ev.payload["old_actor"] == "agent:Scout"
        assert ev.payload["new_actor"] == "Scout"
        assert "署名口径" in ev.payload["reason"]

        item1, events1 = board.show(item.id, project=p.code)
        after = [(e.kind, e.actor) for e in events1]
        assert after[:len(before)] == before, "历史事件被改动了：%s → %s" % (before, after)
        assert after[-1] == ("correction", "Scout")
        assert item1.author == "Scout", "条目当前署名要跟着更正"
        _close(ms)


def test_reattribute_rejects_empty_reason_and_noop():
    with _tmpdir() as td:
        ms, board, p, item = _setup(td)
        for kwargs, why in (({"reason": "", "actor": "Scout"}, "没写原因"),
                            ({"reason": "x", "actor": ""}, "没给新署名"),
                            ({"reason": "x", "actor": "agent:Scout"}, "跟原来一样")):
            try:
                board.reattribute(item.id, project=p.code, **kwargs)
                raise AssertionError("应该被拒绝：%s" % why)
            except ValueError:
                pass
        _close(ms)


def test_project_remove_keeps_db_file():
    """remove 只摘清单，**不许**碰磁盘库文件（物理删除归用户/ purge）。"""
    with _tmpdir() as td:
        ms, board, p, item = _setup(td)
        db = ms.ws_row(p.code)["db"]
        assert os.path.isfile(db)
        ms.remove_project(p.code)
        assert os.path.isfile(db), "remove_project 把库文件删掉了 —— 数据是用户的"
        assert not ms.ws_row(p.code), "清单里应该已经没有了"
        _close(ms)


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("✓ %s" % name)
            except Exception as e:                      # noqa: BLE001
                fails += 1
                print("✗ %s → %s: %s" % (name, type(e).__name__, e))
    print("\n%s" % ("全部通过" if not fails else "%d 项失败" % fails))
    sys.exit(1 if fails else 0)
