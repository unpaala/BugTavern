# -*- coding: utf-8 -*-
"""☆外部：代码指纹 —— 「磁盘上现在的代码」和「正在跑的那份」是不是同一版。

台账 #76 复盘（2026-12-15 用户）：「在仓库设置里操作不能成功，只是没有报改名的错误。标签并没有合并。」
查清了：面板一直开着，后台服务还是前一天启动的那份旧代码 —— 页面刷新后拿到的是新的界面脚本，
接口却还是旧的，于是同一个操作「没报改名错、也没合并」。

给两样东西各算一个指纹（短哈希：变了就一定不同，没变就一定相同）：
    backend()   后台服务会加载的 Python：core/ 与 adapters/ 下的 .py（含桌面壳 gui.py）
    ui()        界面静态文件：adapters/ui/ 下的 .html / .js / .css / .json（每个请求现读盘、不缓存；
                .json 是三语键表 i18n.json，台账 #85）
后台服务启动时记下当时的 backend()，`/api/health` 同时给出「启动时」和「磁盘上现在」：
  · 界面一对比就知道连着的后台服务是不是落后于磁盘上的代码 → 顶上挂提示条让用户重启；
  · 桌面壳重启时也靠它认出端口上那个服务是旧代码（不是自己起的也停掉，见 gui.py）。
"""
from __future__ import annotations

import hashlib
import os
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BACKEND_DIRS = ("core", "adapters")
BACKEND_EXT = (".py",)
UI_DIRS = ("adapters/ui",)
UI_EXT = (".html", ".js", ".css", ".json")

_SKIP_DIRS = {"__pycache__", ".git", "node_modules"}
_cache: dict[str, tuple[tuple[int, int], str]] = {}
_lock = threading.Lock()


def _file_digest(path: str) -> str:
    """单文件内容哈希；文件没改（mtime / 大小没变）就用上次算的 —— /api/health 会被反复问。"""
    st = os.stat(path)
    sig = (st.st_mtime_ns, st.st_size)
    with _lock:
        hit = _cache.get(path)
    if hit is not None and hit[0] == sig:
        return hit[1]
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    d = h.hexdigest()[:16]
    with _lock:
        _cache[path] = (sig, d)
    return d


def fingerprint(dirs, exts, root: str | None = None) -> str:
    """目录下这些后缀的文件 → 一个短指纹（按相对路径排序逐个汇总）。"""
    base_root = ROOT if root is None else root
    h = hashlib.sha1()
    count = 0
    for rel_dir in dirs:
        base = os.path.join(base_root, *rel_dir.split("/"))
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
            for fn in sorted(filenames):
                if not fn.endswith(tuple(exts)):
                    continue
                p = os.path.join(dirpath, fn)
                try:
                    digest = _file_digest(p)
                except OSError:
                    continue
                h.update(os.path.relpath(p, base_root).replace("\\", "/").encode("utf-8"))
                h.update(b"=" + digest.encode("ascii") + b"\n")
                count += 1
    return "%s:%d" % (h.hexdigest()[:12], count)


def backend() -> str:
    """后台服务会加载的 Python 的指纹（core/ + adapters/ 的 .py）。"""
    from adapters import runtime
    if runtime.is_frozen():                     # 便携版代码打在 exe 里：固定指纹，不触发“已更新”提示
        from core.version import __version__
        return "frozen:" + __version__
    return fingerprint(BACKEND_DIRS, BACKEND_EXT)


def ui() -> str:
    """界面静态文件的指纹（adapters/ui/ 的 .html / .js / .css / .json）。"""
    from adapters import runtime
    if runtime.is_frozen():
        from core.version import __version__
        return "frozen:" + __version__
    return fingerprint(UI_DIRS, UI_EXT)
