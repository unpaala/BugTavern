# -*- coding: utf-8 -*-
"""数据目录迁移的提交边界、占用、归属与别名安全。

逐项覆盖：
 1. 恢复默认删指针 PermissionError 不能被吞掉假成功、删源目录；
 2. Windows junction 路径别名不能绕过包含检查；
 3. 旧布局迁到非空目标时，预存私有 system.db-wal / journal 等 SQLite 侧车必须判冲突且原样保留；
 4. 无指针旧默认恢复在复制 system.db 时硬退出 → 下次不得误选半迁移目标，重试可恢复；
 5. 坏的新指针不能屏蔽有效的旧指针；
 6. 迁移后段写入源 / 回滚期间写入目标的私有文件不能被清理；
 7. 持有源 SQLite 连接时不得假成功（取消、源原样、之后可正常迁移 / 恢复）；
 8. C / D 双盘往返（有 D 盘可写临时目录时执行）。

全部使用隔离临时目录 + 合成数据（临时 LOCALAPPDATA / BT_REPOSITORY_ROOT），不碰真实数据。
"""
from __future__ import annotations

import contextlib
import gc
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)


@contextlib.contextmanager
def _isolated():
    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR"]
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_data_safe_") as root:
        os.environ["LOCALAPPDATA"] = os.path.join(root, "localappdata")
        os.environ["BT_REPOSITORY_ROOT"] = os.path.join(root, "repos")
        os.makedirs(os.environ["LOCALAPPDATA"], exist_ok=True)
        os.makedirs(os.environ["BT_REPOSITORY_ROOT"], exist_ok=True)
        for k in ("BT_DATA_DIR", "BT_ACTOR"):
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


def _snap(base: str) -> dict:
    out = {}
    if not os.path.isdir(base):
        return out
    for dp, _dn, fn in os.walk(base):
        rel = os.path.relpath(dp, base)
        if rel != ".":
            out[os.path.normcase(rel) + "/"] = None
        for f in fn:
            p = os.path.join(dp, f)
            with open(p, "rb") as fh:
                out[os.path.normcase(os.path.join(rel, f))] = hashlib.sha256(
                    fh.read()).hexdigest()
    return out


def _seed(base_dir=None, *, external_db=None, name="alice"):
    """在当前数据目录 / 指定 base_dir 建 alice / Hera / 仓库 A / 卡片 #1；可登记外部仓库 Ext。"""
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    us = UserSettings()
    us.save(user_name=name)
    ws = Workspaces()
    ms = MultiStore(ws, settings=us)
    ms.set_actor(name)
    ms.add_user("Hera", "agent")
    base = os.path.abspath(base_dir) if base_dir else dd.resolve_data_dir()
    ms.add_project(Project(code="A", name="A"),
                   db_path=os.path.join(base, "projects", "A"), creator=name)
    ms.add_member("A", "Hera")
    if external_db:
        ms.add_project(Project(code="Ext", name="Ext"), db_path=external_db,
                       creator=name)
    ItemBoard(ms, lambda: "2026-12-26T10:00:00").create("A", "初始卡", actor=name, owner=name)
    ms.clear_cache()
    gc.collect()
    return base


def _seed_legacy(base_dir):
    """在指定旧布局目录里建 system.db + 内部仓库 A（借 BT_DATA_DIR 指向它生成）。"""
    os.makedirs(base_dir, exist_ok=True)
    os.environ["BT_DATA_DIR"] = base_dir
    try:
        _seed(base_dir=base_dir)
    finally:
        os.environ.pop("BT_DATA_DIR", None)


def _read_card_title(project="A", item_id=1, actor="alice"):
    from adapters.multi_store import MultiStore
    ms = MultiStore()
    try:
        with ms.actor_scope(actor):
            item = ms.get(item_id, project)
            return item.title if item is not None else None
    finally:
        ms.clear_cache()
        gc.collect()


