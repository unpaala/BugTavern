# -*- coding: utf-8 -*-
"""☆外部：运行形态（源码 / PyInstaller 冻结的便携 exe）与路径、控制台适配。

台账 #86（2026-12-22 用户定）：新增 Windows x64 解压双击版（onedir 便携 ZIP）。
同一份代码要同时跑在两种形态下：
  · 源码：`python main.py ...` / `bt.cmd ...`，资源在仓库根，日志写 `temp/ui.log`（既有口径）；
  · 冻结（PyInstaller onedir，`getattr(sys, "frozen", False)`）：`BugTavern.exe` 无参数=桌面窗口、
    带参数=CLI/浏览器面板；资源随包在 `_internal`（`sys._MEIPASS`），数据仍按 `%LOCALAPPDATA%\\BugTavern`
    / `BT_DATA_DIR`，便携版日志改落用户目录 `%LOCALAPPDATA%\\BugTavern\\logs\\`，不要求程序目录可写。
"""
from __future__ import annotations

import ctypes
import os
import sys


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _source_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_root() -> str:
    """只读资源（adapters/ui、i18n.json、bugtavern.ico 等）所在根目录。"""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return meipass
        return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "_internal")
    return _source_root()


def install_root() -> str:
    """可见的安装目录：冻结 = exe 所在目录（便携包顶层）；源码 = 仓库根。"""
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return _source_root()


def exe_path() -> str:
    return os.path.abspath(sys.executable) if is_frozen() else ""


def agent_api_path() -> str:
    """随包的 AGENT_API.md：源码在仓库根；便携版在 exe 同级的顶层目录。"""
    if is_frozen():
        return os.path.join(install_root(), "AGENT_API.md")
    return os.path.join(_source_root(), "AGENT_API.md")


