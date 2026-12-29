# -*- coding: utf-8 -*-
"""系统数据目录位置与文件夹整体迁移。

 · 默认 `%LOCALAPPDATA%\\BugTavern_System`，文件夹里 `system.db` + `log/` 子目录；
 · 设置里选父目录，实际数据目录 = `<父目录>\\BugTavern_System`（本身叫它则直接用）；
 · 改位置时整个 `BugTavern_System` 文件夹整体迁移（改内部仓库路径、外部仓库路径原样保留、
 失败回滚、源文件夹成功后清理）；
 · 兼容既有目录（旧默认 `%LOCALAPPDATA%\\BugTavern` 沿用并标 legacy）与旧指针
 （`%LOCALAPPDATA%\\BugTavern\\location.json`），旧布局源目录只迁软件自己的数据。

全部隔离临时目录 + 合成数据（临时 LOCALAPPDATA / BT_REPOSITORY_ROOT），不碰真实目录。
"""
from __future__ import annotations

import contextlib
import gc
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)


@contextlib.contextmanager
def _isolated():
    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR"]
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_data_sys_") as root:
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
    import hashlib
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


def _seed(base_dir=None, *, user_name="alice", external_db=None):
    """在当前数据目录（或指定 base_dir）建 alice / Hera / 仓库 A / 卡片 #1；可再登记外部仓库 Ext。"""
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    us = UserSettings()
    us.save(user_name=user_name)
    ws = Workspaces()
    ms = MultiStore(ws, settings=us)
    ms.set_actor(user_name)
    ms.add_user("Hera", "agent")
    base = os.path.abspath(base_dir) if base_dir else dd.resolve_data_dir()
    ms.add_project(Project(code="A", name="A"),
                   db_path=os.path.join(base, "projects", "A"), creator=user_name)
    ms.add_member("A", "Hera")
    if external_db:
        ms.add_project(Project(code="Ext", name="Ext"), db_path=external_db,
                       creator=user_name)
    board = ItemBoard(ms, lambda: "2026-12-26T10:00:00")
    board.create("A", "初始卡", actor=user_name, owner=user_name)
    ms.clear_cache()
    gc.collect()
    return base


# ---------- 1. 默认布局：BugTavern_System 文件夹 + system.db + log/ ----------
def test_default_layout_is_bugtavern_system_folder_with_log_subdir():
    from adapters import data_dir as dd, runtime, gui
    import main as main_mod
    from adapters.workspaces import Workspaces

    with _isolated() as root:
        default = dd.default_data_dir()
        assert os.path.basename(default) == "BugTavern_System"
        assert os.path.normcase(default) == os.path.normcase(
            os.path.join(os.environ["LOCALAPPDATA"], "BugTavern", "BugTavern_System"))
        info = dd.data_dir_info()
        assert info["mode"] == "default" and info["data_dir"] == default
        assert info["legacy"] is False
        assert dd.resolve_data_dir() == default
        assert runtime.user_dir() == default
        assert runtime.log_dir() == os.path.join(default, "log")
        assert runtime.restart_log_path() == os.path.join(default, "log", "restart.log")
        assert runtime.restart_child_log_path() == os.path.join(
            default, "log", "restart_child.log")

        _seed()
        gui._restart_log("布局-ui")
        main_mod._boot_log("布局-top")
        assert os.path.isfile(os.path.join(default, "system.db"))
        assert "布局-ui" in open(os.path.join(default, "log", "restart.log"),
                                encoding="utf-8").read()
        assert "[main] 布局-top" in open(os.path.join(default, "log", "restart.log"),
                                        encoding="utf-8").read()
        assert os.path.isfile(os.path.join(default, "projects", "A", "issues.db"))
        # 父目录只保留 BugTavern_System 与 location.json 指针
        assert sorted(os.listdir(dd.parent_dir())) == ["BugTavern_System", "location.json"]
        assert not os.path.exists(dd.previous_default_data_dir())
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)


