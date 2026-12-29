# -*- coding: utf-8 -*-
"""多库路由：把「一个项目一个 sqlite」拼成同一个 Repository 接口。

说明：
 · 项目库放在哪由用户挑（本地盘 / 云盘都行），上层不该知道有几个库、库在哪；
 · 条目编号**按项目**从 #1 递增，跨项目可以重号 —— 所以操作编号时必须带项目上下文；
 · 附件真身落在各库文件旁边的 `attachments/<编号>/` 下，跟库一起搬走；
 · 卡片类型 / 标签都是项目自己的清单。

仓库成员不再各管各的 —— 用户先登记进**全局用户池**
（配置目录 settings.json 的 `members`，规则见 core/projects/members.py），仓库成员只能从池子里加 / 减；
每个仓库至少保留一个成员，新建仓库默认把当前用户加进去。启动时把各仓库已有成员并进池子（升级迁移）。
"""
from __future__ import annotations

import base64
import contextlib
import ctypes
import hashlib
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import stat
import threading
import time

from core.items import transfer as transfer_rules
from core.items import references as ref_rules
from core.items.attachments import unique_attachment_names
from core.items.model import Event, Item, format_item_id, norm_item_id
from core.projects import catalog as catalog_rules
from core.projects import members as member_rules
from core.projects import permissions as perm_rules
from core.projects.model import Project, repo_name_problem

from . import clock
from .sqlite_repo import SqliteStore
from .user_settings import UserSettings
from .workspaces import Workspaces, config_dir, default_repo_parent
from . import data_dir as data_dir_mod
from . import ledger_inject

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico"}
MAX_FILE = 20 * 1024 * 1024          # 单个附件 20MB
MAX_TOTAL = 100 * 1024 * 1024        # 一次更新 100MB
_BADNAME = re.compile(r'[\x00-\x1f\\/:*?"<>|]')


def _safe_label(item_id: str) -> str:
    """条目编号 → 安全的文件夹名。"""
    return _BADNAME.sub("_", str(item_id).lstrip("#")).strip(" .") or "item"


def _safe_filename(name: str) -> str:
    out = _BADNAME.sub("_", os.path.basename(str(name or "file"))).strip(" .")
    return (out or "file")[:80]


# ---------- 跨仓库转移的跨库事务 + 附件 staging 工具（仅 adapters） ----------
_TRANSFER_STAGING = ".bt_transfer_staging"
_TRANSFER_MARKER = ".bt-transfer.json"
_TRANSFER_LOCK = ".bt-transfer.lock"
_ACTIVE_STAGING_TOKENS: set[str] = set()
_ACTIVE_STAGING_GUARD = threading.Lock()


def _xfer_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


_XFER_GENERIC_READ = 0x80000000
_XFER_GENERIC_WRITE = 0x40000000
_XFER_DELETE = 0x00010000
_XFER_FILE_SHARE_READ = 0x1
_XFER_FILE_SHARE_WRITE = 0x2
_XFER_FILE_SHARE_DELETE = 0x4
_XFER_OPEN_EXISTING = 3
_XFER_OPEN_ALWAYS = 4
_XFER_FILE_ATTRIBUTE_NORMAL = 0x80
_XFER_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_XFER_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_XFER_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_XFER_INVALID_HANDLE = ctypes.c_void_p(-1).value


class _XferFileDispositionInfo(ctypes.Structure):
    _fields_ = [("DeleteFile", ctypes.c_ubyte)]


