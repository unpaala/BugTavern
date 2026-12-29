# -*- coding: utf-8 -*-
"""系统数据目录 / 登录身份 / 仓库权限回归。

全部使用隔离临时目录 + 合成数据（临时 LOCALAPPDATA / BT_DATA_DIR），不碰真实配置与真实仓库。
"""
from __future__ import annotations

import contextlib
import gc
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)


@contextlib.contextmanager
def _isolated_env(*, appdata: bool = True, data_dir: bool = False):
    """临时 LOCALAPPDATA（默认位置）和 / 或 BT_DATA_DIR；退出时原样恢复。
新建仓库默认落软件目录下 REPOSITORY，测试用 BT_REPOSITORY_ROOT 隔离到临时目录。"""
    keys = ["BT_REPOSITORY_ROOT"]
    if appdata:
        keys.append("LOCALAPPDATA")
    if data_dir:
        keys.append("BT_DATA_DIR")
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_user_") as root:
        os.environ["BT_REPOSITORY_ROOT"] = os.path.join(root, "repos")
        os.makedirs(os.environ["BT_REPOSITORY_ROOT"], exist_ok=True)
        if appdata:
            os.environ["LOCALAPPDATA"] = os.path.join(root, "localappdata")
            os.makedirs(os.environ["LOCALAPPDATA"], exist_ok=True)
        if data_dir:
            os.environ["BT_DATA_DIR"] = os.path.join(root, "data")
            os.makedirs(os.environ["BT_DATA_DIR"], exist_ok=True)
        try:
            yield root
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            gc.collect()


def _j(body):
    return json.loads(body.decode("utf-8"))


def _close(ms) -> None:
    if ms is not None:
        ms.clear_cache()
    gc.collect()


# ---------- 1. 数据目录解析优先级 / location.json ----------
def test_data_dir_resolution_and_location_pointer():
    from adapters import data_dir as dd
    with _isolated_env(appdata=True) as root:
        os.environ.pop("BT_DATA_DIR", None)
        default = dd.default_data_dir()
        assert os.path.normcase(default) == os.path.normcase(
            os.path.join(os.environ["LOCALAPPDATA"], "BugTavern", "BugTavern_System"))
        assert dd.resolve_data_dir() == default
        info = dd.data_dir_info()
        assert info["mode"] == "default" and info["can_change"] is True
        assert info["location_exists"] is False

        custom = os.path.join(root, "custom_dir")
        dd.write_location(custom)
        assert os.path.isfile(dd.location_file())
        assert dd.resolve_data_dir() == custom
        info = dd.data_dir_info()
        assert info["mode"] == "custom" and info["custom"] is True and info["can_change"] is True

        # BT_DATA_DIR 最高优先（压过 location.json），并锁定设置里改目录
        env_dir = os.path.join(root, "env_dir")
        os.environ["BT_DATA_DIR"] = env_dir
        assert dd.resolve_data_dir() == env_dir
        info = dd.data_dir_info()
        assert info["mode"] == "env" and info["bt_data_dir"] is True and info["can_change"] is False
        try:
            dd.migrate_data_dir(os.path.join(root, "nope"))
        except ValueError as e:
            assert "BT_DATA_DIR" in str(e), e
        else:
            raise AssertionError("BT_DATA_DIR 生效时应拒绝改目录")
        os.environ.pop("BT_DATA_DIR", None)

        # location.json 坏了 → 回落到默认目录，但报告 location_ok=False
        with open(dd.location_file(), "w", encoding="utf-8") as f:
            f.write("{bad json")
        assert dd.resolve_data_dir() == default
        info = dd.data_dir_info()
        assert info["mode"] == "default" and info["location_ok"] is False
        # 写回默认目录 = 指针指向默认目录（父目录保留一个指针）
        dd.write_location(default)
        assert json.load(open(dd.location_file(), encoding="utf-8"))["data_dir"] == default