def _write(path: str, data, encoding="utf-8"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(data, bytes):
        with open(path, "wb") as f:
            f.write(data)
    else:
        with open(path, "w", encoding=encoding) as f:
            f.write(data)


def _child_code(body: str) -> str:
    return ("import os, sys\n"
            "sys.path.insert(0, %r)\n" % ROOT + body)


def _run_child(body: str, env=None):
    e = dict(os.environ)
    e["PYTHONUTF8"] = "1"
    if env:
        e.update(env)
    return subprocess.run([sys.executable, "-c", _child_code(body)],
                          cwd=ROOT, env=e, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=90)


# ---------- 1. 恢复默认删指针失败：必须失败 + 回滚，不能删活动源目录 ----------
def test_restore_default_pointer_write_failure_rolls_back():
    from adapters import data_dir as dd

    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        parent = os.path.join(root, "custom")
        custom = dd.resolve_target_dir(parent)
        res = dd.migrate_data_dir(parent, close_cb=lambda: None)
        assert res["ok"] is True and dd.resolve_data_dir() == custom
        before_custom = _snap(custom)
        ptr = dd.location_file()
        assert os.path.isfile(ptr)
        assert os.path.normcase(json.load(open(ptr, encoding="utf-8"))["data_dir"]) \
            == os.path.normcase(os.path.abspath(custom))

        real_replace = os.replace

        def bad_replace(src, dst, *a, **k):
            if os.path.normcase(os.path.abspath(str(dst))) == os.path.normcase(ptr):
                raise PermissionError(13, "模拟指针文件被占用", str(dst))
            return real_replace(src, dst, *a, **k)

        os.replace = bad_replace
        try:
            try:
                dd.restore_default(close_cb=lambda: None)
            except Exception as e:                  # noqa: BLE001
                err = str(e)
            else:
                raise AssertionError("写指针失败不能返回成功")
        finally:
            os.replace = real_replace
        assert "已回滚" in err or "指针" in err or "Permission" in err, err
        # 指针仍在、仍指向自定义目录；源数据原样；默认目录没留下半截目标或标记
        assert os.path.isfile(ptr)
        assert os.path.normcase(json.load(open(ptr, encoding="utf-8"))["data_dir"]) \
            == os.path.normcase(os.path.abspath(custom))
        assert dd.resolve_data_dir() == os.path.abspath(custom)
        assert _snap(custom) == before_custom
        assert not os.path.exists(os.path.join(default, "system.db"))
        assert not os.path.exists(dd._marker_path(default))
        assert _read_card_title() == "初始卡"

        # 旧指针（上一默认目录内 location.json）清理失败无害：新指针（权威）仍有效、源照常清理
        before_custom = _snap(custom)
        legacy_ptr = dd.legacy_location_file()
        _write(legacy_ptr, json.dumps({"version": 1, "data_dir": custom}))
        real_remove = os.remove

        def bad_legacy(path, *a, **k):
            if os.path.normcase(os.path.abspath(str(path))) == os.path.normcase(legacy_ptr):
                raise PermissionError(13, "模拟旧指针被占用", str(path))
            return real_remove(path, *a, **k)

        os.remove = bad_legacy
        try:
            dd.restore_default(close_cb=lambda: None)
        finally:
            os.remove = real_remove
        assert os.path.normcase(json.load(open(ptr, encoding="utf-8"))["data_dir"]) \
            == os.path.normcase(default)
        assert dd.resolve_data_dir() == default
        assert not os.path.exists(custom)
        assert _read_card_title() == "初始卡"


# ---------- 2. Windows junction 别名不能绕过包含检查 ----------
def test_windows_junction_alias_cannot_bypass_containment():
    from adapters import data_dir as dd

    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        before = _snap(default)
        if os.name == "nt":
            import _winapi
            link = os.path.join(root, "alias_to_default")
            _winapi.CreateJunction(default, link)
            try:
                dd.migrate_data_dir(link)
            except ValueError as e:
                assert "包含" in str(e) or "就是当前" in str(e) or "别名" in str(e), e
            else:
                raise AssertionError("junction 指向旧目录时不能视为独立目标")
            # 目标父目录别名指向旧目录父级 → 实际目标就是当前目录
            parent_alias = os.path.join(root, "alias_parent")
            _winapi.CreateJunction(os.path.dirname(default), parent_alias)
            try:
                dd.migrate_data_dir(parent_alias)
            except ValueError as e:
                assert "包含" in str(e) or "就是当前" in str(e) or "别名" in str(e), e
            else:
                raise AssertionError("父目录 junction 别名应被拒绝")
            assert os.path.isdir(link)
            assert os.path.isfile(os.path.join(link, "system.db"))
        else:
            link = os.path.join(root, "alias_to_default")
            try:
                os.symlink(default, link, target_is_directory=True)
            except OSError:
                print("skip: 平台不支持目录符号链接")
                return
            try:
                dd.migrate_data_dir(link)
            except ValueError as e:
                assert "包含" in str(e) or "就是当前" in str(e) or "别名" in str(e), e
            else:
                raise AssertionError("符号链接别名应被拒绝")
        assert _snap(default) == before
        assert os.path.isfile(os.path.join(default, "system.db"))
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)
        assert _read_card_title() == "初始卡"


