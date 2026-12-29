# -*- coding: utf-8 -*-
"""跨仓库正式转移卡片（正式转移，保留旧号和历史）。

覆盖：
 · 源卡保留旧号 / 原字段 / 原事件 / 原附件与旧链接、只读；目标卡领新号、复制历史 / 评论 /
 附件（新身份 / 新 URL）、可编辑；
 · 授权边界：普通操作者（含 AI）仅源仓最大号 + 不可变 created actor 本人 + 源目标成员；
 双仓管理员例外只给同时管理两仓的普通用户；系统管理员按既有全仓权限、不自动入成员；
 · 目标兼容性预检（负责人 / 类型 / 标签）不通过时明确报错、源卡零改动；
 · 附件字节 / 权限 / 跨项目 URL 不串号；并发编号、同一源只成功一次、失败顺序回滚、
 中断孤儿目录恢复、幂等重试；
 · 旧库迁移（缺列 / 缺 transfers 表）保留已有数据；
 · CLI / HTTP / UI 实际入口。

全部用临时目录 + 合成数据，不碰真实配置 / 台账。
"""
from __future__ import annotations

import base64
import contextlib
import gc
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import tempfile
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                               # noqa: E402

APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")
STYLE_CSS = os.path.join(ROOT, "adapters", "ui", "style.css")
I18N_JSON = os.path.join(ROOT, "adapters", "ui", "i18n.json")

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 3
TXT = "旧附件正文：export 少一行；\n第二行。".encode("utf-8")


def _expect(exc_type, fn, *args, needle: str = "", **kw):
    try:
        fn(*args, **kw)
    except exc_type as e:
        msg = str(e.args[0] if getattr(e, "args", ()) else e)
        if needle:
            assert needle in msg or needle in str(e), "报错应含 %r：%s" % (needle, e)
        return e
    raise AssertionError("应该抛 %s：%r %r" % (exc_type.__name__, args, kw))


def _close(ms) -> None:
    try:
        ms._cache.clear()
    except Exception:                                     # noqa: BLE001
        pass
    gc.collect()


class Fixture:
    pass


