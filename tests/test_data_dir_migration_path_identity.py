# -*- coding: utf-8 -*-
"""跨卷联接相对位置与多迁移根统一候选解析。

项目登记路径 / 实际打开路径与迁移凭证里的写法大小写不同，逐库首开保护没命中
（`rel in dbs` 直接字符串比较）。本测试覆盖：
 1. Windows 大小写不同的同一文件夹（先移除再导入）迁出 + 恢复默认后：
 `db_awaiting_first_open` 按同一文件身份命中；`project ls` 只解除系统库、
 待首开的 A/B 记录保留；A 旁私有 journal 被拒绝且字节保留、记录保留；
 清掉后 A 实际初始化只解除 A，B 记录与保护继续；B 完成后清凭证；
 2. 旧布局目录恢复默认（旧布局兼容）：`project ls` 只解除系统库、待首开的 A 保留；
 A 旁私有侧车拒绝打开且字节 / 凭证保留；清掉后重试成功；旧布局私有文件原样保留；
 3. 区分大小写目录里的两个不同库（`A/issues.db` 与 `a/issues.db`）绝不被
 大小写折叠混为同一库：各自记录 / 侧车独立保护、各自只消费自身记录；
 4. Windows junction / 符号链接目录别名指向同一迁移目标时按文件身份命中同一记录；
 5. Windows 根目录联接与项目子目录联接（指向迁移根内）经正常 CLI 导入 / 打开：
 沿解析后的物理路径定位凭证并按文件身份命中同一记录；私有侧车拒绝保留，
 清掉后只解除 A 自身记录，B 记录与保护继续；
 6. 项目子目录联接指向迁移根之外（登记路径在根外）时沿已知迁移根定位凭证：
 CLI 导入被同一待首开记录拒绝并保留侧车，清掉后重试成功只解除自身；
 7. 非托管外部库不在待验证清单时不被已知迁移根误判：guard / awaiting / mark
 均不影响外部库及其私有侧车，迁移凭证保持原样；
 8. 跨卷目录联接（C 根 / D 库与 D 根 / C 库两个方向，经正常 CLI 导入 / 打开）：
 按同卷解析路径 / 记录位置建立根相对位置，不因 C/D 文本卷不同报 ValueError；
 私有侧车拒绝并保留字节、清掉后只解除 A，B 保护继续；
 9. 多迁移根同时有记录（嵌套祖先根 / 已知迁移根）：跳过首个有记录但不匹配本库的
 凭证，选择逐库身份实际匹配的根并只消费其记录；
 10. 多个迁移根同时实际匹配本库：`_find` / guard / mark / CLI 安全报错，两个根的
 凭证与私有侧车原样保留，不误消费。
全部隔离临时目录 + 合成数据，不碰真实数据 / 服务。
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from test_data_dir_migration_safety import _isolated, _seed, _seed_legacy  # noqa: E402

_PRIVATE = b"\x00" * 8 + b"private payload should survive"


def _cli(*args) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    return subprocess.run([sys.executable, "main.py", "--as", "alice", *args],
                          cwd=ROOT, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def _cred_remaining(root: str) -> list[str] | None:
    from adapters import data_dir as dd
    p = os.path.join(root, dd.OPEN_CREDENTIAL)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return sorted(json.load(f)["dbs"])


def _write_sidecar(db_path: str) -> str:
    p = db_path + "-journal"
    with open(p, "wb") as f:
        f.write(_PRIVATE)
    return p


def _assert_sidecar_intact(p: str) -> None:
    assert os.path.isfile(p), "私有侧车文件必须原样保留"
    with open(p, "rb") as f:
        assert f.read() == _PRIVATE, "私有侧车字节必须原样保留"


def _add_second_internal_project():
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    from core.items.use_case import ItemBoard
    from core.projects.model import Project
    default = dd.default_data_dir()
    ms = MultiStore()
    ms.add_project(Project(code="B", name="B"),
                   db_path=os.path.join(default, "projects", "B"), creator="alice")
    ItemBoard(ms, lambda: "2026-12-27T00:00:00").create(
        "B", "B initial card", actor="alice", owner="alice")
    ms.clear_cache()


def _row_db(code: str, data_dir: str) -> str:
    c = sqlite3.connect(os.path.join(data_dir, "system.db"))
    try:
        row = c.execute("SELECT db FROM projects WHERE code=?", (code,)).fetchone()
        return str(row[0]) if row else ""
    finally:
        c.close()


def _make_dir_link(target: str, link: str) -> bool:
    try:
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(target, link)
        else:
            os.symlink(target, link, target_is_directory=True)
        return os.path.isdir(link)
    except OSError:
        return False


def _remove_dir_link(link: str) -> None:
    if not os.path.lexists(link):
        return
    try:
        os.rmdir(link)                       # Windows junction
    except OSError:
        try:
            os.unlink(link)                  # POSIX 符号链接
        except OSError:
            pass


def _second_drive_temp() -> str | None:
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

def _write_credential(root: str, dbs) -> None:
    from adapters import data_dir as dd
    os.makedirs(root, exist_ok=True)
    data = {"version": 1, "id": "synthetic-%s" % os.path.basename(root),
            "from": root, "dbs": list(dbs),
            "created_at": "2026-12-27T00:00:00"}
    with open(os.path.join(root, dd.OPEN_CREDENTIAL), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def _prepare_two_migrated(root: str, target_parent: str | None = None) -> str:
    """建 A/B 两内部库并迁出；只解除系统库、摘掉 A 的登记（不打开 A/B）留作待首开。"""
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    _seed()
    _add_second_internal_project()
    target = dd.migrate_data_dir(target_parent or os.path.join(root, "one"))["to"]
    assert _cred_remaining(target) == [
        "projects/A/issues.db", "projects/B/issues.db", "system.db"]
    ms = MultiStore()                     # 启动同步只打开系统库、跳过待首开 A/B
    assert ms.remove_project("A") is True  # 无 actor 作用域，不触发管理校验开 A 库
    ms.clear_cache()
    assert _cred_remaining(target) == [
        "projects/A/issues.db", "projects/B/issues.db"]
    return target


def test_windows_case_reimport_identity_guard_and_per_db_consumption():
    from adapters import data_dir as dd
    if os.name != "nt":
        print("skip: Windows 大小写别名场景")
        return
    with _isolated() as root:
        _seed()
        _add_second_internal_project()
        default = dd.default_data_dir()
        # 正常 CLI 移除 A，再以不同大小写的同一文件夹重新导入（Windows 大小写不敏感）
        assert _cli("project", "remove", "A").returncode == 0
        lower_folder = os.path.join(default, "projects", "a")
        assert os.path.isdir(lower_folder) and os.path.isdir(
            os.path.join(default, "projects", "A"))
        r = _cli("project", "import", lower_folder)
        assert r.returncode == 0, (r.stdout, r.stderr)
        row_a = _row_db("A", default)
        assert os.path.basename(os.path.dirname(row_a)) == "a", \
            "登记路径应保留导入时的小写拼写（实际文件夹仍是 A）: %s" % row_a

        # 迁出再恢复默认（迁回）：凭证按磁盘实际文件名列出 A/B，登记路径仍为小写
        one = dd.migrate_data_dir(os.path.join(root, "one"))["to"]
        dd.restore_default()
        assert not os.path.exists(one)
        all_dbs = ["projects/A/issues.db", "projects/B/issues.db", "system.db"]
        assert _cred_remaining(default) == all_dbs, _cred_remaining(default)
        assert os.path.basename(os.path.dirname(_row_db("A", default))) == "a"

        # 别名大小写路径按平台文件身份命中待首开记录（旧实现字符串不匹配 → False）
        alias_db = os.path.join(default, "projects", "a", "issues.db")
        assert dd.db_awaiting_first_open(alias_db) is True

        # A 旁放私有侧车：项目列表只打开系统库，跳过待首开的 A/B，侧车与记录保留
        side_a = _write_sidecar(alias_db)
        r = _cli("project", "ls")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(default) == [
            "projects/A/issues.db", "projects/B/issues.db"]
        _assert_sidecar_intact(side_a)

        # 首次业务写入 A：按身份命中记录并拒绝，侧车字节与 A/B 记录都保留
        r = _cli("comment", "1", "alias guarded update", "-p", "A")
        assert r.returncode != 0, (r.stdout, r.stderr)
        assert "未归属" in (r.stderr + r.stdout)
        _assert_sidecar_intact(side_a)
        assert _cred_remaining(default) == [
            "projects/A/issues.db", "projects/B/issues.db"]

        # 清掉 A 的私有侧车后成功打开：只解除 A，B 的记录与保护继续
        os.remove(side_a)
        r = _cli("comment", "1", "alias guarded update", "-p", "A")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(default) == ["projects/B/issues.db"]

        side_b = _write_sidecar(os.path.join(default, "projects", "B", "issues.db"))
        r = _cli("comment", "1", "B blocked", "-p", "B")
        assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout)
        _assert_sidecar_intact(side_b)
        assert _cred_remaining(default) == ["projects/B/issues.db"]
        os.remove(side_b)
        r = _cli("show", "1", "-p", "B")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(default) is None
        assert not os.path.exists(os.path.join(default, dd.OPEN_CREDENTIAL))
        assert _cli("show", "1", "-p", "A").returncode == 0


def test_legacy_layout_restore_credential_guard_and_private_file():
    from adapters import data_dir as dd
    with _isolated() as root:
        legacy = dd.legacy_default_data_dir()
        _seed_legacy(legacy)
        with open(os.path.join(legacy, "private.txt"), "w", encoding="utf-8") as f:
            f.write("KEEP")
        info = dd.data_dir_info()
        assert info["legacy"] is True and info["mode"] == "legacy"
        # 旧布局恢复到默认托管目录（旧布局兼容）：只迁软件数据，私有文件原位保留
        res = dd.restore_default()
        assert res["ok"] is True
        default = dd.default_data_dir()
        assert not os.path.exists(os.path.join(legacy, "system.db"))
        with open(os.path.join(legacy, "private.txt"), encoding="utf-8") as f:
            assert f.read() == "KEEP"
        assert _cred_remaining(default) == ["projects/A/issues.db", "system.db"]

        # 项目列表只打开系统库 → 只解除 system.db，旧布局迁来的 A 仍待首开
        r = _cli("project", "ls")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(default) == ["projects/A/issues.db"]

        # A 旁私有侧车：首次业务打开拒绝、字节 / 凭证保留；清掉后重试成功才解除
        side = _write_sidecar(os.path.join(default, "projects", "A", "issues.db"))
        r = _cli("show", "1", "-p", "A")
        assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout)
        _assert_sidecar_intact(side)
        assert _cred_remaining(default) == ["projects/A/issues.db"]
        os.remove(side)
        r = _cli("show", "1", "-p", "A")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(default) is None
        with open(os.path.join(legacy, "private.txt"), encoding="utf-8") as f:
            assert f.read() == "KEEP"


def _make_case_sensitive_dir(path: str) -> bool:
    os.makedirs(path, exist_ok=True)
    if os.name == "nt":
        r = subprocess.run(["fsutil", "file", "setCaseSensitiveInfo", path, "enable"],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            return False
    p1 = os.path.join(path, "Probe")
    p2 = os.path.join(path, "probe")
    try:
        with open(p1, "w", encoding="utf-8") as f:
            f.write("1")
        with open(p2, "w", encoding="utf-8") as f:
            f.write("2")
        same = os.path.samefile(p1, p2)
    except OSError:
        same = True
    finally:
        for p in (p1, p2):
            try:
                os.remove(p)
            except OSError:
                pass
    return not same


def test_case_sensitive_directories_do_not_conflate_distinct_dbs():
    from adapters import data_dir as dd
    with _isolated() as root:
        base = os.path.join(root, "case-sensitive")
        if not _make_case_sensitive_dir(base):
            print("skip: 当前目录不支持区分大小写文件名")
            return
        upper_dir = os.path.join(base, "A")
        lower_dir = os.path.join(base, "a")
        os.makedirs(upper_dir)
        os.makedirs(lower_dir)
        upper = os.path.join(upper_dir, "issues.db")
        lower = os.path.join(lower_dir, "issues.db")
        with open(upper, "wb") as f:
            f.write(b"upper distinct database")
        with open(lower, "wb") as f:
            f.write(b"lower distinct database")
        assert not os.path.samefile(upper, lower), "测试目录必须支持两个不同文件"
        cred = {"version": 1, "id": "case-sensitive-test", "from": root,
                "dbs": ["A/issues.db", "a/issues.db"],
                "created_at": "2026-12-27T00:00:00"}
        with open(os.path.join(base, dd.OPEN_CREDENTIAL), "w", encoding="utf-8") as f:
            json.dump(cred, f, ensure_ascii=False)
        assert dd.db_awaiting_first_open(upper) is True
        assert dd.db_awaiting_first_open(lower) is True

        # 只有 A 有侧车：A 必须拒绝；a 不受影响、不被当成同一库
        side_upper = _write_sidecar(upper)
        try:
            dd.guard_open_credential(upper)
        except ValueError as e:
            assert "未归属" in str(e)
        else:
            raise AssertionError("A 旁有私有侧车时首次打开必须拒绝")
        dd.guard_open_credential(lower)
        # 消费 a（自身无侧车）只移除 a 记录，A 记录与 A 的私有侧车都保留
        dd.mark_db_opened_verified(lower)
        assert _cred_remaining(base) == ["A/issues.db"]
        try:
            dd.mark_db_opened_verified(upper)
        except ValueError as e:
            assert "未归属" in str(e)
        else:
            raise AssertionError("A 自身仍有侧车，不能解除 A 记录")
        assert _cred_remaining(base) == ["A/issues.db"]
        _assert_sidecar_intact(side_upper)
        os.remove(side_upper)
        dd.guard_open_credential(upper)
        dd.mark_db_opened_verified(upper)
        assert _cred_remaining(base) is None
        assert not os.path.exists(os.path.join(base, dd.OPEN_CREDENTIAL))


def test_directory_alias_junction_matches_same_pending_record():
    from adapters import data_dir as dd
    with _isolated() as root:
        _seed()
        target = dd.migrate_data_dir(os.path.join(root, "remote"))["to"]
        alias = os.path.join(root, "alias_root")
        try:
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(target, alias)
            else:
                os.symlink(target, alias, target_is_directory=True)
        except OSError as e:
            print("skip: 无法创建目录别名：%s" % e)
            return
        alias_db = os.path.join(alias, "projects", "A", "issues.db")
        assert dd.db_awaiting_first_open(alias_db) is True
        side = _write_sidecar(alias_db)
        try:
            dd.guard_open_credential(alias_db)
        except ValueError as e:
            assert "未归属" in str(e)
        else:
            raise AssertionError("别名校验必须命中同一待首开记录")
        _assert_sidecar_intact(side)
        os.remove(side)
        # 经别名完成首开：只解除 A 自己的记录，system.db 记录保留
        dd.mark_db_opened_verified(alias_db)
        assert _cred_remaining(target) == ["system.db"]
        assert dd.db_awaiting_first_open(os.path.join(target, "system.db")) is True


def test_root_and_project_subdir_junction_cli_first_open_consistency():
    from adapters import data_dir as dd
    for mode in ("root", "subdir"):
        with _isolated() as root:
            target = _prepare_two_migrated(root)
            if mode == "root":
                link = os.path.join(root, "alias_root")
                ok = _make_dir_link(target, link)
                import_folder = os.path.join(link, "projects", "A")
            else:
                link = os.path.join(root, "alias_proj_A")
                ok = _make_dir_link(os.path.join(target, "projects", "A"), link)
                import_folder = link
            if not ok:
                print("skip: 当前平台无法创建目录别名（%s）" % mode)
                return
            alias_db = os.path.join(import_folder, "issues.db")
            assert os.path.isfile(alias_db)
            # 旧实现子目录联接字面向上找不到迁移根 → False；应与根联接一致命中
            assert dd.db_awaiting_first_open(alias_db) is True, mode

            # 私有侧车经正常 CLI 导入：必须拒绝、字节 / 凭证保留、不留半截登记
            side = _write_sidecar(alias_db)
            r = _cli("project", "import", import_folder)
            assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout), \
                (mode, r.stdout, r.stderr)
            _assert_sidecar_intact(side)
            assert _cred_remaining(target) == [
                "projects/A/issues.db", "projects/B/issues.db"], mode
            r = _cli("project", "ls")
            assert r.returncode == 0 and "A（A）" not in r.stdout, \
                (mode, r.stdout, r.stderr)
            _assert_sidecar_intact(side)

            # 清掉侧车后重试导入成功：只解除 A 自身记录，B 记录与保护继续
            os.remove(side)
            r = _cli("project", "import", import_folder)
            assert r.returncode == 0, (mode, r.stdout, r.stderr)
            assert _cred_remaining(target) == ["projects/B/issues.db"], mode
            side_b = _write_sidecar(os.path.join(target, "projects", "B", "issues.db"))
            r = _cli("show", "1", "-p", "B")
            assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout), mode
            _assert_sidecar_intact(side_b)
            assert _cred_remaining(target) == ["projects/B/issues.db"], mode
            os.remove(side_b)
            r = _cli("show", "1", "-p", "B")
            assert r.returncode == 0, (mode, r.stdout, r.stderr)
            assert _cred_remaining(target) is None, mode
            r = _cli("show", "1", "-p", "A")
            assert r.returncode == 0, (mode, r.stdout, r.stderr)


def test_project_subdir_junction_outward_uses_known_migration_root_cli():
    from adapters import data_dir as dd
    with _isolated() as root:
        target = _prepare_two_migrated(root)
        moved_parent = os.path.join(root, "moved")
        os.makedirs(moved_parent)
        moved_a = os.path.join(moved_parent, "A")
        shutil.move(os.path.join(target, "projects", "A"), moved_a)
        link = os.path.join(target, "projects", "A")
        if not _make_dir_link(moved_a, link):
            print("skip: 当前平台无法创建项目子目录联接")
            return
        ext_db = os.path.join(moved_a, "issues.db")
        assert os.path.isfile(ext_db)
        # 登记路径在迁移根外（物理目录也在根外），需沿已知迁移根找到凭证再按身份匹配
        assert dd.db_awaiting_first_open(ext_db) is True

        side = _write_sidecar(ext_db)
        r = _cli("project", "import", moved_a)
        assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout), \
            (r.stdout, r.stderr)
        _assert_sidecar_intact(side)
        assert _cred_remaining(target) == [
            "projects/A/issues.db", "projects/B/issues.db"]
        r = _cli("project", "ls")
        assert r.returncode == 0 and "A（A）" not in r.stdout, (r.stdout, r.stderr)
        _assert_sidecar_intact(side)

        os.remove(side)
        r = _cli("project", "import", moved_a)
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(target) == ["projects/B/issues.db"]
        r = _cli("show", "1", "-p", "A")
        assert r.returncode == 0, (r.stdout, r.stderr)
        side_b = _write_sidecar(os.path.join(target, "projects", "B", "issues.db"))
        r = _cli("comment", "1", "B blocked", "-p", "B")
        assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout)
        _assert_sidecar_intact(side_b)
        assert _cred_remaining(target) == ["projects/B/issues.db"]
        os.remove(side_b)
        r = _cli("show", "1", "-p", "B")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(target) is None


def test_non_managed_external_db_not_misjudged_by_known_roots():
    from adapters import data_dir as dd
    with _isolated() as root:
        ext_folder = os.path.join(root, "external", "Ext")
        _seed(external_db=ext_folder)
        ext_db = os.path.join(ext_folder, "issues.db")
        target = dd.migrate_data_dir(os.path.join(root, "remote"))["to"]
        assert _cred_remaining(target) == ["projects/A/issues.db", "system.db"]
        assert dd._find_open_credential_root(ext_db) is None
        assert dd.db_awaiting_first_open(ext_db) is False
        side = _write_sidecar(ext_db)
        dd.guard_open_credential(ext_db)        # 非托管库不得被凭证误拒
        dd.mark_db_opened_verified(ext_db)      # 不得消费任何托管记录
        _assert_sidecar_intact(side)
        assert _cred_remaining(target) == ["projects/A/issues.db", "system.db"]
        os.remove(side)

        # 普通托管路径仍正常：只解除自身记录
        r = _cli("project", "ls")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(target) == ["projects/A/issues.db"]
        r = _cli("show", "1", "-p", "A")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert _cred_remaining(target) is None


def test_cross_volume_junction_uses_same_volume_position_cli():
    from adapters import data_dir as dd
    dtemp = _second_drive_temp()
    if not dtemp:
        print("skip: 没有可用的第二卷临时目录")
        return
    for root_on_c in (True, False):
        with _isolated() as root:
            default = dd.default_data_dir()
            default_drive = os.path.splitdrive(default)[0].upper()
            dtemp_drive = os.path.splitdrive(dtemp)[0].upper()
            if not default_drive or default_drive == dtemp_drive:
                print("skip: 无法构造跨卷场景")
                return
            work = tempfile.mkdtemp(prefix="bt_data_xvol_", dir=dtemp)
            link = ""
            try:
                if root_on_c:
                    target = _prepare_two_migrated(root)
                    moved_a = os.path.join(work, "A")
                else:
                    target = _prepare_two_migrated(
                        root, target_parent=os.path.join(work, "place"))
                    moved_parent = os.path.join(root, "c_moved")
                    os.makedirs(moved_parent)
                    moved_a = os.path.join(moved_parent, "A")
                if os.path.splitdrive(target)[0].upper() == \
                        os.path.splitdrive(moved_a)[0].upper():
                    print("skip: 迁移根与项目目标同卷")
                    return
                shutil.move(os.path.join(target, "projects", "A"), moved_a)
                link = os.path.join(target, "projects", "A")
                if not _make_dir_link(moved_a, link):
                    print("skip: 无法创建跨卷目录联接")
                    return
                ext_db = os.path.join(moved_a, "issues.db")
                assert dd.db_awaiting_first_open(ext_db) is True
                side = _write_sidecar(ext_db)
                r = _cli("project", "import", moved_a)
                assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout), \
                    (root_on_c, r.stdout, r.stderr)
                _assert_sidecar_intact(side)
                assert _cred_remaining(target) == [
                    "projects/A/issues.db", "projects/B/issues.db"], root_on_c
                r = _cli("project", "ls")
                assert r.returncode == 0 and "A（A）" not in r.stdout, \
                    (root_on_c, r.stdout, r.stderr)
                _assert_sidecar_intact(side)
                os.remove(side)
                r = _cli("project", "import", moved_a)
                assert r.returncode == 0, (root_on_c, r.stdout, r.stderr)
                assert _cred_remaining(target) == ["projects/B/issues.db"]
                r = _cli("show", "1", "-p", "A")
                assert r.returncode == 0, (root_on_c, r.stdout, r.stderr)
                side_b = _write_sidecar(os.path.join(target, "projects", "B", "issues.db"))
                r = _cli("show", "1", "-p", "B")
                assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout)
                _assert_sidecar_intact(side_b)
                os.remove(side_b)
                r = _cli("show", "1", "-p", "B")
                assert r.returncode == 0, (r.stdout, r.stderr)
                assert _cred_remaining(target) is None
            finally:
                if link:
                    _remove_dir_link(link)
                shutil.rmtree(work, ignore_errors=True)


def test_multiple_roots_pick_identity_match_not_first_record_file():
    from adapters import data_dir as dd
    with _isolated() as root:
        _seed()
        default = dd.default_data_dir()
        db_a = os.path.join(default, "projects", "A", "issues.db")
        inner = os.path.join(default, "projects", "A")
        # 更近的祖先目录有凭证但不含 A；外层默认根凭证含 A
        _write_credential(inner, ["other/issues.db"])
        _write_credential(default, ["projects/A/issues.db", "projects/B/issues.db"])
        assert dd.db_awaiting_first_open(db_a) is True
        assert dd._find_open_credential_root(db_a) == os.path.abspath(default)
        side = _write_sidecar(db_a)
        r = _cli("show", "1", "-p", "A")
        assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout), \
            (r.stdout, r.stderr)
        _assert_sidecar_intact(side)
        assert _cred_remaining(inner) == ["other/issues.db"]
        assert _cred_remaining(default) == [
            "projects/A/issues.db", "projects/B/issues.db"]
        os.remove(side)
        r = _cli("show", "1", "-p", "A")
        assert r.returncode == 0, (r.stdout, r.stderr)
        # 只消费实际匹配的外层 A 记录；内层非匹配凭证与外层 B 原样保留
        assert _cred_remaining(inner) == ["other/issues.db"]
        assert _cred_remaining(default) == ["projects/B/issues.db"]


def test_known_migration_roots_scan_all_candidates_for_identity_match():
    from adapters import data_dir as dd
    with _isolated() as root:
        _seed()
        default = dd.default_data_dir()
        legacy = dd.legacy_default_data_dir()
        db_a = os.path.join(default, "projects", "A", "issues.db")
        _write_credential(default, ["projects/B/issues.db"])
        link = os.path.join(legacy, "projects", "A")
        os.makedirs(os.path.dirname(link), exist_ok=True)
        if not _make_dir_link(os.path.join(default, "projects", "A"), link):
            print("skip: 无法创建旧默认根目录别名")
            return
        try:
            _write_credential(legacy, ["projects/A/issues.db"])
            assert dd.db_awaiting_first_open(db_a) is True
            side = _write_sidecar(db_a)
            r = _cli("show", "1", "-p", "A")
            assert r.returncode != 0 and "未归属" in (r.stderr + r.stdout), \
                (r.stdout, r.stderr)
            _assert_sidecar_intact(side)
            assert _cred_remaining(default) == ["projects/B/issues.db"]
            assert _cred_remaining(legacy) == ["projects/A/issues.db"]
            os.remove(side)
            r = _cli("show", "1", "-p", "A")
            assert r.returncode == 0, (r.stdout, r.stderr)
            # 只消费真正匹配的旧根记录；默认根里非匹配记录保持
            assert _cred_remaining(legacy) is None
            assert _cred_remaining(default) == ["projects/B/issues.db"]
        finally:
            _remove_dir_link(link)


def test_multiple_matching_roots_fail_safe_and_preserve_state():
    from adapters import data_dir as dd
    with _isolated() as root:
        _seed()
        default = dd.default_data_dir()
        legacy = dd.legacy_default_data_dir()
        db_a = os.path.join(default, "projects", "A", "issues.db")
        link = os.path.join(legacy, "projects", "A")
        os.makedirs(os.path.dirname(link), exist_ok=True)
        if not _make_dir_link(os.path.join(default, "projects", "A"), link):
            print("skip: 无法创建旧默认根目录别名")
            return
        try:
            _write_credential(default, ["projects/A/issues.db", "projects/B/issues.db"])
            _write_credential(legacy, ["projects/A/issues.db"])
            assert dd.db_awaiting_first_open(db_a) is True
            for call in (dd._find_open_credential_root, dd.guard_open_credential,
                         dd.mark_db_opened_verified):
                try:
                    call(db_a)
                except ValueError as e:
                    assert "多个迁移根" in str(e), e
                else:
                    raise AssertionError("多根同时匹配时应安全报错：%s" % call.__name__)
            side = _write_sidecar(db_a)
            r = _cli("show", "1", "-p", "A")
            assert r.returncode != 0 and "多个迁移根" in (r.stderr + r.stdout), \
                (r.stdout, r.stderr)
            _assert_sidecar_intact(side)
            assert _cred_remaining(default) == [
                "projects/A/issues.db", "projects/B/issues.db"]
            assert _cred_remaining(legacy) == ["projects/A/issues.db"]
        finally:
            _remove_dir_link(link)


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in tests:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                       # noqa: BLE001
            import traceback
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
            traceback.print_exc()
    print("%d/%d 通过" % (len(tests) - failed, len(tests)))
    sys.exit(1 if failed else 0)
