# -*- coding: utf-8 -*-
"""数据目录迁移的统一提交点、双指针、已提交恢复、排他发布与精确清理。

逐项覆盖：
 1. 指针已有效读回后，写 switched 标记 ENOSPC 不得回滚删除活动目标；
 2. 坏新指针 + 有效旧指针并存：删坏新指针被拒时不得先删有效旧指针；
 3. 自定义目标指针已写后硬退出：旧默认源残留不能阻塞 restore_default / 第二次迁移；
 4. 冲突检查后、发布前目标出现同名私有文件：排他发布不得覆盖，回滚不得删除；
 5. 回滚只删本次迁移 id 的精确标记临时文件，外来 .bt-marker-private.tmp 保留；
 6. 正常第二次迁移替换指针并清理上一自定义源；after_switched 崩溃后幂等恢复默认。

全部隔离临时目录 + 合成数据（临时 LOCALAPPDATA / BT_REPOSITORY_ROOT），不碰真实数据。
"""
from __future__ import annotations

import contextlib
import errno
import gc
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from test_data_dir_migration_safety import _isolated, _seed, _seed_legacy, _snap, _write  # noqa: E402


def _fresh() -> tuple[str, bool, str]:
    code = ("from adapters import data_dir as d; from pathlib import Path; import json; "
            "p=Path(d.resolve_data_dir()); "
            "print(json.dumps([str(p),(p/'system.db').is_file(),d.data_dir_info()['mode']]))")
    out = subprocess.check_output([sys.executable, "-c", code], cwd=ROOT, text=True)
    p, hasdb, mode = json.loads(out)
    return p, hasdb, mode


def _card(project="A", item_id=1, actor="alice") -> int:
    return subprocess.run([sys.executable, "main.py", "--as", actor, "show", str(item_id),
                           "-p", project], cwd=ROOT, capture_output=True, text=True).returncode


def _deny(run) -> str:
    try:
        run()
    except ValueError as ex:
        return str(ex)
    raise AssertionError("预期 ValueError，但调用成功")


def _has_sys(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "system.db"))


_CRASH = r"""
import os, sys
from adapters import data_dir as d
stage, target, mode = sys.argv[1:4]
orig_marker = d._write_marker
orig_pointer = d.write_location
def write_marker(root, data):
    phase = data.get("phase")
    if mode == "restore":
        if stage == "after_pointer" and phase == "copying":
            pass
        if stage == "after_switched_marker" and phase == "switched":
            orig_marker(root, data)
            os._exit(98)
        return orig_marker(root, data)
    if stage == "after_pointer" and phase == "switching":
        # 在写指针前不退出；真正退出由 write_pointer 包装完成
        return orig_marker(root, data)
    if stage == "after_switched_marker" and phase == "switched":
        orig_marker(root, data)
        os._exit(98)
    return orig_marker(root, data)
def write_pointer(path):
    orig_pointer(path)
    if stage == "after_pointer":
        os._exit(98)
d._write_marker = write_marker
d.write_location = write_pointer
d.migrate_data_dir(target)
"""

_CRASH_RESTORE = r"""
import os, sys
from adapters import data_dir as d
stage = sys.argv[1]
orig_marker = d._write_marker
orig_pointer = d.write_location
def write_marker(root, data):
    if stage == "after_switched_marker" and data.get("phase") == "switched":
        orig_marker(root, data)
        os._exit(98)
    return orig_marker(root, data)
def write_pointer(path):
    orig_pointer(path)
    if stage == "after_pointer":
        os._exit(98)
d._write_marker = write_marker
d.write_location = write_pointer
d.restore_default()
"""


