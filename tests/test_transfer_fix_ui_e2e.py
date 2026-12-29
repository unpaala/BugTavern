# -*- coding: utf-8 -*-
""" UI 实测（headless Edge + CDP）：相对 #N 真实可点击导航、历史标记按字面显示、
撤销目标权限后无跳转/无泄漏、目标仓看来源仓不可见时脱敏，以及三语键表在浏览器里可用。

隔离临时数据 + 本地 HTTP；没装 node 或 Edge 时跳过。不碰真实配置 / 台账。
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
from test_transfer import _card, _close, _make_fixture        # noqa: E402

DRIVER = os.path.join(HERE, "_ui_transfer_fix_driver.js")
DESCRIPTION_MARKER = "<bt-history-description>描述原文</bt-history-description>"
COMMENT_MARKER = "<bt-history-comment>评论原文</bt-history-comment>"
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
        return


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def test_ui_reference_navigation_literal_history_and_hidden_metadata():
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
            _card(fx, "S", "被引用源卡", actor="carol", owner="carol")       # S#1
            _card(fx, "S", "引用转移卡", actor="carol", owner="carol",
                  description=f"旧描述见 #1 和 {DESCRIPTION_MARKER}")  # S#2
            fx.board.comment("#2", f"旧评论见 #1 和 {COMMENT_MARKER}",
                             actor="carol", project="S")
            httpd = _QuietServer(("127.0.0.1", 0), make_handler(Api(ms)))
            port = int(httpd.server_address[1])
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            shot = os.path.join(root, "target-refs.png")
            try:
                env = dict(os.environ)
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
                    "BT_SHOT_TARGET": shot,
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

            vis = got["visible"]
            assert vis["project"] == "T" and vis["id"] == "#1", vis
            assert vis["descAnchor"] and vis["commentAnchor"], vis
            assert DESCRIPTION_MARKER in vis["descriptionText"], vis
            assert COMMENT_MARKER in vis["commentText"], vis
            assert not vis["hasDescriptionMarkerElement"], vis
            assert not vis["hasCommentMarkerElement"], vis
            assert len(vis["links"]) >= 2, vis["links"]
            for lk in vis["links"]:
                assert lk["project"] == "S" and lk["id"] == "#1", lk
                assert lk["href"] == "?project=S&id=%231", lk
            for lk in vis["links"]:
                assert lk["text"] == "#1", lk

            assert got["afterDescClick"]["project"] == "S"
            assert got["afterDescClick"]["id"] == "#1"
            assert "被引用源卡" in got["afterDescClick"]["title"], got["afterDescClick"]
            assert got["afterCommentClick"]["project"] == "S"
            assert got["afterCommentClick"]["id"] == "#1"
            assert "被引用源卡" in got["afterCommentClick"]["title"], got["afterCommentClick"]

            hs = got["hiddenSource"]
            assert hs["movedTo"] == "" and hs["openBtn"] is False, hs
            assert "目标仓库当前不可见" in hs["banner"], hs["banner"]
            assert "Target" not in hs["banner"] and "T#1" not in hs["banner"], hs
            assert hs["rowOut"] == "已转出", hs["rowOut"]
            assert hs["hasTargetMeta"] is False, hs

            ht = got["hiddenTarget"]
            assert ht["movedFrom"] == "", ht
            assert "来源仓库当前不可见" in ht["banner"], ht["banner"]
            assert "Source" not in ht["banner"] and "S#1" not in ht["banner"], ht
            assert ht["origins"] and all(x == "原仓库" for x in ht["origins"]), ht["origins"]
            assert ht["links"] == [], ht["links"]
            assert ht["rowIn"] == "来自原仓库", ht["rowIn"]
            assert ht["hasSourceMeta"] is False, ht
            assert got["forbidden"] == 403, got["forbidden"]

            loc = got["locales"]
            assert set(loc) == {"zh-CN", "zh-TW", "en"}
            assert loc["zh-CN"]["outHidden"] == "已正式转出（目标仓库当前不可见）"
            assert loc["zh-TW"]["outHidden"] == "已正式轉出（目標倉庫目前不可見）"
            assert loc["en"]["outHidden"].startswith("Formally moved out")
            assert loc["en"]["refJump"] == "Open reference S#1"
            assert all(v["originHidden"] for v in loc.values())
            assert os.path.isfile(shot) and os.path.getsize(shot) > 1000
        finally:
            if httpd is not None:
                try:
                    httpd.shutdown()
                    httpd.server_close()
                except Exception:                         # noqa: BLE001
                    pass
            _close(ms)


if __name__ == "__main__":
    test_ui_reference_navigation_literal_history_and_hidden_metadata()
    print("✓ test_ui_reference_navigation_literal_history_and_hidden_metadata")
