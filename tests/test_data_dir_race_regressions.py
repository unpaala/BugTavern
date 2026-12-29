# -*- coding: utf-8 -*-
"""数据目录迁移与写入互斥、只迁软件数据、UI 退出清理。

全部使用隔离临时目录 + 合成数据（临时 LOCALAPPDATA、随机端口），不碰真实配置与真实台账。
"""
from __future__ import annotations

import contextlib
import gc
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
MAIN = os.path.join(ROOT, "main.py")
APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")


@contextlib.contextmanager
def _env(*, appdata=True, data_dir=False):
    keys = ["BT_REPOSITORY_ROOT"]
    if appdata:
        keys.append("LOCALAPPDATA")
    if data_dir:
        keys.append("BT_DATA_DIR")
    for k in ("BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT", "BT_ACTOR"):
        keys.append(k)
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_auth_race_") as root:
        os.environ["BT_REPOSITORY_ROOT"] = os.path.join(root, "repos")
        os.makedirs(os.environ["BT_REPOSITORY_ROOT"], exist_ok=True)
        if appdata:
            os.environ["LOCALAPPDATA"] = os.path.join(root, "localappdata")
            os.makedirs(os.environ["LOCALAPPDATA"], exist_ok=True)
        if data_dir:
            os.environ["BT_DATA_DIR"] = os.path.join(root, "data")
            os.makedirs(os.environ["BT_DATA_DIR"], exist_ok=True)
        for k in ("BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT", "BT_ACTOR"):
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


def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _seed_old(base_dir=None):
    """在指定 / 默认数据目录建 alice / Hera / 仓库 A / 卡片 #1（base_dir 用于旧布局目录）。"""
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    us = UserSettings()
    us.save(user_name="alice")
    ws = Workspaces()
    ms = MultiStore(ws, settings=us)
    ms.set_actor("alice")
    ms.add_user("Hera", "agent")
    # 新建默认落软件目录 REPOSITORY；这里要验证旧布局（数据目录内）仓库的迁移，
    # 按存量库布局显式建在数据目录下 projects/A（兼容已有库）。
    from adapters import data_dir as dd_mod
    base = os.path.abspath(base_dir) if base_dir else dd_mod.default_data_dir()
    ms.add_project(Project(code="A", name="A"),
                   db_path=os.path.join(base, "projects", "A"),
                   creator="alice")
    ms.add_member("A", "Hera")
    board = ItemBoard(ms, lambda: "2026-12-26T10:00:00")
    board.create("A", "初始卡", actor="alice", owner="alice")
    ms.clear_cache()
    gc.collect()


def _sub_env(**extra):
    env = os.environ.copy()
    env.pop("BT_DATA_DIR", None)
    env["PYTHONUTF8"] = "1"
    env.update(extra)
    return env


def _run_cli(args, **env_extra):
    p = subprocess.run([sys.executable, MAIN] + args, cwd=ROOT,
                       env=_sub_env(**env_extra), capture_output=True,
                       text=True, encoding="utf-8", timeout=40)
    return p.returncode, p.stdout, p.stderr


def _start_server(port: int, **env_extra):
    log = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
    proc = subprocess.Popen([sys.executable, MAIN, "serve", "--port", str(port)],
                            cwd=ROOT, env=_sub_env(**env_extra),
                            stdout=log, stderr=log)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            log.seek(0)
            raise RuntimeError("HTTP 服务启动失败：" + log.read()[-2000:])
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port,
                                        timeout=1) as r:
                if r.status == 200:
                    return proc, log
        except Exception:
            time.sleep(0.08)
    proc.kill()
    raise RuntimeError("HTTP 服务启动超时")


def _stop_server(proc, log=None):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    if log is not None:
        try:
            log.close()
        except Exception:
            pass


def _http(port, method, path, body=None, headers=None, timeout=30):
    h = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                 data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8")
            return r.status, json.loads(raw) if raw.strip().startswith(("{", "[")) else raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = raw
        return e.code, parsed


