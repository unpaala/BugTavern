# -*- coding: utf-8 -*-
"""外部：系统数据目录的定位、location.json 指针与安全迁移。

 · 默认数据目录 = `%LOCALAPPDATA%\BugTavern\BugTavern_System`（或 `~/BugTavern/BugTavern_System`），
 文件夹内含 `system.db` 与 `log/` 子目录；父目录只保留 `BugTavern_System` 与指针 `location.json`；
 · `BT_DATA_DIR` 环境变量最高优先，直接作数据目录；
 · 设置里选择父目录，实际数据目录 = `<父目录>\BugTavern_System`（所选目录本身已叫
 `BugTavern_System` 时直接用）；
 · 更改 / 恢复默认时安全迁移：先检查目标冲突 / 可用性 → 复制并校验 → 写指针切换
 → 清理旧文件；失败回滚，旧数据原样保留；外部仓库路径不搬动、原样保留；
 · 源是托管文件夹（`BugTavern_System`）时整个文件夹整体迁移（校验后清理源文件夹）；
 源是旧布局目录时只迁软件自己的数据，未知文件原位保留不搬不删；
 · 首次使用自动升级旧默认布局（上一默认 `%LOCALAPPDATA%\BugTavern_System` 与更早的
 `%LOCALAPPDATA%\BugTavern` 直放数据），程序拥有的数据（含日志）迁入新数据目录；
 旧指针 `%LOCALAPPDATA%\BugTavern_System\location.json` 继续读取并在新指针写好后清理；
 · 迁移采用标记 / 排他发布 / 校验 / 回滚 / 首开凭证 / 侧车闸门。
"""
from __future__ import annotations

import contextlib
import contextvars
import errno
import hashlib
import json
import os
import pathlib
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
import uuid

LOCATION_NAME = "location.json"
SYSTEM_DB_NAME = "system.db"
DATA_DIR_NAME = "BugTavern_System"
PARENT_DIR_NAME = "BugTavern"
LEGACY_DATA_DIR_NAME = "BugTavern"
LOG_DIR_NAME = "log"
MIGRATION_MARKER = ".bt-data-dir-migration.json"
# 父目录 `%LOCALAPPDATA%\BugTavern` 只保留 `BugTavern_System` 与本指针；日志 /
# 重启日志跟随当前数据目录的 `log/`（见 adapters/runtime.py）。旧布局里程序拥有的数据
# 自动升级 / 迁移，未知文件原位保留。
_UPGRADE_LOCAL = threading.local()


def _local_base() -> str:
    return os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")


def parent_dir() -> str:
    """系统数据父目录：`%LOCALAPPDATA%\\BugTavern`（只放 BugTavern_System 与指针）。"""
    return os.path.abspath(os.path.join(_local_base(), PARENT_DIR_NAME))


def default_data_dir() -> str:
    """托管系统数据目录（默认）：`%LOCALAPPDATA%\\BugTavern\\BugTavern_System`。"""
    return os.path.abspath(os.path.join(parent_dir(), DATA_DIR_NAME))


def previous_default_data_dir() -> str:
    """上一版默认数据目录 `%LOCALAPPDATA%\\BugTavern_System`。"""
    return os.path.abspath(os.path.join(_local_base(), DATA_DIR_NAME))


def legacy_default_data_dir() -> str:
    """更早的旧版默认目录路径 `%LOCALAPPDATA%\\BugTavern`（现为父目录，旧数据升级来源）。"""
    return parent_dir()


def env_data_dir() -> str:
    d = str(os.environ.get("BT_DATA_DIR") or "").strip()
    return os.path.abspath(os.path.expanduser(d)) if d else ""


def location_file() -> str:
    """新指针位置：父目录（`...\\BugTavern\\location.json`）。"""
    return os.path.join(parent_dir(), LOCATION_NAME)


def legacy_location_file() -> str:
    """旧指针位置：`%LOCALAPPDATA%\\BugTavern_System\\location.json`（只读兼容）。"""
    return os.path.join(previous_default_data_dir(), LOCATION_NAME)


def _read_location_file(path: str) -> dict:
    if not os.path.isfile(path):
        return {"exists": False, "ok": False, "data_dir": "", "error": "", "path": path}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("not an object")
        raw = str(data.get("data_dir") or data.get("path") or "").strip()
        if not raw:
            raise ValueError("data_dir is empty")
        return {"exists": True, "ok": True,
                "data_dir": os.path.abspath(os.path.expanduser(raw)), "error": "", "path": path}
    except Exception as e:                       # noqa: BLE001
        return {"exists": True, "ok": False, "data_dir": "", "error": str(e), "path": path}


def read_location() -> dict:
    """读默认位置的指针：新指针有效优先；新指针坏了 / 没有时，有效的旧指针仍生效。

 坏的新指针不能屏蔽有效的旧指针（新旧都坏 / 没有才回落默认目录）。
    """
    new = _read_location_file(location_file())
    if new["exists"] and new["ok"]:
        return new
    legacy = _read_location_file(legacy_location_file())
    if legacy["exists"] and legacy["ok"]:
        return legacy
    if new["exists"]:
        return new
    if legacy["exists"]:
        return legacy
    return new


def _is_managed_dir_name(path: str) -> bool:
    return os.path.basename(os.path.normpath(os.path.abspath(path))).casefold() \
        == DATA_DIR_NAME.casefold()


def resolve_target_dir(target: str) -> str:
    """设置里选的「位置」→ 实际数据目录：本身叫 `BugTavern_System` 就用它，否则其下建同名文件夹。"""
    raw = str(target or "").strip()
    t = os.path.abspath(os.path.expanduser(raw))
    if _is_managed_dir_name(t):
        return t
    return os.path.join(t, DATA_DIR_NAME)


def resolve_data_dir() -> str:
    """当前生效的数据目录（不创建目录，不自动升级）。

 优先级：BT_DATA_DIR → 指针（新父目录 location.json，坏时退回旧指针
 `%LOCALAPPDATA%\\BugTavern_System\\location.json`）→ 默认
 `%LOCALAPPDATA%\\BugTavern\\BugTavern_System`；默认无数据时兼容 / 升级来源：
 上一默认 `%LOCALAPPDATA%\\BugTavern_System`、更早的旧布局目录
 `%LOCALAPPDATA%\\BugTavern`（直接有 `system.db` 时返回 legacy）。
 默认目录里有未完成的迁移标记时不当成有效数据目录（按标记里的旧源回落）。
    """
    env = env_data_dir()
    if env:
        return env
    loc = read_location()
    if loc["exists"] and loc["ok"]:
        return loc["data_dir"]
    default = default_data_dir()
    marker = _read_marker(default)
    if marker is None:
        if os.path.isfile(os.path.join(default, SYSTEM_DB_NAME)):
            return default
    elif not marker.get("_broken"):
        phase = marker.get("phase")
        default_ready = os.path.isfile(os.path.join(default, SYSTEM_DB_NAME))
        # 已切指针（switched）以后迁移已提交：默认目录完整就优先默认，不再被旧源残留拖回
        if phase in ("switched", "committed") and default_ready:
            return default
        src = str(marker.get("from") or "")
        if src and not _same(src, default) \
                and os.path.isfile(os.path.join(src, SYSTEM_DB_NAME)):
            return os.path.abspath(src)
        if phase in _DEFAULT_PHASES_COMMITTED and default_ready:
            return default
    prev = previous_default_data_dir()
    if os.path.isfile(os.path.join(prev, SYSTEM_DB_NAME)):
        return prev
    legacy = legacy_default_data_dir()
    if not _same(legacy, default) and _parent_has_legacy_data(legacy):
        return legacy
    return default


def _parent_has_legacy_data(root: str | None = None) -> bool:
    """旧布局目录直接放着 BugTavern 数据（system.db / 旧配置 JSON）。"""
    legacy = os.path.abspath(root or legacy_default_data_dir())
    if not os.path.isdir(legacy):
        return False
    if os.path.isfile(os.path.join(legacy, SYSTEM_DB_NAME)):
        return True
    for name in ("settings.json", "workspaces.json", "read_markers.json"):
        if os.path.isfile(os.path.join(legacy, name)):
            return True
    return False


def ensure_data_dir() -> str:
    # 访问数据前先尝试把旧默认布局安全升级进新默认；失败留旧布局可读，下次重试
    try:
        upgrade_default_layout()
    except Exception:                              # noqa: BLE001
        pass
    d = resolve_data_dir()
    try:
        os.makedirs(d, exist_ok=True)
    except OSError as e:
        raise ValueError("数据目录不可用：%s（%s）" % (d, e))
    if not os.path.isdir(d):
        raise ValueError("数据目录不可用：%s（不是目录）" % d)
    _ensure_default_pointer(d)
    return d


def system_db_path(then_dir: str | None = None) -> str:
    return os.path.join(then_dir or ensure_data_dir(), SYSTEM_DB_NAME)


def data_dir_info() -> dict:
    """设置页显示用：当前目录 / 默认目录 / 来源 / location.json / 是否可改。"""
    default = default_data_dir()
    prev_default = previous_default_data_dir()
    legacy_default = legacy_default_data_dir()
    env = env_data_dir()
    loc = read_location()
    legacy_in_use = False
    if env:
        current, mode = env, "env"
    elif loc["exists"] and loc["ok"]:
        current = loc["data_dir"]
        mode = "default" if _same(current, default) else "custom"
    else:
        current = resolve_data_dir()
        if _same(current, default):
            mode = "default"
        elif _same(current, prev_default) or _same(current, legacy_default):
            mode = "legacy"
            legacy_in_use = True
        else:
            mode = "custom"
    return {"data_dir": current, "default_dir": default,
            "previous_default_dir": prev_default,
            "legacy_default_dir": legacy_default,
            "parent_dir": parent_dir(),
            "legacy": legacy_in_use,
            "mode": mode,
            "custom": mode == "custom", "bt_data_dir": bool(env),
            "location_file": location_file(),
            "legacy_location_file": legacy_location_file(),
            "location_path": loc.get("path", "") if loc["exists"] else "",
            "location_ok": bool(loc["ok"]),
            "location_exists": bool(loc["exists"]),
            "can_change": not bool(env)}


def _snapshot_pointer_files() -> dict[str, bytes | None]:
    """记下切换前两个指针文件的精确字节 / 不存在（冲突回退时原样恢复）。"""
    out: dict[str, bytes | None] = {}
    for p in (location_file(), legacy_location_file()):
        if os.path.isfile(p) and not os.path.islink(p):
            try:
                with open(p, "rb") as f:
                    out[p] = f.read()
            except OSError:
                out[p] = None
        else:
            out[p] = None
    return out