def _xfer_win32():
    """最小 kernel32 绑定；仅在 os.name == 'nt' 时调用。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
    ]
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    k32.SetFileInformationByHandle.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32,
    ]
    k32.SetFileInformationByHandle.restype = ctypes.c_int
    return k32


def _xfer_note(diagnostics, code: str, detail: str) -> str:
    msg = "%s: %s" % (code, detail)
    if isinstance(diagnostics, list):
        diagnostics.append(msg)
    return msg


def _xfer_attach_note(exc: BaseException, diagnostics) -> None:
    if not diagnostics or not hasattr(exc, "add_note"):
        return
    try:
        exc.add_note("暂存清理诊断：" + "；".join(str(d) for d in diagnostics))
    except Exception:                             # noqa: BLE001
        pass


def _xfer_bound_delete_supported() -> bool:
    """是否具备「句柄绑定已验身份后处置」能力；没有的平台一律保留文件并出诊断。"""
    return os.name == "nt"


def _xfer_handle_invalid(handle) -> bool:
    return not handle or handle == _XFER_INVALID_HANDLE


def _xfer_close_win_handle(handle) -> None:
    if not _xfer_handle_invalid(handle):
        try:
            _xfer_win32().CloseHandle(ctypes.c_void_p(handle))
        except Exception:                         # noqa: BLE001
            pass


class _XferDirGuard:
    """打开的目录句柄：阻止目录被改名 / 删除，并只通过同一句柄处置空目录。"""

    def __init__(self, path: str, handle, fd: int, k32):
        self.path = path
        self.handle = handle
        self.fd = fd
        self.k32 = k32
        self._closed = False

    def names(self) -> list[str] | None:
        try:
            return os.listdir(self.path)
        except OSError:
            return None

    def remove_empty(self, diagnostics=None) -> bool:
        if self._closed:
            return False
        info = _XferFileDispositionInfo(1)
        ok = self.k32.SetFileInformationByHandle(
            ctypes.c_void_p(self.handle), 4, ctypes.byref(info), ctypes.sizeof(info))
        if not ok:
            err = ctypes.get_last_error()
            code = "directory_not_empty" if err in (145, 0x91) else "directory_remove_failed"
            _xfer_note(
                diagnostics, code,
                "无法按目录句柄移除空目录（WinError %s），已保留：%s" % (err, self.path))
            return False
        try:
            os.close(self.fd)
            self.fd = None
            self._closed = True
        except OSError as exc:
            _xfer_note(
                diagnostics, "directory_close_failed",
                "目录删除标记已设置但关闭句柄失败（%s），已保留：%s" % (exc, self.path))
            return False
        return True

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


def _xfer_open_dir_guard(dir_path: str, diagnostics=None) -> _XferDirGuard | None:
    """安全打开目录句柄：非可确认普通目录（链接 / 重解析点 / 非目录）一律拒绝并保留。"""
    if not dir_path:
        _xfer_note(diagnostics, "unsafe_directory", "目录路径为空，已保留")
        return None
    if not _xfer_bound_delete_supported():
        _xfer_note(
            diagnostics, "unsupported_platform",
            "当前平台无法保证将已验证目录 / 文件身份绑定到句柄处置，已保留：%s" % dir_path)
        return None
    if os.name != "nt":
        _xfer_note(
            diagnostics, "unsupported_platform",
            "当前平台无法保证将已验证目录 / 文件身份绑定到句柄处置，已保留：%s" % dir_path)
        return None
    path = os.path.abspath(dir_path)
    try:
        k32 = _xfer_win32()
        handle = k32.CreateFileW(
            path,
            0x1 | 0x80 | _XFER_DELETE,              # LIST | READ_ATTRIBUTES | DELETE
            _XFER_FILE_SHARE_READ | _XFER_FILE_SHARE_WRITE,  # 不共享删除 / 改名
            None, _XFER_OPEN_EXISTING,
            _XFER_FILE_FLAG_BACKUP_SEMANTICS | _XFER_FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
        if _xfer_handle_invalid(handle):
            _xfer_note(
                diagnostics, "directory_guard_failed",
                "无法打开并锁定目录（WinError %s），已保留：%s"
                % (ctypes.get_last_error(), path))
            return None
        try:
            import msvcrt
            fd = msvcrt.open_osfhandle(
                handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        except OSError as exc:
            _xfer_close_win_handle(handle)
            _xfer_note(
                diagnostics, "directory_guard_failed",
                "无法接管目录句柄（%s），已保留：%s" % (exc, path))
            return None
        try:
            st = os.fstat(fd)
            attrs = int(getattr(st, "st_file_attributes", 0))
            if (not stat.S_ISDIR(st.st_mode)
                    or (attrs & _XFER_FILE_ATTRIBUTE_REPARSE_POINT)):
                _xfer_note(
                    diagnostics, "unsafe_directory",
                    "目录不是可确认的普通目录（链接 / 重解析点 / 非目录），已保留：%s" % path)
                os.close(fd)
                return None
            return _XferDirGuard(path, handle, fd, k32)
        except OSError as exc:
            try:
                os.close(fd)
            except OSError:
                pass
            _xfer_note(
                diagnostics, "directory_guard_failed",
                "无法核验目录身份（%s），已保留：%s" % (exc, path))
            return None
    except Exception as exc:                      # noqa: BLE001
        _xfer_note(
            diagnostics, "directory_guard_failed",
            "打开目录句柄失败（%s），已保留：%s" % (exc, path))
        return None


def _xfer_remove_empty_dir(staging_root: str, diagnostics=None) -> bool:
    """只在目录为空且能按句柄确认时移除目录；非空不算错误，无法保证则保留并出诊断。"""
    if not staging_root or not os.path.lexists(staging_root):
        return True
    guard = _xfer_open_dir_guard(staging_root, diagnostics=diagnostics)
    if guard is None:
        return False
    try:
        names = guard.names()
        if names is None:
            _xfer_note(
                diagnostics, "directory_list_failed",
                "无法列出目录，已保留：%s" % staging_root)
            return False
        if names:
            return True
        return guard.remove_empty(diagnostics=diagnostics)
    finally:
        guard.close()


def _xfer_read_regular_bytes(path: str, *, max_bytes: int = 1024 * 1024,
                             diagnostics=None, label: str = "文件"):
    """按句柄读取普通文件并返回 (bytes, 身份)；链接 / 重解析点 / 非普通文件拒绝。"""
    raw_path = os.path.abspath(path)
    if os.name == "nt":
        handle = None
        fd = None
        try:
            k32 = _xfer_win32()
            handle = k32.CreateFileW(
                raw_path, _XFER_GENERIC_READ, _XFER_FILE_SHARE_READ, None,
                _XFER_OPEN_EXISTING,
                _XFER_FILE_ATTRIBUTE_NORMAL | _XFER_FILE_FLAG_OPEN_REPARSE_POINT,
                None,
            )
            if _xfer_handle_invalid(handle):
                _xfer_note(
                    diagnostics, "file_open_failed",
                    "无法安全打开%s（WinError %s），已保留：%s"
                    % (label, ctypes.get_last_error(), path))
                return None, None
            try:
                import msvcrt
                fd = msvcrt.open_osfhandle(
                    handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
                handle = None
            except OSError as exc:
                _xfer_note(
                    diagnostics, "file_open_failed",
                    "无法接管%s句柄（%s），已保留：%s" % (label, exc, path))
                _xfer_close_win_handle(handle)
                return None, None
            st = os.fstat(fd)
            attrs = int(getattr(st, "st_file_attributes", 0))
            if (not stat.S_ISREG(st.st_mode)
                    or (attrs & _XFER_FILE_ATTRIBUTE_REPARSE_POINT)):
                _xfer_note(
                    diagnostics, "unsafe_object",
                    "%s不是可确认的普通文件（链接 / 重解析点 / 非普通文件），已保留：%s"
                    % (label, path))
                return None, None
            if int(st.st_size) > max_bytes:
                _xfer_note(
                    diagnostics, "object_too_large",
                    "%s超过允许读取大小，已保留：%s" % (label, path))
                return None, None
            chunks = []
            total = 0
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > max_bytes:
                    _xfer_note(
                        diagnostics, "object_too_large",
                        "%s超过允许读取大小，已保留：%s" % (label, path))
                    return None, None
            data = b"".join(chunks)
            expected = {
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "dev": int(getattr(st, "st_dev", 0)),
                "ino": int(getattr(st, "st_ino", 0)),
            }
            return data, expected
        except OSError as exc:
            _xfer_note(
                diagnostics, "file_open_failed",
                "读取%s失败（%s），已保留：%s" % (label, exc, path))
            return None, None
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if handle is not None:
                _xfer_close_win_handle(handle)
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(raw_path, flags)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                _xfer_note(
                    diagnostics, "unsafe_object",
                    "%s不是可确认的普通文件，已保留：%s" % (label, path))
                return None, None
            if int(st.st_size) > max_bytes:
                _xfer_note(
                    diagnostics, "object_too_large",
                    "%s超过允许读取大小，已保留：%s" % (label, path))
                return None, None
            chunks = []
            total = 0
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > max_bytes:
                    _xfer_note(
                        diagnostics, "object_too_large",
                        "%s超过允许读取大小，已保留：%s" % (label, path))
                    return None, None
            data = b"".join(chunks)
            return data, {
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "dev": int(getattr(st, "st_dev", 0)),
                "ino": int(getattr(st, "st_ino", 0)),
            }
        finally:
            os.close(fd)
    except OSError as exc:
        _xfer_note(
            diagnostics, "file_open_failed",
            "无法安全打开%s（%s），已保留：%s" % (label, exc, path))
        return None, None


def _xfer_bound_delete_file(path: str, expected: dict, *, diagnostics=None,
                            label: str = "文件") -> bool:
    """在同一句柄上重新核验文件身份并标记删除；身份不符 / 平台或对象不能保证时保留并出诊断。

 这里不做「先 stat 再按路径删除」：打开句柄后 fstat + 读取哈希都在同一句柄上，随后用
 SetFileInformationByHandle(FileDispositionInfo) 标记关闭即删，消除校验与删除之间的路径空档。
    """
    if not _xfer_bound_delete_supported():
        _xfer_note(
            diagnostics, "unsupported_platform",
            "当前平台无法保证将已验证%s身份绑定到句柄删除，已保留：%s" % (label, path))
        return False
    if os.name != "nt":
        _xfer_note(
            diagnostics, "unsupported_platform",
            "当前平台无法保证将已验证%s身份绑定到句柄删除，已保留：%s" % (label, path))
        return False
    if not isinstance(expected, dict) or "size" not in expected or "sha256" not in expected:
        _xfer_note(
            diagnostics, "invalid_identity",
            "缺少已验证身份，已保留%s：%s" % (label, path))
        return False
    raw_path = os.path.abspath(path)
    handle = None
    fd = None
    try:
        k32 = _xfer_win32()
        handle = k32.CreateFileW(
            raw_path, _XFER_GENERIC_READ | _XFER_DELETE,
            _XFER_FILE_SHARE_READ,                # 不共享写 / 删：持句柄期间对象不可改
            None, _XFER_OPEN_EXISTING,
            _XFER_FILE_ATTRIBUTE_NORMAL | _XFER_FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
        if _xfer_handle_invalid(handle):
            _xfer_note(
                diagnostics, "bound_open_failed",
                "无法打开%s句柄（WinError %s），已保留：%s"
                % (label, ctypes.get_last_error(), path))
            return False
        try:
            import msvcrt
            fd = msvcrt.open_osfhandle(
                handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
            handle = None
        except OSError as exc:
            _xfer_note(
                diagnostics, "bound_open_failed",
                "无法接管%s句柄（%s），已保留：%s" % (label, exc, path))
            _xfer_close_win_handle(handle)
            return False
        st = os.fstat(fd)
        attrs = int(getattr(st, "st_file_attributes", 0))
        if (not stat.S_ISREG(st.st_mode)
                or (attrs & _XFER_FILE_ATTRIBUTE_REPARSE_POINT)):
            _xfer_note(
                diagnostics, "unsafe_object",
                "%s不是可确认的普通文件（链接 / 重解析点 / 非普通文件），已保留：%s"
                % (label, path))
            return False
        if "dev" in expected and int(st.st_dev) != int(expected.get("dev") or 0):
            _xfer_note(
                diagnostics, "identity_changed",
                "%s对象已变化（设备身份不符），已保留：%s" % (label, path))
            return False
        if "ino" in expected and int(st.st_ino) != int(expected.get("ino") or 0):
            _xfer_note(
                diagnostics, "identity_changed",
                "%s对象已变化（文件身份不符），已保留：%s" % (label, path))
            return False
        if int(st.st_size) != int(expected["size"]):
            _xfer_note(
                diagnostics, "identity_changed",
                "%s大小与已验证身份不符，已保留：%s" % (label, path))
            return False
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > int(expected["size"]):
                _xfer_note(
                    diagnostics, "identity_changed",
                    "%s内容超出已验证大小，已保留：%s" % (label, path))
                return False
        data = b"".join(chunks)
        if len(data) != int(expected["size"]) or hashlib.sha256(data).hexdigest() != str(
                expected["sha256"]).lower():
            _xfer_note(
                diagnostics, "identity_changed",
                "%s内容与已验证身份不符，已保留：%s" % (label, path))
            return False
        info = _XferFileDispositionInfo(1)
        ok = k32.SetFileInformationByHandle(
            ctypes.c_void_p(handle if handle is not None else _xfer_fd_handle(fd)),
            4, ctypes.byref(info), ctypes.sizeof(info))
        if not ok:
            _xfer_note(
                diagnostics, "bound_delete_failed",
                "无法按句柄标记删除%s（WinError %s），已保留：%s"
                % (label, ctypes.get_last_error(), path))
            return False
        try:
            os.close(fd)
            fd = None
        except OSError as exc:
            _xfer_note(
                diagnostics, "bound_delete_failed",
                "关闭%s句柄失败（%s），已保留：%s" % (label, exc, path))
            return False
        return True
    except OSError as exc:
        _xfer_note(
            diagnostics, "bound_delete_failed",
            "处置%s失败（%s），已保留：%s" % (label, exc, path))
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if handle is not None:
            _xfer_close_win_handle(handle)


def _xfer_fd_handle(fd: int):
    """取 msvcrt.open_osfhandle 对应 fd 的底层 Windows 句柄。"""
    import msvcrt
    return msvcrt.get_osfhandle(fd)


def _xfer_fd_identity(fd: int, *, max_bytes: int = 4096, diagnostics=None):
    """从已打开句柄读取身份（大小 / 哈希 / 设备 / inode），用于锁文件后续绑定删除。"""
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            _xfer_note(diagnostics, "unsafe_object", "锁文件不是普通文件，已保留")
            return None
        if int(st.st_size) > max_bytes:
            _xfer_note(diagnostics, "object_too_large", "锁文件超过预期大小，已保留")
            return None
        os.lseek(fd, 0, os.SEEK_SET)
        data = os.read(fd, max_bytes + 1)
        os.lseek(fd, 0, os.SEEK_SET)
        if len(data) > max_bytes or len(data) != int(st.st_size):
            _xfer_note(diagnostics, "identity_changed", "锁文件读取不一致，已保留")
            return None
        return {
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "dev": int(getattr(st, "st_dev", 0)),
            "ino": int(getattr(st, "st_ino", 0)),
        }
    except OSError as exc:
        _xfer_note(diagnostics, "lock_identity_failed", "无法读取锁文件身份（%s），已保留" % exc)
        return None


def _xfer_try_lock(path: str, *, create: bool = True, diagnostics=None):
    """非阻塞独占锁住暂存目录里的锁文件（跨进程）；拿不到返回 None。

 Windows 上用不带 FILE_SHARE_DELETE 的句柄打开并校验普通文件 / 非重解析点，
 持有锁期间其他人不能改名 / 删除锁文件；拿不到锁时不写诊断（活跃目录属正常情况）。
    """
    if os.name == "nt":
        handle = None
        fd = None
        try:
            k32 = _xfer_win32()
            # create=False 只打开既有锁（供陈旧回收在确认归属前使用）：只请求读 + 删除，
            # 不请求写权限、不初始化内容；空锁文件保持为空，直到 marker 归属确认后才会处置。
            lock_access = _XFER_GENERIC_READ | _XFER_DELETE
            if create:
                lock_access |= _XFER_GENERIC_WRITE
            handle = k32.CreateFileW(
                os.path.abspath(path),
                lock_access,
                _XFER_FILE_SHARE_READ | _XFER_FILE_SHARE_WRITE,
                None, _XFER_OPEN_ALWAYS if create else _XFER_OPEN_EXISTING,
                _XFER_FILE_ATTRIBUTE_NORMAL | _XFER_FILE_FLAG_OPEN_REPARSE_POINT,
                None,
            )
            if _xfer_handle_invalid(handle):
                err = ctypes.get_last_error()
                if diagnostics is not None and err not in (32, 33):
                    _xfer_note(
                        diagnostics, "lock_open_failed",
                        "无法安全打开锁文件（WinError %s）：%s" % (err, path))
                return None
            import msvcrt
            try:
                fd = msvcrt.open_osfhandle(
                    handle,
                    (os.O_RDWR if create else os.O_RDONLY)
                    | getattr(os, "O_BINARY", 0))
                handle = None
            except OSError:
                _xfer_close_win_handle(handle)
                handle = None
                return None
            try:
                st = os.fstat(fd)
                attrs = int(getattr(st, "st_file_attributes", 0))
                if (not stat.S_ISREG(st.st_mode)
                        or (attrs & _XFER_FILE_ATTRIBUTE_REPARSE_POINT)):
                    if diagnostics is not None:
                        _xfer_note(
                            diagnostics, "unsafe_lock_object",
                            "锁文件不是可确认的普通文件（链接 / 重解析点 / 非普通文件）：%s"
                            % path)
                    os.close(fd)
                    fd = None
                    return None
                if create and int(st.st_size) == 0:
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.write(fd, b"\0")
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                except OSError:
                    os.close(fd)
                    fd = None
                    return None
                locked_fd = fd
                fd = None
                return locked_fd
            except OSError:
                return None
            finally:
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
        except Exception:                         # noqa: BLE001
            if handle is not None:
                _xfer_close_win_handle(handle)
            return None
    try:
        flags = (os.O_RDWR | os.O_CREAT) if create else os.O_RDONLY
        flags |= getattr(os, "O_NOFOLLOW", 0)
        import fcntl
        fd = os.open(path, flags, 0o600)
    except Exception:                             # noqa: BLE001
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            if diagnostics is not None:
                _xfer_note(
                    diagnostics, "unsafe_lock_object",
                    "锁文件不是可确认的普通文件：%s" % path)
            try:
                os.close(fd)
            except OSError:
                pass
            return None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                os.close(fd)
            except OSError:
                pass
            return None
        return fd
    except Exception:                             # noqa: BLE001
        try:
            os.close(fd)
        except OSError:
            pass
        return None


def _xfer_unlock_file(fd) -> None:
    if fd is None:
        return
    try:
        if os.name == "nt":
            try:
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            except Exception:                     # noqa: BLE001
                pass
        else:
            try:
                import fcntl
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            except Exception:                     # noqa: BLE001
                pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _xfer_release_staging_token(token: str, lock_fd=None) -> None:
    if token:
        with _ACTIVE_STAGING_GUARD:
            _ACTIVE_STAGING_TOKENS.discard(token)
    if lock_fd is not None:
        _xfer_unlock_file(lock_fd)


def _xfer_dispose_lock_fd(fd, expected: dict, *, diagnostics=None) -> bool:
    """在仍持有锁的同一句柄上身份、标记关闭即删，再解锁关闭。

 锁文件从打开 / 加锁到处置都用同一个句柄，不再按路径重新打开删除；若平台不支持或
 句柄里的对象身份与预期不符，则保留锁文件并记录诊断（本函数始终负责释放该 fd）。
    """
    if fd is None:
        _xfer_note(diagnostics, "lock_unavailable", "缺少暂存锁句柄，已保留锁文件")
        return False
    if not _xfer_bound_delete_supported() or os.name != "nt":
        _xfer_note(
            diagnostics, "unsupported_platform",
            "当前平台无法保证将已验证锁文件身份绑定到句柄删除，已保留锁文件")
        _xfer_unlock_file(fd)
        return False
    try:
        current = _xfer_fd_identity(fd, diagnostics=diagnostics)
        if current is None or not isinstance(expected, dict):
            _xfer_unlock_file(fd)
            return False
        for key in ("size", "sha256", "dev", "ino"):
            if key in expected and current.get(key) != expected.get(key):
                _xfer_note(
                    diagnostics, "identity_changed",
                    "暂存锁文件内容或对象身份在处置前变化，已保留锁文件")
                _xfer_unlock_file(fd)
                return False
        k32 = _xfer_win32()
        info = _XferFileDispositionInfo(1)
        ok = k32.SetFileInformationByHandle(
            ctypes.c_void_p(_xfer_fd_handle(fd)), 4,
            ctypes.byref(info), ctypes.sizeof(info))
        if not ok:
            _xfer_note(
                diagnostics, "bound_delete_failed",
                "无法按句柄标记删除暂存锁文件（WinError %s），已保留锁文件"
                % ctypes.get_last_error())
            _xfer_unlock_file(fd)
            return False
        # 删除已绑定到同一句柄：先解锁（仍打开）再关闭触发删除。
        try:
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        except Exception:                         # noqa: BLE001
            pass
        try:
            os.close(fd)
        except OSError as exc:
            _xfer_note(
                diagnostics, "bound_delete_failed",
                "关闭暂存锁句柄失败（%s），锁文件可能残留" % exc)
            return False
        return True
    except Exception as exc:                      # noqa: BLE001
        _xfer_note(
            diagnostics, "bound_delete_failed",
            "处置暂存锁文件失败（%s），已保留锁文件" % exc)
        _xfer_unlock_file(fd)
        return False


def _xfer_manifest_files(marker) -> list[dict] | None:
    """校验并返回 marker 清单里的文件身份（staged_name / size / sha256）。

 清单不合法（缺字段、路径越界、重复名、哈希格式错等）返回 None；调用方据此一律不动文件。
    """
    if not isinstance(marker, dict):
        return None
    files = marker.get("files")
    if not isinstance(files, list):
        return None
    out: list[dict] = []
    seen: set[str] = set()
    for entry in files:
        if not isinstance(entry, dict):
            return None
        name = str(entry.get("staged_name") or "")
        if (not name or name in (".", "..") or name.startswith(".")
                or name != os.path.basename(name) or "/" in name or "\\" in name
                or _BADNAME.search(name)):
            return None
        if name in seen:
            return None
        seen.add(name)
        sha = str(entry.get("sha256") or "").lower()
        if len(sha) != 64 or any(ch not in "0123456789abcdef" for ch in sha):
            return None
        raw_size = entry.get("size")
        if isinstance(raw_size, bool):
            return None
        try:
            size = int(raw_size)
        except (TypeError, ValueError):
            return None
        if size < 0:
            return None
        out.append({"staged_name": name, "size": size, "sha256": sha})
    return out


def _xfer_valid_marker(marker, *, token: str, source_code: str,
                       source_item_id: str, target_code: str) -> bool:
    """校验暂存 marker 能证明「这是同一笔中断转移的暂存」且清单安全。"""
    if not isinstance(marker, dict):
        return False
    if str(marker.get("transfer_token") or "") != str(token or ""):
        return False
    if str(marker.get("source_project") or "") != str(source_code or ""):
        return False
    if str(marker.get("source_item") or "") != str(source_item_id or ""):
        return False
    if str(marker.get("target_project") or "") != str(target_code or ""):
        return False
    return _xfer_manifest_files(marker) is not None


def _xfer_read_marker_verified(path: str, diagnostics=None):
    """安全读取 marker 并返回 (marker, 文件身份)；非普通文件 / 非法 JSON 返回 (None, None)。"""
    raw, ident = _xfer_read_regular_bytes(
        path, max_bytes=1024 * 1024, diagnostics=diagnostics, label="清单文件")
    if raw is None or ident is None:
        return None, None
    try:
        marker = json.loads(raw.decode("utf-8"))
    except Exception:                             # noqa: BLE001
        _xfer_note(diagnostics, "invalid_marker", "清单不是合法 JSON：%s" % path)
        return None, None
    if not isinstance(marker, dict):
        _xfer_note(diagnostics, "invalid_marker", "清单结构不合法：%s" % path)
        return None, None
    return marker, ident


def _xfer_read_marker(path: str):
    marker, _ident = _xfer_read_marker_verified(path)
    return marker


def _xfer_manifest_entry_identity(entry: dict) -> dict:
    return {"size": int(entry["size"]), "sha256": str(entry["sha256"]).lower()}


def _xfer_clean_manifest_entries(dir_path: str, entries: list[dict],
                                 diagnostics=None) -> bool:
    """只处置与清单身份完全一致、且在删除句柄上重新核验通过的文件。

 每个文件都通过 `_xfer_bound_delete_file` 在同一句柄上核验身份并标记关闭即删；
 未知 / 变更 / 非普通文件、或不支持安全处置的平台全部保留并记录诊断。
    """
    ok = True
    for entry in entries:
        name = entry["staged_name"]
        path = os.path.join(dir_path, name)
        if not os.path.lexists(path):
            continue
        if not _xfer_bound_delete_file(
                path, _xfer_manifest_entry_identity(entry),
                diagnostics=diagnostics, label="暂存文件 %s" % name):
            ok = False
    return ok


def _xfer_cleanup_manifest_dir_guarded(guard: _XferDirGuard, marker, *,
                                       allowed_controls=(_TRANSFER_MARKER,),
                                       clean_entries: bool = True,
                                       diagnostics=None,
                                       control_identities=None) -> bool:
    """在已锁定的目录句柄上按 marker 清单清理；只有确认项清完且目录为空才按句柄移除。"""
    diags = diagnostics
    entries = _xfer_manifest_files(marker)
    if entries is None:
        _xfer_note(diags, "invalid_marker", "清单不合法，已保留目录：%s" % guard.path)
        return False
    if clean_entries:
        if not _xfer_clean_manifest_entries(guard.path, entries, diagnostics=diags):
            return False                              # 变更 / 未知 / 不能安全处置 → 保留控制文件
    names = guard.names()
    if names is None:
        _xfer_note(diags, "directory_list_failed", "无法列出目录，已保留：%s" % guard.path)
        return False
    controls = set(allowed_controls)
    unexpected = [name for name in names if name not in controls]
    if unexpected:
        _xfer_note(
            diags, "unexpected_entries",
            "目录里有未知 / 变更项（%s），已保留控制文件与目录：%s"
            % (", ".join(sorted(unexpected)), guard.path))
        return False
    identities = control_identities if isinstance(control_identities, dict) else {}
    for ctrl in sorted(controls):
        if ctrl not in names:
            continue
        ctrl_path = os.path.join(guard.path, ctrl)
        expected = identities.get(ctrl)
        if expected is None:
            raw, expected = _xfer_read_regular_bytes(
                ctrl_path, diagnostics=diags, label="控制文件 %s" % ctrl)
            if raw is None or expected is None:
                return False
        if not _xfer_bound_delete_file(
                ctrl_path, expected, diagnostics=diags,
                label="控制文件 %s" % ctrl):
            return False
    remaining = guard.names()
    if remaining is None or remaining:
        _xfer_note(
            diags, "directory_not_empty",
            "控制文件处置后目录仍不为空（%s），已保留：%s"
            % (", ".join(sorted(remaining or [])), guard.path))
        return False
    return guard.remove_empty(diagnostics=diags)


def _xfer_cleanup_manifest_dir(dir_path: str, marker, *,
                               allowed_controls=(_TRANSFER_MARKER,),
                               clean_entries: bool = True, diagnostics=None,
                               control_identities=None) -> bool:
    """按 marker 清单清理一个目录；只有确认文件 / 已知控制文件清完且句柄确认空目录才移除。

 返回 True 表示该目录已被彻底清理并移除；False 表示仍有未知、变更或清理失败的文件 /
 子目录被保留（控制文件也保留以便后续识别），或平台 / 目录 / 对象无法保证安全处置。
    """
    if not dir_path or not os.path.lexists(dir_path):
        _xfer_note(diagnostics, "directory_missing", "目录不存在：%s" % (dir_path or ""))
        return False
    guard = _xfer_open_dir_guard(dir_path, diagnostics=diagnostics)
    if guard is None:
        return False
    try:
        return _xfer_cleanup_manifest_dir_guarded(
            guard, marker, allowed_controls=allowed_controls,
            clean_entries=clean_entries, diagnostics=diagnostics,
            control_identities=control_identities)
    finally:
        guard.close()


def _xfer_cleanup_stage_files_locked(stage_dir: str, marker, *,
                                     marker_identity=None,
                                     diagnostics=None) -> bool:
    """清理暂存目录下的 files/（按根清单确认身份）；只有清空且无未知项才按句柄移除它。"""
    files_dir = os.path.join(stage_dir, "files")
    if not os.path.lexists(files_dir):
        return True
    guard = _xfer_open_dir_guard(files_dir, diagnostics=diagnostics)
    if guard is None:
        return False
    try:
        names = guard.names()
        if names is None:
            _xfer_note(
                diagnostics, "directory_list_failed",
                "无法列出暂存 files 目录，已保留：%s" % files_dir)
            return False
        controls = {}
        if _TRANSFER_MARKER in names:
            if marker_identity is not None:
                # 用根 marker 的已验证内容摘要约束 files/ 里的同名副本：内容被改则保留。
                controls[_TRANSFER_MARKER] = {
                    "size": int(marker_identity["size"]),
                    "sha256": str(marker_identity["sha256"]).lower(),
                }
            else:
                raw, ident = _xfer_read_regular_bytes(
                    os.path.join(files_dir, _TRANSFER_MARKER),
                    diagnostics=diagnostics, label="files 目录清单")
                if raw is None or ident is None:
                    return False
                try:
                    disk = json.loads(raw.decode("utf-8"))
                except Exception:                 # noqa: BLE001
                    _xfer_note(
                        diagnostics, "invalid_marker",
                        "files 目录清单不是合法 JSON：%s" % files_dir)
                    return False
                if _xfer_json(disk) != _xfer_json(marker):
                    _xfer_note(
                        diagnostics, "ownership_mismatch",
                        "files 目录清单与暂存根清单不一致，已保留：%s" % files_dir)
                    return False
                controls[_TRANSFER_MARKER] = ident
        return _xfer_cleanup_manifest_dir_guarded(
            guard, marker, allowed_controls=(_TRANSFER_MARKER,),
            clean_entries=True, diagnostics=diagnostics,
            control_identities=controls)
    finally:
        guard.close()


def _xfer_cleanup_stage_files(stage_dir: str, marker, diagnostics=None) -> bool:
    """兼容入口：清理 files/；调用方应已持有暂存锁与目录保证。"""
    return _xfer_cleanup_stage_files_locked(
        stage_dir, marker, marker_identity=None, diagnostics=diagnostics)


def _xfer_cleanup_stage_guarded(guard: _XferDirGuard, stage_dir: str, token: str,
                                lock_fd, *, expected_marker=None,
                                require_root_marker: bool = True,
                                marker_validator=None, diagnostics=None) -> bool:
    """在共享暂存锁与目录句柄保护下清理暂存目录；锁覆盖从归属校验到最终处置。

 调用方把 lock_fd 的所有权交给本函数：无论成功失败都会在 finally 释放（只在删除锁文件
 的瞬间才解锁，删除锁文件仍用同一句柄绑定身份）。返回 True 表示暂存目录已清空并按
 句柄移除；False 表示有无法确认 / 不能安全处置的内容被保留（诊断已写入）。
    """
    diags = diagnostics
    lock_released = False
    try:
        # 1) 先在锁仍持有时记录锁文件身份，后续删锁文件时同一句柄重新核验。
        lock_ident = _xfer_fd_identity(lock_fd, diagnostics=diags) if lock_fd is not None else None
        if lock_ident is None:
            _xfer_note(diags, "lock_unavailable", "未持有有效暂存锁，已保留：%s" % stage_dir)
            return False
        marker_path = os.path.join(stage_dir, _TRANSFER_MARKER)
        root_names = guard.names()
        if root_names is None:
            _xfer_note(
                diags, "directory_list_failed",
                "无法列出暂存目录，已保留：%s" % stage_dir)
            return False
        root_marker_exists = _TRANSFER_MARKER in root_names
        root_ident = None
        if root_marker_exists:
            raw, root_ident = _xfer_read_regular_bytes(
                marker_path, diagnostics=diags, label="暂存根清单")
            if raw is None or root_ident is None:
                return False
            try:
                disk_marker = json.loads(raw.decode("utf-8"))
            except Exception:                     # noqa: BLE001
                _xfer_note(
                    diags, "invalid_marker",
                    "暂存根清单不是合法 JSON，已保留：%s" % stage_dir)
                return False
            if not isinstance(disk_marker, dict):
                _xfer_note(
                    diags, "invalid_marker",
                    "暂存根清单结构不合法，已保留：%s" % stage_dir)
                return False
            if expected_marker is not None and _xfer_json(disk_marker) != _xfer_json(expected_marker):
                _xfer_note(
                    diags, "ownership_mismatch",
                    "磁盘暂存清单与本次内存清单不一致，已保留：%s" % stage_dir)
                return False
            effective_marker = disk_marker
        else:
            if require_root_marker or not isinstance(expected_marker, dict):
                _xfer_note(
                    diags, "marker_missing",
                    "暂存根清单不存在，已保留：%s" % stage_dir)
                return False
            effective_marker = expected_marker
        header = expected_marker if isinstance(expected_marker, dict) else effective_marker
        if not _xfer_valid_marker(
                effective_marker, token=token,
                source_code=str(header.get("source_project") or ""),
                source_item_id=str(header.get("source_item") or ""),
                target_code=str(header.get("target_project") or "")):
            _xfer_note(
                diags, "invalid_marker",
                "暂存清单归属 / 内容校验失败，已保留：%s" % stage_dir)
            return False
        if marker_validator is not None and not marker_validator(effective_marker):
            _xfer_note(
                diags, "ownership_mismatch",
                "暂存清单不属于本次要回收的转移，已保留：%s" % stage_dir)
            return False

        # 2) 清 files/（嵌套目录句柄 + 根 marker 身份约束其 marker 副本）。
        if not _xfer_cleanup_stage_files_locked(
                stage_dir, effective_marker,
                marker_identity=root_ident, diagnostics=diags):
            return False

        # 3) 根目录只允许 marker 与锁文件；有未知项就整目录保留（含控制文件）。
        names = guard.names()
        if names is None:
            _xfer_note(
                diags, "directory_list_failed",
                "无法列出暂存目录，已保留：%s" % stage_dir)
            return False
        allowed = {_TRANSFER_MARKER, _TRANSFER_LOCK}
        leftovers = [name for name in names if name not in allowed]
        if leftovers:
            _xfer_note(
                diags, "unexpected_entries",
                "暂存目录有未知 / 变更项（%s），已保留：%s"
                % (", ".join(sorted(leftovers)), stage_dir))
            return False
        if _TRANSFER_LOCK not in names:
            _xfer_note(
                diags, "lock_missing",
                "暂存锁文件不在目录中，已保留：%s" % stage_dir)
            return False

        # 4) 按已验证身份处置根 marker。
        if root_marker_exists:
            if not _xfer_bound_delete_file(
                    marker_path, root_ident, diagnostics=diags,
                    label="暂存根清单"):
                return False

        # 5) 确认只剩锁文件，然后在同一句柄上标记删除、解锁关闭（不再按路径删）。
        names = guard.names()
        if names is None or any(name != _TRANSFER_LOCK for name in names):
            _xfer_note(
                diags, "unexpected_entries",
                "暂存根清单处置后出现未知项，已保留：%s" % stage_dir)
            return False
        lock_owned = lock_fd
        lock_fd = None
        lock_released = True
        if not _xfer_dispose_lock_fd(lock_owned, lock_ident, diagnostics=diags):
            return False

        # 6) 只通过目录句柄移除空目录。
        remaining = guard.names()
        if remaining is None or remaining:
            _xfer_note(
                diags, "directory_not_empty",
                "暂存目录仍不为空（%s），已保留：%s"
                % (", ".join(sorted(remaining or [])), stage_dir))
            return False
        return guard.remove_empty(diagnostics=diags)
    except Exception as exc:                      # noqa: BLE001
        _xfer_note(
            diags, "staging_cleanup_failed",
            "暂存清理异常（%s），已保留：%s" % (exc, stage_dir))
        return False
    finally:
        if lock_fd is not None and not lock_released:
            _xfer_unlock_file(lock_fd)


def _xfer_cleanup_stage_locked(stage_dir: str, token: str, lock_fd, *,
                               expected_marker=None, require_root_marker: bool = True,
                               marker_validator=None, diagnostics=None) -> bool:
    """打开暂存目录句柄并在共享锁下清理暂存目录（lock_fd 始终由本函数释放）。"""
    guard = _xfer_open_dir_guard(stage_dir, diagnostics=diagnostics)
    if guard is None:
        if lock_fd is not None:
            _xfer_unlock_file(lock_fd)
        return False
    try:
        return _xfer_cleanup_stage_guarded(
            guard, stage_dir, token, lock_fd,
            expected_marker=expected_marker,
            require_root_marker=require_root_marker,
            marker_validator=marker_validator, diagnostics=diagnostics)
    finally:
        guard.close()


def _xfer_cleanup_stage_tree(stage_dir: str, marker, *,
                             root_controls=(_TRANSFER_MARKER, _TRANSFER_LOCK),
                             diagnostics=None) -> bool:
    """不持锁的兼容入口：只清理能按目录句柄与清单确认的 files/ 与根 marker。

 锁文件属于必须持锁才可处置的控制文件，这里不能保证时保留。
    """
    if root_controls != (_TRANSFER_MARKER, _TRANSFER_LOCK):
        _xfer_note(diagnostics, "unsupported_control_set", "不支持的暂存控制文件集合")
        return False
    guard = _xfer_open_dir_guard(stage_dir, diagnostics=diagnostics)
    if guard is None:
        return False
    try:
        if not _xfer_cleanup_stage_files_locked(
                stage_dir, marker, marker_identity=None, diagnostics=diagnostics):
            return False
        names = guard.names()
        if names is None:
            _xfer_note(diagnostics, "directory_list_failed", "无法列出暂存目录，已保留")
            return False
        if any(name != _TRANSFER_MARKER for name in names):
            return False
        if _TRANSFER_MARKER in names:
            path = os.path.join(stage_dir, _TRANSFER_MARKER)
            raw, ident = _xfer_read_regular_bytes(
                path, diagnostics=diagnostics, label="暂存根清单")
            if raw is None or ident is None:
                return False
            try:
                disk = json.loads(raw.decode("utf-8"))
            except Exception:                     # noqa: BLE001
                return False
            if _xfer_json(disk) != _xfer_json(marker):
                return False
            if not _xfer_bound_delete_file(
                    path, ident, diagnostics=diagnostics, label="暂存根清单"):
                return False
        remaining = guard.names()
        if remaining is None or remaining:
            return False
        return guard.remove_empty(diagnostics=diagnostics)
    finally:
        guard.close()


def _xfer_reclaim_stale_staging(staging_root: str, *, source_code: str,
                                source_item_id: str, target_code: str,
                                diagnostics=None) -> list[str]:
    """只回收能证明属于同一笔中断转移、且当前非活跃的暂存目录。

 判据：① 目录名 = token，根 marker 的 token / 源项目 / 源卡 / 目标项目完全匹配；
 ② 存在锁文件且能立刻拿到独占锁（说明没有活进程持有它）；③ 本进程活跃集合里没有它。
 整个「读取 / 校验 marker → 清理文件与控制文件」都在共享锁覆盖下进行；只有句柄绑定
 已验证身份的项才删除，未知 / 变更 / 平台或目录无法保证的项全部保留并记录诊断。
    """
    diags = diagnostics
    removed: list[str] = []
    if not staging_root or not os.path.isdir(staging_root):
        return removed
    try:
        names = os.listdir(staging_root)
    except OSError as exc:
        _xfer_note(
            diags, "directory_list_failed",
            "无法列出暂存根目录（%s），已保留：%s" % (exc, staging_root))
        return removed
    for token in names:
        stage_dir = os.path.join(staging_root, token)
        if not token or token in (".", ".."):
            continue
        if not os.path.isdir(stage_dir) or os.path.islink(stage_dir):
            _xfer_note(
                diags, "unsafe_directory",
                "暂存项不是可确认的普通目录，已保留：%s" % stage_dir)
            continue
        with _ACTIVE_STAGING_GUARD:
            if token in _ACTIVE_STAGING_TOKENS:
                continue
        guard = _xfer_open_dir_guard(stage_dir, diagnostics=diags)
        if guard is None:
            continue
        lock_path = os.path.join(stage_dir, _TRANSFER_LOCK)
        guard_names = guard.names()
        if guard_names is None:
            _xfer_note(
                diags, "directory_list_failed",
                "无法列出暂存目录，已保留：%s" % stage_dir)
            guard.close()
            continue
        if _TRANSFER_LOCK not in guard_names:
            _xfer_note(
                diags, "lock_missing",
                "暂存目录缺少锁文件，无法证明非活跃，已保留：%s" % stage_dir)
            guard.close()
            continue                              # 不能证明非活跃 → 保全
        fd = _xfer_try_lock(lock_path, create=False, diagnostics=diags)
        if fd is None:
            guard.close()
            continue                              # 正被别的转移进程占用 → 保全
        try:
            # 关键：marker 的读取与归属校验发生在拿到共享锁之后。
            def _validate(marker):
                return _xfer_valid_marker(
                    marker, token=token, source_code=source_code,
                    source_item_id=source_item_id, target_code=target_code)
            if _xfer_cleanup_stage_guarded(
                    guard, stage_dir, token, fd,
                    expected_marker=None, require_root_marker=True,
                    marker_validator=_validate, diagnostics=diags):
                removed.append(token)
        finally:
            guard.close()
    if removed:
        _xfer_remove_empty_dir(staging_root, diagnostics=diags)
    return removed


def _xfer_fingerprint(item_row, event_rows, att_rows) -> str:
    """源卡内容指纹：条目字段 + 事件 + 附件元数据；staging 期间源卡变了就放弃重来。"""
    if item_row is None:
        return ""
    item_d = {k: item_row[k] for k in item_row.keys()
              if k not in ("moved_to_project", "moved_to_id", "moved_at", "moved_by")}
    ev = [(r["at"], r["kind"], r["actor"], r["payload"],
           r["origin_project"] or "", r["origin_item_id"] or "") for r in event_rows]
    at = [(r["id"], r["item_id"], r["name"], r["rel_path"], r["mime"], r["size"],
           r["is_image"], r["added_at"], r["added_by"]) for r in att_rows]
    return hashlib.sha256(_xfer_json([item_d, ev, at]).encode("utf-8")).hexdigest()


def _xfer_source_state(db: str, item_id: str) -> dict | None:
    """只读源库，取条目 / 事件 / 附件行（row dict）；库或条目不存在返回 None。"""
    con = sqlite3.connect(db, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        item = con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        if item is None:
            return None
        events = con.execute(
            "SELECT rowid_ AS rid, * FROM events WHERE item_id=? ORDER BY rowid_",
            (item_id,)).fetchall()
        atts = con.execute(
            "SELECT * FROM attachments WHERE item_id=? ORDER BY id", (item_id,)).fetchall()
        return {
            "item_row": {k: item[k] for k in item.keys()},
            "item": SqliteStore._item(item),
            "event_rows": [{k: r[k] for k in r.keys()} for r in events],
            "att_rows": [{k: r[k] for k in r.keys()} for r in atts],
            "fingerprint": _xfer_fingerprint(item, events, atts),
        }
    finally:
        con.close()


def _xfer_con_source_state(con, prefix: str, item_id: str) -> dict | None:
    """事务连接里读源库状态。"""
    item = con.execute("SELECT * FROM %s.items WHERE id=?" % prefix, (item_id,)).fetchone()
    if item is None:
        return None
    events = con.execute(
        "SELECT rowid_ AS rid, * FROM %s.events WHERE item_id=? ORDER BY rowid_" % prefix,
        (item_id,)).fetchall()
    atts = con.execute(
        "SELECT * FROM %s.attachments WHERE item_id=? ORDER BY id" % prefix,
        (item_id,)).fetchall()
    return {
        "item_row": {k: item[k] for k in item.keys()},
        "item": SqliteStore._item(item),
        "event_rows": [{k: r[k] for k in r.keys()} for r in events],
        "att_rows": [{k: r[k] for k in r.keys()} for r in atts],
        "fingerprint": _xfer_fingerprint(item, events, atts),
    }


def _xfer_stage_attachments(source_db: str, source_item_id: str, target_db: str,
                            source_code: str, target_code: str, att_rows, token: str):
    """把源附件字节复制到目标仓库的临时暂存目录并校验；返回 staging 描述或 None。"""
    if not att_rows:
        return None
    src_base = os.path.dirname(os.path.abspath(source_db))
    dst_base = os.path.dirname(os.path.abspath(target_db))
    staging_root = os.path.join(dst_base, _TRANSFER_STAGING)
    stage_dir = os.path.join(staging_root, token)
    files_dir = os.path.join(stage_dir, "files")
    os.makedirs(stage_dir, exist_ok=False)
    lock_path = os.path.join(stage_dir, _TRANSFER_LOCK)
    lock_fd = _xfer_try_lock(lock_path)
    if lock_fd is None:
        diags = []
        _xfer_note(
            diags, "lock_unavailable",
            "无法取得新暂存目录的独占锁，已保留目录：%s" % stage_dir)
        raise RuntimeError(
            "附件暂存目录正被另一笔转移占用，请稍后重试（%s）" % "；".join(diags))
    with _ACTIVE_STAGING_GUARD:
        _ACTIVE_STAGING_TOKENS.add(token)
    entries: list[dict] = []
    try:
        os.makedirs(files_dir, exist_ok=False)
        for idx, a in enumerate(sorted(att_rows, key=lambda r: int(r["id"])), 1):
            rel = str(a.get("rel_path") or "")
            src_path = os.path.abspath(os.path.join(src_base, rel))
            if (not rel or not src_path.startswith(src_base + os.sep)
                    or not os.path.isfile(src_path)):
                raise ValueError("源附件文件不见了：%s（附件 #%s）" % (rel or "（空）", a["id"]))
            with open(src_path, "rb") as f:
                data = f.read()
            staged_name = "%02d_%s" % (idx, _safe_filename(a.get("name") or "file"))
            with open(os.path.join(files_dir, staged_name), "wb") as f:
                f.write(data)
            entries.append({
                "old_id": int(a["id"]), "name": str(a.get("name") or "file"),
                "staged_name": staged_name, "mime": str(a.get("mime") or ""),
                "size": len(data), "is_image": bool(a.get("is_image")),
                "added_at": str(a.get("added_at") or ""),
                "added_by": str(a.get("added_by") or ""),
                "sha256": hashlib.sha256(data).hexdigest(),
            })
        marker = {
            "transfer_token": token, "source_project": source_code,
            "source_item": source_item_id, "target_project": target_code,
            "files": [{"old_id": e["old_id"], "staged_name": e["staged_name"],
                       "sha256": e["sha256"], "size": e["size"]} for e in entries],
        }
        # marker 同时写根目录和 files/：files/ 随后会 rename 成目标附件目录（用于孤儿恢复），
        # 根目录 marker 留在暂存目录里（用于证明中断暂存归属，供重试时安全回收）。
        for mp in (os.path.join(files_dir, _TRANSFER_MARKER),
                   os.path.join(stage_dir, _TRANSFER_MARKER)):
            with open(mp, "w", encoding="utf-8") as f:
                json.dump(marker, f, ensure_ascii=False)
        return {"stage_dir": stage_dir, "files_dir": files_dir, "entries": entries,
                "token": token, "marker": marker, "lock_fd": lock_fd}
    except Exception as exc:
        lock_to_release = lock_fd
        lock_fd = None
        diags: list[str] = []
        partial_marker = {
            "transfer_token": token, "source_project": source_code,
            "source_item": source_item_id, "target_project": target_code,
            "files": [{"old_id": e["old_id"], "staged_name": e["staged_name"],
                       "sha256": e["sha256"], "size": e["size"]} for e in entries],
        }
        # 共享暂存锁一直覆盖到部分暂存的归属校验与处置结束；只清理身份可确认的副本。
        try:
            _xfer_cleanup_stage_locked(
                stage_dir, token, lock_to_release,
                expected_marker=partial_marker, require_root_marker=False,
                diagnostics=diags)
        finally:
            with _ACTIVE_STAGING_GUARD:
                _ACTIVE_STAGING_TOKENS.discard(token)
        if diags:
            _xfer_attach_note(exc, diags)
        _xfer_remove_empty_dir(staging_root, diagnostics=diags)
        raise


def _xfer_cleanup_staging(staging, diagnostics=None) -> bool:
    """在共享暂存锁保护下清理本次暂存；返回是否已完整清理并移走目录。"""
    diags: list[str] = diagnostics if isinstance(diagnostics, list) else []
    if not staging:
        return True
    lock_fd = staging.get("lock_fd")
    staging["lock_fd"] = None
    token = str(staging.get("token") or "")
    stage_dir = str(staging.get("stage_dir") or "")
    ok = False
    try:
        if not stage_dir:
            _xfer_note(diags, "unsafe_directory", "暂存目录路径为空，已保留")
            return False
        if lock_fd is None:
            if not _xfer_bound_delete_supported():
                _xfer_note(
                    diags, "unsupported_platform",
                    "当前平台无法保证将已验证目录 / 文件身份绑定到句柄处置，已保留：%s"
                    % stage_dir)
                return False
            lock_path = os.path.join(stage_dir, _TRANSFER_LOCK)
            lock_fd = _xfer_try_lock(lock_path, create=False, diagnostics=diags)
            if lock_fd is None:
                _xfer_note(
                    diags, "lock_unavailable",
                    "未持有暂存锁且无法取得独占锁，已保留：%s" % stage_dir)
                return False
        expected = staging.get("marker")
        if not isinstance(expected, dict):
            _xfer_note(
                diags, "marker_missing",
                "缺少内存暂存清单，已保留：%s" % stage_dir)
            return False
        ok = _xfer_cleanup_stage_locked(
            stage_dir, token, lock_fd,
            expected_marker=expected, require_root_marker=True,
            diagnostics=diags)
        lock_fd = None                            # _xfer_cleanup_stage_locked 已释放
        if ok:
            parent = os.path.dirname(stage_dir)
            if parent:
                _xfer_remove_empty_dir(parent, diagnostics=diags)
    finally:
        if lock_fd is not None:
            _xfer_unlock_file(lock_fd)
        if token:
            with _ACTIVE_STAGING_GUARD:
                _ACTIVE_STAGING_TOKENS.discard(token)
        if diags:
            staging["cleanup_diagnostics"] = list(diags)
    return ok


def _xfer_cleanup_final_dir(final_dir: str, token: str, diagnostics=None) -> bool:
    """只清理本次转移自己落位、带本次 token marker 的目标附件目录里的可确认文件。"""
    diags = diagnostics
    if not final_dir:
        _xfer_note(diags, "unsafe_directory", "目标附件目录为空，未清理")
        return False
    if not os.path.lexists(final_dir):
        return True
    guard = _xfer_open_dir_guard(final_dir, diagnostics=diags)
    if guard is None:
        return False
    try:
        marker, marker_ident = _xfer_read_marker_verified(
            os.path.join(final_dir, _TRANSFER_MARKER), diagnostics=diags)
        if not isinstance(marker, dict):
            return False
        if str(marker.get("transfer_token") or "") != str(token or ""):
            _xfer_note(
                diags, "ownership_mismatch",
                "目标附件目录 marker token 不符，已保留：%s" % final_dir)
            return False
        if _xfer_manifest_files(marker) is None:
            _xfer_note(
                diags, "invalid_marker",
                "目标附件目录 marker 清单不合法，已保留：%s" % final_dir)
            return False
        return _xfer_cleanup_manifest_dir_guarded(
            guard, marker, allowed_controls=(_TRANSFER_MARKER,),
            clean_entries=True, diagnostics=diags,
            control_identities={_TRANSFER_MARKER: marker_ident})
    finally:
        guard.close()


def _xfer_recover_orphan_dir(final_dir: str, source_code: str, source_item_id: str,
                             target_code: str, diagnostics=None) -> bool:
    """上一次中断留下的目标附件目录：只清清单确认文件；有未知 / 变更文件则返回 False。"""
    diags = diagnostics
    if not os.path.lexists(final_dir):
        return True
    guard = _xfer_open_dir_guard(final_dir, diagnostics=diags)
    if guard is None:
        return False
    try:
        marker, marker_ident = _xfer_read_marker_verified(
            os.path.join(final_dir, _TRANSFER_MARKER), diagnostics=diags)
        if not isinstance(marker, dict):
            return False
        token = str(marker.get("transfer_token") or "")
        if not token or not _xfer_valid_marker(
                marker, token=token, source_code=source_code,
                source_item_id=source_item_id, target_code=target_code):
            _xfer_note(
                diags, "ownership_mismatch",
                "孤儿附件目录归属校验失败，已保留：%s" % final_dir)
            return False
        return _xfer_cleanup_manifest_dir_guarded(
            guard, marker, allowed_controls=(_TRANSFER_MARKER,),
            clean_entries=True, diagnostics=diags,
            control_identities={_TRANSFER_MARKER: marker_ident})
    finally:
        guard.close()


def _xfer_inspect_orphan_dir(final_dir: str, source_code: str, source_item_id: str,
                             target_code: str, diagnostics=None) -> bool:
    """只读核验目标附件目录是普通目录且 marker 归属同一笔转移。

 不写入、不删除、不要求句柄处置能力；供无句柄绑定能力的平台在保留旧目录后，
 重试选位时确认这是未提交转移留下的自有附件目录（而不是任意用户目录）。
    """
    diags = diagnostics
    if not final_dir:
        _xfer_note(diags, "unsafe_directory", "目标附件目录路径为空，已保留")
        return False
    path = os.path.abspath(final_dir)
    fd = None
    handle = None
    try:
        if os.name == "nt":
            k32 = _xfer_win32()
            handle = k32.CreateFileW(
                path,
                0x1 | 0x80,                           # LIST | READ_ATTRIBUTES（只读）
                _XFER_FILE_SHARE_READ | _XFER_FILE_SHARE_WRITE,  # 不共享删除 / 改名
                None, _XFER_OPEN_EXISTING,
                _XFER_FILE_FLAG_BACKUP_SEMANTICS | _XFER_FILE_FLAG_OPEN_REPARSE_POINT,
                None,
            )
            if _xfer_handle_invalid(handle):
                _xfer_note(
                    diags, "directory_guard_failed",
                    "无法只读打开目标附件目录（WinError %s），已保留：%s"
                    % (ctypes.get_last_error(), path))
                return False
            try:
                import msvcrt
                fd = msvcrt.open_osfhandle(
                    handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
                handle = None
            except OSError as exc:
                _xfer_note(
                    diags, "directory_guard_failed",
                    "无法只读接管目标附件目录句柄（%s），已保留：%s" % (exc, path))
                return False
        else:
            fd = os.open(
                path,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0))
        try:
            st = os.fstat(fd)
            attrs = int(getattr(st, "st_file_attributes", 0))
            if (not stat.S_ISDIR(st.st_mode)
                    or (os.name == "nt" and (attrs & _XFER_FILE_ATTRIBUTE_REPARSE_POINT))):
                _xfer_note(
                    diags, "unsafe_directory",
                    "目标附件目录不是可确认的普通目录，已保留：%s" % path)
                return False
            marker, _ident = _xfer_read_marker_verified(
                os.path.join(path, _TRANSFER_MARKER), diagnostics=diags)
            if not isinstance(marker, dict):
                return False
            token = str(marker.get("transfer_token") or "")
            if not token or not _xfer_valid_marker(
                    marker, token=token, source_code=source_code,
                    source_item_id=source_item_id, target_code=target_code):
                _xfer_note(
                    diags, "ownership_mismatch",
                    "目标附件目录 marker 归属校验失败，已保留：%s" % path)
                return False
            return True
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                fd = None
    except OSError as exc:
        _xfer_note(
            diags, "directory_guard_failed",
            "无法只读检查目标附件目录（%s），已保留：%s" % (exc, path))
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if handle is not None:
            _xfer_close_win_handle(handle)


def _xfer_remove_final_marker(final_dir: str, token: str, *,
                              expected_marker=None, diagnostics=None) -> bool:
    """成功落位后只按句柄绑定身份移除目标附件目录里的 marker，不动附件。"""
    diags = diagnostics
    if not final_dir or not os.path.lexists(final_dir):
        return False
    guard = _xfer_open_dir_guard(final_dir, diagnostics=diags)
    if guard is None:
        return False
    try:
        marker_path = os.path.join(final_dir, _TRANSFER_MARKER)
        marker, marker_ident = _xfer_read_marker_verified(marker_path, diagnostics=diags)
        if not isinstance(marker, dict):
            return False
        if str(marker.get("transfer_token") or "") != str(token or ""):
            _xfer_note(
                diags, "ownership_mismatch",
                "目标附件目录 marker token 不符，已保留：%s" % marker_path)
            return False
        if _xfer_manifest_files(marker) is None:
            _xfer_note(
                diags, "invalid_marker",
                "目标附件目录 marker 清单不合法，已保留：%s" % marker_path)
            return False
        if expected_marker is not None and _xfer_json(marker) != _xfer_json(expected_marker):
            _xfer_note(
                diags, "ownership_mismatch",
                "目标附件目录 marker 与本次暂存清单不一致，已保留：%s" % marker_path)
            return False
        return _xfer_bound_delete_file(
            marker_path, marker_ident, diagnostics=diags,
            label="目标附件目录 marker")
    finally:
        guard.close()


@contextlib.contextmanager
def _xfer_dual_txn(source_db: str, target_db: str, timeout: float = 10):
    """源、目标双库同一 SQLite 事务：按规范化路径顺序加锁，避免交叉转移死锁。

 SQLite 默认 rollback journal 下，ATTACH 的多库事务是原子的（提交失败会回滚双方）。
    """
    a = os.path.abspath(source_db)
    b = os.path.abspath(target_db)
    if os.path.normcase(a) == os.path.normcase(b):
        raise ValueError("源仓库和目标仓库指向同一个库文件")
    main_is_src = os.path.normcase(a) < os.path.normcase(b)
    main_path, aux_path = (a, b) if main_is_src else (b, a)
    con = sqlite3.connect(main_path, timeout=timeout, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA busy_timeout = %d" % int(timeout * 1000))
        con.execute("ATTACH DATABASE ? AS aux", (aux_path,))
        con.execute("BEGIN IMMEDIATE")
        src_prefix = "main" if main_is_src else "aux"
        dst_prefix = "aux" if main_is_src else "main"
        try:
            yield con, src_prefix, dst_prefix
            con.execute("COMMIT")
        except BaseException:
            try:
                con.execute("ROLLBACK")
            except Exception:                     # noqa: BLE001
                pass
            raise
    finally:
        try:
            con.close()
        except Exception:                         # noqa: BLE001
            pass


# 管理员操作日志里绝不能出现密码 / 哈希 / 盐 / 令牌 / 会话秘密
_SENSITIVE_LOG_KEY = re.compile(
    r"(pass(word)?|pwd|hash|salt|secret|token|session|cookie|scrypt|credential|auth)", re.I)


def _safe_log_value(val, depth: int = 0):
    if depth > 4:
        return "…"
    if val is None or isinstance(val, (bool, int, float)):
        return val
    if isinstance(val, str):
        return val if len(val) <= 300 else val[:297] + "…"
    if isinstance(val, (list, tuple, set)):
        return [_safe_log_value(x, depth + 1) for x in list(val)[:100]]
    if isinstance(val, dict):
        out = {}
        for k, v in val.items():
            if _SENSITIVE_LOG_KEY.search(str(k)):
                continue
            out[str(k)] = _safe_log_value(v, depth + 1)
        return out
    return _safe_log_value(str(val), depth + 1)


def _safe_log_changes(changes) -> dict:
    if not isinstance(changes, dict):
        return {}
    out = {}
    for k, v in changes.items():
        if _SENSITIVE_LOG_KEY.search(str(k)):
            continue
        out[str(k)] = _safe_log_value(v)
    return out


def _publish_new_file(tmp_path: str, dst_path: str) -> bool:
    """把写好的临时库原子发布到目标路径；目标已存在返回 False，绝不覆盖（并发安全）。

 Windows `os.rename` 目标已存在会抛 FileExistsError；POSIX 用 `os.link`（原子失败若已存在）。
    """
    try:
        if os.name == "nt":
            os.rename(tmp_path, dst_path)
        else:
            os.link(tmp_path, dst_path)
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return True
    except FileExistsError:
        return False
    except OSError:
        return False


_TARGET_SIDECARS = ("", "-wal", "-shm", "-journal")


def _existing_target_path(db: str) -> str:
    """目标库本身或任一预存侧车（WAL / SHM / journal）存在 → 返回该路径（视为目标被占用）。"""
    for suffix in _TARGET_SIDECARS:
        p = db + suffix
        if os.path.exists(p):
            return p
    return ""


def _file_fingerprint(path: str) -> dict:
    """本次写入文件的身份 + 内容指纹（dev/ino/size/sha256），供回滚确认“还是同一份文件”。"""
    st = os.stat(path)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return {"dev": int(getattr(st, "st_dev", 0)), "ino": int(getattr(st, "st_ino", 0)),
            "size": int(st.st_size), "sha256": h.hexdigest()}


def _remove_exact_quiet(path: str | None) -> None:
    """只删这一个精确路径（仅用于本次生成的唯一临时文件）；不按前缀清侧车，绝不碰目标库。"""
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _remove_owned_file(path: str, expected: dict) -> bool:
    """只删除能安全确认仍是本次写入、未被替换或改写的文件；无法确认时保留并返回 False。