# ---------- 2. 旧 JSON 合并进 system.db ----------
def test_legacy_json_migration_to_system_db():
    from adapters import read_state
    from adapters.sqlite_repo import SqliteStore
    from adapters.system_db import SystemDB
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces

    with _isolated_env(appdata=True, data_dir=True) as root:
        legacy = os.environ["BT_DATA_DIR"]
        os.makedirs(legacy, exist_ok=True)
        try:
            db = os.path.join(legacy, "projects", "p1", "issues.db")
            st = SqliteStore(db)
            st.add_member("olduser")
            st.add_member("bob")
            del st
            with open(os.path.join(legacy, "settings.json"), "w", encoding="utf-8") as f:
                json.dump({"user_name": "olduser", "ledger_template": "我的模板",
                           "last_attach_dir": r"D:\附件", "locale": "en",
                           "custom_pref": {"keep": 1},
                           "members": [{"name": "olduser", "kind": "user"},
                                       {"name": "bob", "kind": "user"}]}, f, ensure_ascii=False)
            with open(os.path.join(legacy, "workspaces.json"), "w", encoding="utf-8") as f:
                json.dump({"version": 2, "projects": [
                    {"code": "p1", "name": "P1", "alias": "p", "db": db, "color": "#abc",
                     "repo": "R", "agents_md": ""}],
                    "removed": ["ghost"]}, f, ensure_ascii=False)
            with open(os.path.join(legacy, "read_markers.json"), "w", encoding="utf-8") as f:
                json.dump({"bob": {"p1:#1": "2026-12-01T00:00:00", "_t": "2026-12-01T00:00:00"}}, f)

            us = UserSettings(os.path.join(legacy, "settings.json"))
            assert us.db_path == os.path.join(legacy, "system.db")
            d = us.load()
            assert d["user_name"] == "olduser" and d["system_admin"] == "olduser"
            assert d["ledger_template"] == "我的模板" and d["last_attach_dir"] == r"D:\附件"
            assert d["locale"] == "en" and d["custom_pref"] == {"keep": 1}, "未知偏好键也保留"
            assert [(m["name"], m["kind"]) for m in d["members"]] == [
                ("olduser", "user"), ("bob", "user")]

            ws = Workspaces(os.path.join(legacy, "workspaces.json"))
            rows = ws.load()
            assert [(r["code"], r["name"], r["alias"], r["db"], r["color"], r["repo"]) for r in rows] == [
                ("p1", "P1", "p", db, "#abc", "R")]
            assert "ghost" in ws.removed_codes()
            assert read_state.last_read("bob", "p1", "#1") == "2026-12-01T00:00:00"

            # 旧文件已经搬进 system.db 并删掉；再开一次不覆盖新值
            for name in ("settings.json", "workspaces.json", "read_markers.json"):
                assert not os.path.exists(os.path.join(legacy, name)), name
            ts = read_state.mark_read("olduser", "p1", "#1", at="2026-12-02T00:00:00")
            assert ts == "2026-12-02T00:00:00"
            us.save(last_attach_dir=r"E:\新附件")
            us2 = UserSettings(os.path.join(legacy, "settings.json"))
            d2 = us2.load()
            assert d2["ledger_template"] == "我的模板" and d2["last_attach_dir"] == r"E:\新附件"
            assert read_state.last_read("olduser", "p1", "#1") == "2026-12-02T00:00:00"
            assert not [n for n in os.listdir(legacy) if n.endswith(".tmp")]
            assert SystemDB(us2.db_path).meta_get("legacy_migrated") == "1"
        finally:
            gc.collect()

        # 一个旧文件坏了：整批拒绝、保留全部原件并明确报错；修复后重启重试完整迁入
        bad = os.path.join(root, "badlegacy")
        os.makedirs(bad)
        p_settings = os.path.join(bad, "settings.json")
        p_ws = os.path.join(bad, "workspaces.json")
        p_read = os.path.join(bad, "read_markers.json")
        with open(p_settings, "w", encoding="utf-8") as f:
            json.dump({"user_name": "good", "locale": "zh-TW"}, f)
        with open(p_ws, "w", encoding="utf-8") as f:
            f.write('{"projects": [{"code": "A", "db": "C:/tmp/A/issues.db"')
        with open(p_read, "w", encoding="utf-8") as f:
            json.dump({"good": {"A:#1": "2026-12-01T00:00:00"}}, f)
        try:
            UserSettings(p_settings)
        except ValueError as e:
            assert "旧配置损坏" in str(e) and "workspaces.json" in str(e), e
        else:
            raise AssertionError("截断的 workspaces.json 应整批拒绝")
        assert not os.path.exists(os.path.join(bad, "system.db")), "损坏时不能建半截 system.db"
        assert os.path.isfile(p_settings) and os.path.isfile(p_ws) and os.path.isfile(p_read), "原件全部保留"
        with open(p_ws, "w", encoding="utf-8") as f:
            json.dump({"projects": [{"code": "A", "name": "A", "db": os.path.join(bad, "A", "issues.db")}]}, f)
        usb = UserSettings(p_settings)
        assert usb.load()["user_name"] == "good" and usb.load()["locale"] == "zh-TW"
        assert Workspaces(os.path.join(bad, "workspaces.json")).load()[0]["db"] == os.path.join(bad, "A", "issues.db")
        assert SystemDB(os.path.join(bad, "system.db")).read_markers_all()["good"]["A:#1"] == "2026-12-01T00:00:00"
        assert not any(os.path.exists(p) for p in (p_settings, p_ws, p_read)), "修复迁移成功后旧文件才删"
        assert UserSettings(p_settings).load()["locale"] == "zh-TW"
        gc.collect()

        # 顶层不是对象（例如数组 []）也明确拒绝，不能悄悄删掉原件
        arr = os.path.join(root, "arrlegacy")
        os.makedirs(arr)
        for name in ("settings.json", "workspaces.json"):
            with open(os.path.join(arr, name), "w", encoding="utf-8") as f:
                f.write("[]")
        try:
            UserSettings(os.path.join(arr, "settings.json"))
        except ValueError as e:
            assert "旧配置损坏" in str(e) and "JSON 对象" in str(e), e
        else:
            raise AssertionError("空数组顶层应拒绝")
        assert not os.path.exists(os.path.join(arr, "system.db"))
        assert os.path.isfile(os.path.join(arr, "settings.json"))
        assert os.path.isfile(os.path.join(arr, "workspaces.json"))