# ---------- 3. 旧布局迁到非空目标：预存私有 SQLite 侧车算冲突、原样保留 ----------
def test_legacy_migration_preexisting_private_sidecars_conflict_and_keep():
    from adapters import data_dir as dd

    with _isolated() as root:
        legacy = dd.legacy_default_data_dir()
        _seed_legacy(legacy)
        assert dd.data_dir_info()["mode"] == "legacy"
        parent = os.path.join(root, "legacy_target")
        target = dd.resolve_target_dir(parent)
        os.makedirs(target, exist_ok=True)
        private = {
            "system.db-wal": b"PRIVATE-WAL-BYTES",
            os.path.join("projects", "A", "issues.db-journal"): b"PRIVATE-JOURNAL-BYTES",
            "system.db-shm": b"PRIVATE-SHM-BYTES",
        }
        for rel, data in private.items():
            _write(os.path.join(target, rel), data)
        try:
            dd.migrate_data_dir(parent)
        except ValueError as e:
            assert "冲突" in str(e), e
            assert "wal" in str(e) or "journal" in str(e) or "shm" in str(e), e
        else:
            raise AssertionError("目标预存私有 SQLite 侧车应判冲突")
        for rel, data in private.items():
            p = os.path.join(target, rel)
            assert os.path.isfile(p) and open(p, "rb").read() == data, rel
        assert not os.path.exists(dd.location_file())
        assert os.path.isfile(os.path.join(legacy, "system.db"))
        assert not os.path.exists(os.path.join(target, "system.db"))

        # 清掉私有侧车后可正常迁移，旧源只清理软件自己的数据
        for rel in private:
            os.remove(os.path.join(target, rel))
        res = dd.migrate_data_dir(parent)
        assert res["ok"] is True and res["to"] == os.path.abspath(target)
        assert os.path.isfile(os.path.join(target, "system.db"))
        assert not os.path.exists(os.path.join(legacy, "system.db"))
        assert _read_card_title() == "初始卡"


