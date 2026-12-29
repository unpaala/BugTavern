# -*- coding: utf-8 -*-
"""转移的常规功能、文件归属与静态接线边界回归。

覆盖：
 1. 旧式无项目编号解析 / 转移统一使用当前身份的已授权仓库集合；
 2. 仓库管理员审计视图对 item.transfer 复用目标 / 来源仓可见性规则；
 3. 暂存与孤儿附件清理只删除清单里大小 + sha256 可确认的文件，未知 / 变更文件保留，
 目录仅在清空后移除；
 4. 常规转移入口、源旧号与目标复制行为保持不变。

全部隔离临时目录 + 合成数据；不碰真实配置 / 台账。
"""
from __future__ import annotations

import hashlib
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
import sys                                                       # noqa: E402
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                               # noqa: E402
from test_transfer import (PNG, _attach, _card, _cli, _close,  # noqa: E402
                              _expect, _make_fixture, _snapshot)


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


def _cookie(api, name):
    st, body, _ct, hdr = api.post("/api/auth/login", {"name": name})
    assert st == 200, (st, body)
    return {"Cookie": hdr["Set-Cookie"].split(";")[0]}


def test_projectless_resolution_uses_authorized_project_set_only():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            s1 = _card(fx, "S", "源仓库最大号", actor="carol", owner="carol")   # S#1
            u1 = _card(fx, "U", "另一仓库同号卡", actor="dave", owner="dave")   # U#1（carol 不可见）
            assert (s1.id, u1.id) == ("#1", "#1")
            # 不带项目的普通读取只看当前身份可见仓库：唯一命中 S#1，不被 U#1 干扰
            with ms.actor_scope("carol"):
                got = ms.get("#1")
                assert got is not None and got.project == "S" and got.title == "源仓库最大号"
            rc, out, err = _cli(["--as", "carol", "--json", "show", "1"])
            assert rc == 0, (rc, out, err)
            assert json.loads(out)["project"] == "S" and json.loads(out)["title"] == "源仓库最大号"
            # 旧式无项目 transfer 同样只按 carol 已授权集合解析 → 唯一命中 S#1 并正常转移
            res = ms.transfer_item("#1", "T", project=None, actor="carol")
            assert res["ok"] is True and res["already_moved"] is False
            assert res["source"] == {"project": "S", "id": "#1"}
            assert res["target_project"] == "T" and res["target_id"] == "#1"
            # 源旧号保留、只读；目标复制字段与来源信息（既有正常行为）
            src = ms.get("#1", "S")
            tgt = ms.get("#1", "T")
            assert src.moved_to_project == "T" and src.moved_to_id == "#1"
            assert tgt.moved_from_project == "S" and tgt.moved_from_id == "#1"
            assert tgt.title == "源仓库最大号" and tgt.owner == "carol"
            # 现在 S#1 / T#1 都在 carol 可见集合里：无项目读取按正常说明报歧义（不含不可见 U）
            with ms.actor_scope("carol"):
                err = _expect(ValueError, ms.get, "#1", needle="多个项目")
                assert "S" in str(err) and "T" in str(err), err
                assert "U" not in str(err).replace("项目", ""), err
        finally:
            _close(ms)