class _Migrator:
    """在后台线程跑 migrate_data_dir，可停在 copied_file('projects/A/issues.db') 同步点。"""

    def __init__(self, target: str, *, pause_at_repo: bool = True):
        from adapters import data_dir as dd
        self.dd = dd
        self.target = target
        self.pause_at_repo = pause_at_repo
        self.paused = threading.Event()
        self.release = threading.Event()
        self.result = None
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _sync(self, stage, info):
        if (self.pause_at_repo and stage == "copied_file"
                and str(info.get("rel") or "").replace("\\", "/") == "projects/A/issues.db"):
            self.paused.set()
            if not self.release.wait(30):
                raise RuntimeError("测试同步点超时未释放")

    def _run(self):
        try:
            self.result = self.dd.migrate_data_dir(self.target, close_cb=lambda: None,
                                                   _sync=self._sync)
        except BaseException as e:                      # noqa: BLE001
            self.error = e

    def start(self):
        self.thread.start()
        if not self.paused.wait(15):
            raise RuntimeError("迁移没有到达可控同步点")

    def join(self):
        self.thread.join(30)
        if self.thread.is_alive():
            raise RuntimeError("迁移线程未结束")
        if self.error is not None:
            raise self.error
        return self.result


def _comment_http(port, text, *, timeout=30):
    return _http(port, "POST", "/api/item/comment",
                 {"id": 1, "project": "A", "text": text, "actor": "Hera"},
                 headers={"X-BT-Actor": "Hera"}, timeout=timeout)


def _events_via_cli(*, expect_texts=(), forbid_texts=()):
    rc, out, err = _run_cli(["--as", "Hera", "--json", "show", "1", "-p", "A"])
    assert rc == 0, (rc, out, err)
    d = json.loads(out)
    blob = json.dumps(d, ensure_ascii=False)
    for t in expect_texts:
        assert t in blob, "CLI 重启后缺少写入：%s" % t
    for t in forbid_texts:
        assert t not in blob, "被拒绝的写入不应落盘：%s" % t
    return d


# ---------- P0：迁移与写入互斥（忙时明确拒绝；成功写入必保留）----------
def test_migration_rejects_concurrent_cli_http_writes_and_keeps_committed():
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore

    with _env() as root:
        _seed_old()
        old_dir = dd.default_data_dir()
        target = os.path.join(root, "target_busy")
        target_dir = dd.resolve_target_dir(target)
        port = _free_port()
        srv, log = _start_server(port, BT_DATA_LOCK_WAIT="0")
        try:
            # 旧连接：迁移前构造、绑定旧目录的 MultiStore
            old_ms = MultiStore()
            mig = _Migrator(target)
            mig.start()
            assert os.path.isfile(os.path.join(target_dir, "projects", "A", "issues.db")), "内部仓库已复制，停在验证前"
            # 迁移中：跨进程 CLI 明确拒绝（rc=2，不写旧库）
            rc, out, err = _run_cli(["--as", "Hera", "comment", "1", "busy-cli",
                                     "-p", "A"], BT_DATA_LOCK_WAIT="0")
            assert rc != 0 and ("正忙" in err or "稍后重试" in err), (rc, out, err)
            # 迁移中：HTTP 明确 409 拒绝
            st, body = _comment_http(port, "busy-http", timeout=10)
            assert st == 409 and ("正忙" in str(body) or "稍后重试" in str(body)), (st, body)
            mig.release.set()
            res = mig.join()
            assert res["ok"] is True and dd.resolve_data_dir() == os.path.abspath(target_dir)
            # 旧连接：绑定旧目录的 store 拒绝继续写旧路径
            try:
                with old_ms.actor_scope("alice"):
                    old_ms._pool()
            except dd.DataDirBusy as e:
                assert "数据目录" in str(e), e
            else:
                raise AssertionError("旧连接应被 DataDirBusy 挡住")
            old_ms.clear_cache()
            gc.collect()

            # 迁移后：CLI 与已存在的老 HTTP 服务（旧连接重定位）都写成功 200
            rc, out, err = _run_cli(["--as", "Hera", "comment", "1", "after-cli", "-p", "A"])
            assert rc == 0, (rc, out, err)
            st, body = _comment_http(port, "after-http")
            assert st == 200 and body.get("ok") is True, (st, body)

            # 重启 CLI 验证；被拒绝的两条不落盘，成功写入都在
            _events_via_cli(expect_texts=("初始卡", "after-cli", "after-http"),
                            forbid_texts=("busy-cli", "busy-http"))
        finally:
            _stop_server(srv, log)

        # 重启 HTTP 服务（新进程）验证成功写入仍在
        port2 = _free_port()
        srv2, log2 = _start_server(port2)
        try:
            st, d = _http(port2, "GET", "/api/item?id=1&project=A",
                          headers={"X-BT-Actor": "Hera"})
            assert st == 200, (st, d)
            blob = json.dumps(d, ensure_ascii=False)
            assert "after-cli" in blob and "after-http" in blob, blob
            assert "busy-cli" not in blob and "busy-http" not in blob, blob
        finally:
            _stop_server(srv2, log2)


