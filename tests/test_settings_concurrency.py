# -*- coding: utf-8 -*-
"""settings.json 并发保存回归。

之前 /api/settings 并发 POST 会抢同一个 settings.json.tmp，出现 500 / 超时并丢字段。
这里覆盖：① 真实 ThreadingHTTPServer 并发 160 次 POST 全部 200，且各字段都保留；
② 进程内多线程直接 save 不同字段，读改写串行合并、不互相覆盖、不残留临时文件。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from adapters import web_api                                        # noqa: E402
from adapters.http import make_handler                              # noqa: E402
from adapters.user_settings import UserSettings                     # noqa: E402


class _DummyStore:
    def __init__(self, settings):
        self.settings = settings

    def refresh(self):
        pass

    def clear_cache(self):
        pass

    def sync_agents_locale(self, locale, only_code=""):
        return {"locale": locale, "skipped_custom": False, "checked": 0,
                "updated": [], "failed": []}

    def actor_scope(self, actor):
        import contextlib
        return contextlib.nullcontext()


def test_http_settings_posts_160_concurrent_no_500_no_lost_fields():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "settings.json")
        us = UserSettings(path)
        api = web_api.Api(_DummyStore(us))
        # 先登录首个普通用户（成为系统管理员），并发写设置时带上会话 Cookie
        _st, _body, _ct, hdr = api.post("/api/auth/login", {"name": "并发管理员"})
        assert _st == 200, _body
        cookie = hdr["Set-Cookie"].split(";")[0]
        ThreadingHTTPServer.allow_reuse_address = False
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(api))
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        base = "http://127.0.0.1:%d" % httpd.server_address[1]

        def post(body):
            req = urllib.request.Request(
                base + "/api/settings", data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                method="POST", headers={"Content-Type": "application/json", "Cookie": cookie})
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    return r.status, r.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode("utf-8", "replace")
            except Exception as e:                        # noqa: BLE001
                return 0, repr(e)

        try:
            def work(i):
                if i % 3 == 0:
                    return post({"ledger_template": "并发模板-%03d" % i})
                if i % 3 == 1:
                    return post({"last_attach_dir": "D:\\attach-%03d" % i})
                return post({"locale": ("zh-CN", "zh-TW", "en")[i % 3]})

            with ThreadPoolExecutor(max_workers=24) as ex:
                out = list(ex.map(work, range(160)))
        finally:
            httpd.shutdown()
            httpd.server_close()
            th.join(timeout=5)

        bad = [(i, st, body[:200]) for i, (st, body) in enumerate(out) if st != 200]
        assert not bad, bad[:5]
        assert [st for st, _ in out].count(200) == 160

        final = UserSettings(path).load()
        assert final["ledger_template"].startswith("并发模板-")
        assert final["last_attach_dir"].startswith("D:\\attach-")
        assert final["locale"] in ("zh-CN", "zh-TW", "en")
        assert final["user_name"] == "并发管理员"
        assert any(m["name"] == "并发管理员" and m["kind"] == "user" for m in final["members"])
        # 原子替换后不应残留临时文件
        leftovers = [n for n in os.listdir(td) if n.endswith(".tmp")]
        assert leftovers == [], leftovers


def test_direct_concurrent_saves_merge_distinct_fields():
    with tempfile.TemporaryDirectory() as td:
        for round_i in range(12):
            path = os.path.join(td, "settings-%02d.json" % round_i)
            us = UserSettings(path)
            barrier = threading.Barrier(4)
            updates = (
                {"ledger_template": "独立模板-%d" % round_i},
                {"last_attach_dir": "D:\附件\%d" % round_i},
                {"locale": "zh-TW"},
                {"user_name": "测试用户-%d" % round_i},
            )

            def one(kw):
                barrier.wait()
                us.save(**kw)

            with ThreadPoolExecutor(max_workers=4) as ex:
                list(ex.map(one, updates))

            got = UserSettings(path).load()
            assert got["ledger_template"] == "独立模板-%d" % round_i, got
            assert got["last_attach_dir"] == "D:\附件\%d" % round_i, got
            assert got["locale"] == "zh-TW", got
            assert got["user_name"] == "测试用户-%d" % round_i, got
            assert any(m["name"] == got["user_name"] and m["kind"] == "user"
                       for m in got["members"])
            assert [n for n in os.listdir(td) if n.endswith(".tmp")] == []


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