def _make_fixture():
    """alice = 系统管理员（不是任何仓库成员）；bob = S / T 两仓管理员 + 成员；
 carol = S / T 普通成员；dave = S / T 普通成员 + U 管理员（只在 U 是管理员）；
 frank = 仅 T 成员；Hera = AI Agent，仅 S 成员（需要时再加 T）。"""
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    from core.items.use_case import ItemBoard
    from core.projects.model import Project

    us = UserSettings()
    us.save(user_name="alice")
    ms = MultiStore(Workspaces(), settings=us)
    for name in ("bob", "carol", "dave", "frank"):
        ms.add_user(name)
    ms.add_user("Hera", "agent")
    with ms.actor_scope("bob"):
        ms.add_project(Project(code="S", name="Source"))
        for name in ("carol", "dave", "Hera"):
            ms.add_member("S", name)
        ms.add_tag("S", "ui", "界面相关")
        ms.add_tag("S", "keep", "只留在源仓库的标签")
        ms.add_type("S", "Story", "故事类需求")
    with ms.actor_scope("bob"):
        ms.add_project(Project(code="T", name="Target"))
        for name in ("carol", "dave", "frank"):
            ms.add_member("T", name)
        ms.add_tag("T", "ui", "界面相关")
    with ms.actor_scope("dave"):
        ms.add_project(Project(code="U", name="Other"))

    ticks = [0]

    def now():
        ticks[0] += 1
        n = ticks[0]
        return "2026-12-27T10:%02d:%02d" % (n // 60, n % 60)

    fx = Fixture()
    fx.ms = ms
    fx.us = us
    fx.board = ItemBoard(ms, now)
    fx.now = now
    return fx


def _card(fx, project, title, *, actor, owner=None, kind="Bug", tags=(), description=""):
    return fx.board.create(project, title, kind=kind, actor=actor,
                           owner=(actor if owner is None else owner),
                           tags=tuple(tags), description=description)


def _attach(fx, item_id, project, actor, files):
    return fx.ms.add_attachments(item_id, files, actor=actor, project=project)


def _target_cards(fx, title):
    try:
        return [i for i in fx.board.board(project="T", include_closed=True,
                                          statuses=["new", "in_progress", "blocked",
                                                    "closed", "spark"])
                if i.title == title]
    except Exception:                                     # noqa: BLE001
        return []


def _transfer_logs(fx, actor="alice"):
    with fx.ms.actor_scope(actor):
        rows = fx.ms.list_admin_log()
    return [r for r in rows if r.get("action") == "item.transfer"]


def _snapshot(fx, item_id, project):
    item = fx.ms.get(item_id, project)
    return (item.to_dict(),
            [e.to_dict() for e in fx.ms.events(item_id, project)],
            fx.ms.list_attachments(item_id, project))


# ---------- 1. 核心纯规则 ----------
def test_core_transfer_rules():
    from core.items import transfer as tr
    from core.items.model import Event, Item
    from core.projects import members as member_rules

    it = Item(id="#2", project="S", kind="Bug", title="t", owner="carol",
              tags=("ui",), status="new")
    ev = [Event(at="2026-12-27T10:00:00", kind="created", actor="carol", payload={}),
          Event(at="2026-12-27T10:01:00", kind="correction", actor="bob", payload={})]
    assert tr.created_actor(ev) == "carol", "created actor 取最早 created 事件，不看 correction"
    assert tr.reference_project(it) == "S"
    assert tr.moved_ref(it) == "S#2"

    pool = member_rules.normalize_pool([
        {"name": "alice", "kind": "user"}, {"name": "bob", "kind": "user"},
        {"name": "carol", "kind": "user"}, {"name": "Hera", "kind": "agent"}], self_name="alice")
    base = dict(actor="carol", pool=pool, system_admin="alice",
                source_code="S", target_code="T",
                source_members=["bob", "carol"], source_admin="bob",
                target_members=["bob", "carol"], target_admin="bob",
                item=it, source_events=ev, source_max_seq=2)
    assert tr.check_transfer_authorized(**base) == "ordinary"
    # 非最大号拒绝
    _expect(Exception, tr.check_transfer_authorized,
            **dict(base, item=Item(id="#1", project="S", title="old", owner="carol",
                                   status="new")))
    # created actor 不是本人：即使用 author 被改成 carol 也不放行
    ev_other = [Event(at="x", kind="created", actor="bob", payload={})]
    _expect(Exception, tr.check_transfer_authorized, **dict(base, source_events=ev_other))
    # 不在成员里拒绝
    _expect(Exception, tr.check_transfer_authorized,
            **dict(base, actor="frank", target_members=["bob", "carol", "frank"]))
    # 双管理员例外需要同时是两仓管理员 + 两仓成员
    assert tr.check_transfer_authorized(**dict(
        base, actor="bob", source_events=ev_other,
        item=Item(id="#1", project="S", title="old", owner="bob", status="new"),
        source_max_seq=2)) == "both_admin"
    _expect(Exception, tr.check_transfer_authorized,
            **dict(base, actor="bob", target_admin="carol", source_events=ev_other,
                   item=Item(id="#1", project="S", title="old", owner="bob", status="new"),
                   source_max_seq=2))
    # 系统管理员绕过成员 / 最大号 / 创建人
    assert tr.check_transfer_authorized(**dict(
        base, actor="alice", source_members=[], target_members=[],
        source_events=ev_other, item=Item(id="#1", project="S", title="old",
                                          owner="bob", status="new"))) == "system_admin"
    # AI 无额外权限：仍走普通规则（满足最大号 + created actor 本人 + 源目标成员才放行）
    assert tr.check_transfer_authorized(**dict(
        base, actor="Hera", source_events=[Event(at="x", kind="created", actor="Hera",
                                                 payload={})],
        source_members=["bob", "Hera"], target_members=["bob", "Hera"])) == "ordinary"
    _expect(Exception, tr.check_transfer_authorized,
            **dict(base, actor="Hera", source_events=[
                Event(at="x", kind="created", actor="bob", payload={})],
                source_members=["bob", "Hera"], target_members=["bob", "Hera"]))

    # 目标兼容性
    tr.check_target_compatible(it, target_members=["carol"], target_types=["Bug"],
                               target_tags=["ui"])
    _expect(ValueError, tr.check_target_compatible, it,
            target_members=["bob"], target_types=["Bug"], target_tags=["ui"],
            needle="目标仓库没有负责人")
    _expect(ValueError, tr.check_target_compatible, it,
            target_members=["carol"], target_types=["Add"], target_tags=["ui"],
            needle="卡片类型")
    _expect(ValueError, tr.check_target_compatible, it,
            target_members=["carol"], target_types=["Bug"], target_tags=[],
            needle="标签清单缺少")
    spark = Item(id="#3", project="S", kind="Bug", title="灵感", status="spark")
    tr.check_target_compatible(spark, target_members=[], target_types=["Bug"],
                               target_tags=[])

    # 附件 remap 与目标条目复制
    mapped = tr.remap_attachments(
        {"text": "x", "attachments": [{"id": 7, "url": "/old", "name": "a.png"}]},
        {7: {"id": 2, "url": "/api/file?p=T&id=2", "name": "a.png"}})
    assert mapped["attachments"][0]["id"] == 2 and "p=T" in mapped["attachments"][0]["url"]
    assert it.moved_to_project == ""
    tgt = tr.target_item_from_source(it, new_id="#9", target_project="T",
                                     now="2026-12-27T11:00:00", actor="carol")
    assert tgt.id == "#9" and tgt.project == "T" and tgt.moved_from_project == "S"
    assert tgt.moved_from_id == "#2" and tgt.moved_to_project == ""
    out = tr.moved_out_item(it, target_project="T", target_id="#9",
                            now="2026-12-27T11:00:00", actor="carol")
    assert out.moved_to_project == "T" and out.moved_to_id == "#9"


# ---------- 2. 成功路径：源保留只读、目标新号复制可编辑 ----------
def test_transfer_preserves_source_and_copies_history_attachments():
    from adapters.web_api import Api
    from adapters import read_state

    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            c1 = _card(fx, "S", "源卡一", actor="carol", owner="carol")       # S#1
            c2 = _card(fx, "S", "要正式转移的卡", actor="carol", owner="carol",
                       tags=("ui",), description="相对引用见 #1 与 [shot.png]")
            t0 = _card(fx, "T", "目标已有卡", actor="carol", owner="carol")   # T#1
            assert (c1.id, c2.id, t0.id) == ("#1", "#2", "#1")

            metas = _attach(fx, c2.id, "S", "carol", [
                {"name": "shot.png", "mime": "image/png", "data": PNG},
                {"name": "日志.txt", "mime": "text/plain", "data": TXT},
            ])
            assert [m["id"] for m in metas] == [1, 2]
            fx.board.comment(c2.id, "带附件 [shot.png]", actor="carol",
                             attachments=metas, project="S")
            fx.board.comment(c2.id, "bob 追加评论", actor="bob", project="S")
            # 署名改成 bob：author 变了，但不可变 created 事件 actor 仍是 carol
            fx.board.reattribute(c2.id, "测试不可变 created actor", project="S", actor="bob")
            src_before = _snapshot(fx, c2.id, "S")
            assert src_before[0]["author"] == "bob"
            src_item_before = src_before[0]
            tgt_count_before = len(fx.board.board(project="T", include_closed=True,
                                                  statuses=["new", "in_progress",
                                                            "blocked", "closed", "spark"]))

            res = ms.transfer_item(c2.id, "T", project="S", actor="carol")
            assert res["ok"] is True and res["already_moved"] is False
            assert res["source"] == {"project": "S", "id": "#2"}
            assert res["target"] == {"project": "T", "id": "#2", "name": "Target"}
            assert res["attachments"] == 2

            # --- 源卡：原字段 / 事件 / 附件 / 旧号原样保留，只追加 moved_to 与 transfer ---
            src_after = ms.get(c2.id, "S")
            assert src_after is not None, "源项目旧号 #2 必须永久保留"
            assert src_after.moved_to_project == "T" and src_after.moved_to_id == "#2"
            assert src_after.moved_by == "carol" and src_after.moved_at
            assert src_after.title == src_item_before["title"]
            assert src_after.description == src_item_before["description"]
            assert src_after.owner == src_item_before["owner"]
            assert list(src_after.tags) == src_item_before["tags"]
            assert src_after.author == "bob"
            assert src_after.updated_at == src_item_before["updated_at"]
            src_events_after = [e.to_dict() for e in ms.events(c2.id, "S")]
            assert src_events_after[:len(src_before[1])] == src_before[1]
            assert len(src_events_after) == len(src_before[1]) + 1
            te = src_events_after[-1]
            assert te["kind"] == "transfer" and te["actor"] == "carol"
            assert te["payload"] == {"direction": "out", "from_project": "S",
                                     "from_id": "#2", "to_project": "T", "to_id": "#2"}
            assert "origin_project" not in te
            assert ms.list_attachments(c2.id, "S") == src_before[2]
            for m, want in zip(metas, (PNG, TXT)):
                data, ctype, name = ms.read_attachment("S", m["id"])
                assert data == want and name == m["name"]
            # created 事件 actor 仍是 carol（reattribute 只改 author）
            created = [e for e in src_events_after if e["kind"] == "created"][0]
            assert created["actor"] == "carol"

            # --- 源卡只读：编辑 / 评论 / 状态 / 附件 / 改署名全部拒绝 ---
            _expect(ValueError, fx.board.update, c2.id, actor="carol", project="S",
                    priority="P1", needle="只读历史")
            _expect(ValueError, fx.board.comment, c2.id, "再评论", actor="carol",
                    project="S", needle="只读历史")
            _expect(ValueError, fx.board.move, c2.id, "in_progress", actor="carol",
                    project="S", note="x", needle="只读历史")
            _expect(ValueError, fx.board.reattribute, c2.id, "再改署名", project="S",
                    actor="carol", needle="只读历史")
            _expect(ValueError, ms.add_attachments, c2.id,
                    [{"name": "x.png", "data": b"x"}], actor="carol", project="S",
                    needle="只读历史")
            assert _snapshot(fx, c2.id, "S")[0]["moved_to_id"] == "#2"

            # --- 目标卡：新号 #2、来源元数据、可编辑 ---
            tgt = ms.get("#2", "T")
            assert tgt is not None and tgt.id == "#2" and tgt.project == "T"
            assert tgt.moved_from_project == "S" and tgt.moved_from_id == "#2"
            assert tgt.moved_to_project == "" and tgt.moved_to_id == ""
            assert tgt.moved_by == "carol" and tgt.moved_at
            for k in ("title", "kind", "description", "owner", "author",
                      "priority", "status", "created_at"):
                assert getattr(tgt, k) == src_item_before[k], k
            assert list(tgt.tags) == src_item_before["tags"]
            assert list(tgt.links) == src_item_before["links"]
            assert tgt.updated_at != src_item_before["updated_at"]
            assert len(fx.board.board(project="T", include_closed=True,
                                      statuses=["new", "in_progress", "blocked",
                                                "closed", "spark"])) == tgt_count_before + 1

            tgt_events = ms.events("#2", "T")
            assert [e.kind for e in tgt_events] == [e["kind"] for e in src_before[1]] + ["transfer"]
            for ce, se in zip(tgt_events[:-1], src_before[1]):
                assert ce.origin_project == "S" and ce.origin_item_id == "#2", (ce, se)
                assert ce.at == se["at"] and ce.kind == se["kind"] and ce.actor == se["actor"]
            last_t = tgt_events[-1]
            assert last_t.origin_project == "" and last_t.kind == "transfer"
            assert last_t.payload == {"direction": "in", "from_project": "S",
                                      "from_id": "#2", "to_project": "T", "to_id": "#2"}

            # 目标附件：新 id / 新 URL（p=T），字节相等；源旧 URL（p=S）仍指源文件，不串号
            tgt_atts = ms.list_attachments("#2", "T")
            assert [a["name"] for a in tgt_atts] == ["shot.png", "日志.txt"]
            assert all("/api/file?p=T&" in a["url"] for a in tgt_atts)
            assert all("/api/file?p=S&" in a["url"] for a in src_before[2])
            assert {a["url"] for a in tgt_atts}.isdisjoint({a["url"] for a in src_before[2]})
            for a, want in zip(tgt_atts, (PNG, TXT)):
                data, _ct, name = ms.read_attachment("T", a["id"])
                assert data == want and name == a["name"]
            # 复制事件里的附件已 remap 到目标附件 id / URL（旧事件原样保留）
            copied_comment = [e for e in tgt_events if e.kind == "comment"][0]
            c_atts = copied_comment.payload["attachments"]
            assert [x["id"] for x in c_atts] == [a["id"] for a in tgt_atts]
            assert [x["url"] for x in c_atts] == [a["url"] for a in tgt_atts]
            src_comment_old = [e for e in src_before[1] if e["kind"] == "comment"][0]
            assert [x["url"] for x in src_comment_old["payload"]["attachments"]] == [
                a["url"] for a in src_before[2]]
            assert [e["kind"] for e in [x.to_dict() for x in ms.events(c2.id, "S")]] == [
                "created", "comment", "comment", "correction", "transfer"]

            # HTTP 旧链接 / 新链接各自返回正确字节
            api = Api(ms)
            old_url = src_before[2][0]["url"]
            new_url = tgt_atts[0]["url"]
            st, data, _ct, _hdr = api.handle(
                old_url + "&actor=carol", headers={"X-BT-Actor": "carol"})
            assert st == 200 and data == PNG
            st, data, _ct, _hdr = api.handle(
                new_url + "&actor=carol", headers={"X-BT-Actor": "carol"})
            assert st == 200 and data == PNG

            # 目标卡可编辑
            edited = fx.board.update("#2", actor="carol", project="T", priority="P1")
            assert edited.priority == "P1"
            assert [e.kind for e in ms.events("#2", "T")][-1] == "changed"

            # 源旧号不释放；目标发号独立递增
            nxt_s = _card(fx, "S", "源仓库下一张", actor="carol", owner="carol")
            nxt_t = _card(fx, "T", "目标仓库下一张", actor="carol", owner="carol")
            assert nxt_s.id == "#3", "源卡保留后 #2 不能被复用，新卡应拿 #3"
            assert nxt_t.id == "#3"

            # transfer_info：源卡跳转 / 目标卡来源与相对引用解析项目
            info_s = ms.transfer_info(src_after, project="S", actor="carol")
            assert info_s["moved_to"]["project"] == "T" and info_s["moved_to"]["id"] == "#2"
            assert info_s["moved_to"]["name"] == "Target"
            assert info_s["can_transfer"] is False and info_s["targets"] == []
            info_t = ms.transfer_info(ms.get("#2", "T"), project="T", actor="carol")
            assert info_t["moved_from"]["project"] == "S" and info_t["moved_from"]["id"] == "#2"
            assert info_t["reference_project"] == "S"

            # feed：复制到目标的历史事件不重复灌进增量流；目标 transfer 事件是新事件
            feed = ms.feed("")
            t_events = [e for e in feed if e.get("project") == "T" and e.get("item") == "#2"]
            assert sorted(e["kind"] for e in t_events) == ["changed", "transfer"], t_events
            s_events = [e for e in feed if e.get("project") == "S" and e.get("item") == "#2"]
            assert sorted(e["kind"] for e in s_events) == sorted([
                "created", "comment", "comment", "correction", "transfer"]), s_events
            # 未读：复制的原评论（带 origin）不算新未读
            by_item = {"T:#2": {"project": "T", "id": "#2", "status": "new",
                                "title": tgt.title,
                                "events": [e.to_dict() for e in tgt_events]}}
            assert read_state.unread_events("dave", by_item) == [], \
                "复制来的带 origin 的历史事件不能算新未读"

            # 管理员操作日志
            logs = _transfer_logs(fx)
            assert len(logs) == 1
            lg = logs[0]
            assert lg["actor"] == "carol" and lg["project"] == "S"
            assert lg["target"] == "S#2 -> T#2"
            assert lg["changes"]["source_project"] == "S"
            assert lg["changes"]["target_project"] == "T"
            assert lg["changes"]["target_id"] == "#2"
            assert lg["changes"]["attachments"] == 2

            # 暂存目录 / marker 清干净，目标附件真身落位
            dst_base = os.path.dirname(os.path.abspath(ms._store("T").path))
            assert not os.path.exists(os.path.join(dst_base, ".bt_transfer_staging"))
            final_dir = os.path.join(dst_base, "attachments", "2")
            assert os.path.isdir(final_dir)
            assert not os.path.exists(os.path.join(final_dir, ".bt-transfer.json"))
            assert sorted(os.listdir(final_dir)) == ["01_shot.png", "02_日志.txt"]
        finally:
            _close(ms)


# ---------- 3. 授权边界 ----------
def test_transfer_authorization_boundaries():
    from core.projects import permissions as perm_rules
    from core.projects.model import Project

    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            # 普通操作者：
            a1 = _card(fx, "S", "非最大", actor="carol", owner="carol")      # S#1
            a2 = _card(fx, "S", "可转移", actor="carol", owner="carol")      # S#2
            _expect(perm_rules.AccessDenied, ms.transfer_item, a1.id, "T",
                    project="S", actor="carol", needle="最大编号")
            assert ms.get(a1.id, "S").moved_to_project == ""
            # 建卡人 bob，署名被 reattribute 成 carol：仍不能由 carol 转移
            a3 = _card(fx, "S", "bob 建的", actor="bob", owner="carol")      # S（最大）
            fx.board.reattribute(a3.id, "把署名改成 carol", project="S", actor="carol")
            assert ms.get(a3.id, "S").author == "carol"
            _expect(perm_rules.AccessDenied, ms.transfer_item, a3.id, "T",
                    project="S", actor="carol", needle="由自己创建")
            # 只在目标仓 / 只在源仓 / 完全不相干的成员
            a4 = _card(fx, "S", "普通 carol 可转", actor="carol", owner="carol")  # S
            _expect(perm_rules.AccessDenied, ms.transfer_item, a4.id, "T",
                    project="S", actor="frank", needle="源仓库")
            _expect(perm_rules.AccessDenied, ms.transfer_item, a4.id, "U",
                    project="S", actor="carol", needle="目标仓库")
            # 目标仓库成员但非源仓库成员（frank 只有 T）
            _expect(perm_rules.AccessDenied, ms.transfer_item, a4.id, "T",
                    project="S", actor="Hera", needle="目标仓库")
            # 同一个仓库拒绝
            _expect(ValueError, ms.transfer_item, a4.id, "S",
                    project="S", actor="carol", needle="同一个仓库")
            # 普通 carol 成功转移 （最大号 + created actor 本人 + 两仓成员）
            r = ms.transfer_item(a4.id, "T", project="S", actor="carol")
            assert r["target_id"] == "#1"
            assert ms.get(a4.id, "S").moved_to_id == "#1"

            # 仅有目标仓管理员身份（不是源仓管理员）也不能用双管理员例外
            with ms.actor_scope("dave"):
                ms.add_project(Project(code="W", name="TargetAdminOnly"))
            _expect(perm_rules.AccessDenied, ms.transfer_item, a1.id, "W",
                    project="S", actor="dave", needle="最大编号")

            # 双管理员例外：bob 是 S/T 两仓管理员 + 成员，可转别人建的、非最大的 #1
            r_bob = ms.transfer_item(a1.id, "T", project="S", actor="bob")
            assert r_bob["actor"] == "bob" and r_bob["target_id"] == "#2"
            # bob 不是第三个仓库 U 的成员/管理员；系统管理员才可跨任意仓
            # 单仓管理员例外不成立：dave 只是 U 管理员，不是 S/T 管理员；U #1 非最大
            u1 = _card(fx, "U", "U 非最大", actor="dave", owner="dave")      # U#1
            u2 = _card(fx, "U", "U 最大", actor="dave", owner="dave")        # U#2
            # 先 dave 把 U#2 转给 T（dave 是 U 管理员但只是 T 普通成员；
            # U#2 是最大且 dave 自己创建 => 普通规则本来就允许；验证 U#1 不行）
            _expect(perm_rules.AccessDenied, ms.transfer_item, u1.id, "T",
                    project="U", actor="dave", needle="最大编号")
            r_dave = ms.transfer_item(u2.id, "T", project="U", actor="dave")
            assert r_dave["target_id"] == "#3"

            # 系统管理员 alice：不是 S/T 成员，仍可转非最大、非自己建的
            t_members_before = ms._store("T").list_members()
            r_sys = ms.transfer_item(a3.id, "T", project="S", actor="alice")
            assert r_sys["target_id"] == "#4" and r_sys["actor"] == "alice"
            assert a3.id not in t_members_before
            assert ms._store("T").list_members() == t_members_before, \
                "系统管理员转移卡片不能自动加入目标仓库成员"
            assert ms._store("S").list_members() == ["bob", "carol", "dave", "Hera"]
            # 源仓 依然保留；系统管理员不自动成为源成员
            assert ms.get("#3", "S").moved_to_project == "T"

            # AI Agent：无额外提权
            # Hera 只在 S、不在 T：先按普通规则被目标成员拦住；transfer_info 也不能
            # 把无权仓库（T / U）泄露到 targets 或 reason 里
            h1 = _card(fx, "S", "Hera 的卡", actor="Hera", owner="Hera")      # S
            info_h = ms.transfer_info(h1, project="S", actor="Hera")
            assert info_h["targets"] == [] and info_h["can_transfer"] is False
            assert "T" not in info_h["reason"] and "U" not in info_h["reason"], info_h
            _expect(perm_rules.AccessDenied, ms.transfer_item, h1.id, "T",
                    project="S", actor="Hera", needle="目标仓库")
            # 加进 T 后，Hera 仍须满足最大号 + 自己创建 + 源目标成员，才可按普通规则转移
            with ms.actor_scope("bob"):
                ms.add_member("T", "Hera")
            r_ai = ms.transfer_item(h1.id, "T", project="S", actor="Hera")
            assert r_ai["actor"] == "Hera" and r_ai["target_id"] == "#5"
            assert "Hera" not in (ms._store("S").get_admin(), ms._store("T").get_admin())
            # 之后 Hera 转另一张非自己创建的卡仍被拒（AI 不是管理员）
            old = _card(fx, "S", "bob 建给 Hera 看", actor="bob", owner="carol")  # S
            _expect(perm_rules.AccessDenied, ms.transfer_item, old.id, "T",
                    project="S", actor="Hera", needle="由自己创建")
        finally:
            _close(ms)


# ---------- 4. 兼容性预检：报错且源卡零改动 ----------
def test_transfer_incompatible_owner_kind_tag_keeps_source_intact():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            # 负责人不是目标成员（Hera 只是 S 成员）
            bad_owner = _card(fx, "S", "负责人不兼容", actor="bob", owner="Hera")
            # 类型不在目标清单（Story 只在 S）
            bad_kind = _card(fx, "S", "类型不兼容", actor="carol", owner="carol",
                             kind="Story")
            # 标签不在目标清单（keep 只在 S）
            bad_tag = _card(fx, "S", "标签不兼容", actor="carol", owner="carol",
                            tags=("ui", "keep"))
            target_before = fx.board.board(project="T", include_closed=True,
                                           statuses=["new", "in_progress", "blocked",
                                                     "closed", "spark"])
            logs_before = _transfer_logs(fx)
            cases = [
                (bad_owner, "负责人"),
                (bad_kind, "卡片类型"),
                (bad_tag, "标签清单缺少"),
            ]
            for item, needle in cases:
                snap = _snapshot(fx, item.id, "S")
                _expect(ValueError, ms.transfer_item, item.id, "T",
                        project="S", actor="alice", needle=needle)
                assert _snapshot(fx, item.id, "S") == snap, \
                    "不兼容报错后源卡必须零改动（%s）" % needle
            assert fx.board.board(project="T", include_closed=True,
                                  statuses=["new", "in_progress", "blocked",
                                            "closed", "spark"]) == target_before
            assert _transfer_logs(fx) == logs_before, "失败操作不能记成功日志"
            dst_base = os.path.dirname(os.path.abspath(ms._store("T").path))
            assert not os.path.exists(os.path.join(dst_base, ".bt_transfer_staging"))
        finally:
            _close(ms)


# ---------- 5. 幂等重试与重复转移 ----------
def test_transfer_idempotent_retry_and_repeat_rejected():
    from core.projects import permissions as perm_rules

    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            c = _card(fx, "S", "重复提交", actor="carol", owner="carol")
            metas = _attach(fx, c.id, "S", "carol", [
                {"name": "a.bin", "mime": "application/octet-stream", "data": b"abc123"}])
            fx.board.comment(c.id, "附件更新", actor="carol", attachments=metas, project="S")
            r1 = ms.transfer_item(c.id, "T", project="S", actor="carol")
            assert r1["already_moved"] is False
            t_events = [e.to_dict() for e in ms.events(r1["target_id"], "T")]
            s_events = [e.to_dict() for e in ms.events(c.id, "S")]
            t_atts = ms.list_attachments(r1["target_id"], "T")
            logs1 = _transfer_logs(fx)
            # 同一操作者到同一目标重复提交：幂等返回已有结果，不再写库 / 不再记日志
            r2 = ms.transfer_item(c.id, "T", project="S", actor="carol")
            assert r2["already_moved"] is True
            assert r2["target_project"] == "T" and r2["target_id"] == r1["target_id"]
            assert r2["attachments"] == r1["attachments"]
            assert [e.to_dict() for e in ms.events(r1["target_id"], "T")] == t_events
            assert [e.to_dict() for e in ms.events(c.id, "S")] == s_events
            assert ms.list_attachments(r1["target_id"], "T") == t_atts
            assert len(_transfer_logs(fx)) == len(logs1) == 1
            # 不同操作者 / 不同目标尝试再转同一张源卡：拒绝
            _expect(ValueError, ms.transfer_item, c.id, "T",
                    project="S", actor="alice", needle="只读历史")
            _expect(ValueError, ms.transfer_item, c.id, "U",
                    project="S", actor="carol", needle="已正式转移")
            # 目标卡不能再作为「源卡」转回（仍可编辑；源卡保留旧号）
            assert ms.get(r1["target_id"], "T").moved_from_project == "S"
        finally:
            _close(ms)


# ---------- 6. 失败顺序：staging 失败 / 落位失败回滚 + 重试 ----------
def test_transfer_failure_staging_and_finalize_rollback_then_retry():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            # 6a. staging 阶段（源附件文件丢失）：失败且双方库 / 目录无残留
            c1 = _card(fx, "S", "附件丢失", actor="carol", owner="carol")
            metas = _attach(fx, c1.id, "S", "carol", [
                {"name": "lost.png", "mime": "image/png", "data": PNG}])
            fx.board.comment(c1.id, "有附件", actor="carol", attachments=metas, project="S")
            path = ms.attachment_path("S", metas[0]["id"])
            os.remove(path)
            snap = _snapshot(fx, c1.id, "S")
            dst_base = os.path.dirname(os.path.abspath(ms._store("T").path))
            _expect(ValueError, ms.transfer_item, c1.id, "T",
                    project="S", actor="carol", needle="源附件文件不见了")
            assert _snapshot(fx, c1.id, "S") == snap
            assert fx.board.board(project="T", include_closed=True,
                                  statuses=["new", "in_progress", "blocked",
                                            "closed", "spark"]) == []
            assert not os.path.exists(os.path.join(dst_base, ".bt_transfer_staging"))
            assert _transfer_logs(fx) == []

            # 6b. 双库已写 + 附件落位前失败：双库回滚、清理暂存、源卡零改动；重试成功
            c2 = _card(fx, "S", "落位失败", actor="carol", owner="carol")
            metas2 = _attach(fx, c2.id, "S", "carol", [
                {"name": "rollback.txt", "mime": "text/plain", "data": TXT}])
            fx.board.comment(c2.id, "带附件", actor="carol", attachments=metas2, project="S")
            snap2 = _snapshot(fx, c2.id, "S")
            orig = ms._transfer_finalize_attachments

            def boom(staging, final_dir):
                raise RuntimeError("simulated finalize failure")

            ms._transfer_finalize_attachments = boom
            try:
                _expect(RuntimeError, ms.transfer_item, c2.id, "T",
                        project="S", actor="carol", needle="simulated finalize")
            finally:
                ms._transfer_finalize_attachments = orig
            assert _snapshot(fx, c2.id, "S") == snap2, "落位失败后源库必须回滚"
            assert fx.board.board(project="T", include_closed=True,
                                  statuses=["new", "in_progress", "blocked",
                                            "closed", "spark"]) == []
            assert not os.path.exists(os.path.join(dst_base, ".bt_transfer_staging"))
            assert not os.path.exists(os.path.join(dst_base, "attachments", "1"))
            assert _transfer_logs(fx) == []
            # 重试（幂等恢复）
            r = ms.transfer_item(c2.id, "T", project="S", actor="carol")
            assert r["target_id"] == "#1" and r["already_moved"] is False
            tgt = ms.get("#1", "T")
            assert tgt.title == "落位失败" and tgt.moved_from_project == "S"
            atts = ms.list_attachments("#1", "T")
            assert len(atts) == 1
            data, _ct, _name = ms.read_attachment("T", atts[0]["id"])
            assert data == TXT
            assert not os.path.exists(os.path.join(dst_base, ".bt_transfer_staging"))
            assert not os.path.exists(
                os.path.join(dst_base, "attachments", "1", ".bt-transfer.json"))
        finally:
            _close(ms)


# ---------- 7. 落位后、提交前中断：孤儿 marker 目录可被重试恢复 ----------
def test_transfer_crash_after_rename_recovers_orphan_dir():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            c = _card(fx, "S", "中断恢复", actor="carol", owner="carol")
            metas = _attach(fx, c.id, "S", "carol", [
                {"name": "crash.png", "mime": "image/png", "data": PNG}])
            fx.board.comment(c.id, "中断前附件", actor="carol",
                             attachments=metas, project="S")
            snap = _snapshot(fx, c.id, "S")
            dst_base = os.path.dirname(os.path.abspath(ms._store("T").path))
            final_dir = os.path.join(dst_base, "attachments", "1")
            orig = ms._transfer_finalize_attachments

            def crash_after_rename(staging, fd):
                orig(staging, fd)
                raise RuntimeError("simulated crash after rename")

            ms._transfer_finalize_attachments = crash_after_rename
            try:
                _expect(RuntimeError, ms.transfer_item, c.id, "T",
                        project="S", actor="carol", needle="simulated crash")
            finally:
                ms._transfer_finalize_attachments = orig
            # 模拟进程中断：DB 已回滚，但目标附件目录里留下了带本次 token 的 marker
            assert _snapshot(fx, c.id, "S") == snap
            assert fx.board.board(project="T", include_closed=True,
                                  statuses=["new", "in_progress", "blocked",
                                            "closed", "spark"]) == []
            assert os.path.isdir(final_dir)
            marker = os.path.join(final_dir, ".bt-transfer.json")
            assert os.path.isfile(marker)
            with open(marker, encoding="utf-8") as f:
                mk = json.load(f)
            assert mk["source_project"] == "S" and mk["source_item"] == "#1"
            assert mk["target_project"] == "T"
            # 重试：能识别孤儿目录（同源同目标 marker）→ 清理后重新落位提交
            r = ms.transfer_item(c.id, "T", project="S", actor="carol")
            assert r["target_id"] == "#1" and r["already_moved"] is False
            assert os.path.isdir(final_dir)
            assert not os.path.exists(marker), "成功提交后 marker 必须清掉"
            atts = ms.list_attachments("#1", "T")
            assert len(atts) == 1
            data, _ct, _name = ms.read_attachment("T", atts[0]["id"])
            assert data == PNG
            # 不匹配的孤儿目录不能被静默覆盖：伪造一个别人的 marker
            c2 = _card(fx, "S", "冲突目录", actor="carol", owner="carol")
            _attach(fx, c2.id, "S", "carol", [
                {"name": "x.png", "mime": "image/png", "data": b"x"}])
            fx.board.comment(c2.id, "冲突", actor="carol",
                             attachments=ms.list_attachments(c2.id, project="S"),
                             project="S")
            conflict_dir = os.path.join(dst_base, "attachments", "2")
            os.makedirs(conflict_dir)
            with open(os.path.join(conflict_dir, "keep.txt"), "wb") as f:
                f.write(b"do-not-delete")
            _expect(ValueError, ms.transfer_item, c2.id, "T",
                    project="S", actor="carol", needle="拒绝覆盖")
            assert os.path.isfile(os.path.join(conflict_dir, "keep.txt")), \
                "没有匹配 marker 的已有目录不能被删"
            assert ms.get(c2.id, "S").moved_to_project == ""
        finally:
            _close(ms)


# ---------- 8. 并发：目标编号不撞 + 同一源只成功一次 ----------
def test_transfer_concurrency_target_numbering_and_same_source_once():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            _card(fx, "T", "目标已有", actor="carol", owner="carol")        # T#1
            a = _card(fx, "S", "并发一", actor="carol", owner="carol")       # S#1
            b = _card(fx, "S", "并发二", actor="carol", owner="carol")       # S#2
            barrier = threading.Barrier(2)
            results, errors = [], []

            def worker(iid):
                barrier.wait(timeout=10)
                try:
                    results.append(ms.transfer_item(iid, "T", project="S", actor="alice"))
                except Exception as e:                     # noqa: BLE001
                    errors.append(e)

            ts = [threading.Thread(target=worker, args=(i,)) for i in (a.id, b.id)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(timeout=30)
            assert not errors, "并发转移不同卡片不应报错：%r" % errors
            assert sorted(r["target_id"] for r in results) == ["#2", "#3"]
            assert all(r["already_moved"] is False for r in results)
            assert ms.get(a.id, "S").moved_to_id in ("#2", "#3")
            assert ms.get(b.id, "S").moved_to_id in ("#2", "#3")
            # 目标两张卡各自对应正确的源卡
            for r in results:
                tgt = ms.get(r["target_id"], "T")
                assert (tgt.moved_from_project, tgt.moved_from_id) == (
                    "S", r["source_id"])

            # 同一源卡、同一操作者并发提交：只有一次真转移，其他要么幂等已转、要么冲突报错
            c = _card(fx, "S", "同一张并发", actor="carol", owner="carol")   # S
            cm = _attach(fx, c.id, "S", "carol", [
                {"name": "same.png", "mime": "image/png", "data": PNG}])
            fx.board.comment(c.id, "同一张附件", actor="carol",
                             attachments=cm, project="S")
            barrier2 = threading.Barrier(2)
            outcomes = []

            def worker2():
                barrier2.wait(timeout=10)
                try:
                    outcomes.append(("ok", ms.transfer_item(
                        c.id, "T", project="S", actor="carol")))
                except Exception as e:                     # noqa: BLE001
                    outcomes.append(("err", str(e)))

            ts2 = [threading.Thread(target=worker2) for _ in range(2)]
            for t in ts2:
                t.start()
            for t in ts2:
                t.join(timeout=30)
            oks = [o for o in outcomes if o[0] == "ok"]
            assert oks, "至少一个并发请求应成功：%r" % outcomes
            assert sum(1 for o in oks if not o[1]["already_moved"]) == 1, \
                "同一源卡只能真正转移一次：%r" % outcomes
            for kind, val in outcomes:
                if kind == "err":
                    assert ("变化" in val or "已正式转移" in val), val
            tgt_ids = {o[1]["target_id"] for o in oks}
            assert len(tgt_ids) == 1
            tid = tgt_ids.pop()
            # 目标只有一张「同一张并发」，源卡只有一条 transfer out 事件
            assert len(_target_cards(fx, "同一张并发")) == 1
            s_transfer = [e for e in ms.events(c.id, "S")
                          if e.kind == "transfer"]
            assert len(s_transfer) == 1
            t_transfer = [e for e in ms.events(tid, "T") if e.kind == "transfer"]
            assert len(t_transfer) == 1
            assert len(ms.list_attachments(tid, "T")) == 1
            # 再重试：幂等返回已有结果
            r2 = ms.transfer_item(c.id, "T", project="S", actor="carol")
            assert r2["already_moved"] is True and r2["target_id"] == tid
        finally:
            _close(ms)


# ---------- 9. HTTP 实际入口 + 权限 + 附件 URL + 日志 ----------
def test_http_transfer_permissions_attachments_feed_and_log():
    from adapters.web_api import Api

    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            api = Api(ms)
            c1 = _card(fx, "S", "源旧卡", actor="carol", owner="carol")
            c2 = _card(fx, "S", "HTTP 转移", actor="carol", owner="carol",
                       tags=("ui",), description="引用 #1")
            _card(fx, "T", "T 已有", actor="carol", owner="carol")
            metas = _attach(fx, c2.id, "S", "carol", [
                {"name": "http.png", "mime": "image/png", "data": PNG}])
            fx.board.comment(c2.id, "HTTP 附件评论", actor="carol",
                             attachments=metas, project="S")

            # 用真实登录会话（Cookie）走 HTTP：carol 登录
            st, body, _ct, hdr = api.post("/api/auth/login", {"name": "carol"})
            assert st == 200, body
            cookie = {"Cookie": hdr["Set-Cookie"].split(";")[0]}
            # 转移前 GET 详情：transfer.can_transfer True，targets 里有 T
            st, body = api.handle("/api/item?id=%23" + c2.id.lstrip("#") + "&project=S",
                                  headers=cookie)
            assert st == 200, body
            d = json.loads(body.decode("utf-8"))
            assert d["transfer"]["can_transfer"] is True
            assert any(t["code"] == "T" for t in d["transfer"]["targets"])

            # POST 转移（不带 actor，身份来自 Cookie 会话）
            st, body = api.post("/api/item/transfer",
                                {"id": c2.id, "project": "S", "target": "T"},
                                headers=cookie)
            assert st == 200, body
            r = json.loads(body.decode("utf-8"))
            assert r["target_id"] == "#2" and r["already_moved"] is False

            # 源详情：只读历史 + moved_to 跳转信息；目标详情：moved_from / origin / 新附件
            st, body = api.handle("/api/item?id=%232&project=S", headers=cookie)
            sd = json.loads(body.decode("utf-8"))
            assert sd["moved_to_project"] == "T" and sd["moved_to_id"] == "#2"
            assert sd["transfer"]["moved_to"]["name"] == "Target"
            assert sd["transfer"]["can_transfer"] is False
            st, body = api.handle("/api/item?id=%232&project=T", headers=cookie)
            td = json.loads(body.decode("utf-8"))
            assert td["moved_from_project"] == "S" and td["moved_from_id"] == "#2"
            assert td["transfer"]["reference_project"] == "S"
            copied = [e for e in td["events"] if e.get("origin_project") == "S"]
            assert len(copied) == 2 and all(e["origin_item_id"] == "#2" for e in copied)
            target_att = td["attachments"][0]
            assert "/api/file?p=T&" in target_att["url"]
            # 编号 #2 现在在 S、T 两仓都存在：不带 project 的旧式调用必须报歧义，不能指到错卡
            st, body = api.handle("/api/item?id=%232", headers=cookie)
            assert st == 400 and "多个项目" in json.loads(body)["error"], body

            # 源卡 HTTP 写入口被只读拒绝；目标卡可写
            st, body = api.post("/api/item/comment",
                                {"id": "#2", "project": "S", "text": "不行"},
                                headers=cookie)
            assert st == 400 and "只读历史" in json.loads(body)["error"]
            st, body = api.post("/api/item/update",
                                {"id": "#2", "project": "T", "priority": "P1"},
                                headers=cookie)
            assert st == 200 and json.loads(body)["priority"] == "P1"

            # 附件字节 / 权限：旧链接 p=S 仍是源卡旧附件；新链接 p=T 是目标新附件
            old_url = metas[0]["url"]
            new_url = target_att["url"]
            st, data, _ct, _hdr = api.handle(
                old_url + "&actor=carol", headers={"X-BT-Actor": "carol"})
            assert st == 200 and data == PNG
            st, data, _ct, _hdr = api.handle(
                new_url + "&actor=carol", headers={"X-BT-Actor": "carol"})
            assert st == 200 and data == PNG
            # frank 只有 T 权限：读不到源仓库旧链接 403，读得到目标新链接 200
            st, _body = api.handle(old_url + "&actor=frank",
                                   headers={"X-BT-Actor": "frank"})
            assert st == 403
            st, data, _ct, _hdr = api.handle(new_url + "&actor=frank",
                                             headers={"X-BT-Actor": "frank"})
            assert st == 200 and data == PNG
            # Hera 只有 S 权限：旧链接 200，目标新链接 403
            st, data, _ct, _hdr = api.handle(old_url + "&actor=Hera",
                                             headers={"X-BT-Actor": "Hera"})
            assert st == 200 and data == PNG
            st, _body = api.handle(new_url + "&actor=Hera",
                                   headers={"X-BT-Actor": "Hera"})
            assert st == 403

            # HTTP 权限 / 错误：非源成员 403；不兼容 400 且源卡不动
            st, body = api.post("/api/item/transfer",
                                {"id": "#1", "project": "S", "target": "T",
                                 "actor": "frank"})
            assert st == 403, body
            bad = _card(fx, "S", "不兼容 HTTP", actor="bob", owner="Hera")  # S (max)
            snap = _snapshot(fx, bad.id, "S")
            st, body = api.post("/api/item/transfer",
                                {"id": bad.id, "project": "S", "target": "T",
                                 "actor": "alice"})
            assert st == 400 and "目标仓库没有负责人" in json.loads(body)["error"]
            assert _snapshot(fx, bad.id, "S") == snap

            # feed 不重复灌复制历史；未读也不把复制评论算新未读
            st, body = api.handle("/api/feed?since=", headers=cookie)
            feed = json.loads(body.decode("utf-8"))
            t2 = [e for e in feed if e.get("project") == "T" and e.get("item") == "#2"]
            assert sorted(e["kind"] for e in t2) == ["changed", "transfer"], t2
            # dave 登录后看未读：T#2 的复制历史不算未读
            st, body, _ct, hdr_d = api.post("/api/auth/login", {"name": "dave"})
            assert st == 200
            cookie_d = {"Cookie": hdr_d["Set-Cookie"].split(";")[0]}
            st, body = api.handle("/api/unread", headers=cookie_d)
            unread = json.loads(body.decode("utf-8"))
            t2_unread = [u for u in unread
                         if u.get("project") == "T" and u.get("id") == "#2"]
            assert all(u.get("kind") == "changed" for u in t2_unread), t2_unread
            assert not [u for u in t2_unread if u.get("kind") == "comment"],                 "复制来的历史评论不能算新未读"

            # 管理员操作日志：item.transfer（系统管理员 alice 可看）
            st, body = api.handle("/api/admin_log", headers={"X-BT-Actor": "alice"})
            assert st == 200, body
            logs = [x for x in json.loads(body.decode("utf-8"))
                    if x.get("action") == "item.transfer"]
            assert len(logs) == 1
            assert logs[0]["actor"] == "carol" and logs[0]["project"] == "S"
            assert logs[0]["changes"]["target_id"] == "#2"
            # 仓库管理员也能看本仓日志；普通成员 403
            st, body = api.handle("/api/admin_log", headers=cookie)
            assert st == 403
        finally:
            _close(ms)


# ---------- 10. CLI 实际入口 ----------
def _cli(argv, stdin_text=None):
    from adapters import cli
    out, err = io.StringIO(), io.StringIO()
    old_stdin = sys.stdin
    if stdin_text is not None:
        sys.stdin = io.StringIO(stdin_text)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = cli.main(argv)
            except SystemExit as e:
                rc = int(e.code or 0)
    finally:
        sys.stdin = old_stdin
    return rc, out.getvalue(), err.getvalue()


def test_cli_transfer_show_ls_idempotent_and_errors():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            c1 = _card(fx, "S", "CLI 旧卡", actor="carol", owner="carol")
            c2 = _card(fx, "S", "CLI 要转", actor="carol", owner="carol",
                       tags=("ui",), description="CLI 描述 #1")
            _card(fx, "T", "T 已有", actor="carol", owner="carol")
            metas = _attach(fx, c2.id, "S", "carol", [
                {"name": "cli.txt", "mime": "text/plain", "data": TXT}])
            fx.board.comment(c2.id, "CLI 评论", actor="carol",
                             attachments=metas, project="S")

            rc, out, err = _cli(["--as", "carol", "--json", "transfer", "2", "-p", "S",
                                 "--to", "T"])
            assert rc == 0, (rc, out, err)
            r = json.loads(out)
            assert r["source"] == {"project": "S", "id": "#2"}
            assert r["target"] == {"project": "T", "id": "#2", "name": "Target"}
            assert r["attachments"] == 1 and r["already_moved"] is False

            # show --json：源卡 moved_to / transfer / 原事件；目标卡 moved_from / origin
            rc, out, err = _cli(["--as", "carol", "--json", "show", "2", "-p", "S"])
            assert rc == 0, err
            sd = json.loads(out)
            assert sd["moved_to_project"] == "T" and sd["moved_to_id"] == "#2"
            assert sd["transfer"]["moved_to"]["project"] == "T"
            assert len(sd["attachments"]) == 1
            assert any(e["kind"] == "transfer" for e in sd["events"])
            rc, out, err = _cli(["--as", "carol", "--json", "show", "2", "-p", "T"])
            assert rc == 0, err
            td = json.loads(out)
            assert td["moved_from_project"] == "S" and td["moved_from_id"] == "#2"
            assert td["transfer"]["reference_project"] == "S"
            assert td["attachments"][0]["url"].startswith("/api/file?p=T&")
            assert [e["kind"] for e in td["events"]].count("transfer") == 1
            assert all(e.get("origin_project") == "S" for e in td["events"][:-1])
            # 同一编号 #2 在两个仓库都存在：不带 -p 的旧式调用必须报歧义
            rc, out, err = _cli(["--as", "carol", "show", "2"])
            assert rc != 0 and "多个项目" in err, (rc, out, err)

            # 文本入口：ls 标题带已转至 / 来自；show 有明确跳转说明
            rc, out, err = _cli(["--as", "carol", "ls", "-p", "S"])
            assert rc == 0 and "已转至 T#2" in out, (out, err)
            rc, out, err = _cli(["--as", "carol", "ls", "-p", "T"])
            assert rc == 0 and "来自 S#2" in out, (out, err)
            rc, out, err = _cli(["--as", "carol", "show", "2", "-p", "S"])
            assert rc == 0 and "已正式转移到：T#2" in out, out
            rc, out, err = _cli(["--as", "carol", "show", "2", "-p", "T"])
            assert rc == 0 and "来自：S#2" in out, out

            # 同一操作者重复转移：CLI 幂等提示，rc=0
            rc, out, err = _cli(["--as", "carol", "transfer", "2", "-p", "S",
                                 "--to", "T"])
            assert rc == 0 and "幂等" in out, (rc, out, err)

            # 源卡只读：CLI comment 被拒
            rc, out, err = _cli(["--as", "carol", "comment", "2", "再评论", "-p", "S"])
            assert rc != 0 and "只读历史" in err, (rc, out, err)
            # 普通操作者非最大号被拒
            rc, out, err = _cli(["--as", "carol", "transfer", "1", "-p", "S",
                                 "--to", "T"])
            assert rc == 2 and "最大编号" in err, (rc, out, err)
            # 目标不兼容：明确报错且源卡不动
            bad = _card(fx, "S", "CLI 不兼容", actor="carol", owner="Hera")
            rc, out, err = _cli(["--as", "alice", "transfer", bad.id, "-p", "S",
                                 "--to", "T"])
            assert rc == 1 and "目标仓库没有负责人" in err, (rc, out, err)
            assert ms.get(bad.id, "S").moved_to_project == ""
        finally:
            _close(ms)


# ---------- 11. 旧库迁移：补列 / 建 transfers 表后旧数据保留且可转移 ----------
def _downgrade_project_db(db: str) -> None:
    """真正保留旧数据地把两张表退回到无 列的旧形状。"""
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    try:
        items = [dict(r) for r in c.execute("SELECT * FROM items ORDER BY seq")]
        events = [dict(r) for r in c.execute(
            "SELECT rowid_, item_id, at, kind, actor, payload FROM events ORDER BY rowid_")]
        c.executescript("""
DROP TRIGGER IF EXISTS ev_no_update;
DROP TRIGGER IF EXISTS ev_no_delete;
DROP TABLE IF EXISTS transfers;
DROP TABLE items;
DROP TABLE events;
CREATE TABLE items (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
    author TEXT DEFAULT '', description TEXT DEFAULT '', status TEXT NOT NULL,
    severity TEXT DEFAULT '', priority TEXT DEFAULT '', area TEXT DEFAULT '',
    env TEXT DEFAULT '', repro TEXT DEFAULT '', expected TEXT DEFAULT '',
    actual TEXT DEFAULT '', owner TEXT DEFAULT '', due TEXT DEFAULT '',
    tags TEXT DEFAULT '[]', links TEXT DEFAULT '[]', seq INTEGER NOT NULL,
    created_at TEXT DEFAULT '', updated_at TEXT DEFAULT '', closed_at TEXT DEFAULT ''
);
CREATE INDEX idx_items_project ON items(project, status);
CREATE INDEX idx_items_updated ON items(updated_at);
CREATE TABLE events (
    rowid_ INTEGER PRIMARY KEY AUTOINCREMENT, item_id TEXT NOT NULL,
    at TEXT NOT NULL, kind TEXT NOT NULL, actor TEXT DEFAULT 'user',
    payload TEXT DEFAULT '{}'
);
CREATE INDEX idx_events_item ON events(item_id);
CREATE INDEX idx_events_at ON events(at);
""")
        item_keys = ("id", "project", "kind", "title", "author", "description",
                     "status", "severity", "priority", "area", "env", "repro",
                     "expected", "actual", "owner", "due", "tags", "links", "seq",
                     "created_at", "updated_at", "closed_at")
        for it in items:
            c.execute("INSERT INTO items (%s) VALUES (%s)" % (
                ",".join(item_keys), ",".join("?" * len(item_keys))),
                tuple(it[k] for k in item_keys))
        for ev in events:
            c.execute("INSERT INTO events (rowid_, item_id, at, kind, actor, payload)"
                      " VALUES (?,?,?,?,?,?)",
                      (ev["rowid_"], ev["item_id"], ev["at"], ev["kind"],
                       ev["actor"], ev["payload"]))
        c.commit()
    finally:
        c.close()


def test_legacy_db_migrates_new_columns_and_transfer_still_works():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            c1 = _card(fx, "S", "旧库保留卡", actor="carol", owner="carol",
                       description="旧描述")
            metas = _attach(fx, c1.id, "S", "carol", [
                {"name": "legacy.txt", "mime": "text/plain", "data": TXT}])
            fx.board.comment(c1.id, "旧库评论", actor="carol",
                             attachments=metas, project="S")
            s_db = ms._store("S").path
            t_db = ms._store("T").path
            _close(ms)
            _downgrade_project_db(s_db)
            _downgrade_project_db(t_db)
            # 确认确实退回旧形状
            con = sqlite3.connect(s_db)
            cols = {r[1] for r in con.execute("PRAGMA table_info(items)")}
            ecols = {r[1] for r in con.execute("PRAGMA table_info(events)")}
            has_tr = con.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                                 " AND name='transfers'").fetchone()
            con.close()
            assert "moved_to_project" not in cols and "origin_project" not in ecols
            assert not has_tr

            # 重新打开：自动补列 / 建 transfers，旧字段 / 事件 / 附件保留
            from adapters.multi_store import MultiStore
            from adapters.workspaces import Workspaces
            ms2 = MultiStore(Workspaces())
            try:
                s_old = ms2.get(c1.id, "S")
                assert s_old.title == "旧库保留卡" and s_old.description == "旧描述"
                assert s_old.moved_to_project == ""
                evs = ms2.events(c1.id, "S")
                assert [e.kind for e in evs] == ["created", "comment"]
                assert evs[1].payload["attachments"][0]["name"] == "legacy.txt"
                assert ms2.list_attachments(c1.id, "S")[0]["name"] == "legacy.txt"
                con = sqlite3.connect(s_db)
                cols = {r[1] for r in con.execute("PRAGMA table_info(items)")}
                ecols = {r[1] for r in con.execute("PRAGMA table_info(events)")}
                has_tr = con.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                                     " AND name='transfers'").fetchone()
                con.close()
                for col in ("moved_from_project", "moved_from_id", "moved_to_project",
                            "moved_to_id", "moved_at", "moved_by"):
                    assert col in cols, col
                assert {"origin_project", "origin_item_id"} <= ecols
                assert has_tr
                # 新列同样受「事件只追加」触发器保护
                con = sqlite3.connect(s_db)
                try:
                    try:
                        con.execute("UPDATE events SET origin_project='X' WHERE item_id=?",
                                    (c1.id,))
                        con.commit()
                        raise AssertionError("origin_project 居然能改")
                    except sqlite3.Error as e:
                        assert "只追加" in str(e), e
                finally:
                    con.close()

                # 迁移后的旧库直接可转移
                r = ms2.transfer_item(c1.id, "T", project="S", actor="carol")
                assert r["target_id"] == "#1" and r["attachments"] == 1
                assert ms2.get(c1.id, "S").moved_to_project == "T"
                assert ms2.get("#1", "T").moved_from_project == "S"
                atts = ms2.list_attachments("#1", "T")
                data, _ct, _name = ms2.read_attachment("T", atts[0]["id"])
                assert data == TXT
            finally:
                _close(ms2)
        finally:
            _close(ms)


