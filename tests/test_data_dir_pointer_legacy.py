# -*- coding: utf-8 -*-
"""有效指针指向缺失或空目录、同时旧父目录仍有旧数据时的迁移。

场景：新 `%LOCALAPPDATA%\\BugTavern\\location.json` 或 旧指针
`%LOCALAPPDATA%\\BugTavern_System\\location.json` 指向尚不存在或空的目录，同时旧父目录
`%LOCALAPPDATA%\\BugTavern` 还留有旧布局的 `workspaces.json`（JSON 变体）或 `system.db`
（system.db 变体）以及内部库 / 附件 / 外部库。

要求：
 · `_migrate_parent_leftovers` 迁入指针目标后，内部登记路径改写为目标目录下的有效路径，
 源清理后卡片仍可读、附件随迁、外部路径与未登记 / 未知文件保留；
 · 失败回滚源数据与目标半截状态、可重试成功、再次升级幂等。

全部隔离临时目录 + 合成数据。
"""
from __future__ import annotations

import contextlib
import gc
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from test_data_dir_default_layout import _isolated, _write, _read  # noqa: E402


@contextlib.contextmanager
def _bt_env(base_dir: str):
    old = os.environ.get("BT_DATA_DIR")
    os.environ["BT_DATA_DIR"] = base_dir
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("BT_DATA_DIR", None)
        else:
            os.environ["BT_DATA_DIR"] = old


def _seed_base(data_dir: str, ext_db: str) -> None:
    """在指定数据目录建 alice / 内部仓库 Inside / 外部仓库 Outside / 卡片 #1。"""
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    os.makedirs(data_dir, exist_ok=True)
    with _bt_env(data_dir):
        us = UserSettings()
        us.save(user_name="alice")
        ws = Workspaces()
        ms = MultiStore(ws, settings=us)
        ms.set_actor("alice")
        ms.add_project(Project(code="Inside", name="Inside"),
                       db_path=os.path.join(data_dir, "projects", "Inside"),
                       creator="alice")
        ms.add_project(Project(code="Outside", name="Outside"), db_path=ext_db,
                       creator="alice")
        board = ItemBoard(ms, lambda: "2026-12-27T10:00:00")
        board.create("Inside", "初始卡", actor="alice", owner="alice")
        ms.clear_cache()
    gc.collect()


def _child_env():
    e = {k: v for k, v in os.environ.items() if not k.startswith("BT_")}
    if os.environ.get("BT_REPOSITORY_ROOT"):
        e["BT_REPOSITORY_ROOT"] = os.environ["BT_REPOSITORY_ROOT"]
    return e