在同一个打开句柄上核对文件身份（dev/ino/size）+ 内容 SHA-256，再通过该句柄
 标记 delete-on-close（Windows，需带 DELETE 权限打开），避免“先检查路径再删除”的竞态；
 POSIX 没有等价的按句柄删除原语，按路径核对后再 remove 仍有 stat→remove 竞态，
 无法保证时一律保留文件并返回 False，交调用方清晰报告冲突。
    """
    if not path or not expected:
        return False
    fd = None
    handle = None
    k32 = None
    try:
        if os.name == "nt":
            import msvcrt
            k32 = ctypes.windll.kernel32
            k32.CreateFileW.argtypes = [
                ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
            k32.CreateFileW.restype = ctypes.c_void_p
            invalid = ctypes.c_void_p(-1).value
            h = k32.CreateFileW(
                os.path.abspath(path),
                0x80000000 | 0x00010000,        # GENERIC_READ | DELETE
                0x1 | 0x4,                       # FILE_SHARE_READ | DELETE（挡住新的写入者）
                None, 3, 0x80, None)             # OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL
            if not h or h == invalid:
                return False
            try:
                fd = msvcrt.open_osfhandle(h, os.O_RDONLY | getattr(os, "O_BINARY", 0))
            except OSError:
                k32.CloseHandle(ctypes.c_void_p(h))
                return False
            handle = h
        else:
            fd = os.open(path, os.O_RDONLY)
        st = os.fstat(fd)
        if (int(getattr(st, "st_dev", 0)), int(getattr(st, "st_ino", 0)),
                int(st.st_size)) != (int(expected.get("dev", 0)),
                                     int(expected.get("ino", 0)),
                                     int(expected.get("size", -1))):
            return False
        hsh = hashlib.sha256()
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            hsh.update(chunk)
        if hsh.hexdigest() != expected.get("sha256"):
            return False
        if os.name == "nt":
            class _FILE_DISPOSITION_INFO(ctypes.Structure):
                _fields_ = [("DeleteFile", ctypes.c_ubyte)]

            info = _FILE_DISPOSITION_INFO(1)
            k32.SetFileInformationByHandle.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
            k32.SetFileInformationByHandle.restype = ctypes.c_bool
            # 同一个句柄标记删除：关闭 fd（finally）时删除的就是已核对过的这份文件
            return bool(k32.SetFileInformationByHandle(
                ctypes.c_void_p(handle), 4, ctypes.byref(info), ctypes.sizeof(info)))
        # POSIX：无法在“确认仍是这份文件”的同一原子操作里删除；不能保证时保留文件，调用方报冲突
        return False
    except OSError:
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def _copy_legacy_project(src_conn, code: str, db: str):
    """把一个旧单库项目的条目 / 事件抄进新库并发布到 db；返回 (文件指纹, 冲突原因或空串)。

 · 目标库或任一预存侧车（WAL / SHM / journal）已存在 → 写入前拒绝，不打开 / 不改写目标与附件；
 · 先写同目录唯一临时库，再原子发布（并发时只有一个成功）；
 · 临时文件清理只按精确路径；发布冲突时只清本次临时库，源旧库与附件原样保留。
    """
    existing = _existing_target_path(db)
    if existing:
        reason = "target_exists" if os.path.normcase(existing) == os.path.normcase(db) \
            else "target_sidecar_exists"
        return None, reason
    tmp = None
    fp = None
    try:
        os.makedirs(os.path.dirname(os.path.abspath(db)), exist_ok=True)
        tmp = "%s.migrating-%d-%d.tmp" % (db, os.getpid(), time.time_ns())
        dst = SqliteStore(tmp)
        with dst._conn() as dst_c:
            for r in src_conn.execute("SELECT * FROM items WHERE project=?", (code,)):
                cols = ", ".join(r.keys())
                ph = ", ".join("?" * len(r.keys()))
                dst_c.execute("INSERT OR REPLACE INTO items (%s) VALUES (%s)"
                              % (cols, ph), tuple(r[k] for k in r.keys()))
            for t in ("events", "evidence"):
                try:
                    src_rows = src_conn.execute("SELECT * FROM %s" % t).fetchall()
                except sqlite3.Error:
                    continue
                ids = {r["id"] for r in dst_c.execute("SELECT id FROM items")}
                for r in src_rows:
                    if r["item_id"] not in ids:
                        continue
                    cols = ", ".join(k for k in r.keys() if k != "rowid_")
                    vals = tuple(r[k] for k in r.keys() if k != "rowid_")
                    ph = ", ".join("?" * len(vals))
                    dst_c.execute("INSERT INTO %s (%s) VALUES (%s)" % (t, cols, ph), vals)
            dst._migrate(dst_c)          # 拷贝进来的老行也走一遍合并 / area→tags
        fp = _file_fingerprint(tmp)
        if not _publish_new_file(tmp, db):
            _remove_owned_file(tmp, fp)
            reason = "publish_conflict" if _existing_target_path(db) else "publish_failed"
            return None, reason
        tmp = None
        return fp, ""
    except Exception:                            # noqa: BLE001
        _remove_exact_quiet(tmp)
        return None, "copy_failed"


class MultiStore:
    """Repository 协议的实现：内部持有 N 个 SqliteStore（一个项目一个库）。

 全局编号总账（index.db / ItemIndex）已摘除 —— 编号改成项目内递增后它只剩
 「删项目时清一行」的副作用，纯僵尸数据。数据库文件由用户自己决定是否删除。
    """

    def __init__(self, workspaces: Workspaces | None = None, settings=None):
        self.ws = workspaces or Workspaces()
        # system.db 跟 workspaces 在同一个数据目录（默认 %LOCALAPPDATA%\BugTavern\BugTavern_System）。
        # 不直接用 UserSettings 的全局缺省：测试里传的是临时目录的清单，设置也得落在那儿，
        # 不然启动时的用户池同步会去读写用户真实的 system.db。
        self.settings = settings or UserSettings(os.path.join(
            os.path.dirname(os.path.abspath(self.ws.path)), "settings.json"))
        # 默认构造（HTTP 后台 / CLI）跟当前生效数据目录绑定；显式传入路径的
        # 测试 / 工具 store 不参与 location 重定位判断。数据目录切走后旧 store 拒绝继续用旧路径。
        self.resolved_data_dir = workspaces is None and settings is None
        self._resolved_dir = (data_dir_mod.resolve_data_dir()
                              if self.resolved_data_dir else "")
        self._cache: dict[str, SqliteStore] = {}
        self._local = threading.local()          # 当前请求 / 命令的身份（线程隔离）
        self._synced_user = None
        self.migration_conflicts: list[dict] = []
        self.migrated = self._bootstrap_from_single_db()
        self.sync_user_pool()                  # 升级时把各仓库成员并进全局用户池
        self._ensure_system_admin()
        self.ensure_repo_admins()              # 存量库缺管理员时由本机用户接管
        self._synced_user = self._current_user_name()

    # ---------- 身份作用域（API / CLI 每个操作包一层；线程隔离）----------
    def ensure_current(self) -> None:
        """旧连接保护：resolved store 绑定后数据目录又被迁走，拒绝再去写旧路径。"""
        if not self.resolved_data_dir:
            return
        cur = data_dir_mod.resolve_data_dir()
        if os.path.normcase(cur) != os.path.normcase(self._resolved_dir):
            raise data_dir_mod.DataDirBusy(
                "系统数据目录已经切换到 %s，当前连接需重新打开或重试" % cur)

    @contextlib.contextmanager
    def actor_scope(self, actor):
        self.ensure_current()
        prev = getattr(self._local, "actor", None)
        self._local.actor = (str(actor or "").strip() or None)
        try:
            self._ensure_access_synced()
            yield
        finally:
            self._local.actor = prev

    def _scope_actor(self) -> str:
        return str(getattr(self._local, "actor", None) or "").strip()

    def set_actor(self, actor) -> None:
        """CLI 单线程进程用：把整个进程绑定到某个身份（相当于常驻 actor_scope）。"""
        self.ensure_current()
        self._local.actor = (str(actor or "").strip() or None)
        self._ensure_access_synced()

    def _current_user_name(self) -> str:
        try:
            return str(self.settings.user_name() or "").strip()
        except Exception:                       # noqa: BLE001
            return ""

    def _ensure_access_synced(self) -> None:
        """本机登录用户变了（e.g. 首次登录 / 测试里先建库后设用户名）→ 再跑一次幂等升级。"""
        me = self._current_user_name()
        if me == self._synced_user:
            return
        try:
            self.sync_user_pool()
            self._ensure_system_admin()
            self.ensure_repo_admins()
        except Exception:                       # noqa: BLE001
            pass
        self._synced_user = me

    def clear_cache(self) -> None:
        """切换 / 退出登录时清掉仓库连接缓存。"""
        self._cache.clear()

    def refresh(self) -> None:
        self._cache.clear()
        self._synced_user = None
        self._ensure_access_synced()

    # ---------- 一次性拆库（旧单库 → 每项目一个库）----------
    def _bootstrap_from_single_db(self) -> list[str]:
        """老版本所有项目挤在一个 bugtavern.db；清单还是空的就顺手拆开。

 可重复跑：只迁移清单里没有的项目，已有的不动。旧库原样留着当备份。