def test_repo_admin_audit_masks_only_invisible_transfer_side():
    from adapters.web_api import Api

    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            api = Api(ms)
            _card(fx, "T", "目标已有卡", actor="carol", owner="carol")       # T#1
            src = _card(fx, "S", "审计转移卡", actor="carol", owner="carol")  # S#1
            metas = _attach(fx, src.id, "S", "carol",
                            [{"name": "audit.txt", "mime": "text/plain",
                              "data": b"audit payload"}])
            fx.board.comment(src.id, "带附件转移", actor="carol",
                             attachments=metas, project="S")
            # 正常用户池 / 成员 / 仓库管理员操作：erin 成为 S 仓库管理员（不是 T 成员）
            with ms.actor_scope("alice"):
                ms.add_user("erin")
            with ms.actor_scope("bob"):
                ms.add_member("S", "erin")
                ms.transfer_admin("S", "erin")
            assert "erin" not in ms._store("T").list_members()
            res = ms.transfer_item(src.id, "T", project="S", actor="carol")
            assert res["target_id"] == "#2"
            # 目标仍保持复制行为与源旧号保留
            assert ms.get("#1", "S").moved_to_id == "#2"
            tgt = ms.get("#2", "T")
            assert tgt.moved_from_project == "S" and tgt.title == "审计转移卡"
            tdata, _ct, _name = ms.read_attachment(
                "T", ms.list_attachments("#2", "T")[0]["id"])
            assert tdata == b"audit payload"

            ck = _cookie(api, "erin")
            st, body = api.handle("/api/admin_log?project=S&limit=200", headers=ck)
            assert st == 200, body
            rows = json.loads(body)
            logs = [r for r in rows if r.get("action") == "item.transfer"]
            assert len(logs) == 1, logs
            e = logs[0]
            assert e["project"] == "S" and e["project_name"] == "Source"
            assert e["changes"]["source_project"] == "S"
            assert e["changes"]["source_id"] == "#1"
            assert e["changes"].get("target_hidden") is True
            assert "target_project" not in e["changes"]
            assert "target_id" not in e["changes"]
            assert "attachments" not in e["changes"]
            assert "T#2" not in e["target"] and "T" not in e["target"], e["target"]
            assert "目标仓库当前不可见" in e["target"]
            assert "#2" not in json.dumps(e, ensure_ascii=False)

            # 仓库管理员 CLI 视图复用同一 list_admin_log 脱敏
            rc, out, err = _cli(["--as", "erin", "--json", "log", "-p", "S"])
            assert rc == 0, (rc, out, err)
            cli_logs = [r for r in json.loads(out) if r.get("action") == "item.transfer"]
            assert len(cli_logs) == 1 and cli_logs[0]["changes"].get("target_hidden") is True
            assert "target_project" not in cli_logs[0]["changes"]
            assert "T#2" not in json.dumps(cli_logs[0], ensure_ascii=False)

            # 系统管理员仍是全局完整审计（源 / 目标字段、附件数都在）
            with ms.actor_scope("alice"):
                full = [r for r in ms.list_admin_log(limit=500)
                        if r.get("action") == "item.transfer"]
            assert len(full) == 1
            f = full[0]
            assert f["changes"]["target_project"] == "T"
            assert f["changes"]["target_id"] == "#2"
            assert f["changes"]["attachments"] == 1
            assert "S#1 -> T#2" == f["target"]
            assert "target_hidden" not in f["changes"]
        finally:
            _close(ms)


