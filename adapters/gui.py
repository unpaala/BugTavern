#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""桌面窗口（WebView2）：界面就是 `adapters/ui`，壳只负责开窗。

与桌面壳的既有做法一致：Windows 自带 WebView2，不打包 Chromium。
    python main.py ui            # 或 bt.cmd ui
退出时只关自己起的那个服务。

界面语言（台账 #85，2026-12-21）：窗口标题、托盘菜单、选文件过滤器和壳自己报的错
跟着设置里的语言走，文案取自 adapters/ui/i18n.json（adapters/ui_text.py）。
标题固定以 `BugTavern` 开头 —— find_window() / 单实例判定都按这个前缀找窗口。
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from adapters import runtime, ui_text
from core.locales import DEFAULT_LOCALE, normalize_locale

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = runtime.resource_root()               # 源码=仓库根；便携版=_internal（打包资源）
DEFAULT_PORT = runtime.default_port()        # 8791；BT_PORT 可覆盖（隔离测试 / 多实例）


def _ensure_stdio() -> None:
    """pythonw / 便携 exe 下 sys.stdout/stderr 是 None，pywebview 写日志会炸（窗口出不来）。

    实测：`python.exe main.py ui` 正常，`pythonw.exe` 无声无窗 → 统一把输出接到日志。
    源码版仍写 `temp/ui.log`；便携版写 `%LOCALAPPDATA%\\BugTavern\\logs\\ui.log`（不要求程序目录可写）。
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    path = runtime.ui_log_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    f = open(path, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = f
    if sys.stderr is None:
        sys.stderr = f


def _restart_log(msg: str) -> None:
    """台账 #54：重启链路日志（%LOCALAPPDATA%\\BugTavern\\restart.log，只追加）。"""
    try:
        path = runtime.restart_log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " [gui] " + str(msg) + "\n")
    except Exception:                             # noqa: BLE001
        pass


def _spawn_backend(port: int):
    """拉起后台 HTTP 服务：源码走 pythonw -m adapters.http；便携 exe 走 `BugTavern.exe serve`。"""
    argv = runtime.backend_argv(port)
    cwd = runtime.install_root()
    if not runtime.is_frozen():
        return subprocess.Popen(argv, cwd=cwd)
    logf = open(runtime.backend_log_path(), "a", encoding="utf-8", errors="replace")
    try:
        return subprocess.Popen(argv, cwd=cwd, env=runtime.backend_env(),
                                stdin=subprocess.DEVNULL, stdout=logf, stderr=logf,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    finally:
        logf.close()


def alive(port: int) -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port, timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


def health(port: int):
    """端口上后台服务的 /api/health 内容（dict）；连不上 / 不是 JSON → None。"""
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port, timeout=1) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def stale_backend_pid(port: int):
    """端口上的后台服务跑的是**旧代码** → 返回它的 PID；跑的是当前代码 / 不是 BT 后台 → None。

    台账 #78（2026-12-15 用户，#76 复盘）：面板开着的时候代码更新了，后台服务还是启动时那份旧代码，
    用户操作「没报错也不生效」。判据（/api/health）：
      · `code`（后台启动时的代码指纹）≠ `code_now`（磁盘上现在的）→ 旧代码；
      · 根本没有 `code` / `code_now` 字段 → 比这版还老的代码，同样算旧。
    只认 BT 后台自己在 health 里报的 `pid`（老版本没报 → None，不猜 PID、不乱杀）。
    """
    h = health(port)
    if not isinstance(h, dict) or h.get("ok") is not True:
        return None
    if not all(k in h for k in ("data_dir", "projects", "items")):
        return None                                  # 不是 BT 的 health 载荷
    stale = ("code" not in h) or ("code_now" not in h) or (h.get("code") != h.get("code_now"))
    pid = h.get("pid")
    if not stale or not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
        return None
    return pid


def _kill_pid(pid: int) -> bool:
    """TerminateProcess 一个已确认是 BT 自己旧后台的 PID（见 `stale_backend_pid`）。"""
    try:
        k32 = ctypes.windll.kernel32
        # 64 位下句柄别被默认的 c_int 返回值截断（Handle 是 64 位，不声明 argtypes/restype 会拿到坏的）
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.TerminateProcess.restype = ctypes.c_bool
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_bool
        h = k32.OpenProcess(0x0001, False, int(pid))          # PROCESS_TERMINATE
        if not h:
            return False
        try:
            return bool(k32.TerminateProcess(h, 1))
        finally:
            k32.CloseHandle(h)
    except Exception:                                         # noqa: BLE001
        return False


def dark_titlebar(title: str, tries: int = 40) -> None:
    """把原生标题栏刷深色（枚举本进程窗口，DWM 35/36/34）。"""

    def run():
        user32, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
        pid = os.getpid()
        CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def each(hwnd, _):
            owner = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value != pid or not user32.IsWindowVisible(hwnd):
                return True
            if user32.GetWindowTextLengthW(hwnd) <= 0:
                return True
            for attr, val in ((20, 1), (19, 1), (35, 0x00161412), (36, 0x00D2E0E8), (34, 0x0026201C)):
                v = ctypes.c_int(val)
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
            return True

        cb = CB(each)
        for _ in range(tries):
            user32.EnumWindows(cb, None)
            time.sleep(0.25)

    threading.Thread(target=run, daemon=True).start()


WIN = {"win": None, "proc": None, "port": DEFAULT_PORT, "quit": False,
        "locale": DEFAULT_LOCALE}    # locale = 界面语言（台账 #85），set_locale 会改
TRAY = {"tray": None}        # 托盘引用（2026-11-30）：None = 没托盘，关窗就真退出


def enable_dpi_awareness() -> None:
    """让窗口按显示器真实 DPI 渲染（用户 2026-12-03：感觉分辨率不高）。

    pywebview 默认只到 system-DPI-aware：在主屏 150% 下看着正常，
    但窗口拖到另一块不同缩放的显示器时，Windows 会直接拉伸位图 → 发虚。
    这里在创建任何窗口前升级到 per-monitor V2；已经设置过就保持原状。
    """
    try:
        aware = ctypes.c_int()
        ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(aware))
        if aware.value >= 2:
            return
    except Exception:                              # noqa: BLE001
        pass
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:                              # noqa: BLE001
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:                              # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:                          # noqa: BLE001
            pass


def shell_locale() -> str:
    """桌面壳启动时用哪种界面语言：设置里存的 `locale`；读不到 / 坏了 = 简体（不挡启动）。"""
    try:
        from adapters.user_settings import UserSettings
        return normalize_locale(UserSettings().load().get("locale"))
    except Exception:                              # noqa: BLE001
        return DEFAULT_LOCALE


def icon_path() -> str:
    for name in ("bugtavern.ico", "bt.ico"):          # 主名 + 旧名兜底
        p = os.path.join(ROOT, name)
        if os.path.exists(p):
            return p
    return ""


