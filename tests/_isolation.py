# -*- coding: utf-8 -*-
"""测试环境隔离与哨兵工具。

所有测试（直接运行或 tests/run_all.py 全量入口）都从父进程 / 测试自身把
LOCALAPPDATA、APPDATA、USERPROFILE/HOME 与数据路径（BT_DATA_DIR / BT_REPOSITORY_ROOT）
指到临时目录；外层模拟「真实默认目录」放哨兵文件 / 哨兵 TT 库，用前后哈希证明测试没有碰它。
"""
from __future__ import annotations

import contextlib
import gc
import hashlib
import os
import sqlite3
import tempfile

KEYS = ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME",
        "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR", "BT_WEBVIEW2_LOG")


@contextlib.contextmanager
def isolated_env(*, data_dir: bool = False, repo_root: bool = False):
    """临时 LOCALAPPDATA / APPDATA / USERPROFILE(HOME，含 Desktop) 与数据路径；退出恢复。"""
    old = {k: os.environ.get(k) for k in KEYS}
    with tempfile.TemporaryDirectory(prefix="bt_iso_") as root:
        local = os.path.join(root, "localappdata")
        roaming = os.path.join(root, "roaming")
        home = os.path.join(root, "home")
        os.makedirs(local)
        os.makedirs(roaming)
        os.makedirs(os.path.join(home, "Desktop"))      # SHGetKnownFolderPath(Desktop) 需要
        os.environ["LOCALAPPDATA"] = local
        os.environ["APPDATA"] = roaming
        os.environ["USERPROFILE"] = home
        os.environ["HOME"] = home
        for k in ("BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR", "BT_WEBVIEW2_LOG"):
            os.environ.pop(k, None)
        if data_dir:
            d = os.path.join(root, "data")
            os.makedirs(d)
            os.environ["BT_DATA_DIR"] = d
        if repo_root:
            r = os.path.join(root, "repos")
            os.makedirs(r)
            os.environ["BT_REPOSITORY_ROOT"] = r
        try:
            yield root
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            gc.collect()


@contextlib.contextmanager
def env_at_outer(root: str):
    """把当前进程环境指到给定的外层模拟真实目录（用哨兵验证不被碰）。"""
    old = {k: os.environ.get(k) for k in KEYS}
    os.environ["LOCALAPPDATA"] = os.path.join(root, "localappdata")
    os.environ["APPDATA"] = os.path.join(root, "roaming")
    os.environ["USERPROFILE"] = os.path.join(root, "home")
    os.environ["HOME"] = os.path.join(root, "home")
    for k in ("BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR", "BT_WEBVIEW2_LOG"):
        os.environ.pop(k, None)
    try:
        yield root
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        gc.collect()


def snapshot_tree(root: str) -> dict:
    """目录树内容指纹：相对路径 → sha256（目录记 'dir'）；不存在返回 {}。"""
    out = {}
    if not os.path.isdir(root):
        return out
    for dp, _dn, fns in os.walk(root):
        rel = os.path.relpath(dp, root)
        if rel != ".":
            out[os.path.normcase(rel) + os.sep] = "dir"
        for fn in fns:
            p = os.path.join(dp, fn)
            with open(p, "rb") as f:
                out[os.path.normcase(os.path.join(rel, fn))] = hashlib.sha256(
                    f.read()).hexdigest()
    return out


def make_outer_sentinel(root: str) -> str:
    """在外层模拟真实默认目录里放哨兵：文本文件 + 一个已有的哨兵 TT 库（合法 SQLite）。

新默认 `localappdata/BugTavern_System`（system.db + log/）与旧版默认
 `localappdata/BugTavern`（兼容沿用）都放哨兵，任何测试泄漏都能被前后哈希抓到。
    """
    bt = os.path.join(root, "localappdata", "BugTavern")
    os.makedirs(os.path.join(bt, "logs"), exist_ok=True)
    os.makedirs(os.path.join(bt, "projects", "TT"), exist_ok=True)
    bt_sys = os.path.join(root, "localappdata", "BugTavern_System")
    os.makedirs(os.path.join(bt_sys, "log"), exist_ok=True)
    os.makedirs(os.path.join(bt_sys, "projects", "TT"), exist_ok=True)
    os.makedirs(os.path.join(root, "roaming"), exist_ok=True)
    os.makedirs(os.path.join(root, "home", "Desktop"), exist_ok=True)
    for rel, text in (
        ("localappdata/BugTavern/SENTINEL.txt", "SENTINEL-DEFAULT\n"),
        ("localappdata/BugTavern/restart.log", "SENTINEL-RESTART\n"),
        ("localappdata/BugTavern/restart_child.log", "SENTINEL-CHILD\n"),
        ("localappdata/BugTavern/logs/ui.log", "SENTINEL-UI\n"),
        ("localappdata/BugTavern_System/SENTINEL.txt", "SENTINEL-SYSTEM\n"),
        ("localappdata/BugTavern_System/log/restart.log", "SENTINEL-SYS-RESTART\n"),
        ("localappdata/BugTavern_System/log/ui.log", "SENTINEL-SYS-UI\n"),
        ("roaming/SENTINEL.txt", "SENTINEL-ROAMING\n"),
        ("home/SENTINEL.txt", "SENTINEL-HOME\n"),
    ):
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
    for db in (os.path.join(bt, "projects", "TT", "issues.db"),
               os.path.join(bt_sys, "projects", "TT", "issues.db")):
        c = sqlite3.connect(db)
        try:
            c.executescript(
                "CREATE TABLE sentinel(k TEXT);"
                "INSERT INTO sentinel VALUES ('TT-SENTINEL');")
            c.commit()
        finally:
            c.close()
    return bt