def user_dir() -> str:
    """用户目录下的 BugTavern 配置/日志根（与数据默认目录同一处；不受 BT_DATA_DIR 影响）。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "BugTavern")


def log_dir() -> str:
    d = os.path.join(user_dir(), "logs")
    os.makedirs(d, exist_ok=True)
    return d


def ui_log_path() -> str:
    if is_frozen():
        return os.path.join(log_dir(), "ui.log")
    return os.path.join(_source_root(), "temp", "ui.log")


def backend_log_path() -> str:
    return os.path.join(log_dir(), "backend.log")


def restart_log_path() -> str:
    return os.path.join(user_dir(), "restart.log")


def restart_child_log_path() -> str:
    return os.path.join(user_dir(), "restart_child.log")


def default_port() -> int:
    """默认本地服务端口 8791；环境变量 BT_PORT 可改（同一台机器并行跑隔离实例 / 便携版测试用）。"""
    try:
        p = int(os.environ.get("BT_PORT") or 8791)
    except ValueError:
        return 8791
    return p if 1 <= p <= 65535 else 8791


def backend_argv(port: int) -> list[str]:
    """后台 HTTP 服务的启动命令行（桌面壳 / 看门狗共用）。"""
    if is_frozen():
        # 冻结后没有 `python -m adapters.http`：同一个 exe 带 serve 子命令就是后台服务
        return [os.path.abspath(sys.executable), "serve", "--port", str(port)]
    pyw = sys.executable.replace("python.exe", "pythonw.exe")
    exe = pyw if os.path.isfile(pyw) else sys.executable
    return [exe, "-m", "adapters.http", "--port", str(port)]


def backend_env() -> dict:
    """后台服务子进程环境：便携版把它的 stdout/stderr 接到用户目录日志（没有控制台）。"""
    env = dict(os.environ)
    if is_frozen():
        env["BT_STDIO_LOG"] = backend_log_path()
        env["PYTHONUNBUFFERED"] = "1"
        env.pop("BT_RESTART", None)
    return env


def _open_handle(k32, handle, mode: str):
    """把 Windows 标准句柄包成 Python 文本流；无效 / 失败返回 None。"""
    import io
    import msvcrt
    INVALID = ctypes.c_void_p(-1).value
    try:
        h = int(handle) if handle else 0
    except (TypeError, ValueError):
        return None
    if not h or h == INVALID:
        return None
    # FILE_TYPE_UNKNOWN=0 with GetLastError=0 -> 无句柄；直接尝试包装，失败即返回
    try:
        flags = os.O_RDONLY if "r" in mode else os.O_WRONLY
        fd = msvcrt.open_osfhandle(h, flags)
    except OSError:
        return None
    try:
        return io.open(fd, mode, encoding="utf-8", errors="replace", buffering=1, closefd=True)
    except Exception:                              # noqa: BLE001
        try:
            os.close(fd)
        except OSError:
            pass
        return None


def _open_console_device(k32, name: str, mode: str):
    """AttachConsole 之后用 CONOUT$ / CONIN$ 拿控制台流。"""
    GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
    FILE_SHARE_READ, FILE_SHARE_WRITE, OPEN_EXISTING = 1, 2, 3
    INVALID = ctypes.c_void_p(-1).value
    try:
        k32.CreateFileW.restype = ctypes.c_void_p
        k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                    ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                    ctypes.c_void_p]
        access = GENERIC_READ if "r" in mode else (GENERIC_READ | GENERIC_WRITE)
        h = k32.CreateFileW(name, access, FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                            OPEN_EXISTING, 0, None)
        if not h or h == INVALID:
            return None
        return _open_handle(k32, h, mode)
    except Exception:                              # noqa: BLE001
        return None


def setup_frozen_cli_stdio() -> None:
    """便携 exe 带参数（CLI / serve）启动时，把 stdout / stderr / stdin 接回去。

    PyInstaller windowed 构建不会自动接控制台：从 cmd / PowerShell / 管道启动时 `sys.stdout` 是 None。
    顺序：① 继承到的标准句柄（重定向 / 管道 / 某些终端直接给了）→ ② AttachConsole 父控制台
    → ③ 环境变量 BT_STDIO_LOG（桌面壳拉起的后台服务）→ ④ devnull。任何一步失败都不挡主流程。
    """
    if not is_frozen():
        return
    if sys.stdout is not None and sys.stderr is not None and sys.stdin is not None:
        return
    try:
        k32 = ctypes.windll.kernel32
        k32.GetStdHandle.argtypes = [ctypes.c_int]
        k32.GetStdHandle.restype = ctypes.c_void_p
        out = _open_handle(k32, k32.GetStdHandle(-11), "w")
        err = _open_handle(k32, k32.GetStdHandle(-12), "w")
        inp = _open_handle(k32, k32.GetStdHandle(-10), "r")
        if out is None or err is None or inp is None:
            attached = False
            try:
                attached = bool(k32.AttachConsole(-1))       # ATTACH_PARENT_PROCESS
            except Exception:                                # noqa: BLE001
                attached = False
            if attached:
                if out is None:
                    out = _open_handle(k32, k32.GetStdHandle(-11), "w") or _open_console_device(k32, "CONOUT$", "w")
                if err is None:
                    err = _open_handle(k32, k32.GetStdHandle(-12), "w") or _open_console_device(k32, "CONOUT$", "w") or out
                if inp is None:
                    inp = _open_handle(k32, k32.GetStdHandle(-10), "r") or _open_console_device(k32, "CONIN$", "r")
        if out is None or err is None:
            logp = os.environ.get("BT_STDIO_LOG")
            if logp:
                try:
                    os.makedirs(os.path.dirname(os.path.abspath(logp)), exist_ok=True)
                    f = open(logp, "a", encoding="utf-8", errors="replace", buffering=1)
                    out = out or f
                    err = err or f
                except OSError:
                    pass
        if out is None:
            out = open(os.devnull, "w", encoding="utf-8")
        if err is None:
            err = out
        if inp is None:
            inp = open(os.devnull, "r", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = out
        if sys.stderr is None:
            sys.stderr = err
        if sys.stdin is None:
            sys.stdin = inp
    except Exception:                              # noqa: BLE001
        pass