def _window_rect(hwnd: int):
    """窗口当前外框 (x, y, w, h)，物理像素；失败返回 None。"""
    try:
        from ctypes import wintypes as wt
        r = wt.RECT()
        if not ctypes.windll.user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r)):
            return None
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)
    except Exception:                                  # noqa: BLE001
        return None


def monitor_work_area(hwnd: int):
    """窗口所在显示器的工作区（已排除任务栏 / 自动隐藏条）。"""
    try:
        from ctypes import wintypes as wt

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT),
                        ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

        u32 = ctypes.windll.user32
        mon = u32.MonitorFromWindow(wt.HWND(hwnd), 2)  # MONITOR_DEFAULTTONEAREST
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if not u32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return None
        return (mi.rcWork.left, mi.rcWork.top,
                mi.rcWork.right - mi.rcWork.left, mi.rcWork.bottom - mi.rcWork.top)
    except Exception:                                  # noqa: BLE001
        return None


# ---------- Win32：无边框窗口的移动 / 圆角 / 最大化动画 ----------
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
WM_NCLBUTTONDOWN = 0x00A1
WM_CANCELMODE = 0x001F
HTCAPTION = 2
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_DONOTROUND = 1          # 方角（最大化期间）
DWMWCP_ROUND = 2               # 圆角（窗口化）
ANIM_SECONDS = 0.17            # 窗口化 ↔ 最大化 过渡时长（任务书 160~200ms）
ANIM_FRAME = 0.015             # 每帧间隔 ≈ 60fps
BORDER_COLOR_NORMAL = 0x0026201C   # COLORREF 0x00BBGGRR = #1C2026（与 dark_titlebar 一致）
BORDER_COLOR_NONE = 0xFFFFFFFE     # DWMWA_COLOR_NONE：最大化时不要那圈 2px 边线

# round_window 的后台线程要知道「现在是最大化，别再补圆角」
UI_STATE = {"maxed": False}


def set_round(hwnd: int, rounded: bool) -> int:
    """DWM 圆角开关（返回 HRESULT，<0 = 失败）。

    最大化时必须关：我们是手算工作区 + SetWindowPos 铺满，Windows 并不知道窗口
    「zoomed」了，DWM 照样把四角削圆 → 削掉的区域露出桌面 = 用户看到的「四角空白」。
    还原后再设回圆角。
    """
    try:
        pref = ctypes.c_int(DWMWCP_ROUND if rounded else DWMWCP_DONOTROUND)
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                              ctypes.c_void_p, ctypes.c_uint]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        return int(dwm.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
                                             ctypes.byref(pref), ctypes.sizeof(pref)))
    except Exception:                                  # noqa: BLE001
        return -1


def set_border_color(hwnd: int, colorref: int) -> int:
    """DWM 边框颜色（DWMWA_BORDER_COLOR）。

    最大化时设成 DWMWA_COLOR_NONE：窗口铺满工作区后，DWM 仍会在四周画一圈 2px 的
    边框色，四角采样拿到的就是它（不是页面底色）。窗口化时恢复暖暗调边框。
    """
    try:
        v = ctypes.c_uint(colorref & 0xFFFFFFFF)
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                              ctypes.c_void_p, ctypes.c_uint]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        return int(dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(v), ctypes.sizeof(v)))
    except Exception:                                  # noqa: BLE001
        return -1


def set_window_rect(hwnd: int, rect) -> bool:
    """SetWindowPos 到指定矩形（物理像素，SWP_NOZORDER|SWP_NOACTIVATE）。

    不能用 pywebview 的 `win.maximize()`：无边框窗（FormBorderStyle.None）走原生最大化
    会按整块显示器算，任务栏被一起盖住（用户 2026-12-01 报）。
    """
    try:
        x, y, w, h = (int(round(v)) for v in rect)
        u32 = ctypes.windll.user32
        u32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u32.SetWindowPos.restype = ctypes.c_bool
        return bool(u32.SetWindowPos(hwnd, None, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE))
    except Exception:                                  # noqa: BLE001
        return False


def _ease_out_cubic(t: float) -> float:
    return 1.0 - (1.0 - t) ** 3


def _release_child_capture(u32, hwnd: int) -> None:
    """让 WebView2 子窗口松开鼠标 capture（否则 SC_MOVE 循环活不过第一帧）。

    实测：按下时 GetGUIThreadInfo().hwndCapture 是 WebView2 的子 HWND；
    WM_NCLBUTTONDOWN 触发的移动循环会 SetCapture(顶层窗)，但 Chromium 随即把它抢回去，
    循环检测到 capture 丢失就退出 → 窗口完全不动。给子窗口发 WM_CANCELMODE 让它放手。
    """
    try:
        from ctypes import wintypes as wt
        enum = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def cb(child, _l):
            u32.PostMessageW(child, WM_CANCELMODE, 0, 0)
            return True

        u32.EnumChildWindows(hwnd, enum(cb), 0)
        u32.ReleaseCapture()          # 本线程没 capture，顺手清一下（无害）
    except Exception:                                  # noqa: BLE001
        pass


def animate_rect(hwnd: int, start, target, alive, duration: float = ANIM_SECONDS) -> bool:
    """把窗口从 start 插值到 target（ease-out cubic，每帧一次 SetWindowPos）。

    · `alive()` 返回 False 表示被新的动画打断 → 立刻停手，让新动画从当前实时矩形续上；
    · 结束时补一帧精确落位，不靠浮点插值碰运气（最后一步差值 <1px 也不会漏）。
    返回 True = 正常落位。
    """
    t0 = time.perf_counter()
    last = None
    while True:
        t = (time.perf_counter() - t0) / duration
        if t >= 1.0 or not alive():
            break
        e = _ease_out_cubic(t)
        cur = tuple(int(round(start[i] + (target[i] - start[i]) * e)) for i in range(4))
        if cur != last:
            set_window_rect(hwnd, cur)
            last = cur
        time.sleep(ANIM_FRAME)
    if not alive():
        return False
    set_window_rect(hwnd, target)                      # 精确落位
    return True


def resized_rect(rect, edge: str, dx: int, dy: int, min_w: int = 0, min_h: int = 0):
    """按拖边方向算新矩形（物理像素）：edge = n/s/e/w/ne/nw/se/sw。

    纯几何，方便测试。左 / 上边拉伸时同时挪 x / y 并改宽高；到最小尺寸后
    不再往内缩（边框停在原地，光标继续拖也不变形）。
    """
    x, y, w, h = (int(round(v)) for v in rect)
    if "w" in edge:
        nx = x + dx
        nw = w - dx
        if nw < min_w:
            nx = x + w - min_w
            nw = min_w
        x, w = nx, nw
    elif "e" in edge:
        w = max(min_w, w + dx)
    if "n" in edge:
        ny = y + dy
        nh = h - dy
        if nh < min_h:
            ny = y + h - min_h
            nh = min_h
        y, h = ny, nh
    elif "s" in edge:
        h = max(min_h, h + dy)
    return (x, y, w, h)