def test_pointer_published_then_marker_enospc_does_not_rollback():
    from adapters import data_dir as dd
    with _isolated() as root:
        src = _seed()
        dst = os.path.join(root, "remote", "BugTavern_System")
        orig = dd._write_marker

        def fail(root_dir, data):
            if data.get("phase") in ("switched", "committed"):
                raise OSError(errno.ENOSPC, "injected marker write after pointer publication")
            return orig(root_dir, data)

        with patch.object(dd, "_write_marker", fail):
            res = dd.migrate_data_dir(dst)
        assert res["ok"] is True
        assert res.get("post_commit_errors")
        active, hasdb, _mode = _fresh()
        assert active == dst and hasdb and _has_sys(dst)
        assert not _has_sys(src) and not os.path.isdir(os.path.join(src, "projects"))
        assert _card() == 0
        assert not os.path.isfile(os.path.join(dst, dd.MIGRATION_MARKER))


def test_precommit_switching_marker_enospc_rolls_back_default_restore():
    """切换标记写失败发生在写指针之前（旧默认源，本来就没有指针）：不得误判已提交。"""
    from adapters import data_dir as dd
    with _isolated() as root:
        legacy = dd.legacy_default_data_dir()
        _seed_legacy(legacy)
        # 真实 CLI 首次访问会自动升级旧布局，因此这里只用不触发升级的
        # resolve 检查源仍在，并用快照确认失败回滚后源数据原样（不跑 CLI show）。
        assert _fresh()[:2] == (legacy, True)
        snap = _snap(legacy)
        default = dd.default_data_dir()
        orig = dd._write_marker

        def fail(root_dir, data):
            if data.get("phase") == "switching":
                raise OSError(errno.ENOSPC, "injected marker write before pointer switch")
            return orig(root_dir, data)

        with patch.object(dd, "_write_marker", fail):
            _deny(dd.restore_default)
        assert _fresh()[:2] == (legacy, True)
        assert _snap(legacy) == snap
        assert os.path.isfile(os.path.join(legacy, "projects", "A", "issues.db"))
        assert not _has_sys(default)
        assert not os.path.isfile(os.path.join(default, dd.MIGRATION_MARKER))
        assert not os.path.exists(os.path.join(default, "projects"))


def test_pointer_committed_even_if_write_location_raises_after_publish():
    from adapters import data_dir as dd
    with _isolated() as root:
        src = _seed()
        dst = os.path.join(root, "remote", "BugTavern_System")
        orig = dd.write_location

        def write_then_raise(target):
            orig(target)
            raise OSError(errno.EIO, "injected error after pointer published")

        with patch.object(dd, "write_location", write_then_raise):
            res = dd.migrate_data_dir(dst)
        assert res["ok"] is True and res.get("post_commit_errors")
        active, hasdb, _mode = _fresh()
        assert active == dst and hasdb
        assert not _has_sys(src)
        assert _card() == 0


def test_dual_pointer_bad_new_good_old_keeps_active_custom_when_pointer_write_denied():
    from adapters import data_dir as dd
    with _isolated() as root:
        src = os.path.join(root, "custom-old")
        _seed_legacy(src)
        _write(dd.legacy_location_file(), json.dumps({"data_dir": src}))
        _write(dd.location_file(), "{malformed")
        assert _fresh()[:2] == (src, True)
        assert dd.read_location()["ok"] is True
        snap = _snap(src)
        native_replace = os.replace

        def refuse(src_path, dst, *a, **kw):
            if os.path.normcase(os.path.abspath(str(dst))) == os.path.normcase(dd.location_file()):
                raise PermissionError(errno.EACCES, "failed to write pointer")
            return native_replace(src_path, dst, *a, **kw)

        with patch.object(dd.os, "replace", refuse):
            msg = _deny(dd.restore_default)
        assert "failed to write pointer" in msg or "指针" in msg
        # 坏新指针 + 有效旧指针：写指针失败时旧指针仍有效、源数据原样
        assert os.path.isfile(dd.legacy_location_file())
        assert os.path.isfile(dd.location_file())
        assert _snap(src) == snap
        assert _fresh()[:2] == (src, True)
        dd.restore_default()
        default = dd.default_data_dir()
        assert _fresh()[:2] == (default, True) and _card() == 0
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)
        assert not os.path.exists(dd.legacy_location_file())
        assert not _has_sys(src)


