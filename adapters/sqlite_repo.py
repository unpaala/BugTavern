# -*- coding: utf-8 -*-
"""☆外部：SQLite 实现（条目 / 事件 / 附件 / 项目标签 / 卡片类型）。纯标准库。

一个项目 = 一个这样的库文件；条目编号在**项目内**从 `#1` 递增，
跨项目可以重号，所以上层操作编号时必须带项目。
附件真身落在库文件旁边的 `attachments/<编号>/` 里，库里只存相对路径 + 元数据。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from typing import Sequence

from core.items.model import Event, Item, format_item_id, seq_of
from core.projects.catalog import DEFAULT_TEMPLATE_TYPES
from core.projects.model import Project

_BADNAME = re.compile(r'[\x00-\x1f\\/:*?"<>|]')


def _safe_label(item_id: str) -> str:
    """条目编号 → 安全的文件夹名。"""
    return _BADNAME.sub("_", str(item_id).lstrip("#")).strip(" .") or "item"

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    repo_path TEXT DEFAULT '',
    note TEXT DEFAULT '',
    alias TEXT DEFAULT '',
    created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    author TEXT DEFAULT '',
    description TEXT DEFAULT '',
    status TEXT NOT NULL,
    severity TEXT DEFAULT '',
    priority TEXT DEFAULT '',
    area TEXT DEFAULT '',
    env TEXT DEFAULT '',
    repro TEXT DEFAULT '',
    expected TEXT DEFAULT '',
    actual TEXT DEFAULT '',
    owner TEXT DEFAULT '',
    due TEXT DEFAULT '',
    tags TEXT DEFAULT '[]',
    links TEXT DEFAULT '[]',
    seq INTEGER NOT NULL,
    created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT '',
    closed_at TEXT DEFAULT '',
    moved_from_project TEXT DEFAULT '',
    moved_from_id TEXT DEFAULT '',
    moved_to_project TEXT DEFAULT '',
    moved_to_id TEXT DEFAULT '',
    moved_at TEXT DEFAULT '',
    moved_by TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_items_project ON items(project, status);
CREATE INDEX IF NOT EXISTS idx_items_updated ON items(updated_at);
CREATE TABLE IF NOT EXISTS events (
    rowid_ INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT NOT NULL,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    actor TEXT DEFAULT 'user',
    payload TEXT DEFAULT '{}',
    origin_project TEXT DEFAULT '',
    origin_item_id TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_events_item ON events(item_id);
CREATE INDEX IF NOT EXISTS idx_events_at ON events(at);
CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT NOT NULL,
    name TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    mime TEXT DEFAULT '',
    size INTEGER DEFAULT 0,
    is_image INTEGER DEFAULT 0,
    added_at TEXT DEFAULT '',
    added_by TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_attachments_item ON attachments(item_id);
CREATE TABLE IF NOT EXISTS evidence (
    rowid_ INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT NOT NULL,
    path TEXT NOT NULL,
    note TEXT DEFAULT '',
    added_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS tags (
    name TEXT PRIMARY KEY,
    pos INTEGER,
    description TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS types (
    name TEXT PRIMARY KEY,
    pos INTEGER,
    description TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS members (
    name TEXT PRIMARY KEY,
    added_at TEXT DEFAULT '',
    pos INTEGER
);
CREATE TABLE IF NOT EXISTS meta (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transfers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT NOT NULL,
    direction TEXT NOT NULL,
    other_project TEXT NOT NULL,
    other_item_id TEXT NOT NULL,
    actor TEXT DEFAULT '',
    at TEXT NOT NULL DEFAULT '',
    attachments INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_transfers_item ON transfers(item_id);
"""

COLUMNS = ("id", "project", "kind", "title", "author", "description", "status", "priority", "area",
           "env", "repro", "expected", "actual", "owner", "due", "tags", "links", "seq",
           "created_at", "updated_at", "closed_at",
           "moved_from_project", "moved_from_id", "moved_to_project", "moved_to_id",
           "moved_at", "moved_by")


def data_dir() -> str:
    """当前系统数据目录（BT_DATA_DIR → 指针 → %LOCALAPPDATA%\\BugTavern_System；旧版默认兼容）。

不再顺手建空 `evidence/` 目录（旧表只读兼容，没数据就不需要目录）。
    """
    from . import data_dir as data_dir_mod
    return data_dir_mod.ensure_data_dir()


def id_seq(item_id: str) -> int:
    """`#12` → 12；老编号 `BT-WY-012` → 12；认不出 → 0。"""
    s = seq_of(item_id)
    if s is not None:
        return s
    tail = str(item_id or "").rsplit("-", 1)[-1]
    try:
        return int(tail)
    except (TypeError, ValueError):
        return 0


class _CloseConn:
    """`with SqliteStore._conn as c:` 的包装：退出时提交 / 回滚并**关闭连接**。

 sqlite3.Connection 自带上下文只提交不关闭；Windows 上残留句柄会让临时目录 / 迁移清理报占用。
    """

    def __init__(self, path: str, timeout: float = 10):
        from . import data_dir as data_dir_mod
        data_dir_mod.guard_open_credential(path)
        self._c = sqlite3.connect(path, timeout=timeout)
        self._c.row_factory = sqlite3.Row

    def __enter__(self):
        return self._c

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self._c.commit()
            else:
                self._c.rollback()
        finally:
            self._c.close()
        return False