# ---------- 3. 仓库管理员存各自 issues.db / 首次升级接管 / 重复升级不覆盖移交 ----------
def test_repo_admin_upgrade_takeover_and_no_overwrite_transfer():
    from adapters.multi_store import MultiStore
    from adapters.sqlite_repo import SqliteStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces

    with _isolated_env(appdata=True) as root:
        os.environ.pop("BT_DATA_DIR", None)
        data = os.path.join(root, "upgrade")
        os.makedirs(data)
        db = os.path.join(data, "projects", "legacy", "issues.db")
        st = SqliteStore(db)
        st.add_member("bob")
        st.add_member("carol")
        assert st.get_admin() == ""
        del st
        gc.collect()
        ws = Workspaces(os.path.join(data, "workspaces.json"))
        ws.add("legacy", "Legacy", db)
        with open(os.path.join(data, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"user_name": "alice"}, f)      # 本机原用户名，不在原成员里
        us = UserSettings(os.path.join(data, "settings.json"))
        ms = MultiStore(ws, settings=us)
        assert ms.list_members("legacy")[0]["name"] == "bob", "原成员顺序保留"
        names = [m["name"] for m in ms.list_members("legacy")]
        assert names == ["bob", "carol", "alice"], names
        assert ms._store("legacy").get_admin() == "alice", "本机原用户名接管管理员"
        assert any(m["name"] == "alice" and m["admin"] for m in ms.list_members("legacy"))
        assert SqliteStore(db).get_admin() == "alice", "管理员存各自 issues.db（随库走）"

        # 原子移交给本库普通成员 bob；原管理员 alice 降为成员并可退出
        with ms.actor_scope("alice"):
            res = ms.transfer_admin("legacy", "bob")
            assert res["previous"] == "alice" and res["admin"] == "bob"
            ms.leave_member("legacy", "alice")
        assert SqliteStore(db).get_admin() == "bob"
        assert [m["name"] for m in ms.list_members("legacy")] == ["bob", "carol"]
        # 拿旧管理员再交一次：拒绝（原子校验 meta.admin）
        try:
            SqliteStore(db).transfer_admin("alice", "carol")
        except ValueError as e:
            assert "管理员已经变了" in str(e), e
        else:
            raise AssertionError("旧管理员应无法再次移交")

        # 重复升级 / 重启：不覆盖已移交的管理员，也不把原用户名加回来
        _close(ms)
        ms2 = MultiStore(ws, settings=us)
        assert ms2._store("legacy").get_admin() == "bob", "重复升级不能覆盖移交"
        assert [m["name"] for m in ms2.list_members("legacy")] == ["bob", "carol"]
        _close(ms2)

        # 源码里不能硬编码私人身份（升级接管只看本机用户名）
        for rel in ("adapters/data_dir.py", "adapters/system_db.py", "adapters/user_settings.py",
                    "adapters/workspaces.py", "adapters/multi_store.py", "adapters/web_api.py",
                    "adapters/cli.py", "core/projects/permissions.py"):
            text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
            assert "unpaala" not in text, "不能硬编码私人身份：%s" % rel