目标已存在未登记库时拒绝覆盖 / 不注册 / 不报成功；整个过程持跨进程锁，
 单个项目失败不阻断其它项目与下次重试。
        """
        old_db = os.path.join(os.path.dirname(os.path.abspath(self.ws.path)), "bugtavern.db")
        self.migration_conflicts = []
        if not os.path.exists(old_db):
            return []
        try:
            with data_dir_mod.hold_data_dirs(
                    [old_db + ".bootstrap"],
                    wait=max(2.0, data_dir_mod.operation_lock_wait())):
                return self._bootstrap_from_single_db_locked(old_db)
        except Exception:                        # noqa: BLE001 拆库失败不能挡住启动
            return []

    def _bootstrap_from_single_db_locked(self, old_db: str) -> list[str]:
        rows = self.ws.load()
        have = {r["code"].casefold() for r in rows}
        have |= self.ws.removed_codes()          # 用户移除过的项目别被旧单库再带回来
        moved: list[str] = []
        try:
            data_dir_mod.guard_open_credential(old_db)
            c = sqlite3.connect(old_db)
        except Exception:                        # noqa: BLE001
            return []
        try:
            c.row_factory = sqlite3.Row
            names = {}
            try:
                for r in c.execute("SELECT code, name FROM projects"):
                    names[str(r["code"])] = r["name"] or str(r["code"])
            except sqlite3.Error:
                pass
            try:
                for r in c.execute("SELECT DISTINCT project FROM items"):
                    names.setdefault(str(r["project"]), str(r["project"]))
            except sqlite3.Error:
                pass
            todo = {k: v for k, v in names.items() if k.casefold() not in have}
            for code, name in sorted(todo.items()):
                db = self.ws.legacy_data_db(code)
                fp, reason = _copy_legacy_project(c, code, db)
                if not fp:
                    self.migration_conflicts.append({
                        "code": code, "target": db, "reason": reason or "copy_failed"})
                    continue
                try:
                    self.ws.add(code, name, db)
                except Exception:                # noqa: BLE001
                    # 无论哪一步抛错，先查持久层核实登记是否已经提交，再决定能不能回收库文件
                    try:
                        registered = self.ws.get(code)
                    except Exception:            # noqa: BLE001 复查失败 = 状态不明：保留并报告
                        self.migration_conflicts.append({
                            "code": code, "target": db, "reason": "registration_unknown"})
                        continue
                    if registered is not None:
                        same_target = (
                            os.path.normcase(os.path.abspath(str(registered.get("db") or "")))
                            == os.path.normcase(os.path.abspath(db)))
                        if same_target:
                            # 登记已提交：保留可查询的库，本次迁移按成功计，不做破坏性回滚
                            moved.append(code)
                            continue
                    # 持久层确定未登记到本次目标（或登记到别的库）：仅回收能安全确认本次所有的文件
                    removed = _remove_owned_file(db, fp)
                    if removed:
                        reason = ("registration_conflict" if registered is not None
                                  else "registration_failed")
                    else:
                        reason = "rollback_conflict"
                    self.migration_conflicts.append({
                        "code": code, "target": db, "reason": reason})
                    continue
                moved.append(code)
            return moved
        except Exception:                        # noqa: BLE001
            return moved
        finally:
            try:
                c.close()
            except Exception:                    # noqa: BLE001
                pass

    # ---------- 内部 ----------
    def _store(self, code: str) -> SqliteStore:
        self.ensure_current()
        row = self.ws.get(code)
        if not row:
            raise KeyError("没有登记过项目 %s（先在界面上新建/导入项目）" % code)
        key, db = row["code"], row["db"]
        s = self._cache.get(key)
        if s is not None:
            return s
        s = SqliteStore(db)
        self._cache[key] = s
        return s

    def ws_row(self, token: str) -> dict | None:
        """按 代号 / 名字 / 别名 任一找到项目行（ASCII 不分大小写）。"""
        self.ensure_current()
        want = (token or "").strip().casefold()
        if not want:
            return None
        for r in self.ws.load():
            if want in (r["code"].casefold(), r["name"].casefold(), r["alias"].casefold()):
                return r
        return None

    def code_of_project(self, token: str) -> str:
        row = self.ws_row(token)
        if not row:
            raise KeyError("没有登记过项目 %s（先在界面上新建/导入项目）" % token)
        return row["code"]

    def _resolve_project(self, item_id: str,
                         project: str | None = None) -> tuple[str, str]:
        """编号 + 项目 → (项目代码, 规范编号)。

 带项目时直接查；不带项目时扫**当前身份可见的**库，唯一命中才放行，多个项目重号就要求补项目。
        """
        iid = norm_item_id(item_id)
        actor = self._scope_actor()
        if project:
            code = self.code_of_project(project)
            if actor:
                self._require_member(code, actor)
            if self._store(code).get(iid) is None:
                raise KeyError("项目 %s 里找不到条目 %s" % (code, iid))
            return code, iid
        row, _iid = self._resolve_visible_item_row(iid, actor)
        return str(row["code"]), iid

    def _authorized_project_rows(self, actor: str | None = None) -> list[dict]:
        """统一的无项目解析 / 可见仓库集合：有身份取 visible_rows，无作用域内部调用保持全清单。"""
        who = self._scope_actor() if actor is None else str(actor or "").strip()
        if not who:
            return self.ws.load()
        return self.visible_rows(who)

    def _resolve_visible_item_row(self, item_id: str,
                                  actor: str | None = None) -> tuple[dict, str]:
        """旧式无项目编号解析：只在当前身份已授权的仓库集合里查找并判重。"""
        iid = norm_item_id(item_id)
        hits: list[dict] = []
        for row in self._authorized_project_rows(actor):
            code = str(row.get("code") or "")
            dbp = str(row.get("db") or "")
            if not code or not dbp or not os.path.isfile(dbp):
                continue
            try:
                if self._store(code).get(iid):
                    hits.append(row)
            except Exception:                 # noqa: BLE001
                continue
        if len(hits) == 1:
            return hits[0], iid
        if not hits:
            raise KeyError("找不到条目 %s（编号不存在，或它的项目已被移出清单）" % iid)
        raise ValueError("编号 %s 在多个项目里都有：%s；请带项目（CLI -p / HTTP project=）"
                         % (iid, "、".join(str(r.get("code") or "") for r in hits)))

    def visible_rows(self, actor: str) -> list[dict]:
        """该身份能看到的仓库行：系统管理员 = 全部已登记仓库；其他身份 = 成员所在的仓库。

 非池内成员 / 空身份看不到任何仓库。系统管理员只获得可见 / 可管理权，
 不会被自动写进成员表或替换仓库管理员。
        """
        self.ensure_current()
        actor = str(actor or "").strip()
        if not actor:
            return []
        pool, _me, sys_admin = self._pool_and_admin()
        if perm_rules.actor_kind(pool, actor) is None:
            return []
        all_access = perm_rules.is_system_admin(pool, sys_admin, actor)
        out = []
        for r in self.ws.load():
            db = str(r.get("db") or "")
            if not db or not os.path.isfile(db):
                continue
            if all_access:
                out.append(r)
                continue
            try:
                names = self._store(r["code"]).list_members()
            except Exception:                 # noqa: BLE001
                continue
            if perm_rules.is_member(names, actor):
                out.append(r)
        return out

    def visible_project_rows(self) -> list[dict]:
        """当前身份可见的仓库行（带 db / repo / agents_md 等字段）；没身份作用域时返回全部。"""
        return self._authorized_project_rows()

    def _require_member(self, code: str, actor: str | None = None) -> dict:
        """确认 actor 是仓库成员或系统管理员（返回仓库行）；否则 AccessDenied。"""
        actor = str(actor or self._scope_actor() or "").strip()
        row = self.ws_row(code)
        if not row:
            raise KeyError("没有登记过项目 %s" % code)
        pool, _me, sys_admin = self._pool_and_admin()
        names = self._store(row["code"]).list_members()
        perm_rules.require_member(pool, names, actor, row.get("name") or row["code"],
                                  system_admin=sys_admin)
        return row

    def _require_admin(self, code: str, actor: str | None = None) -> dict:
        """确认 actor 是仓库管理员或系统管理员（系统管理员不必是成员）。"""
        actor = str(actor or self._scope_actor() or "").strip()
        row = self.ws_row(code)
        if not row:
            raise KeyError("没有登记过项目 %s" % code)
        pool, _me, sys_admin = self._pool_and_admin()
        st = self._store(row["code"])
        names = st.list_members()
        admin = st.get_admin()
        perm_rules.require_admin(pool, names, admin, actor, row.get("name") or row["code"],
                                 system_admin=sys_admin)
        return row

    def _pool_and_admin(self):
        self.ensure_current()
        prefs = self.settings.load()
        me = str(prefs.get("user_name") or "")
        pool = member_rules.normalize_pool(prefs.get("members"), me)
        return pool, me, str(prefs.get("system_admin") or "").strip()

    # ---------- 跨仓库转移的当下可见性 / 引用解析 / 输出脱敏----------
    def _actor_can_view_project(self, actor: str, code: str) -> bool:
        """当下这个身份能不能看这个仓库（成员或系统管理员；空身份一律不可见）。"""
        who = str(actor or "").strip()
        token = str(code or "").strip()
        if not who or not token:
            return False
        try:
            row = self.ws_row(token)
            if not row:
                return False
            pool, _me, sys_admin = self._pool_and_admin()
            if perm_rules.actor_kind(pool, who) is None:
                return False
            if perm_rules.is_system_admin(pool, sys_admin, who):
                db = str(row.get("db") or "")
                return bool(db and os.path.isfile(db))
            names = self._store(str(row["code"])).list_members()
            return bool(perm_rules.is_member(names, who))
        except Exception:                         # noqa: BLE001
            return False

    def _can_see_transfer_target(self, item: Item, actor: str) -> bool:
        if not transfer_rules.item_is_moved_out(item):
            return False
        if not self._actor_can_view_project(actor, item.moved_to_project):
            return False
        try:
            row = self.ws_row(item.moved_to_project)
            if not row:
                return False
            return self._store(str(row["code"])).get(item.moved_to_id) is not None
        except Exception:                         # noqa: BLE001
            return False

    def _can_see_transfer_origin(self, item: Item, actor: str) -> bool:
        if not transfer_rules.item_is_moved_in(item):
            return False
        if not self._actor_can_view_project(actor, item.moved_from_project):
            return False
        try:
            row = self.ws_row(item.moved_from_project)
            if not row:
                return False
            return self._store(str(row["code"])).get(item.moved_from_id) is not None
        except Exception:                         # noqa: BLE001
            return False

    def public_item_dict(self, item: Item, actor: str | None = None) -> dict:
        """条目对外序列化：目标仓 / 来源仓当前不可见时抹掉对方的元数据。

 仍然保留 moved_out / moved_in 的只读事实（列表可显示通用「已转出 / 来自原仓库」），
 但绝不带不可见仓库的名字、代码、编号、操作者与时间。
        """
        who = self._scope_actor() if actor is None else str(actor or "").strip()
        d = item.to_dict()
        if transfer_rules.item_is_moved_out(item):
            visible = self._can_see_transfer_target(item, who)
            d["moved_out"] = True
            d["moved_out_visible"] = bool(visible)
            if not visible:
                for k in ("moved_to_project", "moved_to_id", "moved_at", "moved_by"):
                    d[k] = ""
        if transfer_rules.item_is_moved_in(item):
            visible = self._can_see_transfer_origin(item, who)
            d["moved_in"] = True
            d["moved_in_visible"] = bool(visible)
            if not visible:
                for k in ("moved_from_project", "moved_from_id", "moved_at", "moved_by"):
                    d[k] = ""
        return d

    def resolve_text_references(self, text: str, project: str,
                                actor: str | None = None) -> dict:
        """服务端解析文本里的相对 #N：只对当前有权查看的项目返回 project / id 描述。

 不可见项目只返回 `{visible: false}`（不含项目代号，避免泄漏）；UI 只给
 visible && exists 的引用渲染可点击链接，点击仍走 GET /api/item 再次鉴权。
        """
        tokens = ref_rules.find_relative_refs(text)
        if not tokens:
            return {}
        who = self._scope_actor() if actor is None else str(actor or "").strip()
        if not project or not self._actor_can_view_project(who, project):
            return {tok: {"visible": False} for tok in tokens}
        try:
            code = self.code_of_project(project)
            st = self._store(code)
        except Exception:                         # noqa: BLE001
            return {tok: {"visible": False} for tok in tokens}
        out = {}
        for tok in tokens:
            try:
                exists = st.get(tok) is not None
            except Exception:                     # noqa: BLE001
                exists = False
            out[tok] = {"project": code, "id": tok, "visible": True,
                        "exists": bool(exists)}
        return out

    def _description_text(self, item: Item) -> str:
        desc = str(item.description or "")
        if desc.strip():
            return desc
        return "\n".join(v for v in (item.env, item.repro, item.expected, item.actual)
                         if str(v or "").strip())

    def public_event_dicts(self, item: Item, events, actor: str | None = None) -> list[dict]:
        """时间线事件对外序列化：脱敏不可见目标/来源，并附带服务端解析的 refs。"""
        who = self._scope_actor() if actor is None else str(actor or "").strip()
        target_vis = self._can_see_transfer_target(item, who)
        origin_vis = self._can_see_transfer_origin(item, who)
        out = []
        for ev in events or ():
            d = ev.to_dict()
            kind = str(d.get("kind") or "")
            payload = d.get("payload") if isinstance(d.get("payload"), dict) else {}
            if kind == transfer_rules.TRANSFER_EVENT_KIND:
                direction = str(payload.get("direction") or "")
                if direction == "out" and transfer_rules.item_is_moved_out(item) and not target_vis:
                    d["payload"] = {"direction": "out", "hidden": True}
                elif direction == "in" and transfer_rules.item_is_moved_in(item) and not origin_vis:
                    d["payload"] = {"direction": "in", "hidden": True}
            if ev.origin_project:
                # 多跳转移时旧事件的 origin_project 可能不是当前直接来源仓：
                # 按该事件自己的来源仓当下是否可见逐条脱敏，避免旧来源泄漏。
                ev_origin_vis = self._actor_can_view_project(who, ev.origin_project)
                if not ev_origin_vis:
                    d.pop("origin_project", None)
                    d.pop("origin_item_id", None)
                    d["origin_hidden"] = True
            text = payload.get("text")
            if isinstance(text, str) and text.strip():
                ctx_project = ev.origin_project or item.project
                refs = self.resolve_text_references(text, ctx_project, who)
                if refs:
                    d["refs"] = refs
            out.append(d)
        return out

    def attach_reference_metadata(self, item: Item, data: dict, events,
                                  actor: str | None = None) -> list[dict]:
        """详情序列化辅助：填 description_refs，并返回已脱敏 + 带 refs 的事件列表。"""
        who = self._scope_actor() if actor is None else str(actor or "").strip()
        evs = self.public_event_dicts(item, events, who)
        text = self._description_text(item)
        refs = self.resolve_text_references(
            text, transfer_rules.reference_project(item), who)
        if refs:
            data["description_refs"] = refs
        return evs

    def _require_pool_manager(self) -> str:
        pool, _me, admin = self._pool_and_admin()
        actor = self._scope_actor()
        perm_rules.require_manage_pool(pool, admin, actor)
        return actor

    # ---------- 操作日志（只追加；系统管理员看全局，仓库管理员限本仓）----------
    def _log_admin(self, action: str, project: str = "", target: str = "",
                   changes: dict | None = None, actor: str = "", at: str = "",
                   dedupe_key: str = "") -> None:
        who = str(actor or self._scope_actor() or self._current_user_name() or "system").strip()
        entry = {"at": at or clock.now(), "actor": who, "action": str(action),
                 "project": str(project or ""), "target": str(target or "")[:200],
                 "changes": _safe_log_changes(changes or {})}
        if dedupe_key:
            self.settings.log_admin_once(entry, dedupe_key)
        else:
            self.settings.log_admin(entry)

    def log_admin_admin(self, action: str, project: str = "", target: str = "",
                        changes: dict | None = None, actor: str = "") -> None:
        """给 adapters 里的入口（设置模板 / 数据目录等）补记一条操作日志。"""
        self._log_admin(action, project=project, target=target, changes=changes, actor=actor)

    def _administered_codes(self, actor: str, pool=None) -> list[str]:
        actor = str(actor or "").strip()
        if not actor:
            return []
        pool = pool if pool is not None else self._pool()[0]
        out = []
        for row in self.ws.load():
            db = str(row.get("db") or "")
            if not db or not os.path.isfile(db):
                continue
            try:
                admin = self._store(row["code"]).get_admin()
            except Exception:                    # noqa: BLE001
                continue
            if perm_rules.is_regular(pool, actor) and perm_rules.is_repo_admin(admin, actor):
                out.append(row["code"])
        return out

    def _public_transfer_audit_entry(self, entry: dict, actor: str) -> dict:
        """仓库管理员审计视图：按现有目标 / 来源仓可见性规则脱敏 item.transfer 日志。

 - 目标仓当前不可见：从 target / changes 去掉目标项目、编号、附件数等目标侧字段，
 保留源项目 / 旧编号并标 target_hidden；
 - 来源仓当前不可见：同样隐藏源侧字段并标 source_hidden；
 - 两仓都可见则原样返回（系统管理员在调用方直接跳过脱敏，保持全局审计原貌）。
        """
        changes = entry.get("changes") if isinstance(entry.get("changes"), dict) else {}
        src_code = str(changes.get("source_project") or entry.get("project") or "").strip()
        src_id = str(changes.get("source_id") or "").strip()
        dst_code = str(changes.get("target_project") or "").strip()
        dst_id = str(changes.get("target_id") or "").strip()
        src_vis = bool(src_code and self._actor_can_view_project(actor, src_code))
        dst_vis = bool(dst_code and self._actor_can_view_project(actor, dst_code))
        if src_vis and dst_vis:
            return dict(entry)
        out = dict(entry)
        clean_changes = dict(changes)
        if not src_vis:
            clean_changes.pop("source_project", None)
            clean_changes.pop("source_id", None)
            clean_changes["source_hidden"] = True
            if str(out.get("project") or "").strip() == src_code:
                out["project"] = ""
                out["project_name"] = ""
        if not dst_vis:
            clean_changes.pop("target_project", None)
            clean_changes.pop("target_id", None)
            clean_changes.pop("attachments", None)
            clean_changes["target_hidden"] = True
        src_label = ((src_code + src_id) if (src_code or src_id) else "") if src_vis \
            else "（来源仓库当前不可见）"
        dst_label = ((dst_code + dst_id) if (dst_code or dst_id) else "") if dst_vis \
            else "（目标仓库当前不可见）"
        out["target"] = " -> ".join(x for x in (src_label, dst_label) if x)
        out["changes"] = clean_changes
        return out

    def list_admin_log(self, project: str | None = None, limit: int = 200) -> list[dict]:
        """管理员操作日志：系统管理员看全局；仓库管理员只看自己管理的仓库；其余拒绝。"""
        self.ensure_current()
        actor = self._scope_actor()
        code = self.code_of_project(project) if project else None
        is_system_admin = False
        if actor:
            pool, _me, sys_admin = self._pool_and_admin()
            if perm_rules.actor_kind(pool, actor) is None:
                raise perm_rules.AccessDenied("「%s」不在用户池里" % actor)
            is_system_admin = perm_rules.is_system_admin(pool, sys_admin, actor)
            if is_system_admin:
                entries = self.settings.admin_log(project=code, limit=limit)
            else:
                codes = self._administered_codes(actor, pool)
                if not codes:
                    raise perm_rules.AccessDenied(
                        "只有系统管理员或仓库管理员能查看操作日志（当前操作人：%s）" % actor)
                if code is not None:
                    if code not in codes:
                        row = self.ws_row(code) or {}
                        raise perm_rules.AccessDenied(
                            "只有系统管理员或仓库「%s」的管理员能查看操作日志"
                            % (row.get("name") or code))
                    entries = self.settings.admin_log(project=code, limit=limit)
                else:
                    entries = self.settings.admin_log(projects=codes, limit=limit)
        else:
            raise perm_rules.LoginRequired("请先登录后再查看管理员操作日志")
        names = {r["code"]: r["name"] for r in self.ws.load()}
        out = []
        for e in entries:
            item = dict(e)
            if not is_system_admin and item.get("action") == "item.transfer":
                item = self._public_transfer_audit_entry(item, actor)
            item["project_name"] = names.get(item.get("project") or "", item.get("project") or "")
            out.append(item)
        return out

    # ---------- 系统管理员移交----------
    def transfer_system_admin(self, target: str) -> dict:
        self.ensure_current()
        actor = self._scope_actor()
        pool, _me, admin = self._pool_and_admin()
        admin = self._ensure_system_admin() or admin
        tgt = perm_rules.check_transfer_system_admin(pool, admin, actor, target)
        entry = {"at": clock.now(), "actor": actor, "action": "system_admin.transfer",
                 "project": "", "target": tgt,
                 "changes": _safe_log_changes({"from": admin, "to": tgt})}
        ok = self.settings._db.transfer_system_admin_cas(admin, tgt, entry)
        if not ok:
            raise ValueError("系统管理员已变更，请刷新后重试")
        self.clear_cache()
        return {"ok": True, "previous": admin, "admin": tgt}

    def all_stores(self) -> list[tuple[str, SqliteStore]]:
        rows = self.visible_project_rows()
        out = []
        for r in rows:
            try:
                out.append((r["code"], self._store(r["code"])))
            except Exception:                    # noqa: BLE001 某个库坏了不能拖垮其它项目
                continue
        return out

    def forget(self, code: str) -> None:
        self._cache.pop((code or ""), None)

    # ---------- 条目 ----------
    def next_id(self, project: str) -> str:
        code = self.code_of_project(project)
        return self._store(code).next_id(code)

    def save(self, item: Item) -> None:
        self._store(item.project).save(item)

    def update(self, item: Item) -> None:
        self._store(item.project).update(item)

    def get(self, item_id: str, project: str | None = None) -> Item | None:
        code, iid = self._resolve_project(item_id, project)
        return self._store(code).get(iid)

    def query(self, project=None, kind=None, statuses=None, owner=None,
              text=None, limit=None) -> list[Item]:
        if project:
            code = self.code_of_project(project)
            if self._scope_actor():
                self._require_member(code, self._scope_actor())
            return self._store(code).query(
                project=code, kind=kind, statuses=statuses,
                owner=owner, text=text, limit=limit)
        out: list[Item] = []
        for _code, st in self.all_stores():
            out.extend(st.query(kind=kind, statuses=statuses, owner=owner,
                                text=text, limit=limit))
        return out

    # ---------- 事件 ----------
    def add_event(self, item_id: str, event: Event, project: str | None = None) -> None:
        code, iid = self._resolve_project(item_id, project)
        self._store(code).add_event(iid, event)

    def events(self, item_id: str, project: str | None = None) -> list[Event]:
        code, iid = self._resolve_project(item_id, project)
        return self._store(code).events(iid)

    def events_between(self, start: str, end: str, project: str | None = None,
                       kinds: list[str] | None = None) -> list[tuple[str, str, Event]]:
        """批量取某日期区间事件 [(project_code, item_id, Event)]；权限说明同 events。