# ---------- 2. 选父目录 → <父目录>\BugTavern_System；整体迁移文件夹 ----------
def test_change_location_moves_whole_folder_and_rewrites_only_internal_paths():
    import sqlite3
    from adapters import data_dir as dd, runtime, gui

    with _isolated() as root:
        default = dd.default_data_dir()
        ext_dir = os.path.join(root, "external_repo")
        os.makedirs(ext_dir)
        ext_db = os.path.join(ext_dir, "issues.db")
        _seed(external_db=ext_db)
        ext_mtime = os.path.getmtime(ext_db)
        # 文件夹里其它内容（日志 / 私有文件 / 空目录 / 未登记库）随文件夹整体搬走
        os.makedirs(os.path.join(default, "log"), exist_ok=True)
        with open(os.path.join(default, "log", "old.log"), "w", encoding="utf-8") as f:
            f.write("old-log")
        with open(os.path.join(default, "private.txt"), "w", encoding="utf-8") as f:
            f.write("KEEP-ME")
        os.makedirs(os.path.join(default, "empty_private"), exist_ok=True)
        os.makedirs(os.path.join(default, "projects", "U"), exist_ok=True)
        with open(os.path.join(default, "projects", "U", "issues.db"), "w", encoding="utf-8") as f:
            f.write("unregistered")

        parent = os.path.join(root, "new place")
        target = os.path.join(parent, "BugTavern_System")
        assert dd.resolve_target_dir(parent) == os.path.abspath(target)
        res = dd.migrate_data_dir(parent, close_cb=lambda: None)
        assert res["ok"] is True and res["managed_folder"] is True, res
        assert res["to"] == os.path.abspath(target)
        assert res["moved_projects"] == ["A"] and res["external_kept"] == ["Ext"], res
        # 新默认位置（自定义）已搬走整文件夹；父目录只留指向自定义目录的指针
        assert not os.path.exists(default), os.listdir(default)
        assert sorted(os.listdir(dd.parent_dir())) == ["location.json"]
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(target)
        assert dd.resolve_data_dir() == os.path.abspath(target)
        assert dd.data_dir_info()["mode"] == "custom"
        # 整个文件夹都在新位置
        for rel in ("system.db", "log/old.log", "private.txt", "empty_private",
                    "projects/U/issues.db", "projects/A/issues.db"):
            assert os.path.exists(os.path.join(target, *rel.split("/"))), rel
        # 内部仓库路径改写；外部仓库原样
        c = sqlite3.connect(os.path.join(target, "system.db"))
        try:
            rows = {r[0]: r[1] for r in c.execute("SELECT code, db FROM projects")}
        finally:
            c.close()
        assert os.path.normcase(rows["A"]) == os.path.normcase(
            os.path.join(target, "projects", "A", "issues.db"))
        assert os.path.normcase(rows["Ext"]) == os.path.normcase(ext_db), "外部仓库路径保留"
        assert os.path.isfile(ext_db) and os.path.getmtime(ext_db) == ext_mtime
        # 新位置日志跟数据目录
        assert runtime.log_dir() == os.path.join(target, "log")
        gui._restart_log("新位置-ui")
        assert "新位置-ui" in open(os.path.join(target, "log", "restart.log"),
                                  encoding="utf-8").read()
        # 新位置能正常读卡
        from adapters.multi_store import MultiStore
        ms = MultiStore()
        try:
            with ms.actor_scope("alice"):
                assert ms.get(1, "A").title == "初始卡"
                assert sorted(p.code for p in ms.list_projects()) == ["A", "Ext"]
        finally:
            ms.clear_cache()
            gc.collect()


# ---------- 3. 所选目录本身就叫 BugTavern_System → 直接用它（不套娃） ----------
def test_target_already_named_bugtavern_system_used_directly():
    from adapters import data_dir as dd

    with _isolated() as root:
        _seed()
        direct = os.path.join(root, "direct", "BugTavern_System")
        assert dd.resolve_target_dir(direct) == os.path.abspath(direct)
        res = dd.migrate_data_dir(direct, close_cb=lambda: None)
        assert res["ok"] is True and res["to"] == os.path.abspath(direct)
        assert os.path.isfile(os.path.join(direct, "system.db"))
        assert not os.path.exists(os.path.join(direct, "BugTavern_System")), "不能套娃"
        assert dd.resolve_data_dir() == os.path.abspath(direct)


