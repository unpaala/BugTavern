# -*- coding: utf-8 -*-
"""测试隔离哨兵 —— 直接运行 / 全量运行都不碰外层模拟真实目录。

外层模拟真实目录里放哨兵文件 + 已有的合法哨兵 TT 库（projects/TT/issues.db），
用前后 SHA-256 证明：
 · 曾污染的 tests/test_code_version.py / test_multi_store.py / test_shell_quoting.py
 直接运行时不改外层目录、不在源码根生成 REPOSITORY/；
 · 显式临时 Workspaces 的旧单库拆库（legacy bootstrap）目标在本清单目录，不覆盖外层 TT 库。
"""
from __future__ import annotations

import gc
import os
import sqlite3
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import env_at_outer, make_outer_sentinel, snapshot_tree  # noqa: E402


def _diff(before: dict, after: dict) -> list[str]:
    return [k for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)]


def test_direct_runs_do_not_touch_outer_sentinel():
    repo_root = os.path.join(ROOT, "REPOSITORY")
    repo_before = snapshot_tree(repo_root)
    for name in ("test_code_version.py", "test_multi_store.py", "test_shell_quoting.py"):
        with tempfile.TemporaryDirectory(prefix="bt_sentinel_") as outer:
            os.makedirs(os.path.join(outer, "localappdata"))
            os.makedirs(os.path.join(outer, "roaming"))
            os.makedirs(os.path.join(outer, "home"))
            make_outer_sentinel(outer)
            env = dict(os.environ)
            env["LOCALAPPDATA"] = os.path.join(outer, "localappdata")
            env["APPDATA"] = os.path.join(outer, "roaming")
            env["USERPROFILE"] = os.path.join(outer, "home")
            env["HOME"] = os.path.join(outer, "home")
            env["PYTHONUTF8"] = "1"
            for k in ("BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR", "BT_WEBVIEW2_LOG"):
                env.pop(k, None)
            before = snapshot_tree(outer)
            r = subprocess.run([sys.executable, os.path.join(HERE, name)], cwd=ROOT,
                               env=env, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=180)
            assert r.returncode == 0, (name, r.returncode, (r.stdout + r.stderr)[-1200:])
            leaked = _diff(before, snapshot_tree(outer))
            assert not leaked, "%s 改动了外层模拟真实目录：%r" % (name, leaked)
    assert _diff(repo_before, snapshot_tree(repo_root)) == [], \
        "直接运行测试不应在源码根生成 / 改动 REPOSITORY/"


def test_legacy_bootstrap_explicit_workspace_keeps_outer_sentinel_tt_db():
    from adapters.multi_store import MultiStore
    from adapters.workspaces import Workspaces

    with tempfile.TemporaryDirectory(prefix="bt_sentinel_") as outer:
        os.makedirs(os.path.join(outer, "localappdata"))
        os.makedirs(os.path.join(outer, "roaming"))
        os.makedirs(os.path.join(outer, "home"))
        make_outer_sentinel(outer)
        sentinel_db = os.path.join(outer, "localappdata", "BugTavern",
                                   "projects", "TT", "issues.db")
        with open(sentinel_db, "rb") as f:
            sentinel_bytes = f.read()
        before = snapshot_tree(outer)
        with env_at_outer(outer), tempfile.TemporaryDirectory(prefix="bt_legacy_") as td:
            old = os.path.join(td, "bugtavern.db")
            c = sqlite3.connect(old)
            c.executescript(
                "CREATE TABLE projects (code TEXT PRIMARY KEY, name TEXT);"
                "CREATE TABLE items (id TEXT PRIMARY KEY, project TEXT, kind TEXT, title TEXT,"
                " status TEXT, tags TEXT DEFAULT '[]', links TEXT DEFAULT '[]', seq INTEGER);")
            c.execute("INSERT INTO projects (code, name) VALUES ('TT', 'TT')")
            c.execute("INSERT INTO items (id, project, kind, title, status, seq)"
                      " VALUES ('BT-TT-001','TT','bug','哨兵迁移测试','closed',1)")
            c.commit()
            c.close()

            ws = Workspaces(os.path.join(td, "workspaces.json"))
            ms = MultiStore(ws)
            legacy_db = os.path.join(td, "projects", "TT", "issues.db")
            assert os.path.isfile(legacy_db), "旧单库应拆到临时清单目录内"
            assert os.path.normcase(ws.db_for("TT")) == os.path.normcase(legacy_db)
            assert ms.ws_row("TT")
            ms._cache.clear()
            del ms, ws
            gc.collect()
        # 外层哨兵目录（含 TT 哨兵库）一字未改：旧单库迁移不得覆盖外层 TT
        assert _diff(before, snapshot_tree(outer)) == []
        assert open(sentinel_db, "rb").read() == sentinel_bytes, "外层哨兵 TT 库不能被覆盖"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                      # noqa: BLE001
            import traceback
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
            traceback.print_exc()
    print("\n%d/%d 通过" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