def _cli(*args, timeout=60):
    return subprocess.run([sys.executable, os.path.join(ROOT, "main.py"), *map(str, args)],
                          cwd=ROOT, env=_child_env(), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def _set_pointer(dd, kind: str, target: str) -> None:
    row = {"version": 1, "data_dir": target}
    if kind == "new":
        _write(dd.location_file(), json.dumps(row, ensure_ascii=False))
    else:
        os.makedirs(os.path.dirname(dd.legacy_location_file()), exist_ok=True)
        _write(dd.legacy_location_file(), json.dumps(row, ensure_ascii=False))


def _seed_json_parent(root: str, parent: str, ext_db: str) -> None:
    """旧布局父目录只有旧 JSON（无 system.db）：Inside 内部库 + 附件，Outside 外部库。"""
    seed_dir = os.path.join(root, "seed")
    _seed_base(seed_dir, ext_db)
    shutil.copytree(os.path.join(seed_dir, "projects", "Inside"),
                    os.path.join(parent, "projects", "Inside"))
    _write(os.path.join(parent, "projects", "Inside", "attachments", "1", "note.txt"),
           "json attachment")
    sd = sqlite3.connect(os.path.join(seed_dir, "system.db"))
    try:
        raw_rows = sd.execute("SELECT code, name, db FROM projects").fetchall()
        settings = {k: json.loads(v) for k, v in
                    sd.execute("SELECT k, v FROM settings").fetchall()}
    finally:
        sd.close()
    projects = []
    for code, name, _db in raw_rows:
        projects.append({
            "code": code, "name": name, "alias": "",
            "db": os.path.join(parent, "projects", "Inside", "issues.db")
            if code == "Inside" else ext_db,
            "color": "", "repo": "", "agents_md": ""})
    _write(os.path.join(parent, "workspaces.json"),
           json.dumps({"version": 2, "projects": projects, "removed": []},
                      ensure_ascii=False, indent=2))
    _write(os.path.join(parent, "settings.json"),
           json.dumps(settings, ensure_ascii=False, indent=2))


def _seed_systemdb_parent(root: str, parent: str, ext_db: str) -> None:
    """旧布局父目录有 system.db：Inside 内部库 + 附件，Outside 外部库。"""
    _seed_base(parent, ext_db)
    _write(os.path.join(parent, "projects", "Inside", "attachments", "1", "note.txt"),
           "sysdb attachment")


def _setup_common_edges(root: str, parent: str, ext_db: str, variant: str) -> bytes:
    if variant == "json":
        _seed_json_parent(root, parent, ext_db)
    else:
        _seed_systemdb_parent(root, parent, ext_db)
    _write(os.path.join(parent, "unknown.txt"), "keep unknown")
    _write(os.path.join(parent, "projects", "Unregistered", "issues.db"),
           "unregistered-not-bugtavern")
    with open(ext_db, "rb") as f:
        return f.read()


def _assert_migrated(dd, root: str, parent: str, target: str, ext_db: str,
                     ext_before: bytes, variant: str) -> None:
    assert dd.resolve_data_dir() == target
    with open(dd.location_file(), encoding="utf-8") as f:
        ptr = json.load(f)
    assert os.path.normcase(os.path.abspath(ptr["data_dir"])) == \
        os.path.normcase(os.path.abspath(target))
    assert not os.path.exists(dd.legacy_location_file())
    inside_db = os.path.join(target, "projects", "Inside", "issues.db")
    assert os.path.isfile(inside_db)
    assert _read(os.path.join(target, "projects", "Inside", "attachments", "1", "note.txt")) \
        == ("json attachment" if variant == "json" else "sysdb attachment")
    c = sqlite3.connect(os.path.join(target, "system.db"))
    try:
        rows = {r[0]: r[1] for r in c.execute("SELECT code, db FROM projects")}
    finally:
        c.close()
    assert os.path.normcase(os.path.abspath(rows["Inside"])) == \
        os.path.normcase(os.path.abspath(inside_db)), rows
    assert os.path.normcase(os.path.abspath(rows["Outside"])) == \
        os.path.normcase(os.path.abspath(ext_db)), rows
    # 源清理后旧父目录程序数据不在原位；未知 / 未登记保留；外部库字节不变
    assert not os.path.exists(os.path.join(parent, "system.db"))
    assert not os.path.exists(os.path.join(parent, "workspaces.json"))
    assert not os.path.exists(os.path.join(parent, "projects", "Inside"))
    assert _read(os.path.join(parent, "unknown.txt")) == "keep unknown"
    assert _read(os.path.join(parent, "projects", "Unregistered", "issues.db")) \
        == "unregistered-not-bugtavern"
    with open(ext_db, "rb") as f:
        assert f.read() == ext_before


def _tree_snapshot(root: str) -> dict[str, str]:
    out = {}
    for dp, _dn, fn in os.walk(root):
        for n in fn:
            p = os.path.join(dp, n)
            rel = os.path.relpath(p, root)
            with open(p, "rb") as f:
                import hashlib
                out[rel] = hashlib.sha256(f.read()).hexdigest()
    return out


def test_pointer_missing_or_empty_target_json_and_sysdb_variants():
    from adapters import data_dir as dd

    for variant in ("json", "sysdb"):
        for pointer_kind in ("new", "old"):
            for target_state in ("missing", "empty"):
                with _isolated() as root:
                    parent = dd.legacy_default_data_dir()
                    target = os.path.join(root, "custom", "BugTavern_System")
                    ext_db = os.path.join(root, "ext", "Outside", "issues.db")
                    ext_before = _setup_common_edges(root, parent, ext_db, variant)
                    _set_pointer(dd, pointer_kind, target)
                    if target_state == "empty":
                        os.makedirs(target, exist_ok=True)
                    assert not os.path.exists(target) if target_state == "missing" \
                        else os.listdir(target) == []
                    if target_state == "missing":
                        # 指针目标尚不存在：首次 ensure 只建目标目录，随后访问再升级迁入
                        assert dd.ensure_data_dir() == target
                        assert os.path.isdir(target)
                        dd.ensure_data_dir()
                    p = _cli("--as", "alice", "show", "1", "-p", "Inside")
                    assert p.returncode == 0 and "初始卡" in p.stdout, \
                        (variant, pointer_kind, target_state, p.returncode, p.stdout, p.stderr)
                    _assert_migrated(dd, root, parent, target, ext_db, ext_before, variant)


def test_pointer_migration_failure_rolls_back_retries_and_is_idempotent():
    from adapters import data_dir as dd

    for variant, fail_base in (("json", "workspaces.json"), ("sysdb", "issues.db")):
        with _isolated() as root:
            parent = dd.legacy_default_data_dir()
            target = os.path.join(root, "custom", "BugTavern_System")
            os.makedirs(target)
            ext_db = os.path.join(root, "ext", "Outside", "issues.db")
            ext_before = _setup_common_edges(root, parent, ext_db, variant)
            _set_pointer(dd, "new", target)
            # 源程序文件快照（含旧 JSON/系统库/内部库/附件），失败后必须原样
            src_files = ["system.db", "workspaces.json",
                         os.path.join("projects", "Inside", "issues.db"),
                         os.path.join("projects", "Inside", "attachments", "1", "note.txt")]
            src_snap = {}
            for rel in src_files:
                p = os.path.join(parent, rel)
                if os.path.isfile(p):
                    with open(p, "rb") as f:
                        import hashlib
                        src_snap[rel] = hashlib.sha256(f.read()).hexdigest()

            orig_publish = dd._publish_exclusive

            def fail_publish(tmp, dst):
                if os.path.basename(dst).casefold() == fail_base.casefold():
                    raise OSError("injected failure publishing %s" % fail_base)
                return orig_publish(tmp, dst)

            with patch.object(dd, "_publish_exclusive", fail_publish):
                got = dd.ensure_data_dir()
            assert got == target
            # 失败回滚：源完整、目标无半截文件 / 临时文件，指针仍有效
            for rel, digest in src_snap.items():
                p = os.path.join(parent, rel)
                assert os.path.isfile(p), (variant, rel)
                with open(p, "rb") as f:
                    import hashlib
                    assert hashlib.sha256(f.read()).hexdigest() == digest, (variant, rel)
            assert os.listdir(target) == [], (variant, os.listdir(target))
            with open(dd.location_file(), encoding="utf-8") as f:
                assert json.load(f)["data_dir"] == target

            # 重试成功
            dd.ensure_data_dir()
            p = _cli("--as", "alice", "show", "1", "-p", "Inside")
            assert p.returncode == 0 and "初始卡" in p.stdout, (variant, p.stdout, p.stderr)
            _assert_migrated(dd, root, parent, target, ext_db, ext_before, variant)

            # 幂等：再次升级不改动目标、不产生重复副本
            snap = _tree_snapshot(target)
            again = dd.upgrade_default_layout()
            assert again["ok"] is True and again["upgraded"] is False, again
            dd.upgrade_default_layout()
            assert _tree_snapshot(target) == snap
            assert not [n for dp, _dn, fn in os.walk(target) for n in fn
                        if ".bt-tmp-" in n]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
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