周报「重开」原来对每条卡片调一次 events（每条都重解析项目 / 查成员），
 卡片多时切到周报要十几秒；改成按仓库各一条 SQL 批量取回。
        """
        if project:
            code = self.code_of_project(project)
            self._guard_repo_read(code)
            st = self._store(code)
            return [(code, iid, ev)
                    for iid, ev in st.events_between(start, end, kinds)]
        out = []
        for code, st in self.all_stores():
            for iid, ev in st.events_between(start, end, kinds):
                out.append((code, iid, ev))
        return out

    def events_for_items(self, items) -> dict[tuple[str, str], list[Event]]:
        """批量取多张卡片的事件 {(project_code, item_id): [Event]}；权限说明同 events。

未读接口原来对每张未闭卡片各调一次 board.show（重解析项目 + 查成员 +
 开连接）；改成按仓库一次 SQL 批量取回。
        """
        by_proj: dict[str, list[str]] = {}
        for it in items or ():
            by_proj.setdefault(str(it.project), []).append(str(it.id))
        out: dict[tuple[str, str], list[Event]] = {}
        for code, ids in by_proj.items():
            if self._scope_actor():
                self._require_member(code, self._scope_actor())
            got = self._store(code).events_for_items(ids)
            for iid, evs in got.items():
                out[(code, iid)] = evs
        return out

    def feed(self, since: str = "", limit: int = 200) -> list[dict]:
        """跨项目的增量事件流：只含当前身份可见的仓库（没登录身份时含全部）。"""
        out: list[dict] = []
        for r in self.visible_project_rows():
            try:
                st = self._store(r["code"])
            except Exception:                    # noqa: BLE001
                continue
            for e in st.events_since(since, limit):
                e["project"] = r["code"]
                e["project_name"] = r["name"]
                # 增量流里转移事件只带当前身份可见的另一方仓库信息
                if str(e.get("kind") or "") == transfer_rules.TRANSFER_EVENT_KIND:
                    payload = e.get("payload") if isinstance(e.get("payload"), dict) else {}
                    direction = str(payload.get("direction") or "")
                    other = (payload.get("to_project") if direction == "out"
                             else payload.get("from_project"))
                    actor = self._scope_actor()
                    if actor and other and not self._actor_can_view_project(actor, str(other)):
                        e["payload"] = {"direction": direction, "hidden": True}
                out.append(e)
        out.sort(key=lambda x: (x.get("at") or "", x.get("project") or "", x.get("item") or ""))
        return out[:int(limit)]

    # ---------- 标签（项目自己的清单；条目上的 tags 仍可自由写）----------
    def _guard_repo_read(self, code: str) -> None:
        if self._scope_actor():
            self._require_member(code, self._scope_actor())

    def _guard_repo_admin(self, code: str) -> None:
        if self._scope_actor():
            self._require_admin(code, self._scope_actor())

    def list_tags(self, project: str) -> list[dict]:
        """项目标签清单（设置里的顺序）+ 每个标签在用了多少条（含已结束）+ 描述。

 条目在用、但清单里没有的标签排在最后（按名字），保证不丢。
        """
        code = self.code_of_project(project)
        self._guard_repo_read(code)
        st = self._store(code)
        entries = st.list_tag_entries()
        catalog = [e["name"] for e in entries]
        desc = {e["name"]: e["description"] for e in entries}
        counts: dict[str, int] = {}
        for it in st.query():
            for t in it.tags:
                counts[t] = counts.get(t, 0) + 1
        extra = sorted(set(counts) - set(catalog))
        names = list(catalog) + extra
        return [{"name": n, "count": counts.get(n, 0), "catalog": n in catalog,
                 "description": desc.get(n, "")} for n in names]

    def add_tag(self, project: str, name: str, description: str = "") -> str:
        """建标签：新建时必须写一句简短描述；Agent 也可以建，但优先复用已有。"""
        name = catalog_rules.clean_tag_name(name)
        desc = catalog_rules.clean_description(description, what="标签「%s」的描述" % name)
        code = self.code_of_project(project)
        self._guard_repo_read(code)
        st = self._store(code)
        if name not in st.list_tags() and not desc:
            raise ValueError("新建标签「%s」要写一句简短描述（说明它是干什么的）" % name)
        st.add_tag(name, desc)
        self._sync_agents(code)
        self._log_admin("tag.add", project=code, target=name, changes={"description": desc})
        return name

    def remove_tag(self, project: str, name: str) -> None:
        name = (name or "").strip()
        code = self.code_of_project(project)
        self._guard_repo_admin(code)
        st = self._store(code)
        used = [it.id for it in st.query() if name in it.tags]
        if used:
            raise ValueError("还有 %d 条在用标签「%s」，先把这些条目的标签取消" % (len(used), name))
        if not st.remove_tag(name):
            raise KeyError("标签不存在：%s" % name)
        self._sync_agents(code)
        self._log_admin("tag.remove", project=code, target=name)

    def reorder_tags(self, project: str, names) -> list[str]:
        """按给定顺序重排标签清单；必须给全现有清单（条目在用、清单外的标签不参与）。"""
        code = self.code_of_project(project)
        self._guard_repo_admin(code)
        st = self._store(code)
        want = [str(n).strip() for n in (names or [])]
        current = st.list_tags()
        if len(want) != len(current) or set(want) != set(current):
            raise ValueError("顺序清单要正好是现有的 %d 个标签：%s"
                             % (len(current), "、".join(current)))
        st.reorder_tags(want)
        self._sync_agents(code)
        self._log_admin("tag.reorder", project=code, changes={"order": want})
        return st.list_tags()

    def rename_tag(self, project: str, old: str, new: str) -> str:
        """标签改名：清单和所有条目一起换；pos 顺序不变。

条目在用但不在清单里的标签也认（跟 remove_tag 的说明对齐）。
新名和已有标签重名 → 两个标签合并（所有条目的旧标签换成
 那个已有标签，被改名的从清单删掉，已有标签的 pos 不变），不再拒绝。
        """
        old = (old or "").strip()
        new = catalog_rules.clean_tag_name(new)
        code = self.code_of_project(project)
        self._guard_repo_admin(code)
        st = self._store(code)
        if old == new:
            return new
        if old not in st.list_tags() and not any(old in it.tags for it in st.query()):
            raise KeyError("标签不存在：%s" % old)
        st.rename_tag(old, new)
        self._sync_agents(code)
        self._log_admin("tag.rename", project=code, target=new,
                        changes={"from": old, "to": new})
        return new

    def set_tag_description(self, project: str, name: str, description: str) -> str:
        """改标签的简短描述（允许清空；只改清单里的标签）。"""
        name = (name or "").strip()
        desc = catalog_rules.clean_description(description, what="标签「%s」的描述" % name)
        code = self.code_of_project(project)
        self._guard_repo_admin(code)
        st = self._store(code)
        st.set_tag_description(name, desc)
        self._sync_agents(code)
        self._log_admin("tag.desc", project=code, target=name, changes={"description": desc})
        return desc

    def prepare_new_card_tags(self, project: str, tags, descriptions=None) -> tuple[str, ...]:
        """建卡用：已有标签直接用；没建档的新标签必须带描述，顺手登记进清单。

 descriptions：{标签名: 一句描述}，来自 CLI --tag-desc / HTTP tag_descriptions。
        """
        code = self.code_of_project(project)
        self._guard_repo_read(code)
        st = self._store(code)
        want = [str(t).strip() for t in (tags or ()) if str(t).strip()]
        desc_map = {str(k).strip(): str(v)
                    for k, v in (descriptions or {}).items()}
        known = set(st.list_tags())
        added = []
        for t in want:
            if t in known:
                continue
            d = catalog_rules.clean_description(desc_map.get(t, ""),
                                                what="新标签「%s」的描述" % t)
            if not d:
                raise ValueError(
                    "新标签「%s」要写一句简短描述（CLI: --tag-desc 名字=描述；"
                    "HTTP: tag_descriptions）" % t)
            st.add_tag(t, d)
            known.add(t)
            added.append((t, d))
        if added:
            self._sync_agents(code)
            for t, d in added:
                self._log_admin("tag.add", project=code, target=t,
                                changes={"description": d})
        return tuple(want)

    # ---------- 卡片类型（项目自己的清单）----------
    def list_types(self, project: str) -> list[dict]:
        code = self.code_of_project(project)
        self._guard_repo_read(code)
        st = self._store(code)
        entries = st.list_type_entries()
        catalog = [e["name"] for e in entries]
        desc = {e["name"]: e["description"] for e in entries}
        counts: dict[str, int] = {}
        for it in st.query():
            counts[it.kind] = counts.get(it.kind, 0) + 1
        extra = sorted(set(counts) - set(catalog))
        names = list(catalog) + extra
        return [{"name": n, "count": counts.get(n, 0), "catalog": n in catalog,
                 "description": desc.get(n, "")} for n in names]

    def add_type(self, project: str, name: str, description: str = "") -> str:
        """建卡片类型：必须带一句描述；Agent 拦截在 CLI / HTTP 层。"""
        name = catalog_rules.clean_type_name(name)
        desc = catalog_rules.clean_description(description, required=True,
                                               what="卡片类型「%s」的描述" % name)
        code = self.code_of_project(project)
        self._guard_repo_admin(code)
        self._store(code).add_type(name, desc)
        self._sync_agents(code)
        self._log_admin("type.add", project=code, target=name, changes={"description": desc})
        return name

    def remove_type(self, project: str, name: str) -> None:
        name = (name or "").strip()
        code = self.code_of_project(project)
        self._guard_repo_admin(code)
        st = self._store(code)
        used = st.count_kind(name)
        if used:
            raise ValueError("还有 %d 条在用卡片类型「%s」，先把这些条目改类型" % (used, name))
        if len(st.list_types()) <= 1:
            raise ValueError("至少要保留一种卡片类型")
        if not st.remove_type(name):
            raise KeyError("卡片类型不存在：%s" % name)
        self._sync_agents(code)
        self._log_admin("type.remove", project=code, target=name)

    def reorder_types(self, project: str, names) -> list[str]:
        code = self.code_of_project(project)
        self._guard_repo_admin(code)
        st = self._store(code)
        want = [str(n).strip() for n in (names or [])]
        current = st.list_types()
        if len(want) != len(current) or set(want) != set(current):
            raise ValueError("顺序清单要正好是现有的 %d 种卡片类型：%s"
                             % (len(current), "、".join(current)))
        st.reorder_types(want)
        self._sync_agents(code)
        self._log_admin("type.reorder", project=code, changes={"order": want})
        return st.list_types()

    def rename_type(self, project: str, old: str, new: str) -> str:
        """卡片类型改名：清单和所有条目的 kind 一起换；pos 顺序不变。

