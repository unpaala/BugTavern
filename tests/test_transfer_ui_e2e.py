# -*- coding: utf-8 -*-
""" UI 实测（实际入口）：隔离数据 + 本地 HTTP + node 驱动 headless Edge（CDP）。

覆盖真实浏览器从登录、打开源卡、点「转移…」选目标、二次确认，到源卡只读横幅 / 跳转目标卡、
目标卡来源横幅 + 历史来源标签 + 可编辑表单 + 目标附件 URL、列表行标记的完整链路。
没装 node 或 Edge 时跳过（纯 Python 环境不拖累）。不碰真实配置 / 台账。
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                               # noqa: E402
from test_transfer import (PNG, _attach, _card, _close,       # noqa: E402
                              _make_fixture)

DRIVER = os.path.join(HERE, "_ui_transfer_driver.js")
EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def _edge() -> str:
    for p in EDGE_CANDIDATES:
        if os.path.isfile(p):
            return p
    return ""


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # 浏览器关闭调试实例时可能直接 reset 连接；不是测试失败
        return


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def test_ui_browser_e2e_transfer_flow():
    node = shutil.which("node")
    edge = _edge()
    if not node or not edge:
        print("（没装 node 或 Edge，UI 浏览器实测跳过）")
        return
    from adapters.http import make_handler
    from adapters.web_api import Api

    with isolated_env(data_dir=True, repo_root=True) as root:
        fx = _make_fixture()
        ms = fx.ms
        httpd = None
        try:
            _card(fx, "S", "源项目旧卡", actor="carol", owner="carol")       # S#1
            c2 = _card(fx, "S", "UI 待转移卡", actor="carol", owner="carol",
                       tags=("ui",), description="相对引用 #1，见 [shot.png]")  # S#2
            metas = _attach(fx, c2.id, "S", "carol", [
                {"name": "shot.png", "mime": "image/png", "data": PNG}])
            fx.board.comment(c2.id, "带图评论 [shot.png]", actor="carol",
                             attachments=metas, project="S")
            fx.board.comment(c2.id, "bob 的评论", actor="bob", project="S")
            # 目标仓库 T 先不放卡 → 转移过去的新号是 #1
            httpd = _QuietServer(("127.0.0.1", 0), make_handler(Api(ms)))
            port = int(httpd.server_address[1])
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            try:
                env = dict(os.environ)
                # Edge 在 Windows 上拒绝 USERPROFILE 被改到临时目录的启动环境（拿不到
                # 已知文件夹路径）；其余可写目录（LOCALAPPDATA / APPDATA / HOME / TEMP）
                # 仍指到本次临时目录，USERPROFILE 用系统原路径（不写配置）。
                real_profile = ((os.environ.get("HOMEDRIVE") or "")
                                + (os.environ.get("HOMEPATH") or "")).strip()
                for k in ("BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR",
                          "BT_WEBVIEW2_LOG"):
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
                    "BT_CDP_PORT": str(_free_port()),
                    "BT_PROFILE": os.path.join(root, "edge_profile"),
                    "PYTHONUTF8": "1",
                })
                r = subprocess.run([node, DRIVER], env=env, capture_output=True,
                                   text=True, encoding="utf-8", errors="replace",
                                   timeout=90)
                assert r.returncode == 0, "UI 驱动失败：\n%s\n%s" % (r.stdout, r.stderr)
                got = json.loads((r.stdout or "").strip())
            finally:
                httpd.shutdown()
                httpd.server_close()
                th.join(timeout=3)
                httpd = None

            before = got["before"]
            assert before["button"] is True and before["disabled"] is False, before
            assert before["hasComposer"] is True and before["tlCount"] >= 3, before
            assert "转移到其他仓库" in got["pickText"] and "Source#2" in got["pickText"]
            assert "确认转移卡片" in got["confirmText"] and "Target" in got["confirmText"]

            src = got["source"]
            assert src["movedTo"] == "T" and src["movedToId"] == "#1", src
            assert "Target#1" in src["banner"] and "##" not in src["banner"], src["banner"]
            assert "只读" in src["banner"], src["banner"]
            assert src["hasComposer"] is False and src["hasUpdateForm"] is False, src
            assert src["openBtn"] is True, "源卡应有明确的「打开目标卡」跳转按钮"
            assert "transfer" in src["tlKinds"], src["tlKinds"]
            assert any("p=S" in u for u in src["attUrls"]), src["attUrls"]

            tgt = got["target"]
            assert (tgt["project"], tgt["id"], tgt["movedFrom"], tgt["movedFromId"]) == (
                "T", "#1", "S", "#2"), tgt
            assert "Source#2" in tgt["banner"] and "##" not in tgt["banner"], tgt["banner"]
            assert "来源仓库 Source" in tgt["banner"], tgt["banner"]
            assert tgt["hasComposer"] is True and tgt["hasUpdateForm"] is True, tgt
            assert len(tgt["originTags"]) == 3 and all("S#2" in t for t in tgt["originTags"]), \
                tgt["originTags"]
            assert any("p=T" in u for u in tgt["attUrls"]), tgt["attUrls"]
            copied = [e for e in tgt["events"] if e["origin"] == "S"]
            assert len(copied) == 3 and all(e["oid"] == "#2" for e in copied), tgt["events"]
            assert "##" not in tgt["detailText"], "详情里不能出现双井号引用"

            rows = got["rows"]
            assert "T#1" in rows["out"] and "S#2" in rows["inn"], rows
            assert "##" not in rows["out"] and "##" not in rows["inn"], rows
        finally:
            if httpd is not None:
                try:
                    httpd.shutdown()
                    httpd.server_close()
                except Exception:                         # noqa: BLE001
                    pass
            _close(ms)


if __name__ == "__main__":
    test_ui_browser_e2e_transfer_flow()
    print("✓ test_ui_browser_e2e_transfer_flow")
