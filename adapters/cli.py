# -*- coding: utf-8 -*-
"""☆外部：命令行。人跟 AI Agent 共用同一个入口。

给 agent 的用法：
 bt --json feed --since 2026-12-01T00:00 # 读增量事件流
 bt --json show 12 # 读一条（含时间线 + 附件）
 bt comment 12 "改好了" --image shot.png # 写一条更新（可带图/附件）
 bt --as Scout comment 12 "..." # 记名，时间线上看得出来谁写的
编号写法：`12` / `#12` / `BT-12` 等价（bash 里 `#` 是注释符，所以直接写 12 最省事）。
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import unicodedata

from adapters import auth as auth_mod
from adapters import clock, runtime
from adapters import data_dir as data_dir_mod
from adapters.sqlite_repo import data_dir
from core import __version__
from core.items import DEFAULT_KIND, LABELS, STATUSES
from adapters import read_state as rs
from core.items.model import norm_item_id
from core.items.use_case import ItemBoard
from core.projects import catalog as catalog_rules
from core.projects import members as member_rules
from core.projects import permissions as perm_rules
from core.projects.use_case import ProjectBook
from core.reports.use_case import Reporter

# purge 的备份根目录：跟着数据目录走（默认 %LOCALAPPDATA%\BugTavern\BugTavern_System\_purge_backup），
# 不写死盘符 —— 换台电脑/换用户名照样能用（见体检【可移植性】判据）。
# 改成函数，数据目录自定义 / 恢复后取当前生效位置。
def _backup_root() -> str:
    return os.path.join(data_dir(), "_purge_backup")


# 不在模块导入时调用 _backup_root/ensure_data_dir——导入期建目录在数据目录路径
# 失效时会连 `main.py --help` 都起不来；真正 purge 时再按当前数据目录现算。
_ACTOR = {"value": None}
_AUTH = {"verified": False}


def _read_secret(prompt: str) -> str:
    """交互读取密码（TTY 用 getpass；非 TTY 从 stdin 读一行）。绝不从命令行参数 / 环境变量取密码。"""
    if sys.stdin is None:
        return ""
    try:
        if sys.stdin.isatty():
            import getpass
            return getpass.getpass(prompt)
    except Exception:                          # noqa: BLE001
        pass
    try:
        line = sys.stdin.readline()
    except Exception:                          # noqa: BLE001
        return ""
    return str(line or "").rstrip("\r\n")


def _cli_authenticate(actor: str) -> bool:
    """CLI 身份校验。受保护账户必须输入密码验证；AI / 无密码用户照旧。"""
    from adapters.user_settings import UserSettings
    us = UserSettings()
    prefs = us.load()
    me = str(prefs.get("user_name") or "")
    pool = member_rules.normalize_pool(prefs.get("members"), me)
    if member_rules.find_user(pool, actor) is None:
        raise perm_rules.AccessDenied(
            "「%s」不在用户池里（请先登录 / 用用户池里的成员名）" % actor)
    if perm_rules.is_agent(pool, actor):
        return False
    rec = us.password_get(actor)
    if not rec:
        return False
    pw = _read_secret("输入「%s」的登录密码：" % actor)
    if not pw or not auth_mod.verify_password(pw, rec):
        raise perm_rules.LoginRequired(
            "「%s」已设置登录密码，需要密码验证（未通过）" % actor)
    _AUTH["verified"] = True
    return True


# ---------- 显示宽度（中文占两格） ----------
def w(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in str(s))


def pad(s: str, n: int) -> str:
    s = str(s)
    return s + " " * max(0, n - w(s))


def cut(s: str, n: int) -> str:
    s = str(s)
    if w(s) <= n:
        return s
    out = ""
    for c in s:
        if w(out + c) > n - 1:
            break
        out += c
    return out + "…"


def table(rows: list[list[str]], head: list[str], widths: list[int]) -> str:
    lines = ["  ".join(pad(h, x) for h, x in zip(head, widths)).rstrip(),
             "  ".join("─" * x for x in widths)]
    for r in rows:
        lines.append("  ".join(pad(cut(c, x), x) for c, x in zip(r, widths)).rstrip())
    return "\n".join(lines)


def out_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


# ---------- 上下文 ----------
def _ctx():
    from adapters.multi_store import MultiStore
    store = MultiStore()
    actor = _ACTOR.get("value")
    if actor is None:
        actor = _resolve_actor(None)
    if actor:
        store.set_actor(actor)
        pool, _me, _admin = store._pool_and_admin()
        if perm_rules.actor_kind(pool, actor) is None:
            raise perm_rules.AccessDenied("「%s」不在用户池里（请先登录 / 用用户池里的成员名）" % actor)
    return store, ItemBoard(store, clock.now), ProjectBook(store, clock.now)


def _resolve_actor(a) -> str:
    """CLI 身份：--as / BT_ACTOR → 本机记住的登录用户（user_name）。"""
    explicit = (getattr(a, "as_", "") or os.environ.get("BT_ACTOR") or "").strip()
    if explicit:
        return explicit
    from adapters.user_settings import UserSettings
    # 旧 JSON / system.db 损坏要让调用方明确看到损坏原因，
    # 不能吞成空身份而误报「请先登录」（--as 显式身份走同一套后续打开校验）。
    return str(UserSettings().load().get("user_name") or "").strip()


def _actor(a) -> str:
    got = _resolve_actor(a)
    if not got:
        raise perm_rules.LoginRequired("请先选择用户名登录（设置里的用户名，或 --as 成员名）")
    return got


def _ledger_template() -> str:
    """设置里保存的 AGENTS.md 注入模板；空 = 内置默认。"""
    from adapters.user_settings import UserSettings
    try:
        return UserSettings().load().get("ledger_template") or ""
    except Exception:                          # noqa: BLE001
        return ""


def _ledger_owner() -> str:
    """注入模板里的汇报对象：设置里保存的用户名；空 = 模板用「用户的名字」占位。"""
    from adapters.user_settings import UserSettings
    try:
        return UserSettings().load().get("user_name") or ""
    except Exception:                          # noqa: BLE001
        return ""


def _ledger_locale() -> str:
    """注入块按设置里的界面语言渲染（CLI 自己的提示仍是中文）。"""
    from adapters.user_settings import UserSettings
    try:
        return UserSettings().load().get("locale") or "zh-CN"
    except Exception:                          # noqa: BLE001
        return "zh-CN"


def _guard_agent_tags(store, actor: str) -> bool:
    """Agent 只在新建卡片时选 / 建标签，不改已有卡片的标签（看用户池里的类型）。"""
    pool, _me, _admin = store._pool_and_admin()
    if perm_rules.is_agent(pool, actor):
        print("✗ AI Agent 不能修改已有卡片的标签（只在新建卡片时选择或创建标签）",
              file=sys.stderr)
        return False
    return True


def _default_project(pb: ProjectBook, a) -> str:
    """没给 -p 时：环境变量 BT_PROJECT → 只有一个项目就用它 → 否则报错列清单。"""
    if getattr(a, "project", ""):
        return a.project
    ps = pb.list()
    if len(ps) == 1:
        return ps[0].name
    raise ValueError("缺 --project（项目名或别名）；现有：%s"
                     % ("、".join(p.name for p in ps) or "还没有项目，先 bt project add \"名字\""))


def _fmt_size(n: int) -> str:
    n = int(n or 0)
    for unit in ("B", "KB", "MB"):
        if n < 1024 or unit == "MB":
            return ("%d%s" % (n, unit)) if unit == "B" else ("%.1f%s" % (n, unit))
        n /= 1024.0
    return "%dB" % n


# ---------- add / ls / show ----------
def cmd_add(a) -> int:
    store, board, pb = _ctx()
    project = _default_project(pb, a)
    existing = store.ws_row(project)
    if existing:
        store._require_member(existing["code"], _actor(a))
    p = pb.ensure(project)
    kind = (a.kind or DEFAULT_KIND).strip()
    names = [t["name"] for t in store.list_types(p.code)]
    spark = bool(getattr(a, "spark", False))
    if not spark and names and kind not in names:
        print("✗ 项目「%s」没有卡片类型「%s」；现有：%s（先 bt type add）"
              % (p.name, kind, "、".join(names)), file=sys.stderr)
        return 2
    actor = _actor(a)
    owner = (a.owner or "").strip()
    if not owner and not spark:
        # 非 Spark 卡片必须有指派对象 —— 没给 --owner 就默认当前用户。
        # 默认对象不是本仓成员（例如非成员系统管理员）时回退到仓库管理员 / 首个成员。
        preferred = _ledger_owner() or actor
        if hasattr(store, "default_owner"):
            owner = store.default_owner(p.code, preferred=preferred, actor=actor)
        else:
            owner = preferred
    # 指派对象必须是本仓库成员；先校验再建新标签，拒绝时不留下部分写入
    owner = board.check_new_owner(p.code, owner, spark=spark)
    tags = tuple(a.tag or ())
    if tags and not spark:
        # 建卡时用到还没建档的新标签，必须带描述一起建档（--tag-desc 名字=描述）
        descs = {}
        for pair in (getattr(a, "tag_desc", None) or ()):
            if "=" not in pair:
                print("--tag-desc 要写 名字=描述：%s" % pair, file=sys.stderr)
                return 2
            k, v = pair.split("=", 1)
            descs[k.strip()] = v
        tags = store.prepare_new_card_tags(p.code, tags, descs)
    item = board.create(p.code, a.title, kind=kind, actor=actor, spark=spark,
                        priority=a.prio or "", description=a.desc,
                        owner=owner, due=a.due, tags=tags,
                        links=tuple(a.link or ()))
    if a.json:
        out_json(item.to_dict())
    else:
        print("已记下 %s  %s" % (item.id, item.title))
    return 0


def cmd_ls(a) -> int:
    store, board, pb = _ctx()
    names = store.project_names()
    items = board.board(project=a.project, kind=a.kind, statuses=a.status, owner=a.owner,
                        text=a.q, tag=a.tag, include_closed=a.all, limit=a.limit)
    public = [store.public_item_dict(i) if hasattr(store, "public_item_dict")
              else i.to_dict() for i in items]
    if a.json:
        out_json([dict(d, project_name=names.get(i.project, i.project))
                  for i, d in zip(items, public)])
        return 0
    if not items:
        print("（没有匹配的条目）")
        return 0
    rows = []
    for d in public:
        if d.get("moved_to_project"):
            title = ("【已转至 %s%s】" % (d["moved_to_project"], d["moved_to_id"])) + d["title"]
        elif d.get("moved_out") and d.get("moved_out_visible") is False:
            title = "【已转出，目标仓库当前不可见】" + d["title"]
        elif d.get("moved_from_project"):
            title = ("【来自 %s%s】" % (d["moved_from_project"], d["moved_from_id"])) + d["title"]
        elif d.get("moved_in") and d.get("moved_in_visible") is False:
            title = "【来自原仓库，来源仓库当前不可见】" + d["title"]
        else:
            title = d["title"]
        rows.append([d["id"], d.get("priority") or "—",
                     LABELS.get(d.get("status"), d.get("status")),
                     d.get("kind"), names.get(d.get("project"), d.get("project")),
                     d.get("owner") or "—", cut(title, 46)])
    print(table(rows, ["编号", "优先级", "状态", "类型", "项目", "指派给", "标题"],
                [6, 6, 8, 4, 12, 8, 46]))
    print("\n共 %d 条" % len(items))
    return 0


def cmd_show(a) -> int:
    store, board, pb = _ctx()
    iid = norm_item_id(a.id)
    item, events = board.show(iid, project=a.project or None)
    atts = store.list_attachments(iid, project=item.project)
    pname = store.project_names().get(item.project, item.project)
    d = store.public_item_dict(item) if hasattr(store, "public_item_dict") else item.to_dict()
    evs = (store.attach_reference_metadata(item, d, events)
           if hasattr(store, "attach_reference_metadata")
           else [e.to_dict() for e in events])
    if a.json:
        d["project_name"] = pname
        d["events"] = evs
        d["attachments"] = store.list_attachments(iid, project=item.project)
        if hasattr(store, "transfer_info"):
            d["transfer"] = store.transfer_info(item, project=item.project)
        out_json(d)
        return 0
    print("%s  %s" % (d["id"], d["title"]))
    print("项目 %s · %s · %s · 优先级 %s · 指派给 %s"
          % (pname, d.get("kind"), LABELS.get(d.get("status"), d.get("status")),
             d.get("priority") or "未定", d.get("owner") or "未指派"))
    if d.get("moved_to_project"):
        print("已正式转移到：%s%s（%s，%s）—— 源卡只读历史，旧号与旧附件链接永久保留"
              % (d["moved_to_project"], d["moved_to_id"], d.get("moved_at") or "—",
                 d.get("moved_by") or "—"))
    elif d.get("moved_out"):
        print("已正式转出（目标仓库当前不可见）—— 源卡只读历史，旧号与旧附件链接永久保留")
    if d.get("moved_from_project"):
        print("来自：%s%s（%s，%s）—— 原历史中的相对 #编号 仍按来源仓库解析"
              % (d["moved_from_project"], d["moved_from_id"], d.get("moved_at") or "—",
                 d.get("moved_by") or "—"))
    elif d.get("moved_in"):
        print("来自其他仓库（来源仓库当前不可见）—— 原描述 / 旧评论中的相对 #编号来自来源仓库")
    desc = d.get("description") or ""
    if not desc:                                  # 极端情况：旧库还没跑迁移
        desc = "\n\n".join("%s：\n%s" % (k, v) for k, v in
                           (("环境", d.get("env")), ("复现", d.get("repro")),
                            ("期望", d.get("expected")), ("实际", d.get("actual")))
                           if str(v or "").strip())
    if desc:
        print("描述：\n" + "\n".join("  " + ln for ln in desc.splitlines()))
    for label, val in (("截止", d.get("due")), ("标签", " ".join(d.get("tags") or [])),
                       ("链接", " ".join(d.get("links") or []))):
        if val:
            print("%s：%s" % (label, val))
    print("\n时间线：")
    for e in evs:
        payload = e.get("payload") or {}
        body = payload.get("text") or payload.get("note") or ""
        if e.get("kind") == "status":
            body = "%s → %s" % (LABELS.get(payload.get("from"), payload.get("from")),
                                LABELS.get(payload.get("to"), payload.get("to")))
            if payload.get("note"):
                body += "：" + payload["note"]
        elif e.get("kind") == "changed":
            body = "、".join("%s=%s" % (k, v) for k, v in payload.items())
        elif e.get("kind") == "created":
            body = "建立"
        elif e.get("kind") == "transfer":
            if payload.get("hidden"):
                body = ("已正式转出（目标仓库当前不可见）"
                        if payload.get("direction") == "out"
                        else "来自其他仓库（来源仓库当前不可见）")
            elif payload.get("direction") == "out":
                body = "已正式转移至 %s%s" % (payload.get("to_project") or "",
                                         payload.get("to_id") or "")
            else:
                body = "来自 %s%s" % (payload.get("from_project") or "",
                                    payload.get("from_id") or "")
        files = payload.get("attachments") or []
        print("  %s  [%s] %s %s" % (e.get("at"), e.get("actor"), e.get("kind"), body))
        for f in files:
            print("      📎 %s（%s）" % (f.get("name"), _fmt_size(f.get("size") or 0)))
    if not evs:
        print("  （没有事件）")
    if atts:
        print("\n附件 %d 个：" % len(atts))
        for f in atts:
            print("  #%s  %s  %s  %s" % (f["id"], f["name"], _fmt_size(f["size"]), f["url"]))
    return 0


# ---------- 改 ----------
def cmd_set(a) -> int:
    store, board, pb = _ctx()
    changes = {}
    for pair in a.pairs:
        if "=" not in pair:
            print("参数要 k=v：%s" % pair, file=sys.stderr)
            return 2
        k, v = pair.split("=", 1)
        k = k.strip()
        if k in ("tag", "tags"):
            if not _guard_agent_tags(store, _actor(a)):
                return 2
            changes["tags"] = tuple(x for x in v.replace(",", " ").split() if x)
        elif k in ("link", "links"):
            changes["links"] = tuple(x for x in v.replace(",", " ").split() if x)
        else:
            changes[k] = v
    project = a.project or None
    if "kind" in changes:
        item0, _ = board.show(norm_item_id(a.id), project=project)
        project = item0.project
        names = [t["name"] for t in store.list_types(project)]
        if names and changes["kind"] not in names:
            print("✗ 没有卡片类型「%s」；现有：%s" % (changes["kind"], "、".join(names)),
                  file=sys.stderr)
            return 2
    item = board.update(norm_item_id(a.id), actor=_actor(a), project=project, **changes)
    if a.json:
        out_json(item.to_dict())
    else:
        print("已更新 %s：%s" % (item.id, ", ".join("%s=%s" % (k, v) for k, v in changes.items())))
    return 0


def cmd_move(a) -> int:
    store, board, pb = _ctx()
    iid = norm_item_id(a.id)
    project = a.project or None
    old = board.show(iid, project=project)[0].status
    item = board.move(iid, a.status, actor=_actor(a), note=a.note,
                      evidence=a.evidence or (), project=project)
    if a.json:
        out_json(item.to_dict())
    else:
        print("%s  %s → %s" % (item.id, LABELS.get(old, old), LABELS.get(item.status, item.status)))
    return 0


def cmd_note(a) -> int:
    store, board, pb = _ctx()
    text = (a.text or "").strip()
    if not text:
        print("注释要有正文：bt note 12 \"文字\"（正文写在 -p 前后都行）", file=sys.stderr)
        return 2
    board.note(norm_item_id(a.id), text, actor=_actor(a), project=a.project or None)
    print("已记注释 → %s" % norm_item_id(a.id))
    return 0


def _read_files(paths) -> list[dict]:
    out = []
    for p in paths or ():
        with open(p, "rb") as f:
            data = f.read()
        out.append({"name": os.path.basename(p), "data": data,
                    "mime": mimetypes.guess_type(p)[0] or ""})
    return out


def cmd_comment(a) -> int:
    """写一条更新：文字 + 附件，并可同时改状态 / 优先级 / 类型 / 指派给 / 截止 / 标签。"""
    store, board, pb = _ctx()
    iid = norm_item_id(a.id)
    text = (a.text or "").strip()
    files = _read_files(list(a.image or ()) + list(a.file or ()))
    project = a.project or None
    changes = {}
    if a.status:
        changes["status"] = a.status
    if a.prio is not None:
        changes["priority"] = a.prio
    if a.owner is not None:
        changes["owner"] = a.owner
    if a.due is not None:
        changes["due"] = a.due
    if a.kind is not None:
        changes["kind"] = a.kind
    if a.tag is not None:
        if not _guard_agent_tags(store, _actor(a)):
            return 2
        changes["tags"] = tuple(a.tag)
    if "kind" in changes:
        item0, _ = board.show(iid, project=project)
        project = item0.project
        names = [t["name"] for t in store.list_types(project)]
        if names and changes["kind"] not in names:
            print("✗ 没有卡片类型「%s」；现有：%s" % (changes["kind"], "、".join(names)),
                  file=sys.stderr)
            return 2
    if not text and not files and not changes:
        print("更新要有文字、附件或字段改动：bt comment 12 \"改了啥\" --image shot.png",
              file=sys.stderr)
        return 2
    if "owner" in changes:
        # 先校验新指派给（含非法清空），再落附件，拒绝时避免部分写入
        board.check_owner_change(iid, project=project, owner=changes["owner"])
    actor = _actor(a)
    ts = clock.now()
    metas = (store.add_attachments(iid, files, actor=actor, at=ts, project=project)
             if files else [])
    if changes:
        ev = board.journal(iid, project=project, actor=actor, text=text,
                           attachments=metas, **changes)
    else:
        ev = board.comment(iid, text, actor=actor, attachments=metas, project=project)
    if a.json:
        out_json({"ok": True, "event": ev.to_dict(), "attachments": metas})
        return 0
    print("已记更新 → %s%s" % (iid, ("（附件 %d 个）" % len(metas)) if metas else ""))
    for m in metas:
        print("  📎 %s  %s" % (m["name"], m["url"]))
    return 0


def cmd_transfer(a) -> int:
    """跨仓库正式转移卡片：源卡保留旧号 / 历史只读，目标领新号并复制历史与附件。"""
    store, board, pb = _ctx()
    target = (getattr(a, "target", "") or getattr(a, "to", "") or "").strip()
    if not target:
        print("用法：bt transfer <编号> -p <源仓库> --to <目标仓库> [--json]", file=sys.stderr)
        return 2
    iid = norm_item_id(a.id)
    actor = _actor(a)
    res = store.transfer_item(iid, target, project=a.project or None, actor=actor)
    if a.json:
        out_json(res)
        return 0
    prefix = "（重试幂等：已转移）" if res.get("already_moved") else ""
    print("已正式转移%s：%s%s → %s%s（源卡保留旧号与只读历史；目标卡已复制历史、评论、附件）"
          % (prefix, res["source_project"], res["source_id"],
             res["target_project"], res["target_id"]))
    return 0


def cmd_close(a) -> int:
    store, board, pb = _ctx()
    board.move(norm_item_id(a.id), a.status, actor=_actor(a), note=a.note or "关闭",
               project=a.project or None)
    print("%s 已结束（%s）" % (norm_item_id(a.id), LABELS.get(a.status, a.status)))
    return 0


def cmd_read(a) -> int:
    """把某张卡标记为「已读」。--as 谁，标记就记在谁名下。"""
    store, board, pb = _ctx()
    iid = norm_item_id(a.id)
    item, _evs = board.show(iid, project=a.project or None)
    actor = _actor(a)
    ts = rs.mark_read(actor, item.project, iid, at=a.at or None)
    if a.json:
        out_json({"ok": True, "project": item.project, "id": iid, "actor": actor, "at": ts})
        return 0
    print("已读 → %s%s（%s）" % (item.project, iid, ts))
    return 0


def cmd_unread(a) -> int:
    """列出自己名下的未读更新：晚于自己读点、且非自己写的；closed 不算。"""
    store, board, pb = _ctx()
    me = _actor(a)
    project = a.project or None
    by_item = {}
    for it in board.board(project=project):
        try:
            _item, events = board.show(it.id, project=it.project)
        except (KeyError, ValueError):
            continue
        by_item["%s:%s" % (it.project, it.id)] = {
            "project": it.project, "id": it.id, "status": it.status, "title": it.title,
            "events": [e.to_dict() for e in events]}
    rows = rs.unread_events(me, by_item, limit=a.limit or 50)
    if a.json:
        out_json(rows)
        return 0
    if not rows:
        print("（%s 没有未读更新）" % me)
        return 0
    for r in rows:
        print("%s%-12s %s  %s  %s" % (r["project"], r["id"],
                                      LABELS.get(r["status"], r["status"]),
                                      r["at"].replace("T", " "), cut(r["text"], 50)))
    print("\n共 %d 条未读（`bt --as %s read <编号> -p 项目` 标记已读）" % (len(rows), me))
    return 0


def cmd_inbox(a) -> int:
    """清遗留前先看这里：列出「最后一条事件不是自己写的」的未闭卡片。

 为什么要有这个命令：清遗留时只看 description / 状态，会**漏掉用户新写的 comment**
 （卡片里没有「有新回复」标记）。inbox 把「等自己回」的卡片挑出来，一眼可见。
    """
    store, board, pb = _ctx()
    me = _actor(a)
    project = a.project or None
    items = board.board(project=project)
    rows = []
    for it in items:
        try:
            _item, events = board.show(it.id, project=it.project)
        except (KeyError, ValueError):
            continue
        if not events:
            continue
        last = events[-1]
        if (last.actor or "") == me:
            continue                          # 最后一条是自己写的 = 不用回
        p = last.payload or {}
        what = (p.get("text") or p.get("note") or "")
        if not what and last.kind == "status":
            what = "%s → %s" % (p.get("from", ""), p.get("to", ""))
        if not what and last.kind == "created":
            what = "（新建卡片）"
        rows.append({"id": it.id, "project": it.project,
                     "project_name": it.project,
                     "status": it.status, "title": it.title,
                     "at": last.at, "actor": last.actor or "", "kind": last.kind,
                     "text": what})
    if a.json:
        out_json(rows)
        return 0
    if not rows:
        print("（没有等自己回的卡片）")
        return 0
    print(table([[r["id"], r["project_name"], LABELS.get(r["status"], r["status"]),
                  r["at"].replace("T", " "), r["actor"], cut(r["text"], 46)]
                 for r in rows],
                ["编号", "项目", "状态", "最后发言", "谁", "说了什么"],
                [8, 12, 8, 18, 10, 40]))
    print("\n共 %d 张卡片有别人的新发言（清遗留先看这些）" % len(rows))
    return 0


def cmd_feed(a) -> int:
    """给 agent：某个时间点之后的所有事件（跨项目）。"""
    store, board, pb = _ctx()
    events = store.feed(a.since or "", a.limit)
    if a.json:
        out_json(events)
        return 0
    if not events:
        print("（%s 之后没有事件）" % (a.since or "有史以来"))
        return 0
    for e in events:
        body = e["payload"].get("text") or ""
        if e["kind"] == "status":
            body = "%s → %s" % (e["payload"].get("from"), e["payload"].get("to"))
        elif e["kind"] == "transfer" and e["payload"].get("hidden"):
            body = ("已正式转出（目标仓库当前不可见）"
                    if e["payload"].get("direction") == "out"
                    else "来自其他仓库（来源仓库当前不可见）")
        atts = e["payload"].get("attachments") or []
        print("%s  %-10s [%s] %s  %s %s" % (e["at"], e["item"], e["actor"], e["kind"],
                                            e["project_name"], cut(body, 60)))
        for f in atts:
            print("      📎 %s" % f.get("name"))
    print("\n共 %d 条事件" % len(events))
    return 0


def cmd_stats(a) -> int:
    store, board, pb = _ctx()
    s = board.stats(project=a.project)
    if a.json:
        out_json(s)
        return 0
    print("未闭 %d ｜ " % s["open"] + "  ".join(
        "%s %d" % (LABELS[k], s[k]) for k in STATUSES if s.get(k)))
    return 0


def cmd_report(a) -> int:
    store, board, pb = _ctx()
    if a.range:
        parts = a.range.split("..")
        start, end = parts[0], (parts[-1] or parts[0])
    else:
        start, end = clock.week_range(back=a.back)
    rep = Reporter(board.repo).week(start, end, project=a.project,
                                    as_of=min(end, clock.today()))
    if a.json:
        out = rep.to_dict()
        if hasattr(store, "public_item_dict"):
            for key, rows in (("new", rep.new), ("closed", rep.closed),
                              ("reopened", rep.reopened),
                              ("open", rep.open_items),
                              ("blocked", rep.blocked), ("overdue", rep.overdue)):
                out[key] = [store.public_item_dict(i) for i in rows]
        out_json(out)
        return 0
    md = rep.to_markdown()
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(md)
        print("周报已写出：%s" % os.path.abspath(a.out))
    print(md)
    return 0


# ---------- 项目 ----------
def cmd_reattribute(a) -> int:
    """更正署名：只追加一条 correction 事件，不动历史（events 表由触发器守着只追加）。"""
    store, board, pb = _ctx()
    iid = norm_item_id(a.id)
    actor = _actor(a)
    try:
        ev = board.reattribute(iid, reason=a.reason, project=a.project or None, actor=actor)
    except ValueError as e:
        print("✗ %s" % e, file=sys.stderr)
        return 2
    if a.json:
        out_json({"ok": True, "event": ev.to_dict()})
        return 0
    print("已追加更正事件 → %s：署名改为 %s（原因：%s）"
          % (iid, ev.payload.get("new_actor"), ev.payload.get("reason")))
    print("历史事件未改动 —— 时间线上能同时看到「原来是谁写的」和「这次更正」。")
    return 0


def _archive(paths, dest_root) -> list:
    """把路径**移到归档目录**（不是删）。

 为什么不用回收站：`SHFileOperationW` 在控制台进程里会卡住（实测：purge 直接挂死到超时），
 而且要弹 COM 消息泵。移动同样是可逆的，还更快、更稳。
 真想把归档也清掉，那是用户自己的事 —— 程序只负责「不丢数据」。
    """
    import shutil
    os.makedirs(dest_root, exist_ok=True)
    # ① 去掉被父目录包含的项（库文件在项目目录里时只需搬目录）
    norm = [os.path.normpath(x) for x in paths if os.path.exists(x)]
    top = [x for x in norm
           if not any(x != y and x.startswith(y + os.sep) for y in norm)]
    # ② 归档目录落在要搬的目录里面就退到同级的 _archive（否则 move 会报 into itself）
    dest_abs = os.path.abspath(dest_root)
    if any(dest_abs == t or dest_abs.startswith(t + os.sep) for t in top):
        dest_abs = dest_abs + "_at"
        os.makedirs(dest_abs, exist_ok=True)
    moved = []
    for p in top:
        dst = os.path.join(dest_abs, os.path.basename(p))
        if os.path.exists(dst):
            dst = dst + "-" + clock.now().replace(":", "").replace("-", "")[:12]
        shutil.move(p, dst)
        moved.append(dst)
    return moved


def cmd_project(a) -> int:
    store, board, pb = _ctx()
    if a.action == "add":
        if not a.name:
            print("给个名字：bt project add \"雾隐谷 试炼场\" --alias wy", file=sys.stderr)
            return 2
        owner = _actor(a)
        # 创建人任管理员 + 成员（普通用户；AI 由 MultiStore 拒绝）
        db = (a.db or "").strip() or None
        parent = (getattr(a, "parent", "") or "").strip() or None
        if db and parent:
            print("✗ --db（旧式显式库路径）和 --parent（父目录，文件夹名 = 仓库名）不能同时给",
                  file=sys.stderr)
            return 2
        p = pb.add(a.name, alias=a.alias, repo_path=a.repo, db_path=db,
                   parent=(parent or ("" if not db else None)))
        if getattr(a, "agents", ""):
            # 建项目时顺手链接 AGENTS.md 并注入迭代说明
            store.link_agents(p.code, repo=a.repo, agents_md=a.agents,
                              template=_ledger_template(), owner=owner,
                              locale=_ledger_locale())
        row = store.ws_row(p.code) or {}
        if a.json:
            out_json(dict(p.to_dict(), db=row.get("db", ""),
                          repo=row.get("repo", ""), agents_md=row.get("agents_md", ""),
                          admin=owner,
                          members=[m["name"] for m in store.list_members(p.code)]))
        else:
            print("项目已建：%s%s" % (p.name, ("（别名 %s）" % p.alias) if p.alias else ""))
            print("库文件：%s" % (row.get("db") or "—"))
            print("默认成员：%s（管理员）" % owner)
            if row.get("agents_md"):
                print("已注入 AGENTS.md：%s" % row["agents_md"])
        return 0
    if a.action in ("link", "unlink"):
        # 链接 / 解除链接项目仓库的 AGENTS.md
        if not a.name:
            print("给个项目：bt project link \"项目\" --repo \"D:/仓库\" [--agents ...]", file=sys.stderr)
            return 2
        if a.action == "unlink":
            res = store.unlink_agents(a.name)
        else:
            res = store.link_agents(a.name, repo=a.repo, agents_md=a.agents,
                                    template=_ledger_template(), owner=_ledger_owner(),
                                    locale=_ledger_locale())
        if a.json:
            out_json(res)
        else:
            print("已注入：%s" % res["agents_md"] if res["agents_md"] else "已解除注入")
        return 0
    if a.action == "rename":
        if not a.name or not a.new_name:
            print("bt project rename \"旧名\" \"新名\"", file=sys.stderr)
            return 2
        p = pb.rename(a.name, a.new_name)
        print("项目已改名：%s" % p.name)
        return 0
    if a.action == "import":
        if not a.name:
            print("给个文件夹：bt project import \"D:/资料/项目文件夹\" --alias wy", file=sys.stderr)
            return 2
        p = store.import_project(a.name, alias=a.alias, name=a.display)
        if a.json:
            out_json(p.to_dict())
        else:
            print("项目已导入：%s（%s）" % (p.name, p.code))
            print("库文件：%s（没搬动任何文件）" % (p.repo_path or "—"))
        return 0
    if a.action in ("remove", "rm"):       # rm = remove 的短写法（AGENT_API.md 用的是 rm）
        if not a.name:
            print("给个项目：bt project remove \"项目名或别名\"", file=sys.stderr)
            return 2
        row = store.ws_row(a.name)
        if not row:
            print("找不到项目 %s" % a.name, file=sys.stderr)
            return 1
        store.remove_project(row["code"])
        if a.json:
            out_json({"ok": True, "code": row["code"], "name": row["name"]})
        else:
            print("已从清单移除：%s（%s）" % (row["name"], row["code"]))
            print("库文件没动：%s" % row["db"])
        return 0
    if a.action == "purge":
        # 物理删除是**的事**：必须显式 --yes-i-know，且先备份、再送回收站。
        if not a.name:
            print("给个项目：bt project purge \"项目名或别名\" --yes-i-know", file=sys.stderr)
            return 2
        row = store.ws_row(a.name)
        if not row:
            print("找不到项目 %s" % a.name, file=sys.stderr)
            return 1
        if not getattr(a, "yes_i_know", False):
            print("✗ 这会删掉库文件与附件，不可撤销（回收站除外）。确认就加 --yes-i-know",
                  file=sys.stderr)
            return 2
        store._require_admin(row["code"], _actor(a))       # 先验权限再备份
        db = row.get("db") or ""
        base = os.path.dirname(db) if os.path.isfile(db) else ""
        stamp = clock.now().replace(":", "").replace("-", "")[:15]
        bdir = os.path.join(_backup_root(), "purge-%s" % stamp)
        os.makedirs(bdir, exist_ok=True)
        snap = os.path.join(bdir, (os.path.basename(base) or row["code"]) + ".issues.db")
        try:
            import sqlite3
            data_dir_mod.guard_open_credential(db)
            s = sqlite3.connect(db)
            d = sqlite3.connect(snap)
            s.backup(d)          # 一致性快照（不是 copy 文件，避免写到一半）
            d.close()
            s.close()
        except Exception as e:                     # noqa: BLE001
            print("✗ 备份失败，什么都没删：%s" % e, file=sys.stderr)
            return 1
        targets = [p for p in (base, db) if p and os.path.exists(p)]
        moved = _archive(targets, os.path.join(bdir, "原始文件"))
        store.remove_project(row["code"])
        if a.json:
            out_json({"ok": True, "code": row["code"], "backup": snap, "archived": moved})
            return 0
        print("已备份快照：%s" % snap)
        for m in moved:
            print("已移到归档：%s" % m)
        print("（归档是可逆的：把目录移回原处再 bt project add 就回来了）")
        print("项目已从清单移除：%s（%s）" % (row["name"], row["code"]))
        return 0
    ws_rows = store.visible_project_rows()
    rows = [[r["name"], r["code"], r["alias"] or "—", r.get("repo") or r["db"],
             "是" if r.get("agents_md") else "—"] for r in ws_rows]
    if a.json:
        out_json([{"code": r["code"], "name": r["name"], "alias": r["alias"],
                   "db": r["db"], "repo": r.get("repo", ""),
                   "agents_md": r.get("agents_md", ""),
                   "role": (store.repo_role_for(r["code"]) if hasattr(store, "repo_role_for")
                            else "")} for r in ws_rows])
        return 0
    print(table(rows, ["名字", "标识", "别名", "仓库 / 库", "AGENTS"], [24, 20, 8, 44, 6]) if rows
          else "（还没有项目；bt project add \"项目名\"）")
    return 0


# ---------- 标签 ----------
def cmd_tag(a) -> int:
    store, board, pb = _ctx()
    project = _default_project(pb, a)
    desc_in = getattr(a, "description", "") or getattr(a, "desc", "") or ""
    if a.action == "ls":
        rows = store.list_tags(project)
        if a.json:
            out_json(rows)
            return 0
        if not rows:
            print("（这个项目还没有标签）")
            return 0
        print(table([[t["name"], str(t["count"]), "是" if t["catalog"] else "—",
                     t.get("description") or "—"] for t in rows],
                    ["标签", "在用", "清单", "描述"], [20, 6, 6, 50]))
        return 0
    if a.action == "add":
        if not a.name:
            print("给个标签名和一句描述：bt tag add \"导出\" \"负责导出功能\" -p 项目",
                  file=sys.stderr)
            return 2
        # Agent 可以建标签（必须带描述），优先复用已有
        name = store.add_tag(project, a.name, desc_in)
        print("标签已建：%s" % name)
        return 0
    if a.action == "desc":                      # 改标签的简短描述（仓库管理员）
        if not a.name:
            print("用法：bt tag desc \"导出\" \"新描述\" -p 项目", file=sys.stderr)
            return 2
        desc = store.set_tag_description(project, a.name, desc_in)
        print("标签描述已改：%s — %s" % (a.name, desc or "（空）"))
        return 0
    if a.action == "rename":                    # 标签改名； 重名 = 合并（仓库管理员）
        if not a.name or not getattr(a, "to", ""):
            print("用法：bt tag rename \"旧名\" --to \"新名\" -p 项目", file=sys.stderr)
            return 2
        merged = any(t["name"] == a.to.strip() for t in store.list_tags(project))
        new = store.rename_tag(project, a.name, a.to)
        if merged:
            print("标签已合并：%s → %s（条目上的 %s 都换成 %s，被改名的标签已删；已有标签顺序不变）"
                  % (a.name, new, a.name, new))
        else:
            print("标签已改名：%s → %s（条目上的标签同步替换）" % (a.name, new))
        return 0
    if not a.name:
        print("给个标签名：bt tag rm \"导出\" -p 项目", file=sys.stderr)
        return 2
    store.remove_tag(project, a.name)
    print("标签已删：%s" % a.name)
    return 0


# ---------- 卡片类型 ----------
def cmd_type(a) -> int:
    store, board, pb = _ctx()
    project = _default_project(pb, a)
    desc_in = getattr(a, "description", "") or getattr(a, "desc", "") or ""
    if a.action == "ls":
        rows = store.list_types(project)
        if a.json:
            out_json(rows)
            return 0
        print(table([[t["name"], str(t["count"]), t.get("description") or "—"] for t in rows],
                    ["卡片类型", "在用", "描述"], [20, 6, 56])
              if rows else "（还没有卡片类型）")
        return 0
    if a.action == "add":
        # 卡片类型只能由仓库管理员创建，且必须写一句描述
        if not a.name:
            print("给个类型名和一句描述：bt type add \"Feature\" \"新增的功能 / 特性\" -p 项目",
                  file=sys.stderr)
            return 2
        name = store.add_type(project, a.name, desc_in)
        print("卡片类型已建：%s" % name)
        return 0
    if a.action == "desc":                      # 改类型描述（仓库管理员）
        if not a.name:
            print("用法：bt type desc \"Feature\" \"新描述\" -p 项目", file=sys.stderr)
            return 2
        desc = store.set_type_description(project, a.name, desc_in)
        print("卡片类型描述已改：%s — %s" % (a.name, desc or "（空）"))
        return 0
    if a.action == "apply":                     # 应用卡片类型模板（仓库管理员）
        from adapters.user_settings import UserSettings
        custom = UserSettings().load().get("type_templates") or []
        tpl_name = (a.name or "").strip() or catalog_rules.DEFAULT_TEMPLATE_NAME
        tpl = catalog_rules.find_template(tpl_name, custom)
        if not tpl:
            print("✗ 模板不存在：%s" % tpl_name, file=sys.stderr)
            return 2
        res = store.apply_type_template(project, tpl)
        if a.json:
            out_json(res)
        else:
            add = "、".join(res["added"]) or "（无）"
            skip = "、".join(res["skipped"]) or "（无）"
            print("已应用模板「%s」：新增 %s；同名跳过 %s" % (tpl["name"], add, skip))
        return 0
    if a.action == "rename":                    # 类型改名； 重名 = 合并（仓库管理员）
        if not a.name or not getattr(a, "to", ""):
            print("用法：bt type rename \"旧名\" --to \"新名\" -p 项目", file=sys.stderr)
            return 2
        merged = any(t["name"] == a.to.strip() for t in store.list_types(project))
        new = store.rename_type(project, a.name, a.to)
        if merged:
            print("卡片类型已合并：%s → %s（条目的 %s 都换成 %s，被改名的类型已删；已有类型顺序不变）"
                  % (a.name, new, a.name, new))
        else:
            print("卡片类型已改名：%s → %s（条目的 kind 同步替换）" % (a.name, new))
        return 0
    if not a.name:
        print("给个类型名：bt type rm \"Feature\" -p 项目", file=sys.stderr)
        return 2
    store.remove_type(project, a.name)
    print("卡片类型已删：%s" % a.name)
    return 0


# ---------- 用户池（全局，设置 → 用户管理；写操作仅用户）----------
def cmd_user(a) -> int:
    store, _board, _pb = _ctx()
    if a.action == "ls":
        rows = store.list_users()
        if a.json:
            out_json(rows)
            return 0
        print(table([["我" if u["self"] else "", "系统管理员" if u.get("system_admin") else "",
                     u["name"], u["kind_label"], "、".join(u["projects"]) or "—"]
                    for u in rows],
                   ["", "", "用户", "类型", "所在仓库"], [4, 10, 24, 10, 32])
              if rows else "（用户池是空的）")
        return 0
    # 写操作：系统管理员校验在 MultiStore（_require_pool_manager）
    if a.action == "add":
        if not a.name:
            print("给个用户名：bt user add \"Reviewer\" [--agent]（默认普通用户）", file=sys.stderr)
            return 2
        kind = "agent" if getattr(a, "agent", False) else "user"
        u = store.add_user(a.name, kind)
        print("用户已加进用户池：%s（%s）" % (u["name"], u["kind_label"]))
        return 0
    if a.action == "rename":
        if not a.name or not getattr(a, "to", ""):
            print("用法：bt user rename \"旧名\" --to \"新名\"（所有仓库成员和卡片指派一起换；"
                  "改成已有名字 = 合并）", file=sys.stderr)
            return 2
        res = store.rename_user(a.name, a.to)
        if res["merged"]:
            print("用户已合并：%s → %s（所有仓库成员和卡片指派都换成 %s）"
                  % (a.name, res["name"], res["name"]))
        else:
            print("用户已改名：%s → %s（所有仓库成员和卡片指派同步替换）" % (a.name, res["name"]))
        return 0
    if a.action == "kind":
        raw = (a.kind or "").strip().casefold()
        kind = {"user": "user", "普通用户": "user",
                "agent": "agent", "ai agent": "agent", "ai": "agent"}.get(raw)
        if not a.name or not kind:
            print("用法：bt user kind \"Reviewer\" user|agent（user = 普通用户，agent = AI Agent）",
                  file=sys.stderr)
            return 2
        u = store.set_user_kind(a.name, kind)
        print("用户类型已改：%s → %s" % (u["name"], u["kind_label"]))
        return 0
    if not a.name:
        print("给个用户名：bt user rm \"Reviewer\"（还是仓库成员的先在仓库里移除）", file=sys.stderr)
        return 2
    store.remove_user(a.name)
    print("用户已从用户池删除：%s（已指派给这个人的卡片保留原名）" % a.name)
    return 0


# ---------- 仓库成员----------
def cmd_member(a) -> int:
    store, board, pb = _ctx()
    project = _default_project(pb, a)
    if a.action == "ls":
        rows = store.list_members(project)
        if a.json:
            out_json(rows)
            return 0
        print(table([[m["name"] + ("（管理员）" if m.get("admin") else ""),
                      m["kind_label"], str(m["count"])] for m in rows],
                    ["仓库成员", "类型", "在用"], [26, 10, 6]) if rows else "（这个仓库还没有成员）")
        return 0
    if a.action == "add":
        if not a.name:
            print("给个用户名：bt member add \"Reviewer\" -p 项目（只能从用户池里选；"
                  "池子里没有就先 bt user add）", file=sys.stderr)
            return 2
        name = store.add_member(project, a.name, at=clock.now())
        print("仓库成员已加：%s" % name)
        return 0
    if a.action == "leave":
        res = store.leave_member(project, _ACTOR.get("value"))
        print("已退出仓库：%s（%s）" % (res["project"], res["name"]))
        return 0
    if a.action == "transfer":
        if not a.name:
            print("给个新管理员：bt member transfer \"新管理员\" -p 项目（必须是本库普通用户成员）",
                  file=sys.stderr)
            return 2
        res = store.transfer_admin(project, a.name)
        print("管理员已移交：%s → %s（原管理员 %s 降为普通成员）"
              % (res["previous"], res["admin"], res["previous"]))
        return 0
    if not a.name:
        print("给个成员名：bt member rm \"Reviewer\" -p 项目", file=sys.stderr)
        return 2
    store.remove_member(project, a.name)
    print("仓库成员已移除：%s（已指派给这个人的卡片保留原名）" % a.name)
    return 0


# ---------- 可选登录密码----------
def cmd_password(a) -> int:
    store, _board, _pb = _ctx()
    actor = _actor(a)
    us = store.settings
    pool = member_rules.normalize_pool(us.load().get("members"),
                                       str(us.load().get("user_name") or ""))
    if not perm_rules.is_regular(pool, actor):
        print("✗ 可选登录密码只属于普通用户（当前身份：%s）" % actor, file=sys.stderr)
        return 2
    has = us.has_password(actor)
    action = a.action
    if action == "set":
        if has:
            print("✗ 「%s」已经设置密码；更改密码请用 bt password change（需验证原密码）" % actor,
                  file=sys.stderr)
            return 2
        new = _read_secret("输入新密码：")
        try:
            pw = perm_rules.clean_password(new)
        except ValueError as e:
            print("✗ %s" % e, file=sys.stderr)
            return 2
        us.password_set(actor, auth_mod.hash_password(pw), clock.now())
        us.revoke_sessions(actor)
        store.log_admin_admin("password.set", target=actor, actor=actor)
        print("已为「%s」设置登录密码（只保存加盐慢哈希派生记录）" % actor)
        return 0
    if action == "change":
        if not has:
            print("✗ 「%s」还没设置密码；先用 bt password set 设置" % actor, file=sys.stderr)
            return 2
        if not _AUTH.get("verified"):
            old = _read_secret("输入原密码：")
            if not old or not auth_mod.verify_password(old, us.password_get(actor)):
                print("✗ 原密码不正确", file=sys.stderr)
                return 2
        new = _read_secret("输入新密码：")
        try:
            pw = perm_rules.clean_password(new)
        except ValueError as e:
            print("✗ %s" % e, file=sys.stderr)
            return 2
        us.password_set(actor, auth_mod.hash_password(pw), clock.now())
        us.revoke_sessions(actor)
        store.log_admin_admin("password.change", target=actor, actor=actor)
        print("已更改「%s」的登录密码（旧会话已失效）" % actor)
        return 0
    # cancel
    if not has:
        print("✗ 「%s」还没设置密码" % actor, file=sys.stderr)
        return 2
    if not _AUTH.get("verified"):
        old = _read_secret("输入原密码：")
        if not old or not auth_mod.verify_password(old, us.password_get(actor)):
            print("✗ 原密码不正确", file=sys.stderr)
            return 2
    us.password_delete(actor)
    us.revoke_sessions(actor)
    store.log_admin_admin("password.cancel", target=actor, actor=actor)
    print("已取消「%s」的登录密码（之后可凭用户名登录）" % actor)
    return 0


# ---------- 系统管理员移交----------
def cmd_sysadmin(a) -> int:
    store, _board, _pb = _ctx()
    if a.action == "transfer":
        if not a.name:
            print("给个新系统管理员名字：bt sysadmin transfer \"新管理员\"", file=sys.stderr)
            return 2
        res = store.transfer_system_admin(a.name)
        if a.json:
            out_json(res)
        else:
            print("系统管理员已移交：%s → %s（原系统管理员立即失去系统特权，仓库身份不变）"
                  % (res["previous"], res["admin"]))
        return 0
    print("用法：bt sysadmin transfer \"新管理员\"", file=sys.stderr)
    return 2


# ---------- 管理员操作日志----------
def cmd_log(a) -> int:
    store, _board, _pb = _ctx()
    rows = store.list_admin_log(project=a.project or None, limit=a.limit or 200)
    if a.json:
        out_json(rows)
        return 0
    if not rows:
        print("（还没有管理员操作记录）")
        return 0
    lines = []
    for r in rows:
        changes = json.dumps(r.get("changes") or {}, ensure_ascii=False)
        lines.append([r.get("at", "").replace("T", " "), r.get("actor", ""),
                      r.get("action", ""), r.get("project_name") or r.get("project") or "—",
                      r.get("target") or "—", cut(changes, 50)])
    print(table(lines, ["时间", "操作者", "动作", "仓库", "对象", "变更"],
                [19, 10, 22, 12, 16, 50]))
    print("\n共 %d 条（新的在上）" % len(rows))
    return 0


# ---------- 起服务 ----------
def cmd_serve(a) -> int:
    from adapters.http import serve
    return serve(port=a.port, open_browser=a.open, verbose=a.verbose)


def cmd_ui(a) -> int:
    from adapters.gui import main as gui_main
    return gui_main(["--port", str(a.port)])


# ---------- 解析 ----------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bt", description="BugTavern —— 本地 bug / 任务台账")
    p.add_argument("--version", action="version", version="BugTavern " + __version__)
    p.add_argument("--json", action="store_true", help="输出 JSON（给程序 / agent 读）")
    p.add_argument("--as", dest="as_", default="", metavar="WHO",
                   help="用成员原名署名（如 --as Scout），省略时使用 BT_ACTOR 或本机登录用户名")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add", help="记一条 bug / 任务")
    a.add_argument("title")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""))
    # `--type` 与 `-k/--kind` 是同一个参数 —— AGENT_API.md 的示例、
    # 以及 `comment --type` / `type add` 用的都是 type，文档和 CLI 得对得上。
    a.add_argument("-k", "--kind", "--type", default=DEFAULT_KIND,
                   help="卡片类型（项目设置里维护，默认 Bug）")
    a.add_argument("--prio", default="", help="P0/P1/P2/P3（留空=未定）")
    a.add_argument("--desc", default="", help="描述：现象 / 环境 / 复现 / 期望都写这里")
    a.add_argument("--owner", default="")
    a.add_argument("--due", default="")
    a.add_argument("--tag", action="append")
    a.add_argument("--tag-desc", dest="tag_desc", action="append", metavar="NAME=DESC",
                   help="建卡时新标签的一句描述（可多次），如 --tag-desc 导出=负责导出功能")
    a.add_argument("--link", action="append")
    a.add_argument("--spark", action="store_true",
                   help="记成灵感（Spark）：只存标题/描述，默认列表与 inbox 不显示")
    a.set_defaults(fn=cmd_add)

    a = sub.add_parser("ls", help="列条目")
    a.add_argument("-p", "--project")
    a.add_argument("-k", "--kind", help="只看某种卡片类型")
    a.add_argument("-s", "--status", action="append", choices=list(STATUSES))
    a.add_argument("-o", "--owner")
    a.add_argument("-q", "--q", help="标题 / 描述 / 编号 里搜")
    a.add_argument("--tag", default="", help="只看带某个标签的条目")
    a.add_argument("--all", action="store_true", help="含已结束")
    a.add_argument("--limit", type=int)
    a.set_defaults(fn=cmd_ls)

    a = sub.add_parser("show", help="看一条（含时间线 + 附件）")
    a.add_argument("id")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""))
    a.set_defaults(fn=cmd_show)

    a = sub.add_parser("set", help="改字段：bt set 12 priority=P1 owner=我")
    a.add_argument("id")
    a.add_argument("pairs", nargs="+", metavar="k=v")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""))
    a.set_defaults(fn=cmd_set)

    a = sub.add_parser("mv", help="改状态")
    a.add_argument("id")
    a.add_argument("status", choices=list(STATUSES))
    a.add_argument("--note", default="")
    a.add_argument("--evidence", action="append")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""))
    a.set_defaults(fn=cmd_move)

    a = sub.add_parser("note", help="加一条纯文字注释（老用法；要贴图用 comment）")
    a.add_argument("id")
    a.add_argument("text", nargs="?", default="", help="注释正文（可写在 -p 前后，多词用引号）")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""))
    a.set_defaults(fn=cmd_note)

    a = sub.add_parser("reattribute", help="更正署名（只追加一条更正是事件，不改历史）")
    a.add_argument("id")
    a.add_argument("reason", help="为什么更正（会写进时间线，给以后看的人）")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""))
    # Leave global flags intact when their legacy subcommand aliases are absent.
    a.add_argument("--as", dest="as_", default=argparse.SUPPRESS, help="更正后的署名（谁改的）")
    a.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    a.set_defaults(fn=cmd_reattribute)

    a = sub.add_parser("comment", help="写一条更新：文字 + 图/附件，可同时改状态 / 字段")
    a.add_argument("id")
    a.add_argument("text", nargs="?", default="", help="更新正文（可空；多词用引号）")
    a.add_argument("--image", action="append", metavar="PATH", help="贴图（可多次）")
    a.add_argument("--file", action="append", metavar="PATH", help="任意附件（可多次）")
    a.add_argument("--status", choices=list(STATUSES), help="同时改状态")
    a.add_argument("--prio", default=None, help="同时改优先级（P0–P3 / 留空）")
    a.add_argument("--owner", default=None, help="同时改指派给")
    a.add_argument("--due", default=None, help="同时改截止日 YYYY-MM-DD")
    a.add_argument("--type", dest="kind", default=None, help="同时改卡片类型")
    a.add_argument("--tag", action="append", help="同时设置标签（可多次）")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""))
    a.set_defaults(fn=cmd_comment)

    a = sub.add_parser("read", help="把一张卡标记为已读（未读机制的读点）")
    a.add_argument("id")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""))
    a.add_argument("--at", default="", help="标记到某个时间点（缺省 = 现在）")
    a.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    a.set_defaults(fn=cmd_read)

    a = sub.add_parser("unread", help="列出自己名下的未读更新（closed 不算）")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""))
    a.add_argument("--limit", type=int, default=50)
    a.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    a.set_defaults(fn=cmd_unread)

    a = sub.add_parser("inbox", help="清遗留前先看：最后一条是别人（用户）发言的未闭卡片")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""))
    a.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    a.set_defaults(fn=cmd_inbox)

    a = sub.add_parser("feed", help="增量事件流（给 agent 轮询）")
    a.add_argument("--since", default="", help="2026-12-01T00:00 这种时间点")
    a.add_argument("--limit", type=int, default=200)
    a.set_defaults(fn=cmd_feed)

    a = sub.add_parser("transfer", help="跨仓库正式转移卡片（保留源旧号 / 历史只读；目标领新号并复制）")
    a.add_argument("id")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""),
                   help="源仓库（项目名 / 代号 / 别名）")
    a.add_argument("--to", "--target", dest="target", required=True,
                   help="目标仓库（项目名 / 代号 / 别名）")
    a.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    a.set_defaults(fn=cmd_transfer)

    a = sub.add_parser("close", help="结束一条（默认 closed）")
    a.add_argument("id")
    a.add_argument("--status", default="closed", choices=list(STATUSES))
    a.add_argument("--note", default="")
    a.add_argument("-p", "--project", default=os.environ.get("BT_PROJECT", ""))
    a.set_defaults(fn=cmd_close)

    a = sub.add_parser("tag", help="项目标签（ls / add / rm / rename / desc）")
    a.add_argument("action", choices=["ls", "add", "rm", "rename", "desc"])
    a.add_argument("name", nargs="?", default="", help="add / rm / rename / desc: 标签名")
    a.add_argument("description", nargs="?", default="",
                   help="add / desc: 一句简短描述（说明这个标签是干什么的）")
    a.add_argument("--desc", dest="desc", default="", help="同上（给不方便写位置参数时用）")
    a.add_argument("--to", default="", help="rename: 新标签名")
    a.add_argument("-p", "--project")
    a.set_defaults(fn=cmd_tag)

    a = sub.add_parser("type", help="项目卡片类型（ls / add / rm / rename / desc / apply）")
    a.add_argument("action", choices=["ls", "add", "rm", "rename", "desc", "apply"])
    a.add_argument("name", nargs="?", default="",
                   help="add / rm / rename / desc: 类型名；apply: 模板名（默认 默认模板）")
    a.add_argument("description", nargs="?", default="",
                   help="add / desc: 一句简短描述（说明这种类型是干什么的）")
    a.add_argument("--desc", dest="desc", default="", help="同上")
    a.add_argument("--to", default="", help="rename: 新类型名")
    a.add_argument("-p", "--project")
    a.set_defaults(fn=cmd_type)

    a = sub.add_parser("user", help="用户池（ls / add / rm / rename / kind；写操作仅用户）")
    a.add_argument("action", choices=["ls", "add", "rm", "rename", "kind"])
    a.add_argument("name", nargs="?", default="", help="add / rm / rename / kind: 用户名")
    a.add_argument("kind", nargs="?", default="", help="kind: user（普通用户）或 agent（AI Agent）")
    a.add_argument("--agent", action="store_true", help="add: 建成 AI Agent 用户（默认普通用户）")
    a.add_argument("--to", default="", help="rename: 新名字")
    a.set_defaults(fn=cmd_user)

    a = sub.add_parser("member", help="仓库成员（ls / add / rm / leave / transfer；管理员权限）")
    a.add_argument("action", choices=["ls", "add", "rm", "leave", "transfer"])
    a.add_argument("name", nargs="?", default="",
                   help="add / rm: 用户名；transfer: 新管理员（本库普通用户成员）")
    a.add_argument("-p", "--project")
    a.set_defaults(fn=cmd_member)

    a = sub.add_parser("password", help="可选登录密码（set / change / cancel；交互输入，不接受密码参数）")
    a.add_argument("action", choices=["set", "change", "cancel"])
    a.set_defaults(fn=cmd_password)

    a = sub.add_parser("sysadmin", help="系统管理员移交（transfer 新管理员）")
    a.add_argument("action", choices=["transfer"])
    a.add_argument("name", nargs="?", default="", help="transfer: 新系统管理员（用户池里的普通用户）")
    a.set_defaults(fn=cmd_sysadmin)

    a = sub.add_parser("log", help="管理员操作日志（系统管理员看全局；仓库管理员限本仓）")
    a.add_argument("-p", "--project")
    a.add_argument("--limit", type=int, default=200)
    a.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    a.set_defaults(fn=cmd_log)

    a = sub.add_parser("stats", help="未闭统计")
    a.add_argument("-p", "--project")
    a.set_defaults(fn=cmd_stats)

    a = sub.add_parser("report", help="出报告（默认本周）")
    a.add_argument("-p", "--project")
    a.add_argument("--back", type=int, default=0, help="0=本周 1=上周")
    a.add_argument("--range", default="", help="2026-11-24..2026-11-30")
    a.add_argument("--out", default="")
    a.set_defaults(fn=cmd_report)

    a = sub.add_parser("project", help="项目（建 / 列 / 改名 / 导入 / 移除 / 链接 AGENTS）")
    a.add_argument("action", choices=["add", "ls", "rename", "import", "remove", "rm", "purge",
                                      "link", "unlink"])
    a.add_argument("name", nargs="?", default="",
                   help="add: 项目名；rename: 旧名；import: 文件夹；remove: 项目名/别名；link: 项目")
    a.add_argument("new_name", nargs="?", default="", help="rename: 新名")
    a.add_argument("--alias", default="", help="可选短别名（bt ls -p wy）")
    a.add_argument("--name", dest="display", default="",
                   help="import：显示名（可省，默认沿用库里的项目名）")
    a.add_argument("--repo", default="", help="项目仓库目录（link 时可省，只给 --agents）")
    a.add_argument("--agents", default="",
                   help="AGENTS.md 路径（目录会补 /AGENTS.md）；给了就注入迭代说明")
    a.add_argument("--db", default="",
                   help="库文件放哪：目录，或 .db 文件；不存在的无扩展名路径按目录处理（旧式显式路径兼容）")
    a.add_argument("--parent", default="",
                   help="新建仓库的父目录（默认：软件目录下 REPOSITORY；仓库文件夹名 = 仓库名）")
    a.add_argument("--yes-i-know", dest="yes_i_know", action="store_true",
                   help="purge 专用：确认物理删除（会先备份再送回收站）")
    a.set_defaults(fn=cmd_project)

    a = sub.add_parser("serve", help="起本地面板（浏览器打开）")
    a.add_argument("--port", type=int, default=runtime.default_port())
    a.add_argument("--open", action="store_true")
    a.add_argument("--verbose", action="store_true")
    a.set_defaults(fn=cmd_serve)

    a = sub.add_parser("ui", help="桌面窗口（WebView2）")
    a.add_argument("--port", type=int, default=runtime.default_port())
    a.set_defaults(fn=cmd_ui)
    return p


def parse_args_compat(argv: list[str] | None = None):
    """解析参数，并容忍 `comment`/`note` 的正文写在选项之后。

 argparse 只把紧跟在 id 后面的位置参数吃掉：`bt comment 12 -p X "文字"` 里「文字」会落到
 unrecognized arguments。这里用 parse_known_args 收下选项之后的位置词，拼回 args.text；
 其余命令、以及以 `-` 开头的陌生词仍按原来报错。
    """
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    if extra:
        fn = getattr(args, "fn", None)
        if fn in (cmd_comment, cmd_note) and not any(str(w).startswith("-") for w in extra):
            args.text = " ".join([args.text or ""] + [str(w) for w in extra]).strip()
        else:
            parser.error("unrecognized arguments: %s" % " ".join(extra))
    return args


def main(argv: list[str] | None = None) -> int:
    # 管道/重定向时 Windows 默认用 GBK 编 stdout，📌✗ 这类字符直接 UnicodeEncodeError
    # （附件行打不出、退出码变 1，agent 侧看起来像命令失败）。非交互一律 UTF-8。
    # 流是 None 就跳过：无控制台的 pythonw 被另一个
    # 无控制台进程拉起、又没接 stdio 时，sys.stdout / sys.stderr 是 None，
    # 直接 .isatty 抛 AttributeError，traceback 无处可写 → 进程静默以 rc=1 退出。
    # 设置里点「重启」后窗口不回来就是它：新实例死在 main 第一条语句。
    for stream in (sys.stdout, sys.stderr):
        if stream is None or stream.isatty() or not hasattr(stream, "reconfigure"):
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass
    args = parse_args_compat(argv)
    _ACTOR["value"] = None
    _AUTH["verified"] = False
    try:
        if getattr(args, "fn", None) in (cmd_serve, cmd_ui):
            return args.fn(args)
        # 先做旧默认布局升级（内部迁移锁源 / 目标目录），再拿当前数据目录
        # 操作锁；否则先锁旧源后升级会重复获取同一目录锁（自锁等满超时、旧布局永不迁移）。
        try:
            data_dir_mod.upgrade_default_layout()
        except Exception:                          # noqa: BLE001 失败回落旧源可读，命令照常
            pass
        # CLI 命令与数据目录迁移跨进程互斥；迁移中明确拒绝或等待后按新 location 重试
        # 并发首启时后到 CLI 要能等前面进程完成升级 / 读取后读同一已迁移目录
        # （默认给迁移级等待；显式设置 BT_DATA_LOCK_WAIT 时仍按该值，保留忙时拒绝回归）。
        _lock_wait = data_dir_mod.operation_lock_wait()
        if not str(os.environ.get("BT_DATA_LOCK_WAIT") or "").strip():
            _lock_wait = max(30.0, data_dir_mod.migration_lock_wait())
        with data_dir_mod.hold_current_data_dir(wait=_lock_wait):
            actor = _resolve_actor(args)
            if not actor:
                print("✗ 请先选择用户名登录（设置里的用户名，或用 --as 成员名）", file=sys.stderr)
                return 2
            _ACTOR["value"] = actor
            _cli_authenticate(actor)          # 受保护账户须验证密码（交互输入）
            return args.fn(args)
    except data_dir_mod.DataDirBusy as e:
        print("✗ %s" % e, file=sys.stderr)
        return 2
    except (perm_rules.LoginRequired, perm_rules.AccessDenied) as e:
        print("✗ %s" % (e.args[0] if e.args else str(e)), file=sys.stderr)
        return 2
    except (ValueError, KeyError) as e:
        msg = e.args[0] if e.args else str(e)
        print("✗ %s" % msg, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