# ---------- 4. 硬退出在复制 system.db 时：不误选半迁移目标，重试可恢复 ----------
def test_crash_mid_copy_does_not_select_half_migrated_default_target():
    from adapters import data_dir as dd

    modes = [("hook", "system.db", 77), ("hook", "projects/A/issues.db", 77),
             ("backup", "system.db", 79)]
    for mode, crash_rel, want_rc in modes:
        with _isolated() as root:
            legacy = dd.legacy_default_data_dir()
            _seed_legacy(legacy)
            _write(os.path.join(legacy, "private_keep.txt"), "KEEP")
            if mode == "hook":
                body = (
                    "from adapters import data_dir as dd\n"
                    "def sync(stage, info=None):\n"
                    "    info = info or {}\n"
                    "    if stage == 'copied_file' and str(info.get('rel') or '').replace('\\\\', '/') == %r:\n"
                    "        os._exit(%d)\n"
                    "dd.restore_default(close_cb=lambda: None, _sync=sync)\n"
                    % (crash_rel, want_rc)
                )
            else:
                body = (
                    "from adapters import data_dir as dd\n"
                    "_orig = dd._backup_sqlite\n"
                    "def _bad(src, dst):\n"
                    "    _orig(src, dst)\n"
                    "    if os.path.basename(src) == 'system.db':\n"
                    "        os._exit(%d)\n"
                    "dd._backup_sqlite = _bad\n"
                    "dd.restore_default(close_cb=lambda: None)\n" % want_rc
                )
            r = _run_child(body)
            assert r.returncode == want_rc, (mode, crash_rel, r.returncode, r.stdout, r.stderr)
            default = dd.default_data_dir()
            assert os.path.isfile(dd._marker_path(default)), "崩溃后应留下未完成迁移标记"
            # 下次解析必须仍选旧版默认目录，而不是半迁移的默认目标
            assert dd.resolve_data_dir() == legacy, (mode, crash_rel, dd.resolve_data_dir())
            assert dd.data_dir_info()["mode"] == "legacy"
            assert os.path.isfile(os.path.join(legacy, "system.db"))
            # 重试恢复（首次访问自动升级 / 显式调用同一路径）：回滚半成品后完整迁入新默认
            res = dd.upgrade_default_layout()
            assert res["ok"] is True and res["data_dir"] == default, res
            assert not os.path.exists(dd._marker_path(default))
            assert dd.resolve_data_dir() == default
            assert os.path.isfile(os.path.join(default, "system.db"))
            assert os.path.isfile(os.path.join(default, "projects", "A", "issues.db"))
            assert not os.path.exists(os.path.join(default, "system.db-wal"))
            assert not [n for n in os.listdir(default) if ".bt-tmp-" in n], "临时文件应已清理"
            assert not os.path.exists(os.path.join(legacy, "system.db"))
            assert open(os.path.join(legacy, "private_keep.txt"), encoding="utf-8").read() == "KEEP"
            assert _read_card_title() == "初始卡"


def test_crash_restore_from_custom_pointer_still_selects_custom_and_recovers():
    from adapters import data_dir as dd

    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        parent = os.path.join(root, "custom")
        custom = dd.resolve_target_dir(parent)
        res = dd.migrate_data_dir(parent)
        assert res["ok"] is True and dd.resolve_data_dir() == custom
        body = (
            "from adapters import data_dir as dd\n"
            "def sync(stage, info=None):\n"
            "    info = info or {}\n"
            "    if stage == 'copied_file' and str(info.get('rel') or '').replace('\\\\', '/') == 'system.db':\n"
            "        os._exit(77)\n"
            "dd.restore_default(close_cb=lambda: None, _sync=sync)\n"
        )
        r = _run_child(body)
        assert r.returncode == 77, (r.returncode, r.stdout, r.stderr)
        # 指针仍指向自定义目录；默认目标只是带标记的半成品，不被选中
        assert os.path.isfile(dd._marker_path(default))
        assert os.path.isfile(dd.location_file())
        assert dd.resolve_data_dir() == custom
        assert _read_card_title() == "初始卡"
        res2 = dd.restore_default()
        assert res2["ok"] is True and res2["restored_default"] is True
        assert not os.path.exists(dd._marker_path(default))
        assert not os.path.exists(custom)
        assert dd.resolve_data_dir() == default
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)
        assert _read_card_title() == "初始卡"


def test_crash_mid_copy_custom_target_recovered_on_retry():
    from adapters import data_dir as dd

    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        parent = os.path.join(root, "custom_crash")
        target = dd.resolve_target_dir(parent)
        body = (
            "from adapters import data_dir as dd\n"
            "def sync(stage, info=None):\n"
            "    info = info or {}\n"
            "    if stage == 'copied_file' and str(info.get('rel') or '').replace('\\\\', '/') == 'system.db':\n"
            "        os._exit(78)\n"
            "dd.migrate_data_dir(%r, close_cb=lambda: None, _sync=sync)\n" % parent
        )
        r = _run_child(body)
        assert r.returncode == 78, (r.returncode, r.stdout, r.stderr)
        # 指针未切 → 仍指向默认源；目标只带标记，不被当成有效数据目录
        assert dd.resolve_data_dir() == default
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)
        assert os.path.isfile(dd._marker_path(target))
        assert _read_card_title() == "初始卡"
        # 重试：先按清单回滚上次半成品，再迁移成功
        res = dd.migrate_data_dir(parent)
        assert res["ok"] is True and res["to"] == target
        assert dd.resolve_data_dir() == target
        assert not os.path.exists(dd._marker_path(target))
        assert not os.path.exists(os.path.join(default, "system.db"))
        assert _read_card_title() == "初始卡"