def test_orphan_final_dir_only_removes_manifest_confirmed_files():
    from adapters.multi_store import (_TRANSFER_MARKER,
                                      _xfer_cleanup_final_dir,
                                      _xfer_recover_orphan_dir)

    with isolated_env(data_dir=True, repo_root=True) as root:
        base = os.path.join(root, "ownership")
        marker = _manifest("tok-orphan", {
            "01_good.bin": b"good-data",
            "02_changed.bin": b"original!!",
        })
        final_dir = os.path.join(base, "attachments", "1")
        _write(os.path.join(final_dir, "01_good.bin"), b"good-data")
        _write(os.path.join(final_dir, "02_changed.bin"), b"MODIFIED!!")  # 同大小、哈希已变
        _write(os.path.join(final_dir, "foreign.bin"), b"keep-foreign")
        os.makedirs(os.path.join(final_dir, "foreign_dir"))
        _write_marker(os.path.join(final_dir, _TRANSFER_MARKER), marker)

        assert _xfer_recover_orphan_dir(final_dir, "S", "#1", "T") is False
        assert not os.path.exists(os.path.join(final_dir, "01_good.bin")), \
            "清单里大小 + sha256 都匹配的文件才可删除"
        assert open(os.path.join(final_dir, "02_changed.bin"), "rb").read() == b"MODIFIED!!"
        assert open(os.path.join(final_dir, "foreign.bin"), "rb").read() == b"keep-foreign"
        assert os.path.isdir(os.path.join(final_dir, "foreign_dir")), "未知子目录必须保留"
        assert os.path.isfile(os.path.join(final_dir, _TRANSFER_MARKER)), \
            "目录未清空时控制 marker 保留，便于后续识别"
        assert os.path.isdir(final_dir), "非空目录不能移除"

        # 清掉未知 / 变更文件后再次恢复：清单文件已不在、目录只剩 marker → 允许移除
        os.remove(os.path.join(final_dir, "02_changed.bin"))
        os.remove(os.path.join(final_dir, "foreign.bin"))
        os.rmdir(os.path.join(final_dir, "foreign_dir"))
        assert _xfer_recover_orphan_dir(final_dir, "S", "#1", "T") is True
        assert not os.path.exists(final_dir)

        # 正常匹配的孤儿目录（仅清单文件 + marker）直接完整清理
        clean_dir = os.path.join(base, "attachments", "2")
        _write(os.path.join(clean_dir, "01_good.bin"), b"good-data")
        _write_marker(os.path.join(clean_dir, _TRANSFER_MARKER), marker)
        assert _xfer_recover_orphan_dir(clean_dir, "S", "#1", "T") is True
        assert not os.path.exists(clean_dir)

        # 落位后回滚清理同样只删确认文件；未知 / 变更保留
        rollback_dir = os.path.join(base, "attachments", "3")
        _write(os.path.join(rollback_dir, "01_good.bin"), b"good-data")
        _write(os.path.join(rollback_dir, "02_changed.bin"), b"changed-data")
        _write(os.path.join(rollback_dir, "foreign.bin"), b"foreign")
        _write_marker(os.path.join(rollback_dir, _TRANSFER_MARKER), marker)
        _xfer_cleanup_final_dir(rollback_dir, "tok-orphan")
        assert not os.path.exists(os.path.join(rollback_dir, "01_good.bin"))
        assert open(os.path.join(rollback_dir, "02_changed.bin"), "rb").read() == b"changed-data"
        assert open(os.path.join(rollback_dir, "foreign.bin"), "rb").read() == b"foreign"
        assert os.path.isdir(rollback_dir)
        assert os.path.isfile(os.path.join(rollback_dir, _TRANSFER_MARKER))