新名和已有卡片类型重名 → 两个类型合并（所有条目的旧类型
 换成那个已有类型，被改名的从清单删掉，已有类型的 pos 不变），不再拒绝。
        """
        old = (old or "").strip()
        new = catalog_rules.clean_type_name(new)
        code = self.code_of_project(project)
        self._guard_repo_admin(code)
        st = self._store(code)
        if old == new:
            return new
        st.rename_type(old, new)
        self._sync_agents(code)
        self._log_admin("type.rename", project=code, target=new,
                        changes={"from": old, "to": new})
        return new

    def set_type_description(self, project: str, name: str, description: str) -> str:
        """改卡片类型的简短描述（允许清空；只改清单里的类型）。"""
        name = (name or "").strip()
        desc = catalog_rules.clean_description(description, what="卡片类型「%s」的描述" % name)
        code = self.code_of_project(project)
        self._guard_repo_admin(code)
        st = self._store(code)
        st.set_type_description(name, desc)
        self._sync_agents(code)
        self._log_admin("type.desc", project=code, target=name, changes={"description": desc})
        return desc

    def apply_type_template(self, project: str, template: dict | str) -> dict:
        """应用卡片类型模板：只追加缺少的类型（带描述），已有的不动，同名跳过。

 template 可以传模板 dict（{name, types}）或模板名（从内置默认 + 自定义模板里找）。
        """
        if isinstance(template, str):
            tpl = catalog_rules.find_template(template, self.settings.load()
                                              .get("type_templates") or [])
            if not tpl:
                raise KeyError("模板不存在：%s" % template)
        else:
            tpl = template or {}
        code = self.code_of_project(project)
        self._guard_repo_admin(code)
        st = self._store(code)
        add, skipped = catalog_rules.types_to_add(st.list_types(), tpl.get("types") or [])
        for item in add:
            name = catalog_rules.clean_type_name(item["name"])
            desc = catalog_rules.clean_description(item["description"], required=True,
                                                   what="类型「%s」的描述" % name)
            st.add_type(name, desc)
        if add:
            self._sync_agents(code)
        res = {"template": tpl.get("name", ""),
               "added": [x["name"] for x in add],
               "skipped": skipped,
               "types": self.list_types(project)}
        self._log_admin("type.apply_template", project=code,
                        target=str(tpl.get("name", "")),
                        changes={"added": res["added"], "skipped": skipped})
        return res

    # ---------- 用户池（全局，存 system.db settings）----------
    def _pool(self) -> tuple[list[member_rules.User], str]:
        """(当前用户池, 我的用户名 / 登录名)。每次都从盘上读 —— CLI 和面板是两个进程。"""
        self.ensure_current()
        prefs = self.settings.load()
        me = str(prefs.get("user_name") or "")
        return member_rules.normalize_pool(prefs.get("members"), me), me

    def _ensure_system_admin(self) -> str:
        """系统管理员缺失时按规则接管（本机原用户名 → 池内第一个普通用户），已有不覆盖。"""
        try:
            prefs = self.settings.load()
            me = str(prefs.get("user_name") or "")
            pool = member_rules.normalize_pool(prefs.get("members"), me)
            cur = str(prefs.get("system_admin") or "").strip()
            want = perm_rules.pick_system_admin(pool, cur, me)
            if want != cur:
                self.settings.save(system_admin=want)
            return want
        except Exception:                    # noqa: BLE001
            return ""

    def sync_user_pool(self) -> bool:
        """把各仓库的成员并进全局用户池（升级 / 导入后），没有成员的仓库补上当前用户。

 幂等：缺的才加（按普通用户），已有的类型不动；没变化就不写盘，返回这次有没有改。
 任何一步出错都不挡住启动 —— 老库 / 配置坏了照样能用，下次再并。
        """
        try:
            pool, me = self._pool()
            added = 0
            for row in self.ws.load():
                db = str(row.get("db") or "")
                if not db or not os.path.isfile(db):
                    continue                  # 库文件不在（挪走了 / 盘没挂上）：不碰，更不偷偷建空库
                if data_dir_mod.db_awaiting_first_open(db):
                    continue                  # 刚迁移待首次业务打开的项目库：列表 / 启动轻量同步不碰它
                try:
                    st = self._store(row["code"])
                    names = st.list_members()
                except Exception:             # noqa: BLE001 某个库坏了不能拖垮其它项目
                    continue
                pool, n = member_rules.merge_pool(pool, names)
                added += n
                if not names and me:
                    try:
                        member_rules.clean_member_name(me)
                    except ValueError:       # 老配置里的怪用户名（比如带逗号）：不往仓库里塞
                        continue
                    st.add_member(me, at=clock.now())
            if added:
                self.settings.save(members=member_rules.to_dicts(pool))
            return bool(added)
        except Exception:                     # noqa: BLE001 同步失败不能挡住启动
            return False

    # ---------- 仓库管理员----------
    def ensure_repo_admin(self, code: str, preferred: str = "") -> str:
        """缺失管理员时选接管人（本机原用户名 → 第一个普通用户成员）；已有值绝不覆盖。"""
        row = self.ws_row(code)
        if not row:
            return ""
        db = str(row.get("db") or "")
        if not db or not os.path.isfile(db):
            return ""
        if data_dir_mod.db_awaiting_first_open(db):
            return ""                     # 刚迁移待首次业务打开：启动同步不提前开库 / 解除记录
        try:
            st = self._store(row["code"])
            cur = st.get_admin()
            if cur:
                return cur
            pool, me = self._pool()
            names = st.list_members()
            pref = str(preferred or me or "").strip()
            # 存量仓库首次升级由本机原用户名接管为管理员（不在成员里就补进去，保留原有成员）；
            # 已有 meta.admin 时上面已经原样返回，重复升级绝不覆盖已移交的管理员。
            if pref and perm_rules.is_regular(pool, pref):
                if pref not in names:
                    st.add_member(pref, at=clock.now())
                st.set_admin(pref)
                return pref
            chosen = perm_rules.choose_initial_admin(names, pool, pref)
            if chosen:
                st.set_admin(chosen)
            return chosen
        except Exception:                    # noqa: BLE001
            return ""

    def ensure_repo_admins(self) -> list[str]:
        """存量仓库首次升级：只补缺失的管理员；已经移交过的（meta.admin 非空）不改写。"""
        out = []
        for row in self.ws.load():
            db = str(row.get("db") or "")
            if db and os.path.isfile(db):
                got = self.ensure_repo_admin(row["code"])
                if got:
                    out.append(got)
        return out

    def _repo_admins(self) -> set[str]:
        out = set()
        for row in self.ws.load():
            db = str(row.get("db") or "")
            if not db or not os.path.isfile(db):
                continue
            try:
                a = self._store(row["code"]).get_admin()
            except Exception:                # noqa: BLE001
                a = ""
            if a:
                out.add(a)
        return out

    def _projects_by_user(self) -> dict[str, list[str]]:
        """{用户名: [把它列为成员的仓库 code]}；库文件不在的仓库跳过。"""
        out: dict[str, list[str]] = {}
        for row in self.ws.load():
            db = str(row.get("db") or "")
            if not db or not os.path.isfile(db):
                continue
            try:
                names = self._store(row["code"]).list_members()
            except Exception:                 # noqa: BLE001
                continue
            for n in names:
                out.setdefault(n, []).append(row["code"])
        return out

    def _projects_by_admin(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for row in self.ws.load():
            db = str(row.get("db") or "")
            if not db or not os.path.isfile(db):
                continue
            try:
                a = self._store(row["code"]).get_admin()
            except Exception:                 # noqa: BLE001
                continue
            if a:
                out.setdefault(a, []).append(row["code"])
        return out

    def _visible_project_maps(self) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        """list_users 用：projects / admin_projects 只列当前身份可见的仓库。

 系统管理员可见全部已登记仓库（仅映射信息，不会因此成为成员 / 管理员）。
        """
        using = self._projects_by_user()
        managing = self._projects_by_admin()
        actor = self._scope_actor()
        if actor:
            codes = {r["code"] for r in self.visible_project_rows()}
            using = {k: [c for c in v if c in codes] for k, v in using.items()}
            managing = {k: [c for c in v if c in codes] for k, v in managing.items()}
        return using, managing

    @staticmethod
    def _user_dict(u: member_rules.User, me: str, using: dict,
                   admin: str = "", managing: dict | None = None,
                   protected: bool = False) -> dict:
        if admin and u.name == admin and u.kind == member_rules.KIND_USER:
            role = perm_rules.ROLE_SYSTEM_ADMIN
        elif u.kind == member_rules.KIND_AGENT:
            role = perm_rules.ROLE_AGENT
        else:
            role = perm_rules.ROLE_USER
        return {"name": u.name, "kind": u.kind, "kind_label": member_rules.kind_label(u.kind),
                "self": bool(me) and u.name == me,
                "system_admin": bool(admin) and u.name == admin,
                "role": role,
                "has_password": bool(protected),
                "projects": list(using.get(u.name, ())),
                "admin_projects": list((managing or {}).get(u.name, ()))}

    def list_users(self) -> list[dict]:
        """全局用户池：名字 / 类型 / 是不是我 / 系统管理员 / 仓库成员 / 管理仓库 / 是否设了密码。"""
        pool, me, admin = self._pool_and_admin()
        actor = self._scope_actor()
        if actor:
            self._require_pool_manager()
        using, managing = self._visible_project_maps()
        protected = self.settings.password_users()
        return [self._user_dict(u, me, using, admin, managing,
                                protected=u.name in protected) for u in pool]

    def add_user(self, name, kind: str = member_rules.KIND_USER) -> dict:
        """往用户池里加一位（只进池子，不自动进任何仓库）；线上入口仅系统管理员可调。"""
        if self._scope_actor():
            self._require_pool_manager()
        pool, me = self._pool()
        pool = member_rules.add_user(pool, name, kind)
        self.settings.save(members=member_rules.to_dicts(pool))
        admin = self._ensure_system_admin()
        using, managing = self._visible_project_maps()
        out = self._user_dict(member_rules.find_user(pool, name), me,
                              using, admin, managing)
        self._log_admin("user.add", target=out["name"], changes={"kind": out["kind"]})
        return out

    def set_user_kind(self, name, kind) -> dict:
        """改类型（普通用户 ↔ AI Agent）；系统管理员 / 仓库管理员不能改成 AI Agent。"""
        if self._scope_actor():
            self._require_pool_manager()
        pool, me, admin = self._pool_and_admin()
        perm_rules.check_kind_change(pool, name, kind, system_admin=admin,
                                     repo_admins=self._repo_admins())
        before = member_rules.find_user(pool, name)
        old_kind = before.kind if before else ""
        pool = member_rules.set_user_kind(pool, name, kind, self_name=me)
        self.settings.save(members=member_rules.to_dicts(pool))
        if str(kind) == member_rules.KIND_AGENT:
            # 改成 AI Agent 后不能再用密码登录：清掉密码记录与旧会话
            self.settings.password_delete(str(name or "").strip())
            self.settings.revoke_sessions(str(name or "").strip())
        using, managing = self._visible_project_maps()
        out = self._user_dict(member_rules.find_user(pool, name), me,
                              using, admin, managing,
                              protected=self.settings.has_password(str(name or "").strip()))
        self._log_admin("user.kind", target=out["name"],
                        changes={"from": old_kind, "to": out["kind"]})
        return out

    def remove_user(self, name) -> dict:
        """从用户池删一位：系统管理员 / 仓库管理员 / 还是仓库成员的都不能删；历史 owner 保留。"""
        if self._scope_actor():
            self._require_pool_manager()
        name = str(name or "").strip()
        pool, me, admin = self._pool_and_admin()
        perm_rules.check_remove_pool_user(pool, name, system_admin=admin,
                                          repo_admins=self._repo_admins())
        shown = {r["code"]: r["name"] for r in self.ws.load()}
        refs = [shown.get(c, c) for c in self._projects_by_user().get(name, ())]
        pool = member_rules.remove_user(pool, name, self_name=me, in_projects=refs)
        self.settings.save(members=member_rules.to_dicts(pool))
        self.settings.password_delete(name)
        self.settings.revoke_sessions(name)
        self._log_admin("user.remove", target=name, changes={"projects": refs})
        return {"ok": True, "name": name}

    # ---------- 仓库成员（各库 members 表；只能引用用户池里的名字）----------
    def is_member(self, project: str, name: str) -> bool:
        """写入指派前的成员校验：以目标仓库自己的成员表为准。

 旧库 / 尚未初始化成员表的库（成员表为空）不拦历史迁移数据；正常仓库至少有一个成员，
 新建 / 变更指派给的人都必须是当前成员。系统管理员身份不在这里放行（不破坏成员指派约束）。
        """
        code = self.code_of_project(project)
        names = self._store(code).list_members()
        if not names:
            return True
        return str(name or "").strip() in {str(n) for n in names}

    def default_owner(self, project: str, preferred: str = "", actor: str = "") -> str:
        """新建卡片没显式给 owner 时的默认人选。

 优先 preferred / actor（是当前成员就照旧）；都不是成员（例如非成员系统管理员建卡）时
 回退到本仓库管理员，再不行取首个成员 —— 卡能建，同时不放松「指派给必须是成员」。
 旧库空成员表沿用 preferred / actor（is_member 对空表放行）。
        """
        code = self.code_of_project(project)
        st = self._store(code)
        names = st.list_members()
        pref = str(preferred or "").strip()
        act = str(actor or "").strip()
        if not names:
            return pref or act
        if pref and pref in names:
            return pref
        if act and act in names:
            return act
        admin = self.ensure_repo_admin(code) or st.get_admin()
        if admin and admin in names:
            return admin
        return names[0]

    def repo_role_for(self, project: str, actor: str | None = None) -> str:
        """某身份在某个仓库上下文里的角色码（system_admin / repo_admin / member / agent / 空）。"""
        code = self.code_of_project(project)
        who = str(actor if actor is not None else (self._scope_actor() or "")).strip()
        if not who:
            return ""
        pool, _me, sys_admin = self._pool_and_admin()
        st = self._store(code)
        admin = self.ensure_repo_admin(code) or st.get_admin()
        return perm_rules.repo_role(pool, st.list_members(), admin, who, sys_admin)

    def list_members(self, project: str) -> list[dict]:
        """仓库成员清单（类型取自用户池）+ 管理员标记 + 角色 + 每人当前被指派了多少条（含已结束）。"""
        code = self.code_of_project(project)
        self._guard_repo_read(code)
        st = self._store(code)
        pool, _me, sys_admin = self._pool_and_admin()
        admin = self.ensure_repo_admin(code) or st.get_admin()
        catalog = st.list_members()
        kinds = member_rules.member_kinds(pool, catalog)
        counts: dict[str, int] = {}
        for it in st.query():
            if it.owner:
                counts[it.owner] = counts.get(it.owner, 0) + 1
        rows = []
        for n in catalog:
            role = perm_rules.repo_role(pool, catalog, admin, n, sys_admin)
            rows.append({"name": n, "kind": kinds[n],
                         "kind_label": member_rules.kind_label(kinds[n]),
                         "admin": bool(admin) and n == admin,
                         "system_admin": role == perm_rules.ROLE_SYSTEM_ADMIN,
                         "role": role,
                         "count": counts.get(n, 0)})
        return rows

    def add_member(self, project: str, name: str, at: str = "") -> str:
        """把用户池里**已有**的用户加进仓库成员。"""
        name = str(name or "").strip()
        code = self.code_of_project(project)
        row = self.ws_row(code) or {}
        if self._scope_actor():
            self._require_admin(code, self._scope_actor())
        pool, _me = self._pool()
        perm_rules.check_add_member(pool, name)
        self._store(code).add_member(name, at=at)
        self._log_admin("member.add", project=code, target=name)
        return name

    def remove_member(self, project: str, name: str) -> None:
        """从仓库成员清单摘掉（仅管理员；管理员不能移除自己）；历史 owner 原文保留。"""
        name = str(name or "").strip()
        code = self.code_of_project(project)
        st = self._store(code)
        current = st.list_members()
        row = self.ws_row(code) or {}
        pname = row.get("name") or code
        admin = st.get_admin()
        if self._scope_actor():
            self._require_admin(code, self._scope_actor())
            perm_rules.check_remove_member(admin, self._scope_actor(), name, pname)
        if name not in current:
            raise KeyError("仓库成员不存在：%s" % name)
        member_rules.check_removable(current, name, pname)
        st.remove_member(name)
        self._log_admin("member.remove", project=code, target=name)

    def leave_member(self, project: str, actor: str | None = None) -> dict:
        """普通成员自行退出仓库；管理员移交前不能退出。"""
        code = self.code_of_project(project)
        row = self.ws_row(code) or {}
        pname = row.get("name") or code
        who = str(actor or self._scope_actor() or "").strip()
        pool, _me = self._pool()
        st = self._store(code)
        names = st.list_members()
        admin = st.get_admin()
        perm_rules.require_member(pool, names, who, pname)
        perm_rules.check_leave(names, admin, who, pname)
        st.remove_member(who)
        self._log_admin("member.leave", project=code, target=who, actor=who)
        return {"ok": True, "project": code, "name": who}

    def transfer_admin(self, project: str, target: str) -> dict:
        """仓库管理员或系统管理员把管理员原子移交给本库另一位普通用户（AI 不行）；原管理员降为成员。"""
        code = self.code_of_project(project)
        row = self.ws_row(code) or {}
        pname = row.get("name") or code
        who = self._scope_actor()
        pool, _me, sys_admin = self._pool_and_admin()
        st = self._store(code)
        names = st.list_members()
        admin = self.ensure_repo_admin(code) or st.get_admin()
        tgt = perm_rules.check_transfer_admin(pool, names, admin, who, target, pname,
                                              system_admin=sys_admin)
        st.transfer_admin(admin, tgt)
        self._log_admin("repo_admin.transfer", project=code, target=tgt,
                        changes={"from": admin, "to": tgt})
        return {"ok": True, "project": code, "previous": admin, "admin": tgt,
                "members": [{"name": n, "admin": n == tgt} for n in st.list_members()]}

    def rename_user(self, old, new) -> dict:
        """在用户池里给一位用户改名：所有仓库成员 + 卡片指派 + 管理员一起换。

 · 新名字没人用 → 原位改名（成员位置 / 类型不变）；
 · 新名字已经有主 → 两个用户**合并**（被改名的删掉，已有的位置 / 类型不变）；
 · 改的是我的用户名 → 设置里的 user_name 跟着换；
 · 系统管理员 / 仓库管理员不能被改成 AI Agent；
 · 返回 {"name": 最终名字, "merged": 是否合并}。
        """
        if self._scope_actor():
            self._require_pool_manager()
        old = str(old or "").strip()
        new_in = str(new or "").strip()
        pool, me, admin = self._pool_and_admin()
        renamed, merged = member_rules.rename_user(pool, old, new_in, self_name=me)
        new = member_rules.clean_member_name(new_in)
        if new == old:
            return {"name": new, "merged": False}
        target_u = member_rules.find_user(renamed, new)
        target_kind = target_u.kind if target_u else member_rules.KIND_USER
        if old == admin and target_kind != member_rules.KIND_USER:
            raise ValueError("「%s」是系统管理员，不能合并进 AI Agent 用户「%s」" % (old, new))
        if old in self._repo_admins() and target_kind != member_rules.KIND_USER:
            raise ValueError("「%s」是仓库管理员，不能合并进 AI Agent 用户「%s」" % (old, new))
        for row in self.ws.load():
            db = str(row.get("db") or "")
            if not db or not os.path.isfile(db):
                continue                  # 库文件不在：跳过，不偷偷建空库
            self._store(row["code"]).merge_member(old, new)
        if old == me:
            # 改的是我的用户名：用户名和池子一次写盘（合并进别人时用户名也换成最终的）
            kw = {"members": member_rules.to_dicts(renamed), "user_name": new}
            if old == admin:
                kw["system_admin"] = new
            self.settings.save(**kw)
        else:
            kw = {"members": member_rules.to_dicts(renamed)}
            if old == admin:
                kw["system_admin"] = new
            self.settings.save(**kw)
        # 密码记录跟用户名走：合并时已有目标密码优先
        old_rec = self.settings.password_get(old)
        new_rec = self.settings.password_get(new)
        if old_rec and not new_rec:
            self.settings.password_set(new, old_rec, clock.now())
        if old_rec:
            self.settings.password_delete(old)
        self.settings.revoke_sessions(old)
        if (not merged) or (old_rec and not new_rec):
            # 改名后的新名字 / 刚移入密码的目标：旧会话一律失效（须重新验证）
            self.settings.revoke_sessions(new)
        self._log_admin("user.rename" if not merged else "user.merge",
                        target=new, changes={"from": old, "to": new,
                                             "merged": bool(merged)})
        return {"name": new, "merged": bool(merged)}

    def reorder_members(self, project: str, names) -> list[str]:
        code = self.code_of_project(project)
        self._guard_repo_admin(code)
        st = self._store(code)
        want = [str(n).strip() for n in (names or [])]
        current = st.list_members()
        if len(want) != len(current) or set(want) != set(current):
            raise ValueError("顺序清单要正好是现有的 %d 个成员：%s"
                             % (len(current), "、".join(current)))
        st.reorder_members(want)
        self._log_admin("member.reorder", project=code, changes={"order": want})
        return st.list_members()

    # ---------- 附件 ----------
    def add_attachments(self, item_id: str, files, actor: str = "user",
                        at: str = "", project: str | None = None) -> list[dict]:
        """把上传的文件写进库旁边的 attachments/<编号>/，返回可存进事件里的元数据。

 files 每项：{"name": 文件名, "data": bytes 或 base64 字符串, "mime": 可选}
        """
        code, iid = self._resolve_project(item_id, project)
        st = self._store(code)
        existing = st.get(iid)
        if existing is not None and transfer_rules.item_is_moved_out(existing):
            raise ValueError("卡片 %s 已正式转移到 %s%s，源卡仅作只读历史，不能再添加附件"
                             % (iid, existing.moved_to_project, existing.moved_to_id))
        base = os.path.dirname(os.path.abspath(st.path))
        label = _safe_label(iid)
        folder = os.path.join(base, "attachments", label)
        os.makedirs(folder, exist_ok=True)
        seq = len(st.list_attachments(iid))
        metas: list[dict] = []
        total = 0
        # 先全部校验、算好名字，再落盘（中途出错不会留下写了一半的附件）。
        batch: list[tuple[str, bytes, str]] = []
        for f in files or ():
            name = _safe_filename(f.get("name") or "file")
            data = f.get("data")
            if isinstance(data, str):
                try:
                    data = base64.b64decode(data)
                except Exception as e:            # noqa: BLE001
                    raise ValueError("附件 %s 的 base64 解不开：%s" % (name, e))
            if not data:
                continue
            if len(data) > MAX_FILE:
                raise ValueError("附件 %s 超过 20MB，先压缩再传" % name)
            total += len(data)
            if total > MAX_TOTAL:
                raise ValueError("一次更新最多带 100MB 附件")
            batch.append((name, data, str(f.get("mime") or "")))
        # 一条更新内附件名唯一（粘贴图全叫 image.png → image-2.png…），
        # 规则在 core；UI 加入待传列表时按同一规则起名，这里是给 CLI / API 调用方兜底。
        final_names = unique_attachment_names([b[0] for b in batch])
        for (name, data, mime_in), uniq in zip(batch, final_names):
            seq += 1
            stored = "%02d_%s" % (seq, uniq)
            with open(os.path.join(folder, stored), "wb") as fh:
                fh.write(data)
            rel = "attachments/%s/%s" % (label, stored)
            mime = str(mime_in or mimetypes.guess_type(name)[0] or "")
            ext = os.path.splitext(name)[1].lower()
            is_image = mime.startswith("image/") or ext in IMAGE_EXT
            att_id = st.add_attachment(iid, uniq, rel, mime, len(data), is_image, at, actor)
            metas.append({"id": att_id, "name": uniq, "size": len(data),
                          "is_image": is_image, "mime": mime,
                          "url": self._url(code, att_id)})
        return metas

    # ---------- 跨仓库转移 ----------
    def _transfer_audit_key(self, source_code: str, source_id: str,
                            target_code: str, target_id: str) -> str:
        """跨进程确定的审计幂等键（同一源卡 -> 同一目标卡只落一条 item.transfer）。"""
        return "item.transfer:" + json.dumps(
            [str(source_code), str(source_id), str(target_code), str(target_id)],
            ensure_ascii=False, separators=(",", ":"))

    def _transfer_out_row(self, source_code: str, source_id: str,
                          target_code: str = "", target_id: str = "") -> dict | None:
        try:
            rows = self._store(source_code).list_transfers(
                item_id=source_id, direction="out")
        except Exception:                         # noqa: BLE001
            return None
        for row in rows:
            if target_code and str(row.get("other_project") or "") != str(target_code):
                continue
            if target_id and str(row.get("other_item_id") or "") != str(target_id):
                continue
            return row
        return None

    def _transfer_audit_from_row(self, source_code: str, row: dict) -> None:
        """从持久的 transfers 行补齐 item.transfer 审计（可并发 / 可重复调用）。

 唯一部分索引 admin_log(dedupe_key) 保证即使两个进程同时重试也只会落一条。
        """
        if not isinstance(row, dict):
            return
        src_code = str(source_code or "")
        src_id = str(row.get("item_id") or "")
        dst_code = str(row.get("other_project") or "")
        dst_id = str(row.get("other_item_id") or "")
        if not src_code or not src_id or not dst_code or not dst_id:
            return
        key = self._transfer_audit_key(src_code, src_id, dst_code, dst_id)
        try:
            if hasattr(self.settings, "admin_log_has_key") and \
                    self.settings.admin_log_has_key(key):
                return
        except Exception:                         # noqa: BLE001
            pass
        attachments = row.get("attachments")
        try:
            attachments = int(attachments)
        except (TypeError, ValueError):
            attachments = -1
        if attachments < 0:
            # 兼容旧 transfers 行没有附件数：以当前目标附件数为准。
            try:
                trow = self.ws_row(dst_code) or {}
                tst = self._store(str(trow.get("code") or dst_code))
                attachments = len(tst.list_attachments(dst_id))
            except Exception:                     # noqa: BLE001
                attachments = 0
        self._log_admin(
            "item.transfer", project=src_code,
            target="%s%s -> %s%s" % (src_code, src_id, dst_code, dst_id),
            changes={"source_project": src_code, "source_id": src_id,
                     "target_project": dst_code, "target_id": dst_id,
                     "attachments": int(max(0, attachments))},
            actor=str(row.get("actor") or ""),
            at=str(row.get("at") or ""),
            dedupe_key=key)

    def _transfer_ref_result(self, source_code: str, source_item, target_code: str,
                             target_id: str, at: str, actor: str, already: bool,
                             attachments: int) -> dict:
        dst_row = self.ws_row(target_code) or {}
        dst_name = str(dst_row.get("name") or target_code)
        return {
            "ok": True,
            "source_project": source_code,
            "source_id": source_item.id,
            "target_project": target_code,
            "target_id": target_id,
            "target_name": dst_name,
            "at": at or "",
            "actor": actor or "",
            "already_moved": bool(already),
            "attachments": int(attachments or 0),
            "source": {"project": source_code, "id": source_item.id},
            "target": {"project": target_code, "id": target_id, "name": dst_name},
        }

    def _transfer_finalize_attachments(self, staging: dict, final_dir: str) -> None:
        """提交前把已校验的暂存文件目录原子落位到目标附件目录（可被失败测试注入打桩）。"""
        files_dir = str((staging or {}).get("files_dir") or "")
        if not files_dir or not os.path.isdir(files_dir):
            raise ValueError("附件暂存目录不见了：%s" % (files_dir or "（空）"))
        for e in (staging or {}).get("entries") or []:
            fp = os.path.join(files_dir, e["staged_name"])
            try:
                with open(fp, "rb") as f:
                    data = f.read()
            except OSError as exc:
                raise ValueError("附件暂存文件读不出：%s（%s）" % (e["staged_name"], exc))
            if len(data) != int(e["size"]) or hashlib.sha256(data).hexdigest() != e["sha256"]:
                raise ValueError("附件暂存文件校验失败：%s" % e["staged_name"])
        if os.path.exists(final_dir):
            raise ValueError("目标附件目录已存在，拒绝覆盖：%s" % final_dir)
        os.rename(files_dir, final_dir)

    def _transfer_txn_once(self, *, src_code: str, dst_code: str, src_db: str,
                           dst_db: str, src_item_id: str, state: dict, staging,
                           token: str, actor: str, pool, sys_admin: str) -> dict:
        now = clock.now()
        dst_base = os.path.dirname(os.path.abspath(dst_db))
        final_dir = ""
        finalized = False
        retained_target_diags: list[str] = []
        try:
            with _xfer_dual_txn(src_db, dst_db) as (con, sp, dp):
                now_state = _xfer_con_source_state(con, sp, src_item_id)
                if now_state is None:
                    raise KeyError("源仓库里找不到条目 %s" % src_item_id)
                if now_state["fingerprint"] != state["fingerprint"]:
                    raise ValueError("源卡在转移准备期间发生了变化，请重试转移")
                src_item = now_state["item"]
                if transfer_rules.item_is_moved_out(src_item):
                    raise ValueError("卡片 %s 已正式转移，不能再次转移" % src_item.id)

                src_members = [r["name"] for r in con.execute(
                    "SELECT name FROM %s.members ORDER BY pos, name" % sp)]
                dst_members = [r["name"] for r in con.execute(
                    "SELECT name FROM %s.members ORDER BY pos, name" % dp)]

                def _admin(prefix: str) -> str:
                    row = con.execute("SELECT v FROM %s.meta WHERE k='admin'" % prefix).fetchone()
                    return str(row["v"] or "").strip() if row else ""

                src_admin, dst_admin = _admin(sp), _admin(dp)
                dst_types = [r["name"] for r in con.execute(
                    "SELECT name FROM %s.types ORDER BY pos, name" % dp)]
                dst_tags = [r["name"] for r in con.execute(
                    "SELECT name FROM %s.tags ORDER BY pos, name" % dp)]
                max_src = int(con.execute(
                    "SELECT COALESCE(MAX(seq),0) AS m FROM %s.items" % sp).fetchone()["m"] or 0)
                src_events = [
                    Event(at=r["at"], kind=r["kind"], actor=r["actor"],
                          payload=json.loads(r["payload"] or "{}"),
                          origin_project=(r["origin_project"] or ""),
                          origin_item_id=(r["origin_item_id"] or ""))
                    for r in now_state["event_rows"]]
                transfer_rules.check_transfer_authorized(
                    actor=actor, pool=pool, system_admin=sys_admin,
                    source_code=src_code, target_code=dst_code,
                    source_members=src_members, source_admin=src_admin,
                    target_members=dst_members, target_admin=dst_admin,
                    item=src_item, source_events=src_events,
                    source_max_seq=max_src)
                transfer_rules.check_target_compatible(
                    src_item, target_members=dst_members,
                    target_types=dst_types, target_tags=dst_tags)

                entries = list((staging or {}).get("entries") or [])
                new_seq = int(con.execute(
                    "SELECT COALESCE(MAX(seq),0) AS m FROM %s.items" % dp).fetchone()["m"] or 0) + 1
                while True:
                    new_id = format_item_id(new_seq)
                    if con.execute("SELECT 1 FROM %s.items WHERE id=?" % dp,
                                   (new_id,)).fetchone():
                        new_seq += 1
                        continue
                    new_label = _safe_label(new_id)
                    final_dir = os.path.join(dst_base, "attachments", new_label)
                    if not entries or not os.path.lexists(final_dir):
                        break
                    orphan_diags: list[str] = []
                    if os.path.isdir(final_dir) and _xfer_recover_orphan_dir(
                            final_dir, src_code, src_item_id, dst_code,
                            diagnostics=orphan_diags):
                        break
                    # 无句柄绑定处置能力的平台不能安全清理旧目录；只读确认这是同一笔
                    # 未提交转移留下的自有目录后，保留它并跳过该编号，换下一个安全位置。
                    inspect_diags: list[str] = []
                    retained_unsupported = (
                        not _xfer_bound_delete_supported()
                        or any("unsupported_platform" in d for d in orphan_diags))
                    if retained_unsupported and _xfer_inspect_orphan_dir(
                            final_dir, src_code, src_item_id, dst_code,
                            diagnostics=inspect_diags):
                        retained_target_diags.extend(orphan_diags)
                        _xfer_note(
                            retained_target_diags, "preserved_target_dir",
                            "目标附件目录已保留并跳过编号 %s：%s" % (new_id, final_dir))
                        new_seq += 1
                        continue
                    why = orphan_diags + inspect_diags
                    reason = "；".join(why) if why else (
                        "目录不是可确认的普通目录" if not os.path.isdir(final_dir)
                        else "目录不是可确认的空壳")
                    raise ValueError(
                        "目标附件目录已存在，拒绝覆盖：%s（%s）"
                        % (final_dir, reason))

                target_item = transfer_rules.target_item_from_source(
                    src_item, new_id=new_id, target_project=dst_code, now=now, actor=actor)
                trow = SqliteStore._row(target_item, new_seq)
                cols = list(trow.keys())
                con.execute(
                    "INSERT INTO %s.items (%s) VALUES (%s)"
                    % (dp, ",".join(cols), ",".join("?" * len(cols))),
                    [trow[k] for k in cols])

                att_map: dict[int, dict] = {}
                for e in entries:
                    rel = "attachments/%s/%s" % (new_label, e["staged_name"])
                    cur = con.execute(
                        "INSERT INTO %s.attachments (item_id,name,rel_path,mime,size,"
                        "is_image,added_at,added_by) VALUES (?,?,?,?,?,?,?,?)" % dp,
                        (new_id, e["name"], rel, e["mime"], int(e["size"]),
                         1 if e["is_image"] else 0, e["added_at"], e["added_by"]))
                    aid = int(cur.lastrowid)
                    att_map[int(e["old_id"])] = {
                        "id": aid, "url": self._url(dst_code, aid), "name": e["name"]}

                for r in now_state["event_rows"]:
                    payload = transfer_rules.remap_attachments(
                        json.loads(r["payload"] or "{}"), att_map)
                    origin_p = r["origin_project"] or src_code
                    origin_i = r["origin_item_id"] or src_item_id
                    con.execute(
                        "INSERT INTO %s.events (item_id, at, kind, actor, payload,"
                        " origin_project, origin_item_id) VALUES (?,?,?,?,?,?,?)" % dp,
                        (new_id, r["at"], r["kind"], r["actor"],
                         json.dumps(payload, ensure_ascii=False), origin_p, origin_i))
                in_payload = transfer_rules.transfer_event_payload(
                    direction="in", source_code=src_code, source_id=src_item_id,
                    target_code=dst_code, target_id=new_id)
                con.execute(
                    "INSERT INTO %s.events (item_id, at, kind, actor, payload,"
                    " origin_project, origin_item_id) VALUES (?,?,?,?,?,?,?)" % dp,
                    (new_id, now, transfer_rules.TRANSFER_EVENT_KIND, actor,
                     json.dumps(in_payload, ensure_ascii=False), "", ""))

                cur = con.execute(
                    "UPDATE %s.items SET moved_to_project=?, moved_to_id=?, moved_at=?,"
                    " moved_by=? WHERE id=? AND COALESCE(moved_to_project,'')=''"
                    " AND COALESCE(moved_to_id,'')=''" % sp,
                    (dst_code, new_id, now, actor, src_item_id))
                if cur.rowcount != 1:
                    raise ValueError("源卡状态已变化，不能转移，请刷新后重试")
                out_payload = transfer_rules.transfer_event_payload(
                    direction="out", source_code=src_code, source_id=src_item_id,
                    target_code=dst_code, target_id=new_id)
                con.execute(
                    "INSERT INTO %s.events (item_id, at, kind, actor, payload,"
                    " origin_project, origin_item_id) VALUES (?,?,?,?,?,?,?)" % sp,
                    (src_item_id, now, transfer_rules.TRANSFER_EVENT_KIND, actor,
                     json.dumps(out_payload, ensure_ascii=False), "", ""))
                for prefix, local_id, direction, other_p, other_i in (
                        (sp, src_item_id, "out", dst_code, new_id),
                        (dp, new_id, "in", src_code, src_item_id)):
                    con.execute(
                        "INSERT INTO %s.transfers (item_id,direction,other_project,"
                        "other_item_id,actor,at,attachments) VALUES (?,?,?,?,?,?,?)" % prefix,
                        (local_id, direction, other_p, other_i, actor, now,
                         len(entries)))

                if entries:
                    os.makedirs(os.path.dirname(final_dir), exist_ok=True)
                    self._transfer_finalize_attachments(staging, final_dir)
                    finalized = True
                result = self._transfer_ref_result(
                    src_code, src_item, dst_code, new_id, now, actor, False, len(entries))
        except Exception as exc:
            if finalized and final_dir:
                cleanup_diags: list[str] = []
                _xfer_cleanup_final_dir(final_dir, token, diagnostics=cleanup_diags)
                if cleanup_diags:
                    _xfer_attach_note(exc, cleanup_diags)
            raise
        marker_diags: list[str] = []
        if finalized and final_dir:
            _xfer_remove_final_marker(
                final_dir, token, expected_marker=(staging or {}).get("marker"),
                diagnostics=marker_diags)
        result_notes = list(retained_target_diags) + list(marker_diags)
        if result_notes:
            result = dict(result)
            result["cleanup_diagnostics"] = (
                list(result.get("cleanup_diagnostics") or []) + result_notes)
        return result

    def transfer_item(self, item_id: str, target_project: str,
                      project: str | None = None, actor: str | None = None) -> dict:
        """正式转移一张卡片到目标仓库：保留源旧号 / 原历史 / 原附件链接。

 源、目标双库在同一个 SQLite 事务里提交；附件先复制到目标暂存目录并校验，
 事务内落位后提交；任何失败回滚并清理本次新文件。同一操作者重复提交到同一
 目标时幂等返回已有结果。
        """
        self.ensure_current()
        scope = self._scope_actor()
        explicit = str(actor or "").strip()
        if scope and explicit and explicit != scope:
            raise perm_rules.AccessDenied(
                "当前身份作用域是「%s」，不能以「%s」转移卡片" % (scope, explicit))
        who = explicit or str(scope or "").strip()
        if not who:
            raise perm_rules.LoginRequired("请先登录后再转移卡片")
        pool, _me, sys_admin = self._pool_and_admin()
        perm_rules.require_identity(pool, who)

        iid = norm_item_id(item_id)
        target_token = str(target_project or "").strip()
        if not target_token:
            raise ValueError("缺目标仓库（CLI --to / HTTP target）")
        if project:
            src_row = self.ws_row(project)
            if not src_row:
                raise KeyError("没有登记过项目 %s" % project)
        else:
            # 旧式无项目解析：与 show / get 等统一走当前身份的已授权仓库集合，
            # 不再扫全量清单（否则同号卡在不可见仓库会造成误判歧义 / 选错源）。
            src_row, _iid = self._resolve_visible_item_row(iid, who)
        src_code = str(src_row["code"])
        dst_row = self.ws_row(target_token)
        if not dst_row:
            raise KeyError("没有登记过目标项目 %s" % target_token)
        dst_code = str(dst_row["code"])
        if dst_code == src_code:
            raise ValueError("不能把卡片转移到同一个仓库（%s）" % src_code)

        src_db = os.path.abspath(str(src_row.get("db") or ""))
        dst_db = os.path.abspath(str(dst_row.get("db") or ""))
        if not os.path.isfile(src_db):
            raise KeyError("源仓库库文件不存在：%s" % src_db)
        if not os.path.isfile(dst_db):
            raise KeyError("目标仓库库文件不存在：%s" % dst_db)
        if os.path.normcase(src_db) == os.path.normcase(dst_db):
            raise ValueError("源仓库和目标仓库指向同一个库文件，不能转移")

        src_st = self._store(src_code)
        dst_st = self._store(dst_code)           # 打开即跑迁移：确保新列 / transfers 表就绪
        src_item = src_st.get(iid)
        if src_item is None:
            raise KeyError("项目 %s 里找不到条目 %s" % (src_code, iid))

        if transfer_rules.item_is_moved_out(src_item):
            # 幂等返回 / 已转出报错之前，必须按**当下**成员关系重新鉴权
            # （源仓 + 实际目标仓）；任何一方已无权访问都拒绝，且不泄漏目标元数据。
            moved_to = str(src_item.moved_to_project or "").strip()
            if not self._actor_can_view_project(who, src_code):
                raise perm_rules.AccessDenied(
                    "当前身份已无权访问该转移记录的源仓库或目标仓库，不能重试转移")
            trow = self.ws_row(moved_to) if moved_to else None
            if (not trow
                    or not self._actor_can_view_project(who, str(trow.get("code") or ""))
                    or not self._can_see_transfer_target(src_item, who)):
                raise perm_rules.AccessDenied(
                    "当前身份已无权访问该转移记录的源仓库或目标仓库，不能重试转移")
            actual_code = str(trow.get("code") or moved_to)
            actual_db = os.path.abspath(str(trow.get("db") or ""))
            if actual_db:
                _xfer_reclaim_stale_staging(
                    os.path.join(os.path.dirname(actual_db), _TRANSFER_STAGING),
                    source_code=src_code, source_item_id=iid, target_code=actual_code)
            row = self._transfer_out_row(
                src_code, iid, actual_code, str(src_item.moved_to_id or ""))
            if row is None:
                row = {"item_id": iid, "direction": "out", "other_project": actual_code,
                       "other_item_id": str(src_item.moved_to_id or ""),
                       "actor": src_item.moved_by or who, "at": src_item.moved_at or "",
                       "attachments": -1}
            self._transfer_audit_from_row(src_code, row)
            same_target = actual_code.casefold() == dst_code.casefold()
            if same_target and str(src_item.moved_by or "").strip() == who:
                tst = self._store(actual_code)
                target_item = tst.get(src_item.moved_to_id)
                if target_item is not None:
                    att_count = row.get("attachments")
                    try:
                        att_count = int(att_count)
                    except (TypeError, ValueError):
                        att_count = -1
                    if att_count < 0:
                        att_count = len(tst.list_attachments(target_item.id))
                    return self._transfer_ref_result(
                        src_code, src_item, actual_code, src_item.moved_to_id,
                        src_item.moved_at, src_item.moved_by or who, True,
                        att_count)
            raise ValueError(
                "卡片 %s 已正式转移到 %s%s，源卡仅作只读历史，不能再次转移"
                % (src_item.id, actual_code, src_item.moved_to_id or "?"))

        # 先在事务外做一次只读预检：无权限 / 不兼容时绝不先把源附件复制到目标暂存目录；
        # 真正的授权与兼容性判定仍会在下面的双库写事务里按最新状态再查一遍。
        src_events = src_st.events(iid)
        dst_members_pre = dst_st.list_members()
        transfer_rules.check_transfer_authorized(
            actor=who, pool=pool, system_admin=sys_admin,
            source_code=src_code, target_code=dst_code,
            source_members=src_st.list_members(), source_admin=src_st.get_admin(),
            target_members=dst_members_pre, target_admin=dst_st.get_admin(),
            item=src_item, source_events=src_events,
            source_max_seq=src_st.max_seq())
        transfer_rules.check_target_compatible(
            src_item, target_members=dst_members_pre,
            target_types=dst_st.list_types(), target_tags=dst_st.list_tags())

        state = _xfer_source_state(src_db, iid)
        if state is None:
            raise KeyError("项目 %s 里找不到条目 %s" % (src_code, iid))
        src_item = state["item"]
        # 提交前硬退出留下的旧暂存：只回收能证明属于同一笔中断转移且非活跃的目录；
        # 无关文件 / marker 不匹配 / 仍被活进程锁住的目录一律保全。
        _xfer_reclaim_stale_staging(
            os.path.join(os.path.dirname(dst_db), _TRANSFER_STAGING),
            source_code=src_code, source_item_id=iid, target_code=dst_code)
        token = os.urandom(8).hex()
        staging = _xfer_stage_attachments(
            src_db, iid, dst_db, src_code, dst_code, state["att_rows"], token)
        attempt = 0
        while True:
            try:
                # 若上在附件 rename 落位后、提交前失败并已清理目标目录，暂存文件目录
                # 已被移走 → 重试前按同一源状态重新暂存（新 token），避免重试时文件不见。
                if state["att_rows"] and (
                        not staging or not os.path.isdir(str(staging.get("files_dir") or ""))):
                    _xfer_cleanup_staging(staging)
                    token = os.urandom(8).hex()
                    staging = _xfer_stage_attachments(
                        src_db, iid, dst_db, src_code, dst_code, state["att_rows"], token)
                result = self._transfer_txn_once(
                    src_code=src_code, dst_code=dst_code, src_db=src_db, dst_db=dst_db,
                    src_item_id=iid, state=state, staging=staging, token=token,
                    actor=who, pool=pool, sys_admin=sys_admin)
                break
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if ("locked" in msg or "busy" in msg) and attempt < 2:
                    attempt += 1
                    time.sleep(0.05 * attempt)
                    continue
                cleanup_diags: list[str] = []
                _xfer_cleanup_staging(staging, diagnostics=cleanup_diags)
                if cleanup_diags:
                    _xfer_attach_note(exc, cleanup_diags)
                raise
            except Exception as exc:
                cleanup_diags = []
                _xfer_cleanup_staging(staging, diagnostics=cleanup_diags)
                if cleanup_diags:
                    _xfer_attach_note(exc, cleanup_diags)
                raise
        cleanup_diags = []
        _xfer_cleanup_staging(staging, diagnostics=cleanup_diags)
        if cleanup_diags:
            result = dict(result)
            existing = list(result.get("cleanup_diagnostics") or [])
            result["cleanup_diagnostics"] = existing + list(cleanup_diags)
        # 审计从已提交的 transfers 行重建，并按唯一 dedupe_key 幂等落库：
        # 进程若在上次「双库已提交、审计未写」处硬退出，重试或并发重试都只会补齐一条。
        audit_row = self._transfer_out_row(
            src_code, iid, dst_code, str(result.get("target_id") or ""))
        if audit_row is None:
            audit_row = {"item_id": iid, "direction": "out", "other_project": dst_code,
                         "other_item_id": str(result.get("target_id") or ""),
                         "actor": who, "at": str(result.get("at") or ""),
                         "attachments": int(result.get("attachments") or 0)}
        self._transfer_audit_from_row(src_code, audit_row)
        return result

    def transfer_info(self, item: Item, project: str | None = None,
                      actor: str | None = None) -> dict:
        """给 API / UI 的转移状态与可选目标（只读，不暴露无权目标）。"""
        self.ensure_current()
        scope = self._scope_actor()
        who = str(actor or scope or "").strip()
        src_code = str(item.project or "").strip()
        if project:
            row = self.ws_row(project)
            if row:
                src_code = str(row["code"])

        def _ref(code: str, item_id: str) -> dict:
            row = self.ws_row(code) if code else None
            return {"project": code, "id": item_id,
                    "name": str((row or {}).get("name") or code)}

        is_out = transfer_rules.item_is_moved_out(item)
        is_in = transfer_rules.item_is_moved_in(item)
        target_vis = self._can_see_transfer_target(item, who) if is_out else False
        origin_vis = self._can_see_transfer_origin(item, who) if is_in else False
        ref_project = transfer_rules.reference_project(item)
        if is_in and not origin_vis:
            ref_project = ""
        info = {"moved_to": None, "moved_from": None,
                "moved_out": bool(is_out), "moved_out_visible": bool(target_vis),
                "moved_in": bool(is_in), "moved_in_visible": bool(origin_vis),
                "reference_project": ref_project,
                "can_transfer": False, "reason": "", "targets": []}
        if is_out and target_vis:
            info["moved_to"] = dict(_ref(item.moved_to_project, item.moved_to_id),
                                    at=item.moved_at, by=item.moved_by)
        if is_in and origin_vis:
            info["moved_from"] = dict(_ref(item.moved_from_project, item.moved_from_id),
                                      at=item.moved_at, by=item.moved_by)
        if is_out:
            info["reason"] = ("已正式转移，源卡仅作只读历史" if target_vis
                              else "已正式转出，源卡仅作只读历史")
            return info
        if not who:
            info["reason"] = "请先登录"
            return info
        pool, _me, sys_admin = self._pool_and_admin()
        if perm_rules.actor_kind(pool, who) is None:
            info["reason"] = "不在用户池里"
            return info
        try:
            src_st = self._store(src_code)
            src_members = src_st.list_members()
            src_admin = src_st.get_admin()
            src_events = src_st.events(item.id)
            src_max = src_st.max_seq()
        except Exception as exc:                  # noqa: BLE001
            info["reason"] = str(exc)
            return info
        first_reason = ""
        # 普通用户 / AI 只看自己所属仓库：无权仓库既不出现在 targets，也不把它的名字带进 reason。
        visible_codes = {str(r.get("code") or "") for r in self.visible_rows(who)}
        for row in self.ws.load():
            tcode = str(row.get("code") or "")
            if not tcode or tcode == src_code or tcode not in visible_codes:
                continue
            dbp = str(row.get("db") or "")
            if not dbp or not os.path.isfile(dbp):
                continue
            try:
                tst = self._store(tcode)
                tm = tst.list_members()
                ta = tst.get_admin()
                tt = tst.list_types()
                tg = tst.list_tags()
                transfer_rules.check_transfer_authorized(
                    actor=who, pool=pool, system_admin=sys_admin,
                    source_code=src_code, target_code=tcode,
                    source_members=src_members, source_admin=src_admin,
                    target_members=tm, target_admin=ta,
                    item=item, source_events=src_events, source_max_seq=src_max)
                transfer_rules.check_target_compatible(
                    item, target_members=tm, target_types=tt, target_tags=tg)
            except (perm_rules.AccessDenied, ValueError) as exc:
                if not first_reason:
                    first_reason = str(exc.args[0] if exc.args else exc)
                continue
            except Exception as exc:              # noqa: BLE001
                if not first_reason:
                    first_reason = str(exc)
                continue
            info["targets"].append({"code": tcode, "name": str(row.get("name") or tcode)})
        info["can_transfer"] = bool(info["targets"])
        if not info["targets"]:
            info["reason"] = first_reason or "没有可转移的目标仓库（需要是目标仓库成员，且负责人 / 类型 / 标签兼容）"
        return info

    def list_attachments(self, item_id: str, project: str | None = None) -> list[dict]:
        code, iid = self._resolve_project(item_id, project)
        out = []
        for a in self._store(code).list_attachments(iid):
            a.pop("rel_path", None)
            a["url"] = self._url(code, a["id"])
            out.append(a)
        return out

    def attachments_for_items(self, items) -> dict[tuple[str, str], list[dict]]:
        """总览用：一次取回一批条目的附件，按项目分组各发一条 SQL。