# ---------- 5. 坏的新指针不能屏蔽有效的旧指针 ----------
def test_broken_new_pointer_does_not_mask_valid_legacy_pointer():
    from adapters import data_dir as dd

    with _isolated() as root:
        legacy = dd.legacy_default_data_dir()
        old_custom = os.path.join(root, "old_custom")
        _seed_legacy(old_custom)
        legacy_ptr = dd.legacy_location_file()
        _write(legacy_ptr, json.dumps({"version": 1, "data_dir": old_custom}))
        new_ptr = dd.location_file()
        _write(new_ptr, "{broken json")

        loc = dd.read_location()
        assert loc["ok"] is True and loc["path"] == legacy_ptr, loc
        assert os.path.normcase(loc["data_dir"]) == os.path.normcase(os.path.abspath(old_custom))
        assert dd.resolve_data_dir() == os.path.abspath(old_custom)
        info = dd.data_dir_info()
        assert info["mode"] == "custom" and info["location_ok"] is True, info
        assert info["location_path"] == legacy_ptr
        assert _read_card_title() == "初始卡"

        parent = os.path.join(root, "moved")
        target = dd.resolve_target_dir(parent)
        res = dd.migrate_data_dir(parent)
        assert res["ok"] is True and res["to"] == target
        new_ptr = dd.location_file()
        assert json.load(open(new_ptr, encoding="utf-8"))["data_dir"] == os.path.abspath(target)
        assert not os.path.exists(legacy_ptr)
        assert dd.resolve_data_dir() == os.path.abspath(target)
        assert _read_card_title() == "初始卡"


# ---------- 6a. 切换后写入源的文件 / 被改动的源文件不能被清理 ----------
def test_post_switch_source_writes_are_preserved():
    from adapters import data_dir as dd

    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        _write(os.path.join(default, "private.txt"), "ORIG")
        parent = os.path.join(root, "moved")
        target = dd.resolve_target_dir(parent)

        def sync(stage, info=None):
            if stage == "switched":
                _write(os.path.join(default, "late_new.txt"), "LATE-NEW")
                _write(os.path.join(default, "private.txt"), "CHANGED-LATE")
                _write(os.path.join(default, "late_dir", "n.txt"), "LATE-SUB")

        res = dd.migrate_data_dir(parent, _sync=sync)
        assert res["ok"] is True
        assert open(os.path.join(target, "private.txt"), encoding="utf-8").read() == "ORIG"
        # 后写 / 改动的源文件保留（不删不改）
        assert open(os.path.join(default, "late_new.txt"), encoding="utf-8").read() == "LATE-NEW"
        assert open(os.path.join(default, "private.txt"), encoding="utf-8").read() == "CHANGED-LATE"
        assert open(os.path.join(default, "late_dir", "n.txt"), encoding="utf-8").read() == "LATE-SUB"
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(target)
        assert not os.path.exists(os.path.join(default, "location.json"))
        assert not os.path.exists(os.path.join(default, "system.db"))
        assert "private.txt" in (res.get("leftovers") or [])
        assert _read_card_title() == "初始卡"

    # 自定义托管目录作源：切换后写入的私有文件同样保留，不整目录删
    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        p1 = os.path.join(root, "p1")
        res1 = dd.migrate_data_dir(p1)
        src = dd.resolve_target_dir(p1)
        assert res1["ok"] is True and dd.resolve_data_dir() == src

        def sync2(stage, info=None):
            if stage == "switched":
                _write(os.path.join(src, "late_only_here.txt"), "LATE-CUSTOM")

        p2 = os.path.join(root, "p2")
        dst = dd.resolve_target_dir(p2)
        res2 = dd.migrate_data_dir(p2, _sync=sync2)
        assert res2["ok"] is True and res2["to"] == dst
        assert open(os.path.join(src, "late_only_here.txt"), encoding="utf-8").read() == "LATE-CUSTOM"
        assert os.path.isfile(os.path.join(src, "late_only_here.txt"))
        assert not os.path.exists(os.path.join(src, "system.db")), "未改动的源文件应已清理"
        assert _read_card_title() == "初始卡"