# ---------- 4. 旧默认目录（%LOCALAPPDATA%\BugTavern）兼容沿用，恢复默认迁入新文件夹 ----------
def test_legacy_default_dir_auto_upgrades_into_new_folder_and_keeps_unknown():
    from adapters import data_dir as dd, runtime, gui

    with _isolated() as root:
        legacy = dd.legacy_default_data_dir()
        os.makedirs(legacy, exist_ok=True)
        os.environ["BT_DATA_DIR"] = legacy
        try:
            _seed(base_dir=legacy)
        finally:
            os.environ.pop("BT_DATA_DIR", None)
        # 旧布局残留（旧日志 / evidence / 私有文件）
        os.makedirs(os.path.join(legacy, "logs"), exist_ok=True)
        with open(os.path.join(legacy, "logs", "ui.log"), "w", encoding="utf-8") as f:
            f.write("old-ui")
        with open(os.path.join(legacy, "restart.log"), "w", encoding="utf-8") as f:
            f.write("old-restart")
        os.makedirs(os.path.join(legacy, "evidence"), exist_ok=True)
        with open(os.path.join(legacy, "private.txt"), "w", encoding="utf-8") as f:
            f.write("KEEP")
        # 纯解析仍能看到旧布局（升级前可读）
        assert dd.resolve_data_dir() == legacy
        info = dd.data_dir_info()
        assert info["mode"] == "legacy" and info["legacy"] is True
        assert info["default_dir"] == dd.default_data_dir()

        # 首次访问触发自动升级：旧布局 → 新默认 BugTavern_System 文件夹
        default = dd.default_data_dir()
        res = dd.upgrade_default_layout()
        assert res["ok"] is True and res["upgraded"] is True, res
        assert res["data_dir"] == default
        assert dd.resolve_data_dir() == default
        assert dd.data_dir_info()["mode"] == "default"
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)
        assert os.path.isfile(os.path.join(default, "system.db"))
        assert os.path.isfile(os.path.join(default, "projects", "A", "issues.db"))
        assert not os.path.exists(os.path.join(legacy, "system.db"))
        # 程序拥有日志迁入新数据目录 log/ 后清理源
        assert open(os.path.join(default, "log", "ui.log"), encoding="utf-8").read() == "old-ui"
        assert open(os.path.join(default, "log", "restart.log"), encoding="utf-8").read() == "old-restart"
        assert not os.path.exists(os.path.join(legacy, "logs"))
        assert not os.path.exists(os.path.join(legacy, "restart.log"))
        # 未知文件原位保留
        assert open(os.path.join(legacy, "private.txt"), encoding="utf-8").read() == "KEEP"
        # 升级后日志写新默认的 log/
        assert runtime.log_dir() == os.path.join(default, "log")
        gui._restart_log("新默认-ui")
        assert "新默认-ui" in open(os.path.join(default, "log", "restart.log"),
                                   encoding="utf-8").read()


# ---------- 5. 旧指针（%LOCALAPPDATA%\BugTavern\location.json）兼容读取，切换后清理 ----------
def test_legacy_location_pointer_still_read_and_replaced_on_change():
    from adapters import data_dir as dd

    with _isolated() as root:
        old_custom = os.path.join(root, "old_custom_data")
        os.makedirs(old_custom, exist_ok=True)
        os.environ["BT_DATA_DIR"] = old_custom
        try:
            _seed(base_dir=old_custom)
        finally:
            os.environ.pop("BT_DATA_DIR", None)
        with open(os.path.join(old_custom, "private.txt"), "w", encoding="utf-8") as f:
            f.write("OLD-PRIVATE")
        legacy_ptr = dd.legacy_location_file()
        os.makedirs(os.path.dirname(legacy_ptr), exist_ok=True)
        with open(legacy_ptr, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "data_dir": old_custom}, f)
        assert dd.resolve_data_dir() == os.path.abspath(old_custom)
        info = dd.data_dir_info()
        assert info["mode"] == "custom" and info["location_path"] == legacy_ptr

        parent = os.path.join(root, "moved")
        target = dd.resolve_target_dir(parent)
        res = dd.migrate_data_dir(parent)
        assert res["ok"] is True and res["to"] == target
        assert res["managed_folder"] is False, "旧布局自定义目录只迁软件自己的数据"
        # 新指针已写、旧指针已清
        assert not os.path.exists(legacy_ptr), "切换成功后旧指针应清理"
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(target)
        assert dd.resolve_data_dir() == target
        assert os.path.isfile(os.path.join(target, "system.db"))
        # 旧布局未知文件原位保留不搬不删
        assert open(os.path.join(old_custom, "private.txt"), encoding="utf-8").read() == "OLD-PRIVATE"
        assert not os.path.exists(os.path.join(target, "private.txt"))
        assert not os.path.exists(os.path.join(old_custom, "system.db"))


