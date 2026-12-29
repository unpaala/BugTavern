# -*- coding: utf-8 -*-
"""暂存文件生命周期防御性回归（隔离临时目录 + 静态检查）。

覆盖：
 1. 已验证身份绑定删除：内容 / 对象身份不符、目录对象、锁文件身份不符全部保留并出诊断；
 无法保证句柄绑定处置的平台模拟下，暂存 / 孤儿 / 落位回滚 / marker 清理全部保留并出诊断；
 2. 共享暂存锁覆盖归属校验与文件处置（清理与陈旧回收两种入口），正常清理 / 重试仍可用；
 3. 静态检查：转移清理路径不再出现按路径 os.remove / os.rmdir，锁文件按同一句柄处置，
 归属校验在取得锁之后、目录按句柄移除。

只做常规隔离文件所有权测试与静态检查，不构造漏洞复现脚本。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                               # noqa: E402
from test_transfer import (PNG, _attach, _card, _close,        # noqa: E402
                              _expect, _make_fixture)

import adapters.multi_store as ms                                 # noqa: E402


def _manifest(token, files, *, src="S", src_item="#1", dst="T"):
    entries = []
    for idx, (name, data) in enumerate(files.items(), 1):
        entries.append({
            "old_id": idx, "staged_name": name,
            "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
        })
    return {"transfer_token": token, "source_project": src,
            "source_item": src_item, "target_project": dst, "files": entries}


def _write(path, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _write_marker(path, marker) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(marker, f, ensure_ascii=False)


def _make_stage(staging_root, token, marker, data=b"good"):
    stage_dir = os.path.join(staging_root, token)
    files_dir = os.path.join(stage_dir, "files")
    _write_marker(os.path.join(stage_dir, ms._TRANSFER_MARKER), marker)
    _write(os.path.join(stage_dir, ms._TRANSFER_LOCK), b"\0")
    _write_marker(os.path.join(files_dir, ms._TRANSFER_MARKER), marker)
    if data is not None:
        _write(os.path.join(files_dir, "01_good.bin"), data)
    return stage_dir, files_dir


def _make_final(base, label, token, data=b"good"):
    marker = _manifest(token, {"01_good.bin": data})
    final_dir = os.path.join(base, "attachments", label)
    _write(os.path.join(final_dir, "01_good.bin"), data)
    _write_marker(os.path.join(final_dir, ms._TRANSFER_MARKER), marker)
    return final_dir, marker


def test_verified_file_and_lock_disposition_preserve_on_identity_mismatch():
    with isolated_env(data_dir=True, repo_root=True) as root:
        base = os.path.join(root, "ownership")
        good = os.path.join(base, "verified.bin")
        _write(good, b"verified")
        diags = []
        raw, ident = ms._xfer_read_regular_bytes(good, diagnostics=diags)
        assert raw == b"verified" and ident and diags == []
        if ms._xfer_bound_delete_supported():
            diags = []
            wrong = dict(ident, sha256="0" * 64)
            assert ms._xfer_bound_delete_file(good, wrong, diagnostics=diags) is False
            assert open(good, "rb").read() == b"verified"
            assert any("identity_changed" in d for d in diags), diags
            diags = []
            assert ms._xfer_bound_delete_file(good, ident, diagnostics=diags) is True
            assert not os.path.exists(good) and diags == []
        else:
            diags = []
            assert ms._xfer_bound_delete_file(good, ident, diagnostics=diags) is False
            assert os.path.exists(good)
            assert any("unsupported_platform" in d for d in diags), diags

        # 对象不是普通文件（同名子目录）→ 不删、保留并出诊断
        obj_dir = os.path.join(base, "objectdir")
        os.mkdir(obj_dir)
        diags = []
        assert ms._xfer_bound_delete_file(
            obj_dir, {"size": 0, "sha256": hashlib.sha256(b"").hexdigest()},
            diagnostics=diags) is False
        assert os.path.isdir(obj_dir) and diags

        # 孤儿目录里清单文件实际是子目录：整体保留（含 marker），归还失败与诊断
        orphan_obj = os.path.join(base, "attachments", "obj")
        os.makedirs(os.path.join(orphan_obj, "01_good.bin"))
        marker_obj = _manifest("tok-obj", {"01_good.bin": b"good"})
        _write_marker(os.path.join(orphan_obj, ms._TRANSFER_MARKER), marker_obj)
        diags = []
        assert ms._xfer_recover_orphan_dir(
            orphan_obj, "S", "#1", "T", diagnostics=diags) is False
        assert os.path.isdir(os.path.join(orphan_obj, "01_good.bin"))
        assert os.path.isfile(os.path.join(orphan_obj, ms._TRANSFER_MARKER))
        assert diags

        # 锁文件身份不符：解锁关闭但不删，诊断 identity_changed；匹配才按句柄删。
        lock_path = os.path.join(base, ".bt-lock-test")
        fd = ms._xfer_try_lock(lock_path)
        assert fd is not None
        lock_ident = ms._xfer_fd_identity(fd, diagnostics=[])
        assert lock_ident is not None
        diags = []
        if ms._xfer_bound_delete_supported():
            wrong = dict(lock_ident, sha256="0" * 64)
            assert ms._xfer_dispose_lock_fd(fd, wrong, diagnostics=diags) is False
            assert os.path.exists(lock_path)
            assert any("identity_changed" in d for d in diags), diags
            fd2 = ms._xfer_try_lock(lock_path)
            assert fd2 is not None
            diags = []
            assert ms._xfer_dispose_lock_fd(fd2, lock_ident, diagnostics=diags) is True
            assert not os.path.exists(lock_path) and diags == []
        else:
            assert ms._xfer_dispose_lock_fd(fd, lock_ident, diagnostics=diags) is False
            assert os.path.exists(lock_path)
            assert any("unsupported_platform" in d for d in diags), diags


def test_unsupported_platform_preserves_staging_orphans_and_diagnostics():
    orig_supported = ms._xfer_bound_delete_supported
    ms._xfer_bound_delete_supported = lambda: False
    try:
        with isolated_env(data_dir=True, repo_root=True) as root:
            base = os.path.join(root, "ownership")
            staging_root = os.path.join(base, ".bt_transfer_staging")

            # 孤儿目标目录：保留清单文件、marker 与目录，明确提示平台不支持
            orphan_dir, _marker = _make_final(base, "1", "tok-unsup")
            diags = []
            assert ms._xfer_recover_orphan_dir(
                orphan_dir, "S", "#1", "T", diagnostics=diags) is False
            assert os.path.isfile(os.path.join(orphan_dir, "01_good.bin"))
            assert os.path.isfile(os.path.join(orphan_dir, ms._TRANSFER_MARKER))
            assert os.path.isdir(orphan_dir)
            assert any("unsupported_platform" in d for d in diags), diags

            # 落位后回滚清理：同样保留
            rollback_dir, _m = _make_final(base, "2", "tok-unsup")
            diags = []
            assert ms._xfer_cleanup_final_dir(
                rollback_dir, "tok-unsup", diagnostics=diags) is False
            assert os.path.isfile(os.path.join(rollback_dir, "01_good.bin"))
            assert os.path.isfile(os.path.join(rollback_dir, ms._TRANSFER_MARKER))
            assert any("unsupported_platform" in d for d in diags), diags

            # 成功落位后移除 marker：保留 marker 并出诊断
            marker_dir, marker = _make_final(base, "3", "tok-unsup")
            diags = []
            assert ms._xfer_remove_final_marker(
                marker_dir, "tok-unsup", expected_marker=marker,
                diagnostics=diags) is False
            assert os.path.isfile(os.path.join(marker_dir, ms._TRANSFER_MARKER))
            assert any("unsupported_platform" in d for d in diags), diags

            # 进程内暂存清理：files / marker / lock / 目录全部保留
            token = "tok-unsup-stage"
            marker = _manifest(token, {"01_good.bin": b"good"})
            stage_dir, files_dir = _make_stage(staging_root, token, marker)
            staging = {
                "stage_dir": stage_dir, "files_dir": files_dir, "token": token,
                "marker": marker, "lock_fd": None,
            }
            diags = []
            assert ms._xfer_cleanup_staging(staging, diagnostics=diags) is False
            assert os.path.isfile(os.path.join(files_dir, "01_good.bin"))
            assert os.path.isfile(os.path.join(files_dir, ms._TRANSFER_MARKER))
            assert os.path.isfile(os.path.join(stage_dir, ms._TRANSFER_MARKER))
            assert os.path.isfile(os.path.join(stage_dir, ms._TRANSFER_LOCK))
            assert any("unsupported_platform" in d for d in diags), diags
            assert any("unsupported_platform" in d
                       for d in staging.get("cleanup_diagnostics") or [])

            # 陈旧回收：不删任何 token 目录，诊断含 unsupported_platform
            diags = []
            removed = ms._xfer_reclaim_stale_staging(
                staging_root, source_code="S", source_item_id="#1",
                target_code="T", diagnostics=diags)
            assert removed == []
            assert os.path.isdir(stage_dir) and os.path.isfile(os.path.join(files_dir, "01_good.bin"))
            assert any("unsupported_platform" in d for d in diags), diags
    finally:
        ms._xfer_bound_delete_supported = orig_supported


def test_cleanup_staging_without_lock_does_not_touch_locked_staging():
    with isolated_env(data_dir=True, repo_root=True) as root:
        base = os.path.join(root, "ownership")
        staging_root = os.path.join(base, ".bt_transfer_staging")
        token = "tok-locked"
        marker = _manifest(token, {"01_good.bin": b"good"})
        stage_dir, files_dir = _make_stage(staging_root, token, marker)
        lock_path = os.path.join(stage_dir, ms._TRANSFER_LOCK)
        holder = ms._xfer_try_lock(lock_path)
        assert holder is not None
        try:
            staging = {
                "stage_dir": stage_dir, "files_dir": files_dir, "token": token,
                "marker": marker, "lock_fd": None,
            }
            diags = []
            assert ms._xfer_cleanup_staging(staging, diagnostics=diags) is False
            assert os.path.isfile(os.path.join(files_dir, "01_good.bin"))
            assert os.path.isfile(os.path.join(files_dir, ms._TRANSFER_MARKER))
            assert os.path.isfile(os.path.join(stage_dir, ms._TRANSFER_MARKER))
            assert os.path.isfile(lock_path)
            assert any("lock_unavailable" in d for d in diags), diags
            assert any("lock_unavailable" in d
                       for d in staging.get("cleanup_diagnostics") or [])
        finally:
            ms._xfer_unlock_file(holder)


def test_shared_lock_covers_validation_and_disposal_then_normal_cleanup_retry():
    with isolated_env(data_dir=True, repo_root=True) as root:
        base = os.path.join(root, "ownership")
        staging_root = os.path.join(base, ".bt_transfer_staging")

        # 进程内清理：锁覆盖 marker 归属校验与文件处置，正常清完目录消失
        token1 = "tok-clean-lock"
        marker1 = _manifest(token1, {"01_good.bin": b"good"})
        stage1, files1 = _make_stage(staging_root, token1, marker1)
        lock1 = os.path.join(stage1, ms._TRANSFER_LOCK)
        fd = ms._xfer_try_lock(lock1)
        assert fd is not None
        observed = []
        orig_valid = ms._xfer_valid_marker
        orig_clean = ms._xfer_clean_manifest_entries

        def _probe_lock(where):
            # 当前锁应仍被持有：同一进程里尝试再拿锁必然失败（返回 None）。
            other = ms._xfer_try_lock(lock1, create=False)
            observed.append((where, other is None))
            if other is not None:
                ms._xfer_unlock_file(other)

        def wrapped_valid(*args, **kwargs):
            _probe_lock("validate")
            return orig_valid(*args, **kwargs)

        def wrapped_clean(*args, **kwargs):
            _probe_lock("files")
            return orig_clean(*args, **kwargs)

        ms._xfer_valid_marker = wrapped_valid
        ms._xfer_clean_manifest_entries = wrapped_clean
        try:
            diags = []
            staging = {
                "stage_dir": stage1, "files_dir": files1, "token": token1,
                "marker": marker1, "lock_fd": fd,
            }
            assert ms._xfer_cleanup_staging(staging, diagnostics=diags) is True, diags
            assert observed and all(locked for _where, locked in observed), observed
            assert any(where == "validate" for where, _ in observed)
            assert any(where == "files" for where, _ in observed)
            assert not os.path.exists(stage1)
            assert not os.path.exists(staging_root)

            # 陈旧回收：取得锁之后才校验 marker；校验与文件处置阶段锁都仍被持有
            token2 = "tok-reclaim-lock"
            marker2 = _manifest(token2, {"01_good.bin": b"good"})
            stage2, files2 = _make_stage(staging_root, token2, marker2)
            lock2 = os.path.join(stage2, ms._TRANSFER_LOCK)

            def _probe_lock2(where):
                other = ms._xfer_try_lock(lock2, create=False)
                observed.append((where, other is None))
                if other is not None:
                    ms._xfer_unlock_file(other)

            def wrapped_valid2(*args, **kwargs):
                _probe_lock2("validate")
                return orig_valid(*args, **kwargs)

            def wrapped_clean2(*args, **kwargs):
                _probe_lock2("files")
                return orig_clean(*args, **kwargs)

            ms._xfer_valid_marker = wrapped_valid2
            ms._xfer_clean_manifest_entries = wrapped_clean2
            observed.clear()
            diags = []
            removed = ms._xfer_reclaim_stale_staging(
                staging_root, source_code="S", source_item_id="#1",
                target_code="T", diagnostics=diags)
            assert removed == [token2], (removed, diags)
            assert observed and all(locked for _where, locked in observed), observed
            assert any(where == "validate" for where, _ in observed)
            assert any(where == "files" for where, _ in observed)
            assert not os.path.exists(stage2)
            assert not os.path.exists(staging_root)
        finally:
            ms._xfer_valid_marker = orig_valid
            ms._xfer_clean_manifest_entries = orig_clean


def test_unsupported_platform_retry_skips_retained_orphan_target_dir():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        msx = fx.ms
        orig_supported = ms._xfer_bound_delete_supported
        orig_finalize = msx._transfer_finalize_attachments
        try:
            ms._xfer_bound_delete_supported = lambda: False
            _card(fx, "T", "目标已有卡", actor="dave", owner="dave")   # T#1
            c = _card(fx, "S", "平台不支持时重试", actor="carol", owner="carol")
            _attach(fx, c.id, "S", "carol",
                    [{"name": "life.png", "mime": "image/png", "data": PNG}])

            def fail_after_rename(staging, final_dir):
                orig_finalize(staging, final_dir)
                raise RuntimeError("simulated unsupported post-finalize failure")

            msx._transfer_finalize_attachments = fail_after_rename
            _expect(RuntimeError, msx.transfer_item, c.id, "T",
                    project="S", actor="carol",
                    needle="simulated unsupported post-finalize")
            msx._transfer_finalize_attachments = orig_finalize

            dst_base = os.path.dirname(os.path.abspath(msx._store("T").path))
            old_dir = os.path.join(dst_base, "attachments", "2")
            assert os.path.isdir(old_dir), "未提交但已落位的附件目录应保留"
            old_names = sorted(os.listdir(old_dir))
            assert ".bt-transfer.json" in old_names
            old_bytes = {
                name: open(os.path.join(old_dir, name), "rb").read()
                for name in old_names
            }
            assert any(data == PNG for name, data in old_bytes.items() if name != ".bt-transfer.json")
            assert msx._store("T").get("#2") is None
            assert msx.get(c.id, "S").moved_to_project == ""

            # 同一平台继续重试：跳过保留的 #2 目录，选下一个安全编号 正常完成
            res = msx.transfer_item(c.id, "T", project="S", actor="carol")
            assert res["already_moved"] is False and res["target_id"] == "#3", res
            assert msx._store("T").get("#2") is None, "不能创建 #2 假卡"
            assert msx.get("#3", "T") is not None
            assert msx.get(c.id, "S").moved_to_id == "#3"
            assert sorted(os.listdir(old_dir)) == old_names
            assert {
                name: open(os.path.join(old_dir, name), "rb").read()
                for name in old_names
            } == old_bytes
            assert any("preserved_target_dir" in d for d in res.get("cleanup_diagnostics") or [])

            new_dir = os.path.join(dst_base, "attachments", "3")
            new_files = [name for name in os.listdir(new_dir) if name != ".bt-transfer.json"]
            assert len(msx.list_attachments("#3", "T")) == 1
            assert len(new_files) == 1
            assert open(os.path.join(new_dir, new_files[0]), "rb").read() == PNG

            with msx.actor_scope("alice"):
                logs = [r for r in msx.list_admin_log(limit=500)
                        if r.get("action") == "item.transfer"]
            assert len(logs) == 1, logs
            assert logs[0]["changes"]["target_id"] == "#3"
            assert logs[0]["changes"]["target_project"] == "T"

            # 幂等重试仍返回，不新增假卡 / 双份审计，不改旧目录
            res2 = msx.transfer_item(c.id, "T", project="S", actor="carol")
            assert res2["already_moved"] is True and res2["target_id"] == "#3"
            assert msx._store("T").get("#2") is None
            with msx.actor_scope("alice"):
                logs2 = [r for r in msx.list_admin_log(limit=500)
                         if r.get("action") == "item.transfer"]
            assert len(logs2) == 1
            assert open(os.path.join(old_dir, old_names[-1]), "rb").read() == old_bytes[old_names[-1]]

            # 后续新转移从已消费最大号往后发号，#2 不被复用
            c2 = _card(fx, "S", "后续新卡", actor="carol", owner="carol")
            res3 = msx.transfer_item(c2.id, "T", project="S", actor="carol")
            assert res3["target_id"] == "#4", res3
            assert msx._store("T").get("#2") is None
            assert msx.get("#4", "T") is not None
        finally:
            msx._transfer_finalize_attachments = orig_finalize
            ms._xfer_bound_delete_supported = orig_supported
            _close(msx)


def test_stale_reclaim_does_not_write_unknown_empty_lock():
    with isolated_env(data_dir=True, repo_root=True) as root:
        base = os.path.join(root, "ownership")
        staging_root = os.path.join(base, ".bt_transfer_staging")

        # 直接取得既有空锁：不加写、不初始化，锁后仍为空文件
        empty_lock = os.path.join(base, ".empty-lock")
        os.makedirs(base, exist_ok=True)
        with open(empty_lock, "wb"):
            pass
        fd = ms._xfer_try_lock(empty_lock, create=False)
        assert fd is not None
        assert os.path.getsize(empty_lock) == 0
        ms._xfer_unlock_file(fd)
        assert os.path.getsize(empty_lock) == 0
        assert open(empty_lock, "rb").read() == b""

        # 归属不符（源项目不匹配）：回收前只取得空锁，最终保留空锁原样与文件
        token_bad = "tok-unknown-empty"
        marker_bad = _manifest(token_bad, {"01_good.bin": b"good"},
                               src="OTHER", dst="T")
        stage_bad, files_bad = _make_stage(staging_root, token_bad, marker_bad)
        lock_bad = os.path.join(stage_bad, ms._TRANSFER_LOCK)
        with open(lock_bad, "wb"):
            pass
        marker_bad_bytes = open(os.path.join(stage_bad, ms._TRANSFER_MARKER), "rb").read()
        diags = []
        removed = ms._xfer_reclaim_stale_staging(
            staging_root, source_code="S", source_item_id="#1",
            target_code="T", diagnostics=diags)
        assert removed == []
        assert os.path.isfile(lock_bad) and os.path.getsize(lock_bad) == 0
        assert open(lock_bad, "rb").read() == b""
        assert open(os.path.join(files_bad, "01_good.bin"), "rb").read() == b"good"
        assert open(os.path.join(stage_bad, ms._TRANSFER_MARKER), "rb").read() == marker_bad_bytes
        assert any("ownership_mismatch" in d for d in diags), diags

        # 缺 marker 的未知目录：同样不改空锁
        token_missing = "tok-missing-marker-empty"
        stage_missing = os.path.join(staging_root, token_missing)
        os.makedirs(stage_missing)
        lock_missing = os.path.join(stage_missing, ms._TRANSFER_LOCK)
        with open(lock_missing, "wb"):
            pass
        diags = []
        removed = ms._xfer_reclaim_stale_staging(
            staging_root, source_code="S", source_item_id="#1",
            target_code="T", diagnostics=diags)
        assert removed == []
        assert os.path.isfile(lock_missing) and os.path.getsize(lock_missing) == 0
        assert any("marker_missing" in d for d in diags), diags

        # 归属确认后的空锁仍可正常回收（支持的平台），锁文件随后按句柄移除
        token_ok = "tok-owned-empty"
        marker_ok = _manifest(token_ok, {"01_good.bin": b"good"})
        stage_ok, _files_ok = _make_stage(staging_root, token_ok, marker_ok)
        lock_ok = os.path.join(stage_ok, ms._TRANSFER_LOCK)
        with open(lock_ok, "wb"):
            pass
        diags = []
        removed = ms._xfer_reclaim_stale_staging(
            staging_root, source_code="S", source_item_id="#1",
            target_code="T", diagnostics=diags)
        if ms._xfer_bound_delete_supported():
            assert removed == [token_ok], (removed, diags)
            assert not os.path.exists(stage_ok)
        else:
            assert removed == []
            assert os.path.isfile(lock_ok) and os.path.getsize(lock_ok) == 0
            assert any("unsupported_platform" in d for d in diags), diags


def test_static_lock_scope_and_bound_disposal_wiring():
    with open(os.path.join(ROOT, "adapters", "multi_store.py"), encoding="utf-8") as f:
        src = f.read()

    transfer_region = src[src.index("def _xfer_stage_attachments("):
                          src.index("def _xfer_dual_txn(")]
    for token in ("os.remove(", "os.rmdir(", "os.unlink(", "shutil.rmtree("):
        assert token not in transfer_region, "转移文件清理区不应再按路径删除：" + token

    def body(fn):
        start = src.index("def %s(" % fn)
        end = src.index("\n\ndef ", start + 1)
        return src[start:end]

    clean_entries = body("_xfer_clean_manifest_entries")
    assert "_xfer_bound_delete_file" in clean_entries
    assert "os.remove" not in clean_entries and "os.path.getsize" not in clean_entries

    bound = body("_xfer_bound_delete_file")
    assert "SetFileInformationByHandle" in bound
    assert "_XFER_FILE_FLAG_OPEN_REPARSE_POINT" in bound
    assert "_XFER_FILE_SHARE_READ" in bound and "_xfer_fd_handle" in bound
    assert "os.remove" not in bound and "os.stat" not in bound

    dispose_lock = body("_xfer_dispose_lock_fd")
    assert "SetFileInformationByHandle" in dispose_lock
    assert "_xfer_fd_identity" in dispose_lock
    assert "os.remove" not in dispose_lock

    guard = body("_xfer_open_dir_guard")
    assert "_XFER_FILE_FLAG_OPEN_REPARSE_POINT" in guard
    assert "_XferDirGuard" in guard and "_xfer_bound_delete_supported" in guard

    stage_cleanup = body("_xfer_cleanup_staging")
    assert "_xfer_release_staging_token" not in stage_cleanup, "清理前不得先释放暂存归属"
    assert stage_cleanup.index("_xfer_cleanup_stage_locked") < stage_cleanup.index("_xfer_unlock_file")
    assert "lock_fd is None" in stage_cleanup and "lock_unavailable" in stage_cleanup

    reclaim = body("_xfer_reclaim_stale_staging")
    assert "_xfer_read_marker" not in reclaim, "回收必须在取得锁之后再读 / 校验 marker"
    assert reclaim.index("_xfer_try_lock") < reclaim.index("_xfer_cleanup_stage_guarded")
    assert "marker_validator=_validate" in reclaim

    guarded = body("_xfer_cleanup_stage_guarded")
    assert guarded.index("_xfer_fd_identity") < guarded.index("_xfer_read_regular_bytes")
    assert guarded.index("_xfer_dispose_lock_fd") < guarded.index("guard.remove_empty")
    assert "os.remove" not in guarded and "os.rmdir" not in guarded

    try_lock = body("_xfer_try_lock")
    assert "if create and int(st.st_size) == 0" in try_lock
    assert "lock_access = _XFER_GENERIC_READ | _XFER_DELETE" in try_lock
    assert try_lock.index("if create and int(st.st_size) == 0") < try_lock.index('os.write(fd, b"\\0")')

    inspect_orphan = body("_xfer_inspect_orphan_dir")
    assert "_xfer_valid_marker" in inspect_orphan
    assert "os.write" not in inspect_orphan and "os.remove" not in inspect_orphan
    assert "SetFileInformationByHandle" not in inspect_orphan

    txn = src[src.index("def _transfer_txn_once("):src.index("    def transfer_item(")]
    assert "_xfer_inspect_orphan_dir" in txn and "preserved_target_dir" in txn
    assert "new_seq += 1" in txn and "while True:" in txn


TESTS = [
    test_verified_file_and_lock_disposition_preserve_on_identity_mismatch,
    test_unsupported_platform_preserves_staging_orphans_and_diagnostics,
    test_cleanup_staging_without_lock_does_not_touch_locked_staging,
    test_shared_lock_covers_validation_and_disposal_then_normal_cleanup_retry,
    test_unsupported_platform_retry_skips_retained_orphan_target_dir,
    test_stale_reclaim_does_not_write_unknown_empty_lock,
    test_static_lock_scope_and_bound_disposal_wiring,
]


if __name__ == "__main__":
    for fn in TESTS:
        fn()
        print("✓ " + fn.__name__)
    print("全部通过：%d 条" % len(TESTS))