def test_dual_valid_pointers_when_pointer_write_denied_keeps_new_active():
    from adapters import data_dir as dd
    with _isolated() as root:
        src = _seed()
        custom = dd.resolve_target_dir(os.path.join(root, "custom-new"))
        dd.migrate_data_dir(custom)
        _write(dd.legacy_location_file(), json.dumps({"data_dir": src}))
        assert _fresh()[:2] == (custom, True)
        native_replace = os.replace

        def refuse(src_path, dst, *a, **kw):
            if os.path.normcase(os.path.abspath(str(dst))) == os.path.normcase(dd.location_file()):
                raise PermissionError(errno.EACCES, "deny pointer write")
            return native_replace(src_path, dst, *a, **kw)

        with patch.object(dd.os, "replace", refuse):
            _deny(dd.restore_default)
        assert os.path.isfile(dd.location_file())
        assert _fresh()[:2] == (custom, True) and _card() == 0
        assert not _has_sys(dd.default_data_dir())


def test_custom_after_pointer_crash_restore_default_and_second_migration():
    from adapters import data_dir as dd
    with _isolated() as root:
        src = _seed()
        dst = os.path.join(root, "remote", "BugTavern_System")
        rc = subprocess.run([sys.executable, "-c", _CRASH, "after_pointer", dst, "move"],
                            cwd=ROOT).returncode
        assert rc == 98
        assert _fresh()[:2] == (dst, True) and _card() == 0
        default = dd.default_data_dir()
        assert _has_sys(default) and os.path.isdir(os.path.join(default, "projects"))
        dd.restore_default()
        assert _fresh()[:2] == (default, True) and _card() == 0
        assert not os.path.exists(dst)
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)
        assert _has_sys(default)
        assert not os.path.isfile(os.path.join(default, dd.MIGRATION_MARKER))
    with _isolated() as root:
        _seed()
        dst1 = os.path.join(root, "remote1", "BugTavern_System")
        dst2 = os.path.join(root, "remote2", "BugTavern_System")
        rc = subprocess.run([sys.executable, "-c", _CRASH, "after_pointer", dst1, "move"],
                            cwd=ROOT).returncode
        assert rc == 98
        assert _fresh()[:2] == (dst1, True)
        dd.migrate_data_dir(dst2)
        assert _fresh()[:2] == (dst2, True) and _card() == 0
        assert not os.path.exists(dst1)
        default = dd.default_data_dir()
        assert not _has_sys(default) and not os.path.exists(os.path.join(default, "projects"))
        with open(dd.location_file(), encoding="utf-8") as f:
            assert os.path.abspath(json.load(f)["data_dir"]) == os.path.abspath(dst2)
        # 第二次迁移（自定义 → 自定义）替换指针并清理上一源
        dst3 = os.path.join(root, "remote3", "BugTavern_System")
        dd.migrate_data_dir(dst3)
        assert _fresh()[:2] == (dst3, True) and _card() == 0
        assert not os.path.exists(dst2)
        with open(dd.location_file(), encoding="utf-8") as f:
            assert os.path.abspath(json.load(f)["data_dir"]) == os.path.abspath(dst3)