class GuiApi:
    def _pick_start(self, start=""):
        """选目录/选文件的起始位置：给了有效目录就用它，否则回到 BugTavern 仓库根。"""
        s = str(start or "").strip()
        if s and os.path.isdir(s):
            return s
        return runtime.install_root()

    def pick_folder(self, start=""):
        """选一个目录当项目库位置（用户 2026-11-30 1b：每个项目自己挑路径，可指向云盘）。

        台账 #72 追修（2026-12-12 用户）：从代码仓库目录打开；没链接仓库就回到
        BugTavern 仓库根目录，不再落在系统默认位置。
        """
        try:
            import webview
            r = WIN["win"].create_file_dialog(
                webview.FOLDER_DIALOG, directory=self._pick_start(start))
            if not r:
                return ""
            return r[0] if isinstance(r, (list, tuple)) else str(r)
        except Exception:                      # noqa: BLE001
            return ""

    def pick_file(self, start=""):
        """选一个文件（2026-12-06 #19：项目设置里挑 AGENTS.md 用）。"""
        try:
            import webview
            r = WIN["win"].create_file_dialog(
                webview.OPEN_DIALOG, directory=self._pick_start(start),
                file_types=("Markdown (*.md;*.markdown)",
                            ui_text.text(WIN.get("locale"), "shell.allFiles")))
            if not r:
                return ""
            return r[0] if isinstance(r, (list, tuple)) else str(r)
        except Exception:                      # noqa: BLE001
            return ""

    def pick_files(self):
        """多选附件（台账 #45）：从上次目录打开，返回 [{name,mime,data(base64)}]。

        浏览器 <input type=file> 不能指定初始目录；桌面壳这里用 pywebview 的
        create_file_dialog(directory=...) 并把目录记进 settings.json 的 last_attach_dir。
        """
        try:
            import base64
            import mimetypes
            import webview
            from adapters.user_settings import UserSettings
            st = UserSettings()
            last = st.load().get("last_attach_dir") or ""
            directory = last if last and os.path.isdir(last) else ""
            r = WIN["win"].create_file_dialog(
                webview.OPEN_DIALOG, directory=directory, allow_multiple=True)
            if not r:
                return []
            paths = list(r) if isinstance(r, (list, tuple)) else [str(r)]
            out = []
            for path in paths:
                with open(path, "rb") as f:
                    data = base64.b64encode(f.read()).decode("ascii")
                out.append({"name": os.path.basename(path),
                            "mime": mimetypes.guess_type(path)[0] or "",
                            "data": data})
            if paths:
                st.save(last_attach_dir=os.path.dirname(paths[0]))
            return out
        except Exception:                      # noqa: BLE001
            return []

    """暴露给页面 JS 的窗口控制（一体式标题栏用）。"""

    def __init__(self):
        self._max = False
        self._norm = None        # 最大化前的窗口矩形，还原用
        self._resizing = False   # 正在贴边拉伸（同一时间只允许一个）
        self._lock = threading.Lock()
        self._token = 0          # 动画代次：新动画一起算，旧线程立刻停手

    def minimize(self):
        try:
            WIN["win"].minimize()
        except Exception:
            pass

    def toggle_max(self):
        """最大化 = 铺满**显示器工作区**（不盖任务栏）+ 方角，带 170ms 缓动动画。

        顺序按任务书：最大化「先关圆角 → 再挪窗口」，还原「先挪回原矩形 → 再开圆角」。
        动画在工作线程里逐帧 SetWindowPos（不碰 WinForms 属性，跨线程安全）；
        再来一次会打断当前动画、从当前实时矩形重新起算。
        """
        try:
            hwnd = find_window("BugTavern")
            if not hwnd:
                raise RuntimeError("no hwnd")
            with self._lock:
                self._token += 1
                token = self._token
                rect = _window_rect(hwnd)
                if not rect:
                    raise RuntimeError("no rect")
                if self._max:
                    target = self._norm or rect
                    self._max = False
                    UI_STATE["maxed"] = False
                    # 还原：先挪回原矩形（动画落位后再开圆角）
                    threading.Thread(target=self._anim,
                                     args=(hwnd, rect, target, token, True),
                                     daemon=True).start()
                else:
                    work = monitor_work_area(hwnd)
                    if not work:
                        raise RuntimeError("no work area")
                    self._norm = rect
                    self._max = True
                    UI_STATE["maxed"] = True
                    set_round(hwnd, False)          # 先关圆角，再挪
                    set_border_color(hwnd, BORDER_COLOR_NONE)   # 铺满后连 2px 边线也不要
                    threading.Thread(target=self._anim,
                                     args=(hwnd, rect, work, token, False),
                                     daemon=True).start()
        except Exception:                              # noqa: BLE001
            try:                                       # 兜底：找不到真窗口时退回老路
                w = WIN["win"]
                if self._max:
                    w.restore()
                else:
                    w.maximize()
                self._max = not self._max
                UI_STATE["maxed"] = self._max
            except Exception:
                pass

    def _anim(self, hwnd, start, target, token, restore_round):
        """动画线程主体：还原落位后才开圆角、恢复边框色。"""
        if animate_rect(hwnd, start, target, lambda: token == self._token) and restore_round:
            set_round(hwnd, True)
            set_border_color(hwnd, BORDER_COLOR_NORMAL)

    def is_max(self):
        return self._max

    def close_app(self):
        """点 ×：收进托盘，不退出（2026-11-30 用户：关窗后仍驻留托盘）。

        真退出走托盘菜单「退出」→ TRAY 的 on_quit，那里才 destroy。
        没有托盘（pystray 导入失败等）时退回老行为，别让窗口关不掉。
        """
        try:
            if TRAY.get("tray") is not None:
                WIN["win"].hide()
            else:
                WIN["win"].destroy()
        except Exception:
            pass

    # ---------- 设置页：重启 / 打开数据目录 / 真退出 ----------
    def open_data_dir(self):
        """在资源管理器里打开 BugTavern 配置目录（项目库默认也在它下面）。"""
        try:
            from adapters.sqlite_repo import data_dir
            os.startfile(data_dir())
            return True
        except Exception as e:                      # noqa: BLE001
            return ui_text.text(WIN.get("locale"), "err.shell.openDir", e=e)

    # ---------- 台账 #86 续：Windows 集成（只走受信桌面壳，不接受任意命令 / 路径输入） ----------
    def autostart_status(self):
        """当前 Windows 用户登录自动启动的真实状态（读注册表）。"""
        try:
            from adapters import win_integration
            return win_integration.autostart_status()
        except Exception as e:                      # noqa: BLE001
            return {"ok": False, "error": "internal", "detail": str(e)}

    def set_autostart(self, enabled=None):
        """开 / 关当前用户登录自动启动；只收布尔值，写后读回。"""
        if not isinstance(enabled, bool):
            return {"ok": False, "error": "bad_request"}
        try:
            from adapters import win_integration
            return win_integration.set_autostart(enabled)
        except Exception as e:                      # noqa: BLE001
            return {"ok": False, "error": "internal", "detail": str(e)}

    def desktop_shortcut_check(self):
        """只读检查当前用户桌面 / 公共桌面是否已有 BugTavern.lnk。"""
        try:
            from adapters import win_integration
            return win_integration.desktop_shortcut_check()
        except Exception as e:                      # noqa: BLE001
            return {"ok": False, "error": "internal", "detail": str(e)}

    def create_desktop_shortcut(self):
        """在当前用户桌面创建 BugTavern.lnk（无参数；已有就不创建 / 不覆盖）。"""
        try:
            from adapters import win_integration
            return win_integration.create_desktop_shortcut()
        except Exception as e:                      # noqa: BLE001
            return {"ok": False, "error": "internal", "detail": str(e)}

    def _stop_backend(self):
        """停掉后台服务。

        · 本窗口拉起的（`proc`）直接停；
        · 端口上那个服务是**旧代码**（复用来的，或上次留下的）也停掉 —— 不然「重启软件」以后
          新壳又把这个旧服务接过去，点多少次重启都不生效（台账 #78，2026-12-15 用户 #76 复盘）。
        · 正在跑当前代码的外部服务（`proc=None` 且不是旧代码）照旧不动。
        """
        WIN["quit"] = True                     # 台账 #48：告诉看门狗别再把服务拉起来
        p = WIN.get("proc")
        WIN["proc"] = None
        stopped = False
        try:
            if p is not None and p.poll() is None:
                p.terminate()
                for _ in range(25):                 # 最多等 2.5s，让端口先松开
                    if p.poll() is not None:
                        break
                    time.sleep(0.1)
                stopped = True
        except Exception:                          # noqa: BLE001
            pass
        if not stopped:
            port = int(WIN.get("port") or DEFAULT_PORT)
            pid = stale_backend_pid(port)
            if pid:
                _restart_log("stop stale backend pid=%d on port %d" % (pid, port))
                _kill_pid(pid)
                for _ in range(30):                # 最多等 3s，让端口先松开
                    if not alive(port):
                        break
                    time.sleep(0.1)

    def _shutdown_window(self):
        try:
            if TRAY.get("tray") is not None:
                TRAY["tray"].stop()
                TRAY["tray"] = None
        except Exception:                          # noqa: BLE001
            pass
        try:
            WIN["win"].destroy()
        except Exception:                          # noqa: BLE001
            pass

    def _restart_sequence(self):
        self._stop_backend()
        self._shutdown_window()

    def restart_app(self):
        """重启整个桌面程序：改完代码后不用手动关窗再开。

        顺序很关键：先挂一个**延迟启动器**，再停后台、销毁窗口。
        台账 #54 三轮（2026-12-08 用户实测「仍然没有重启成功」）：光靠 sleep 不可靠——
        旧进程收尾时间不可控，新实例可能撞上残留互斥体/窗口被单实例检查弹掉。
        改成**等旧 PID 真正退出**（OpenProcess + WaitForSingleObject）再拉起新实例，
        顺序变成确定的；并把每一步写进 restart.log，下次失败可直接查原因。

        五轮（2026-12-09）才查到真根因 —— 不在时序：本启动器是无控制台的 pythonw，
        拉子进程时若不接 stdio，子进程里 sys.stdout / sys.stderr 是 None，
        adapters/cli.py 的 main() 第一句就 .isatty() → AttributeError → 静默 rc=1。
        实测：不接 stdio 时子进程 0.2s 退 rc=1；接上后 2s 内窗口建成。
        所以这里固定把新实例的 stdout/stderr 接到 restart_child.log（留痕 + 保流有效），
        cli.main() 那边也改成容忍 None（双保险，见该处注释）。
        """
        try:
            port = int(WIN.get("port") or DEFAULT_PORT)
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) if os.name == "nt" else 0
            if runtime.is_frozen():
                # 便携 exe 没有系统 Python：用同一个 exe 的隐藏等待器模式（等旧 PID 退出 → 拉起新实例）
                subprocess.Popen([sys.executable, "--bt-restart-waiter", str(os.getpid()), str(port)],
                                 cwd=runtime.install_root(), creationflags=flags,
                                 stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 close_fds=True)
                _restart_log("clicked restart, port=%d, launching exe waiter (exe=%s)"
                             % (port, os.path.basename(sys.executable)))
                threading.Timer(0.4, self._restart_sequence).start()
                return True
            cmd = [sys.executable, os.path.join(ROOT, "main.py"), "ui", "--port", str(port)]
            launcher = (
                "import ctypes,os,subprocess,sys,time\n"
                "def log(m):\n"
                "    try:\n"
                "        p = os.path.join(os.environ.get('LOCALAPPDATA',''), 'BugTavern', 'restart.log')\n"
                "        os.makedirs(os.path.dirname(p), exist_ok=True)\n"
                "        with open(p, 'a', encoding='utf-8') as f:\n"
                "            f.write(time.strftime('%F %T') + ' [launcher] ' + m + '\\n')\n"
                "    except Exception:\n"
                "        pass\n"
                "log('start, old pid=%s' % sys.argv[2])\n"
                "h = ctypes.windll.kernel32.OpenProcess(0x00100000, False, int(sys.argv[2]))\n"
                "if h:\n"
                "    ctypes.windll.kernel32.WaitForSingleObject(h, 60000)\n"
                "    log('old process exited')\n"
                "else:\n"
                "    log('OpenProcess failed (already gone?)')\n"
                "try:\n"
                "    errlog = os.path.join(os.environ.get('LOCALAPPDATA',''),\n"
                "                          'BugTavern', 'restart_child.log')\n"
                "    ef = open(errlog, 'w', encoding='utf-8', errors='replace')\n"
                "    p = subprocess.Popen(sys.argv[3:], cwd=sys.argv[1],\n"
                "                         env=dict(os.environ, BT_RESTART='1'),\n"
                "                         stdout=ef, stderr=subprocess.STDOUT)\n"
                "    log('spawned new instance pid=%s' % p.pid)\n"
                "    time.sleep(2.5)\n"
                "    log('child status after 2.5s: %r' % p.poll())\n"
                "except Exception as e:\n"
                "    log('spawn failed: %r' % e)\n")
            subprocess.Popen([sys.executable, "-c", launcher, ROOT, str(os.getpid())] + cmd,
                             cwd=ROOT, creationflags=flags,
                             stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True)
            _restart_log("clicked restart, port=%d, launching waiter (exe=%s)"
                         % (port, os.path.basename(sys.executable)))
            threading.Timer(0.4, self._restart_sequence).start()
            return True
        except Exception as e:                     # noqa: BLE001
            return ui_text.text(WIN.get("locale"), "err.shell.restart", e=e)

    def quit_app(self):
        """设置页「退出软件」：真退出（点 × 只是收进托盘）。"""
        threading.Timer(0.2, self._restart_sequence).start()
        return True

    def set_locale(self, code=None):
        """台账 #85：界面里换了语言 → 窗口标题和托盘（悬停提示 + 菜单）跟着换，不用重启。

        只收 zh-CN / zh-TW / en（core/locales.py 归一；认不出的回落简体）。网页界面自己
        已经切好文字，这里管的是 WebView 之外、由壳画的那几样。"""
        loc = normalize_locale(code)
        WIN["locale"] = loc
        title = ui_text.product_title(loc)
        # js_api 回调在非 UI 线程：先直接给顶层 HWND 发 WM_SETTEXT（跨线程安全），
        # 再走 pywebview 的 set_title（老壳没有 / 抛错都咽掉）
        try:
            hwnd = find_window("BugTavern")
            if hwnd:
                ctypes.windll.user32.SetWindowTextW(hwnd, title)
        except Exception:                              # noqa: BLE001
            pass
        try:
            WIN["win"].set_title(title)
        except Exception:                              # noqa: BLE001  老壳没有 set_title
            pass
        tray = TRAY.get("tray")
        if tray is not None:
            tray.set_locale(loc)
        return loc

    def drag_begin(self, sx=None, sy=None):
        """标题栏按下 → 把移动交回系统（WM_NCLBUTTONDOWN / HTCAPTION → SC_MOVE 循环）。

        为什么不用「JS 记坐标 + Python 每帧 win.move()」：js_api 回调跑在非 UI 线程，
        碰 pywebview 的 WinForms 属性会静默失败/滞后 —— 用户 2026-12-04 报的
        「窗口化时拖不动」就是这条。交给 DefWindowProc 的模态移动循环，全程 C 侧跟手。
        必须 PostMessage 不能 SendMessage：SendMessage 会同步等循环返回，期间 Python
        回到解释器 → 死锁/GIL 崩。

        **关键一步（实测）**：Chromium/WebView2 在按下时握着鼠标 capture
        （GetGUIThreadInfo 里 hwndCapture = WebView2 子窗口）。直接投 WM_NCLBUTTONDOWN，
        SC_MOVE 循环一起来就被它把 capture 抢回去 → 循环立刻退出、窗口纹丝不动
        （探针实测 delta=0）。所以先给子窗口群发 WM_CANCELMODE 让它们松手，
        再投 WM_NCLBUTTONDOWN，循环才真能跑（实测 +90/+0 与注入位移相等）。

        sx/sy 只为兼容旧版 shell.js 的调用签名，不参与计算（位置以系统光标为准，
        给 0 窗口会先跳一下）。
        """
        try:
            hwnd = find_window("BugTavern")
            if os.environ.get("BT_UI_DEBUG"):
                print("[drag] 进入 drag_begin hwnd=%s max=%s" % (hex(hwnd) if hwnd else None,
                                                              self._max), flush=True)
            if not hwnd:
                return False
            if self._max:
                # 最大化状态下按标题栏 = 先还原，再让窗口跟着光标走（Windows 原生行为）
                if not self._restore_for_drag(hwnd):
                    return False
            from ctypes import wintypes as wt
            u32 = ctypes.windll.user32
            u32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                         ctypes.c_size_t, ctypes.c_ssize_t]
            u32.PostMessageW.restype = ctypes.c_bool
            _release_child_capture(u32, hwnd)
            time.sleep(0.02)                       # 让 cancel 先落地，再进移动循环
            pt = wt.POINT()
            if not u32.GetCursorPos(ctypes.byref(pt)):
                return False
            lparam = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
            ok = bool(u32.PostMessageW(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, lparam))
            if os.environ.get("BT_UI_DEBUG"):
                print("[drag] hwnd=%x cursor=%d,%d lparam=%#x post=%s" %
                      (hwnd, pt.x, pt.y, lparam, ok), flush=True)
            return ok
        except Exception:                              # noqa: BLE001
            return False

    def _restore_for_drag(self, hwnd):
        """最大化状态下拖标题栏 = 先还原成窗口化，再让窗口跟着光标走（Windows 原生行为）。

        2026-12-05 用户要求补：之前最大化时 drag_begin 直接 return False，标题栏像死的。

        还原位置口径照原生：
          · 横向按光标在标题栏里的**相对位置**等比缩放（光标在 70% 处，还原后窗口也让光标落 70%），
            否则窗口会「跳」到屏幕左上角、和手指脱节；
          · 纵向让标题栏仍然垫在光标底下（`dy` 取光标距窗口顶的距离，封顶一条标题栏高）。
        还原后把圆角与边框色恢复成窗口化外观（最大化期间它们是关掉的）。
        """
        try:
            from ctypes import wintypes as wt
            u32 = ctypes.windll.user32
            cur = _window_rect(hwnd)
            norm = self._norm
            if not cur or not norm:
                return False
            pt = wt.POINT()
            if not u32.GetCursorPos(ctypes.byref(pt)):
                return False
            ratio = (pt.x - cur[0]) / float(max(1, cur[2]))
            w, h = norm[2], norm[3]
            nx = int(round(pt.x - w * ratio))
            dpi = 1.0
            try:
                dpi = u32.GetDpiForSystem() / 96.0
            except Exception:                          # noqa: BLE001
                pass
            bar = max(1, int(round(22 * dpi)))          # 一条标题栏高（22 CSS px × DPI）
            dy = min(max(0, pt.y - cur[1]), bar)
            ny = int(pt.y - dy)
            set_round(hwnd, True)
            set_border_color(hwnd, BORDER_COLOR_NORMAL)
            set_window_rect(hwnd, (nx, ny, w, h))
            self._max = False
            UI_STATE["maxed"] = False
            if os.environ.get("BT_UI_DEBUG"):
                print("[drag] 从最大化还原 → %s（光标 %d,%d 相对 %.2f）"
                      % ((nx, ny, w, h), pt.x, pt.y, ratio), flush=True)
            return True
        except Exception:                              # noqa: BLE001
            if os.environ.get("BT_UI_DEBUG"):
                import traceback
                print("[drag] 从最大化还原失败：" + traceback.format_exc(), flush=True)
            return False

    def drag_move(self, sx=None, sy=None):
        """保留为空实现：拖动已交给系统移动循环，Python 侧不再逐帧搬窗口。"""
        return False

    def drag_end(self):
        return False

    def resize_begin(self, edge=None):
        """无边框窗口贴边拉伸（台账 #38）：JS 在边缘按下时调这里。

        做法和 drag_begin 同一思路 —— 不在 js_api 线程里每帧调 pywebview，
        而是起一个线程轮询系统光标 + 左键状态，用 SetWindowPos 直接改窗口矩形；
        左键松开就停。这样不依赖 WebView2 的 mouseup，光标拖出窗口也能继续。
        """
        edge = str(edge or "").lower()
        if edge not in ("n", "s", "e", "w", "ne", "nw", "se", "sw"):
            return False
        if self._max or self._resizing:
            return False
        try:
            hwnd = find_window("BugTavern")
            rect = _window_rect(hwnd) if hwnd else None
            if not hwnd or not rect:
                return False
            from ctypes import wintypes as wt
            u32 = ctypes.windll.user32
            pt = wt.POINT()
            if not u32.GetCursorPos(ctypes.byref(pt)):
                return False
            ox, oy = pt.x, pt.y
            dpi = 96
            try:
                dpi = u32.GetDpiForWindow(hwnd) or 96
            except Exception:                      # noqa: BLE001
                pass
            min_w = int(round(900 * dpi / 96.0))   # 与 create_window(min_size=...) 一致
            min_h = int(round(600 * dpi / 96.0))

            def run():
                try:
                    while u32.GetAsyncKeyState(0x01) & 0x8000:      # VK_LBUTTON
                        cur = wt.POINT()
                        if not u32.GetCursorPos(ctypes.byref(cur)):
                            break
                        set_window_rect(hwnd, resized_rect(
                            rect, edge, cur.x - ox, cur.y - oy, min_w, min_h))
                        time.sleep(1 / 120.0)
                finally:
                    self._resizing = False

            self._resizing = True
            threading.Thread(target=run, daemon=True).start()
            return True
        except Exception:                          # noqa: BLE001
            self._resizing = False
            return False