# ---------- 11b. 预检不落暂存 + 源卡准备期间变化冲突 ----------
def test_transfer_preflight_does_not_stage_and_source_change_conflict():
    import adapters.multi_store as xmod
    from core.projects import permissions as perm_rules

    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        orig_stage = xmod._xfer_stage_attachments
        try:
            # 先建不兼容卡，再建要转移的 c
            bad = _card(fx, "S", "不兼容不进暂存", actor="bob", owner="Hera")
            c = _card(fx, "S", "准备期间会变", actor="carol", owner="carol")
            metas = _attach(fx, c.id, "S", "carol", [
                {"name": "pre.png", "mime": "image/png", "data": PNG}])
            fx.board.comment(c.id, "预检附件", actor="carol", attachments=metas, project="S")
            called = []

            def spy(*a, **kw):
                called.append(1)
                return orig_stage(*a, **kw)

            xmod._xfer_stage_attachments = spy
            # 无权限（frank 仅 T 成员）在预检就被拦住，不会进入 staging
            _expect(perm_rules.AccessDenied, ms.transfer_item, c.id, "T",
                    project="S", actor="frank", needle="源仓库")
            assert called == [], "授权失败不应先把源附件复制到目标暂存"
            # 不兼容同样在预检拦住，不进入 staging
            _expect(ValueError, ms.transfer_item, bad.id, "T",
                    project="S", actor="alice", needle="目标仓库没有负责人")
            assert called == [], "兼容性失败不应先把源附件复制到目标暂存"

            # 模拟 staging 期间源卡被改：事务内指纹发现并拒绝，不写任何一边
            def mutate(*a, **kw):
                st = orig_stage(*a, **kw)
                fx.board.update(c.id, actor="carol", project="S",
                                title="准备期间被改名")
                return st

            xmod._xfer_stage_attachments = mutate
            _expect(ValueError, ms.transfer_item, c.id, "T",
                    project="S", actor="carol", needle="准备期间发生了变化")
            # 源卡保留了外力改动、但没有被转移；目标没新卡；暂存清掉
            now_src = ms.get(c.id, "S")
            assert now_src.title == "准备期间被改名"
            assert now_src.moved_to_project == ""
            assert not [e for e in ms.events(c.id, "S") if e.kind == "transfer"]
            assert fx.board.board(project="T", include_closed=True,
                                  statuses=["new", "in_progress", "blocked",
                                            "closed", "spark"]) == []
            dst_base = os.path.dirname(os.path.abspath(ms._store("T").path))
            assert not os.path.exists(os.path.join(dst_base, ".bt_transfer_staging"))
            # 恢复后重试：按最新源卡内容成功转移
            xmod._xfer_stage_attachments = orig_stage
            r = ms.transfer_item(c.id, "T", project="S", actor="carol")
            assert r["target_id"] == "#1" and r["already_moved"] is False
            assert ms.get("#1", "T").title == "准备期间被改名"
        finally:
            xmod._xfer_stage_attachments = orig_stage
            _close(ms)