# ---------- 6b. 回滚期间写入目标的私有文件不能被清理 ----------
def test_rollback_preserves_foreign_files_written_into_target():
    from adapters import data_dir as dd

    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        _write(os.path.join(default, "log", "x.log"), "x")
        before = _snap(default)
        parent = os.path.join(root, "fail_place")
        target = dd.resolve_target_dir(parent)
        orig = dd._verify_whole_folder

        def boom(old_abs, tgt, *a, **k):
            _write(os.path.join(tgt, "root_private.txt"), "FOREIGN-ROOT")
            _write(os.path.join(tgt, "log", "foreign.log"), "FOREIGN-LOG")
            _write(os.path.join(tgt, "projects", "A", "foreign.txt"), "FOREIGN-REPO")
            raise RuntimeError("模拟校验失败")

        dd._verify_whole_folder = boom
        try:
            try:
                dd.migrate_data_dir(parent)
            except ValueError as e:
                assert "已回滚" in str(e), e
            else:
                raise AssertionError("校验失败应回滚")
        finally:
            dd._verify_whole_folder = orig
        # 回滚期间写入目标的私有文件全部保留
        assert open(os.path.join(target, "root_private.txt"), encoding="utf-8").read() == "FOREIGN-ROOT"
        assert open(os.path.join(target, "log", "foreign.log"), encoding="utf-8").read() == "FOREIGN-LOG"
        assert open(os.path.join(target, "projects", "A", "foreign.txt"),
                    encoding="utf-8").read() == "FOREIGN-REPO"
        # 属于本次迁移且未改动的目标文件已回滚；标记已清
        assert not os.path.exists(os.path.join(target, "system.db"))
        assert not os.path.exists(os.path.join(target, "log", "x.log"))
        assert not os.path.exists(os.path.join(target, "projects", "A", "issues.db"))
        assert not os.path.exists(dd._marker_path(target))
        assert _snap(default) == before
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)
        assert _read_card_title() == "初始卡"


# ---------- 7. 持有源 SQLite 连接：不得假成功；关闭后可正常迁移 / 恢复 ----------
def test_active_source_sqlite_connection_cancels_instead_of_false_success():
    from adapters import data_dir as dd

    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        p1 = os.path.join(root, "p1")
        res1 = dd.migrate_data_dir(p1)
        src = dd.resolve_target_dir(p1)
        assert res1["ok"] is True and dd.resolve_data_dir() == src
        before_src = _snap(src)

        conn = sqlite3.connect(os.path.join(src, "system.db"))
        try:
            conn.execute("SELECT COUNT(*) FROM settings").fetchone()
            p2 = os.path.join(root, "p2")
            target2 = dd.resolve_target_dir(p2)
            try:
                dd.migrate_data_dir(p2)
            except ValueError as e:
                assert "占用" in str(e) or "不可删除" in str(e), e
            else:
                raise AssertionError("源 SQLite 连接未关闭时迁移不能报成功")
            # 源原样、指针不变、目标无残留、不留下旧 system.db 冲突
            assert dd.resolve_data_dir() == src
            assert _snap(src) == before_src
            assert os.path.isfile(dd.location_file())
            assert json.load(open(dd.location_file(), encoding="utf-8"))["data_dir"] \
                == os.path.abspath(src)
            assert not os.path.exists(target2) or not os.listdir(target2)
            assert _read_card_title() == "初始卡"
        finally:
            conn.close()

        # 关闭连接后正常迁移并删源；随后恢复默认不冲突、数据完整
        p2 = os.path.join(root, "p2")
        target2 = dd.resolve_target_dir(p2)
        res2 = dd.migrate_data_dir(p2)
        assert res2["ok"] is True and res2["to"] == target2
        assert not os.path.exists(src), "源清理后不应残留旧 system.db 导致下次恢复冲突"
        assert _read_card_title() == "初始卡"
        res3 = dd.restore_default()
        assert res3["ok"] is True and res3["restored_default"] is True
        assert dd.resolve_data_dir() == default
        assert os.path.isfile(os.path.join(default, "system.db"))
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)
        assert _read_card_title() == "初始卡"