def _instance_names():
    """单实例作用域：默认数据目录沿用旧互斥体名；设了 BT_DATA_DIR（隔离数据 / 多台账并行）时
    用数据目录哈希分域，互不抢窗口。返回 (tag, mutex_name, window_prop_name)。"""
    d = (os.environ.get("BT_DATA_DIR") or "").strip()
    if not d:
        return "default", "Local\\BugTavern.single", "BugTavern.Instance.default"
    tag = hashlib.sha1(os.path.normcase(os.path.abspath(d)).encode("utf-8")).hexdigest()[:12]
    return tag, "Local\\BugTavern.single." + tag, "BugTavern.Instance." + tag


def _mark_instance_window() -> None:
    """给本进程的顶层窗口打上实例标记（SetPropW），供同数据目录的二次启动按标记找窗口，
    不会误认另一个数据目录（比如用户正在用的正式实例）的窗口。"""
    try:
        from ctypes import wintypes as wt
        u32 = ctypes.windll.user32
        u32.SetPropW.argtypes = [wt.HWND, wt.LPCWSTR, wt.HANDLE]
        u32.SetPropW.restype = wt.BOOL
        prop = _instance_names()[2]
        me = os.getpid()
        enum = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        deadline = time.time() + 20

        def work():
            while time.time() < deadline:
                marked = []

                def cb(hwnd, _l):
                    pid = wt.DWORD()
                    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value == me:
                        n = u32.GetWindowTextLengthW(hwnd)
                        if n:
                            buf = ctypes.create_unicode_buffer(n + 1)
                            u32.GetWindowTextW(hwnd, buf, n + 1)
                            if buf.value.startswith("BugTavern"):
                                u32.SetPropW(hwnd, prop, ctypes.c_void_p(1))
                                marked.append(hwnd)
                    return True

                try:
                    u32.EnumWindows(enum(cb), 0)
                except Exception:                  # noqa: BLE001
                    pass
                if marked:
                    return
                time.sleep(0.1)

        threading.Thread(target=work, daemon=True).start()
    except Exception:                              # noqa: BLE001
        pass