# ---------- 11c. 落位后失败清理（finalized 路径）+ 锁冲突重试 ----------
def test_transfer_post_finalize_failure_cleanup_and_lock_retry():
    with isolated_env(data_dir=True, repo_root=True):
        fx = _make_fixture()
        ms = fx.ms
        try:
            c = _card(fx, "S", "落位后失败", actor="carol", owner="carol")
            metas = _attach(fx, c.id, "S", "carol", [
                {"name": "post.txt", "mime": "text/plain", "data": TXT}])
            fx.board.comment(c.id, "post", actor="carol", attachments=metas, project="S")
            snap = _snapshot(fx, c.id, "S")
            dst_base = os.path.dirname(os.path.abspath(ms._store("T").path))
            orig_result = ms._transfer_ref_result

            def boom_result(*a, **kw):
                raise RuntimeError("simulated post-finalize failure")

            ms._transfer_ref_result = boom_result
            try:
                _expect(RuntimeError, ms.transfer_item, c.id, "T",
                        project="S", actor="carol", needle="post-finalize")
            finally:
                ms._transfer_ref_result = orig_result
            # 附件目录已 rename 落位后抛错 → 双库回滚 + 本次落位目录被清掉
            assert _snapshot(fx, c.id, "S") == snap
            assert fx.board.board(project="T", include_closed=True,
                                  statuses=["new", "in_progress", "blocked",
                                            "closed", "spark"]) == []
            assert not os.path.exists(os.path.join(dst_base, "attachments", "1"))
            assert not os.path.exists(os.path.join(dst_base, ".bt_transfer_staging"))
            assert _transfer_logs(fx) == []

            # 锁冲突先来自「落位后 _transfer_ref_result」→ 事务回滚 + 清理落位目录 +
            # 重试自动重新暂存附件，最终仍然成功且只有一张目标卡
            c2 = _card(fx, "S", "落位后锁重试", actor="carol", owner="carol")   # S#2
            m2 = _attach(fx, c2.id, "S", "carol", [
                {"name": "retry.png", "mime": "image/png", "data": PNG}])
            fx.board.comment(c2.id, "retry", actor="carol", attachments=m2, project="S")
            locked_once = [0]

            def flaky_result(*a, **kw):
                if not locked_once[0]:
                    locked_once[0] += 1
                    raise sqlite3.OperationalError("database is locked")
                return orig_result(*a, **kw)

            ms._transfer_ref_result = flaky_result
            try:
                r2 = ms.transfer_item(c2.id, "T", project="S", actor="carol")
            finally:
                ms._transfer_ref_result = orig_result
            assert r2["target_id"] == "#1" and r2["already_moved"] is False
            assert locked_once[0] == 1
            assert len(_target_cards(fx, "落位后锁重试")) == 1
            assert len(ms.list_attachments("#1", "T")) == 1
            data, _ct, _name = ms.read_attachment(
                "T", ms.list_attachments("#1", "T")[0]["id"])
            assert data == PNG
            assert not os.path.exists(os.path.join(dst_base, ".bt_transfer_staging"))
            assert not os.path.exists(
                os.path.join(dst_base, "attachments", "1", ".bt-transfer.json"))
            assert ms.get(c2.id, "S").moved_to_id == "#1"
            assert len(_transfer_logs(fx)) == 1

            # 锁冲突（database is locked）：自动重试成功，不重复转移
            c3 = _card(fx, "S", "落位后失败", actor="carol", owner="carol")      # S
            m3 = _attach(fx, c3.id, "S", "carol", [
                {"name": "post.txt", "mime": "text/plain", "data": TXT}])
            fx.board.comment(c3.id, "post", actor="carol", attachments=m3, project="S")
            orig_txn = ms._transfer_txn_once
            calls = [0]

            def flaky_txn(**kw):
                calls[0] += 1
                if calls[0] == 1:
                    raise sqlite3.OperationalError("database is locked")
                return orig_txn(**kw)

            ms._transfer_txn_once = flaky_txn
            try:
                r = ms.transfer_item(c3.id, "T", project="S", actor="carol")
            finally:
                ms._transfer_txn_once = orig_txn
            assert r["target_id"] == "#2" and r["already_moved"] is False
            assert calls[0] == 2, "锁冲突应触发一次重试后成功"
            assert len(_target_cards(fx, "落位后失败")) == 1
            assert len(ms.list_attachments("#2", "T")) == 1
            assert not os.path.exists(os.path.join(dst_base, ".bt_transfer_staging"))
            assert not os.path.exists(
                os.path.join(dst_base, "attachments", "2", ".bt-transfer.json"))
        finally:
            _close(ms)