# ---------- 8. C / D 双盘往返（仅当有可写 D 盘临时目录） ----------
def _second_drive_temp():
    cands = []
    env = os.environ.get("BT_SECOND_DRIVE_TEMP")
    if env:
        cands.append(env)
    for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
        cands.extend([letter + r":\Temp", letter + r":\tmp"])
    for cand in cands:
        try:
            if os.path.isdir(cand) and os.access(cand, os.W_OK):
                return cand
        except OSError:
            pass
    return None


def test_cross_drive_c_to_d_and_back_roundtrip():
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    from adapters.workspaces import Workspaces

    dtemp = _second_drive_temp()
    if not dtemp:
        print("skip: 没有可用的 D 盘临时目录")
        return
    with _isolated() as root:
        default = dd.default_data_dir()
        if os.path.splitdrive(default)[0].upper() == os.path.splitdrive(dtemp)[0].upper():
            print("skip: 临时 LOCALAPPDATA 已在第二块盘")
            return
        ext_dir = os.path.join(root, "external_repo")
        os.makedirs(ext_dir)
        ext_db = os.path.join(ext_dir, "issues.db")
        _seed(external_db=ext_db)
        ext_mtime = os.path.getmtime(ext_db)
        _write(os.path.join(default, "log", "x.log"), "log-content")
        _write(os.path.join(default, "private.txt"), "KEEP-ME")
        work = tempfile.mkdtemp(prefix="bt_data_xdrive_", dir=dtemp)
        try:
            parent = os.path.join(work, "place")
            target = dd.resolve_target_dir(parent)
            assert os.path.splitdrive(target)[0].upper() == os.path.splitdrive(dtemp)[0].upper()
            res = dd.migrate_data_dir(parent)
            assert res["ok"] is True and res["to"] == os.path.abspath(target)
            assert not os.path.exists(default)
            assert open(os.path.join(target, "private.txt"), encoding="utf-8").read() == "KEEP-ME"
            assert open(os.path.join(target, "log", "x.log"), encoding="utf-8").read() == "log-content"
            c = sqlite3.connect(os.path.join(target, "system.db"))
            try:
                rows = {r[0]: r[1] for r in c.execute("SELECT code, db FROM projects")}
            finally:
                c.close()
            assert os.path.normcase(rows["A"]) == os.path.normcase(
                os.path.join(target, "projects", "A", "issues.db"))
            assert os.path.normcase(rows["Ext"]) == os.path.normcase(ext_db)
            assert os.path.isfile(ext_db) and os.path.getmtime(ext_db) == ext_mtime
            assert _read_card_title() == "初始卡"
            assert sorted(p.code for p in MultiStore().list_projects()) == ["A", "Ext"]

            # D → C 恢复默认：整体迁回，C 上源目录清理，D 源文件夹清理
            res2 = dd.restore_default()
            assert res2["ok"] is True and res2["restored_default"] is True
            assert res2["to"] == default and res2["from"] == os.path.abspath(target)
            assert dd.resolve_data_dir() == default
            assert not os.path.exists(target), "D 盘源 BugTavern_System 文件夹应整体清理"
            assert os.path.isfile(os.path.join(default, "system.db"))
            assert open(os.path.join(default, "private.txt"), encoding="utf-8").read() == "KEEP-ME"
            assert os.path.isfile(os.path.join(default, "projects", "A", "issues.db"))
            ptr = json.load(open(dd.location_file(), encoding="utf-8"))
            assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)
            assert os.path.isfile(ext_db) and os.path.getmtime(ext_db) == ext_mtime
            assert _read_card_title() == "初始卡"
            assert sorted(p.code for p in MultiStore().list_projects()) == ["A", "Ext"]
        finally:
            shutil.rmtree(work, ignore_errors=True)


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