def _existing_instance(title_prefix, lenient: bool = False):
    """单实例：已经有同产品窗口就把它叫到前台，本进程直接退出（用户 2026-12-01）。

    为什么要它：三酒馆都是无边框自绘标题栏，重复启动会叠出第二个长得一模一样的窗口，
    看不出来源、也容易点错。

    - 「是不是第二个」用**命名互斥体**判（比找窗口稳：第一个实例窗口还没建出来时也分得清）；
      默认数据目录沿用旧名 `Local\\BugTavern.single`；设了 `BT_DATA_DIR` 时按目录哈希分域
      （台账 #86：便携版隔离测试 / 多台账并行不抢窗口）；
    - 第二个实例进来后找同前缀的窗口（**包括收进托盘后 IsWindowVisible=False 的**），
      先 SW_RESTORE 再 SetForegroundWindow，然后让 main() 返回 0 退出；
      设了 `BT_DATA_DIR` 时只认带同一实例标记（SetPropW）的窗口；
    - 任何一步失败都当没有限制（返回 False）——宁可多开一个窗口，也不能让程序起不来。
    - lenient=True（重启流程，BT_RESTART=1）：不等待窗口（旧实例正在退出，等不到），
      找不到就立刻放行继续启动（台账 #54 四轮：重启链路缩短到秒级）。
    """
    if sys.platform != "win32":
        return False
    try:
        from ctypes import wintypes as _wt
        k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
        tag, mutex_name, prop_name = _instance_names()
        mutex = k32.CreateMutexW(None, False, mutex_name)
        if k32.GetLastError() != 183:            # ERROR_ALREADY_EXISTS → 说明我们是第一个
            globals()["_SINGLE_MUTEX"] = mutex   # 句柄要活到进程结束，别被 GC 掉
            _restart_log("single-instance: first, ok")
            return False
        u32.GetPropW.argtypes = [_wt.HWND, _wt.LPCWSTR]
        u32.GetPropW.restype = ctypes.c_void_p
        me = os.getpid()
        found = []
        other = []                               # 无实例标记的同名窗口（兼容旧版默认实例）
        _enum = ctypes.WINFUNCTYPE(_wt.BOOL, _wt.HWND, _wt.LPARAM)

        def _cb(hwnd, _l):
            n = u32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value.startswith(title_prefix):
                    pid = _wt.DWORD()
                    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value != me:
                        if u32.GetPropW(hwnd, prop_name):
                            found.append(hwnd)
                        else:
                            other.append(hwnd)
            return True

        for _ in range(1 if lenient else 60):    # 等第一个实例把窗口建出来（lenient 不等）
            del found[:]
            del other[:]
            u32.EnumWindows(_enum(_cb), 0)
            if found:
                break
            if lenient and tag != "default":
                break
            if lenient and other:
                break
            time.sleep(0.1)
        if not found and tag == "default":
            found = other                        # 默认数据目录：兼容尚未打标记的旧实例
        if found:
            u32.ShowWindow(found[0], 9)          # SW_RESTORE（最小化/收进托盘都能叫回）
            u32.SetForegroundWindow(found[0])
            _restart_log("single-instance: found existing window, activating")
            return True
        # 台账 #54（2026-12-08 用户：设置里点重启，关了没重开）：
        # 互斥体在、窗口却找不到 = 旧进程还没退干净（残留互斥体）或早就没了。
        # 以前这里照样 return True → 新实例静默退出。宁可多开一个窗口，
        # 也不能让程序起不来（与本函数 docstring 的口径一致）。
        _restart_log("single-instance: mutex present but no window, continuing startup")
        return False
    except Exception:                            # noqa: BLE001
        return False


