# -*- coding: utf-8 -*-
"""转移边界的四项回归覆盖。

1. 双库提交后、写审计前硬退出：重试 / 并发重试都只能补出一条 item.transfer 审计；
2. 幂等重试前按当下源/目标成员重新鉴权；不可见目标 / 来源元数据在详情 / 列表 / 事件 /
 附件跳转 / feed / CLI 中都不能泄漏；
3. 旧描述 / 旧评论里的相对 #N 按来源仓解析，由服务端按当前权限解析成可导航引用描述；
4. 提交前硬退出遗留的暂存只回收能证明属于同一笔中断转移且非活跃的目录，其他保全。

全部隔离临时目录 + 合成数据；不碰真实配置 / 台账。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                               # noqa: E402
from test_transfer import (PNG, _attach, _card, _cli, _close,  # noqa: E402
                              _make_fixture)

CHILD = r"""
import os, sys
sys.path.insert(0, os.getcwd())
from adapters.multi_store import MultiStore
from adapters.user_settings import UserSettings
from adapters.workspaces import Workspaces

mode = sys.argv[1]
ms = MultiStore(Workspaces(), settings=UserSettings())
if mode == "preaudit":
    orig = MultiStore._log_admin
    def patch(self, action, *a, **kw):
        if action == "item.transfer":
            os._exit(87)
        return orig(self, action, *a, **kw)
    MultiStore._log_admin = patch
elif mode == "precommit":
    orig = MultiStore._transfer_finalize_attachments
    def patch(self, *a, **kw):
        orig(self, *a, **kw)
        os._exit(86)
    MultiStore._transfer_finalize_attachments = patch
with ms.actor_scope("carol"):
    ms.transfer_item("#1", "T", project="S", actor="carol")
"""

LOCK_CHILD = r"""
import os, sys
sys.path.insert(0, os.getcwd())
from adapters.multi_store import _xfer_try_lock
fd = _xfer_try_lock(sys.argv[1])
if fd is None:
    raise SystemExit(3)
