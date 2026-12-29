# -*- coding: utf-8 -*-
"""代码指纹 + /api/health 自报身份 + 壳认「端口上是旧后台」。

背景： 在仓库设置里把标签改成已有名字 —— 代码已改成合并，用户操作却「没报改名错、也没合并」。
查清：面板一直开着，后台服务还是前一天启动的那份旧代码（页面是新脚本、接口是旧的）。
现在 /api/health 带 pid + 三个指纹（code 启动时 / code_now 磁盘上现在 / ui_code 界面文件现在）：
 · 界面据此在顶上挂「程序已更新 → 重启软件 / 刷新页面」提示条；
 · 桌面壳重启时据此认出端口上那个旧代码后台并停掉（不认的不是 BT 后台 / 新代码就不动）。
"""
from __future__ import annotations

import gc
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                              # noqa: E402
from adapters import code_version                                   # noqa: E402
from adapters.multi_store import MultiStore                         # noqa: E402
from adapters.workspaces import Workspaces                          # noqa: E402


def _store(td: str) -> MultiStore:
    return MultiStore(Workspaces(os.path.join(td, "workspaces.json")))


def test_fingerprint_changes_when_a_file_changes():
    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, "core"))
        os.makedirs(os.path.join(td, "adapters"))
        p = os.path.join(td, "core", "a.py")
        open(p, "w", encoding="utf-8").write("x = 1\n")
        open(os.path.join(td, "adapters", "b.py"), "w", encoding="utf-8").write("y = 2\n")
        fp = lambda: code_version.fingerprint(("core", "adapters"), (".py",), root=td)
        f1 = fp()
        assert fp() == f1 and ":" in f1, "没改就一样：%r" % f1
        time.sleep(0.01)
        open(p, "w", encoding="utf-8").write("x = 2\n")              # 同样长度、只改内容
        f2 = fp()
        assert f2 != f1, "文件改了指纹要变（缓存按 mtime / 大小失效）：%r" % f2
        open(os.path.join(td, "core", "c.py"), "w", encoding="utf-8").write("z = 3\n")
        f3 = fp()
        assert f3 != f2, "新增文件也要变"
        # 名单外的后缀、__pycache__ 不算
        open(os.path.join(td, "core", "note.txt"), "w", encoding="utf-8").write("hi")
        os.makedirs(os.path.join(td, "core", "__pycache__"))
        open(os.path.join(td, "core", "__pycache__", "a.cpython-311.pyc"), "w").write("x")
        assert fp() == f3, "非源码文件不算进指纹"


def test_repo_fingerprints_are_real_and_distinct():
    b, u = code_version.backend(), code_version.ui()
    assert b == code_version.fingerprint(("core", "adapters"), (".py",))
    assert u == code_version.fingerprint(("adapters/ui",), (".html", ".js", ".css", ".json"))
    assert b and u and b != u, (b, u)
    assert b.endswith(":%d" % len([
        f for d in ("core", "adapters") for _r, _dn, fs in os.walk(os.path.join(ROOT, d))
        for f in fs if f.endswith(".py") and "__pycache__" not in _r])), b


def test_health_reports_identity_and_code_fingerprints():
    from adapters.web_api import Api
    with tempfile.TemporaryDirectory() as td:
        ms = _store(td)
        api = Api(ms)
        st, body = api.handle("/api/health")
        d = json.loads(body.decode("utf-8"))
        assert st == 200 and d["ok"] is True
        assert d["pid"] == os.getpid(), "自报 PID（壳按它停旧后台）"
        assert d["code"] == api.code_start == code_version.backend()
        assert d["code_now"] == code_version.backend()
        assert d["ui_code"] == code_version.ui()
        assert d["code"] == d["code_now"], "刚启动：启动时 = 磁盘上现在"
        # 跑了一阵以后磁盘上的代码变了（这里直接把「启动时」拨成旧值来模拟）
        api.code_start = "oldfingerprint:99"
        _st, body2 = api.handle("/api/health")
        d2 = json.loads(body2.decode("utf-8"))
        assert d2["code"] == "oldfingerprint:99" and d2["code_now"] == code_version.backend()
        assert d2["code_now"] != d2["code"], "界面据此挂「后台服务是旧代码」提示条"
        ms._cache.clear()
        gc.collect()


def test_stale_backend_pid_recognises_old_code_only():
    from adapters import gui
    fresh = {"ok": True, "version": "0.1.0", "data_dir": "x", "projects": 1, "items": 0,
             "pid": 424242, "code": "aaa:9", "code_now": "aaa:9", "ui_code": "bbb:3"}
    stale = dict(fresh, code="aaa:9", code_now="ccc:12")
    ancient = {k: fresh[k] for k in ("ok", "version", "data_dir", "projects", "items")}
    saved = gui.health
    try:
        gui.health = lambda port: fresh
        assert gui.stale_backend_pid(8791) is None, "当前代码的后台不动"
        gui.health = lambda port: stale
        assert gui.stale_backend_pid(8791) == 424242, "旧代码：报出 PID 给重启流程去停"
        gui.health = lambda port: ancient
        assert gui.stale_backend_pid(8791) is None, "更老的版本没报 pid：不猜、不乱杀"
        gui.health = lambda port: {"ok": True, "hello": "world"}
        assert gui.stale_backend_pid(8791) is None, "不是 BT 的 health 载荷：不碰"
        gui.health = lambda port: None
        assert gui.stale_backend_pid(8791) is None
        gui.health = lambda port: dict(stale, pid=os.getpid())
        assert gui.stale_backend_pid(8791) is None, "不许把自己算进去"
    finally:
        gui.health = saved


def test_stop_backend_kills_a_stale_foreign_backend_for_real():
    """复用来的旧后台（proc=None）：重启 / 退出时也要停掉，否则「重启软件」以后新壳又接回旧服务。

`_stop_backend` 会写 restart.log —— 必须隔离 LOCALAPPDATA / 用户目录 / 数据路径，
 不能写到外层真实默认目录。
    """
    from adapters import gui
    with isolated_env():
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(8)"])
        saved = (gui.stale_backend_pid, gui.alive, dict(gui.WIN))
        try:
            gui.WIN["proc"] = None
            gui.WIN["port"] = 8791
            gui.WIN["quit"] = False
            gui.stale_backend_pid = lambda port: child.pid
            gui.alive = lambda port: False                   # 端口上「已经没有服务」→ 不用等
            gui.GuiApi._stop_backend(None)                   # 只用模块级函数，self 用不上
            for _ in range(50):
                if child.poll() is not None:
                    break
                time.sleep(0.1)
            assert child.poll() is not None, "旧后台（外部 PID）必须被停掉"
            assert gui.WIN["quit"] is True, "照旧告诉看门狗别再拉起服务"
            # 正在跑当前代码的外部服务（stale_backend_pid → None）：不能动
            victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(8)"])
            try:
                gui.WIN["proc"] = None
                gui.WIN["quit"] = False
                gui.stale_backend_pid = lambda port: None
                gui.GuiApi._stop_backend(None)
                time.sleep(0.3)
                assert victim.poll() is None, "跑着当前代码的外部服务不动"
            finally:
                if victim.poll() is None:
                    victim.kill()
        finally:
            gui.stale_backend_pid, gui.alive, old = saved
            gui.WIN.clear()
            gui.WIN.update(old)
            if child.poll() is None:
                child.kill()


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in tests:
        fn()
        print("✓", fn.__name__)
    print("全部通过：%d 条" % len(tests))