def _restore_pointer_files(snap: dict[str, bytes | None]) -> None:
    """把指针文件恢复到切换前快照（仅用于已切指针但尚未清源的侧车冲突回退）。"""
    default = default_data_dir()
    os.makedirs(default, exist_ok=True)
    for p, data in (snap or {}).items():
        if data is None:
            try:
                os.remove(p)
            except FileNotFoundError:
                pass
            continue
        parent = os.path.dirname(p) or default
        os.makedirs(parent, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".bt-ptr-restore-", suffix=".tmp", dir=parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
        except BaseException:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise


def _remove_file_quiet(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _remove_pointer_strict(path: str) -> None:
    """删指针文件：不存在算已删；其它错误必须上抛（不能吞掉 PermissionError 后假成功）。"""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def write_location(target: str) -> None:
    """在父目录原子写 location.json 指针。

 · 指针位置 `%LOCALAPPDATA%\\BugTavern\\location.json`，内容指向当前数据目录；
 恢复默认也把指针写回默认数据目录（父目录只保留系统数据目录与一个指针）；
 · 写入失败必须上抛：迁移会整体回滚、源目录不清理；
 · 新指针落盘后清理旧指针 `%LOCALAPPDATA%\\BugTavern_System\\location.json`（读优先新指针，
 旧指针残留 / 删除失败无害）。
    """
    guard = _COMMIT_SIDECAR_GUARD.get()
    if guard is not None:
        guard_target, guard_plan = guard
        if _same(str(guard_target), str(target)):
            _assert_target_sidecars_clear(guard_target, guard_plan)
    holder = parent_dir()
    os.makedirs(holder, exist_ok=True)
    path = location_file()
    data = {"version": 1, "data_dir": os.path.abspath(target),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    fd, tmp = tempfile.mkstemp(prefix=".location-", suffix=".tmp", dir=holder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise
    old = legacy_location_file()
    if os.path.normcase(old) != os.path.normcase(path):
        _remove_file_quiet(old)


def _ensure_default_pointer(active_dir: str) -> None:
    """当前数据目录的指针缺失 / 坏 / 指错时补写；BT_DATA_DIR 模式不写、不碰默认位置。

 旧版默认布局目录（上一默认 / 旧父目录）不是最终默认 / 自定义位置：不往父目录写
 指向旧布局的指针（否则失败回落时会把旧布局误当成已定位的目录，阻塞下次升级）。
    """
    if env_data_dir():
        return
    try:
        if _same(active_dir, previous_default_data_dir())                 or _same(active_dir, parent_dir()):
            return
        loc = _read_location_file(location_file())
        if loc.get("exists") and loc.get("ok") and _same(loc.get("data_dir") or "", active_dir):
            return
        write_location(active_dir)
    except Exception:                              # noqa: BLE001
        pass


# ---------- 跨进程操作锁 ----------
# 锁文件放系统临时目录，按数据目录绝对路径哈希：不往用户数据目录里塞额外文件，
# 所有进程（CLI / HTTP 后台 / 桌面壳拉起的后台）对同一个数据目录用同一个锁文件。
LOCK_ROOT = os.path.join(tempfile.gettempdir(), "BugTavern-locks")
OPERATION_LOCK_WAIT = 2.0          # 普通操作等待迁移/其它操作释放锁的秒数
MIGRATION_LOCK_WAIT = 30.0         # 迁移等待当前操作提交完成的秒数

_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.Lock] = {}
_HELD_LOCAL = threading.local()


def _held_for_thread() -> dict:
    held = getattr(_HELD_LOCAL, "held", None)
    if held is None:
        held = {}
        _HELD_LOCAL.held = held
    return held


class DataDirBusy(RuntimeError):
    """系统数据目录正在迁移 / 被其它操作占用，当前操作可明确拒绝或稍后重试。"""


def _env_wait(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return float(default)
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return float(default)


def operation_lock_wait() -> float:
    return _env_wait("BT_DATA_LOCK_WAIT", OPERATION_LOCK_WAIT)


def migration_lock_wait() -> float:
    return _env_wait("BT_MIGRATION_LOCK_WAIT", MIGRATION_LOCK_WAIT)


def _norm_dir(path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(str(path))))


def _thread_lock(key: str) -> threading.Lock:
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = _THREAD_LOCKS[key] = threading.Lock()
        return lock


def _lock_file_for(key: str) -> str:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
    return os.path.join(LOCK_ROOT, digest + ".lock")


def _os_try_lock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _os_unlock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)


_BUSY_ERRNOS = {errno.EACCES, errno.EAGAIN, errno.EDEADLK,
                getattr(errno, "EWOULDBLOCK", errno.EAGAIN), 36}


def _acquire_one(key: str, deadline: float) -> tuple[str, str]:
    """同一线程对同一目录重入计数（入口先锁旧目录、内部升级再锁同一目录
 时不再自锁）；跨线程 / 跨进程仍走原有独占锁。"""
    held = _held_for_thread()
    rec = held.get(key)
    if rec is not None:
        rec["count"] += 1
        return ("reentrant", key)
    tlock = _thread_lock(key)
    remaining = max(0.0, deadline - time.monotonic())
    if not tlock.acquire(timeout=remaining):
        raise DataDirBusy("系统数据目录正忙（正在迁移或有其它操作），请稍后重试")
    fd = None
    try:
        os.makedirs(LOCK_ROOT, exist_ok=True)
        fd = os.open(_lock_file_for(key), os.O_RDWR | os.O_CREAT, 0o600)
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"\0")
        while True:
            try:
                _os_try_lock(fd)
                held[key] = {"fd": fd, "tlock": tlock, "count": 1}
                return ("normal", key)
            except OSError as e:
                if getattr(e, "errno", None) not in _BUSY_ERRNOS:
                    raise
                if time.monotonic() >= deadline:
                    raise DataDirBusy("系统数据目录正忙（正在迁移或有其它操作），请稍后重试")
                time.sleep(0.03)
    except BaseException:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        tlock.release()
        raise


def _release_one(held: tuple[str, str]) -> None:
    _kind, key = held
    rec = _held_for_thread().get(key)
    if rec is None:
        return
    rec["count"] -= 1
    if rec["count"] > 0:
        return
    try:
        _held_for_thread().pop(key, None)
    except Exception:                              # noqa: BLE001
        pass
    try:
        _os_unlock(rec["fd"])
    except OSError:
        pass
    try:
        os.close(rec["fd"])
    except OSError:
        pass
    rec["tlock"].release()


@contextlib.contextmanager
def hold_data_dirs(dirs, *, wait: float | None = None):
    """按目录规范名排序后依次拿独占锁（多目录迁移时防止死锁）。"""
    total = operation_lock_wait() if wait is None else max(0.0, float(wait))
    deadline = time.monotonic() + total
    keys = []
    seen = set()
    for d in dirs or ():
        if not d:
            continue
        key = _norm_dir(d)
        if key not in seen:
            seen.add(key)
            keys.append(key)
    keys.sort()
    held = []
    try:
        for key in keys:
            held.append(_acquire_one(key, deadline))
        yield
    finally:
        for item in reversed(held):
            _release_one(item)


@contextlib.contextmanager
def hold_current_data_dir(*, wait: float | None = None):
    """锁住当前生效的数据目录；拿到锁后若 location 已切换则释放并重新定位重试。"""
    total = operation_lock_wait() if wait is None else max(0.0, float(wait))
    deadline = time.monotonic() + total
    for _attempt in range(20):
        current = resolve_data_dir()
        remaining = max(0.0, deadline - time.monotonic())
        try:
            with hold_data_dirs([current], wait=remaining):
                if _same(resolve_data_dir(), current):
                    # 整个业务操作持有数据目录独占锁期间，迁移/其它写者进不来；
                    # 本操作内已确认「无待首开凭证」的库路径无需每次 SQLite 连接都重扫祖先链。
                    token = _GUARD_SAFE_PATHS.set(set())
                    cache_token = _OPERATION_READ_CACHE.set({})
                    try:
                        yield current
                    finally:
                        _OPERATION_READ_CACHE.reset(cache_token)
                        _GUARD_SAFE_PATHS.reset(token)
                    return
        except DataDirBusy:
            if time.monotonic() >= deadline:
                raise
        if time.monotonic() >= deadline:
            raise DataDirBusy("系统数据目录正忙（正在迁移或有其它操作），请稍后重试")
    raise DataDirBusy("数据目录定位反复变化，请稍后重试")


def store_data_dir(store) -> str:
    """一个 MultiStore / Api 实际绑定的数据目录（测试用临时 store 也按自己目录加锁）。"""
    try:
        settings = getattr(store, "settings", None)
        p = getattr(settings, "db_path", None) or getattr(settings, "path", None)
        if p:
            return os.path.dirname(os.path.abspath(str(p)))
    except Exception:                            # noqa: BLE001
        pass
    return resolve_data_dir()


# ---------- 迁移 ----------
MIGRATION_MARKER = ".bt-data-dir-migration.json"
# 迁移发布完成、但目标库尚未被业务首次打开时的归属凭证：列出本次迁移发布的
# SQLite 相对路径（不再靠文件头/后缀猜侧车归属）；首次成功打开前若这些库旁出现
# 任何侧车即判未归属冲突并拒绝打开（字节原样保留）；/首次打开成功后移除凭证。
OPEN_CREDENTIAL = ".bt-open-credential.json"
_SIDECARS = ("-wal", "-shm", "-journal")
_DEFAULT_PHASES_COMMITTED = ("verified", "switching", "switched", "committed")
# 提交闸门：migrate 调用 write_location 前设置 (target, plan)；write_location 真正动指针
# 前在此核一次目标侧车，使「检查后、切指针前 / switching 标记写入时」由外进程塞入的
# 侧车在指针变化之前即被拦下（外进程钩子包住 write_location 也绕不过）。
_COMMIT_SIDECAR_GUARD: contextvars.ContextVar = contextvars.ContextVar(
    "bt_commit_sidecar_guard", default=None)
# 业务操作（hold_current_data_dir）内已确认无迁移首开凭证的 SQLite 路径缓存。
# 只缓存 state == "none"（无凭证可匹配）；match / broken / ambiguous 每次照常检查，
# 凭证创建 / 迁移都在数据目录独占锁之外发生，锁内状态不会被别的进程改写。
_GUARD_SAFE_PATHS: contextvars.ContextVar = contextvars.ContextVar(
    "bt_guard_safe_paths", default=None)
# 同一业务操作锁内 system.db 只读缓存（settings/projects 等反复重读很贵）。
# 锁内没有别的进程写数据目录；本进程写入经 SystemDB._tx(write=True) 提交后清掉对应缓存。
_OPERATION_READ_CACHE: contextvars.ContextVar = contextvars.ContextVar(
    "bt_operation_read_cache", default=None)


def operation_read_cache():
    """当前业务操作（hold_current_data_dir）内的 system.db 只读缓存 dict，未持锁返回 None。"""
    return _OPERATION_READ_CACHE.get()


def _real(path: str) -> str:
    return os.path.realpath(os.path.abspath(str(path)))


def _same(a: str, b: str) -> bool:
    return os.path.normcase(_real(a)) == os.path.normcase(_real(b))


def _within(path: str, root: str) -> bool:
    p = os.path.normcase(_real(path))
    r = os.path.normcase(_real(root))
    try:
        return os.path.commonpath([p, r]) == r
    except ValueError:
        return False


def _is_default_root(path: str) -> bool:
    return _same(path, default_data_dir())


def _is_reparse_stat(st) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    if os.name == "nt":
        attrs = getattr(st, "st_file_attributes", 0) or 0
        return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    return False


def _is_reparse_path(path: str) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return _is_reparse_stat(st)


def _marker_path(root: str) -> str:
    return os.path.join(root, MIGRATION_MARKER)


def _read_marker(root: str):
    """读数据目录里的迁移标记：没有 → None；读坏 → {"_broken": True}。"""
    p = _marker_path(root)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("version") == 1:
            return data
    except Exception:                                # noqa: BLE001
        pass
    return {"_broken": True}


def _marker_temp_path(root: str, migration_id) -> str:
    """本次迁移标记的精确临时文件名（带唯一 id；清理只认这个精确路径）。"""
    safe = "".join(ch for ch in str(migration_id or "") if ch.isalnum() or ch in "-_") or "x"
    return os.path.join(root, ".bt-marker-%s.tmp" % safe)


def _write_marker(root: str, data: dict) -> None:
    """原子写迁移标记（先同目录精确临时文件再 replace；不覆盖别人的标记文件）。"""
    path = _marker_path(root)
    existing = _read_marker(root)
    if existing is not None and (existing.get("_broken")
                                 or existing.get("id") != data.get("id")):
        raise ValueError("目标目录已有冲突的迁移标记文件：%s" % path)
    tmp = _marker_temp_path(root, data.get("id"))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        if existing is None:
            _publish_exclusive(tmp, path)       # 初始标记也排他发布：不覆盖别人的标记
        else:
            os.replace(tmp, path)               # 只覆盖本次迁移自己的标记
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def _publish_exclusive(tmp: str, dst: str) -> None:
    """把临时文件排他发布到 dst：目标已存在就报 FileExistsError，绝不覆盖。"""
    if os.name == "nt":
        os.rename(tmp, dst)                  # Windows：目标存在即失败，不覆盖
        return
    try:
        os.link(tmp, dst)                    # POSIX：硬链接排他（目标存在 → FileExistsError）
    except FileExistsError:
        raise
    except OSError:
        # 文件系统不支持硬链接：先用 O_EXCL 占位（目标存在 → FileExistsError），
        # 再替换自己刚占的位，保证绝不覆盖外来文件。
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        os.replace(tmp, dst)
        return
    try:
        os.remove(tmp)
    except OSError:
        pass


def _stage_open_credential(root: str, dbs, from_dir: str, uid: str):
    """暂存首次打开归属凭证（唯一临时名）；返回 (tmp, dst, owned_fp)。"""
    rels = sorted({str(r).replace("\\", "/") for r in (dbs or ()) if str(r)})
    if not rels:
        return None, None, None
    dst = _open_credential_path(root)
    if os.path.lexists(dst):
        raise ValueError("目标目录已有冲突的首次打开归属凭证（未覆盖）：%s" % OPEN_CREDENTIAL)
    tmp = os.path.join(root, ".%s.bt-tmp-%s" % (OPEN_CREDENTIAL, uid))
    if os.path.lexists(tmp):
        raise ValueError("目标目录已有冲突的首次打开凭证临时文件：%s" % os.path.basename(tmp))
    data = {"version": 1, "id": uid, "from": from_dir, "dbs": rels,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        with open(tmp, "x", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise
    fp = _file_owned_fp(tmp)
    if fp is None:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise ValueError("无法读取首次打开归属凭证临时文件：%s" % os.path.basename(tmp))
    return tmp, dst, fp


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _connect_sqlite_readonly(path: str):
    """只读 + immutable 打开 SQLite：不写目标库、不碰同名的 -wal/-shm/-journal。

 已发布 / 待校验的库不能再以普通读写方式打开：SQLite 会顺手删除目录里任何
 同名侧车（即使那是并发出现的私有文件）。校验只读主库内容，侧车归属另查。
    """
    uri = pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True, timeout=10)


# 首次打开归属凭证：让既有库保持 SQLite 原生故障恢复（不做文件外形分类），只在
# 迁移刚发布、等待首次业务打开的目标上用已知归属清单保护外来侧车。
def _open_credential_path(root: str) -> str:
    return os.path.join(root, OPEN_CREDENTIAL)


def _load_open_credential(root: str):
    p = _open_credential_path(root)
    if not os.path.lexists(p):
        return None
    if not os.path.isfile(p):
        return {"_broken": True}
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except Exception:                              # noqa: BLE001
        return {"_broken": True}
    if not isinstance(data, dict) or data.get("version") != 1 \
            or not isinstance(data.get("dbs"), list) or not data.get("id"):
        return {"_broken": True}
    return data


def _known_migration_roots() -> list[str]:
    """可能持有迁移首次打开凭证的已知数据目录根（当前生效 / 默认 / 旧默认 / 指针）。"""
    roots: list[str] = []

    def add(path) -> None:
        raw = str(path or "").strip()
        if not raw:
            return
        ap = os.path.abspath(os.path.expanduser(raw))
        if ap not in roots:
            roots.append(ap)

    for getter in (resolve_data_dir, default_data_dir, previous_default_data_dir,
                   legacy_default_data_dir, env_data_dir):
        try:
            add(getter())
        except Exception:                              # noqa: BLE001
            pass
    for ptr in (location_file(), legacy_location_file()):
        try:
            info = _read_location_file(ptr)
            if info.get("ok"):
                add(info.get("data_dir"))
        except Exception:                              # noqa: BLE001
            pass
    return roots


def _credential_db_list(cred: dict) -> list[str]:
    out: list[str] = []
    for item in cred.get("dbs") or []:
        rel = str(item).replace("\\", "/").lstrip("/")
        norm = os.path.normpath(rel).replace("\\", "/")
        if not norm or norm in (".", "..") or norm.startswith("../"):
            continue
        if norm not in out:
            out.append(norm)
    return out


def _stat_identity(path: str):
    """平台文件身份 (st_dev, st_ino)；路径不存在或文件系统不提供 inode 时返回 None。"""
    try:
        st = os.stat(path)
    except OSError:
        return None
    try:
        dev = int(st.st_dev)
        ino = int(st.st_ino)
    except (TypeError, ValueError):
        return None
    if ino <= 0:
        return None
    return (dev, ino)


def _canonical_fs_path(path: str) -> str:
    """实际文件系统规范化路径：解析 Windows 大小写 / 8.3 / junction / 符号链接别名，
 保留真实大小写；不做字符串 casefold，避免混同区分大小写目录里的不同文件。"""
    p = os.path.abspath(str(path))
    try:
        return os.path.realpath(p)
    except OSError:
        return os.path.normpath(p)


def _match_credential_db(root: str, dbs, db_path: str):
    """在待验证清单里找出与 db_path 指向同一文件的记录，返回 (rel, 记录绝对路径) 或 None。

 以平台文件身份优先（同 inode / 文件索引即同一库，兼容 Windows 大小写、8.3 短名、
 junction / 符号链接别名）；身份不可用时退回真实文件系统路径精确比较（同样不 casefold）。
 两个都存在但身份不同的文件绝不合并（含区分大小写目录里仅大小写不同的两个库）。
    """
    db_abs = os.path.abspath(str(db_path))
    db_id = _stat_identity(db_abs)
    db_real = _canonical_fs_path(db_abs)
    matches = []
    for rel in dbs:
        rec_abs = os.path.join(root, *rel.split("/"))
        rec_id = _stat_identity(rec_abs)
        if db_id is not None and rec_id is not None:
            if db_id == rec_id:
                matches.append((rel, rec_abs))
            continue
        if _canonical_fs_path(rec_abs) == db_real:
            matches.append((rel, rec_abs))
    if not matches:
        return None
    # 同一物理文件经硬链接命中多条时，优先实际路径一致的那条；每次只消费这一条
    exact = [m for m in matches if _canonical_fs_path(m[1]) == db_real]
    if not exact:
        exact = [m for m in matches
                 if os.path.normpath(m[1]) == os.path.normpath(db_abs)]
    return (exact or matches)[0]


def _same_volume_relpath(root: str, target: str) -> str | None:
    """在 root 所在卷上取 target 的路径并返回相对 root 的位置。

 跨卷联接时同时尝试字面路径与解析后的物理路径，优先找到同卷代表；
 若资源与根解析后仍分属不同卷则返回 None，由调用方用同卷记录位置兜底。
    """
    root_abs = os.path.abspath(str(root))
    target_abs = os.path.abspath(str(target))
    root_real = _canonical_fs_path(root_abs)
    target_real = _canonical_fs_path(target_abs)
    for r, t in ((root_abs, target_abs), (root_abs, target_real),
                 (root_real, target_real), (root_real, target_abs)):
        try:
            return os.path.relpath(t, r).replace("\\", "/")
        except ValueError:
            continue
    return None


def _credential_candidate_roots(db_path: str) -> list[tuple[str, bool]]:
    """按顺序返回去重后的候选凭证根 (root, on_path)。

 候选：字面路径、物理路径、解析父目录路径各自向上遇到的全部持有凭证祖先目录，
 加上已知迁移根中持有凭证的目录。根按目录身份去重（别名不重复算多个候选）；
 on_path=True 表示根在本库字面 / 物理祖先链上（损坏凭证 fail-safe 的范围）。
    """
    raw = os.path.abspath(str(db_path))
    paths = [raw]
    for cand in (_canonical_fs_path(raw),
                 os.path.join(_canonical_fs_path(os.path.dirname(raw)),
                              os.path.basename(raw))):
        if cand not in paths:
            paths.append(cand)
    out: list[tuple[str, bool]] = []
    seen = set()

    def add(root: str, on_path: bool) -> None:
        real = _canonical_fs_path(root)
        ident = _stat_identity(real)
        key = ("id", ident) if ident is not None else ("path", real)
        if key in seen:
            return
        seen.add(key)
        out.append((os.path.abspath(str(root)), on_path))

    for path in paths:
        cur = os.path.dirname(path)
        while True:
            if os.path.lexists(_open_credential_path(cur)):
                add(cur, True)
            parent = os.path.dirname(cur)
            if parent == cur:
                break
            cur = parent
    for root in _known_migration_roots():
        if os.path.lexists(_open_credential_path(root)):
            add(root, False)
    return out


def _resolve_open_credential(db_path: str) -> dict:
    """统一解析本库的首次打开凭证：候选根定位 → 读凭证 → 逐库身份匹配。

 状态：none（无匹配）/ broken（祖先链凭证损坏，root）/ match（root、rel、rec_abs、
 cred、dbs）/ ambiguous（多个不同迁移根都实际匹配本库，matches）。多个根同时有
 记录时不会在首个有记录的目录停下，只采纳逐库身份 / 真实路径实际命中的候选。
    """
    matches = []
    broken: list[str] = []
    for root, on_path in _credential_candidate_roots(db_path):
        cred = _load_open_credential(root)
        if cred is None:
            continue
        if cred.get("_broken"):
            if on_path:
                broken.append(root)
            continue
        dbs = _credential_db_list(cred)
        hit = _match_credential_db(root, dbs, db_path)
        if hit is not None:
            matches.append({"root": root, "rel": hit[0], "rec_abs": hit[1],
                            "cred": cred, "dbs": dbs})
    if broken:
        return {"state": "broken", "root": broken[0]}
    if not matches:
        return {"state": "none"}
    if len(matches) > 1:
        return {"state": "ambiguous", "matches": matches}
    return {"state": "match", **matches[0]}


def _credential_sidecars(root: str, rel: str, db_path: str | None = None) -> list[str]:
    rec_abs = os.path.join(root, *rel.split("/"))
    bases = [(rec_abs, rel)]
    if db_path:
        db_abs = os.path.abspath(str(db_path))
        actual_rel = _same_volume_relpath(root, db_abs)
        if actual_rel is None:
            # 跨卷联接：用已解析到 root 同卷的记录路径建立相对位置，
            # 同时保留对实际打开路径旁侧车的检查（按文件身份去重）
            actual_rel = rel
        if os.path.normpath(db_abs) != os.path.normpath(rec_abs) \
                or actual_rel != rel:
            bases.append((db_abs, actual_rel))
    seen = set()
    out: list[str] = []
    for base, label_base in bases:
        for suf in _SIDECARS:
            p = base + suf
            if not os.path.lexists(p):
                continue
            ident = _stat_identity(p)
            key = ("id", ident) if ident is not None else ("path", _canonical_fs_path(p))
            if key in seen:
                continue
            seen.add(key)
            out.append(label_base + suf)
    return out


def _find_open_credential_root(db_path: str) -> str | None:
    """定位 db_path 实际匹配的迁移首次打开凭证根（兼容旧调用入口）。"""
    res = _resolve_open_credential(db_path)
    if res["state"] == "match":
        return res["root"]
    if res["state"] == "broken":
        return res["root"]
    if res["state"] == "ambiguous":
        raise ValueError(_ambiguous_message(res, back="安全失败，原样保留"))
    return None


def _ambiguous_message(res: dict, *, back: str = "安全失败，原样保留") -> str:
    return ("多个迁移根同时包含该库的待验证记录（%s）：%s" % (
        back, "、".join(_open_credential_path(m["root"]) for m in res["matches"])))


def db_awaiting_first_open(db_path: str) -> bool:
    """该库是否仍在迁移首开待验证清单里（用于启动期轻量同步跳过未验证项目库）。"""
    res = _resolve_open_credential(db_path)
    # 多根同时匹配时保持保守：视为待首开、不提前打开；是否消费由 guard / mark 安全报错
    return res["state"] in ("match", "ambiguous")


def guard_open_credential(db_path: str) -> None:
    """单个 SQLite 库首次业务打开前按迁移归属凭证检查（只查本库自己的侧车）。

 无凭证 / 本库已从待验证清单解除（既有库）直接放行，交给 SQLite 原生恢复；
 本库仍在待验证清单且旁侧出现任意 -wal/-shm/-journal（不猜内容）即目标冲突：
 拒绝打开、原样保留。记录与本库按平台文件身份 / 真实路径匹配（兼容 Windows
 大小写与路径别名，不把两个不同文件混为同一库）；其它待验证库的侧车不阻塞本库。
    """
    safe = _GUARD_SAFE_PATHS.get()
    key = None
    if safe is not None:
        try:
            key = os.path.normcase(os.path.abspath(str(db_path)))
        except Exception:                          # noqa: BLE001
            key = None
        if key is not None and key in safe:
            return
    res = _resolve_open_credential(db_path)
    state = res["state"]
    if state == "none":
        if safe is not None and key is not None:
            safe.add(key)
        return
    if state == "broken":
        raise ValueError("数据目录的首次打开归属凭证损坏（安全失败，拒绝打开、原样保留）：%s"
                         % _open_credential_path(res["root"]))
    if state == "ambiguous":
        raise ValueError(_ambiguous_message(res, back="安全失败，拒绝打开、原样保留"))
    bad = _credential_sidecars(res["root"], res["rel"], db_path)
    if bad:
        raise ValueError("首次打开前数据目录出现未归属的 SQLite 侧车文件"
                         "（目标冲突，拒绝打开、原样保留）：%s" % "、".join(bad[:5]))


def _save_open_credential(root: str, cred: dict) -> None:
    """在凭证专用跨进程锁内原子替换归属凭证（唯一临时名 -> os.replace）。"""
    p = _open_credential_path(root)
    tmp = p + ".tmp"
    try:
        if os.path.lexists(tmp):
            os.remove(tmp)
        with open(tmp, "x", encoding="utf-8", newline="\n") as f:
            json.dump(cred, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


@contextlib.contextmanager
def _open_credential_lock(root: str):
    # 与数据目录普通操作锁分开的专用锁：只串行化凭证清单的读-改-写（跨进程）
    key = os.path.join(root, OPEN_CREDENTIAL + ".lock")
    with hold_data_dirs([key], wait=max(5.0, migration_lock_wait())):
        yield


def mark_db_opened_verified(db_path: str) -> None:
    """对应库完成实际正常初始化 + 验证后，持久解除它自己的待首开记录。

 跨进程锁内按统一解析依据重新定位候选根 → 逐库身份匹配 → 只移除本库条目并原子
 替换凭证；全部解除后删除凭证文件。其它库失败 / 未打开时保留它们自己的待验证
 记录；本库解围前再核一次本库侧车。多根同时匹配 / 祖先链凭证损坏时安全报错。
    """
    res = _resolve_open_credential(db_path)
    state = res["state"]
    if state == "none":
        return
    if state == "broken":
        raise ValueError("数据目录的首次打开归属凭证损坏（安全失败，原样保留）：%s"
                         % _open_credential_path(res["root"]))
    if state == "ambiguous":
        raise ValueError(_ambiguous_message(res, back="安全失败，原样保留、不解除首开记录"))
    root = res["root"]
    with _open_credential_lock(root):
        res = _resolve_open_credential(db_path)
        state = res["state"]
        if state == "none":
            return
        if state == "broken":
            raise ValueError("数据目录的首次打开归属凭证损坏（安全失败，原样保留）：%s"
                             % _open_credential_path(res["root"]))
        if state == "ambiguous":
            raise ValueError(_ambiguous_message(
                res, back="安全失败，原样保留、不解除首开记录"))
        root = res["root"]
        rel = res["rel"]
        dbs = res["dbs"]
        cred = res["cred"]
        bad = _credential_sidecars(root, rel, db_path)
        if bad:
            raise ValueError("首次打开前数据目录出现未归属的 SQLite 侧车文件"
                             "（目标冲突，原样保留、不解除首开记录）：%s"
                             % "、".join(bad[:5]))
        remaining = [x for x in dbs if x != rel]
        p = _open_credential_path(root)
        if not remaining:
            if not _delete_owned_file(p):
                raise ValueError("首次打开后无法移除归属凭证（原样保留，请关闭占用后重试）：%s"
                                 % p)
            try:
                if os.path.isfile(p + ".tmp"):
                    os.remove(p + ".tmp")
            except OSError:
                pass
            return
        new_cred = dict(cred)
        new_cred["dbs"] = remaining
        new_cred["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        _save_open_credential(root, new_cred)


def _file_fp(path: str):
    """文件指纹：普通文件 {size, sha256}；符号链接 {link}；缺失 / 非普通文件 None。"""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if os.path.islink(path):
        try:
            return {"link": os.readlink(path)}
        except OSError:
            return None
    if os.name == "nt" and _is_reparse_stat(st):
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    try:
        return {"size": int(st.st_size), "sha256": _sha256_file(path)}
    except OSError:
        return None


def _fp_same(a, b) -> bool:
    return isinstance(a, dict) and isinstance(b, dict) and a == b


def _file_owned_fp(path: str):
    """归属指纹：内容指纹 + 文件身份（dev/ino，改名不变）。

 只有身份仍一致才算「本次迁移创建 / 清理清单里那个确切文件」；同名同内容的外来
 文件（inode 不同）不会被回滚或清理当成自己的。
    """
    fp = _file_fp(path)
    if fp is None:
        return None
    try:
        st = os.lstat(path)
    except OSError:
        return None
    out = dict(fp)
    out["dev"] = int(st.st_dev)
    out["ino"] = int(st.st_ino)
    return out


def _is_sqlite_file(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _delete_owned_file(path: str, attempts: int = 8) -> bool:
    """删一个归我们且已核对过的文件（只删普通文件 / 符号链接，不递归删目录）。"""
    for i in range(attempts):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if i == attempts - 1:
                return False
            time.sleep(0.05 * (i + 1))
    return False


def _file_in_use(path: str) -> bool:
    """Windows：探测文件是否被其它句柄占用 / 不可删除（独占打开探针，不动文件）。

 其它平台 unlink 不受打开句柄阻塞，不做预检。
    """
    if os.name != "nt":
        return False
    import ctypes
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                ctypes.c_void_p]
    INVALID = ctypes.c_void_p(-1).value
    h = k32.CreateFileW(path, 0x80000000 | 0x40000000, 0, None, 3, 0x80, None)
    if not h or h == INVALID:
        err = k32.GetLastError()
        return err in (5, 32, 33)                    # 拒绝访问 / 共享冲突 / 锁冲突
    k32.CloseHandle(ctypes.c_void_p(h))
    return False


def _scan_tree(base: str):
    """扫描 base 下全部普通文件 / 目录 / 符号链接，不跟随目录链接 / 联接点。

 返回 (dirs, files)：dirs 为相对路径列表；files 为 [(rel, kind, size)]，
 kind = sqlite / file / link。
    """
    if _is_reparse_path(base):
        raise ValueError("源数据目录包含链接 / 联接点，不能自动迁移：%s" % base)
    dirs: list[str] = []
    files: list[tuple[str, str, int]] = []

    def rec(abs_dir: str, rel_dir: str) -> None:
        try:
            with os.scandir(abs_dir) as it:
                entries = sorted(list(it), key=lambda e: e.name)
        except OSError as e:
            raise ValueError("读取源数据目录失败：%s（%s）" % (abs_dir, e))
        for e in entries:
            rel = e.name if rel_dir == "" else os.path.join(rel_dir, e.name)
            try:
                st = os.lstat(e.path)
            except OSError as ex:
                raise ValueError("读取源文件失败：%s（%s）" % (rel, ex))
            if os.path.islink(e.path):
                files.append((rel, "link", 0))
                continue
            if stat.S_ISDIR(st.st_mode):
                if _is_reparse_stat(st):
                    raise ValueError("源数据目录包含目录链接 / 联接点，不能自动迁移：%s" % rel)
                dirs.append(rel)
                rec(e.path, rel)
            elif stat.S_ISREG(st.st_mode):
                try:
                    size = int(st.st_size)
                except (OSError, ValueError):
                    size = 0
                kind = "sqlite" if _is_sqlite_file(e.path) else "file"
                files.append((rel, kind, size))
            else:
                raise ValueError("源数据目录包含不支持的文件类型：%s" % rel)

    rec(base, "")
    return dirs, files


def _sidecar_base(old_abs: str, rel: str):
    """rel 若是某个 SQLite 文件的侧车（-wal/-shm/-journal）返回主文件 rel，否则 None。"""
    low = rel.casefold()
    for suf in _SIDECARS:
        if low.endswith(suf):
            base = rel[:-len(suf)]
            if base and _is_sqlite_file(os.path.join(old_abs, base)):
                return base
            return None
    return None


def _read_project_rows(old_sys: str) -> list[dict]:
    rows: list[dict] = []
    if os.path.isfile(old_sys):
        try:
            c = sqlite3.connect(old_sys, timeout=10)
            c.row_factory = sqlite3.Row
            rows = [dict(r) for r in c.execute(
                "SELECT code, db FROM projects ORDER BY pos, code")]
            c.close()
        except sqlite3.Error:
            rows = []
    return rows


def _split_internal(rows, old_abs: str):
    internal, external = [], []
    for r in rows:
        db = str(r.get("db") or "")
        if _is_internal_db(db, old_abs):
            internal.append(r)
        elif db:
            external.append(r)
    return internal, external


def _is_root_log_name(name: str) -> bool:
    """旧布局数据目录根下的程序日志名：restart/restart_child/ui/backend/webview2 + .log[.N]。"""
    low = str(name or "").casefold()
    for base in ("restart_child", "restart", "ui", "backend", "webview2"):
        pre = base + ".log"
        if low == pre:
            return True
        if low.startswith(pre + ".") and low[len(pre) + 1:].isdigit():
            return True
    return False


def _managed_log_dest(rel: str) -> str | None:
    """托管文件夹里历史日志的目标相对路径。

 log/ 内保持原位置；logs/ 子树与根目录 restart*/ui/backend/webview2 日志统一归入 log/。
    """
    parts = os.path.normpath(rel).split(os.sep)
    if len(parts) >= 2:
        if parts[0].casefold() == "log":
            return rel
        if parts[0].casefold() == "logs":
            return os.path.join("log", *parts[1:])
    elif len(parts) == 1 and _is_root_log_name(parts[0]):
        return os.path.join("log", parts[0])
    return None


def _managed_log_priority(rel: str) -> int:
    parts = os.path.normpath(rel).split(os.sep)
    if len(parts) >= 2 and parts[0].casefold() == "log":
        return 0
    if len(parts) >= 2 and parts[0].casefold() == "logs":
        return 1
    if len(parts) == 1 and _is_root_log_name(parts[0]):
        return 2
    return 0


def _read_legacy_workspaces_rows(old_abs: str) -> list[dict]:
    """旧布局只有 workspaces.json（无 system.db）时读出登记的仓库行（code/db）。"""
    ws = os.path.join(old_abs, "workspaces.json")
    if not os.path.isfile(ws):
        return []
    try:
        with open(ws, encoding="utf-8-sig") as f:
            data = json.load(f)
    except Exception:                              # noqa: BLE001
        return []
    if not isinstance(data, dict):
        return []
    out = []
    for r in data.get("projects") or []:
        if not isinstance(r, dict):
            continue
        code = str(r.get("code") or "").strip()
        db = str(r.get("db") or "")
        if code and db:
            out.append({"code": code, "db": db})
    return out


def _dest_rel_for(rel: str, dest_by_src: dict | None) -> str:
    """源相对路径 → 实际目标相对路径（缺省保持原相对位置）。"""
    if not dest_by_src:
        return rel
    key = os.path.normcase(os.path.normpath(rel))
    got = dest_by_src.get(key)
    return got if got is not None else rel


def _rewrite_workspaces_obj(data, old_abs: str, target: str, dest_by_src: dict | None = None):
    """把旧 workspaces.json 里位于旧数据目录内的仓库 db 路径改写到新目录；外部路径原样。

 dest_by_src 给出本次实际迁入的相对目标路径（冲突改名 / _legacy_parent 兜底时与
 源相对路径不同）；缺省按原相对位置改写。
    """
    if not isinstance(data, dict):
        return data
    projects = data.get("projects")
    if isinstance(projects, list):
        for r in projects:
            if not isinstance(r, dict):
                continue
            db = r.get("db")
            if not isinstance(db, str) or not db:
                continue
            if not _is_internal_db(db, old_abs):
                continue
            try:
                rel = os.path.relpath(os.path.abspath(db), os.path.abspath(old_abs))
            except ValueError:
                continue
            if rel.startswith("..") or os.path.isabs(rel):
                continue
            d_rel = _dest_rel_for(rel, dest_by_src)
            r["db"] = os.path.join(os.path.abspath(target), d_rel)
    return data


def _build_plan(old_abs: str, old_sys: str, managed: bool) -> dict:
    """生成迁移计划：待复制文件 / 目录、需清理的源文件清单（均只含软件数据）。

 plan["dest"] 把源相对路径映射到目标相对路径（旧布局与托管文件夹里的
 log/、logs/ 与根日志文件统一归入目标 log/，大小写不敏感冲突自动改名保留两份）；
 其余路径保持原相对位置。未知文件 / 未登记目录不进计划，原位保留。
 旧布局只有 workspaces.json 时，按 JSON 登记的仓库枚举内部库与附件并把内部路径改写。
    """
    rows = _read_project_rows(old_sys)
    json_rows: list[dict] = []
    if not os.path.isfile(old_sys):
        json_rows = _read_legacy_workspaces_rows(old_abs)
        rows = json_rows
    internal, external = _split_internal(rows, old_abs)
    rewrite_ws = bool(json_rows and internal)

    if managed:
        dirs, raw_files = _scan_tree(old_abs)
        entries: list[tuple[str, str, int]] = []
        sidecars: set[str] = set()
        extra_cleanup: dict[str, dict] = {}
        seen: set[str] = set()
        for rel, kind, size in raw_files:
            top = (os.sep not in rel and "/" not in rel)
            name = os.path.basename(rel)
            low = name.casefold()
            cred_meta = top and (low == OPEN_CREDENTIAL.casefold()
                                 or low.startswith(OPEN_CREDENTIAL.casefold() + "."))
            if top and (low in (LOCATION_NAME.casefold(), MIGRATION_MARKER.casefold())
                        or cred_meta):
                if low == MIGRATION_MARKER.casefold() or cred_meta:
                    fp = _file_fp(os.path.join(old_abs, rel))
                    if fp is not None:
                        extra_cleanup[rel] = fp
                continue
            if _sidecar_base(old_abs, rel) is not None:
                sidecars.add(rel)
                continue
            if rel not in seen:
                seen.add(rel)
                entries.append((rel, kind, size))

        # 先给 log/ 内原有文件占位，再放 logs/、根日志，大小写不敏感地避免覆盖
        dest: dict[str, str] = {}
        used_norm: set[str] = set()

        def unique_dest_ci(want: str) -> str:
            key = os.path.normcase(want)
            if key not in used_norm:
                used_norm.add(key)
                return want
            root, ext = os.path.splitext(want)
            i = 1
            while True:
                cand = "%s.__legacy%d%s" % (root, i, ext)
                if os.path.normcase(cand) not in used_norm:
                    used_norm.add(os.path.normcase(cand))
                    return cand
                i += 1

        for rel, _kind, _size in sorted(
                entries, key=lambda e: (_managed_log_priority(e[0]), e[0])):
            hist = _managed_log_dest(rel)
            want = hist if hist is not None else rel
            dest[rel] = unique_dest_ci(want)

        src_dirs = set(dirs)
        for rel, _kind, _size in entries:
            cur = os.path.dirname(rel)
            while cur:
                src_dirs.add(cur)
                cur = os.path.dirname(cur)
        dst_dirs: set[str] = set()
        for d_rel in dest.values():
            cur = os.path.dirname(d_rel)
            while cur:
                dst_dirs.add(cur)
                cur = os.path.dirname(cur)
        for d in dirs:
            parts = d.split(os.sep)
            if parts and parts[0].casefold() == "logs":
                continue                            # 旧 logs/ 空目录不重建；日志都进了 log/
            dst_dirs.add(d)
        # 只清理计划时快照里真实存在的侧车；不按后缀把迁移期间新出现的文件认成自己的
        cleanup_rels = set(r for r, _k, _s in entries) | sidecars
        return {"managed": True, "internal": internal, "external": external,
                "dirs": sorted(dst_dirs, key=lambda r: (r.count(os.sep), r)),
                "src_dirs": sorted(src_dirs, key=lambda r: (r.count(os.sep), r)),
                "src_only_dirs": [],
                "dest": dest,
                "files": entries, "explicit_dirs": set(dst_dirs),
                "sys_rel": SYSTEM_DB_NAME,
                "cleanup_rels": cleanup_rels, "extra_cleanup": extra_cleanup}

    files = []
    dest = {}
    used_dest: set[str] = set()                     # 存 normcase 后的小写键（Windows 大小写冲突）
    dst_dirs = set()
    src_dirs = set()
    src_only_dirs = set()
    explicit = set()
    sidecars = set()
    seen = set()

    def add_dirs(rel: str, bucket: set[str]) -> None:
        cur = os.path.dirname(rel)
        while cur:
            bucket.add(cur)
            cur = os.path.dirname(cur)

    def unique_dest(want: str) -> str:
        key = os.path.normcase(want)
        if key not in used_dest:
            used_dest.add(key)
            return want
        root, ext = os.path.splitext(want)
        i = 1
        while True:
            cand = "%s.__legacy%d%s" % (root, i, ext)
            ckey = os.path.normcase(cand)
            if ckey not in used_dest:
                used_dest.add(ckey)
                return cand
            i += 1

    def add_file(src_rel: str, dst_want: str | None = None, kind: str | None = None) -> None:
        src_rel = os.path.normpath(src_rel)
        if src_rel in seen:
            return
        p_full = os.path.join(old_abs, src_rel)
        if not (os.path.isfile(p_full) or os.path.islink(p_full)):
            return
        try:
            size = os.path.getsize(p_full) if os.path.isfile(p_full) else 0
        except OSError:
            size = 0
        seen.add(src_rel)
        if kind is None:
            if os.path.islink(p_full):
                kind = "link"
            elif _is_sqlite_file(p_full):
                kind = "sqlite"
            else:
                kind = "file"
        d_rel = os.path.normpath(dst_want if dst_want is not None else src_rel)
        d_rel = unique_dest(d_rel)
        dest[src_rel] = d_rel
        files.append((src_rel, kind, size))
        add_dirs(src_rel, src_dirs)
        add_dirs(d_rel, dst_dirs)
        if kind == "sqlite":
            for suf in _SIDECARS:
                if os.path.exists(p_full + suf):
                    sidecars.add(src_rel + suf)

    def add_tree(src_dir_rel: str, *, map_to_log: bool = False,
                 explicit_dir: bool = False) -> None:
        base = os.path.join(old_abs, src_dir_rel)
        if not os.path.isdir(base) or _is_reparse_path(base):
            if os.path.isdir(base):
                raise ValueError("源数据目录包含链接 / 联接点，不能自动迁移：%s" % src_dir_rel)
            return
        sub_dirs, sub_files = _scan_tree(base)
        src_dirs.add(src_dir_rel)
        if not sub_files and not sub_dirs:
            src_only_dirs.add(src_dir_rel)
            return
        if explicit_dir:
            d_base = "log" if map_to_log else src_dir_rel
            dst_dirs.add(d_base)
            explicit.add(d_base)
        for sd in sub_dirs:
            srel = os.path.join(src_dir_rel, sd)
            src_dirs.add(srel)
            if map_to_log:
                drel = os.path.join("log", sd)
            else:
                drel = srel
            dst_dirs.add(drel)
            if explicit_dir:
                explicit.add(drel)
        for sf, _skind, _ssize in sub_files:
            srel = os.path.join(src_dir_rel, sf)
            if map_to_log:
                add_file(srel, os.path.join("log", sf))
            else:
                add_file(srel, srel)
        for sd in sub_dirs:
            # 空子目录也保留（旧布局行为），但只对明确程序目录
            ssub = os.path.join(src_dir_rel, sd)
            sbase = os.path.join(old_abs, ssub)
            try:
                has_any = bool(os.listdir(sbase))
            except OSError:
                has_any = False
            if not has_any:
                src_only_dirs.add(ssub)
                if map_to_log:
                    drel = os.path.join("log", sd)
                else:
                    drel = ssub
                dst_dirs.add(drel)
                if explicit_dir:
                    explicit.add(drel)

    # 1) system.db (+ sidecars)
    if os.path.isfile(old_sys):
        add_file(SYSTEM_DB_NAME, SYSTEM_DB_NAME, "sqlite")
    for suf in _SIDECARS:
        if os.path.exists(old_sys + suf):
            sidecars.add(SYSTEM_DB_NAME + suf)

    # 2) 已登记内部仓库（system.db 或旧 workspaces.json）+ 邻居 attachments
    for r in internal:
        db_abs = os.path.abspath(str(r.get("db") or ""))
        try:
            rel = os.path.relpath(db_abs, old_abs)
        except ValueError:
            continue
        if rel.startswith("..") or os.path.isabs(rel):
            continue
        if os.path.isfile(db_abs):
            add_file(rel, rel, "sqlite")
        else:
            add_dirs(os.path.normpath(rel), src_dirs)
            add_dirs(os.path.normpath(rel), dst_dirs)
        for suf in _SIDECARS:
            if os.path.exists(db_abs + suf):
                sidecars.add(os.path.normpath(rel) + suf)
        att = os.path.join(os.path.dirname(db_abs), "attachments")
        if os.path.isdir(att) and _within(att, old_abs) and not _is_reparse_path(att):
            prel = os.path.relpath(att, old_abs)
            add_tree(prel, explicit_dir=True)

    # 4) 程序拥有的目录：attachments/、_purge_backup/、evidence/、log/、logs/
    for name, map_log in (("attachments", False), ("_purge_backup", False),
                          ("evidence", False), ("log", True), ("logs", True)):
        path = os.path.join(old_abs, name)
        if os.path.isdir(path):
            add_tree(name, map_to_log=map_log, explicit_dir=(name in ("attachments", "_purge_backup", "evidence")))

    # 5) 旧布局根目录程序日志（restart.log / restart_child.log / ui.log / backend.log / webview2.log）
    try:
        top_entries = sorted(os.listdir(old_abs))
    except OSError:
        top_entries = []
    for name in top_entries:
        path = os.path.join(old_abs, name)
        if os.path.isfile(path) and not os.path.islink(path) and _is_root_log_name(name):
            add_file(name, os.path.join("log", name))

    # 6) 旧配置 JSON / index.db（交给 SystemDB 首开迁移 / 兼容保留；仅旧 JSON 登记的内部库
    # 改写 workspaces.json 里的内部 db 路径）
    for name in ("settings.json", "workspaces.json", "read_markers.json", "index.db"):
        path = os.path.join(old_abs, name)
        if os.path.isfile(path):
            if name == "index.db":
                kind = "sqlite"
            elif name == "workspaces.json" and rewrite_ws:
                kind = "workspaces_json"
            else:
                kind = None
            add_file(name, name, kind)

    cleanup_rels = set(seen) | sidecars
    all_src_dirs = set(src_dirs) | set(src_only_dirs)
    return {"managed": False, "internal": internal, "external": external,
            "dirs": sorted(dst_dirs, key=lambda r: (r.count(os.sep), r)),
            "src_dirs": sorted(all_src_dirs, key=lambda r: (r.count(os.sep), r)),
            "src_only_dirs": sorted(src_only_dirs),
            "dest": dest,
            "files": files, "explicit_dirs": explicit,
            "sys_rel": SYSTEM_DB_NAME,
            "cleanup_rels": cleanup_rels, "extra_cleanup": {}}


def _plan_conflicts(target: str, plan: dict, *, restoring_default: bool) -> list[str]:
    """目标冲突：整个 BugTavern_System 目标必须排他（除恢复默认的指针外为空）；
 旧布局目标允许无关私有文件，但与本次要写入路径 / SQLite 侧车同名的条目算冲突。"""
    if not os.path.lexists(target):
        return []
    if _is_reparse_path(target):
        return [os.path.basename(target) + "（链接/联接点）"]
    if not os.path.isdir(target):
        return [os.path.basename(target)]
    if plan["managed"]:
        try:
            names = sorted(os.listdir(target))
        except OSError:
            return [os.path.basename(target)]
        if restoring_default:
            names = [n for n in names if n.casefold() != LOCATION_NAME.casefold()]
        return names[:5]
    out: list[str] = []
    seen: set[str] = set()

    def add(name: str) -> None:
        name = str(name).replace("\\", "/")
        if name and name not in seen:
            seen.add(name)
            out.append(name)

    for rel in plan["dirs"]:
        p = os.path.join(target, rel)
        if not os.path.lexists(p):
            continue
        if _is_reparse_path(p) or not os.path.isdir(p):
            add(rel)
        elif rel in plan["explicit_dirs"]:
            add(rel)
    dest = plan.get("dest") or {}
    for rel, kind, _size in plan["files"]:
        d_rel = dest.get(rel, rel)
        p = os.path.join(target, d_rel)
        if os.path.lexists(p):
            add(d_rel)
        if d_rel == plan["sys_rel"] or kind == "sqlite":
            for suf in _SIDECARS:
                if os.path.lexists(p + suf):
                    add(d_rel + suf)
    for name in [SYSTEM_DB_NAME] + [SYSTEM_DB_NAME + s for s in _SIDECARS]:
        if os.path.lexists(os.path.join(target, name)):
            add(name)
    return out


def _unexpected_target_sidecars(target: str, plan: dict) -> list[str]:
    """目标里围绕本次 SQLite 库出现的侧车：迁移从不生成它们，一律当外来冲突保留不删。"""
    dest = plan.get("dest") or {}
    sqlite_rels = {plan.get("sys_rel") or SYSTEM_DB_NAME}
    for rel, kind, _size in plan["files"]:
        if kind == "sqlite":
            sqlite_rels.add(dest.get(rel, rel))
    out: list[str] = []
    for rel in sorted(sqlite_rels):
        for suf in _SIDECARS:
            rel_s = rel + suf
            if os.path.lexists(os.path.join(target, rel_s)):
                out.append(rel_s)
    return out


def _assert_target_sidecars_clear(target: str, plan: dict) -> None:
    late = _unexpected_target_sidecars(target, plan)
    if late:
        raise ValueError("目标目录出现未归属的 SQLite 侧车文件（目标冲突，不覆盖 / 不删除）：%s"
                         % "、".join(late[:5]))


def _check_writable(target: str) -> None:
    """尝试创建目录并写一个探针文件；不可用时抛 ValueError（提示不可用）。"""
    try:
        os.makedirs(target, exist_ok=True)
        if not os.path.isdir(target):
            raise OSError("不是目录")
        fd, probe = tempfile.mkstemp(prefix=".bt-write-", suffix=".tmp", dir=target)
        os.close(fd)
        os.remove(probe)
    except OSError as e:
        raise ValueError("目标目录不可用（无法创建或写入）：%s（%s）" % (target, e))


def _is_internal_db(db: str, root: str) -> bool:
    return bool(db) and _within(db, root)


def _relative_under(path: str, root: str) -> str:
    return os.path.relpath(os.path.abspath(path), os.path.abspath(root))


def _sweep_temp_files(target: str, migration_id: str) -> list[str]:
    """清掉本次迁移 id 的临时文件（.bt-tmp-<id>），只认唯一 id 证明归属。"""
    left: list[str] = []
    if not migration_id or not os.path.isdir(target):
        return left
    tag = ".bt-tmp-" + str(migration_id)
    for dp, dn, fn in os.walk(target, topdown=True, followlinks=False):
        dn[:] = [d for d in dn if not _is_reparse_path(os.path.join(dp, d))]
        for name in fn:
            if tag in name:
                p = os.path.join(dp, name)
                if not _delete_owned_file(p):
                    left.append(p)
        for name in dn:
            p = os.path.join(dp, name)
            if tag in name and os.path.isdir(p) and not _is_reparse_path(p):
                try:
                    if not os.listdir(p):
                        os.rmdir(p)
                except OSError:
                    pass
    return left


def _rollback_target(target: str, created_dirs, created_files: dict,
                     target_existed: bool, migration_id: str | None = None) -> list[str]:
    """只回滚能证明归属且未改变的目标文件；外来 / 已变化的文件保留，空目录才删。"""
    leftovers: list[str] = []
    for rel in reversed(list(created_files)):
        p = os.path.join(target, rel)
        if not os.path.lexists(p):
            continue
        cur = _file_owned_fp(p)
        if _fp_same(cur, created_files[rel]):
            if not _delete_owned_file(p):
                leftovers.append(rel)
        else:
            leftovers.append(rel)
    if migration_id:
        mt = _marker_temp_path(target, migration_id)
        if os.path.lexists(mt):
            if not _delete_owned_file(mt):
                leftovers.append(os.path.basename(mt))
        leftovers.extend(_sweep_temp_files(target, migration_id))
    for rel in sorted(list(created_dirs), key=lambda r: r.count(os.sep), reverse=True):
        p = os.path.join(target, rel)
        try:
            if os.path.isdir(p) and not _is_reparse_path(p) and not os.listdir(p):
                os.rmdir(p)
        except OSError:
            pass
    if not target_existed:
        try:
            if os.path.isdir(target) and not _is_reparse_path(target) and not os.listdir(target):
                os.rmdir(target)
        except OSError:
            pass
    return leftovers


def _rollback_target_attempt(target: str, created_dirs, created_files: dict,
                             target_existed: bool, uid: str,
                             marker_present: bool) -> list[str]:
    """回滚一次未提交的迁移尝试：只删归属未变的目标文件 + 标记 + 本次空目录。"""
    leftovers = _rollback_target(target, created_dirs, created_files, target_existed, uid)
    if marker_present and os.path.isfile(_marker_path(target)):
        if not _delete_owned_file(_marker_path(target)):
            leftovers.append(MIGRATION_MARKER)
    if not target_existed:
        try:
            if os.path.isdir(target) and not _is_reparse_path(target) and not os.listdir(target):
                os.rmdir(target)
        except OSError:
            pass
    return leftovers


def _recover_incomplete_target(target: str, old_abs: str) -> None:
    """目标目录有上次中断留下的迁移标记：若来源就是当前数据目录，只按清单回滚未变文件。"""
    marker = _read_marker(target)
    if marker is None:
        return
    if marker.get("_broken"):
        raise ValueError("目标目录有无法识别的数据目录迁移标记，不能直接覆盖：%s" % target)
    if not _same(str(marker.get("from") or ""), old_abs):
        raise ValueError("目标目录有上次未完成的迁移（来源：%s），与当前数据目录不一致，不能直接覆盖：%s"
                         % (marker.get("from"), target))
    created_files = {k: v for k, v in (marker.get("created_files") or {}).items()
                     if isinstance(v, dict)}
    created_dirs = list(marker.get("created_dirs") or [])
    target_existed = bool(marker.get("target_existed"))
    leftovers = _rollback_target(target, created_dirs, created_files, target_existed,
                                 marker.get("id"))
    mp = _marker_path(target)
    if os.path.isfile(mp) and not _delete_owned_file(mp):
        leftovers.append(MIGRATION_MARKER)
    if not target_existed:
        try:
            if os.path.isdir(target) and not _is_reparse_path(target) and not os.listdir(target):
                os.rmdir(target)
        except OSError:
            pass
    if leftovers:
        raise ValueError("目标目录有上次未完成的迁移残留且已变化，无法安全清理：%s（%s）"
                         % (target, "、".join(str(x) for x in leftovers[:5])))


def _verify_plan_files(old_abs: str, target: str, plan: dict, source_fps: dict,
                       created_files: dict, *, skip_sqlite_covered: bool = True) -> None:
    """校验目标文件齐全、内容与复制时一致（外来改写被发现）；系统库 / 内部仓库另行校验。"""
    for rel in plan["dirs"]:
        p = os.path.join(target, rel)
        if not os.path.isdir(p) or _is_reparse_path(p):
            raise ValueError("校验失败：目标缺少目录 %s" % rel)
    covered = set()
    if skip_sqlite_covered:
        covered.add(plan.get("sys_rel") or SYSTEM_DB_NAME)
        for r in plan.get("internal") or ():
            try:
                covered.add(os.path.relpath(os.path.abspath(str(r.get("db") or "")),
                                            os.path.abspath(old_abs)))
            except ValueError:
                pass
    dest = plan.get("dest") or {}
    for rel, kind, _size in plan["files"]:
        d_rel = dest.get(rel, rel)
        dst = os.path.join(target, d_rel)
        if kind == "link":
            if not os.path.lexists(dst):
                raise ValueError("校验失败：目标缺少链接 %s" % d_rel)
            if not os.path.islink(dst):
                raise ValueError("校验失败：目标链接类型不一致 %s" % d_rel)
            if not _fp_same(_file_fp(dst), source_fps.get(rel)):
                raise ValueError("校验失败：链接内容不一致 %s" % d_rel)
            continue
        if not os.path.isfile(dst):
            raise ValueError("校验失败：目标缺少文件 %s" % d_rel)
        cur_owned = _file_owned_fp(dst)
        if d_rel in created_files and not _fp_same(cur_owned, created_files[d_rel]):
            raise ValueError("校验失败：目标文件在校验前发生变化 %s" % d_rel)
        if kind == "sqlite":
            if skip_sqlite_covered and rel in covered:
                continue
            try:
                c = _connect_sqlite_readonly(dst)
                try:
                    if c.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise ValueError("校验失败：%s 完整性检查未通过" % rel)
                finally:
                    c.close()
            except sqlite3.Error as e:
                raise ValueError("校验失败：%s 打不开（%s）" % (rel, e))
        elif kind == "workspaces_json":
            try:
                with open(os.path.join(old_abs, rel), encoding="utf-8-sig") as f:
                    src_obj = json.load(f)
                with open(dst, encoding="utf-8-sig") as f:
                    dst_obj = json.load(f)
            except Exception as e:                 # noqa: BLE001
                raise ValueError("校验失败：workspaces.json 无法解析（%s）" % e)
            expected = _rewrite_workspaces_obj(src_obj, old_abs, target)
            if dst_obj != expected:
                raise ValueError("校验失败：workspaces.json 内部仓库路径改写不一致 %s" % d_rel)
        else:
            if not _fp_same(_file_fp(dst), source_fps.get(rel)):
                raise ValueError("校验失败：文件内容不一致 %s" % rel)


def _verify_whole_folder(old_abs: str, target: str, internal, old_sys: str,
                         files, dirs, source_fps: dict | None = None,
                         created_files: dict | None = None,
                         dest: dict | None = None) -> None:
    """整文件夹迁移校验：系统库 / 内部仓库（条目数与完整性）+ 目录与其余文件齐全。"""
    _verify_migration(old_abs, target, internal, old_sys)
    plan = {"managed": True, "internal": internal, "dirs": dirs,
            "src_dirs": dirs, "files": files,
            "dest": dest if dest is not None else {r: r for r, _k, _s in files},
            "sys_rel": SYSTEM_DB_NAME}
    _verify_plan_files(old_abs, target, plan, source_fps or {}, created_files or {},
                       skip_sqlite_covered=True)


def _cleanup_source_owned(old_abs: str, plan: dict, cleanup_owned: dict) -> list[str]:
    """切换后清理源：只删清单里指纹仍未变的文件；空目录才删；外来 / 已变化的保留。"""
    leftovers: list[str] = []
    sys_rel = plan.get("sys_rel") or SYSTEM_DB_NAME
    for rel in sorted(cleanup_owned, key=lambda r: (0 if r == sys_rel else 1, r)):
        p = os.path.join(old_abs, rel)
        if not os.path.lexists(p):
            continue
        cur = _file_owned_fp(p)
        if cur is None:
            if os.path.isdir(p) and not _is_reparse_path(p):
                continue
            leftovers.append(rel)
            continue
        if _fp_same(cur, cleanup_owned[rel]):
            if not _delete_owned_file(p):
                leftovers.append(rel)
        else:
            leftovers.append(rel)
    for rel in sorted(plan.get("src_dirs", plan["dirs"]),
                      key=lambda r: r.count(os.sep), reverse=True):
        p = os.path.join(old_abs, rel)
        try:
            if os.path.isdir(p) and not _is_reparse_path(p) and not os.listdir(p):
                os.rmdir(p)
        except OSError:
            pass
    if not _same(old_abs, parent_dir()):
        try:
            if os.path.isdir(old_abs) and not _is_reparse_path(old_abs) and not os.listdir(old_abs):
                os.rmdir(old_abs)
        except OSError:
            pass
    return leftovers


def _pointer_committed(target: str, restoring_default: bool) -> bool:
    """统一提交点：指针有效读回指向目标。"""
    loc = read_location()
    if loc["exists"] and loc["ok"] and _same(loc["data_dir"], target):
        return True
    # 兼容：旧版恢复默认后无指针且默认库完整（正常路径已写指针，不主动降级）
    if restoring_default and (not loc["exists"]) \
            and os.path.isfile(os.path.join(target, SYSTEM_DB_NAME)):
        return True
    return False


def _committed_marker_source(root: str) -> str:
    """当前活动目录里若留有「已提交迁移」的标记，返回它记录的旧源目录（无则空串）。"""
    marker = _read_marker(root)
    if not marker or marker.get("_broken"):
        return ""
    if marker.get("phase") not in ("switching", "switched", "committed"):
        return ""
    src = str(marker.get("from") or "")
    if not src or _same(src, root):
        return ""
    return os.path.abspath(src)


def _finish_committed_marker(old_abs: str) -> tuple[list[str], str]:
    """活动目录里有已提交迁移的标记：按标记里的源清理清单验证归属后补完清理。

 只删清单里文件身份（内容 + dev/ino）仍未变的旧源文件；旧源里改动 / 后写的文件
 保留并列进 leftovers（不删除、不假成功）。返回值 (leftovers, 旧源目录)。
    """
    marker = _read_marker(old_abs)
    if marker is None or marker.get("_broken"):
        return [], ""
    if marker.get("phase") not in ("switching", "switched", "committed"):
        return [], ""
    from_dir = str(marker.get("from") or "")
    if not from_dir or _same(from_dir, old_abs):
        return [], ""
    from_dir = os.path.abspath(from_dir)
    leftovers: list[str] = []
    if "source_cleanup" not in marker and "source_dirs" not in marker:
        # 旧格式标记没有源清单：无法证明清理归属，不删旧源、保留标记
        return ["<缺少旧源清理清单的旧格式标记>"], from_dir
    cleanup_owned = {k: v for k, v in (marker.get("source_cleanup") or {}).items()
                     if isinstance(v, dict)}
    source_dirs = [str(x) for x in (marker.get("source_dirs") or []) if x]
    if os.path.isdir(from_dir):
        if _is_reparse_path(from_dir):
            leftovers.append(from_dir)
        else:
            plan = {"dirs": source_dirs, "src_dirs": source_dirs,
                    "sys_rel": str(marker.get("sys_rel") or SYSTEM_DB_NAME)}
            leftovers = _cleanup_source_owned(from_dir, plan, cleanup_owned)
    if not leftovers:
        mp = _marker_path(old_abs)
        if os.path.isfile(mp) and not _delete_owned_file(mp):
            leftovers.append(MIGRATION_MARKER)
    return leftovers, from_dir


def migrate_data_dir(target: str, *, close_cb=None, _sync=None,
                     _nested_upgrade: bool = False) -> dict:
    """把当前数据目录迁到 target，并写 location.json 切换。失败回滚、旧数据不动。

 说明：
 · target 是用户选的「位置」：`<target>\\BugTavern_System`（所选目录本身已叫
 `BugTavern_System` 时直接用它）；恢复默认传默认目录；
 · 路径比较走真实路径（Windows junction / 符号链接别名不能绕过包含检查）；
 · 目标目录先写迁移标记（.bt-data-dir-migration.json）与创建清单，每个文件先写唯一
 临时名再原子改名，system.db 最后发布；校验通过才切换指针 / 删指针；默认目录带
 未完成标记时不会被当成有效数据目录（旧源仍可读）；
 · 清理只处理清单内且指纹未变的源文件；回滚只删清单内且指纹未变的目标文件，
 外来 / 后写的文件保留；切换前预检源文件是否被占用（Windows 独占探针），
 有活动连接直接取消迁移、不假成功；
 · 源是托管 `BugTavern_System` 文件夹 → 整体迁移；源是旧布局目录 → 只迁软件自己的
 数据，未知文件原位保留。
 _sync(stage, info)：测试用可控同步点（生产调用不传）。
    """
    def emit(stage: str, info=None) -> None:
        if _sync is not None:
            _sync(stage, info or {})

    env = env_data_dir()
    if env:
        raise ValueError("当前用环境变量 BT_DATA_DIR 指定数据目录（%s），优先于设置；"
                         "要去掉 BT_DATA_DIR 后再改" % env)
    old = resolve_data_dir()
    target_in = str(target or "").strip()
    if not target_in:
        raise ValueError("缺目标目录")
    target = resolve_target_dir(target_in)
    old_abs = os.path.abspath(old)
    target_abs = os.path.abspath(target)
    # 真实路径比较：junction / 符号链接别名与真实目录视为同一处
    if _same(old_abs, target_abs):
        if _is_default_root(target_abs):
            # 上次恢复默认已提交但清理 / 标记未完成：幂等补完已提交清理后视为成功
            src_extra = _committed_marker_source(old_abs)
            try:
                lock_dirs = [old_abs] + ([src_extra] if src_extra else [])
                with hold_data_dirs(lock_dirs, wait=migration_lock_wait()):
                    if not _same(resolve_data_dir(), old_abs):
                        raise ValueError("数据目录刚刚发生变化（当前：%s），请刷新后重试"
                                         % resolve_data_dir())
                    marker = _read_marker(old_abs)
                    if marker and not marker.get("_broken") \
                            and marker.get("phase") in _DEFAULT_PHASES_COMMITTED:
                        if close_cb:
                            try:
                                close_cb()
                            except Exception:        # noqa: BLE001
                                pass
                        old_from = os.path.abspath(str(marker.get("from") or old_abs))
                        leftovers, _src = _finish_committed_marker(old_abs)
                        if leftovers:
                            raise ValueError("上次恢复默认已提交，但旧源目录仍有残留：%s（%s）"
                                             % (old_from, "、".join(str(x) for x in leftovers[:5])))
                        return {"ok": True, "from": old_from, "to": old_abs,
                                "managed_folder": bool(marker.get("managed")),
                                "moved_projects": [], "external_kept": [],
                                "restored_default": True, "leftovers": []}
            except DataDirBusy:
                raise
        raise ValueError("目标目录就是当前数据目录：%s" % target_abs)
    # 旧布局父目录 → 其内新默认 BugTavern_System 是既定的升级 / 恢复默认特例，自动允许
    nested_ok = bool(_is_default_root(target_abs)
                     and _same(old_abs, legacy_default_data_dir()))
    if (_within(target_abs, old_abs) or _within(old_abs, target_abs)) and not nested_ok:
        raise ValueError("目标目录不能和当前数据目录互相包含：%s" % target_abs)
    if _is_reparse_path(old_abs):
        raise ValueError("当前数据目录是链接 / 联接点别名，不能自动迁移：%s" % old_abs)
    managed = _is_managed_dir_name(old_abs) or _is_managed_dir_name(_real(old_abs))
    target = target_abs
    uid = uuid.uuid4().hex[:12]
    extra_lock = _committed_marker_source(old_abs)
    lock_dirs = [old_abs, target] + ([extra_lock] if extra_lock else [])
    try:
        with hold_data_dirs(lock_dirs, wait=migration_lock_wait()):
            if not _same(resolve_data_dir(), old_abs):
                raise ValueError("数据目录刚刚发生变化（当前：%s），请刷新后重试"
                                 % resolve_data_dir())
            # 锁内再核一次真实路径重叠（防上面校验与拿锁之间被替换成别名）
            if _same(old_abs, target) or ((_within(target, old_abs) or _within(old_abs, target))
                                          and not nested_ok):
                raise ValueError("目标目录不能和当前数据目录互相包含：%s" % target)
            restoring_default = _is_default_root(target)
            if close_cb:
                try:
                    close_cb()
                except Exception:                # noqa: BLE001
                    pass
            # 上次迁移已到提交点（指针已切 / 旧源清理未完成）：先按标记清单验证归属补完清理
            finished, old_from = _finish_committed_marker(old_abs)
            if finished:
                raise ValueError("上次已提交迁移的旧源目录仍有残留，无法安全继续：%s（%s）"
                                 % (old_from, "、".join(str(x) for x in finished[:5])))
            old_sys = os.path.join(old_abs, SYSTEM_DB_NAME)
            os.makedirs(old_abs, exist_ok=True)

            _recover_incomplete_target(target, old_abs)
            plan = _build_plan(old_abs, old_sys, managed)
            managed = bool(plan["managed"])
            conflicts = _plan_conflicts(target, plan, restoring_default=restoring_default)
            if conflicts:
                raise ValueError("目标目录已有数据 / 文件冲突，不能迁移：%s（%s）"
                                 % (target, "、".join(conflicts[:5])))
            target_existed = os.path.isdir(target)
            _check_writable(target)
            emit("planned", {"old": old_abs, "target": target,
                             "files": [(r, k) for r, k, _s in plan["files"]],
                             "dirs": plan["dirs"], "managed_folder": managed})

            created_dirs: list[str] = []
            created_files: dict[str, dict] = {}
            source_fps: dict[str, dict] = {}
            marker_written = False
            cleanup_owned: dict[str, dict] = {}
            marker: dict = {}
            committed = False
            pointer_attempted = False
            post_commit_errors: list[str] = []
            pointer_snapshot: dict[str, bytes | None] = {}
            skip_cleanup_after_commit = ""

            def save_marker() -> None:
                _write_marker(target, marker)

            try:
                marker = {"version": 1, "id": uid, "from": old_abs, "to": target,
                          "phase": "copying", "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                          "target_existed": target_existed,
                          "created_dirs": created_dirs, "created_files": created_files}
                save_marker()
                marker_written = True

                # 1) 目录（浅 → 深）；已存在的隐式父目录保持原样（旧布局目标允许共存）
                for rel in sorted(plan["dirs"], key=lambda r: r.count(os.sep)):
                    dst = os.path.join(target, rel)
                    if os.path.isdir(dst) and not _is_reparse_path(dst):
                        continue
                    if os.path.lexists(dst):
                        raise ValueError("目标目录已有冲突条目：%s" % rel)
                    try:
                        os.mkdir(dst)            # 排他建目录：竞态出现同名目录不覆盖、不认领
                    except FileExistsError:
                        raise ValueError("目标目录出现相同路径的冲突目录（未覆盖）：%s" % rel)
                    created_dirs.append(rel)
                    save_marker()
                    emit("copied_dir", {"rel": rel})

                sys_rel = plan.get("sys_rel") or SYSTEM_DB_NAME
                dest_map = plan.get("dest") or {}
                ordered = sorted(plan["files"],
                                 key=lambda item: (item[0] == sys_rel, item[0]))
                for rel, kind, _size in ordered:
                    d_rel = dest_map.get(rel, rel)
                    src = os.path.join(old_abs, rel)
                    dst = os.path.join(target, d_rel)
                    if os.path.lexists(dst):
                        raise ValueError("目标目录已有冲突条目：%s" % d_rel)
                    parent = os.path.dirname(dst)
                    if parent and not os.path.isdir(parent):
                        raise ValueError("目标目录缺少父目录：%s" % d_rel)
                    base_name = os.path.basename(dst)
                    tmp = os.path.join(parent or target,
                                       ".%s.bt-tmp-%s" % (base_name, uid))
                    if os.path.lexists(tmp):
                        raise ValueError("目标目录已有冲突临时条目：%s" % os.path.basename(tmp))
                    try:
                        pre_fp = None
                        if kind == "sqlite":
                            _backup_sqlite(src, tmp)
                            src_fp = _file_fp(src)
                            if src_fp is None:
                                raise ValueError("源文件不见了：%s" % rel)
                            # 针对尚未发布的私有临时库改内部仓库路径并校验 / 记指纹：
                            # 已发布的目标 system.db 不再被打开或改写（崩溃点也始终可回滚）
                            if rel == sys_rel:
                                _rewrite_project_paths(tmp, old_abs, target)
                            dst_fp = _file_owned_fp(tmp)
                            if dst_fp is None:
                                raise ValueError("备份后无法读取临时文件：%s" % rel)
                        elif kind == "workspaces_json":
                            pre_fp = _file_fp(src)
                            if pre_fp is None:
                                raise ValueError("源文件不见了：%s" % rel)
                            try:
                                with open(src, encoding="utf-8-sig") as f:
                                    obj = json.load(f)
                                obj = _rewrite_workspaces_obj(obj, old_abs, target)
                                encoded = (json.dumps(obj, ensure_ascii=False, indent=2)
                                           + "\n").encode("utf-8")
                            except Exception as e:   # noqa: BLE001
                                raise ValueError("重写旧配置失败：%s（%s）" % (rel, e))
                            with open(tmp, "xb") as f:
                                f.write(encoded)
                                f.flush()
                                os.fsync(f.fileno())
                            post_fp = _file_fp(src)
                            if not _fp_same(pre_fp, post_fp):
                                raise ValueError("源文件在迁移期间发生变化：%s" % rel)
                            src_fp = post_fp
                            dst_fp = _file_owned_fp(tmp)
                            if dst_fp is None:
                                raise ValueError("重写后无法读取临时文件身份：%s" % rel)
                        elif kind == "link":
                            pre_fp = _file_fp(src)
                            if pre_fp is None:
                                raise ValueError("源链接不见了：%s" % rel)
                            os.symlink(os.readlink(src), tmp)
                            src_fp = pre_fp
                            dst_fp = _file_owned_fp(tmp)
                            if dst_fp is None:
                                raise ValueError("复制链接后无法读取临时文件：%s" % rel)
                        else:
                            pre_fp = _file_fp(src)
                            if pre_fp is None:
                                raise ValueError("源文件不见了：%s" % rel)
                            shutil.copy2(src, tmp)
                            post_fp = _file_fp(src)
                            if not _fp_same(pre_fp, post_fp):
                                raise ValueError("源文件在迁移期间发生变化：%s" % rel)
                            src_fp = post_fp
                            tmp_fp = _file_fp(tmp)
                            if not _fp_same(tmp_fp, pre_fp):
                                raise ValueError("复制后临时文件与源不一致：%s" % rel)
                            dst_fp = _file_owned_fp(tmp)
                            if dst_fp is None:
                                raise ValueError("复制后无法读取临时文件身份：%s" % rel)
                        # 先把目标归属指纹记入清单再排他发布：硬退出在改名后也能证明归属并回滚
                        created_files[d_rel] = dst_fp
                        source_fps[rel] = src_fp
                        save_marker()
                        try:
                            _publish_exclusive(tmp, dst)
                        except OSError:
                            if os.path.lexists(dst):
                                raise ValueError("目标目录出现相同路径的冲突条目（未覆盖）：%s" % d_rel)
                            raise
                    except BaseException:
                        try:
                            if os.path.lexists(tmp):
                                os.remove(tmp)
                        except OSError:
                            pass
                        raise
                    final_fp = _file_owned_fp(dst)
                    if final_fp is None:
                        raise ValueError("复制后无法读取目标文件：%s" % d_rel)
                    if not _fp_same(final_fp, created_files[d_rel]):
                        created_files[d_rel] = final_fp
                        save_marker()
                    emit("copied_file", {"rel": rel, "dest": d_rel, "kind": kind})

                # 2) 校验前的目标库不再打开改写：内部仓库路径已在 system.db 临时文件发布前改写
                emit("before_verify", {})

                # 3) 校验：系统库 / 内部仓库行数与完整性 + 全部文件指纹
                if managed:
                    _verify_whole_folder(old_abs, target, plan["internal"], old_sys,
                                         plan["files"], plan["dirs"],
                                         source_fps=source_fps,
                                         created_files=created_files,
                                         dest=plan["dest"])
                else:
                    _verify_migration(old_abs, target, plan["internal"], old_sys)
                    _verify_plan_files(old_abs, target, plan, source_fps, created_files,
                                       skip_sqlite_covered=True)

                # 4) 源清理清单：清单内且现在内容仍等于复制 / 快照时的记录（记住确切文件身份）
                for rel, fp in source_fps.items():
                    p = os.path.join(old_abs, rel)
                    cur = _file_fp(p)
                    if cur is not None and _fp_same(cur, fp):
                        owned = _file_owned_fp(p)
                        if owned is not None:
                            cleanup_owned[rel] = owned
                for rel, fp in (plan.get("extra_cleanup") or {}).items():
                    p = os.path.join(old_abs, rel)
                    cur = _file_fp(p)
                    if cur is not None and _fp_same(cur, fp):
                        owned = _file_owned_fp(p)
                        if owned is not None:
                            cleanup_owned[rel] = owned
                for rel in plan["cleanup_rels"]:
                    if rel in source_fps or rel in (plan.get("extra_cleanup") or {}):
                        continue
                    owned = _file_owned_fp(os.path.join(old_abs, rel))
                    if owned is not None:
                        cleanup_owned[rel] = owned

                # 5) 切换前预检：源里将被清理的文件若被占用 / 不可删 → 直接取消（不假成功）
                for rel in sorted(cleanup_owned, key=lambda r: (r != sys_rel, r)):
                    p = os.path.join(old_abs, rel)
                    if os.path.isfile(p) and _file_in_use(p):
                        raise ValueError("源数据目录中的文件正被占用或不可删除，迁移已取消"
                                         "（请关闭占用后重试）：%s" % rel)

                # 发布 / 校验期间目标若出现未归属的 SQLite 侧车：冲突保留，不覆盖不删除
                _assert_target_sidecars_clear(target, plan)

                # 发布首次打开归属凭证（已知本次发布的 SQLite 路径清单；排他发布、先记清单）
                cred_dbs = [rel for rel, kind, _size in plan["files"] if kind == "sqlite"]
                if os.path.isfile(os.path.join(target, sys_rel)) and sys_rel not in cred_dbs:
                    cred_dbs.append(sys_rel)
                cred_tmp, cred_dst, cred_fp = _stage_open_credential(
                    target, cred_dbs, old_abs, uid)
                if cred_tmp:
                    created_files[OPEN_CREDENTIAL] = cred_fp
                    save_marker()
                    try:
                        _publish_exclusive(cred_tmp, cred_dst)
                    except OSError:
                        if os.path.lexists(cred_dst):
                            raise ValueError("目标目录已有冲突的首次打开归属凭证（未覆盖）：%s"
                                             % OPEN_CREDENTIAL)
                        raise
                    final_cred_fp = _file_owned_fp(cred_dst)
                    if final_cred_fp is not None \
                            and not _fp_same(final_cred_fp, created_files[OPEN_CREDENTIAL]):
                        created_files[OPEN_CREDENTIAL] = final_cred_fp
                        save_marker()

                # 把已证明归属的旧源清理清单先写进标记：提交后崩溃也能验证归属补完清理
                marker["source_cleanup"] = cleanup_owned
                marker["source_dirs"] = list(plan.get("src_dirs", plan["dirs"]))
                marker["sys_rel"] = sys_rel
                marker["managed"] = managed
                marker["phase"] = "switching"
                save_marker()
                # 验证通过：写 / 删指针切换（恢复默认删指针失败会抛错并回滚）；
                # 提交闸门在 write_location 真正动指针前再核侧车，覆盖标记写入 / 切指针前注入
                guard_token = _COMMIT_SIDECAR_GUARD.set((target, plan))
                try:
                    pointer_snapshot = _snapshot_pointer_files()
                    pointer_attempted = True
                    write_location(target)
                finally:
                    _COMMIT_SIDECAR_GUARD.reset(guard_token)
                committed = _pointer_committed(target, restoring_default)
                if not committed:
                    raise ValueError("数据目录指针未切换成功，已回滚、旧数据原样保留")
                # 统一提交点已过：后续标记 / 钩子失败绝不回滚活动目标
                marker["phase"] = "switched"
                try:
                    save_marker()
                except Exception as pe:             # noqa: BLE001
                    post_commit_errors.append("写 switched 标记失败：%s" % pe)
                try:
                    emit("switched", {"target": target})
                except Exception as pe:             # noqa: BLE001
                    post_commit_errors.append("switched 钩子失败：%s" % pe)
                # 已切指针但尚未清理源：若此刻目标出现未归属侧车，仍可原样回退指针 + 目标
                late_after_commit = _unexpected_target_sidecars(target, plan)
                if late_after_commit:
                    try:
                        _restore_pointer_files(pointer_snapshot)
                    except Exception as re:         # noqa: BLE001
                        skip_cleanup_after_commit = (
                            "目标目录出现未归属的 SQLite 侧车文件（目标冲突），且指针回退失败：%s"
                            % re)
                        post_commit_errors.append(skip_cleanup_after_commit)
                    else:
                        committed = False
                        pointer_attempted = False
                        raise ValueError(
                            "目标目录出现未归属的 SQLite 侧车文件（目标冲突，已回退指针、"
                            "不覆盖 / 不删除）：%s" % "、".join(late_after_commit[:5]))
            except Exception as e:                   # noqa: BLE001
                if not committed and pointer_attempted \
                        and _pointer_committed(target, restoring_default):
                    # 指针已有效读回指向目标 = 已提交；即使写指针后抛错也不再回滚活动目标
                    committed = True
                    post_commit_errors.append(str(e))
                else:
                    leftovers = _rollback_target_attempt(
                        target, created_dirs, created_files, target_existed,
                        uid, marker_written)
                    if isinstance(e, (ValueError, KeyError)):
                        if leftovers:
                            raise ValueError("%s（回滚保留已变化 / 被占用的文件：%s）"
                                             % (e, "、".join(str(x) for x in leftovers[:5])))
                        raise
                    raise ValueError("迁移失败，已回滚、旧数据原样保留：%s" % e)

            if skip_cleanup_after_commit:
                # 指针已切但无法回退、且目标有未归属侧车：不清源、留给上层与首次打开守卫
                raise ValueError(skip_cleanup_after_commit)

            # 6) 已提交：清理源里清单内且身份未变的文件；外来 / 后写文件保留
            import gc
            gc.collect()
            try:
                marker["phase"] = "committed"
                save_marker()
            except Exception as pe:                 # noqa: BLE001 提交后标记写失败不反向报失败
                post_commit_errors.append("写 committed 标记失败：%s" % pe)
            # 清理源之前最后一道目标侧车闸门：源尚未清理，发现冲突仍可回退指针 + 目标
            late_before_cleanup = _unexpected_target_sidecars(target, plan)
            if late_before_cleanup:
                try:
                    _restore_pointer_files(pointer_snapshot)
                except Exception as re:             # noqa: BLE001
                    raise ValueError("目标目录出现未归属的 SQLite 侧车文件（目标冲突），"
                                     "且指针回退失败：%s" % re)
                leftovers = _rollback_target_attempt(
                    target, created_dirs, created_files, target_existed, uid, marker_written)
                raise ValueError("目标目录出现未归属的 SQLite 侧车文件（目标冲突，已回退指针、"
                                 "不覆盖 / 不删除）：%s%s"
                                 % ("、".join(late_before_cleanup[:5]),
                                    ("（回滚保留：%s）" % "、".join(str(x) for x in leftovers[:5]))
                                    if leftovers else ""))
            leftovers = _cleanup_source_owned(old_abs, plan, cleanup_owned)
            for rel in source_fps:
                p = os.path.join(old_abs, rel)
                if os.path.lexists(p) and rel not in leftovers:
                    leftovers.append(rel)
            mp = _marker_path(target)
            if os.path.isfile(mp) and not _delete_owned_file(mp):
                leftovers.append(MIGRATION_MARKER)
            try:
                emit("done", {"target": target})
            except Exception as pe:                 # noqa: BLE001
                post_commit_errors.append("done 钩子失败：%s" % pe)
            result = {"ok": True, "from": old_abs, "to": target,
                      "managed_folder": managed,
                      "moved_projects": [r["code"] for r in plan["internal"]],
                      "external_kept": [r["code"] for r in plan["external"]],
                      "restored_default": restoring_default,
                      "leftovers": leftovers}
            if post_commit_errors:
                result["post_commit_errors"] = post_commit_errors
            return result
    except DataDirBusy:
        raise


def _backup_sqlite(src: str, dst: str) -> None:
    s = sqlite3.connect(src, timeout=15)
    try:
        d = sqlite3.connect(dst)
        try:
            s.backup(d)
        finally:
            d.close()
    finally:
        s.close()


def _rewrite_project_paths(sys_db: str, old_root: str, new_root: str,
                           dest_by_src: dict | None = None) -> None:
    """内部仓库（db 在旧数据目录里）改到新目录；外部仓库路径原样不动。

 dest_by_src 给出实际迁入的目标相对路径；缺省按原相对位置改写。
    """
    c = sqlite3.connect(sys_db, timeout=15)
    try:
        rows = c.execute("SELECT code, db FROM projects").fetchall()
        for code, db in rows:
            db = str(db or "")
            if _is_internal_db(db, old_root):
                rel = _relative_under(db, old_root)
                d_rel = _dest_rel_for(rel, dest_by_src)
                new_db = os.path.join(new_root, d_rel)
                c.execute("UPDATE projects SET db=? WHERE code=?", (new_db, code))
        c.commit()
    finally:
        c.close()


def _verify_migration(old_root: str, new_root: str, internal, old_sys: str) -> None:
    """校验目标：系统库能开且数量对得上；每个内部仓库库能开且条目数一致。"""
    new_sys = os.path.join(new_root, SYSTEM_DB_NAME)
    if os.path.isfile(old_sys):
        if not os.path.isfile(new_sys):
            raise ValueError("校验失败：目标缺少 system.db")
        a = sqlite3.connect(old_sys, timeout=10)
        b = _connect_sqlite_readonly(new_sys)
        try:
            for table in ("settings", "projects", "removed", "read_markers"):
                try:
                    na = a.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
                except sqlite3.Error:
                    na = 0
                try:
                    nb = b.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
                except sqlite3.Error:
                    nb = 0
                if int(na) != int(nb):
                    raise ValueError("校验失败：%s 行数不一致（%s → %s）" % (table, na, nb))
            if b.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("校验失败：目标 system.db 完整性检查未通过")
        finally:
            a.close()
            b.close()
    for r in internal:
        old_db = str(r.get("db") or "")
        rel = _relative_under(old_db, old_root)
        new_db = os.path.join(new_root, rel)
        if not os.path.isfile(new_db):
            raise ValueError("校验失败：目标缺少仓库库文件 %s" % rel)
        if not os.path.isfile(old_db):
            raise ValueError("校验失败：源仓库库文件不见了（%s）" % r.get("code"))
        try:
            ca = sqlite3.connect(old_db, timeout=10)
            cb = _connect_sqlite_readonly(new_db)
            try:
                na = ca.execute("SELECT COUNT(*) FROM items").fetchone()[0]
                nb = cb.execute("SELECT COUNT(*) FROM items").fetchone()[0]
                if int(na) != int(nb):
                    raise ValueError("校验失败：仓库 %s 条目数不一致" % r.get("code"))
                if cb.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("校验失败：仓库 %s 完整性检查未通过" % r.get("code"))
            finally:
                ca.close()
                cb.close()
        except sqlite3.Error as e:
            raise ValueError("校验失败：仓库 %s 打不开（%s）" % (r.get("code"), e))


def _remove_pointer_if_points_default() -> None:
    """新指针存在且指向默认目录、但默认目录还没有 system.db（陈旧指针）时移除，方便回落旧源。"""
    try:
        info = _read_location_file(location_file())
        if info.get("ok") and _same(info.get("data_dir") or "", default_data_dir()):
            _remove_file_quiet(location_file())
    except Exception:                              # noqa: BLE001
        pass


def _cleanup_previous_default(active_dir: str) -> None:
    """旧版默认 `%LOCALAPPDATA%\\BugTavern_System` 的残留：旧指针清理、旧日志迁入当前数据目录。

 保留其中未知文件与仍存在的 system.db（不删用户 / 未迁移数据）；目录只有空目录时移除。
    """
    old = previous_default_data_dir()
    if not os.path.isdir(old) or _is_reparse_path(old):
        return
    if _same(old, active_dir) or _within(active_dir, old):
        return
    # 清理旧指针（新指针已写 / 新指针有效；read_location 新指针优先）
    old_ptr = legacy_location_file()
    if os.path.isfile(old_ptr):
        _remove_file_quiet(old_ptr)
    # 旧默认里的日志迁入当前数据目录 log/（不动 system.db / 其它未知文件）
    logs_plan = _build_plan(old, os.path.join(old, SYSTEM_DB_NAME), managed=False)
    if not _same(active_dir, old) and os.path.isdir(active_dir):
        _migrate_plan_into_existing(old, active_dir, logs_plan,
                                    only_prefixes=("log/",),
                                    ignore_root_names=(SYSTEM_DB_NAME,),
                                    allow_system_db=False)
    # 清空被搬空的 log / log 空目录；旧默认只有空目录时移除
    for rel in sorted(logs_plan.get("src_dirs") or (),
                      key=lambda r: r.count(os.sep), reverse=True):
        pp = os.path.join(old, rel)
        try:
            if os.path.isdir(pp) and not _is_reparse_path(pp) and not os.listdir(pp):
                os.rmdir(pp)
        except OSError:
            pass
    try:
        if os.path.isdir(old) and not os.listdir(old):
            os.rmdir(old)
    except OSError:
        pass


def _migrate_parent_leftovers(active_dir: str) -> list[str]:
    """把父目录 `%LOCALAPPDATA%\\BugTavern` 里残留的程序拥有旧文件迁入当前数据目录并清理源。

 只处理 `_build_plan(legacy)` 认出的程序数据（日志 / 已登记内部仓库与附件 /
 evidence / 旧 JSON / index.db 等）；未知文件 / 未登记库原位保留。返回迁移的源相对路径。
    """
    parent = parent_dir()
    active = os.path.abspath(active_dir)
    if not os.path.isdir(parent) or _same(parent, active) or _within(parent, active):
        return []
    plan = _build_plan(parent, os.path.join(parent, SYSTEM_DB_NAME), managed=False)
    # 排除当前数据目录（万一自定义目录就在父目录下）与默认目录本身
    default_name = os.path.normcase(os.path.basename(default_data_dir()))
    filtered_files = []
    for rel, kind, size in plan["files"]:
        top = rel.replace("\\", "/").split("/", 1)[0]
        if os.path.normcase(top) in (default_name.casefold(), LOCATION_NAME.casefold()):
            continue
        p_full = os.path.join(parent, rel)
        if _same(p_full, active) or _within(active, p_full):
            continue
        filtered_files.append((rel, kind, size))
    plan["files"] = filtered_files
    if not plan["files"] and not plan.get("src_only_dirs"):
        return []
    moved = _migrate_plan_into_existing(parent, active, plan, only_prefixes=None,
                                        ignore_root_names=(),
                                        allow_system_db=False)
    # 清理空目录（只删空的已知程序目录）
    for rel in sorted(plan.get("src_dirs") or (),
                      key=lambda r: r.count(os.sep), reverse=True):
        pp = os.path.join(parent, rel)
        if _same(pp, active) or _same(pp, parent):
            continue
        try:
            if os.path.isdir(pp) and not _is_reparse_path(pp) and not os.listdir(pp):
                os.rmdir(pp)
        except OSError:
            pass
    return moved


def _migrate_plan_into_existing(src_root: str, dst_root: str, plan: dict, *,
                                only_prefixes=None, ignore_root_names=(),
                                allow_system_db: bool = False) -> list[str]:
    """把 plan 里程序拥有的文件安全复制进已有数据目录（冲突改名 / 迁入 _legacy_parent），
 逐文件校验后只在源指纹未变时删源。失败回滚本次新建文件，源不动。
    """
    dest_map = plan.get("dest") or {}
    dst_root = os.path.abspath(dst_root)
    has_sys = os.path.isfile(os.path.join(dst_root, SYSTEM_DB_NAME))
    uid = uuid.uuid4().hex[:12]
    created_files: dict[str, dict] = {}
    created_dirs: list[str] = []

    def ensure_dir(path: str) -> None:
        rel = os.path.relpath(path, dst_root)
        parts = [] if rel in (".", "") else rel.split(os.sep)
        cur = dst_root
        for part in parts:
            cur = os.path.join(cur, part)
            if not os.path.isdir(cur):
                if os.path.lexists(cur):
                    raise ValueError("目标路径被同名文件占用：%s" % cur)
                os.mkdir(cur)
                created_dirs.append(cur)

    def pick_dest(src_rel: str, planned: str) -> str:
        top = src_rel.replace("\\", "/").split("/", 1)[0]
        is_log = planned.replace("\\", "/").startswith("log/")
        if top in ignore_root_names:
            return ""
        if top == SYSTEM_DB_NAME or top.startswith(SYSTEM_DB_NAME + "-"):
            if not allow_system_db and has_sys:
                planned = os.path.join("_legacy_parent", planned)
        if top in ("settings.json", "workspaces.json", "read_markers.json", "index.db"):
            if has_sys:
                planned = os.path.join("_legacy_parent", planned)

        def alt(base: str, n: int) -> str:
            root, ext = os.path.splitext(base)
            return "%s.__legacy%d%s" % (root, n, ext)

        def free(rel: str) -> bool:
            return not os.path.lexists(os.path.join(dst_root, rel))

        if free(planned):
            return planned
        if is_log:
            for n in range(1, 10000):
                c = alt(planned, n)
                if free(c):
                    return c
        else:
            base = os.path.join("_legacy_parent", planned)
            if free(base):
                return base
            for n in range(1, 10000):
                c = alt(base, n)
                if free(c):
                    return c
        raise ValueError("无法为旧文件找到不冲突的目标名：%s" % src_rel)

    moved: list[str] = []
    try:
        snapshots: dict[str, dict | None] = {}
        targets: list[tuple[str, str, str]] = []
        for src_rel, kind, _size in plan["files"]:
            top = src_rel.replace("\\", "/").split("/", 1)[0]
            if top in ignore_root_names:
                continue
            if only_prefixes is not None:
                planned = dest_map.get(src_rel, src_rel)
                if not any(planned.replace("\\", "/").startswith(p)
                           for p in only_prefixes):
                    continue
            if top == SYSTEM_DB_NAME and has_sys and not allow_system_db:
                # 旧 system.db 走 _legacy_parent 保留；不当作活动系统库
                pass
            src = os.path.join(src_root, src_rel)
            if not (os.path.isfile(src) or os.path.islink(src)):
                continue
            planned = dest_map.get(src_rel, src_rel)
            d_rel = pick_dest(src_rel, planned)
            if not d_rel:
                continue
            targets.append((src_rel, kind, d_rel))

        # 实际目标相对路径映射（含冲突走 _legacy_parent / 改名的兜底）：旧 system.db /
        # workspaces.json 若作为活动文件迁入目标根，内部登记路径必须指向真正落位的库。
        actual_dest = {os.path.normcase(os.path.normpath(s)): d
                       for s, _k, d in targets}

        # 先为待处理源（及其 SQLite 侧车）拍指纹快照，后面只删未变源
        target_src = set()
        for src_rel, _kind, _d in targets:
            target_src.add(src_rel)
            snapshots[src_rel] = _file_owned_fp(os.path.join(src_root, src_rel))
        for rel in plan.get("cleanup_rels") or ():
            if rel in snapshots:
                continue
            owner = None
            for suf in _SIDECARS:
                if rel.endswith(suf) and rel[:-len(suf)] in target_src:
                    owner = rel[:-len(suf)]
                    break
            if owner is None:
                continue
            p_full = os.path.join(src_root, rel)
            if os.path.lexists(p_full) and not os.path.isdir(p_full):
                snapshots[rel] = _file_owned_fp(p_full)

        for src_rel, kind, d_rel in targets:
            src = os.path.join(src_root, src_rel)
            dst = os.path.join(dst_root, d_rel)
            parent = os.path.dirname(dst)
            if parent:
                ensure_dir(parent)
            base_name = os.path.basename(dst)
            tmp = os.path.join(parent or dst_root,
                               ".%s.bt-tmp-%s" % (base_name, uid))
            if os.path.lexists(tmp):
                raise ValueError("目标目录已有冲突临时条目：%s" % os.path.basename(tmp))
            try:
                if kind == "sqlite":
                    _backup_sqlite(src, tmp)
                    if not _is_sqlite_file(tmp):
                        raise ValueError("备份后目标不是 SQLite：%s" % src_rel)
                    if os.path.normcase(os.path.normpath(src_rel)) == os.path.normcase(SYSTEM_DB_NAME) \
                            and os.path.normcase(os.path.normpath(d_rel)) == os.path.normcase(SYSTEM_DB_NAME):
                        # 旧父目录 system.db 成为目标活动系统库：内部仓库登记路径改到目标实际落位
                        _rewrite_project_paths(tmp, src_root, dst_root, actual_dest)
                    c = _connect_sqlite_readonly(tmp)
                    try:
                        if c.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                            raise ValueError("旧库校验失败：%s" % src_rel)
                    finally:
                        c.close()
                elif kind == "workspaces_json" \
                        and os.path.normcase(os.path.normpath(d_rel)) == os.path.normcase("workspaces.json"):
                    pre_fp = _file_fp(src)
                    if pre_fp is None:
                        raise ValueError("源文件不见了：%s" % src_rel)
                    try:
                        with open(src, encoding="utf-8-sig") as f:
                            obj = json.load(f)
                        obj = _rewrite_workspaces_obj(obj, src_root, dst_root, actual_dest)
                        encoded = (json.dumps(obj, ensure_ascii=False, indent=2)
                                   + "\n").encode("utf-8")
                    except Exception as e:             # noqa: BLE001
                        raise ValueError("重写旧配置失败：%s（%s）" % (src_rel, e))
                    with open(tmp, "xb") as f:
                        f.write(encoded)
                        f.flush()
                        os.fsync(f.fileno())
                    post_fp = _file_fp(src)
                    if not _fp_same(pre_fp, post_fp):
                        raise ValueError("源文件在迁移期间发生变化：%s" % src_rel)
                    try:
                        with open(tmp, encoding="utf-8") as f:
                            if json.load(f) != obj:
                                raise ValueError("回读不一致")
                    except Exception as e:             # noqa: BLE001
                        raise ValueError("重写后旧配置校验失败：%s（%s）" % (src_rel, e))
                elif kind == "link":
                    os.symlink(os.readlink(src), tmp)
                else:
                    pre_fp = _file_fp(src)
                    if pre_fp is None:
                        raise ValueError("源文件不见了：%s" % src_rel)
                    shutil.copy2(src, tmp)
                    post_fp = _file_fp(src)
                    if not _fp_same(pre_fp, post_fp):
                        raise ValueError("源文件在迁移期间发生变化：%s" % src_rel)
                    if not _fp_same(_file_fp(tmp), pre_fp):
                        raise ValueError("复制后临时文件与源不一致：%s" % src_rel)
                fp = _file_owned_fp(tmp)
                if fp is None:
                    raise ValueError("无法读取临时文件身份：%s" % src_rel)
                created_files[d_rel] = fp
                try:
                    _publish_exclusive(tmp, dst)
                except OSError:
                    if os.path.lexists(dst):
                        # 竞态出现同名：换一个目标名重试一次
                        alt_rel = os.path.join("_legacy_parent", "__race_" + d_rel)
                        dst = os.path.join(dst_root, alt_rel)
                        ensure_dir(os.path.dirname(dst))
                        d_rel = alt_rel
                        created_files[d_rel] = fp
                        _publish_exclusive(tmp, dst)
                    else:
                        raise
            except BaseException:
                try:
                    if os.path.lexists(tmp):
                        os.remove(tmp)
                except OSError:
                    pass
                raise
            final_fp = _file_owned_fp(dst)
            if final_fp is None:
                raise ValueError("复制后无法读取目标文件：%s" % d_rel)
            if not _fp_same(final_fp, created_files[d_rel]):
                created_files[d_rel] = final_fp
            moved.append(src_rel)
    except BaseException:
        # 回滚本次新建且身份未变的目标文件 + 空目录；源保持原样
        for d_rel, fp in reversed(list(created_files.items())):
            dp = os.path.join(dst_root, d_rel)
            if os.path.lexists(dp) and _fp_same(_file_owned_fp(dp), fp):
                _delete_owned_file(dp)
        for d in sorted(created_dirs, key=lambda x: x.count(os.sep), reverse=True):
            try:
                if os.path.isdir(d) and not os.listdir(d):
                    os.rmdir(d)
            except OSError:
                pass
        raise

    # 全部复制校验成功：只删源指纹未变的清单文件（含侧车），再删空目录
    for rel, fp in snapshots.items():
        if fp is None:
            continue
        sp = os.path.join(src_root, rel)
        if os.path.lexists(sp) and not os.path.isdir(sp) \
                and _fp_same(_file_owned_fp(sp), fp):
            _delete_owned_file(sp)
    return moved


def upgrade_default_layout(_sync=None) -> dict:
    """首次使用时把旧默认布局安全升级进新默认（`BugTavern\\BugTavern_System`）。

 · 旧指针 / 新指针有效 → 迁指针、清理旧默认残留与父目录程序旧文件；
 · 上一默认 `%LOCALAPPDATA%\\BugTavern_System` 有 system.db → 整文件夹迁入新默认；
 · 更早旧布局 `%LOCALAPPDATA%\\BugTavern` 直接有数据 → 只迁程序拥有数据，未知保留；
 · 失败回滚（旧数据原样保留），下次调用可重试；已提交标记幂等补清理；
 · `BT_DATA_DIR` 生效时完全不碰默认位置。
    """
    if getattr(_UPGRADE_LOCAL, "active", False):
        return {"ok": True, "skipped": "reentrant"}
    env = env_data_dir()
    if env:
        return {"ok": True, "skipped": "env"}
    _UPGRADE_LOCAL.active = True
    try:
        lock_key = os.path.join(parent_dir(), ".bt-upgrade-lock")
        with hold_data_dirs([lock_key], wait=migration_lock_wait()):
            return _upgrade_default_layout_locked(_sync=_sync)
    finally:
        _UPGRADE_LOCAL.active = False


def _upgrade_default_layout_locked(_sync=None) -> dict:
    parent = parent_dir()
    default = default_data_dir()
    prev = previous_default_data_dir()
    new_ptr = _read_location_file(location_file())
    old_ptr = _read_location_file(legacy_location_file())
    new_valid = bool(new_ptr.get("exists") and new_ptr.get("ok"))
    old_valid = bool(old_ptr.get("exists") and old_ptr.get("ok"))
    new_ready = os.path.isfile(os.path.join(default, SYSTEM_DB_NAME))
    prev_ready = os.path.isfile(os.path.join(prev, SYSTEM_DB_NAME))
    parent_legacy = _parent_has_legacy_data(parent)
    marker = _read_marker(default)
    steps: list[str] = []

    # 1) 默认目录里有未完成 / 已提交迁移标记，且来源是旧默认布局（上一默认 / 旧父目录）：
    # 先走迁移恢复 / 幂等补清理（自定义目录的普通 restore 交给 resolve / 显式重试）
    if marker is not None and not marker.get("_broken"):
        src_from = str(marker.get("from") or "")
        is_legacy_src = bool(src_from) and (
            _same(src_from, prev) or _same(src_from, parent))
        if is_legacy_src:
            nested = _same(src_from, parent)
            try:
                res = migrate_data_dir(default, _sync=_sync, _nested_upgrade=nested)
                if res.get("ok"):
                    steps.append("recover-marker")
                    new_ready = os.path.isfile(os.path.join(default, SYSTEM_DB_NAME))
                    _ensure_default_pointer(default)
                    if _same(resolve_data_dir(), default):
                        _migrate_parent_leftovers(default)
                    return {"ok": True, "upgraded": True, "steps": steps,
                            "result": res, "data_dir": default}
            except ValueError as e:
                if "目标目录就是当前数据目录" not in str(e):
                    raise

    # 2) 有效指针已指向一个自定义目录（或已就绪的默认目录）
    if new_valid:
        target = os.path.abspath(new_ptr.get("data_dir") or "")
        stale_to_source = (
            (_same(target, default) and not new_ready and (prev_ready or parent_legacy))
            or (_same(target, prev) and prev_ready)
            or (_same(target, parent) and parent_legacy))
        if not stale_to_source:
            if old_ptr.get("exists") or os.path.isdir(prev):
                _cleanup_previous_default(target)
            if os.path.isdir(target) and not _same(target, parent):
                _migrate_parent_leftovers(target)
            _ensure_default_pointer(target)
            return {"ok": True, "upgraded": False, "steps": steps,
                    "data_dir": target}

    # 3) 旧指针（上一默认目录内 location.json）有效：把指针迁到新位置
    if old_valid:
        target = os.path.abspath(str(old_ptr.get("data_dir") or ""))
        if target and not (_same(target, prev) and prev_ready):
            write_location(target)
            steps.append("migrate-pointer")
            _cleanup_previous_default(target)
            if os.path.isdir(target) and not _same(target, parent):
                _migrate_parent_leftovers(target)
            _ensure_default_pointer(target)
            return {"ok": True, "upgraded": True, "steps": steps,
                    "data_dir": target}

    # 4) 旧默认布局 → 新默认
    # 指针若陈旧地指向还没有数据的默认目录，先摘掉，才能让 resolve 选中旧源
    if not new_ready and new_valid and _same(new_ptr.get("data_dir") or "", default):
        _remove_pointer_if_points_default()
    if prev_ready and not new_ready:
        res = migrate_data_dir(default, _sync=_sync)
        steps.append("upgrade-previous-default")
        _ensure_default_pointer(default)
        _migrate_parent_leftovers(default)
        return {"ok": True, "upgraded": True, "steps": steps, "result": res,
                "data_dir": default}
    if parent_legacy and not _same(resolve_data_dir(), default):
        # 更早布局：父目录直接放数据 → 子目录新默认（_nested_upgrade 特例）
        if not os.path.isfile(os.path.join(default, SYSTEM_DB_NAME)):
            res = migrate_data_dir(default, _sync=_sync, _nested_upgrade=True)
            steps.append("upgrade-legacy-parent")
            _ensure_default_pointer(default)
            _migrate_parent_leftovers(default)
            return {"ok": True, "upgraded": True, "steps": steps, "result": res,
                    "data_dir": default}

    # 5) 已是默认 / 自定义 / 全新：整理旧指针残留与父目录程序旧文件，补指针
    active = resolve_data_dir()
    if new_valid:
        target = os.path.abspath(str(new_ptr.get("data_dir") or ""))
    else:
        target = active
    if old_valid or old_ptr.get("exists"):
        _cleanup_previous_default(target)
    if os.path.isdir(target) and not _same(target, parent):
        _migrate_parent_leftovers(target)
    if not env_data_dir() and _same(active, default) and (new_ready or os.path.isdir(default)):
        _ensure_default_pointer(default)
    return {"ok": True, "upgraded": False, "steps": steps, "data_dir": active}


def pending_committed_cleanup() -> bool:
    """当前默认目录已生效，但还留着「已提交迁移」的标记（crashed 清理未完成）。"""
    default = default_data_dir()
    marker = _read_marker(default)
    if not marker or marker.get("_broken"):
        return False
    if marker.get("phase") not in _DEFAULT_PHASES_COMMITTED:
        return False
    src = str(marker.get("from") or "")
    if not src or _same(src, default):
        return False
    return "source_cleanup" in marker or "source_dirs" in marker


def restore_default(*, close_cb=None, _sync=None) -> dict:
    """恢复默认数据目录：把数据迁回默认位置并把 location.json 写回默认目录。"""
    default = default_data_dir()
    # 旧布局父目录是 data_dir 的父级：允许「父目录 → 其内新默认 BugTavern_System」特例
    return migrate_data_dir(default, close_cb=close_cb, _sync=_sync,
                            _nested_upgrade=True)


def prune_empty_dirs(root: str) -> list[str]:
    """移除数据目录里不再需要的空目录（自底向上；不删根本身）。"""
    removed: list[str] = []
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        return removed
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        if _same(dirpath, root):
            continue
        if not dirnames and not filenames:
            try:
                os.rmdir(dirpath)
                removed.append(dirpath)
            except OSError:
                pass
    return removed
