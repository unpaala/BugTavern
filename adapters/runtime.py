# -*- coding: utf-8 -*-
"""☆外部：运行形态（源码 / PyInstaller 冻结的便携 exe）与路径、控制台适配。

新增 Windows x64 解压双击版（onedir 便携 ZIP）。
同一份代码要同时跑在两种形态下：
 · 源码：`python main.py ...` / `bt.cmd ...`，资源在仓库根；
 · 冻结（PyInstaller onedir，`getattr(sys, "frozen", False)`）：`BugTavern.exe` 无参数=桌面窗口、
 带参数=CLI/浏览器面板；资源随包在 `_internal`（`sys._MEIPASS`），数据按当前生效数据目录
 （默认 `%LOCALAPPDATA%\\BugTavern\\BugTavern_System` / `BT_DATA_DIR` / `location.json`）。
 ·：日志统一写当前生效数据目录的 `log\\`（源码 / 便携都同此；默认数据目录时即
 `%LOCALAPPDATA%\\BugTavern\\BugTavern_System\\log\\`；自定义 / BT_DATA_DIR 时随数据目录，
 迁移时随文件夹整体搬走），不要求程序目录可写。
"""
from __future__ import annotations

import ctypes
import os
import sys
import tempfile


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


def _default_user_dir() -> str:
    """默认数据目录 `%LOCALAPPDATA%\\BugTavern\\BugTavern_System`（与 data_dir 同源）。"""
    try:
        from . import data_dir as data_dir_mod
        return os.path.abspath(data_dir_mod.default_data_dir())
    except Exception:                                  # noqa: BLE001
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.abspath(os.path.join(base, "BugTavern", "BugTavern_System"))


def _active_data_dir() -> str:
    """当前生效的数据目录（BT_DATA_DIR → location.json → 默认目录）；解析失败回落默认。

解析前先尝试旧默认布局安全升级（失败留旧布局可读），日志路径跟随新位置。
    """
    try:
        from . import data_dir as data_dir_mod
        try:
            data_dir_mod.upgrade_default_layout()
        except Exception:                              # noqa: BLE001
            pass
        return os.path.abspath(data_dir_mod.resolve_data_dir())
    except Exception:                                  # noqa: BLE001
        return _default_user_dir()


def _writable_dir(path: str, *, create: bool = False) -> bool:
    """目录可用且能写入（写一个探针文件后立刻删掉）。

 create=True 时允许创建尚不存在但父目录可写的目录（BT_DATA_DIR / location.json
 指向可创建的新目录时，启动日志应落新数据目录，不能回落默认位置）；create=False 只检查已有目录。
    """
    try:
        if create:
            os.makedirs(path, exist_ok=True)
        if not os.path.isdir(path):
            return False
        fd, probe = tempfile.mkstemp(prefix=".bt-log-", suffix=".tmp", dir=path)
        try:
            os.close(fd)
        finally:
            try:
                os.remove(probe)
            except OSError:
                pass
        return True
    except OSError:
        return False


LOG_DIR_NAME = "log"


def user_dir() -> str:
    """日志与重启日志所在根目录：跟随当前生效的数据目录。

 默认数据目录时就是 `%LOCALAPPDATA%\\BugTavern_System`（旧版默认目录沿用
 `%LOCALAPPDATA%\\BugTavern`）；自定义数据目录（location.json / BT_DATA_DIR）时用它，
 默认位置不再多写；尚不存在但父目录可写的新自定义目录会按启动路径建出；
 自定义目录不可用（路径失效 / 是文件 / 不可写）时才回落默认位置，保证日志不崩。
    """
    default = _default_user_dir()
    active = _active_data_dir()
    if os.path.normcase(active) == os.path.normcase(default):
        return default
    if _writable_dir(active, create=True):
        return active
    return default


def log_dir() -> str:
    """当前数据目录的 `log/` 子目录。"""
    root = user_dir()
    d = os.path.join(root, LOG_DIR_NAME)
    try:
        os.makedirs(d, exist_ok=True)
        if os.path.isdir(d):
            return d
    except OSError:
        pass
    # `<root>/log` 被普通文件占用 / 无法创建：有效自定义目录下绝不回落默认位置，
    # 改放同一数据目录根下（ui.log / backend.log / webview2.log）。
    if _writable_dir(root):
        return root
    fallback = os.path.join(_default_user_dir(), LOG_DIR_NAME)
    try:
        os.makedirs(fallback, exist_ok=True)
        return fallback
    except OSError:
        return tempfile.gettempdir()


def _log_path(name: str) -> str:
    """日志文件路径（不建目录）：优先 `<数据目录>/log/<name>`；`log` 被普通文件占用时
 留在数据目录根下；数据目录不可用时回落默认数据目录的 `log/`。"""
    root = user_dir()
    d = os.path.join(root, LOG_DIR_NAME)
    if os.path.isdir(d) or not os.path.exists(d):
        return os.path.join(d, name)
    if _writable_dir(root):
        return os.path.join(root, name)
    return os.path.join(_default_user_dir(), LOG_DIR_NAME, name)


def ui_log_path() -> str:
    """ui.log 也放当前数据目录 `log/`。"""
    return os.path.join(log_dir(), "ui.log")


def backend_log_path() -> str:
    return os.path.join(log_dir(), "backend.log")


def restart_log_path() -> str:
    return _log_path("restart.log")


def restart_child_log_path() -> str:
    return _log_path("restart_child.log")


# 日志按需轮转 —— 超过阈值才轮转（不另起定时任务），保留最近几份。
LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 3


def rotate_log_if_needed(path: str, max_bytes: int = LOG_MAX_BYTES,
                         backups: int = LOG_BACKUPS) -> bool:
    """文件超过 max_bytes 就轮转：x.log → x.log.1 → x.log.2 …，只保留 backups 份。"""
    try:
        if not path or not os.path.isfile(path):
            return False
        if os.path.getsize(path) <= int(max_bytes):
            return False
        for i in range(int(backups), 0, -1):
            src = path if i == 1 else "%s.%d" % (path, i - 1)
            dst = "%s.%d" % (path, i)
            if os.path.exists(src):
                try:
                    os.replace(src, dst)
                except OSError:
                    pass
        return True
    except OSError:
        return False


def rotate_logs_on_startup() -> list[str]:
    """启动时顺带检查一遍本软件的日志（按需轮转，返回轮转过的文件）。"""
    done = []
    try:
        # 不调用 log_dir（它会建空目录）：没有日志目录 / 日志文件就什么都不做
        logs = os.path.join(user_dir(), LOG_DIR_NAME)     # 跟随当前数据目录
        candidates = [os.path.join(logs, "backend.log"), os.path.join(logs, "ui.log"),
                      restart_log_path(), restart_child_log_path()]
        try:
            for name in os.listdir(logs):
                p = os.path.join(logs, name)
                if name.lower().endswith(".log") and os.path.isfile(p):
                    candidates.append(p)
        except OSError:
            pass
        for p in dict.fromkeys(candidates):
            if rotate_log_if_needed(p):
                done.append(p)
    except Exception:                              # noqa: BLE001
        pass
    return done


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