def apply_window_icon(delay: float = 1.0) -> None:
    """把 bugtavern.ico 贴到窗口/任务栏（无边框窗口没有系统标题栏，图标只在任务栏与 Alt-Tab 用）。

    两个实测坑（2026-12-01）：
      · 必须声明 restype/argtypes：64 位下 HICON 默认按 c_int 截断，窗口图标没设上，
        任务栏显示的是 pythonw.exe 的图标；
      · 按标题找真正挂在桌面上的顶层窗口，别赌 `window.native.Handle` 一定是它。
    """

    def work():
        try:
            ico = icon_path()
            if not ico:
                return
            time.sleep(delay)
            hwnd = find_window("BugTavern")
            if not hwnd:
                return
            from ctypes import wintypes as wt
            u32 = ctypes.windll.user32
            u32.LoadImageW.restype = ctypes.c_void_p
            u32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT,
                                       ctypes.c_int, ctypes.c_int, wt.UINT]
            u32.SendMessageW.restype = ctypes.c_void_p
            u32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            big = u32.LoadImageW(None, ico, 1, 32, 32, 0x10)     # IMAGE_ICON, LR_LOADFROMFILE
            small = u32.LoadImageW(None, ico, 1, 16, 16, 0x10)
            if big:
                u32.SendMessageW(hwnd, 0x0080, 1, big)           # WM_SETICON, ICON_BIG
            if small:
                u32.SendMessageW(hwnd, 0x0080, 0, small)         # WM_SETICON, ICON_SMALL
        except Exception:
            pass

    threading.Thread(target=work, daemon=True).start()