# ---------- 12. UI：接线 / 样式 / 三语 / node 实测 refText ----------
def test_ui_transfer_wiring_and_ref_text():
    src = io.open(APP_JS, encoding="utf-8").read()
    css = io.open(STYLE_CSS, encoding="utf-8").read()
    table = json.load(io.open(I18N_JSON, encoding="utf-8"))
    for needle in ("/api/item/transfer", "openTransfer", "openMovedTarget",
                   "moved-banner", "origin-tag", "movedtag", "openMovedTarget()"):
        assert needle in src, "app.js 缺转移 UI 接线：%s" % needle
    assert '"item.transfer": "log.act.item.transfer"' in src
    assert '"item.transfer"' in src and "transfer.action" in src
    # 源卡只读：源卡详情不渲染评论输入框 / 编辑表单
    assert "movedOut" in src and "transfer.readonlyHint" in src
    # 目标卡：来源横幅 + 相对引用解析提示 + 时间线 origin 标签
    assert "transfer.movedFrom" in src and "transfer.originNote" in src
    assert "transfer.originTag" in src and "reference_project" not in src  # 项目名放服务端
    # 样式类齐全
    for cls in (".moved-banner", ".origin-tag", ".movedtag", ".mv-btn"):
        assert cls in css, "style.css 缺转移样式：%s" % cls
    # 三语键齐全、占位符一致（i18n.json 顶层三语）
    keys = [k for k in table["zh-CN"] if k.startswith("transfer.") or
            k in ("row.movedTo", "row.movedFrom", "log.act.item.transfer")]
    assert len(keys) >= 18, keys
    for k in keys:
        for loc in ("zh-CN", "zh-TW", "en"):
            assert k in table[loc] and str(table[loc][k]).strip(), (loc, k)
        ph = lambda v: sorted(re.findall(r"\{(\w+)\}", v))
        assert ph(table["zh-CN"][k]) == ph(table["zh-TW"][k]) == ph(table["en"][k]), k
        for loc in ("zh-CN", "zh-TW", "en"):
            assert not any(ch in table[loc][k] for ch in '<>&"'), (loc, k)

    # 从 app.js 抠出 refText 交给 node 实测
    node = shutil.which("node")
    if node:
        m = re.search(r"function refText\([^)]*\)\s*\{.*?\n\}\n", src, re.S)
        assert m, "app.js 里找不到 refText"
        script = (m.group(0) +
                  "\nconsole.log(JSON.stringify(["
                  "refText({project:'T',id:'#2',name:'Target'},'T'),"
                  "refText({project:'S',id:'#2'},null),"
                  "refText(null,'S')]));\n")
        r = subprocess.run([node, "-"], input=script, capture_output=True,
                           text=True, encoding="utf-8", timeout=30)
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout) == ["Target#2", "S#2", ""]
    else:
        print("（没装 node，refText 实测跳过）")


TESTS = [
    test_core_transfer_rules,
    test_transfer_preserves_source_and_copies_history_attachments,
    test_transfer_authorization_boundaries,
    test_transfer_incompatible_owner_kind_tag_keeps_source_intact,
    test_transfer_idempotent_retry_and_repeat_rejected,
    test_transfer_failure_staging_and_finalize_rollback_then_retry,
    test_transfer_crash_after_rename_recovers_orphan_dir,
    test_transfer_concurrency_target_numbering_and_same_source_once,
    test_http_transfer_permissions_attachments_feed_and_log,
    test_cli_transfer_show_ls_idempotent_and_errors,
    test_legacy_db_migrates_new_columns_and_transfer_still_works,
    test_transfer_preflight_does_not_stage_and_source_change_conflict,
    test_transfer_post_finalize_failure_cleanup_and_lock_retry,
    test_ui_transfer_wiring_and_ref_text,
]


if __name__ == "__main__":
    for fn in TESTS:
        fn()
        print("✓ " + fn.__name__)
    print("全部通过：%d 条" % len(TESTS))
