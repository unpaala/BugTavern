# -*- coding: utf-8 -*-
"""BugTavern 组装壳：唯一同时认识 core 与 adapters 的地方。

 python main.py add "标题" -p wy
 python main.py ls
 python main.py serve --open # 浏览器面板
 python main.py ui # 桌面窗口（WebView2）
"""
from __future__ import annotations

import os
import sys


def _relaunch_branded() -> bool:
    """桌面窗口改由 .venv\\Scripts\\BugTavern.exe 跑。

 为什么要在入口里再兜一层：桌面快捷方式走的是 tools/launch.vbs → pythonw.exe main.py ui，
 根本不经过 bt.cmd；venv 的 pythonw.exe 又是中转器，任务管理器里一路显示 Python。
 所以不管从哪进来，只要发现自己是 python/pythonw 就换成 BugTavern.exe 重新拉起自己。
 非 ui 子命令（CLI 干活）保持原样，不换。
    """
    if sys.platform != "win32":
        return False
    if os.path.basename(sys.executable).lower() not in ("python.exe", "pythonw.exe"):
        return False
    if "ui" not in sys.argv[1:]:
        return False
    root = os.path.dirname(os.path.abspath(__file__))
    target = os.path.join(root, ".venv", "Scripts", "BugTavern.exe")
    if not os.path.isfile(target):
        return False
    import subprocess
    _boot_log("relaunch_branded -> BugTavern.exe")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) if os.name == "nt" else 0
    subprocess.Popen([target, os.path.join(root, "main.py")] + sys.argv[1:], cwd=root,
                     creationflags=flags, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True)
    return True


def _boot_log(msg: str) -> None:
    """启动链路诊断：写当前生效数据目录 `log/restart.log`，只追加。

 只用来回答「新实例到底有没有跑到 Python」；任何失败都吞掉，不许挡启动。
默认数据目录时是 `%LOCALAPPDATA%\\BugTavern\\BugTavern_System\\log\\restart.log`；
 自定义数据目录时随数据目录，不再往默认位置多写（数据目录路径失效时回落默认位置）。
    """
    try:
        import time
        try:
            from adapters import runtime
            path = runtime.restart_log_path()
        except Exception:                          # noqa: BLE001
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            path = os.path.join(base, "BugTavern", "BugTavern_System", "log", "restart.log")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " [main] " + str(msg) + "\n")
    except Exception:                             # noqa: BLE001
        pass


if __name__ == "__main__":
    _frozen = bool(getattr(sys, "frozen", False))
    if _frozen and len(sys.argv) >= 2 and sys.argv[1] == "--bt-restart-waiter":
        # 便携 exe 的重启等待器：没有系统 Python 可用，靠 exe 自己等旧进程退出再拉新实例
        from adapters.gui import restart_waiter_main
        sys.exit(restart_waiter_main(sys.argv[2:]))
    if _frozen and len(sys.argv) == 1:
        sys.argv.append("ui")          # 双击 BugTavern.exe = 桌面窗口（源码模式仍要求显式子命令）
    if "ui" in sys.argv[1:]:       # 只记桌面窗口的启动；CLI 每天跑几百次，别把 restart.log 刷屏
        _boot_log("top pid=%d exe=%s args=%r" % (os.getpid(), sys.executable, sys.argv[1:]))
    if _relaunch_branded():
        sys.exit(0)
    if _frozen and "ui" not in sys.argv[1:]:
        # windowed 构建的 CLI：接回父控制台 / 管道（没有就落到 BT_STDIO_LOG / devnull）
        from adapters import runtime
        runtime.setup_frozen_cli_stdio()
    from adapters.cli import main
    sys.exit(main())