def find_window(title_prefix: str) -> int:
    """按窗口标题前缀找本进程的顶层窗口 HWND（0 = 没找到）。

    pywebview 的 `window.native.Handle` 拿到的是 WinForms Form，而真正挂在桌面上的
    顶层窗口未必是它；设 DWM 属性必须打在**可见的那个顶层窗口**上才有用（实测踩过）。
    只认本进程 PID：同一台机器可能并行着别的数据目录（BT_DATA_DIR）的实例。
    """
    try:
        from ctypes import wintypes as wt
        u32 = ctypes.windll.user32
        me = os.getpid()
        found = []
        enum = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def cb(hwnd, _l):
            pid = wt.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value != me:
                return True
            n = u32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value.startswith(title_prefix):
                    found.append(hwnd)
            return True

        u32.EnumWindows(enum(cb), 0)
        return found[0] if found else 0
    except Exception:                             # noqa: BLE001
        return 0


def ensure_taskbar_minimize(title: str = "BugTavern", delay: float = 1.0,
                            timeout: float = 90.0) -> None:
    """台账 #57/#65（用户）：顶层时点任务栏图标应收起最小化。

    Explorer 只在窗口带 WS_MINIMIZEBOX | WS_SYSMENU 时才把任务栏点击当
    「最小化切换」发给窗口（发 WM_SYSCOMMAND/SC_MINIMIZE，DefWindowProc 要求
    这两位才会真的最小化）。pywebview 的无边框窗这两位被摘掉了，补回去；
    标题栏本来就没有（frameless），视觉无影响，只是让任务栏行为恢复正常。

    #65 补丁：原来只等 1s 找一次窗口——WebView2 冷启动/后端拉起慢的时候窗口还没建出来，
    这一次就白等了，样式永远补不上（用户那边表现就是「有时能收、有时不收」）。
    改成一直找到为止（最多 timeout 秒），并连续几次确认样式没被 WinForms 改回去。
    """
    def work():
        try:
            time.sleep(delay)
            u32 = ctypes.windll.user32
            deadline = time.time() + timeout
            stable = 0
            while time.time() < deadline:
                hwnd = find_window(title)
                if hwnd:
                    style = u32.GetWindowLongW(hwnd, -16) & 0xFFFFFFFF
                    want = style | 0x00020000 | 0x00080000   # WS_MINIMIZEBOX | WS_SYSMENU
                    if want != style:
                        u32.SetWindowLongW(hwnd, -16, want)
                        # SWP_NOMOVE|NOSIZE|NOZORDER|FRAMECHANGED
                        u32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0037)
                        stable = 0
                        if os.environ.get("BT_UI_DEBUG"):
                            print("[taskbar] hwnd=%x style %x -> %x"
                                  % (hwnd, style, want), flush=True)
                    else:
                        stable += 1
                        if stable >= 3:                  # 连续 3 次（≈1.5s）没被改回去
                            return
                time.sleep(0.5)
        except Exception:                            # noqa: BLE001
            pass

    threading.Thread(target=work, daemon=True).start()


def round_window(delay: float = 1.2) -> None:
    """DWM 圆角 + 统一边框色（#241E18），与其它酒馆保持一致（用户 2026-12-01 2a）。

    两个实测坑：
      · 首次设置常常赶在窗口真出来/被激活之前 → 属性设了但 DWM 不重画边框，
        要反复设几次并补一发 SWP_FRAMECHANGED 逼它重画；
      · `window.native.Handle` 不是桌面上那个顶层窗口 → 一律按标题找 HWND。
    """
    def work():
        try:
            time.sleep(delay)
            u32 = ctypes.windll.user32
            done = 0
            for _ in range(40):
                if UI_STATE["maxed"]:                  # 最大化期间是方角，别补圆角
                    time.sleep(0.5)
                    continue
                hwnd = find_window("BugTavern")
                rect = None
                if hwnd:
                    from ctypes import wintypes as wt
                    rr = wt.RECT()
                    u32.GetWindowRect(hwnd, ctypes.byref(rr))
                    rect = (rr.left, rr.top, rr.right - rr.left, rr.bottom - rr.top)
                if rect and rect[0] > -1000 and rect[2] > 100:      # 跳过还没显示/已最小化的窗口
                    done += 1
                    hr1 = set_round(hwnd, True)
                    u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FRAMECHANGED | SWP_NOZORDER | SWP_NOSIZE | SWP_NOMOVE)
                    if os.environ.get("BT_UI_DEBUG"):
                        print("[round] hwnd=%x rect=%s hr_corner=%s" % (hwnd, rect, hr1), flush=True)
                    if done >= 8:
                        break
                time.sleep(0.5)
        except Exception as e:                              # noqa: BLE001
            if os.environ.get("BT_UI_DEBUG"):
                print("[round] failed: %r" % (e,), flush=True)

    threading.Thread(target=work, daemon=True).start()