/api/board 原来对每条调一次 list_attachments —
 每次 new 一个 sqlite 连接（≈3ms），96 条实测 308ms；改成按项目一次查完，
 同一个库 96 条约 3ms。返回 {(project_code, item_id): [附件...]}。
        """
        by_proj: dict[str, list[str]] = {}
        for it in items:
            by_proj.setdefault(it.project, []).append(it.id)
        out: dict[tuple[str, str], list[dict]] = {}
        for code, ids in by_proj.items():
            if self._scope_actor():
                self._require_member(code, self._scope_actor())
            got = self._store(code).attachments_for_items(ids)
            for iid, alist in got.items():
                for a in alist:
                    a.pop("rel_path", None)
                    a["url"] = self._url(code, a["id"])
                out[(code, iid)] = alist
        return out

    def attachment_path(self, project: str, att_id: int) -> str:
        """附件真身的绝对路径；路径越界或文件不存在都拒绝（给「打开所在文件夹」用）。"""
        code = self.code_of_project(project)
        self._guard_repo_read(code)
        st = self._store(code)
        att = st.get_attachment(int(att_id))
        if not att:
            raise KeyError("找不到附件 %s" % att_id)
        base = os.path.dirname(os.path.abspath(st.path))
        path = os.path.abspath(os.path.join(base, att["rel_path"]))
        if not path.startswith(base + os.sep) or not os.path.isfile(path):
            raise KeyError("附件文件不见了：%s" % att["rel_path"])
        return path

    def read_attachment(self, project: str, att_id: int) -> tuple[bytes, str, str]:
        """(字节, mime, 文件名)。路径越界直接拒绝。"""
        code = self.code_of_project(project)
        self._guard_repo_read(code)
        st = self._store(code)
        att = st.get_attachment(int(att_id))
        if not att:
            raise KeyError("找不到附件 %s" % att_id)
        path = self.attachment_path(project, att_id)
        with open(path, "rb") as f:
            data = f.read()
        return data, (att["mime"] or "application/octet-stream"), att["name"]

    @staticmethod
    def _url(code: str, att_id: int) -> str:
        from urllib.parse import quote
        return "/api/file?p=%s&id=%d" % (quote(code), int(att_id))

    # ---------- 项目清单（以 workspaces.json 为准）----------
    def add_project(self, p: Project, db_path: str | None = None,
                    creator: str = "", parent: str | None = None) -> str:
        """新建项目 = 建一个独立库文件 + 登记，返回库文件绝对路径。

