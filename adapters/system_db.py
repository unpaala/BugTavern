# -*- coding: utf-8 -*-
"""☆外部：系统库 `system.db`（数据目录下的 SQLite）。

 · 把原来配置目录里的 `settings.json`、`workspaces.json`、`read_markers.json`
 合并进同一个 `system.db`，保留偏好、仓库清单 / 移除记录、已读标记；
 · 首次升级从旧 JSON 导入：临时库写入 → 回读校验 → 原子替换，失败旧文件原样保留；
 · 多个模块（UserSettings / Workspaces / read_state / MultiStore）共用这一个库，
 进程内按路径加锁、SQLite 事务写入，跨进程靠 SQLite 自己的锁。
"""
from __future__ import annotations

import contextlib
import copy
import json
import os
import sqlite3
import tempfile
import threading
import time

from . import data_dir as data_dir_mod

SCHEMA_VERSION = "1"
LEGACY_SETTINGS = "settings.json"
LEGACY_WORKSPACES = "workspaces.json"
LEGACY_READ = "read_markers.json"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
    pos INTEGER NOT NULL,
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    alias TEXT NOT NULL DEFAULT '',
    db TEXT NOT NULL,
    color TEXT NOT NULL DEFAULT '',
    repo TEXT NOT NULL DEFAULT '',
    agents_md TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS removed (
    code TEXT PRIMARY KEY,
    seq INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS read_markers (
    actor TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    updated TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS admin_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL DEFAULT '',
    changes TEXT NOT NULL DEFAULT '{}',
    dedupe_key TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS passwords (
    user TEXT PRIMARY KEY,
    record TEXT NOT NULL,
    updated TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    user TEXT NOT NULL,
    boot TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);
"""

_SCHEMA_STATEMENTS = [stmt.strip() for stmt in SCHEMA.split(";") if stmt.strip()]

# 操作日志只追加（同台账 events 的说明）：UPDATE / DELETE 直接拒绝。
_ADMIN_LOG_TRIGGERS = (
    "CREATE TRIGGER IF NOT EXISTS admin_log_no_update BEFORE UPDATE ON admin_log "
    "BEGIN SELECT RAISE(ABORT, '管理员操作日志只追加'); END",
    "CREATE TRIGGER IF NOT EXISTS admin_log_no_delete BEFORE DELETE ON admin_log "
    "BEGIN SELECT RAISE(ABORT, '管理员操作日志只追加'); END",
)


def _ensure_schema(c: sqlite3.Connection) -> None:
    """在调用方的事务里建表；不用 executescript（它会隐式 COMMIT，破坏部分提交保护）。"""
    for stmt in _SCHEMA_STATEMENTS:
        c.execute(stmt)
    # 跨库转移审计需要幂等补齐（双库已提交但进程在记审计前硬退出）。
    # 旧 system.db 先补列，再建只对非空 key 生效的唯一部分索引（普通日志 key 为空不受限）。
    cols = {str(r[1]) for r in c.execute("PRAGMA table_info(admin_log)")}
    if "dedupe_key" not in cols:
        c.execute("ALTER TABLE admin_log ADD COLUMN dedupe_key TEXT NOT NULL DEFAULT ''")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS admin_log_dedupe_uq"
              " ON admin_log(dedupe_key) WHERE dedupe_key != ''")
    for stmt in _ADMIN_LOG_TRIGGERS:
        c.execute(stmt)


_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}


def _lock_for(path: str) -> threading.RLock:
    key = os.path.normcase(os.path.abspath(path))
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = _LOCKS[key] = threading.RLock()
        return lock


def db_path_for_hint(path_hint: str | None) -> str:
    """把旧的 JSON 路径 / 目录提示映射到 system.db 路径（测试与老调用方兼容）。"""
    if not path_hint:
        return data_dir_mod.system_db_path()
    p = os.path.abspath(str(path_hint))
    if os.path.isdir(p):
        return os.path.join(p, data_dir_mod.SYSTEM_DB_NAME)
    base = os.path.basename(p)
    low = base.lower()
    if low in (LEGACY_SETTINGS, LEGACY_WORKSPACES, LEGACY_READ):
        return os.path.join(os.path.dirname(p), data_dir_mod.SYSTEM_DB_NAME)
    if low.endswith(".json"):
        return os.path.join(os.path.dirname(p), base[:-5] + ".system.db")
    if low.endswith(".db"):
        return p
    return os.path.join(os.path.dirname(p), base + ".system.db")


def _connect(path: str) -> sqlite3.Connection:
    # 迁移待首开库：按本库凭证检查侧车（不猜内容）；既有库无凭证直接走 SQLite 原生恢复。
    # 解除待首开记录不在这里做：必须等本库完成实际初始化 / 验证（见 SystemDB._init）。
    data_dir_mod.guard_open_credential(path)
    c = sqlite3.connect(path, timeout=15)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA busy_timeout = 15000")
    except sqlite3.Error:
        pass
    return c


def _table_exists(c: sqlite3.Connection, name: str) -> bool:
    row = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (name,)).fetchone()
    return row is not None


LEGACY_NAMES = {
    "settings": LEGACY_SETTINGS,
    "workspaces": LEGACY_WORKSPACES,
    "read": LEGACY_READ,
}


def _legacy_error(kind: str, reason: str) -> ValueError:
    name = LEGACY_NAMES.get(kind, kind)
    return ValueError("旧配置损坏，未迁移：%s（%s）；原文件已保留，请修复后重启重试"
                      % (name, reason))


def _read_json(path: str, kind: str):
    """读旧 JSON；解析失败抛明确错误（不吞坏文件，避免半截迁移）。"""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:                       # noqa: BLE001
        raise _legacy_error(kind, "JSON 解析失败：%s" % e)


def _validate_legacy(kind: str, val) -> None:
    """完整校验一个旧文件的顶层结构与关键字段；任何一处不对都整批拒绝。"""
    if not isinstance(val, dict):
        raise _legacy_error(kind, "顶层必须是 JSON 对象，实际是 %s"
                            % type(val).__name__)
    if kind == "settings":
        return                                   # 偏好键值由 UserSettings 归一化，保留全部键
    if kind == "workspaces":
        projects = val.get("projects", [])
        if not isinstance(projects, list):
            raise _legacy_error(kind, "projects 必须是数组")
        for i, row in enumerate(projects):
            if not isinstance(row, dict):
                raise _legacy_error(kind, "projects[%d] 不是对象" % i)
            code = row.get("code")
            db = row.get("db")
            if not isinstance(code, str) or not code.strip():
                raise _legacy_error(kind, "projects[%d] 缺少 code" % i)
            if not isinstance(db, str) or not db.strip():
                raise _legacy_error(kind, "projects[%d] 缺少 db" % i)
        removed = val.get("removed", [])
        if not isinstance(removed, list):
            raise _legacy_error(kind, "removed 必须是数组")
        for i, code in enumerate(removed):
            if not isinstance(code, str):
                raise _legacy_error(kind, "removed[%d] 不是字符串" % i)
        return
    if kind == "read":
        for actor, data in val.items():
            if not isinstance(actor, str) or not actor.strip():
                raise _legacy_error(kind, "已读标记的 actor 名不合法")
            if not isinstance(data, dict):
                raise _legacy_error(kind, "已读标记「%s」不是对象" % actor)
        return


def _load_legacy(folder: str) -> dict | None:
    """读同目录下的三个旧 JSON；没有任何旧文件返回 None。

先完整校验全部存在的旧文件（解析 + 形状），任何一个损坏就
 整批不迁移、保留所有原件并明确报错；用户修复后重启即可重试，不会半截提交。
    """
    names = (("settings", LEGACY_SETTINGS), ("workspaces", LEGACY_WORKSPACES),
             ("read", LEGACY_READ))
    present = {k: os.path.join(folder, n) for k, n in names
               if os.path.isfile(os.path.join(folder, n))}
    if not present:
        return None
    out = {"paths": {}, "settings": None, "workspaces": None, "read": None}
    for k, _name in names:
        p = present.get(k)
        if not p:
            continue
        val = _read_json(p, k)
        _validate_legacy(k, val)
        out[k] = val
        out["paths"][k] = p
    if not out["paths"]:
        return None
    return out

def _import_legacy(c: sqlite3.Connection, legacy: dict) -> None:
    """把旧 JSON 内容写进 system.db 的表（不提交；调用方负责事务）。"""
    _ensure_schema(c)
    s = legacy.get("settings")
    if isinstance(s, dict):
        for k, v in s.items():
            c.execute("INSERT OR REPLACE INTO settings (k, v) VALUES (?, ?)",
                      (str(k), json.dumps(v, ensure_ascii=False)))
    w = legacy.get("workspaces")
    if isinstance(w, dict):
        rows = w.get("projects") or []
        if isinstance(rows, list):
            pos = 0
            for r in rows:
                if not isinstance(r, dict):
                    continue
                code = str(r.get("code") or "").strip()
                db = str(r.get("db") or "")
                if not code or not db:
                    continue
                c.execute(
                    "INSERT OR REPLACE INTO projects"
                    " (pos, code, name, alias, db, color, repo, agents_md)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (pos, code, str(r.get("name") or code), str(r.get("alias") or ""),
                     db, str(r.get("color") or ""), str(r.get("repo") or ""),
                     str(r.get("agents_md") or "")))
                pos += 1
        removed = w.get("removed") or []
        if isinstance(removed, list):
            for i, raw in enumerate(removed):
                code = str(raw or "").strip()
                if code:
                    c.execute("INSERT OR REPLACE INTO removed (code, seq) VALUES (?, ?)",
                              (code, i))
    rd = legacy.get("read")
    if isinstance(rd, dict):
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        for actor, val in rd.items():
            actor = str(actor or "").strip()
            if not actor or not isinstance(val, dict):
                continue
            c.execute("INSERT OR REPLACE INTO read_markers (actor, data, updated)"
                      " VALUES (?,?,?)", (actor, json.dumps(val, ensure_ascii=False), now))
    c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('schema_version', ?)",
              (SCHEMA_VERSION,))
    c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('legacy_migrated', '1')")


def _verify_legacy(c: sqlite3.Connection, legacy: dict) -> None:
    """迁移后回读校验：偏好键、仓库清单、移除记录、已读人数都对得上。"""
    s = legacy.get("settings")
    if isinstance(s, dict):
        got = {r["k"] for r in c.execute("SELECT k FROM settings")}
        missing = [str(k) for k in s if str(k) not in got]
        if missing:
            raise ValueError("迁移校验失败：设置缺少 %s" % "、".join(missing[:5]))
    w = legacy.get("workspaces")
    if isinstance(w, dict):
        want = [r for r in (w.get("projects") or [])
                if isinstance(r, dict) and str(r.get("code") or "").strip()
                and str(r.get("db") or "")]
        got = list(c.execute("SELECT code, db FROM projects ORDER BY pos, code"))
        if [str(x["code"]) for x in got][:len(want)] != [str(r["code"]).strip() for r in want]:
            raise ValueError("迁移校验失败：仓库清单不一致")
        want_removed = {str(x).strip().casefold() for x in (w.get("removed") or [])
                        if str(x or "").strip()}
        got_removed = {str(r["code"]).strip().casefold()
                       for r in c.execute("SELECT code FROM removed")}
        if want_removed != got_removed:
            raise ValueError("迁移校验失败：移除记录不一致")
    rd = legacy.get("read")
    if isinstance(rd, dict):
        want_actors = {str(a) for a, v in rd.items() if str(a or "").strip()
                       and isinstance(v, dict)}
        got_actors = {str(r["actor"]) for r in c.execute("SELECT actor FROM read_markers")}
        if want_actors != got_actors:
            raise ValueError("迁移校验失败：已读标记不一致")
    if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("迁移校验失败：system.db 完整性检查未通过")


def _merge_legacy(c: sqlite3.Connection, legacy: dict) -> None:
    """旧版曾半截迁移（system.db 已标 legacy_migrated，损坏的原件还留着）：
 修复旧文件后重启，只补缺的条目，不覆盖 system.db 里更新过的数据。"""
    _ensure_schema(c)
    s = legacy.get("settings")
    if isinstance(s, dict):
        for k, v in s.items():
            c.execute("INSERT OR IGNORE INTO settings (k, v) VALUES (?, ?)",
                      (str(k), json.dumps(v, ensure_ascii=False)))
    w = legacy.get("workspaces")
    if isinstance(w, dict):
        rows = w.get("projects") or []
        if isinstance(rows, list):
            have = {str(r["code"]) for r in c.execute("SELECT code FROM projects")}
            pos_row = c.execute("SELECT COALESCE(MAX(pos), -1) FROM projects").fetchone()
            pos = int(pos_row[0] if pos_row else -1) + 1
            for r in rows:
                if not isinstance(r, dict):
                    continue
                code = str(r.get("code") or "").strip()
                db = str(r.get("db") or "")
                if not code or not db or code in have:
                    continue
                c.execute(
                    "INSERT INTO projects"
                    " (pos, code, name, alias, db, color, repo, agents_md)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (pos, code, str(r.get("name") or code), str(r.get("alias") or ""),
                     db, str(r.get("color") or ""), str(r.get("repo") or ""),
                     str(r.get("agents_md") or "")))
                have.add(code)
                pos += 1
        removed = w.get("removed") or []
        if isinstance(removed, list):
            have_removed = {str(r["code"]) for r in c.execute("SELECT code FROM removed")}
            for i, raw in enumerate(removed):
                code = str(raw or "").strip()
                if code and code not in have_removed:
                    c.execute("INSERT OR IGNORE INTO removed (code, seq) VALUES (?, ?)",
                              (code, i))
                    have_removed.add(code)
    rd = legacy.get("read")
    if isinstance(rd, dict):
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        have_actors = {str(r["actor"]) for r in c.execute("SELECT actor FROM read_markers")}
        for actor, val in rd.items():
            actor = str(actor or "").strip()
            if not actor or actor in have_actors or not isinstance(val, dict):
                continue
            c.execute("INSERT OR IGNORE INTO read_markers (actor, data, updated)"
                      " VALUES (?,?,?)", (actor, json.dumps(val, ensure_ascii=False), now))
            have_actors.add(actor)
    c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('schema_version', ?)",
              (SCHEMA_VERSION,))
    c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('legacy_migrated', '1')")


def _verify_legacy_merged(c: sqlite3.Connection, legacy: dict) -> None:
    """合并后的回读校验：修复进来的旧条目都在，原有数据不丢。"""
    s = legacy.get("settings")
    if isinstance(s, dict):
        got = {str(r["k"]) for r in c.execute("SELECT k FROM settings")}
        missing = [str(k) for k in s if str(k) not in got]
        if missing:
            raise ValueError("迁移校验失败：设置缺少 %s" % "、".join(missing[:5]))
    w = legacy.get("workspaces")
    if isinstance(w, dict):
        got = {str(r["code"]) for r in c.execute("SELECT code FROM projects")}
        want = [str(r.get("code") or "").strip() for r in (w.get("projects") or [])
                if isinstance(r, dict) and str(r.get("code") or "").strip()
                and str(r.get("db") or "")]
        missing = [x for x in want if x not in got]
        if missing:
            raise ValueError("迁移校验失败：仓库清单缺少 %s" % "、".join(missing[:5]))
        got_removed = {str(r["code"]).strip().casefold()
                       for r in c.execute("SELECT code FROM removed")}
        for raw in (w.get("removed") or []):
            code = str(raw or "").strip()
            if code and code.casefold() not in got_removed:
                raise ValueError("迁移校验失败：移除记录缺少 %s" % code)
    rd = legacy.get("read")
    if isinstance(rd, dict):
        got_actors = {str(r["actor"]) for r in c.execute("SELECT actor FROM read_markers")}
        missing = [str(a) for a, v in rd.items()
                   if str(a or "").strip() and isinstance(v, dict)
                   and str(a).strip() not in got_actors]
        if missing:
            raise ValueError("迁移校验失败：已读标记缺少 %s" % "、".join(missing[:5]))
    if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("迁移校验失败：system.db 完整性检查未通过")


def _remove_legacy_files(legacy: dict) -> None:
    for p in (legacy.get("paths") or {}).values():
        try:
            if os.path.isfile(p):
                os.remove(p)
        except OSError:
            pass


def _write_migrated_db(path: str, legacy: dict) -> None:
    """在临时文件里建库并 import → verify → 原子替换成 system.db。"""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".system-", suffix=".tmp", dir=folder)
    os.close(fd)
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
        c = _connect(tmp)
        try:
            c.execute("BEGIN IMMEDIATE")
            _import_legacy(c, legacy)
            _verify_legacy(c, legacy)
            c.commit()
        finally:
            c.close()
        _replace_retry(tmp, path)
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def _replace_retry(src: str, dst: str, attempts: int = 12) -> None:
    delay = 0.01
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(delay)
            delay = min(delay * 1.8, 0.15)


def _admin_log_insert(c: sqlite3.Connection, entry: dict,
                      dedupe_key: str = "", ignore_duplicate: bool = False) -> int:
    import json as _json
    verb = "INSERT OR IGNORE" if ignore_duplicate else "INSERT"
    cur = c.execute(
        verb + " INTO admin_log (at, actor, action, project, target, changes, dedupe_key)"
        " VALUES (?,?,?,?,?,?,?)",
        (str(entry.get("at") or ""), str(entry.get("actor") or ""),
         str(entry.get("action") or ""), str(entry.get("project") or ""),
         str(entry.get("target") or ""),
         _json.dumps(entry.get("changes") or {}, ensure_ascii=False),
         str(dedupe_key or "")))
    return int(cur.lastrowid or 0) if getattr(cur, "rowcount", 1) else 0


def _projects_replace_rows(c: sqlite3.Connection, rows: list[dict]) -> None:
    c.execute("DELETE FROM projects")
    for pos, r in enumerate(rows or []):
        c.execute(
            "INSERT INTO projects (pos, code, name, alias, db, color, repo, agents_md)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (pos, str(r["code"]), str(r.get("name") or r["code"]),
             str(r.get("alias") or ""), str(r["db"]), str(r.get("color") or ""),
             str(r.get("repo") or ""), str(r.get("agents_md") or "")))


def _removed_add_row(c: sqlite3.Connection, code: str) -> None:
    row = c.execute("SELECT COALESCE(MAX(seq), -1) + 1 FROM removed").fetchone()[0]
    c.execute("INSERT OR IGNORE INTO removed (code, seq) VALUES (?, ?)",
              (str(code), int(row)))


def _removed_remove_rows(c: sqlite3.Connection, code: str) -> None:
    want = str(code).strip().casefold()
    rows = c.execute("SELECT code FROM removed").fetchall()
    for r in rows:
        if str(r["code"]).strip().casefold() == want:
            c.execute("DELETE FROM removed WHERE code=?", (r["code"],))


def _op_cache_bucket(path: str, create: bool = True):
    """当前业务操作锁内的 system.db 只读缓存桶；不在锁内返回 None。"""
    getter = getattr(data_dir_mod, "operation_read_cache", None)
    if getter is None:
        return None
    try:
        cache = getter()
    except Exception:                              # noqa: BLE001
        return None
    if cache is None:
        return None
    key = os.path.normcase(os.path.abspath(str(path)))
    bucket = cache.get(key)
    if bucket is None and create:
        bucket = cache[key] = {}
    return bucket


class SystemDB:
    """系统库访问：settings / projects / removed / read_markers。"""

    def __init__(self, path: str | None = None):
        self.path = os.path.abspath(path or data_dir_mod.system_db_path())
        self._lock = _lock_for(self.path)
        bucket = _op_cache_bucket(self.path)
        if bucket is not None and bucket.get("__init_done__"):
            return                                 # 同一操作锁内已实际初始化/验证过本库
        self._init()
        if bucket is not None:
            bucket["__init_done__"] = True

    def _invalidate_op_cache(self) -> None:
        bucket = _op_cache_bucket(self.path, create=False)
        if bucket is not None:
            for k in [k for k in bucket if k != "__init_done__"]:
                bucket.pop(k, None)

    def _init(self) -> None:
        self._init_db()
        # 只有在本库完成实际建表 / 旧 JSON 迁移 / 回读校验并成功提交后才持久解除本库记录
        data_dir_mod.mark_db_opened_verified(self.path)

    def _init_db(self) -> None:
        folder = os.path.dirname(self.path)
        os.makedirs(folder, exist_ok=True)
        with self._lock:
            if not os.path.isfile(self.path):
                # 先完整校验旧 JSON（损坏直接抛错、不建空库、不动原件）
                legacy = _load_legacy(folder)
                if legacy:
                    _write_migrated_db(self.path, legacy)
                    _remove_legacy_files(legacy)
                    return
                c = _connect(self.path)
                try:
                    c.execute("BEGIN IMMEDIATE")
                    _ensure_schema(c)
                    c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('schema_version', ?)",
                              (SCHEMA_VERSION,))
                    # 先不标 legacy_migrated：多个模块可能先后打开同一个新库，
                    # 后到的模块还要能导入同目录里的旧 JSON
                    c.commit()
                finally:
                    c.close()
                return
            # 已存在：先只读判断迁移状态 / 校验旧文件，确认无误后再写入，防部分提交
            c = _connect(self.path)
            try:
                migrated = False
                if _table_exists(c, "meta"):
                    row = c.execute("SELECT v FROM meta WHERE k='legacy_migrated'").fetchone()
                    migrated = bool(row and row["v"] == "1")
                legacy = _load_legacy(folder)
                if legacy:
                    c.execute("BEGIN IMMEDIATE")
                    try:
                        _ensure_schema(c)
                        if migrated:
                            # 旧版半截迁移留下的原件：修复后按“只补缺”合并，不覆盖现有数据
                            _merge_legacy(c, legacy)
                            _verify_legacy_merged(c, legacy)
                        else:
                            _import_legacy(c, legacy)
                            _verify_legacy(c, legacy)
                        c.commit()
                    except BaseException:
                        try:
                            c.rollback()
                        except sqlite3.Error:
                            pass
                        raise
                    _remove_legacy_files(legacy)
                    return
                c.execute("BEGIN IMMEDIATE")
                try:
                    _ensure_schema(c)
                    if not migrated:
                        c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES "
                                  "('schema_version', ?)", (SCHEMA_VERSION,))
                    c.commit()
                except BaseException:
                    try:
                        c.rollback()
                    except sqlite3.Error:
                        pass
                    raise
            finally:
                c.close()

    # ---------- 通用 ----------
    @contextlib.contextmanager
    def _tx(self, write: bool = False):
        with self._lock:
            c = _connect(self.path)
            try:
                if write:
                    for attempt in range(20):
                        try:
                            c.execute("BEGIN IMMEDIATE")
                            break
                        except sqlite3.OperationalError as e:
                            if "locked" in str(e).lower() and attempt < 19:
                                time.sleep(0.02 * (attempt + 1))
                                continue
                            raise
                yield c
                if write:
                    c.commit()
                    self._invalidate_op_cache()
            except BaseException:
                if write:
                    try:
                        c.rollback()
                    except sqlite3.Error:
                        pass
                raise
            finally:
                c.close()

    # ---------- settings ----------
    def settings_all(self) -> dict:
        bucket = _op_cache_bucket(self.path)
        if bucket is not None and "settings_all" in bucket:
            return copy.deepcopy(bucket["settings_all"])
        with self._tx() as c:
            rows = c.execute("SELECT k, v FROM settings").fetchall()
        out = {}
        for r in rows:
            try:
                out[str(r["k"])] = json.loads(r["v"])
            except (TypeError, ValueError):
                out[str(r["k"])] = r["v"]
        if bucket is not None:
            bucket["settings_all"] = copy.deepcopy(out)
        return out

    def settings_update(self, changes: dict) -> None:
        if not changes:
            return
        with self._tx(write=True) as c:
            for k, v in changes.items():
                c.execute("INSERT OR REPLACE INTO settings (k, v) VALUES (?, ?)",
                          (str(k), json.dumps(v, ensure_ascii=False)))

    def settings_replace(self, data: dict) -> None:
        with self._tx(write=True) as c:
            c.execute("DELETE FROM settings")
            for k, v in (data or {}).items():
                c.execute("INSERT INTO settings (k, v) VALUES (?, ?)",
                          (str(k), json.dumps(v, ensure_ascii=False)))

    # ---------- projects ----------
    def projects_all(self) -> list[dict]:
        bucket = _op_cache_bucket(self.path)
        if bucket is not None and "projects_all" in bucket:
            return copy.deepcopy(bucket["projects_all"])
        with self._tx() as c:
            rows = c.execute(
                "SELECT pos, code, name, alias, db, color, repo, agents_md"
                " FROM projects ORDER BY pos, code").fetchall()
        out = [{"code": str(r["code"]), "name": str(r["name"] or r["code"]),
                "alias": str(r["alias"] or ""), "db": str(r["db"]),
                "color": str(r["color"] or ""), "repo": str(r["repo"] or ""),
                "agents_md": str(r["agents_md"] or "")} for r in rows]
        if bucket is not None:
            bucket["projects_all"] = copy.deepcopy(out)
        return out

    def projects_replace(self, rows: list[dict]) -> None:
        with self._tx(write=True) as c:
            _projects_replace_rows(c, rows)

    def projects_replace_with_removed(self, rows: list[dict], *,
                                      clear_removed: str | None = None,
                                      add_removed: str | None = None) -> None:
        """同一事务里替换项目清单并维护 removed 标记。

 登记新仓库与撤销其移除标记必须原子（一起提交 / 一起回滚），否则会留下
 「项目已登记但库被回滚删掉」或「项目摘掉了但旧标记没落」的半截状态。
        """
        with self._tx(write=True) as c:
            _projects_replace_rows(c, rows)
            if clear_removed is not None:
                _removed_remove_rows(c, clear_removed)
            if add_removed is not None:
                _removed_add_row(c, add_removed)

    def project_add(self, row: dict) -> None:
        with self._tx(write=True) as c:
            pos = c.execute("SELECT COALESCE(MAX(pos), -1) + 1 FROM projects").fetchone()[0]
            c.execute(
                "INSERT INTO projects (pos, code, name, alias, db, color, repo, agents_md)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (int(pos), str(row["code"]), str(row.get("name") or row["code"]),
                 str(row.get("alias") or ""), str(row["db"]), str(row.get("color") or ""),
                 str(row.get("repo") or ""), str(row.get("agents_md") or "")))

    def project_update(self, code: str, **kw) -> None:
        fields = [k for k in ("name", "alias", "db", "color", "repo", "agents_md") if k in kw]
        if not fields:
            return
        with self._tx(write=True) as c:
            c.execute("UPDATE projects SET %s WHERE code=?" % ",".join("%s=?" % f for f in fields),
                      tuple(str(kw[f] if kw[f] is not None else "") for f in fields) + (str(code),))

    def project_remove(self, code: str) -> None:
        with self._tx(write=True) as c:
            c.execute("DELETE FROM projects WHERE code=?", (str(code),))

    # ---------- removed tombstones ----------
    def removed_all(self) -> list[str]:
        bucket = _op_cache_bucket(self.path)
        if bucket is not None and "removed_all" in bucket:
            return list(bucket["removed_all"])
        with self._tx() as c:
            rows = c.execute("SELECT code FROM removed ORDER BY seq, code").fetchall()
        out = [str(r["code"]) for r in rows]
        if bucket is not None:
            bucket["removed_all"] = list(out)
        return out

    def removed_add(self, code: str) -> None:
        with self._tx(write=True) as c:
            _removed_add_row(c, code)

    def removed_remove(self, code: str) -> None:
        with self._tx(write=True) as c:
            _removed_remove_rows(c, code)

    # ---------- read markers ----------
    def read_markers_all(self) -> dict:
        bucket = _op_cache_bucket(self.path)
        if bucket is not None and "read_markers_all" in bucket:
            return copy.deepcopy(bucket["read_markers_all"])
        with self._tx() as c:
            rows = c.execute("SELECT actor, data FROM read_markers").fetchall()
        out = {}
        for r in rows:
            try:
                v = json.loads(r["data"])
            except (TypeError, ValueError):
                continue
            if isinstance(v, dict):
                out[str(r["actor"])] = v
        if bucket is not None:
            bucket["read_markers_all"] = copy.deepcopy(out)
        return out

    def read_markers_set(self, actor: str, data: dict) -> None:
        with self._tx(write=True) as c:
            c.execute("INSERT OR REPLACE INTO read_markers (actor, data, updated)"
                      " VALUES (?,?,?)",
                      (str(actor), json.dumps(data, ensure_ascii=False),
                       time.strftime("%Y-%m-%dT%H:%M:%S")))

    def read_markers_trim(self, max_actors: int, incoming_actor: str) -> None:
        """按 actor 的 _t 时间戳裁剪旧 actor（和原来 read_state 的 MAX_ACTORS 说明一致）。"""
        with self._tx(write=True) as c:
            rows = c.execute("SELECT actor, data FROM read_markers").fetchall()
            if len(rows) <= max_actors:
                return
            items = []
            for r in rows:
                try:
                    d = json.loads(r["data"])
                except (TypeError, ValueError):
                    d = {}
                items.append((str(d.get("_t") or "") if isinstance(d, dict) else "",
                              str(r["actor"])))
            items.sort()
            keep = {a for _, a in items[-max(0, max_actors - 1):]}
            keep.add(str(incoming_actor))
            for _, actor in items:
                if actor not in keep:
                    c.execute("DELETE FROM read_markers WHERE actor=?", (actor,))

    # ---------- meta ----------
    def meta_get(self, key: str, default: str = "") -> str:
        with self._tx() as c:
            row = c.execute("SELECT v FROM meta WHERE k=?", (str(key),)).fetchone()
        return str(row["v"]) if row else default

    def meta_set(self, key: str, value: str) -> None:
        with self._tx(write=True) as c:
            c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)",
                      (str(key), str(value)))

    # ---------- 管理员操作日志（只追加）----------
    def admin_log_append(self, entry: dict) -> int:
        with self._tx(write=True) as c:
            return _admin_log_insert(c, entry)

    def admin_log_append_once(self, entry: dict, dedupe_key: str) -> int:
        """按去重 key 幂等追加：已存在返回 0（并发下由唯一部分索引兜底只落一条）。"""
        key = str(dedupe_key or "").strip()
        if not key:
            return self.admin_log_append(entry)
        with self._tx(write=True) as c:
            return _admin_log_insert(c, entry, dedupe_key=key, ignore_duplicate=True)

    def admin_log_has_dedupe(self, dedupe_key: str) -> bool:
        key = str(dedupe_key or "").strip()
        if not key:
            return False
        with self._tx() as c:
            row = c.execute("SELECT 1 FROM admin_log WHERE dedupe_key=? LIMIT 1",
                            (key,)).fetchone()
        return row is not None

    def admin_log_list(self, project: str | None = None, projects: list[str] | None = None,
                       limit: int = 200) -> list[dict]:
        n = max(1, min(int(limit or 200), 1000))
        with self._tx() as c:
            if projects is not None and project is None:
                codes = [str(p) for p in projects if str(p)]
                if not codes:
                    return []
                marks = ",".join("?" * len(codes))
                rows = c.execute(
                    "SELECT id, at, actor, action, project, target, changes"
                    " FROM admin_log WHERE project IN (%s) ORDER BY id DESC LIMIT ?" % marks,
                    tuple(codes) + (n,)).fetchall()
            elif project is None:
                rows = c.execute(
                    "SELECT id, at, actor, action, project, target, changes"
                    " FROM admin_log ORDER BY id DESC LIMIT ?", (n,)).fetchall()
            else:
                rows = c.execute(
                    "SELECT id, at, actor, action, project, target, changes"
                    " FROM admin_log WHERE project=? ORDER BY id DESC LIMIT ?",
                    (str(project), n)).fetchall()
        out = []
        for r in rows:
            try:
                changes = json.loads(r["changes"])
            except (TypeError, ValueError):
                changes = {}
            out.append({"id": int(r["id"]), "at": str(r["at"] or ""),
                        "actor": str(r["actor"] or ""), "action": str(r["action"] or ""),
                        "project": str(r["project"] or ""),
                        "target": str(r["target"] or ""),
                        "changes": changes if isinstance(changes, dict) else {}})
        return out

    # ---------- 可选登录密码（只存派生记录）----------
    def password_get(self, user: str) -> dict | None:
        with self._tx() as c:
            row = c.execute("SELECT record FROM passwords WHERE user=?",
                            (str(user),)).fetchone()
        if not row:
            return None
        try:
            rec = json.loads(row["record"])
        except (TypeError, ValueError):
            return None
        return rec if isinstance(rec, dict) else None

    def password_set(self, user: str, record: dict, updated: str = "") -> None:
        with self._tx(write=True) as c:
            c.execute("INSERT OR REPLACE INTO passwords (user, record, updated) VALUES (?,?,?)",
                      (str(user), json.dumps(record, ensure_ascii=False), str(updated or "")))

    def password_delete(self, user: str) -> None:
        with self._tx(write=True) as c:
            c.execute("DELETE FROM passwords WHERE user=?", (str(user),))

    def password_users(self) -> set[str]:
        with self._tx() as c:
            rows = c.execute("SELECT user FROM passwords").fetchall()
        return {str(r["user"]) for r in rows}

    # ---------- 会话（只存令牌哈希；进程重启后旧会话失效）----------
    def session_create(self, token_hash: str, user: str, boot: str, at: str = "") -> None:
        with self._tx(write=True) as c:
            c.execute("INSERT OR REPLACE INTO auth_sessions"
                      " (token_hash, user, boot, created_at, updated_at) VALUES (?,?,?,?,?)",
                      (str(token_hash), str(user), str(boot), str(at or ""), str(at or "")))

    def session_user(self, token_hash: str, boot: str) -> str:
        with self._tx() as c:
            row = c.execute("SELECT user FROM auth_sessions WHERE token_hash=? AND boot=?",
                            (str(token_hash), str(boot))).fetchone()
        return str(row["user"]) if row else ""

    def session_delete(self, token_hash: str) -> None:
        with self._tx(write=True) as c:
            c.execute("DELETE FROM auth_sessions WHERE token_hash=?", (str(token_hash),))

    def session_revoke_user(self, user: str) -> None:
        with self._tx(write=True) as c:
            c.execute("DELETE FROM auth_sessions WHERE user=?", (str(user),))

    def sessions_clear_except(self, boot: str) -> None:
        with self._tx(write=True) as c:
            c.execute("DELETE FROM auth_sessions WHERE boot<>?", (str(boot),))

    # ---------- 系统管理员原子移交（CAS + 日志同一事务）----------
    def transfer_system_admin_cas(self, expect: str, target: str, entry: dict) -> bool:
        with self._tx(write=True) as c:
            row = c.execute("SELECT v FROM settings WHERE k='system_admin'").fetchone()
            try:
                cur = json.loads(row["v"]) if row else None
            except (TypeError, ValueError):
                cur = None
            if str(cur or "") != str(expect or ""):
                return False
            c.execute("INSERT OR REPLACE INTO settings (k, v) VALUES ('system_admin', ?)",
                      (json.dumps(str(target), ensure_ascii=False),))
            _admin_log_insert(c, entry)
            return True