def test_staging_cleanup_and_reclaim_preserve_unknown_and_changed():
    from adapters.multi_store import (_TRANSFER_LOCK, _TRANSFER_MARKER,
                                      _xfer_cleanup_staging,
                                      _xfer_reclaim_stale_staging)

    with isolated_env(data_dir=True, repo_root=True) as root:
        staging_root = os.path.join(root, "ownership", ".bt_transfer_staging")

        def make_case(token, *, root_extra=False):
            marker = _manifest(token, {
                "01_good.bin": b"good",
                "02_changed.bin": b"before",
            })
            stage_dir = os.path.join(staging_root, token)
            files_dir = os.path.join(stage_dir, "files")
            _write_marker(os.path.join(stage_dir, _TRANSFER_MARKER), marker)
            _write(os.path.join(stage_dir, _TRANSFER_LOCK), b"\0")
            _write_marker(os.path.join(files_dir, _TRANSFER_MARKER), marker)
            _write(os.path.join(files_dir, "01_good.bin"), b"good")
            _write(os.path.join(files_dir, "02_changed.bin"), b"CHANGED")  # 大小/哈希变化
            _write(os.path.join(files_dir, "foreign.tmp"), b"foreign")
            if root_extra:
                _write(os.path.join(stage_dir, "foreign.root"), b"foreign-root")
            return stage_dir, files_dir, marker

        case1, files1, _m1 = make_case("tok-reclaim")
        removed = _xfer_reclaim_stale_staging(
            staging_root, source_code="S", source_item_id="#1", target_code="T")
        assert removed == [], "有未知 / 变更文件时不能回收整个暂存目录"
        assert not os.path.exists(os.path.join(files1, "01_good.bin"))
        assert open(os.path.join(files1, "02_changed.bin"), "rb").read() == b"CHANGED"
        assert open(os.path.join(files1, "foreign.tmp"), "rb").read() == b"foreign"
        assert os.path.isfile(os.path.join(files1, _TRANSFER_MARKER))
        assert os.path.isfile(os.path.join(case1, _TRANSFER_MARKER))
        assert os.path.isfile(os.path.join(case1, _TRANSFER_LOCK))
        assert os.path.isdir(case1), "未清空目录必须保留"

        # 人工清掉未知 / 变更后，再次回收才删除空目录与整棵 token 目录
        os.remove(os.path.join(files1, "02_changed.bin"))
        os.remove(os.path.join(files1, "foreign.tmp"))
        removed = _xfer_reclaim_stale_staging(
            staging_root, source_code="S", source_item_id="#1", target_code="T")
        assert removed == ["tok-reclaim"], removed
        assert not os.path.exists(case1)

        # 根目录有未知文件：files/ 可确认文件按清单清理，但 token 根目录保留
        case2, files2, _m2 = make_case("tok-root-extra", root_extra=True)
        removed = _xfer_reclaim_stale_staging(
            staging_root, source_code="S", source_item_id="#1", target_code="T")
        assert removed == [], removed
        assert not os.path.exists(os.path.join(files2, "01_good.bin"))
        assert open(os.path.join(files2, "02_changed.bin"), "rb").read() == b"CHANGED"
        assert open(os.path.join(case2, "foreign.root"), "rb").read() == b"foreign-root"
        assert os.path.isfile(os.path.join(case2, _TRANSFER_MARKER))
        assert os.path.isdir(case2)

        # 进程内失败清理路径（cleanup_staging）同样只清清单确认文件，保留未知 / 变更
        token3 = "tok-cleanup"
        marker3 = _manifest(token3, {
            "01_good.bin": b"good",
            "02_changed.bin": b"before",
        })
        stage3 = os.path.join(staging_root, token3)
        files3 = os.path.join(stage3, "files")
        _write_marker(os.path.join(stage3, _TRANSFER_MARKER), marker3)
        _write(os.path.join(stage3, _TRANSFER_LOCK), b"\0")
        _write_marker(os.path.join(files3, _TRANSFER_MARKER), marker3)
        _write(os.path.join(files3, "01_good.bin"), b"good")
        _write(os.path.join(files3, "02_changed.bin"), b"modified")
        _write(os.path.join(files3, "foreign.tmp"), b"foreign")
        _xfer_cleanup_staging({
            "stage_dir": stage3, "files_dir": files3, "token": token3,
            "marker": marker3, "lock_fd": None,
        })
        assert not os.path.exists(os.path.join(files3, "01_good.bin"))
        assert open(os.path.join(files3, "02_changed.bin"), "rb").read() == b"modified"
        assert open(os.path.join(files3, "foreign.tmp"), "rb").read() == b"foreign"
        assert os.path.isfile(os.path.join(files3, _TRANSFER_MARKER))
        assert os.path.isfile(os.path.join(stage3, _TRANSFER_MARKER))
        assert os.path.isdir(stage3)

        # 正常路径（全部清单文件匹配）：清理完空目录整体移除
        token4 = "tok-clean"
        marker4 = _manifest(token4, {"01_good.bin": b"good"})
        stage4 = os.path.join(staging_root, token4)
        files4 = os.path.join(stage4, "files")
        _write_marker(os.path.join(stage4, _TRANSFER_MARKER), marker4)
        _write(os.path.join(stage4, _TRANSFER_LOCK), b"\0")
        _write_marker(os.path.join(files4, _TRANSFER_MARKER), marker4)
        _write(os.path.join(files4, "01_good.bin"), b"good")
        _xfer_cleanup_staging({
            "stage_dir": stage4, "files_dir": files4, "token": token4,
            "marker": marker4, "lock_fd": None,
        })
        assert not os.path.exists(stage4)