def test_restore_after_switched_marker_crash_idempotent_cleans_old_source():
    from adapters import data_dir as dd
    with _isolated() as root:
        src = _seed()
        custom = dd.resolve_target_dir(os.path.join(root, "custom"))
        rc = subprocess.run([sys.executable, "-c", _CRASH, "after_switched_marker", custom, "move"],
                            cwd=ROOT).returncode
        assert rc == 98
        # 指针已写、默认目录源残留还在；活动目录应是完整目标
        assert _fresh()[:2] == (custom, True) and _card() == 0
        dd.restore_default()
        default = dd.default_data_dir()
        assert _fresh()[:2] == (default, True) and _card() == 0
        assert not os.path.exists(custom)
    with _isolated() as root:
        _seed()
        custom = dd.resolve_target_dir(os.path.join(root, "custom-restore"))
        dd.migrate_data_dir(custom)
        default = dd.default_data_dir()
        rc = subprocess.run([sys.executable, "-c", _CRASH_RESTORE, "after_switched_marker"],
                            cwd=ROOT).returncode
        assert rc == 98
        # 恢复默认已切指针（指针写回默认 + 默认库完整）：活动默认，旧源残留仍在
        assert _fresh()[:2] == (default, True) and _card() == 0
        assert _has_sys(custom)
        res = dd.restore_default()          # 幂等：补完清理、不报同目录错
        assert res["ok"] is True and res["restored_default"] is True
        assert _fresh()[:2] == (default, True) and _card() == 0
        assert not os.path.exists(custom)
        assert not os.path.isfile(os.path.join(default, dd.MIGRATION_MARKER))


def test_late_same_name_private_target_file_not_overwritten_or_deleted():
    from adapters import data_dir as dd
    import shutil as _shutil
    with _isolated() as root:
        src = _seed()
        _write(os.path.join(src, "log", "race.txt"), "SAME-CONTENT")
        before = _snap(src)
        dst = os.path.join(root, "remote", "BugTavern_System")
        late = os.path.join(dst, "log", "race.txt")
        native_copy = _shutil.copy2

        def copy_then_private(a, b, *args, **kw):
            res = native_copy(a, b, *args, **kw)
            if os.path.basename(str(a)) == "race.txt" and os.path.normcase(
                    os.path.abspath(os.path.dirname(str(b)))) == os.path.normcase(
                    os.path.abspath(os.path.dirname(late))) and not os.path.exists(late):
                with open(late, "w", encoding="utf-8") as f:
                    f.write("SAME-CONTENT")
            return res

        with patch.object(dd.shutil, "copy2", copy_then_private):
            msg = _deny(lambda: dd.migrate_data_dir(dst))
        assert "race.txt" in msg
        assert os.path.isfile(late)
        with open(late, encoding="utf-8") as f:
            assert f.read() == "SAME-CONTENT"
        assert not _has_sys(dst)
        assert _snap(src) == before
        assert _fresh()[:2] == (src, True) and _card() == 0
        assert not os.path.isfile(os.path.join(dst, dd.MIGRATION_MARKER))
        # 没有遗留本次临时文件
        for dp, _dn, fn in os.walk(dst):
            assert not any(".bt-tmp-" in n for n in fn)


def test_foreign_marker_temp_survives_rollback():
    from adapters import data_dir as dd
    with _isolated() as root:
        src = _seed()
        dst = os.path.join(root, "remote", "BugTavern_System")
        foreign = os.path.join(dst, ".bt-marker-private.tmp")

        def fault(stage, info):
            if stage == "before_verify":
                _write(foreign, "PRIVATE-MARKER-TEMP")
                raise OSError(errno.ENOSPC, "injected failure after foreign temp")

        _deny(lambda: dd.migrate_data_dir(dst, _sync=fault))
        with open(foreign, encoding="utf-8") as f:
            assert f.read() == "PRIVATE-MARKER-TEMP"
        assert not _has_sys(dst)
        assert _fresh()[:2] == (src, True) and _card() == 0
        assert not os.path.isfile(os.path.join(dst, dd.MIGRATION_MARKER))
        # 正常迁移路径不产生 / 不遗留标记临时文件
        os.remove(foreign)
        for p in (os.path.join(dst, "projects"), dst):
            if os.path.isdir(p) and not os.listdir(p):
                os.rmdir(p)
        dd.migrate_data_dir(dst)
        assert _fresh()[:2] == (dst, True)
        for dp, _dn, fn in os.walk(dst):
            assert not any(n.startswith(".bt-marker-") and n.endswith(".tmp") for n in fn)


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in tests:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                       # noqa: BLE001
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
    print("%d/%d 通过" % (len(tests) - failed, len(tests)))
    sys.exit(1 if failed else 0)