# ---------- 4. 数据目录安全迁移 / 冲突 / 不可用 / 回滚 / 恢复默认 / 外部仓库保留 ----------
def test_data_dir_migration_conflict_rollback_restore():
    from adapters import data_dir as dd
    from adapters import read_state
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    with _isolated_env(appdata=True) as root:
        os.environ.pop("BT_DATA_DIR", None)
        default = dd.default_data_dir()
        us = UserSettings()
        us.save(user_name="owner", ledger_template="迁移模板")
        ws = Workspaces()
        ms = MultiStore(ws, settings=us)
        ext_dir = os.path.join(root, "external_repo")
        os.makedirs(ext_dir)
        ext_db = os.path.join(ext_dir, "issues.db")
        # 新建仓库默认落软件目录 REPOSITORY；这里要验证「位于数据目录内的旧仓库」迁移，
        # 所以按旧布局显式建在系统数据目录下 projects/内部（已有库兼容路径）。
        ms.add_project(Project(code="内部", name="内部"),
                       db_path=os.path.join(default, "projects", "内部"), creator="owner")
        ms.add_project(Project(code="Ext", name="Ext"), db_path=ext_db, creator="owner")
        # 记一条移除记录（tombstone）
        ws.add("ghost", "ghost", os.path.join(root, "ghost", "issues.db"))
        ws.remove("ghost")
        board = ItemBoard(ms, lambda: "2026-12-26T10:00:00")
        a = board.create("内部", "内部卡", owner="owner")
        b = board.create("Ext", "外部卡", owner="owner")
        read_state.mark_read("owner", "内部", a.id, at="2026-12-26T11:00:00")
        ext_inode_mtime = os.path.getmtime(ext_db)
        target = os.path.join(root, "custom_data")
        mm = os.makedirs(target, exist_ok=True)     # 已有空父目录允许迁入
        target = dd.resolve_target_dir(target)      # 实际数据目录 = <父目录>\BugTavern_System
        res = dd.migrate_data_dir(os.path.dirname(target), close_cb=ms.clear_cache)
        assert res["ok"] is True and "内部" in res["moved_projects"]
        assert "Ext" in res["external_kept"]
        assert res["restored_default"] is False
        assert res["to"] == target and res["managed_folder"] is True
        # 指针 / 数据位置 / 内部库路径改写 / 外部库路径原样
        assert json.load(open(dd.location_file(), encoding="utf-8"))["data_dir"] == os.path.abspath(target)
        assert dd.resolve_data_dir() == os.path.abspath(target)
        assert dd.data_dir_info()["mode"] == "custom"
        assert os.path.isfile(os.path.join(target, "system.db"))
        assert os.path.isfile(os.path.join(target, "projects", "内部", "issues.db"))
        assert not os.path.exists(os.path.join(default, "system.db")), "旧目录已清理"
        assert os.path.isfile(ext_db) and os.path.getmtime(ext_db) == ext_inode_mtime, "外部仓库没动"
        sysdb = os.path.join(target, "system.db")
        import sqlite3
        c = sqlite3.connect(sysdb)
        try:
            rows = {r[0]: r[1] for r in c.execute("SELECT code, db FROM projects")}
        finally:
            c.close()
        assert rows["内部"] == os.path.join(target, "projects", "内部", "issues.db")
        assert rows["Ext"] == os.path.abspath(ext_db), "外部仓库路径保留"
        assert "ghost" in Workspaces().removed_codes()
        assert UserSettings().load()["ledger_template"] == "迁移模板"
        assert read_state.last_read("owner", "内部", a.id) == "2026-12-26T11:00:00"

        # 新位置能正常读写两张卡
        us2 = UserSettings()
        ms2 = MultiStore(Workspaces(), settings=us2)
        assert sorted(p.code for p in ms2.list_projects()) == sorted(["内部", "Ext"])
        assert ms2.get(a.id, "内部").title == "内部卡"
        assert ms2.get(b.id, "Ext").title == "外部卡"
        assert ms2._store("内部").get_admin() == "owner"
        _close(ms2)

        # 真实冲突目标（目标 BugTavern_System 文件夹已有内容）：明确报冲突，当前数据与指针不变
        conflict = os.path.join(root, "conflict")
        conflict_dir = dd.resolve_target_dir(conflict)
        os.makedirs(conflict_dir)
        open(os.path.join(conflict_dir, "system.db"), "w", encoding="utf-8").write("existing")
        try:
            dd.migrate_data_dir(conflict)
        except ValueError as e:
            assert "冲突" in str(e), e
        else:
            raise AssertionError("目标冲突应拒绝")
        assert dd.resolve_data_dir() == os.path.abspath(target)
        assert os.path.isfile(sysdb)
        # 互相包含 / 重叠 / 同目录
        for bad in (os.path.join(target, "sub"), os.path.dirname(target)):
            try:
                dd.migrate_data_dir(bad)
            except ValueError as e:
                assert "包含" in str(e) or "就是当前" in str(e), e
            else:
                raise AssertionError("重叠目标应拒绝：%s" % bad)
        # 不可用目标（父路径是文件）
        blocked = os.path.join(root, "blocked_file")
        open(blocked, "w", encoding="utf-8").write("x")
        try:
            dd.migrate_data_dir(os.path.join(blocked, "child"))
        except ValueError as e:
            assert "不可用" in str(e), e
        else:
            raise AssertionError("不可用目标应拒绝")
        # 回滚：复制后校验失败 → 目标清干净、旧目录和指针原样
        target3 = os.path.join(root, "rollback_target")
        orig_verify = dd._verify_migration
        try:
            def boom(*args, **kw):
                raise RuntimeError("模拟校验失败")
            dd._verify_migration = boom
            try:
                dd.migrate_data_dir(target3)
            except ValueError as e:
                assert "已回滚" in str(e) and "旧数据原样保留" in str(e), e
            else:
                raise AssertionError("校验失败应回滚")
        finally:
            dd._verify_migration = orig_verify
        assert dd.resolve_data_dir() == os.path.abspath(target)
        assert os.path.isfile(sysdb)
        target3_dir = dd.resolve_target_dir(target3)
        assert not os.path.exists(target3_dir) or not os.listdir(target3_dir), \
            "回滚应清掉目标里新建的内容"

        # 恢复默认：数据迁回默认位置、指针写回默认目录、旧自定义目录清空、外部仓库仍不动
        res2 = dd.restore_default(close_cb=lambda: None)
        assert res2["ok"] is True and res2["restored_default"] is True
        assert os.path.normcase(json.load(open(dd.location_file(), encoding="utf-8"))["data_dir"]) == os.path.normcase(default), "恢复默认后指针指向默认目录"
        assert dd.data_dir_info()["mode"] == "default"
        assert os.path.isfile(os.path.join(default, "system.db"))
        assert os.path.isfile(os.path.join(default, "projects", "内部", "issues.db"))
        assert not os.path.exists(os.path.join(target, "system.db"))
        assert os.path.isfile(ext_db), "外部仓库路径仍保留"
        assert "ghost" in Workspaces().removed_codes()
        ms3 = MultiStore(Workspaces(), settings=UserSettings())
        assert sorted(p.code for p in ms3.list_projects()) == sorted(["内部", "Ext"])
        assert ms3.get(a.id, "内部").title == "内部卡"
        assert read_state.last_read("owner", "内部", a.id) == "2026-12-26T11:00:00"
        _close(ms3)