def test_post_finalize_failure_with_foreign_file_preserves_it_and_blocks_overwrite():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            c = _card(fx, "S", "落位后外来回滚", actor="carol", owner="carol")
            metas = _attach(fx, c.id, "S", "carol",
                            [{"name": "post.png", "mime": "image/png", "data": PNG}])
            fx.board.comment(c.id, "post", actor="carol", attachments=metas, project="S")
            snap = _snapshot(fx, c.id, "S")
            dst_base = os.path.dirname(os.path.abspath(ms._store("T").path))
            final_dir = os.path.join(dst_base, "attachments", "1")
            orig = ms._transfer_finalize_attachments

            def rename_then_foreign(staging, fd):
                orig(staging, fd)
                _write(os.path.join(fd, "foreign.bin"), b"do-not-delete")
                raise RuntimeError("simulated post-finalize failure with foreign")

            ms._transfer_finalize_attachments = rename_then_foreign
            try:
                _expect(RuntimeError, ms.transfer_item, c.id, "T",
                        project="S", actor="carol", needle="simulated post-finalize")
            finally:
                ms._transfer_finalize_attachments = orig
            snap_after = _snapshot(fx, c.id, "S")
            assert snap_after[0] == snap[0] and snap_after[2] == snap[2]
            assert snap_after[1][:len(snap[1])] == snap[1]
            assert ms.get(c.id, "S").moved_to_project == ""
            assert open(os.path.join(final_dir, "foreign.bin"), "rb").read() == b"do-not-delete"
            assert os.path.isdir(final_dir)
            assert os.path.isfile(os.path.join(final_dir, ".bt-transfer.json"))
            # 重试进入孤儿目录恢复：只删清单里大小 + sha256 确认的暂存附件，未知文件保留，
            # 目录未清空 → 拒绝覆盖（而不是 rmtree 删掉用户文件）。
            _expect(ValueError, ms.transfer_item, c.id, "T",
                    project="S", actor="carol", needle="拒绝覆盖")
            assert sorted(os.listdir(final_dir)) == [".bt-transfer.json", "foreign.bin"]
            assert open(os.path.join(final_dir, "foreign.bin"), "rb").read() == b"do-not-delete"
            assert ms.get(c.id, "S").moved_to_project == ""
        finally:
            _close(ms)


def test_static_wiring_for_defensive_review_fixes():
    with open(os.path.join(ROOT, "adapters", "multi_store.py"), encoding="utf-8") as f:
        src = f.read()
    # 无项目解析统一入口（_resolve_project 与 transfer_item 共用）
    assert "def _authorized_project_rows" in src
    assert "def _resolve_visible_item_row" in src
    assert src.count("_resolve_visible_item_row(") >= 3  # 定义 + 两处调用
    assert "def visible_project_rows" in src and "return self._authorized_project_rows()" in src
    tr_region = src[src.index("def transfer_item("):src.index("def transfer_info(")]
    assert "_resolve_visible_item_row(iid, who)" in tr_region
    assert "for row in self.ws.load()" not in tr_region, \
        "transfer_item 无项目分支不能再扫全量 workspace"
    # 仓库管理员审计视图复用 _actor_can_view_project
    audit_region = src[src.index("def _public_transfer_audit_entry"):
                       src.index("def list_admin_log")]
    assert "_actor_can_view_project" in audit_region
    assert "if not is_system_admin and item.get(\"action\") == \"item.transfer\"" in src
    # 暂存 / 孤儿附件清理不再整目录 rmtree
    for fn in ("_xfer_reclaim_stale_staging", "_xfer_cleanup_staging",
               "_xfer_cleanup_final_dir", "_xfer_recover_orphan_dir"):
        start = src.index("def %s(" % fn)
        end = src.index("\n\ndef ", start + 1)
        body = src[start:end]
        assert "shutil.rmtree" not in body, fn
    assert "sha256" in src and "_xfer_bound_delete_file" in src
    assert "os.rmdir(dir_path)" not in src


TESTS = [
    test_projectless_resolution_uses_authorized_project_set_only,
    test_repo_admin_audit_masks_only_invisible_transfer_side,
    test_orphan_final_dir_only_removes_manifest_confirmed_files,
    test_staging_cleanup_and_reclaim_preserve_unknown_and_changed,
    test_post_finalize_failure_with_foreign_file_preserves_it_and_blocks_overwrite,
    test_static_wiring_for_defensive_review_fixes,
]


if __name__ == "__main__":
    for fn in TESTS:
        fn()
        print("✓ " + fn.__name__)
    print("全部通过：%d 条" % len(TESTS))