class SqliteStore:
    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(data_dir(), "bugtavern.db")
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self._lock = threading.Lock()
        with self._conn() as c:
            # Seed only a new database. Reopening a customized or legacy ledger
            # must never restore types that its owner removed.
            fresh = not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
            c.executescript(SCHEMA)
            if fresh:
                c.executemany("INSERT OR IGNORE INTO types (name, pos, description) VALUES (?, ?, ?)",
                              [(name, pos, desc) for pos, (name, desc) in enumerate(DEFAULT_TEMPLATE_TYPES)])
            self._migrate(c)
        # 建表 / 迁移 / 提交全部成功并关闭连接后，才持久解除本库的待首开记录
        from . import data_dir as _data_dir_mod
        _data_dir_mod.mark_db_opened_verified(self.path)

    # 状态从 10 个精简到 4 个（Open / In Progress / Blocked / Closed）。
    # 旧值就地折算，跑多少遍都一样（只改旧值，新值不动）。
    LEGACY_STATUS = {
        "triaged": "new",
        "fixed": "closed", "verified": "closed",
        "duplicate": "closed", "cannot_repro": "closed", "wontfix": "closed",
    }
    NUMBERING_VERSION = "per_project_v1"

    def _migrate(self, c) -> None:
        # 台账只追加 —— 事件内容禁改禁删。
        # 为什么用触发器而不是"靠自觉"：改历史在 SQLite 层就非法，任何 agent/脚本都绕不过；
        # 署名写错了走 `bt reattribute`（追加 correction 事件），不改旧行。
        # 注意 UPDATE 只锁**内容列**（at / kind / actor / payload）：
        # 迁移时改 item_id 这种「结构列」要放行，否则老库重编号会整个卡住
        # （实测 test_storage_migration 就是这么被挡住的）。
        c.executescript("""
CREATE TRIGGER IF NOT EXISTS ev_no_update BEFORE UPDATE OF at, kind, actor, payload ON events
BEGIN
    SELECT RAISE(ABORT, '事件只追加，不许改写历史（署名错了用 bt reattribute 追加更正）');
END;
CREATE TRIGGER IF NOT EXISTS ev_no_delete BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, '事件只追加，不许删除历史（要清理整库请用户自己决定）');
END;
""")
        for old, new in self.LEGACY_STATUS.items():
            c.execute("UPDATE items SET status=? WHERE status=?", (new, old))
        # 老库没有 alias 列，补上（SQLite 不支持 ADD COLUMN IF NOT EXISTS，先查 pragma）
        cols = {r["name"] for r in c.execute("PRAGMA table_info(projects)")}
        if "alias" not in cols:
            c.execute("ALTER TABLE projects ADD COLUMN alias TEXT DEFAULT ''")
        # 描述合并字段。旧库补列后，把 env / repro / expected / actual
        # 一次性并进 description；area 并进 tags（模块 / 测试项改用标签）。
        item_cols = {r["name"] for r in c.execute("PRAGMA table_info(items)")}
        if "description" not in item_cols:
            c.execute("ALTER TABLE items ADD COLUMN description TEXT DEFAULT ''")
        # 卡片作者。旧库补列后，用最早一条事件的 actor 回填（建卡人）。
        if "author" not in item_cols:
            c.execute("ALTER TABLE items ADD COLUMN author TEXT DEFAULT ''")
        c.execute(
            "UPDATE items SET author=(SELECT actor FROM events WHERE events.item_id=items.id"
            " ORDER BY rowid_ LIMIT 1) WHERE (author IS NULL OR author='')"
            " AND EXISTS (SELECT 1 FROM events WHERE events.item_id=items.id)")
        self._merge_legacy_text(c)
        self._fold_area_into_tags(c)
        # 项目自己的卡片类型；编号改成项目内从 #1 开始。
        self._migrate_types(c)
        self._migrate_numbering(c)
        # 类型 / 标签 / 成员可拖动排序 —— 旧库补 pos 列。
        for table in ("tags", "types", "members"):
            self._ensure_pos(c, table)
        # 类型 / 标签带一句简短描述；老库补列，已存在的先留空
        for table in ("tags", "types"):
            self._ensure_description(c, table)
        # 跨仓库转移的移动记录 / 历史来源列；老库补列不丢数据
        item_cols = {r["name"] for r in c.execute("PRAGMA table_info(items)")}
        for col in ("moved_from_project", "moved_from_id", "moved_to_project", "moved_to_id",
                    "moved_at", "moved_by"):
            if col not in item_cols:
                c.execute("ALTER TABLE items ADD COLUMN %s TEXT DEFAULT ''" % col)
        event_cols = {r["name"] for r in c.execute("PRAGMA table_info(events)")}
        for col in ("origin_project", "origin_item_id"):
            if col not in event_cols:
                c.execute("ALTER TABLE events ADD COLUMN %s TEXT DEFAULT ''" % col)
        # 复制的历史来源列同样属于事件内容，只追加 / 禁改写；
        # 只在缺失时建一次，避免普通重开库也改写文件。
        # transfers 记下附件数，跨库提交后进程硬退出时重试可据此重建审计；
        # 旧表补列默认 -1（未知），时回退读当前目标附件数。
        tcols = {r["name"] for r in c.execute("PRAGMA table_info(transfers)")}
        if "attachments" not in tcols:
            c.execute("ALTER TABLE transfers ADD COLUMN attachments INTEGER NOT NULL DEFAULT -1")
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='trigger'"
                         " AND name='ev_no_update_origin'").fetchone():
            c.execute("""
CREATE TRIGGER ev_no_update_origin
BEFORE UPDATE OF origin_project, origin_item_id ON events
BEGIN
    SELECT RAISE(ABORT, '事件只追加，不许改写历史（署名错了用 bt reattribute 追加更正）');
END;
""")

    @staticmethod
    def _ensure_pos(c, table: str) -> None:
        """给清单表补 pos 排序列；只回填 pos IS NULL 的旧行，不覆盖用户排好的顺序。"""
        cols = {r["name"] for r in c.execute("PRAGMA table_info(%s)" % table)}
        if "pos" not in cols:
            c.execute("ALTER TABLE %s ADD COLUMN pos INTEGER" % table)
        mx = c.execute("SELECT COALESCE(MAX(pos), -1) FROM %s" % table).fetchone()[0]
        for off, r in enumerate(
                c.execute("SELECT name FROM %s WHERE pos IS NULL ORDER BY name" % table), 1):
            c.execute("UPDATE %s SET pos=? WHERE name=?" % table, (int(mx) + off, r["name"]))

    @staticmethod
    def _ensure_description(c, table: str) -> None:
        cols = {r["name"] for r in c.execute("PRAGMA table_info(%s)" % table)}
        if "description" not in cols:
            c.execute("ALTER TABLE %s ADD COLUMN description TEXT DEFAULT ''" % table)

    @staticmethod
    def _merge_legacy_text(c) -> None:
        """description 为空的老条目：把四个旧文本字段拼进去。跑多少遍都一样。"""
        labels = (("环境", "env"), ("复现", "repro"), ("期望", "expected"), ("实际", "actual"))
        for r in c.execute("SELECT id, description, env, repro, expected, actual FROM items"):
            if str(r["description"] or "").strip():
                continue
            parts = []
            for label, key in labels:
                val = str(r[key] or "").strip()
                if val:
                    parts.append("%s：\n%s" % (label, val))
            if parts:
                c.execute("UPDATE items SET description=? WHERE id=?",
                          ("\n\n".join(parts), r["id"]))

    @staticmethod
    def _fold_area_into_tags(c) -> None:
        """老条目的 area（模块 / 测试项）并进 tags，并登记到项目标签清单。"""
        catalog = set()
        for r in c.execute("SELECT id, area, tags FROM items WHERE area IS NOT NULL AND area != ''"):
            area = str(r["area"] or "").strip()
            if not area:
                continue
            try:
                tags = json.loads(r["tags"] or "[]")
            except (TypeError, ValueError):
                tags = []
            if not isinstance(tags, list):
                tags = []
            tags = [str(t) for t in tags]
            if area not in tags:
                tags.append(area)
                c.execute("UPDATE items SET tags=? WHERE id=?",
                          (json.dumps(tags, ensure_ascii=False), r["id"]))
            catalog.add(area)
        for name in catalog:
            c.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (name,))

    @staticmethod
    def _migrate_types(c) -> None:
        """旧 kind 归一成 Bug / Task，登记进项目类型清单；旧库若没有任何类型则补 Bug。"""
        c.execute("UPDATE items SET kind=trim(kind) WHERE kind IS NOT NULL AND kind != trim(kind)")
        c.execute("UPDATE items SET kind='Bug' WHERE kind='bug'")
        c.execute("UPDATE items SET kind='Task' WHERE kind='task'")
        for r in c.execute("SELECT DISTINCT kind FROM items WHERE kind IS NOT NULL AND kind != ''"):
            c.execute("INSERT OR IGNORE INTO types (name) VALUES (?)", (str(r["kind"]),))
        n = c.execute("SELECT COUNT(*) AS n FROM types").fetchone()["n"]
        if not int(n):
            c.execute("INSERT INTO types (name) VALUES ('Bug')")

    def _migrate_numbering(self, c) -> None:
        """一次性把条目编号改成项目内 #1..#n；连事件 / 附件元数据 / 附件目录一起搬。"""
        row = c.execute("SELECT v FROM meta WHERE k='numbering'").fetchone()
        if row and row["v"] == self.NUMBERING_VERSION:
            return
        rows = c.execute("SELECT id FROM items ORDER BY seq, created_at, id").fetchall()
        base = os.path.dirname(os.path.abspath(self.path))
        for i, r in enumerate(rows, 1):
            old_id, new_id = r["id"], format_item_id(i)
            if old_id == new_id:
                c.execute("UPDATE items SET seq=? WHERE id=?", (i, old_id))
                continue
            self._move_attachment_dir(c, base, old_id, new_id)
            c.execute("UPDATE items SET id=?, seq=? WHERE id=?", (new_id, i, old_id))
            for t in ("events", "attachments", "evidence"):
                c.execute("UPDATE %s SET item_id=? WHERE item_id=?" % t, (new_id, old_id))
        c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('numbering', ?)",
                  (self.NUMBERING_VERSION,))

    @staticmethod
    def _move_attachment_dir(c, base: str, old_id: str, new_id: str) -> None:
        old_label, new_label = _safe_label(old_id), _safe_label(new_id)
        if old_label == new_label:
            return
        old_dir = os.path.join(base, "attachments", old_label)
        new_dir = os.path.join(base, "attachments", new_label)
        if os.path.isdir(old_dir):
            if not os.path.exists(new_dir):
                os.makedirs(os.path.dirname(new_dir), exist_ok=True)
                os.replace(old_dir, new_dir)
            else:
                os.makedirs(new_dir, exist_ok=True)
                for fn in os.listdir(old_dir):
                    src = os.path.join(old_dir, fn)
                    dst = os.path.join(new_dir, fn)
                    if os.path.exists(dst):
                        stem, ext = os.path.splitext(fn)
                        n = 1
                        while os.path.exists(dst):
                            dst = os.path.join(new_dir, "%s_%d%s" % (stem, n, ext))
                            n += 1
                    os.replace(src, dst)
                try:
                    os.rmdir(old_dir)
                except OSError:
                    pass
        old_prefix = "attachments/%s/" % old_label
        new_prefix = "attachments/%s/" % new_label
        for a in c.execute("SELECT id, rel_path FROM attachments WHERE item_id=?", (old_id,)):
            rel = str(a["rel_path"] or "")
            if rel.startswith(old_prefix):
                c.execute("UPDATE attachments SET rel_path=? WHERE id=?",
                          (new_prefix + rel[len(old_prefix):], a["id"]))

    def _conn(self):
        return _CloseConn(self.path)

    # ---------- 条目 ----------
    def next_id(self, project: str) -> str:
        """项目内发号：库内最大编号 +1。跨项目可以重号；转移后源卡保留，旧号永不复用。"""
        with self._lock, self._conn() as c:
            row = c.execute("SELECT COALESCE(MAX(seq),0) AS m FROM items").fetchone()
            return format_item_id(int(row["m"]) + 1)

    def max_seq(self) -> int:
        """该项目当前最大编号（只读；跨仓库转移的资格 / 目标发号用）。"""
        with self._conn() as c:
            row = c.execute("SELECT COALESCE(MAX(seq),0) AS m FROM items").fetchone()
        return int(row["m"] or 0)

    def list_transfers(self, item_id: str | None = None,
                       direction: str | None = None) -> list[dict]:
        """转移记录。"""
        sql, args = "SELECT * FROM transfers WHERE 1=1", []
        if item_id:
            sql += " AND item_id=?"; args.append(str(item_id))
        if direction:
            sql += " AND direction=?"; args.append(str(direction))
        sql += " ORDER BY id"
        with self._conn() as c:
            rows = c.execute(sql, tuple(args)).fetchall()
        out = []
        for r in rows:
            d = {k: r[k] for k in r.keys()}
            d["id"] = int(d.get("id") or 0)
            try:
                d["attachments"] = int(d.get("attachments") if d.get("attachments") is not None else -1)
            except (TypeError, ValueError):
                d["attachments"] = -1
            out.append(d)
        return out

    def save(self, item: Item) -> None:
        vals = self._row(item, id_seq(item.id))
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO items (%s) VALUES (%s)"
                      % (",".join(COLUMNS), ",".join("?" * len(COLUMNS))),
                      tuple(vals[k] for k in COLUMNS))

    def update(self, item: Item) -> None:
        vals = self._row(item, id_seq(item.id))
        keys = [k for k in COLUMNS if k != "id"]
        with self._lock, self._conn() as c:
            c.execute("UPDATE items SET %s WHERE id=?" % ",".join("%s=?" % k for k in keys),
                      tuple(vals[k] for k in keys) + (item.id,))

    def get(self, item_id: str) -> Item | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return self._item(row) if row else None

    def query(self, project: str | None = None, kind: str | None = None,
              statuses: Sequence[str] | None = None, owner: str | None = None,
              text: str | None = None, limit: int | None = None) -> list[Item]:
        sql, args = "SELECT * FROM items WHERE 1=1", []
        if project:
            sql += " AND project=?"; args.append(project)
        if kind:
            sql += " AND kind=?"; args.append(kind)
        if statuses:
            sql += " AND status IN (%s)" % ",".join("?" * len(statuses)); args += list(statuses)
        if owner:
            sql += " AND owner=?"; args.append(owner)
        if text:
            sql += (" AND (title LIKE ? OR description LIKE ? OR area LIKE ? OR repro LIKE ?"
                    " OR id LIKE ? OR actual LIKE ? OR expected LIKE ?)")
            args += ["%%%s%%" % text] * 7
        sql += " ORDER BY created_at DESC"
        if limit:
            sql += " LIMIT %d" % int(limit)
        with self._conn() as c:
            rows = c.execute(sql, args).fetchall()
        return [self._item(r) for r in rows]

    def legacy_ids(self) -> list[str]:
        """还不是 `#n` 形态的老编号（迁移用）。"""
        with self._conn() as c:
            rows = c.execute("SELECT id FROM items").fetchall()
        return [r["id"] for r in rows if seq_of(r["id"]) is None]

    def rewrite_id(self, old_id: str, new_id: str) -> None:
        """把一条条目连同它的事件 / 附件换成新编号（一次性迁移，幂等）。"""
        new_seq = id_seq(new_id)
        with self._lock, self._conn() as c:
            c.execute("UPDATE items SET id=?, seq=? WHERE id=?", (new_id, new_seq, old_id))
            for t in ("events", "attachments", "evidence"):
                c.execute("UPDATE %s SET item_id=? WHERE item_id=?" % t, (new_id, old_id))

    def all_ids(self) -> list[str]:
        with self._conn() as c:
            return [r["id"] for r in c.execute("SELECT id FROM items")]

    # ---------- 事件 ----------
    def add_event(self, item_id: str, event: Event) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO events (item_id, at, kind, actor, payload,"
                      " origin_project, origin_item_id) VALUES (?,?,?,?,?,?,?)",
                      (item_id, event.at, event.kind, event.actor,
                       json.dumps(event.payload, ensure_ascii=False),
                       event.origin_project, event.origin_item_id))

    def events(self, item_id: str) -> list[Event]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM events WHERE item_id=? ORDER BY rowid_",
                             (item_id,)).fetchall()
        return [Event(at=r["at"], kind=r["kind"], actor=r["actor"],
                      payload=json.loads(r["payload"] or "{}"),
                      origin_project=(r["origin_project"] or ""),
                      origin_item_id=(r["origin_item_id"] or "")) for r in rows]

    def events_for_items(self, item_ids) -> dict[str, list[Event]]:
        """一次取回多张卡片的事件（按 item_id 分组，写入顺序）； 未读批量用。"""
        ids = [str(i) for i in (item_ids or ())]
        if not ids:
            return {}
        out: dict[str, list[Event]] = {}
        with self._conn() as c:
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                marks = ",".join("?" * len(chunk))
                rows = c.execute(
                    "SELECT * FROM events WHERE item_id IN (%s) ORDER BY rowid_" % marks,
                    tuple(chunk)).fetchall()
                for r in rows:
                    out.setdefault(str(r["item_id"]), []).append(
                        Event(at=r["at"], kind=r["kind"], actor=r["actor"],
                              payload=json.loads(r["payload"] or "{}"),
                              origin_project=(r["origin_project"] or ""),
                              origin_item_id=(r["origin_item_id"] or "")))
        return out

    def events_between(self, start: str, end: str,
                       kinds: Sequence[str] | None = None) -> list[tuple[str, Event]]:
        """某日期区间内的事件 [(item_id, Event)]（按日期前缀比较，写入顺序）。

周报等批量统计一次取回，不再对每条卡片各开一次 SQLite 连接。
        """
        sql = "SELECT * FROM events WHERE substr(at,1,10) >= ? AND substr(at,1,10) <= ?"
        args: list = [str(start), str(end)]
        if kinds:
            sql += " AND kind IN (%s)" % ",".join("?" * len(kinds))
            args += list(kinds)
        sql += " ORDER BY rowid_"
        with self._conn() as c:
            rows = c.execute(sql, tuple(args)).fetchall()
        return [(r["item_id"], Event(at=r["at"], kind=r["kind"], actor=r["actor"],
                                     payload=json.loads(r["payload"] or "{}"),
                                     origin_project=(r["origin_project"] or ""),
                                     origin_item_id=(r["origin_item_id"] or "")))
                for r in rows]

    def events_since(self, since: str = "", limit: int = 200) -> list[dict]:
        """给 agent 的增量读取：某个时间点之后的所有事件（连带条目摘要）。

复制到目标仓库的原卡历史事件带 origin_project（仅用于目标卡时间线），
 不重复灌进增量事件流；源项目原事件仍在源仓库 feeds 里。
        """
        sql = """SELECT e.rowid_ AS rid, e.item_id, e.at, e.kind, e.actor, e.payload,
                        i.title, i.status, i.project
                 FROM events e LEFT JOIN items i ON i.id = e.item_id
                 WHERE e.at >= ? AND COALESCE(e.origin_project,'') = ''
                 ORDER BY e.at ASC, e.rowid_ ASC"""
        with self._conn() as c:
            rows = c.execute(sql, (since or "",)).fetchall()
        out = []
        for r in rows[:int(limit)]:
            out.append({
                "item": r["item_id"],
                "title": r["title"] or "",
                "status": r["status"] or "",
                "project": r["project"] or "",
                "at": r["at"], "kind": r["kind"], "actor": r["actor"],
                "payload": json.loads(r["payload"] or "{}"),
            })
        return out

    # ---------- 附件 ----------
    def add_attachment(self, item_id: str, name: str, rel_path: str, mime: str = "",
                       size: int = 0, is_image: bool = False, added_at: str = "",
                       added_by: str = "") -> int:
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO attachments (item_id,name,rel_path,mime,size,is_image,added_at,added_by)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (item_id, name, rel_path, mime, int(size), 1 if is_image else 0,
                 added_at, added_by))
            return int(cur.lastrowid)

    def list_attachments(self, item_id: str) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM attachments WHERE item_id=? ORDER BY id",
                             (item_id,)).fetchall()
        return [self._attachment(r) for r in rows]

    def attachments_for_items(self, item_ids) -> dict[str, list[dict]]:
        """一次取回多条条目的附件。

 返回 {item_id: [attachment, ...]}；没附件的条目不在字典里。
 SQLite 的参数上限按 999 算，分批查（每批 400）。
        """
        ids = list(dict.fromkeys(str(i) for i in item_ids))
        out: dict[str, list[dict]] = {}
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            sql = ("SELECT * FROM attachments WHERE item_id IN (%s) ORDER BY id"
                   % ",".join("?" * len(chunk)))
            with self._conn() as c:
                rows = c.execute(sql, chunk).fetchall()
            for r in rows:
                out.setdefault(r["item_id"], []).append(self._attachment(r))
        return out

    def get_attachment(self, att_id: int) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM attachments WHERE id=?", (int(att_id),)).fetchone()
        return self._attachment(r) if r else None

    def add_evidence(self, item_id: str, path: str, note: str, at: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO evidence (item_id, path, note, added_at) VALUES (?,?,?,?)",
                      (item_id, path, note, at))

    def list_evidence(self, item_id: str) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT path, note, added_at FROM evidence WHERE item_id=? ORDER BY rowid_",
                             (item_id,)).fetchall()
        return [dict(r) for r in rows]

    # ---------- 标签（每个项目自己的清单；pos = 设置里的拖动顺序）----------
    def list_tags(self) -> list[str]:
        with self._conn() as c:
            return [r["name"] for r in
                    c.execute("SELECT name FROM tags ORDER BY pos, name")]

    def list_tag_entries(self) -> list[dict]:
        with self._conn() as c:
            return [{"name": r["name"], "description": r["description"] or ""} for r in
                    c.execute("SELECT name, description FROM tags ORDER BY pos, name")]

    def add_tag(self, name: str, description: str = "") -> bool:
        description = str(description or "").strip()
        with self._lock, self._conn() as c:
            row = c.execute("SELECT description FROM tags WHERE name=?", (name,)).fetchone()
            if row is not None:
                # 已有标签（历史遗留没描述）补写描述；其它情况不动
                if description and not str(row["description"] or "").strip():
                    c.execute("UPDATE tags SET description=? WHERE name=?", (description, name))
                return False
            pos = c.execute("SELECT COALESCE(MAX(pos), -1) + 1 FROM tags").fetchone()[0]
            return c.execute(
                "INSERT INTO tags (name, pos, description) VALUES (?,?,?)",
                (name, int(pos), description)).rowcount > 0

    def set_tag_description(self, name: str, description: str) -> None:
        with self._lock, self._conn() as c:
            if c.execute("UPDATE tags SET description=? WHERE name=?",
                         (description, name)).rowcount == 0:
                raise KeyError("标签不存在：%s" % name)

    def remove_tag(self, name: str) -> bool:
        with self._lock, self._conn() as c:
            return c.execute("DELETE FROM tags WHERE name=?", (name,)).rowcount > 0

    def rename_tag(self, old: str, new: str) -> None:
        """清单改名 + 所有条目上的 tags 数组同步替换；pos 顺序保持不变。

条目在用但不在清单里的标签（ls 里「清单=—」的 extra）也要能改名 ——
 清单行不存在时只改条目；两边都找不到才报「标签不存在」。
新名已经在清单里 → 两个标签合并：条目的旧标签换成那个已有标签
 （本来两个都打过的去重成一个），被改名的清单行删掉，已有标签那一行的 pos 不动。
        """
        with self._lock, self._conn() as c:
            has_old = c.execute("SELECT 1 FROM tags WHERE name=?", (old,)).fetchone() is not None
            has_new = c.execute("SELECT 1 FROM tags WHERE name=?", (new,)).fetchone() is not None
            like = '%"' + old + '"%'                      # JSON 数组里 "old" 的形状
            touched = False
            for r in c.execute("SELECT id, tags FROM items WHERE tags LIKE ?", (like,)).fetchall():
                try:
                    tags = json.loads(r["tags"] or "[]")
                except (TypeError, ValueError):
                    tags = []
                if not isinstance(tags, list) or old not in tags:
                    continue
                touched = True
                tags = [new if t == old else t for t in tags]
                # 去重：条目同时打过新旧两个名时合并成一个
                seen, dedup = set(), []
                for t in tags:
                    if t not in seen:
                        seen.add(t)
                        dedup.append(t)
                c.execute("UPDATE items SET tags=? WHERE id=?",
                          (json.dumps(dedup, ensure_ascii=False), r["id"]))
            if has_old:
                if has_new:
                    c.execute("DELETE FROM tags WHERE name=?", (old,))     # 合并：被改名的这个删掉
                else:
                    c.execute("UPDATE tags SET name=? WHERE name=?", (new, old))
            elif not touched:
                raise KeyError("标签不存在：%s" % old)

    def reorder_tags(self, names) -> None:
        with self._lock, self._conn() as c:
            for idx, name in enumerate(names):
                c.execute("UPDATE tags SET pos=? WHERE name=?", (int(idx), str(name)))

    # ---------- 卡片类型（每个项目自己的清单）----------
    def list_types(self) -> list[str]:
        with self._conn() as c:
            return [r["name"] for r in
                    c.execute("SELECT name FROM types ORDER BY pos, name")]

    def list_type_entries(self) -> list[dict]:
        with self._conn() as c:
            return [{"name": r["name"], "description": r["description"] or ""} for r in
                    c.execute("SELECT name, description FROM types ORDER BY pos, name")]

    def add_type(self, name: str, description: str = "") -> bool:
        description = str(description or "").strip()
        with self._lock, self._conn() as c:
            row = c.execute("SELECT description FROM types WHERE name=?", (name,)).fetchone()
            if row is not None:
                if description and not str(row["description"] or "").strip():
                    c.execute("UPDATE types SET description=? WHERE name=?", (description, name))
                return False
            pos = c.execute("SELECT COALESCE(MAX(pos), -1) + 1 FROM types").fetchone()[0]
            return c.execute(
                "INSERT INTO types (name, pos, description) VALUES (?,?,?)",
                (name, int(pos), description)).rowcount > 0

    def set_type_description(self, name: str, description: str) -> None:
        with self._lock, self._conn() as c:
            if c.execute("UPDATE types SET description=? WHERE name=?",
                         (description, name)).rowcount == 0:
                raise KeyError("卡片类型不存在：%s" % name)

    def remove_type(self, name: str) -> bool:
        with self._lock, self._conn() as c:
            return c.execute("DELETE FROM types WHERE name=?", (name,)).rowcount > 0

    def rename_type(self, old: str, new: str) -> None:
        """清单改名 + 条目 kind 同步替换；pos 顺序保持不变。

新名已经在清单里 → 两个卡片类型合并：条目 kind 换成那个
 已有类型，被改名的清单行删掉，已有类型那一行的 pos 不动。条目在用但不在清单里的额外类型
 也认（与标签改名说明一致）。
        """
        with self._lock, self._conn() as c:
            has_old = c.execute("SELECT 1 FROM types WHERE name=?", (old,)).fetchone() is not None
            has_new = c.execute("SELECT 1 FROM types WHERE name=?", (new,)).fetchone() is not None
            touched = c.execute("UPDATE items SET kind=? WHERE kind=?",
                                (new, old)).rowcount > 0
            if has_old:
                if has_new:
                    c.execute("DELETE FROM types WHERE name=?", (old,))    # 合并：被改名的这个删掉
                else:
                    c.execute("UPDATE types SET name=? WHERE name=?", (new, old))
            elif not touched:
                raise KeyError("卡片类型不存在：%s" % old)

    def reorder_types(self, names) -> None:
        with self._lock, self._conn() as c:
            for idx, name in enumerate(names):
                c.execute("UPDATE types SET pos=? WHERE name=?", (int(idx), str(name)))

    def count_kind(self, name: str) -> int:
        with self._conn() as c:
            return int(c.execute("SELECT COUNT(*) AS n FROM items WHERE kind=?",
                                 (name,)).fetchone()["n"])

    # ---------- 项目成员（每个项目自己的清单，指派给时可直接选）----------
    def list_members(self) -> list[str]:
        with self._conn() as c:
            return [r["name"] for r in
                    c.execute("SELECT name FROM members ORDER BY pos, name")]

    def add_member(self, name: str, at: str = "") -> bool:
        with self._lock, self._conn() as c:
            pos = c.execute("SELECT COALESCE(MAX(pos), -1) + 1 FROM members").fetchone()[0]
            return c.execute("INSERT OR IGNORE INTO members (name, added_at, pos) VALUES (?,?,?)",
                             (name, at, int(pos))).rowcount > 0

    def remove_member(self, name: str) -> bool:
        with self._lock, self._conn() as c:
            done = c.execute("DELETE FROM members WHERE name=?", (name,)).rowcount > 0
            row = c.execute("SELECT v FROM meta WHERE k='admin'").fetchone()
            if done and row and str(row["v"] or "") == str(name):
                # 直接移除（不经过权限层的旧调用）：管理员跟着空出来，下次按升级规则补
                c.execute("DELETE FROM meta WHERE k='admin'")
            return done

    # ---------- 仓库管理员----------
    def get_admin(self) -> str:
        with self._conn() as c:
            row = c.execute("SELECT v FROM meta WHERE k='admin'").fetchone()
        return str(row["v"] or "").strip() if row else ""

    def set_admin(self, name: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('admin', ?)",
                      (str(name or "").strip(),))

    def transfer_admin(self, old: str, new: str) -> None:
        """原子移交管理员：校验旧管理员仍是 meta 里的那个，再写入新管理员（单事务）。"""
        old_s, new_s = str(old or "").strip(), str(new or "").strip()
        with self._lock, self._conn() as c:
            row = c.execute("SELECT v FROM meta WHERE k='admin'").fetchone()
            cur = str(row["v"] or "").strip() if row else ""
            if cur != old_s:
                raise ValueError("管理员已经变了（当前：%s），请刷新后再试" % (cur or "未设置"))
            if c.execute("SELECT 1 FROM members WHERE name=?", (new_s,)).fetchone() is None:
                raise ValueError("「%s」不是这个仓库的成员" % new_s)
            c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('admin', ?)", (new_s,))

    def merge_member(self, old: str, new: str) -> None:
        """成员改名 / 合并 + 条目 owner 级联 + 管理员跟着改。

 · 仓库里已有 new：删掉 old 这一行（位置留给已有的 new），不重复出现；
 · 仓库里只有 old：old 行原地改成 new（pos 顺序 / added_at 不变）；
 · 清单里没有 old、但条目 owner 在用的名字也认：只换 owner；
 · 管理员是 old → 改成 new（合并后管理员仍是普通用户由上层校验）。
        """
        with self._lock, self._conn() as c:
            has_old = c.execute("SELECT 1 FROM members WHERE name=?", (old,)).fetchone() is not None
            has_new = c.execute("SELECT 1 FROM members WHERE name=?", (new,)).fetchone() is not None
            c.execute("UPDATE items SET owner=? WHERE owner=?", (new, old))
            if has_old:
                if has_new:
                    c.execute("DELETE FROM members WHERE name=?", (old,))
                else:
                    c.execute("UPDATE members SET name=? WHERE name=?", (new, old))
            row = c.execute("SELECT v FROM meta WHERE k='admin'").fetchone()
            if row and str(row["v"] or "").strip() == str(old).strip():
                c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('admin', ?)", (new,))

    def reorder_members(self, names) -> None:
        with self._lock, self._conn() as c:
            for idx, name in enumerate(names):
                c.execute("UPDATE members SET pos=? WHERE name=?", (int(idx), str(name)))

    # ---------- 项目（旧单库残留；多库模式以 workspaces.json 为准）----------
    def add_project(self, p: Project) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO projects (code,name,repo_path,note,alias,created_at)"
                      " VALUES (?,?,?,?,?,?)",
                      (p.code, p.name, p.repo_path, p.note, p.alias, p.created_at))

    def get_project(self, code: str) -> Project | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM projects WHERE code=?", (code,)).fetchone()
        return self._project(r) if r else None

    def list_projects(self) -> list[Project]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM projects ORDER BY code").fetchall()
        return [self._project(r) for r in rows]

    def remove_project(self, code: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM projects WHERE code=?", (code,))

    def rename_project(self, code: str, name: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("UPDATE projects SET name=? WHERE code=?", (name, code))

    def projects(self) -> list[tuple[str, str]]:
        return [(p.code, p.name) for p in self.list_projects()]

    # ---------- 映射 ----------
    @staticmethod
    def _row(item: Item, seq: int) -> dict:
        d = item.to_dict()
        d["tags"] = json.dumps(list(item.tags), ensure_ascii=False)
        d["links"] = json.dumps(list(item.links), ensure_ascii=False)
        d["seq"] = seq
        return d

    @staticmethod
    def _item(r: sqlite3.Row) -> Item:
        return Item(id=r["id"], project=r["project"], kind=r["kind"], title=r["title"],
                    author=r["author"] or "", status=r["status"], priority=r["priority"],
                    description=r["description"] or "",
                    area=r["area"], env=r["env"], repro=r["repro"], expected=r["expected"],
                    actual=r["actual"], owner=r["owner"], due=r["due"],
                    tags=tuple(json.loads(r["tags"] or "[]")),
                    links=tuple(json.loads(r["links"] or "[]")),
                    created_at=r["created_at"], updated_at=r["updated_at"],
                    closed_at=r["closed_at"],
                    moved_from_project=(r["moved_from_project"] or ""),
                    moved_from_id=(r["moved_from_id"] or ""),
                    moved_to_project=(r["moved_to_project"] or ""),
                    moved_to_id=(r["moved_to_id"] or ""),
                    moved_at=(r["moved_at"] or ""),
                    moved_by=(r["moved_by"] or ""))

    @staticmethod
    def _attachment(r: sqlite3.Row) -> dict:
        return {"id": int(r["id"]), "item_id": r["item_id"], "name": r["name"],
                "rel_path": r["rel_path"], "mime": r["mime"], "size": int(r["size"] or 0),
                "is_image": bool(r["is_image"]), "added_at": r["added_at"],
                "added_by": r["added_by"]}

    @staticmethod
    def _project(r: sqlite3.Row) -> Project:
        return Project(code=r["code"], name=r["name"], repo_path=r["repo_path"],
                       note=r["note"], alias=(r["alias"] or ""), created_at=r["created_at"])