# ---------- P0：忙时等待迁移结束后按新 location 重新定位并落盘 ----------
def test_migration_waiting_cli_and_http_relocate_and_persist():
    from adapters import data_dir as dd

    with _env() as root:
        _seed_old()
        target = os.path.join(root, "target_wait")
        port = _free_port()
        srv, log = _start_server(port, BT_DATA_LOCK_WAIT="12")
        try:
            mig = _Migrator(target)
            mig.start()
            http_res = {}

            def do_http():
                try:
                    http_res["value"] = _comment_http(port, "wait-http", timeout=25)
                except Exception as e:                  # noqa: BLE001
                    http_res["error"] = e

            th = threading.Thread(target=do_http, daemon=True)
            th.start()
            cli_proc = subprocess.Popen(
                [sys.executable, MAIN, "--as", "Hera", "comment", "1", "wait-cli", "-p", "A"],
                cwd=ROOT, env=_sub_env(BT_DATA_LOCK_WAIT="12"),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
            time.sleep(0.9)                              # 让两边都卡在迁移锁上
            mig.release.set()
            res = mig.join()
            assert res["ok"] is True
            try:
                out, err = cli_proc.communicate(timeout=25)
            except subprocess.TimeoutExpired:
                cli_proc.kill()
                raise
            assert cli_proc.returncode == 0, (cli_proc.returncode, out, err)
            th.join(25)
            assert not th.is_alive() and "error" not in http_res, http_res
            st, body = http_res["value"]
            assert st == 200 and body.get("ok") is True, (st, body)
            # 等锁期间 location 已切换：必须写进新目录，而不是旧目录
            assert dd.resolve_data_dir() == os.path.abspath(dd.resolve_target_dir(target))
            _events_via_cli(expect_texts=("wait-cli", "wait-http"))
            assert not os.path.isfile(os.path.join(dd.default_data_dir(), "system.db")), "旧目录系统库应已清理"
        finally:
            _stop_server(srv, log)


# ---------- P1：只迁软件自己的数据，无关文件 / 子目录 / 未登记库原样保留 ----------
def test_migration_only_moves_owned_data_and_preserves_private_files():
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    from adapters.sqlite_repo import SqliteStore

    with _env() as root:
        # 旧布局数据目录（%LOCALAPPDATA%\BugTavern）→ 只迁软件自己的数据
        old = dd.legacy_default_data_dir()
        os.makedirs(old, exist_ok=True)
        os.environ["BT_DATA_DIR"] = old
        try:
            _seed_old(base_dir=old)
        finally:
            os.environ.pop("BT_DATA_DIR", None)
        assert dd.resolve_data_dir() == old
        # 软件自己的附件目录 + 无关文件 / 子目录 / 未登记库
        att_dir = os.path.join(old, "projects", "A", "attachments", "1")
        os.makedirs(att_dir, exist_ok=True)
        with open(os.path.join(att_dir, "note.txt"), "w", encoding="utf-8") as f:
            f.write("attachment-owned")
        private_txt = os.path.join(old, "private.txt")
        with open(private_txt, "w", encoding="utf-8") as f:
            f.write("do-not-move")
        priv_sub = os.path.join(old, "private_dir", "nested")
        os.makedirs(priv_sub, exist_ok=True)
        priv_note = os.path.join(priv_sub, "note.txt")
        with open(priv_note, "w", encoding="utf-8") as f:
            f.write("private-sub")
        os.makedirs(os.path.join(old, "empty_private"), exist_ok=True)
        unreg_db = os.path.join(old, "projects", "U", "issues.db")
        st = SqliteStore(unreg_db)
        del st
        unreg_sha = _sha(unreg_db)
        gc.collect()

        target = os.path.join(root, "target_selective")
        target_dir = dd.resolve_target_dir(target)
        res = dd.migrate_data_dir(target, close_cb=lambda: None)
        assert res["ok"] is True and res["moved_projects"] == ["A"], res
        assert res["managed_folder"] is False and res["to"] == target_dir
        # 目标只有 system.db + 已登记仓库 A + 它的 attachments
        assert os.path.isfile(os.path.join(target_dir, "system.db"))
        assert os.path.isfile(os.path.join(target_dir, "projects", "A", "issues.db"))
        assert os.path.isfile(os.path.join(target_dir, "projects", "A", "attachments", "1", "note.txt"))
        for rel in ("private.txt", "private_dir", "private_dir/nested/note.txt",
                    "empty_private", "projects/U", "projects/U/issues.db"):
            assert not os.path.exists(os.path.join(target_dir, *rel.split("/"))), "不该迁走：" + rel
        # 旧目录里的无关文件 / 子目录 / 未登记库原样保留
        assert open(private_txt, encoding="utf-8").read() == "do-not-move"
        assert open(priv_note, encoding="utf-8").read() == "private-sub"
        assert os.path.isdir(os.path.join(old, "empty_private"))
        assert os.path.isfile(unreg_db) and _sha(unreg_db) == unreg_sha, "未登记库不能动"
        # 软件自己的旧文件已清理（A 库 / attachments / system.db）
        assert not os.path.exists(os.path.join(old, "system.db"))
        assert not os.path.exists(os.path.join(old, "projects", "A", "issues.db"))
        assert not os.path.exists(att_dir)
        # 新位置能正常读卡片
        ms = MultiStore()
        try:
            with ms.actor_scope("alice"):
                assert ms.get(1, "A").title == "初始卡"
        finally:
            ms.clear_cache()
            gc.collect()


# ---------- P1：旧版半截迁移（system.db 已标 legacy_migrated，修复旧 JSON 后重启要补进来）----------
def test_system_db_recovers_leftover_legacy_after_repair():
    import sqlite3
    from adapters.system_db import SCHEMA, SystemDB
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces

    with _env() as root:
        d = os.path.join(root, "partial")
        os.makedirs(d)
        p_set = os.path.join(d, "settings.json")
        p_ws = os.path.join(d, "workspaces.json")
        with open(p_set, "w", encoding="utf-8") as f:
            json.dump({"user_name": "good", "locale": "zh-TW"}, f)
        with open(p_ws, "w", encoding="utf-8") as f:
            f.write('{"projects": [{"code": "A",')
        # 模拟旧版 已把 settings 迁入并打上 legacy_migrated=1，但 workspaces 被跳过留下坏原件
        c = sqlite3.connect(os.path.join(d, "system.db"))
        try:
            c.executescript(SCHEMA)
            c.execute("INSERT INTO settings (k, v) VALUES ('user_name', ?)",
                      (json.dumps("good"),))
            c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('legacy_migrated', '1')")
            c.commit()
        finally:
            c.close()
        try:
            UserSettings(p_set)
        except ValueError as e:
            assert "旧配置损坏" in str(e) and "workspaces.json" in str(e), e
        else:
            raise AssertionError("残留坏 workspaces.json 应明确报错而不是静默空列表")
        assert os.path.isfile(p_set) and os.path.isfile(p_ws), "原件保留"
        # 修复 JSON 后重启：项目补进 system.db，原 settings 不丢，旧文件迁移成功后删除
        db_a = os.path.join(d, "projects", "A", "issues.db")
        with open(p_ws, "w", encoding="utf-8") as f:
            json.dump({"projects": [{"code": "A", "name": "A", "db": db_a}]}, f)
        us = UserSettings(p_set)
        assert us.load()["user_name"] == "good" and us.load()["locale"] == "zh-TW"
        ws = Workspaces(p_ws)
        assert [r["code"] for r in ws.load()] == ["A"], ws.load()
        assert os.path.isfile(os.path.join(d, "system.db"))
        assert not os.path.exists(p_set) and not os.path.exists(p_ws)
        us2 = UserSettings(p_set)
        assert us2.load()["user_name"] == "good"
        assert [r["code"] for r in Workspaces(p_ws).load()] == ["A"]
        assert SystemDB(os.path.join(d, "system.db")).meta_get("legacy_migrated") == "1"


# ---------- P2：UI 退出立即清理、异步回填失效（源码契约 + 旧连接式测试入口）----------
def test_ui_logout_clears_previous_user_dom_and_guards_async():
    src = open(APP_JS, encoding="utf-8").read()
    assert "sessionEpoch" in src and "function sessionStale" in src
    # 点「切换用户」只打开选择层 —— 不清缓存、不退出、不刷新；取消 / 同用户直接返回；
    # 只有真正改选其他用户（doLogin 成功后）或显式「退出登录」才清缓存。
    def _fn(name, next_marker):
        a = src.index("function %s(" % name)
        if a > 0 and src[max(0, a - 6):a] == "async ":
            a -= 6
        b = src.index(next_marker, a + 10)
        return src[a:b]
    sw_open = _fn("openSwitchUser", "\n/*取消切换 / 仍选当前用户")
    assert "clearUserCaches" not in sw_open and 'api("/api/auth/logout"' not in sw_open, \
        "openSwitchUser 不能清缓存或退出登录"
    assert "showLogin({switch: true})" in sw_open
    sw_cancel = _fn("cancelSwitchUser", "\n/*「退出登录」仍是单独的显式动作")
    assert "clearUserCaches" not in sw_cancel and "api(" not in sw_cancel and "showLogin" not in sw_cancel, \
        "取消切换 / 仍选当前用户不能清缓存、调接口或刷新"
    sw_logout = _fn("logoutUser", "\n/* ----------")
    assert sw_logout.index("clearUserCaches()") < sw_logout.index('api("/api/auth/logout"'), \
        "退出登录必须先同步清理再等 logout 网络"
    assert sw_logout.index("clearUserCaches()") < sw_logout.index("await showLogin()")
    sw_login = src[src.index("async function doLogin("):src.index("\n/*点「切换用户」只打开选择层")]
    assert sw_login.index('api("/api/auth/login"') < sw_login.index("clearUserCaches()") \
        < sw_login.index("await enterApp()"), "切换他人鉴权成功后才清缓存重进"
    sw_enter = src[src.index("async function onLoginEnter("):src.index("async function doLogin(")]
    assert "state.loginSwitching && name === state.userName" in sw_enter \
        and "cancelSwitchUser()" in sw_enter, "切换层仍选当前用户应直接返回，不重新登录"
    # 异步载入函数都带 epoch 守卫（回来时代际变了就丢弃）
    for fn in ("loadSettings", "loadProjects", "loadTags", "loadBoard", "refreshUnread",
               "refreshMineCount", "loadMine", "loadWeek", "softRefresh",
               "refreshStatusCounts", "openDetail"):
        a = src.index("async function %s(" % fn)
        b = src.index("\n}\n", a)
        body = src[a:b]
        assert "state.sessionEpoch" in body and "sessionStale(ep)" in body, \
            "%s 缺 sessionEpoch 守卫" % fn
    # showLogin / enterApp 也不能被旧请求回填
    for fn in ("showLogin", "enterApp"):
        a = src.index("async function %s(" % fn)
        b = src.index("\n}\n", a)
        assert "sessionStale(ep)" in src[a:b], "%s 缺 epoch 守卫" % fn


def _main():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                                  # noqa: BLE001
            import traceback
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
            traceback.print_exc()
    print("\n%d/%d 通过" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    _main()