def restart_waiter_main(argv) -> int:
    """便携 exe 的重启等待器（`BugTavern.exe --bt-restart-waiter <old_pid> <port>`）。

    无系统 Python 可借，所以由 exe 自己扮演旧版 `-c` 启动器：等旧进程真正退出（最多 60s）→
    用 BT_RESTART=1 拉起 `BugTavern.exe ui --port <port>`，输出接 restart_child.log，
    每一步写 restart.log（与源码版同一套口径，见 GuiApi.restart_app）。
    """
    try:
        old_pid = int(argv[0])
        port = int(argv[1])
    except Exception:                              # noqa: BLE001
        return 2

    def log(m):
        try:
            p = runtime.restart_log_path()
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " [exe-launcher] " + str(m) + "\n")
        except Exception:                          # noqa: BLE001
            pass

    log("start, old pid=%d port=%d" % (old_pid, port))
    try:
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        h = k32.OpenProcess(0x00100000, False, old_pid)        # SYNCHRONIZE
        if h:
            k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            k32.WaitForSingleObject(h, 60000)
            log("old process exited")
        else:
            log("OpenProcess failed (already gone?)")
    except Exception as e:                         # noqa: BLE001
        log("wait failed: %r" % (e,))
    try:
        errlog = runtime.restart_child_log_path()
        os.makedirs(os.path.dirname(errlog), exist_ok=True)
        exe = sys.executable
        with open(errlog, "w", encoding="utf-8", errors="replace") as ef:
            p = subprocess.Popen([exe, "ui", "--port", str(port)],
                                 cwd=runtime.install_root(),
                                 env=dict(os.environ, BT_RESTART="1"),
                                 stdin=subprocess.DEVNULL, stdout=ef, stderr=subprocess.STDOUT)
        log("spawned new instance pid=%s" % p.pid)
        time.sleep(2.5)
        log("child status after 2.5s: %r" % p.poll())
    except Exception as e:                         # noqa: BLE001
        log("spawn failed: %r" % (e,))
    return 0


def main(argv=None) -> int:
    enable_dpi_awareness()
    _ensure_stdio()
    import argparse
    ap = argparse.ArgumentParser(prog="bt ui")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args(argv)
    _restart = os.environ.get("BT_RESTART") == "1"
    _restart_log("ui start pid=%d port=%d restart=%s" % (os.getpid(), a.port, _restart))
    if _existing_instance("BugTavern", lenient=_restart):
        _restart_log("ui exit: another instance took over")
        return 0
    port = a.port
    loc = shell_locale()                            # 台账 #85：界面语言（设置里的 locale）
    if sys.platform == "win32":
        # 台账 #86：桌面窗口依赖系统的 WebView2 运行时；缺失时先说明、经同意再下载校验安装（原生对话框）
        from adapters import webview2
        if not webview2.ensure_runtime(loc):
            _restart_log("ui exit: WebView2 runtime missing (declined / install failed)")
            return 1
    print("[ui] start port=%d" % port, flush=True)

    try:
        import webview
    except ImportError:
        _restart_log("ui exit: pywebview missing")
        print("缺 pywebview：.venv\\Scripts\\python.exe -m pip install pywebview")
        return 1

    proc = None
    if not alive(port):
        _t0 = time.time()
        proc = _spawn_backend(port)
        for _ in range(200):                     # 最多等 30s（台账 #54：重启时旧服务松口要时间）
            if alive(port):
                break
            time.sleep(0.15)
        if not alive(port):
            _restart_log("ui exit: backend failed on port %d after %.1fs"
                         % (port, time.time() - _t0))
            print("后台服务没起来（端口 %d）" % port)
            return 1
        _restart_log("backend started in %.1fs" % (time.time() - _t0))
    else:
        _restart_log("backend already alive on port %d" % port)

    WIN["proc"] = proc
    WIN["port"] = port
    _restart_log("instance start pid=%d port=%d" % (os.getpid(), port))
    WIN["locale"] = loc
    title = ui_text.product_title(WIN["locale"])
    dark_titlebar(title)
    ensure_taskbar_minimize("BugTavern")            # 台账 #57：任务栏点击切换最小化
    print("[ui] creating window -> http://127.0.0.1:%d" % port, flush=True)
    url = "http://127.0.0.1:%d/?shell=gui" % port
    api = GuiApi()
    # hidden=True + 深色底：不这样 Chromium 会先画一版白底，用户看到的是「大白框闪一下」。
    # 页面 loaded 之后再 show；拿不到 events 就用 start 回调兜底（老版 pywebview 没有 events）。
    win = webview.create_window(title, url,
                                width=1280, height=840, min_size=(900, 600),
                                hidden=True, background_color="#15100c",
                                frameless=True, easy_drag=False, js_api=api)
    WIN["win"] = win
    _restart_log("window created")
    _mark_instance_window()                         # 台账 #86：给本实例窗口打标记（隔离数据目录的二次启动用）
    apply_window_icon()
    round_window()

    # ---- 台账 #48：后台服务看门狗 ----
    # 壳对「端口上已有的服务」是复用不接管（proc=None）；那个进程一旦被人停掉或自己崩了，
    # 页面点刷新就是 ERR_CONNECTION_REFUSED 错误页，只能重启软件。看门狗每 3s 探一次，
    # 端口空了就自己拉起服务并把窗口导回页面（错误页也会被顶掉），壳从此自愈。
    def _watchdog():
        while not WIN.get("quit"):
            time.sleep(3)
            try:
                if WIN.get("quit") or alive(port):
                    continue
                p = _spawn_backend(port)
                for _ in range(60):
                    if WIN.get("quit"):
                        return
                    if alive(port):
                        WIN["proc"] = p          # 现在归我们管：关窗时一并停掉
                        try:
                            win.load_url(url)    # 错误页 / 旧页面统一导回
                        except Exception:        # noqa: BLE001
                            pass
                        break
                    time.sleep(0.15)
            except Exception:                    # noqa: BLE001
                pass

    threading.Thread(target=_watchdog, daemon=True).start()

    def _show_when_ready(*_a):
        def go():
            for _ in range(40):                     # 最多等 4s，等不到也照样显示，不能把窗口卡死
                try:
                    win.show()
                    return
                except Exception:                   # noqa: BLE001
                    time.sleep(0.1)
        threading.Thread(target=go, daemon=True).start()

    try:
        win.events.loaded += _show_when_ready       # 页面加载完 → 显示（pywebview ≥3.4）
    except Exception:                               # noqa: BLE001
        pass
    # 托盘常驻（2026-11-30）：× = 收进托盘；菜单「退出」才真结束
    def _start_tray():
        try:
            from adapters.tray import Tray
            t = Tray(title, os.path.join(ROOT, "bugtavern.ico"),
                     on_show=lambda: win.show(),
                     on_quit=lambda: win.destroy(), locale=WIN["locale"])
            t.start()
            TRAY["tray"] = t
        except Exception as e:                     # noqa: BLE001
            print("[ui] 托盘没起来（不影响正常使用）：%s" % e, flush=True)
            TRAY["tray"] = None

    print("[ui] webview.start()", flush=True)
    # icon= 交给 pywebview 在建窗时就设 Form.Icon（否则默认取 pythonw.exe 的图标，
    # 任务栏就是 Python 图标）；ctypes 的 apply_window_icon 只做兜底刷新。
    _restart_log("webview.start()")
    webview.start(lambda w: (_show_when_ready(), _start_tray()), (win,),
                  debug=a.debug, icon=icon_path() or None)
    _restart_log("webview.start() returned, exiting")
    try:
        if TRAY.get("tray") is not None:
            TRAY["tray"].stop()
    except Exception:                              # noqa: BLE001
        pass
    if proc:
        proc.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