创建人任仓库管理员并自动成为成员；AI Agent 不能新建仓库。
不传旧式 db_path 时，仓库名 = 文件夹名，
 建在 <父目录>/<仓库名>/issues.db；父目录默认软件目录下 REPOSITORY（可用 parent 覆盖）。
        """
        if self.ws.get(p.code):
            raise ValueError("项目 %s 已存在" % p.code)
        actor = str(creator or self._scope_actor() or self.settings.user_name() or "").strip()
        pool, _me, _admin = self._pool_and_admin()
        if self._scope_actor():
            who = perm_rules.require_identity(pool, self._scope_actor())
            if perm_rules.is_agent(pool, who):
                raise perm_rules.AccessDenied("AI Agent 不能新建仓库（创建人会成为仓库管理员）")
        elif actor:
            try:
                actor = member_rules.clean_member_name(actor)
            except ValueError:
                actor = ""
        legacy = bool(db_path)
        if legacy:
            # 旧用法（兼容）：显式目录 / 库文件路径原样使用
            db = self._resolve_db_target(db_path)
            folder = os.path.dirname(os.path.abspath(db))
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError as e:
                raise ValueError("无法创建仓库目录（没有写入权限或路径不可用）：%s（%s）"
                                 % (folder, e))
            try:
                SqliteStore(db)                     # 建库建表（构造里就跑 SCHEMA）
            except Exception as e:                  # noqa: BLE001
                raise ValueError("无法创建台账库文件（目录不可写或路径不可用）：%s（%s）"
                                 % (db, e))
            self.ws.add(p.code, p.name or p.code, db, alias=p.alias, repo=p.repo_path)
        else:
            parent_dir, folder = self._repo_folder_target(p.name, parent)
            db = os.path.join(folder, "issues.db")
            missing = []
            cur = parent_dir
            while cur and not os.path.exists(cur):
                missing.append(cur)
                nxt = os.path.dirname(cur)
                if nxt == cur:
                    break
                cur = nxt
            try:
                os.makedirs(parent_dir, exist_ok=True)
                os.makedirs(folder, exist_ok=False)
            except FileExistsError:
                raise ValueError("仓库文件夹已存在，不能覆盖：%s" % folder)
            except OSError as e:
                self._cleanup_new_repo_folder(folder, missing)
                raise ValueError("无法创建仓库文件夹（没有写入权限或路径不可用）：%s（%s）"
                                 % (folder, e))
            try:
                SqliteStore(db)                     # 建库建表
                self.ws.add(p.code, p.name or p.code, db, alias=p.alias, repo=p.repo_path)
            except ValueError:
                self._cleanup_new_repo_folder(folder, missing)
                raise
            except Exception as e:                  # noqa: BLE001
                self._cleanup_new_repo_folder(folder, missing)
                if isinstance(e, OSError) or "sqlite" in type(e).__module__.lower():
                    raise ValueError("无法在仓库文件夹里创建库文件（不可写或路径不可用）：%s（%s）"
                                     % (db, e))
                raise
        self.forget(p.code)
        self._set_creator_admin(p.code, actor)
        self._log_admin("project.add", project=p.code, target=p.name or p.code,
                        changes={"db": os.path.abspath(db), "creator": actor}, actor=actor)
        return os.path.abspath(db)

    @staticmethod
    def _repo_folder_target(name: str, parent: str | None = None) -> tuple[str, str]:
        """校验仓库名 / 父目录 / 重名，返回 (父目录绝对路径, 仓库文件夹绝对路径)。"""
        pname = str(name or "").strip()
        problem = repo_name_problem(pname)
        if problem:
            raise ValueError(problem)
        raw = str(parent or "").strip()
        parent_dir = (os.path.abspath(os.path.expanduser(raw)) if raw
                      else os.path.abspath(default_repo_parent()))
        if os.path.exists(parent_dir) and not os.path.isdir(parent_dir):
            raise ValueError("仓库保存位置不可用（这是一个文件，不是文件夹）：%s" % parent_dir)
        folder = os.path.abspath(os.path.join(parent_dir, pname))
        # 用 normpath 而不是手剥尾分隔符：盘符根（C:\ / D:\）的尾分隔符必须保留，
        # 否则 "d:" ≠ "d:\" 会把合法的根目录父路径误判成越界。
        pnorm = os.path.normcase(os.path.normpath(parent_dir))
        fnorm = os.path.normcase(os.path.normpath(folder))
        if os.path.dirname(fnorm) != pnorm or os.path.basename(fnorm) != os.path.normcase(pname):
            raise ValueError("仓库文件夹名必须与仓库名完全一致，且正好位于所选父目录下：%s" % pname)
        if os.path.lexists(folder):
            if os.path.isdir(folder) and os.path.isfile(os.path.join(folder, "issues.db")):
                raise ValueError("仓库文件夹已存在且已有台账库：%s（要使用已有库请用「导入已有仓库」）"
                                 % folder)
            raise ValueError("目标位置已被占用，不能创建仓库文件夹：%s" % folder)
        return parent_dir, folder

    @staticmethod
    def _cleanup_new_repo_folder(folder: str, missing_parents: list[str]) -> None:
        """新建失败时不留半截文件夹 / 库文件（只清理本次新建的目录）。"""
        try:
            shutil.rmtree(folder, ignore_errors=True)
        except Exception:                          # noqa: BLE001
            pass
        for d in missing_parents:
            try:
                os.rmdir(d)
            except OSError:
                pass

    def _set_creator_admin(self, code: str, creator: str) -> None:
        """新建仓库的创建人 = 管理员 + 成员；没创建人（旧直接调用）就不加。"""
        name = str(creator or "").strip()
        if not name:
            return
        try:
            name = member_rules.clean_member_name(name)
        except ValueError:
            return
        pool, _me, _admin = self._pool_and_admin()
        if not perm_rules.is_regular(pool, name):
            return                              # AI / 不在池里：不能当管理员
        st = self._store(code)
        st.add_member(name, at=clock.now())
        st.set_admin(name)

    def _add_default_member(self, code: str) -> None:
        self._set_creator_admin(code, str(self.settings.user_name() or "").strip())

    @staticmethod
    def _resolve_db_target(db_path: str) -> str:
        """`--db` / `db` 参数 → 真正的库文件路径。

 · 已存在的目录 → 目录/issues.db
 · 已存在的文件 → 原样当库文件（老用法）
 · 不存在且无扩展名 → 当目录：先建目录，再在里面建 issues.db
 · 不存在但有扩展名 → 当库文件（父目录不存在会补建）
        """
        path = os.path.abspath(os.path.expanduser(str(db_path).strip()))
        if os.path.isdir(path):
            return os.path.join(path, "issues.db")
        if os.path.exists(path):
            return path
        if not os.path.splitext(path)[1]:
            return os.path.join(path, "issues.db")
        return path

    def get_project(self, code: str) -> Project | None:
        r = self.ws_row(code)
        if not r:
            return None
        if self._scope_actor() and not any(
                x["code"] == r["code"] for x in self.visible_project_rows()):
            return None
        return Project(code=r["code"], name=r["name"], alias=r["alias"],
                       repo_path=r.get("repo", ""))

    def list_projects(self) -> list[Project]:
        rows = self.visible_project_rows()
        out = []
        for r in rows:
            out.append(Project(code=r["code"], name=r["name"], alias=r["alias"],
                               repo_path=r.get("repo", "")))
        return out

    def rename_project(self, code: str, name: str) -> None:
        row = self.ws_row(code)
        if not row:
            raise KeyError("没有登记过项目 %s" % code)
        if self._scope_actor():
            self._require_admin(row["code"], self._scope_actor())
        old_name = str(row.get("name") or "")
        new_name = str(name or "").strip()
        if new_name == old_name:
            return
        hit = self.ws.update(row["code"], name=new_name)
        saved_name = str((hit or {}).get("name")
                         or (self.ws_row(row["code"]) or {}).get("name") or new_name)
        if saved_name != old_name:
            self._log_admin("repo.rename", project=row["code"], target=saved_name,
                            changes={"from": old_name, "to": saved_name})

    def set_project(self, code: str, **kw) -> dict | None:
        row = self.ws_row(code)
        if not row:
            return None
        if self._scope_actor():
            self._require_admin(row["code"], self._scope_actor())
        old = {k: row.get(k, "") for k in kw}
        hit = self.ws.update(row["code"], **kw)
        self.forget(row["code"])
        changed = {k: {"from": old.get(k, ""), "to": kw[k]}
                   for k in kw if str(old.get(k, "")) != str(kw[k])}
        if changed:
            self._log_admin("repo.update", project=row["code"],
                            target=row.get("name") or row["code"], changes=changed)
        return hit

    def remove_project(self, code: str) -> bool:
        """只从清单里摘掉，不动用户磁盘上的库文件（数据是用户的，删文件得他自己动手）。

 如果项目链接过 AGENTS.md，移除时把自动注入的那段说明删掉。
仅仓库管理员可移除链接。
        """
        row = self.ws_row(code)
        if not row:
            return False
        if self._scope_actor():
            self._require_admin(row["code"], self._scope_actor())
        agents = str(row.get("agents_md") or "")
        if agents:
            try:
                ledger_inject.remove(agents)
            except OSError:
                pass                              # 注入文件坏了也不能挡住移除项目
        self.ws.remove(row["code"])
        self.forget(row["code"])
        self._log_admin("repo.remove", project=row["code"],
                        target=row.get("name") or row["code"],
                        changes={"db": row.get("db", "")})
        return True

    # ---------- AGENTS.md 自动注入----------
    def _sync_agents(self, code: str) -> None:
        """类型 / 标签变动后，用当前模板原位重写已链接的 AGENTS.md 注入块。

 没链接、或块已被手工删掉的不动；块外内容一个字不改。写失败不挡住清单操作。
按设置里的界面语言渲染三语默认模板 / 清单。
        """
        row = self.ws_row(code)
        if not row:
            return
        agents = str(row.get("agents_md") or "")
        if not agents:
            return
        try:
            if not ledger_inject.has_block(agents):
                return
            prefs = self.settings.load() or {}
            ledger_inject.inject(
                agents, row["code"], row.get("db", ""),
                template=prefs.get("ledger_template") or "",
                owner=prefs.get("user_name") or "",
                types=self.list_types(row["code"]), tags=self.list_tags(row["code"]),
                locale=prefs.get("locale") or "zh-CN")
        except (OSError, ValueError):
            pass

    def link_agents(self, project: str, repo: str = "", agents_md: str = "",
                    template: str = "", owner: str = "", locale: str = "zh-CN") -> dict:
        """链接项目仓库的 AGENTS.md 并注入迭代说明；agents_md 空 = 解除链接（不注入）。

 template：注入模板；空 = 内置默认（按 locale）。
 owner：汇报对象。
 locale：界面语言。
        """
        row = self.ws_row(project)
        if not row:
            raise KeyError("没有登记过项目 %s" % project)
        self._guard_repo_admin(row["code"])
        repo = str(repo or "").strip()
        path = str(agents_md or "").strip()
        if not path and repo:
            path = os.path.join(repo, "AGENTS.md")
        if path:
            ledger_inject.inject(path, row["code"], row.get("db", ""),
                                 template=template, owner=owner,
                                 types=self.list_types(row["code"]),
                                 tags=self.list_tags(row["code"]), locale=locale)
        else:
            old = str(row.get("agents_md") or "")
            if old:
                ledger_inject.remove(old)
        hit = self.ws.update(row["code"], repo=repo, agents_md=path) or {}
        self._log_admin("repo.link_agents" if path else "repo.unlink_agents",
                        project=row["code"], target=path or str(row.get("agents_md") or ""),
                        changes={"repo": repo, "agents_md": path})
        return {"repo": hit.get("repo", ""), "agents_md": hit.get("agents_md", ""),
                "injected": bool(path)}

    def sync_agents_locale(self, target_locale: str, only_code: str = "") -> dict:
        """切语言后把已链接且由软件管理的默认注入块同步到 target_locale。

 只用内置默认模板的项目参与；存了自定义模板时整项跳过（不重置 / 不改写手写模板，
 连历史默认块也不动）。每个块只在确认是自动生成时替换标记之间内容，失败保留原文并逐项报原因；
 不挡住语言保存。返回 {locale, skipped_custom, checked, updated, failed}。
        """
        try:
            prefs = self.settings.load() or {}
        except Exception:                          # noqa: BLE001
            prefs = {}
        locale = str(target_locale or "zh-CN")
        custom_active = bool(str(prefs.get("ledger_template") or "").strip())
        owner = prefs.get("user_name") or ""
        rows = self.ws.load()
        actor = self._scope_actor()
        if actor:
            # 只同步当前身份有管理权的仓库（非成员仓库不动）
            allowed = []
            for r in rows:
                try:
                    self._require_admin(r["code"], actor)
                    allowed.append(r)
                except Exception:                  # noqa: BLE001
                    continue
            rows = allowed
        if only_code:
            rows = [r for r in rows if str(r.get("code") or "") == only_code]
            if not rows:
                if actor:
                    self._require_admin(only_code, actor)
                raise KeyError("没有登记过项目 %s" % only_code)
        if custom_active:
            # 自定义模板生效时严格不改写任何注入块（即使是历史默认块），也不提示失败
            return {"locale": locale, "skipped_custom": True, "checked": 0,
                    "updated": [], "failed": []}
        checked = 0
        updated = []
        failed = []
        for row in rows:
            path = str(row.get("agents_md") or "").strip()
            if not path:
                continue
            code = str(row.get("code") or "")
            name = str(row.get("name") or code)
            try:
                types = self.list_types(code)
                tags = self.list_tags(code)
            except Exception:                      # noqa: BLE001
                types, tags = None, None
            res = ledger_inject.sync_block_locale(
                path, code, row.get("db", ""), owner=owner, types=types, tags=tags,
                target_locale=locale)
            if res.get("ok"):
                if res.get("reason") == "no_block":
                    continue
                checked += 1
                if res.get("changed"):
                    updated.append(code)
            else:
                checked += 1
                failed.append({"code": code, "name": name,
                               "reason": res.get("reason") or "write_failed"})
        return {"locale": locale, "skipped_custom": False, "checked": checked,
                "updated": updated, "failed": failed}

    def unlink_agents(self, project: str) -> dict:
        """解除 AGENTS.md 链接并删掉注入块；项目本身的库文件不动。"""
        row = self.ws_row(project)
        if not row:
            raise KeyError("没有登记过项目 %s" % project)
        self._guard_repo_admin(row["code"])
        old = str(row.get("agents_md") or "")
        if old:
            ledger_inject.remove(old)
        hit = self.ws.update(row["code"], agents_md="") or {}
        self._log_admin("repo.unlink_agents", project=row["code"], target=old)
        return {"repo": hit.get("repo", ""), "agents_md": "", "injected": False}

    # ---------- 导入已有文件夹（Obsidian 式：链接 / 取消链接）----------
    def import_project(self, folder: str, alias: str = "", name: str = "") -> Project:
        """把一个**已有项目文件夹**链接进来（只导入，不建库）。

 · 文件夹里必须有 `issues.db`；没有就报错 —— 建库是「新建项目」的事，
 导入和新建不混用。
 · 沿用库里条目的项目代码 / 显示名，不搬任何文件；
 编号按该项目自己的库从 #1 起（导入时自动跑一次迁移）。
 · 只登记清单；取消链接走 `remove_project`，同样不删文件。
        """
        folder = os.path.abspath((folder or "").strip())
        actor = self._scope_actor()
        if actor:
            pool, _me, _admin = self._pool_and_admin()
            who = perm_rules.require_identity(pool, actor)
            if perm_rules.is_agent(pool, who):
                raise perm_rules.AccessDenied("AI Agent 不能导入仓库")
        if not folder or not os.path.isdir(folder):
            raise ValueError("文件夹不存在：%s" % (folder or "（空）"))
        db = os.path.join(folder, "issues.db")
        if not os.path.isfile(db):
            raise ValueError("这个文件夹里没有 issues.db；导入只链接已有项目，"
                             "新建项目请用「新建」并指定存放文件夹")
        for r in self.ws.load():
            if os.path.normcase(os.path.abspath(r["db"])) == os.path.normcase(db):
                raise ValueError("这个文件夹已经导入过：%s（%s）" % (r["name"], r["code"]))
        db_code, db_name = self._inspect_project_db(db)
        base = os.path.basename(folder.rstrip("\\/")) or "project"
        code = db_code or (name or "").strip() or base
        hit = self.ws_row(code)
        if hit:
            raise ValueError("项目标识 %s 和现有项目 %s（%s）撞名 / 撞别名"
                             % (code, hit["name"], hit["code"]))
        if alias and self.ws_row(alias):
            raise ValueError("别名 %s 已经被别的项目占了" % alias)
        display = (name or "").strip() or db_name or code
        if display != code and self.ws_row(display):
            display = code                       # 显示名撞车就退回用代码
        self.ws.add(code, display, db, alias=alias)
        self.forget(code)
        try:
            SqliteStore(db)                      # 打开即跑迁移：类型清单 + 项目内编号
        except Exception:                        # noqa: BLE001 导入失败别留半截登记
            self.ws.remove(code, tombstone=False)
            self.forget(code)
            raise
        self.forget(code)
        self.sync_user_pool()                    # 导入库里的成员并进用户池（空成员补当前用户）
        if actor:
            # 导入者成为成员；库缺管理员时由导入者接管（存量管理员不覆盖）
            self._store(code).add_member(actor, at=clock.now())
            self.ensure_repo_admin(code, preferred=actor)
        else:
            self.ensure_repo_admin(code)
        self._log_admin("project.import", project=code, target=display,
                        changes={"db": db, "actor": actor}, actor=actor)
        return self.get_project(code)

    @staticmethod
    def _inspect_project_db(db: str) -> tuple[str, str]:
        """读导入库里的项目代码 / 显示名（单项目库才收）。"""
        import sqlite3
        data_dir_mod.guard_open_credential(db)
        try:
            c = sqlite3.connect(db)
            c.row_factory = sqlite3.Row
        except sqlite3.Error as e:                # noqa: BLE001
            raise ValueError("打不开库文件 %s：%s" % (db, e))
        try:
            try:
                codes = sorted({str(r["project"]) for r in
                                c.execute("SELECT DISTINCT project FROM items") if r["project"]})
            except sqlite3.Error:
                codes = []
            if len(codes) > 1:
                raise ValueError("这个库里有多个项目（%s），不是单项目库，先拆库再导入"
                                 % "、".join(codes[:5]))
            code = (codes[0] or "").strip() if codes else ""
            name = ""
            if code:
                try:
                    row = c.execute("SELECT name FROM projects WHERE code=?", (code,)).fetchone()
                    if row and row["name"]:
                        name = str(row["name"])
                except sqlite3.Error:
                    pass
            return code, name
        finally:
            c.close()

    def projects(self) -> list[tuple[str, str]]:
        return [(r["code"], r["name"]) for r in self.visible_project_rows()]

    def project_names(self) -> dict[str, str]:
        return {r["code"]: r["name"] for r in self.visible_project_rows()}
