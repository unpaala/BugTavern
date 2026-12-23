# -*- coding: utf-8 -*-
"""旧库迁移：四个文本字段并进 description，area 并进 tags。用临时库，不碰真数据。"""
from __future__ import annotations

import gc
import os
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from adapters.sqlite_repo import SqliteStore                       # noqa: E402

OLD_ITEMS = """
CREATE TABLE items (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, kind TEXT NOT NULL,
    title TEXT NOT NULL, status TEXT NOT NULL, severity TEXT DEFAULT '',
    priority TEXT DEFAULT '', area TEXT DEFAULT '', env TEXT DEFAULT '',
    repro TEXT DEFAULT '', expected TEXT DEFAULT '', actual TEXT DEFAULT '',
    owner TEXT DEFAULT '', due TEXT DEFAULT '', tags TEXT DEFAULT '[]',
    links TEXT DEFAULT '[]', seq INTEGER NOT NULL, created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT '', closed_at TEXT DEFAULT ''
);
"""


def test_old_text_fields_merge_into_description_and_area_into_tags():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "issues.db")
        c = sqlite3.connect(path)
        c.executescript(OLD_ITEMS)
        c.execute(
            "INSERT INTO items (id, project, kind, title, status, area, env, repro,"
            " expected, actual, tags, links, seq) VALUES"
            " ('#1','WY','bug','t','new','导出','Win11','点按钮','完整导出','少一行',"
            " '[]','[]',1)")
        c.commit()
        c.close()

        st = SqliteStore(path)
        it = st.get("#1")
        assert it is not None
        assert it.description == "环境：\nWin11\n\n复现：\n点按钮\n\n期望：\n完整导出\n\n实际：\n少一行"
        assert "导出" in it.tags
        assert "导出" in st.list_tags()

        # 再开一次不能重复追加
        st2 = SqliteStore(path)
        it2 = st2.get("#1")
        assert it2.description == it.description
        assert it2.tags == it.tags
        del st2, st                     # Windows：连接不显式回收会锁住临时库
        gc.collect()


OLD_EVENTS = """
CREATE TABLE events (
    rowid_ INTEGER PRIMARY KEY AUTOINCREMENT, item_id TEXT NOT NULL,
    at TEXT NOT NULL, kind TEXT NOT NULL, actor TEXT DEFAULT 'user',
    payload TEXT DEFAULT '{}'
);
CREATE TABLE attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, item_id TEXT NOT NULL, name TEXT NOT NULL,
    rel_path TEXT NOT NULL, mime TEXT DEFAULT '', size INTEGER DEFAULT 0,
    is_image INTEGER DEFAULT 0, added_at TEXT DEFAULT '', added_by TEXT DEFAULT ''
);
"""


def test_numbering_restarts_and_types_and_attachment_folders_move():
    """旧全局编号 #5 / #9 → 本项目 #1 / #2；附件目录跟着搬；旧 kind 进类型清单。"""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "issues.db")
        c = sqlite3.connect(path)
        c.executescript(OLD_ITEMS + OLD_EVENTS)
        c.execute("INSERT INTO items (id, project, kind, title, status, tags, links, seq)"
                  " VALUES ('#5','WY','bug','A','new','[]','[]',5)")
        c.execute("INSERT INTO items (id, project, kind, title, status, tags, links, seq)"
                  " VALUES ('#9','WY','task','B','new','[]','[]',9)")
        c.execute("INSERT INTO events (item_id, at, kind, payload)"
                  " VALUES ('#5','2026-12-01T10:00:00','created','{}')")
        c.execute("INSERT INTO attachments (item_id, name, rel_path, size)"
                  " VALUES ('#5','a.txt','attachments/5/01_a.txt',5)")
        c.commit()
        c.close()
        old_dir = os.path.join(td, "attachments", "5")
        os.makedirs(old_dir)
        with open(os.path.join(old_dir, "01_a.txt"), "wb") as f:
            f.write(b"hello")

        st = SqliteStore(path)
        a, b = st.get("#1"), st.get("#2")
        assert a and b and (a.title, b.title) == ("A", "B")
        assert a.kind == "Bug" and b.kind == "Task"
        assert st.list_types() == ["Bug", "Task"]
        assert [e.kind for e in st.events("#1")] == ["created"]
        att = st.list_attachments("#1")[0]
        assert att["rel_path"] == "attachments/1/01_a.txt"
        assert os.path.isfile(os.path.join(td, "attachments", "1", "01_a.txt"))
        assert not os.path.isdir(old_dir)

        # 再开一次不重复搬
        st2 = SqliteStore(path)
        assert st2.get("#1").title == "A" and st2.list_types() == ["Bug", "Task"]
        assert len(st2.list_attachments("#1")) == 1
        del st2, st
        gc.collect()


def test_author_column_is_added_and_backfilled_from_first_event():
    """旧库没有 author 列：补列后用最早一条事件的 actor 当作者。"""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "issues.db")
        c = sqlite3.connect(path)
        c.executescript(OLD_ITEMS)
        c.execute(
            "CREATE TABLE events (rowid_ INTEGER PRIMARY KEY AUTOINCREMENT,"
            " item_id TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL,"
            " actor TEXT DEFAULT 'user', payload TEXT DEFAULT '{}')")
        c.execute(
            "INSERT INTO items (id, project, kind, title, status, tags, links, seq)"
            " VALUES ('#1','WY','Bug','t','new','[]','[]',1)")
        c.execute("INSERT INTO events (item_id, at, kind, actor, payload) VALUES"
                  " ('#1','2026-12-01T10:00:00','created','demo-user','{}')")
        c.execute("INSERT INTO events (item_id, at, kind, actor, payload) VALUES"
                  " ('#1','2026-12-01T11:00:00','comment','agent:owl','{}')")
        c.commit()
        c.close()

        st = SqliteStore(path)
        assert st.get("#1").author == "demo-user"
        del st
        gc.collect()


if __name__ == "__main__":
    test_old_text_fields_merge_into_description_and_area_into_tags()
    print("✓ test_old_text_fields_merge_into_description_and_area_into_tags")
    test_numbering_restarts_and_types_and_attachment_folders_move()
    print("✓ test_numbering_restarts_and_types_and_attachment_folders_move")
    test_author_column_is_added_and_backfilled_from_first_event()
    print("✓ test_author_column_is_added_and_backfilled_from_first_event")
