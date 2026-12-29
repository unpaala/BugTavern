# -*- coding: utf-8 -*-
"""UI 回归共用：node + headless Edge 驱动（没装 node 或 Edge 时调用方跳过）。"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DRIVER = os.path.join(HERE, "_ui_layout_driver.js")
EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def edge_path() -> str:
    for p in EDGE_CANDIDATES:
        if os.path.isfile(p):
            return p
    return ""


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        return


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def run_ui_driver(mode: str, ms, root: str, timeout: int = 90,
                  driver: str | None = None, extra_env: dict | None = None) -> dict:
    node = shutil.which("node")
    edge = edge_path()
    if not node or not edge:
        raise RuntimeError("no node/edge")
    from adapters.http import make_handler
    from adapters.web_api import Api
    httpd = QuietServer(("127.0.0.1", 0), make_handler(Api(ms)))
    port = int(httpd.server_address[1])
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    try:
        env = dict(os.environ)
        real_profile = ((os.environ.get("HOMEDRIVE") or "")
                        + (os.environ.get("HOMEPATH") or "")).strip()
        for k in ("BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR", "BT_WEBVIEW2_LOG"):
            env.pop(k, None)
        edge_env = os.path.join(root, "edge_env")
        for k in ("LOCALAPPDATA", "APPDATA", "HOME", "TEMP", "TMP"):
            d = os.path.join(edge_env, k.lower())
            os.makedirs(d, exist_ok=True)
            env[k] = d
        if real_profile:
            env["USERPROFILE"] = real_profile
        env.update({
            "EDGE": edge,
            "BT_URL": "http://127.0.0.1:%d/" % port,
            "BT_MODE": str(mode),
            "BT_CDP_PORT": str(free_port()),
            "BT_PROFILE": os.path.join(root, "edge_profile_%s" % mode),
            "PYTHONUTF8": "1",
        })
        if extra_env:
            env.update({str(k): str(v) for k, v in extra_env.items()})
        r = subprocess.run([node, driver or DRIVER], env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        assert r.returncode == 0, "UI 驱动失败：\n%s\n%s" % (r.stdout, r.stderr)
        return json.loads((r.stdout or "").strip())
    finally:
        try:
            httpd.shutdown()
            httpd.server_close()
        finally:
            th.join(timeout=3)


def make_base_fixture(with_bob: bool = False):
    """隔离数据：alice（系统管理员，remembered）+ 项目 Demo + 一张卡。"""
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    us = UserSettings()
    us.save(user_name="alice")
    ms = MultiStore(Workspaces(), settings=us)
    if with_bob:
        ms.add_user("bob")
    with ms.actor_scope("alice"):
        ms.add_project(Project(code="Demo", name="Demo"))
        if with_bob:
            ms.add_member("Demo", "bob")
    ticks = [0]

    def now():
        ticks[0] += 1
        return "2026-12-29T23:30:%02d" % (ticks[0] % 60)

    return ms, ItemBoard(ms, now)