print("LOCKED", flush=True)
sys.stdin.read()
"""


def _api_cookie(api, name):
    st, body, _ct, hdr = api.post("/api/auth/login", {"name": name})
    assert st == 200, (st, body)
    return {"Cookie": hdr["Set-Cookie"].split(";")[0]}


def _run_cli_json(argv):
    r = subprocess.run([sys.executable, "main.py"] + argv, cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=45)
    return r.returncode, r.stdout, r.stderr


def _transfer_logs_new():
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    ms = MultiStore(Workspaces(), settings=UserSettings())
    try:
        with ms.actor_scope("alice"):
            rows = ms.list_admin_log(limit=500)
        return [r for r in rows if r.get("action") == "item.transfer"]
    finally:
        _close(ms)


def test_references_core_parser():
    from core.items.references import canonical_ref, find_relative_refs
    assert canonical_ref("#01") == "#1" and canonical_ref("12") == "#12"
    assert canonical_ref("x") == "" and canonical_ref("#0") == ""
    text = "见 #1 与 #01、##2、A#3、#12a、x1#4、`#2`；末尾#3。"
    assert find_relative_refs(text) == ["#1", "#12", "#2", "#3"], find_relative_refs(text)


def test_preaudit_hard_exit_audit_retry_and_concurrent_single_row():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        _card(fx, "S", "提交后硬退出", actor="carol", owner="carol")
        metas = _attach(fx, "#1", "S", "carol",
                        [{"name": "a.png", "mime": "image/png", "data": PNG}])
        fx.board.comment("#1", "附件评论", actor="carol", attachments=metas, project="S")
        _close(fx.ms)

        r = subprocess.run([sys.executable, "-c", CHILD, "preaudit"], cwd=ROOT,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=45)
        assert r.returncode == 87, (r.returncode, r.stdout, r.stderr)

        from adapters.multi_store import MultiStore
        from adapters.user_settings import UserSettings
        from adapters.workspaces import Workspaces
        ms2 = MultiStore(Workspaces(), settings=UserSettings())
        try:
            assert ms2.get("#1", "T") is not None, "双库必须已提交"
            assert ms2.get("#1", "S").moved_to_id == "#1"
            assert ms2.list_attachments("#1", "T")[0]["id"] == 1
        finally:
            _close(ms2)
        assert _transfer_logs_new() == [], "审计写入前硬退出应暂时没有日志"

        # 两个独立进程并发重试：都应幂等成功，审计只补一条
        env = dict(os.environ)
        argv = [sys.executable, "main.py", "--as", "carol", "--json",
                "transfer", "1", "-p", "S", "--to", "T"]
        procs = [subprocess.Popen(argv, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True,
                                  encoding="utf-8", errors="replace")
                 for _ in range(2)]
        outs = [p.communicate(timeout=45) for p in procs]
        for p, (out, err) in zip(procs, outs):
            assert p.returncode == 0, (p.returncode, out, err)
            res = json.loads(out)
            assert res["already_moved"] is True and res["target_id"] == "#1"
            assert res["attachments"] == 1
        logs = _transfer_logs_new()
        assert len(logs) == 1, "并发重试只能补出一条审计：%r" % logs
        lg = logs[0]
        assert lg["actor"] == "carol" and lg["project"] == "S"
        assert lg["target"] == "S#1 -> T#1"
        assert lg["changes"]["attachments"] == 1
        assert lg["changes"]["target_project"] == "T"
        assert lg["changes"]["target_id"] == "#1"

        # 再串行复跑：仍只有一条
        rc, out, err = _run_cli_json(["--as", "carol", "--json", "transfer", "1",
                                      "-p", "S", "--to", "T"])
        assert rc == 0 and json.loads(out)["already_moved"] is True, (rc, out, err)
        assert len(_transfer_logs_new()) == 1


def test_precommit_hard_exit_reclaims_only_owned_inactive_staging():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        _card(fx, "S", "暂存残留", actor="carol", owner="carol")
        metas = _attach(fx, "#1", "S", "carol",
                        [{"name": "s.png", "mime": "image/png", "data": PNG}])
        fx.board.comment("#1", "带附件", actor="carol", attachments=metas, project="S")
        t_parent = os.path.dirname(os.path.abspath(fx.ms.ws_row("T")["db"]))
        _close(fx.ms)
        staging_root = os.path.join(t_parent, ".bt_transfer_staging")

        r = subprocess.run([sys.executable, "-c", CHILD, "precommit"], cwd=ROOT,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=45)
        assert r.returncode == 86, (r.returncode, r.stdout, r.stderr)
        assert os.path.isdir(staging_root)
        tokens = [n for n in os.listdir(staging_root)
                  if os.path.isdir(os.path.join(staging_root, n))]
        assert len(tokens) == 1, tokens
        dead_token = tokens[0]
        dead_dir = os.path.join(staging_root, dead_token)
        assert os.path.isfile(os.path.join(dead_dir, ".bt-transfer.json"))
        assert os.path.isfile(os.path.join(dead_dir, ".bt-transfer.lock"))

        # 保全哨兵：无关文件、伪造 marker 的目录、没锁的匹配目录、活跃锁目录
        decoy = os.path.join(staging_root, "keep.txt")
        with open(decoy, "w", encoding="utf-8") as f:
            f.write("keep me")
        bad_dir = os.path.join(staging_root, "badtoken")
        os.makedirs(bad_dir)
        with open(os.path.join(bad_dir, ".bt-transfer.json"), "w", encoding="utf-8") as f:
            f.write("{not json")
        with open(os.path.join(bad_dir, "unrelated.bin"), "wb") as f:
            f.write(b"precious")
        nolock_dir = os.path.join(staging_root, "nolocktoken")
        os.makedirs(nolock_dir)
        good_marker = {
            "transfer_token": "nolocktoken", "source_project": "S",
            "source_item": "#1", "target_project": "T", "files": [],
        }
        with open(os.path.join(nolock_dir, ".bt-transfer.json"), "w", encoding="utf-8") as f:
            json.dump(good_marker, f)
        active_token = "active-lock-test"
        active_dir = os.path.join(staging_root, active_token)
        os.makedirs(active_dir)
        active_marker = dict(good_marker, transfer_token=active_token)
        with open(os.path.join(active_dir, ".bt-transfer.json"), "w", encoding="utf-8") as f:
            json.dump(active_marker, f)
        active_lock = os.path.join(active_dir, ".bt-transfer.lock")
        open(active_lock, "wb").write(b"\0")
        lock_proc = subprocess.Popen([sys.executable, "-c", LOCK_CHILD, active_lock],
                                     cwd=ROOT, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", errors="replace")
        try:
            assert lock_proc.stdout.readline().strip() == "LOCKED"

            rc, out, err = _run_cli_json(["--as", "carol", "--json", "transfer", "1",
                                          "-p", "S", "--to", "T"])
            assert rc == 0, (rc, out, err)
            res = json.loads(out)
            assert res["already_moved"] is False and res["target_id"] == "#1"
            names = set(os.listdir(staging_root))
            assert dead_token not in names, "已证明中断且非活跃的暂存应被回收"
            assert "keep.txt" in names and "badtoken" in names, names
            assert "nolocktoken" in names and active_token in names, names
            assert os.path.isfile(decoy)
            assert os.path.isfile(os.path.join(bad_dir, "unrelated.bin"))
        finally:
            try:
                lock_proc.stdin.close()
            except Exception:                     # noqa: BLE001
                pass
            lock_proc.wait(timeout=15)

        # 活跃进程退出后，同一匹配目录现在非活跃 → 可以回收；其他哨兵仍保全
        from adapters.multi_store import _xfer_reclaim_stale_staging
        removed = _xfer_reclaim_stale_staging(
            staging_root, source_code="S", source_item_id="#1", target_code="T")
        assert active_token in removed, removed
        names = set(os.listdir(staging_root))
        assert active_token not in names
        assert {"keep.txt", "badtoken", "nolocktoken"} <= names, names
        assert os.path.isfile(os.path.join(bad_dir, "unrelated.bin"))


def test_current_access_and_hidden_metadata_on_all_read_surfaces():
    from adapters.web_api import Api

    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            api = Api(ms)
            c_src_ref = _card(fx, "S", "源仓库被引用卡", actor="carol", owner="carol")
            c2 = _card(fx, "S", "带旧引用的卡", actor="carol", owner="carol",
                       tags=("ui",),
                       description="旧描述见 #1、#99 和 <img src=x onerror=alert(1)>")
            metas = _attach(fx, c2.id, "S", "carol",
                            [{"name": "old.png", "mime": "image/png", "data": PNG}])
            fx.board.comment(c2.id, "旧评论见 #1 和 <b>不是标签</b>", actor="carol",
                             attachments=metas, project="S")
            assert c_src_ref.id == "#1" and c2.id == "#2"
            res = ms.transfer_item(c2.id, "T", project="S", actor="carol")
            assert res["target_id"] == "#1"
            # 目标卡新评论里的相对 #1 属于目标仓库（不是来源仓库）
            fx.board.comment("#1", "目标新评论见 #1", actor="carol", project="T")

            ck_carol = _api_cookie(api, "carol")
            ck_h = {"X-BT-Actor": "Hera"}       # AI Agent 登录页不列，用既有显式 actor 入口
            ck_f = _api_cookie(api, "frank")

            # --- 两端都在成员里的 carol：可导航引用按来源仓 / 目标仓解析 ---
            st, body = api.handle("/api/item?id=%231&project=T", headers=ck_carol)
            assert st == 200, body
            td = json.loads(body)
            assert td["description_refs"]["#1"] == {
                "project": "S", "id": "#1", "visible": True, "exists": True}
            assert td["description_refs"]["#99"] == {
                "project": "S", "id": "#99", "visible": True, "exists": False}
            copied = [e for e in td["events"] if e.get("origin_project") == "S"]
            copied_comment = [e for e in copied if e.get("kind") == "comment"][0]
            assert copied_comment["refs"]["#1"]["project"] == "S"
            new_ev = [e for e in td["events"] if not e.get("origin_project")
                      and e["kind"] == "comment"][0]
            assert new_ev["refs"]["#1"]["project"] == "T"
            assert new_ev["refs"]["#1"]["exists"] is True

            # --- 只有 T 的 frank：目标详情 / 列表 / feed / CLI 都不能泄漏 Source ---
            st, body = api.handle("/api/item?id=%231&project=T", headers=ck_f)
            assert st == 200, body
            fd = json.loads(body)
            assert fd["moved_from_project"] == "" and fd["moved_from_id"] == ""
            assert fd["moved_in"] is True and fd["moved_in_visible"] is False
            assert fd["transfer"]["moved_from"] is None
            assert fd["transfer"]["moved_in_visible"] is False
            assert fd["transfer"]["reference_project"] == ""
            assert fd["description_refs"]["#1"] == {"visible": False}
            assert fd["description_refs"]["#99"] == {"visible": False}
            for e in fd["events"]:
                assert "origin_project" not in e and "origin_item_id" not in e
                if e.get("kind") == "transfer":
                    assert e["payload"] == {"direction": "in", "hidden": True}
                if e.get("kind") == "comment" and e.get("origin_hidden"):
                    assert e["refs"]["#1"] == {"visible": False}
            all_text = json.dumps(fd, ensure_ascii=False)
            assert "Source" not in all_text and "S#1" not in all_text
            assert '"project": "S"' not in all_text
            new_ev = [e for e in fd["events"] if e["kind"] == "comment"
                      and not e.get("origin_hidden")][0]
            assert new_ev["refs"]["#1"]["project"] == "T", "目标新评论仍指向目标仓"

            st, body = api.handle("/api/board?project=T", headers=ck_f)
            assert st == 200, body
            rows = json.loads(body)
            row = [x for x in rows if x["id"] == "#1"][0]
            assert row["moved_from_project"] == "" and row["moved_in_visible"] is False
            assert "Source" not in json.dumps(rows, ensure_ascii=False)
            st, body = api.handle("/api/feed?since=", headers=ck_f)
            assert st == 200, body
            feed = json.loads(body)
            t_ev = [e for e in feed if e.get("project") == "T" and e.get("item") == "#1"]
            assert t_ev and all("Source" not in json.dumps(e, ensure_ascii=False)
                                for e in t_ev)
            tr_ev = [e for e in t_ev if e["kind"] == "transfer"][0]
            assert tr_ev["payload"] == {"direction": "in", "hidden": True}
            assert not any(e.get("origin_project") for e in feed)
            # 复制的旧评论带 origin_hidden 仍不能算未读；目标仓新评论照常提醒
            st, body = api.handle("/api/unread?actor=frank", headers=ck_f)
            assert st == 200, body
            unread_texts = [u.get("text") or "" for u in json.loads(body)]
            assert not any("旧评论" in t for t in unread_texts), unread_texts
            assert any("目标新评论" in t for t in unread_texts), unread_texts

            rc, out, err = _cli(["--as", "frank", "--json", "show", "1", "-p", "T"])
            assert rc == 0 and "Source" not in out and "S#1" not in out, (rc, out, err)
            sj = json.loads(out)
            assert sj["moved_from_project"] == ""
            assert sj["transfer"]["reference_project"] == ""
            rc, out, err = _cli(["--as", "frank", "show", "1", "-p", "T"])
            assert rc == 0 and "项目 Target" in out and "Source" not in out, out
            assert "来源仓库当前不可见" in out, out
            rc, out, err = _cli(["--as", "frank", "--json", "ls", "-p", "T"])
            assert rc == 0 and "Source" not in out and "S#1" not in out, out
            rc, out, err = _cli(["--as", "frank", "ls", "-p", "T"])
            assert rc == 0 and "来源仓库当前不可见" in out and "Source" not in out, out
            rc, out, err = _cli(["--as", "frank", "--json", "feed"])
            assert rc == 0 and "Source" not in out and "from_project" not in out, out
            st, body = api.handle("/api/week?start=2026-12-27&end=2026-12-27",
                                  headers=ck_f)
            assert st == 200 and "Source" not in body.decode("utf-8"), body

            # --- 只有 S 的 Hera：源详情 / 列表 / feed / CLI 都不能泄漏 Target ---
            st, body = api.handle("/api/item?id=%232&project=S", headers=ck_h)
            assert st == 200, body
            hd = json.loads(body)
            assert hd["moved_to_project"] == "" and hd["moved_to_id"] == ""
            assert hd["moved_out"] is True and hd["moved_out_visible"] is False
            assert hd["transfer"]["moved_to"] is None
            assert hd["transfer"]["moved_out_visible"] is False
            assert hd["description_refs"]["#1"]["project"] == "S", "源卡自身引用仍归源仓"
            for e in hd["events"]:
                if e.get("kind") == "transfer":
                    assert e["payload"] == {"direction": "out", "hidden": True}
            htext = json.dumps(hd, ensure_ascii=False)
            assert "Target" not in htext and "T#1" not in htext
            assert '"project": "T"' not in htext
            st, body = api.handle("/api/board?project=S", headers=ck_h)
            assert st == 200, body
            rows = json.loads(body)
            row = [x for x in rows if x["id"] == "#2"][0]
            assert row["moved_to_project"] == "" and row["moved_out_visible"] is False
            assert "Target" not in json.dumps(rows, ensure_ascii=False)
            st, body = api.handle("/api/feed?since=", headers=ck_h)
            assert st == 200, body
            feed = json.loads(body)
            s_ev = [e for e in feed if e.get("project") == "S" and e.get("item") == "#2"]
            tr_ev = [e for e in s_ev if e["kind"] == "transfer"][0]
            assert tr_ev["payload"] == {"direction": "out", "hidden": True}
            assert "Target" not in json.dumps(feed, ensure_ascii=False)
            rc, out, err = _cli(["--as", "Hera", "--json", "show", "2", "-p", "S"])
            assert rc == 0 and "Target" not in out and "T#1" not in out, (rc, out, err)
            rc, out, err = _cli(["--as", "Hera", "show", "2", "-p", "S"])
            assert rc == 0 and "目标仓库当前不可见" in out and "Target" not in out, out
            rc, out, err = _cli(["--as", "Hera", "ls", "-p", "S"])
            assert rc == 0 and "目标仓库当前不可见" in out and "Target" not in out, out
            rc, out, err = _cli(["--as", "Hera", "--json", "feed"])
            assert rc == 0 and "Target" not in out and "to_project" not in out, out
            st, body = api.handle("/api/week?start=2026-12-27&end=2026-12-27",
                                  headers=ck_h)
            assert st == 200 and "Target" not in body.decode("utf-8"), body

            # --- 撤销 carol 的 T 成员：幂等重试必须 403，且响应 / 源详情 / 列表 / 跳转全部脱敏 ---
            with ms.actor_scope("bob"):
                ms.remove_member("T", "carol")
            st, body = api.post("/api/item/transfer",
                                {"id": "#2", "project": "S", "target": "T"},
                                headers=ck_carol)
            assert st == 403, (st, body)
            err_text = body.decode("utf-8") if isinstance(body, bytes) else str(body)
            assert "Target" not in err_text and "#1" not in err_text, err_text
            assert "target_id" not in err_text and "already_moved" not in err_text
            st, body = api.handle("/api/item?id=%231&project=T", headers=ck_carol)
            assert st == 403, (st, body)
            st, body = api.handle("/api/item?id=%232&project=S", headers=ck_carol)
            assert st == 200, body
            after = json.loads(body)
            assert after["moved_to_project"] == "" and after["moved_out_visible"] is False
            assert after["transfer"]["moved_to"] is None
            assert "Target" not in json.dumps(after, ensure_ascii=False)
            assert "T#1" not in json.dumps(after, ensure_ascii=False)
            rc, out, err = _cli(["--as", "carol", "show", "2", "-p", "S"])
            assert rc == 0 and "目标仓库当前不可见" in out and "Target" not in out, out
            rc, out, err = _cli(["--as", "carol", "--json", "show", "2", "-p", "S"])
            assert rc == 0 and "Target" not in out and "T#1" not in out, out
            rc, out, err = _cli(["--as", "carol", "ls", "-p", "S"])
            assert rc == 0 and "目标仓库当前不可见" in out and "Target" not in out, out
            rc, out, err = _cli(["--as", "carol", "transfer", "2", "-p", "S",
                                 "--to", "T", "--json"])
            assert rc != 0 and "Target" not in out and "#1" not in out, (rc, out, err)
        finally:
            _close(ms)


def test_api_ui_wiring_for_references_and_hidden_banners():
    """静态接线：安全渲染（esc 后 linkify）、点击锚点走服务端详情、隐藏横幅无跳转。"""
    with open(os.path.join(ROOT, "adapters", "ui", "app.js"), encoding="utf-8") as f:
        src = f.read()
    for needle in ('class="ref-link"', 'onclick="return openRef(this)"',
                   'function openRef(el)', 'openDetail(id, project)',
                   'transfer.movedOutHidden', 'transfer.movedInHidden',
                   'transfer.originNoteHidden', 'moved_out_visible !== false',
                   'e.origin_hidden', 'fp.hidden'):
        assert needle in src, needle
    # mdRender 必须先 esc 再生成含 href/属性的锚点，且只对服务端授权的可见引用生成锚点
    m = re.search(r"function mdRender\([^)]*\)\s*\{.*?\n\}\n", src, re.S)
    assert m, "找不到 mdRender"
    body = m.group(0)
    assert body.index("let t = esc(src") < body.index("class=\"ref-link\""), \
        "必须先整体转义用户文本，再插入受控锚点"
    assert 'r.visible && r.exists && r.project && r.id' in body
    assert "openRef" in body and "return openRef(this)" in src
    # 隐藏源卡横幅不能渲染打开目标按钮
    assert "mvTo\n      ? `<div class=\"moved-banner out\"" in src or \
           'moved-banner out"' in src
    assert "moved-banner out hidden" in src and "moved-banner in hidden" in src


TESTS = [
    test_references_core_parser,
    test_preaudit_hard_exit_audit_retry_and_concurrent_single_row,
    test_precommit_hard_exit_reclaims_only_owned_inactive_staging,
    test_current_access_and_hidden_metadata_on_all_read_surfaces,
    test_api_ui_wiring_for_references_and_hidden_banners,
]


if __name__ == "__main__":
    for fn in TESTS:
        fn()
        print("✓ " + fn.__name__)
    print("全部通过：%d 条" % len(TESTS))