# ---------- 6. 失败回滚：校验失败 / 冲突 / 不可用 → 目标清干净、源文件夹与指针原样 ----------
def test_whole_folder_failure_rolls_back_and_conflicts_refuse():
    from adapters import data_dir as dd

    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        with open(os.path.join(default, "private.txt"), "w", encoding="utf-8") as f:
            f.write("KEEP")
        os.makedirs(os.path.join(default, "log"), exist_ok=True)
        with open(os.path.join(default, "log", "x.log"), "w", encoding="utf-8") as f:
            f.write("log")
        before = _snap(default)

        # 1) 校验阶段失败（复制完成后）→ 回滚新建的目标内容
        parent = os.path.join(root, "fail_place")
        target = dd.resolve_target_dir(parent)
        orig = dd._verify_whole_folder

        def boom(*args, **kw):
            raise RuntimeError("模拟整文件夹校验失败")

        dd._verify_whole_folder = boom
        try:
            try:
                dd.migrate_data_dir(parent)
            except ValueError as e:
                assert "已回滚" in str(e) and "旧数据原样保留" in str(e), e
            else:
                raise AssertionError("校验失败应回滚")
        finally:
            dd._verify_whole_folder = orig
        assert not os.path.exists(target) or not os.listdir(target), "回滚应清掉目标新建内容"
        assert _snap(default) == before, "源文件夹原样保留"
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default), \
            "未切换：指针仍指向默认目录"
        assert dd.resolve_data_dir() == default

        # 2) 目标 BugTavern_System 已有内容 → 冲突拒绝
        conflict_parent = os.path.join(root, "conflict_place")
        conflict_target = dd.resolve_target_dir(conflict_parent)
        os.makedirs(conflict_target)
        with open(os.path.join(conflict_target, "existing.txt"), "w", encoding="utf-8") as f:
            f.write("x")
        try:
            dd.migrate_data_dir(conflict_parent)
        except ValueError as e:
            assert "冲突" in str(e), e
        else:
            raise AssertionError("目标非空应拒绝")
        assert _snap(default) == before
        assert dd.resolve_data_dir() == default

        # 3) 父路径是文件 → 不可用
        blocked = os.path.join(root, "blocked_file")
        with open(blocked, "w", encoding="utf-8") as f:
            f.write("x")
        try:
            dd.migrate_data_dir(os.path.join(blocked, "child"))
        except ValueError as e:
            assert "不可用" in str(e), e
        else:
            raise AssertionError("不可用目标应拒绝")
        assert _snap(default) == before


# ---------- 7. HTTP API：/api/data_dir/change 返回实际文件夹；恢复默认清双指针 ----------
def test_http_data_dir_change_returns_actual_folder_and_restore():
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.web_api import Api
    from adapters.workspaces import Workspaces

    with _isolated() as root:
        us = UserSettings()
        us.save(user_name="alice")
        ms = MultiStore(Workspaces(), settings=us)
        _seed()
        api = Api(ms)
        st, body, _ct, hdr = api.post("/api/auth/login", {"name": "alice"})
        assert st == 200, body
        cookie = (hdr or {}).get("Set-Cookie", "").split(";")[0]
        headers = {"Cookie": cookie}

        parent = os.path.join(root, "http_place")
        target = dd.resolve_target_dir(parent)
        st, body = api.post("/api/data_dir/change", {"path": parent}, headers=headers)
        data = json.loads(body.decode("utf-8"))
        assert st == 200 and data["ok"] is True, (st, data)
        assert os.path.normcase(data["result"]["to"]) == os.path.normcase(target), data
        assert os.path.normcase(data["data_dir"]["data_dir"]) == os.path.normcase(target)
        assert not os.path.exists(dd.default_data_dir())
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(target)
        assert os.path.isfile(os.path.join(target, "system.db"))

        st, body = api.post("/api/data_dir/restore", {}, headers=headers)
        data = json.loads(body.decode("utf-8"))
        assert st == 200 and data["ok"] is True, (st, data)
        assert data["data_dir"]["mode"] == "default"
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(dd.default_data_dir())
        assert not os.path.exists(target), "恢复默认后源文件夹整体清理"
        assert os.path.isfile(os.path.join(dd.default_data_dir(), "system.db"))
        assert sorted(os.listdir(dd.parent_dir())) == ["BugTavern_System", "location.json"]
        ms.clear_cache()
        gc.collect()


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
