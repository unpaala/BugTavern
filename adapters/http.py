# -*- coding: utf-8 -*-
"""☆外部：本地 HTTP（只监听 127.0.0.1）：静态 UI + JSON API。纯标准库。"""
from __future__ import annotations

import json
import mimetypes
import os
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .web_api import Api

UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")


def make_handler(api: Api):
    class Handler(BaseHTTPRequestHandler):
        server_version = "BugTavern/0.1"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            if getattr(self.server, "verbose", False):
                print("[bt] " + fmt % args)

        def _send(self, code, body: bytes, ctype="application/json; charset=utf-8", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _fail(self, e: Exception):
            """兜底：handler 里任何没接住的异常都要变成一条 JSON 错误。

 否则连接会被直接掐断，前端 fetch 只会报 "Failed to fetch"，看不到原因。
            """
            import traceback
            traceback.print_exc()
            body = json.dumps({"error": "内部错误：%s: %s" % (type(e).__name__, e)},
                              ensure_ascii=False).encode("utf-8")
            self._send(500, body)

        def do_POST(self):
            path = urlparse(self.path).path
            if not path.startswith("/api/"):
                return self._send(404, b'{"error":"not found"}')
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads((self.rfile.read(n) if n else b"{}").decode("utf-8") or "{}")
            except Exception as e:
                return self._send(400, json.dumps({"error": "bad body: %s" % e},
                                                  ensure_ascii=False).encode("utf-8"))
            try:
                rsp = api.post(self.path, body, headers=dict(self.headers.items()))
            except Exception as e:                    # noqa: BLE001
                return self._fail(e)
            self._send(*rsp)

        def do_GET(self):
            path = urlparse(self.path).path
            if path.startswith("/api/"):
                try:
                    rsp = api.handle(self.path, headers=dict(self.headers.items()))
                except Exception as e:                # noqa: BLE001
                    return self._fail(e)
                return self._send(*rsp)
            if path in ("/", ""):
                path = "/index.html"
            rel = path.lstrip("/")
            if ".." in rel:
                return self._send(400, b'{"error":"bad path"}')
            fp = os.path.join(UI_DIR, rel)
            if not os.path.isfile(fp):
                return self._send(404, b'{"error":"not found"}')
            ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            with open(fp, "rb") as f:
                self._send(200, f.read(), ctype)

    return Handler


def serve(store=None, host="127.0.0.1", port=8791, open_browser=False, verbose=False) -> int:
    from . import runtime
    runtime.rotate_logs_on_startup()
    if store is None:
        from adapters.multi_store import MultiStore
        store = MultiStore()
    # Windows 坑：SO_REUSEADDR 允许两个进程抢同一端口 → 关掉
    ThreadingHTTPServer.allow_reuse_address = False
    try:
        httpd = ThreadingHTTPServer((host, port), make_handler(Api(store)))
    except OSError as e:
        print("启动失败：%s:%d 已被占用（%s）" % (host, port, e))
        print("  → 面板可能已在跑：http://%s:%d" % (host, port))
        return 1
    httpd.verbose = verbose
    url = "http://%s:%d" % (host, port)
    print("BugTavern 已开门：%s  （Ctrl+C 收摊）" % url, flush=True)
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n收摊。")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(prog="bt serve")
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    raise SystemExit(serve(port=a.port, host=a.host))