# ---------- 5. 日志按需轮转 / 空目录精简 / 不再建 evidence ----------
def test_log_rotation_and_empty_dirs():
    from adapters import runtime
    from adapters.sqlite_repo import SqliteStore

    with _isolated_env(appdata=True) as root:
        os.environ.pop("BT_DATA_DIR", None)
        logs = os.path.join(runtime.user_dir(), "log")
        assert not os.path.exists(logs)
        runtime.rotate_logs_on_startup()
        assert not os.path.exists(logs), "启动检查日志不该顺手建空 logs 目录"

        os.makedirs(logs)
        p = os.path.join(logs, "backend.log")
        with open(p, "wb") as f:
            f.write(b"a" * 100)
        assert runtime.rotate_log_if_needed(p, max_bytes=50, backups=2) is True
        assert not os.path.exists(p) and os.path.isfile(p + ".1")
        with open(p, "wb") as f:
            f.write(b"b" * 100)
        assert runtime.rotate_log_if_needed(p, max_bytes=50, backups=2) is True
        with open(p, "wb") as f:
            f.write(b"c" * 100)
        assert runtime.rotate_log_if_needed(p, max_bytes=50, backups=2) is True
        assert os.path.isfile(p + ".1") and open(p + ".1", "rb").read() == b"c" * 100
        assert os.path.isfile(p + ".2") and open(p + ".2", "rb").read() == b"b" * 100
        assert not os.path.exists(p + ".3"), "只保留 backups 份"
        with open(p, "wb") as f:
            f.write(b"x" * 10)
        assert runtime.rotate_log_if_needed(p, max_bytes=50, backups=2) is False

        # rotate_logs_on_startup 真正超阈值时会轮转
        with open(p, "wb") as f:
            f.write(b"z" * (runtime.LOG_MAX_BYTES + 1))
        done = runtime.rotate_logs_on_startup()
        assert any(os.path.normcase(x) == os.path.normcase(p) for x in done), done
        assert os.path.isfile(p + ".1")

        # 空目录精简（保留有文件的目录）
        d = os.path.join(root, "dirtree")
        os.makedirs(os.path.join(d, "a", "b"))
        os.makedirs(os.path.join(d, "a", "c"))
        open(os.path.join(d, "a", "c", "file.txt"), "w").write("x")
        from adapters import data_dir as dd
        dd.prune_empty_dirs(d)
        assert not os.path.exists(os.path.join(d, "a", "b"))
        assert os.path.isdir(os.path.join(d, "a", "c"))
        assert os.path.isdir(d)

        proj = os.path.join(root, "proj")
        st = SqliteStore(os.path.join(proj, "issues.db"))
        del st
        assert not os.path.exists(os.path.join(proj, "evidence")), "不再顺手建空 evidence 目录"


# ---------- 6. HTTP 登录 / 切换 / 可见性 / 直访拒绝 / 缓存清理 / 记忆上次 ----------
def test_http_login_switch_visibility_and_cache():
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.web_api import Api
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    with _isolated_env(appdata=True) as td:
        os.environ.pop("BT_DATA_DIR", None)
        us = UserSettings()
        us.save(user_name="alice")
        ws = Workspaces()
        ms = MultiStore(ws, settings=us)
        ms.add_user("bob")
        ms.add_user("Hera", "agent")
        ms.add_project(Project(code="A", name="A"), db_path=os.path.join(td, "A", "issues.db"),
                       creator="alice")
        ms.add_project(Project(code="B", name="B"), db_path=os.path.join(td, "B", "issues.db"),
                       creator="bob")
        ms.add_member("A", "Hera")
        board = ItemBoard(ms, lambda: "2026-12-26T10:00:00")
        ca = board.create("A", "A 的卡", owner="alice")
        cb = board.create("B", "B 的卡", owner="bob")
        us.save(user_name="")                       # 模拟未登录：当前会话用户名为空
        api = Api(ms)

        # 未登录：数据接口 401，health 不泄漏仓库 / 条目计数
        st, body = api.handle("/api/projects")
        assert st == 401 and "登录" in _j(body)["error"], (st, body)
        st, body = api.post("/api/item", {"project": "A", "title": "x"})
        assert st == 401, (st, body)
        st, body = api.handle("/api/health")
        dh = _j(body)
        assert dh["projects"] == 0 and dh["items"] == 0

        # 登录页数据：只列普通用户（不含 AI Agent），上次是 alice
        st, body = api.handle("/api/auth/users")
        au = _j(body)
        assert [u["name"] for u in au["users"]] == ["alice", "bob"], au
        assert au["last_user"] == "alice"
        # AI Agent 不能从登录页登录
        st, body = api.post("/api/auth/login", {"name": "Hera"})
        assert st == 400 and "AI Agent" in _j(body)["error"], (st, body)

        # 登录 alice：返回 Cookie、首个普通用户是系统管理员、连接缓存已清空
        st, body, _ct, hdr = api.post("/api/auth/login", {"name": "alice"})
        da = _j(body)
        assert st == 200 and da["authenticated"] is True and da["user"] == "alice", body
        assert da["is_system_admin"] is True and da["system_admin"] == "alice"
        ck_a = hdr["Set-Cookie"].split(";")[0]

        # 系统管理员 alice 可见并管理全部已登记仓库：A、B 都在范围里
        st, body = api.handle("/api/projects", headers={"Cookie": ck_a})
        assert st == 200 and [p["code"] for p in _j(body)] == ["A", "B"], body
        pa = {p["code"]: p for p in _j(body)}
        assert pa["A"]["is_admin"] is True and pa["A"]["admin"] == "alice"
        assert pa["B"]["is_admin"] is True and pa["B"]["admin"] == "bob"
        assert pa["B"]["is_member"] is False, "系统管理权独立于成员关系，不自动加入 B"
        st, body = api.handle("/api/board", headers={"Cookie": ck_a})
        assert st == 200 and {i["title"] for i in _j(body)} == {"A 的卡", "B 的卡"}, body
        st, body = api.handle("/api/feed", headers={"Cookie": ck_a})
        assert st == 200 and {e["project"] for e in _j(body)} == {"A", "B"}
        st, body = api.handle("/api/stats", headers={"Cookie": ck_a})
        assert st == 200 and len(_j(body)) >= 2
        st, body = api.handle("/api/week?start=2000-01-01&end=2099-12-31&as_of=2099-12-31",
                              headers={"Cookie": ck_a})
        assert st == 200 and {i["title"] for i in _j(body)["new"]} == {"A 的卡", "B 的卡"}, body
        # 非成员系统管理员也可直访 / 操作 B（配置、类型、标签、成员、卡片）
        for path in ("/api/board?project=B", "/api/item?id=%s&project=B" % cb.id.lstrip("#"),
                     "/api/members?project=B", "/api/tags?project=B", "/api/types?project=B",
                     "/api/stats?project=B",
                     "/api/week?start=2000-01-01&end=2099-12-31&project=B"):
            st, body = api.handle(path, headers={"Cookie": ck_a})
            assert st == 200, (path, st, body)
        st, body = api.post("/api/item/comment", {"id": cb.id.lstrip("#"), "project": "B",
                                                  "text": "系管操作"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        # 系统管理员管用户池；映射按成员 / 管理员归属统计，系统管理员不因特权被算进 B 成员
        st, body = api.handle("/api/users", headers={"Cookie": ck_a})
        assert st == 200
        users = {u["name"]: u for u in _j(body)}
        assert users["alice"]["projects"] == ["A"]
        assert users["bob"]["projects"] == ["B"] and users["bob"]["admin_projects"] == ["B"]
        assert users["Hera"]["projects"] == ["A"]
        st, body = api.handle("/api/members?project=B", headers={"Cookie": ck_a})
        assert [(m["name"], m["admin"]) for m in _j(body)] == [("bob", True)], body
        # 系统管理员可像仓管一样增减 B 成员，但不自动替换仓管
        st, body = api.post("/api/member", {"project": "B", "name": "Hera"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.handle("/api/members?project=B", headers={"Cookie": ck_a})
        assert [(m["name"], m["admin"]) for m in _j(body)] == [
            ("bob", True), ("Hera", False)], body
        st, body = api.post("/api/member/remove", {"project": "B", "name": "Hera"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.handle("/api/members?project=B", headers={"Cookie": ck_a})
        assert [(m["name"], m["admin"]) for m in _j(body)] == [("bob", True)], body

        # 切换 bob（普通用户）：清缓存 → 只见 B；非系统管理员看不到用户池、直访 A 被拒
        st, body, _ct, hdr = api.post("/api/auth/switch", {"name": "bob"},
                                      headers={"Cookie": ck_a})
        assert st == 200 and _j(body)["user"] == "bob", body
        assert ms._cache == {}, "切换 / 登录后服务端连接缓存应清空"
        ck_b = hdr["Set-Cookie"].split(";")[0]
        st, body = api.handle("/api/projects", headers={"Cookie": ck_b})
        assert st == 200 and [p["code"] for p in _j(body)] == ["B"], body
        st, body = api.handle("/api/board", headers={"Cookie": ck_b})
        assert st == 200 and [i["title"] for i in _j(body)] == ["B 的卡"], body
        st, body = api.handle("/api/board?project=A", headers={"Cookie": ck_b})
        assert st == 403
        st, body = api.handle("/api/feed", headers={"Cookie": ck_b})
        assert {e["project"] for e in _j(body)} <= {"B"}
        st, body = api.handle("/api/users", headers={"Cookie": ck_b})
        assert st == 403 and "系统管理员" in _j(body)["error"], (st, body)

        # AI Agent Hera：成员校验 + 可评论 + 改仓库配置 / 管池一律 403
        st, body = api.handle("/api/board?project=A", headers={"X-BT-Actor": "Hera"})
        assert st == 200 and [i["title"] for i in _j(body)] == ["A 的卡"], body
        st, body = api.handle("/api/board?project=B", headers={"X-BT-Actor": "Hera"})
        assert st == 403
        st, body = api.post("/api/item/comment",
                            {"id": ca.id.lstrip("#"), "project": "A", "text": "Hera 实测评论", "actor": "Hera"})
        assert st == 200, (st, body)
        st, body = api.handle("/api/item?id=%s&project=A" % ca.id.lstrip("#"),
                              headers={"X-BT-Actor": "Hera"})
        assert st == 200 and any(e["actor"] == "Hera" and e["kind"] == "comment"
                                 for e in _j(body)["events"]), body
        st, body = api.post("/api/type", {"project": "A", "name": "X", "description": "x",
                                          "actor": "Hera"})
        assert st == 403 and "AI Agent" in _j(body)["error"], (st, body)
        st, body = api.post("/api/user", {"name": "X", "actor": "Hera"})
        assert st == 403 and "AI Agent" in _j(body)["error"], (st, body)
        # 用户池外的名字：AI 沿用 --as 校验成员，直接拒绝
        st, body = api.post("/api/item/comment",
                            {"id": ca.id.lstrip("#"), "project": "A", "text": "x", "actor": "agent:owl"})
        assert st == 403 and "不在用户池" in _j(body)["error"], (st, body)

        # 退出登录：清当前会话与缓存；不带 Cookie 回到 401；记住上次用户名
        st, body, _ct, hdr = api.post("/api/auth/logout", {}, headers={"Cookie": ck_b})
        db_out = _j(body)
        assert st == 200 and db_out["authenticated"] is False and db_out["last_user"] == "bob"
        assert ms._cache == {}
        st, body = api.handle("/api/projects")
        assert st == 401, (st, body)
        st, body = api.handle("/api/auth/status")
        self_s = _j(body)
        assert self_s["authenticated"] is False and self_s["last_user"] == "bob"
        st, body = api.handle("/api/auth/users")
        assert [u["name"] for u in _j(body)["users"] if u["last"]] == ["bob"]
        st, body = api.handle("/api/health")
        assert _j(body)["projects"] == 0 and _j(body)["items"] == 0

        # 重新登录 alice 仍正常
        st, body, _ct, hdr = api.post("/api/auth/login", {"name": "alice"})
        assert st == 200 and _j(body)["user"] == "alice"
        ck_a2 = hdr["Set-Cookie"].split(";")[0]
        st, body = api.handle("/api/board", headers={"Cookie": ck_a2})
        assert {i["title"] for i in _j(body)} == {"A 的卡", "B 的卡"}
        _close(ms)


# ---------- 7. 普通成员能力 / 自行退出 / 历史署名保留 ----------
def test_member_capabilities_leave_and_history():
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.web_api import Api
    from adapters.workspaces import Workspaces
    from core.projects.model import Project

    with _isolated_env(appdata=True) as td:
        os.environ.pop("BT_DATA_DIR", None)
        us = UserSettings()
        us.save(user_name="alice")
        ms = MultiStore(Workspaces(), settings=us)
        for name in ("bob", "carol"):
            ms.add_user(name)
        ms.add_project(Project(code="A", name="A"), db_path=os.path.join(td, "A", "issues.db"),
                       creator="alice")
        ms.add_member("A", "bob")
        api = Api(ms)
        st, body, _ct, hdr = api.post("/api/auth/login", {"name": "bob"})
        assert st == 200
        ck_b = hdr["Set-Cookie"].split(";")[0]

        # 普通成员可建卡 / 更新 / 评论 / 附件 / 指派
        st, body = api.post("/api/item", {
            "project": "A", "title": "Bob 建的卡", "description": "说明",
            "files": [{"name": "a.txt", "mime": "text/plain",
                       "data": "aGVsbG8="}], "owner": "alice"},
            headers={"Cookie": ck_b})
        assert st == 200, (st, body)
        item = _j(body)
        assert item["owner"] == "alice" and len(item["attachments"]) == 1, item
        st, body = api.post("/api/item/comment", {
            "id": item["id"], "project": "A", "text": "Bob 的更新",
            "changes": {"status": "in_progress", "owner": "bob"}},
            headers={"Cookie": ck_b})
        assert st == 200, (st, body)
        st, body = api.handle("/api/item?id=%s&project=A" % item["id"].lstrip("#"),
                              headers={"Cookie": ck_b})
        assert st == 200 and _j(body)["owner"] == "bob", body
        rsp = api.handle("/api/file?p=A&id=%s" % item["attachments"][0]["id"],
                         headers={"Cookie": ck_b})
        assert rsp[0] == 200 and rsp[1] == b"hello", rsp

        # 非成员 carol：看不到 A，直访被拒
        st, body, _ct, hdr = api.post("/api/auth/login", {"name": "carol"})
        ck_c = hdr["Set-Cookie"].split(";")[0]
        st, body = api.handle("/api/board?project=A", headers={"Cookie": ck_c})
        assert st == 403
        st, body = api.handle("/api/file?p=A&id=%s" % item["attachments"][0]["id"],
                              headers={"Cookie": ck_c})
        assert st == 403

        # bob 自行退出：卡片 owner / 历史事件署名保留原样；退出后直访被拒
        st, body = api.post("/api/member/leave", {"project": "A"}, headers={"Cookie": ck_b})
        assert st == 200 and _j(body)["name"] == "bob", body
        st, body = api.handle("/api/board?project=A", headers={"Cookie": ck_b})
        assert st == 403
        st, body = api.handle("/api/item?id=%s&project=A" % item["id"].lstrip("#"),
                              headers={"Cookie": ck_b})
        assert st == 403
        # 管理员 alice 仍能看到 Bob 的历史署名与指派
        st, body, _ct, _h = api.post("/api/auth/login", {"name": "alice"})
        ck_a = _h["Set-Cookie"].split(";")[0]
        st, body = api.post("/api/item/comment",
                            {"id": item["id"].lstrip("#"), "project": "A",
                             "text": "管理员留言"},
                            headers={"Cookie": ck_a})
        assert st == 200, (st, body)
        st, body = api.handle("/api/item?id=%s&project=A" % item["id"].lstrip("#"),
                              headers={"Cookie": ck_a})
        d = _j(body)
        assert d["owner"] == "bob", d
        actors = [e["actor"] for e in d["events"]]
        assert "bob" in actors and any(e["actor"] == "alice" for e in d["events"]), actors
        _close(ms)


# ---------- 8. CLI 权限（项目列表可见性 / 非成员直访 / 管理员配置 / 普通成员退出 / AI 限制） ----------
def _cli(argv):
    import contextlib
    import io as _io
    from adapters import cli
    out, err = _io.StringIO(), _io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue()


def test_cli_permissions_and_project_list_visibility():
    with _isolated_env(appdata=True, data_dir=True):
        from adapters.user_settings import UserSettings

        rc, out, err = _cli(["project", "add", "p0"])
        assert rc != 0 and "登录" in err, (rc, out, err)
        UserSettings().save(user_name="alice")
        rc, out, err = _cli(["user", "add", "bob"])
        assert rc == 0, (rc, out, err)
        rc, out, err = _cli(["user", "add", "hera", "--agent"])
        assert rc == 0, (rc, out, err)
        rc, out, err = _cli(["project", "add", "A"])
        assert rc == 0 and "alice（管理员）" in out, (rc, out, err)
        rc, out, err = _cli(["add", "A 卡", "-p", "A"])
        assert rc == 0, (rc, out, err)
        rc, out, err = _cli(["member", "add", "bob", "-p", "A"])
        assert rc == 0, (rc, out, err)

        # bob 只看到自己所属仓库（项目列表也过滤）；非成员 / 非管理员的直访与配置全被拒
        rc, out, err = _cli(["--as", "bob", "--json", "project", "ls"])
        assert rc == 0 and [p["code"] for p in json.loads(out)] == ["A"], (rc, out, err)
        rc, out, err = _cli(["--as", "bob", "ls", "-p", "A"])
        assert rc == 0 and "A 卡" in out, (rc, out, err)
        rc, out, err = _cli(["--as", "carol", "ls"])
        assert rc != 0 and "不在用户池" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "bob", "project", "rename", "A", "A2"])
        assert rc != 0 and "管理员" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "bob", "type", "add", "X", "说明", "-p", "A"])
        assert rc != 0 and "管理员" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "bob", "member", "add", "bob", "-p", "A"])
        assert rc != 0 and "管理员" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "hera", "project", "add", "HA"])
        assert rc != 0 and "AI Agent" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "hera", "ls"])
        assert rc == 0 and "没有匹配" in out, (rc, out, err)

        # bob 自建仓库 = 创建人任管理员；系统管理员 alice 可见全部仓库并像仓管一样管理 B
        rc, out, err = _cli(["--as", "bob", "--json", "project", "add", "B"])
        assert rc == 0, (rc, out, err)
        jb = json.loads(out)
        assert jb["admin"] == "bob" and jb["members"] == ["bob"], jb
        rc, out, err = _cli(["--as", "bob", "--json", "project", "ls"])
        assert [p["code"] for p in json.loads(out)] == ["A", "B"]
        rc, out, err = _cli(["--json", "project", "ls"])
        assert [p["code"] for p in json.loads(out)] == ["A", "B"], (rc, out, err)
        rc, out, err = _cli(["--json", "member", "ls", "-p", "B"])
        assert rc == 0 and [(m["name"], m["admin"]) for m in json.loads(out)] == [
            ("bob", True)], (rc, out, err)
        # 系统管理员可增减非成员仓库的成员，但不自动加入成员、不替换仓管
        rc, out, err = _cli(["user", "add", "dave"])
        assert rc == 0, (rc, out, err)
        rc, out, err = _cli(["member", "add", "dave", "-p", "A"])
        assert rc == 0, (rc, out, err)
        rc, out, err = _cli(["member", "add", "dave", "-p", "B"])
        assert rc == 0, (rc, out, err)
        rc, out, err = _cli(["--json", "member", "ls", "-p", "B"])
        assert [(m["name"], m["admin"]) for m in json.loads(out)] == [
            ("bob", True), ("dave", False)], (rc, out, err)
        rc, out, err = _cli(["member", "rm", "dave", "-p", "B"])
        assert rc == 0, (rc, out, err)

        # 普通用户 dave（A 的普通成员）：只见 A；直访 B 被拒；不能管成员
        rc, out, err = _cli(["--as", "dave", "--json", "project", "ls"])
        assert rc == 0 and [p["code"] for p in json.loads(out)] == ["A"], (rc, out, err)
        rc, out, err = _cli(["--as", "dave", "ls", "-p", "B"])
        assert rc != 0 and "不是" in err and "成员" in err, (rc, out, err)
        rc, out, err = _cli(["--as", "dave", "member", "add", "bob", "-p", "A"])
        assert rc != 0 and "管理员" in err, (rc, out, err)

        # bob 退出 A 后不能再访问 A；历史卡片保留；系统管理员 alice 仍能看 A
        rc, out, err = _cli(["--as", "bob", "member", "leave", "-p", "A"])
        assert rc == 0 and "已退出仓库" in out, (rc, out, err)
        rc, out, err = _cli(["--as", "bob", "ls", "-p", "A"])
        assert rc != 0 and "不是" in err, (rc, out, err)
        rc, out, err = _cli(["--json", "show", "1", "-p", "A"])
        assert rc == 0 and "A 卡" in out, (rc, out, err)


def _main():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                                  # noqa: BLE001
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
    print("\n%d/%d 通过" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    _main()
