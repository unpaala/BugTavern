# -*- coding: utf-8 -*-
"""☆外部：JSON API（路径 → core 用例）。UI、CLI、AI Agent 都走这里。

给 agent 的口径（2026-12-01 用户 4a）见 `AGENT_API.md`：
  GET  /api/feed?since=<ISO>&limit=  读增量事件流
  GET  /api/item?id=#12              读一条（含时间线 + 附件）
  POST /api/item/comment             写一条更新（文字 + base64 附件）
  POST /api/item                     记一条新条目
  POST /api/item/move                改状态
"""
from __future__ import annotations

import json
import os
import subprocess
from urllib.parse import parse_qs, urlparse

from adapters import clock
from adapters import read_state
from adapters.sqlite_repo import data_dir
from adapters.user_settings import UserSettings
from core import __version__
from core.items import DEFAULT_KIND, LABELS, PRIORITIES, STATUSES
from core.items.model import norm_item_id
from core.items.states import ALLOWED
from core.items.use_case import ItemBoard
from core.projects import catalog as catalog_rules
from core.projects.use_case import ProjectBook
from core.reports.use_case import Reporter

CREATE_FIELDS = ("priority", "description", "owner", "due", "tags", "links")


def _j(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def _tags(v):
    if isinstance(v, (list, tuple)):
        return tuple(str(x) for x in v if str(x).strip())
    return tuple(x for x in str(v or "").replace(",", " ").split() if x)


class Api:
    def __init__(self, store):
        self.store = store
        self.board = ItemBoard(store, clock.now)
        self.projects = ProjectBook(store, clock.now)
        self.reporter = Reporter(store)
        # 台账 #84：跟 MultiStore 共用同一份设置（用户池也在里面）；老仓储 / 测试注入时自建
        self.settings = getattr(store, "settings", None) or UserSettings()
        # 台账 #78：这个进程启动时加载的代码是哪一版（/api/health 的 code）；之后磁盘上再改就是 code_now
        try:
            from adapters import code_version
            self.code_start = code_version.backend()
        except Exception:                        # noqa: BLE001
            self.code_start = ""

    # ---------- 内部 ----------
    def _names(self) -> dict[str, str]:
        try:
            return self.store.project_names()
        except Exception:                        # noqa: BLE001
            return {}

    def _project_dict(self, p) -> dict:
        """项目 + 库文件位置（项目设置里要显示）。"""
        d = p.to_dict()
        try:
            row = self.store.ws_row(p.code) or {}
        except Exception:                        # noqa: BLE001
            row = {}
        db = str(row.get("db") or "")
        d["db"] = db
        d["folder"] = os.path.dirname(db) if db else ""
        d["repo"] = str(row.get("repo") or "")
        d["agents_md"] = str(row.get("agents_md") or "")
        # 台账 #72（2026-12-12 用户）：项目设置里展示「实际会注入的文字」。
        # 直接按当前模板/汇报对象/库路径渲染，不另存一份。
        try:
            from . import ledger_inject
            d["agents_text"] = ledger_inject.render_block(
                p.code, db, template=self._ledger_template(), owner=self._ledger_owner(),
                types=self.store.list_types(p.code), tags=self.store.list_tags(p.code),
                locale=self._ledger_locale())
        except Exception:                        # noqa: BLE001
            d["agents_text"] = ""
        return d

    def _item_dict(self, item) -> dict:
        d = item.to_dict()
        d["project_name"] = self._names().get(item.project, item.project)
        try:
            d["attachments"] = self.store.list_attachments(item.id, project=item.project)
        except Exception:                        # noqa: BLE001
            d["attachments"] = []
        return d

    def _item_dicts(self, items) -> list[dict]:
        """总览批量序列化：项目名只查一次、附件按项目一次查完（台账 #69）。

        原来每条都走 _item_dict → project_names() + list_attachments()，后者每次
        new 一个 sqlite 连接；96 条实测整页 340ms，改完约 20ms。
        """
        items = list(items)
        if not items:
            return []
        names = self._names()
        try:
            atts = self.store.attachments_for_items(items)
        except Exception:                        # noqa: BLE001
            atts = {}
        out = []
        for it in items:
            d = it.to_dict()
            d["project_name"] = names.get(it.project, it.project)
            d["attachments"] = atts.get((it.project, it.id), [])
            out.append(d)
        return out

    def _type_names(self, project_code: str) -> list[str]:
        try:
            return [t["name"] for t in self.store.list_types(project_code)]
        except Exception:                        # noqa: BLE001
            return []

    def _kind_for(self, project_code: str, raw) -> str:
        kind = str(raw or "").strip()
        names = self._type_names(project_code)
        if kind:
            if names and kind not in names:
                raise ValueError("项目里没有卡片类型「%s」；先在项目设置里加，或从 %s 里选"
                                 % (kind, "、".join(names)))
            return kind
        if DEFAULT_KIND in names:
            return DEFAULT_KIND
        if names:
            return names[0]
        return DEFAULT_KIND

    def _actor(self, body: dict) -> str:
        """谁在操作：请求里显式给就用它（agent 传自己的名字，如 Scout）；
        没给就记设置里保存的用户名，再没有才用 user。

        2026-12-05：设 BT_REQUIRE_ACTOR=1 时**没带 actor 直接拒**（抛 ValueError，端点转 400）。
        背景：回退到界面用户名会产出「mmm」这种看不出是谁写的事件，台账就没法追责。
        默认关 —— 先把面板前端补齐 actor 再开，避免把界面打挂。
        """
        actor = str(body.get("actor") or "").strip()
        if not actor and os.environ.get("BT_REQUIRE_ACTOR") == "1":
            raise ValueError("写入必须带 actor（谁在操作，例如 Scout）")
        return actor or self.settings.user_name() or "user"

    def _ledger_template(self) -> str:
        """设置页保存的 AGENTS.md 注入模板（#20）；空 = 内置默认。"""
        try:
            return self.settings.load().get("ledger_template") or ""
        except Exception:                        # noqa: BLE001
            return ""

    def _ledger_owner(self) -> str:
        """注入模板里的汇报对象：设置里保存的用户名（#40）；空 = 模板用占位。"""
        try:
            return self.settings.load().get("user_name") or ""
        except Exception:                        # noqa: BLE001
            return ""

    def _ledger_locale(self) -> str:
        """台账 #86 续：内置注入模板 / 预览 / Agent 提示词跟设置的界面语言走。"""
        try:
            return self.settings.load().get("locale") or "zh-CN"
        except Exception:                        # noqa: BLE001
            return "zh-CN"

    def _guard_user(self, actor: str, what: str = "卡片类型") -> None:
        """台账 #75：类型 / 标签目录的修改只允许用户身份；Agent 一律拦住。"""
        if catalog_rules.is_agent_actor(actor, self._ledger_owner()):
            raise ValueError("AI Agent 不能修改%s（只能由用户在界面 / 用户身份下维护；当前操作人：%s）"
                             % (what, actor or "user"))

    @staticmethod
    def _guard_agent_tags(actor: str, user_name: str) -> None:
        """台账 #75：Agent 只在新建卡片时选 / 建标签，不改已有卡片的标签。"""
        if catalog_rules.is_agent_actor(actor, user_name):
            raise ValueError("AI Agent 不能修改已有卡片的标签（只在新建卡片时选择或创建标签）")

    # ---------- GET ----------
    def handle(self, raw_path: str):
        u = urlparse(raw_path)
        q = {k: v[-1] for k, v in parse_qs(u.query).items()}
        path = u.path
        try:
            if path == "/api/health":
                # 2026-12-04：全局编号总账已摘除，这里改成现算（项目数 / 条目数）
                items = 0
                try:
                    items = len(self.store.query())
                except Exception:                    # noqa: BLE001
                    pass
                # 台账 #78（2026-12-15 用户）：带上代码指纹 —— 界面据此提示「后台服务还是旧代码」，
                # 壳据此认出端口上的旧服务。code=启动时、code_now=磁盘上现在、ui_code=界面文件现在
                try:
                    from adapters import code_version
                    code_now, ui_code = code_version.backend(), code_version.ui()
                except Exception:                    # noqa: BLE001
                    code_now, ui_code = "", ""
                return 200, _j({"ok": True, "version": __version__, "data_dir": data_dir(),
                                "projects": len(self.projects.list()),
                                "items": items, "pid": os.getpid(),
                                "code": getattr(self, "code_start", ""),
                                "code_now": code_now, "ui_code": ui_code})
            if path == "/api/settings":
                d = self.settings.load()
                # #23：设置页要能显示「目前用的模板」—— 用默认时也把默认内容带出去
                # #86 续：默认模板按当前语言给出；自定义模板原样
                from . import ledger_inject
                d["ledger_default"] = ledger_inject.default_template(d.get("locale"))
                return 200, _j(d)
            if path == "/api/meta":
                return 200, _j({"statuses": [{"key": s, "label": LABELS[s]} for s in STATUSES],
                                "transitions": {s: list(ALLOWED.get(s, ())) for s in STATUSES},
                                "priorities": list(PRIORITIES),
                                "priority_order": catalog_rules.PRIORITY_ORDER_TEXT,
                                "version": __version__})
            if path == "/api/projects":
                return 200, _j([self._project_dict(p) for p in self.projects.list()])
            if path == "/api/tags":
                token = q.get("project") or ""
                if not token:
                    return 400, _j({"error": "缺 project（标签归项目所有）"})
                try:
                    return 200, _j(self.store.list_tags(token))
                except KeyError:
                    return 200, _j([])            # 项目还没建：先当空清单
            if path == "/api/types":
                token = q.get("project") or ""
                if not token:
                    return 400, _j({"error": "缺 project（卡片类型归项目所有）"})
                try:
                    return 200, _j(self.store.list_types(token))
                except KeyError:
                    return 200, _j([])
            if path == "/api/type/templates":
                # 台账 #75：内置默认模板（不可改）+ 自定义模板（最多 64 个）
                custom = self.settings.load().get("type_templates") or []
                return 200, _j({"templates": catalog_rules.all_templates(custom),
                                "max_custom": catalog_rules.MAX_CUSTOM_TEMPLATES})
            if path == "/api/members":
                token = q.get("project") or ""
                if not token:
                    return 400, _j({"error": "缺 project（仓库成员归仓库所有）"})
                try:
                    return 200, _j(self.store.list_members(token))
                except KeyError:
                    return 200, _j([])            # 仓库还没建：先当空清单
            if path == "/api/users":
                # 台账 #84：全局用户池（名字 / 类型 / 是不是我 / 所在仓库）
                return 200, _j(self.store.list_users())
            if path == "/api/board":
                items = self.board.board(project=q.get("project") or None,
                                         kind=q.get("kind") or None,
                                         statuses=q.get("status", "").split(",") if q.get("status") else None,
                                         owner=q.get("owner") or None,
                                         text=q.get("q") or None,
                                         tag=q.get("tag") or None,
                                         include_closed=q.get("all") in ("1", "true"),
                                         limit=int(q["limit"]) if q.get("limit") else None)
                return 200, _j(self._item_dicts(items))
            if path == "/api/item":
                item, events = self.board.show(norm_item_id(q["id"]),
                                               project=q.get("project") or None)
                d = self._item_dict(item)
                d["events"] = [e.to_dict() for e in events]
                return 200, _j(d)
            if path == "/api/week":
                start = q.get("start") or clock.week_range()[0]
                end = q.get("end") or clock.week_range()[1]
                as_of = q.get("as_of") or min(end, clock.today())   # 逾期按「今天」算
                return 200, _j(self.reporter.week(start, end, q.get("project") or None,
                                                  as_of=as_of).to_dict())
            if path == "/api/stats":
                return 200, _j(self.board.stats(q.get("project") or None))
            if path == "/api/feed":
                return 200, _j(self.store.feed(q.get("since", ""),
                                               int(q.get("limit") or 200)))
            if path == "/api/unread":
                # 台账 #36：按 actor 算未读（closed 不算；上限 50 条）
                who = q.get("actor") or ""
                if not who:
                    return 400, _j({"error": "缺 actor"})
                project = q.get("project") or None
                by_item = {}
                for it in self.board.board(project=project):
                    _item, events = self.board.show(it.id, project=it.project)
                    by_item["%s:%s" % (it.project, it.id)] = {
                        "project": it.project, "id": it.id, "status": it.status,
                        "title": it.title, "events": [e.to_dict() for e in events]}
                return 200, _j(read_state.unread_events(who, by_item,
                                                        limit=int(q.get("limit") or 50)))
            if path == "/api/file":
                data, ctype, name = self.store.read_attachment(q["p"], int(q["id"]))
                inline = "inline" if ctype.startswith("image/") else "attachment"
                return 200, data, ctype, {
                    "Content-Disposition": "%s; filename*=UTF-8''%s"
                    % (inline, _quote(name))}
            return 404, _j({"error": "not found"})
        except KeyError as e:
            return 404, _j({"error": "找不到：%s" % (e.args[0] if e.args else "")})
        except ValueError as e:
            return 400, _j({"error": str(e)})

    # ---------- POST ----------
    def post(self, raw_path: str, body: dict):
        path = urlparse(raw_path).path
        try:
            actor = self._actor(body)
            if path == "/api/settings":
                # 台账 #85：界面语言。只带 locale 的请求（设置页切语言）不碰用户名，
                # 免得把界面上还没保存的用户名清空；其它请求照旧
                try:
                    old_locale = self.settings.load().get("locale") or "zh-CN"
                except Exception:                  # noqa: BLE001
                    old_locale = "zh-CN"
                # 只保存请求里明确带的字段（局部 POST 不把其它字段清空）：
                # 切语言只带 locale，保存模板 / 只改用户名也互不干扰
                kw = {}
                if "user_name" in body:
                    kw["user_name"] = body.get("user_name")
                if "locale" in body:
                    kw["locale"] = body.get("locale")
                if "ledger_template" in body:      # 2026-12-06 #20：注入模板可编辑
                    kw["ledger_template"] = body.get("ledger_template")
                saved_data = self.settings.save(**kw)
                out = dict(saved_data)
                # 台账 #86 续：语言真正变化时同步已链接、软件管理的默认注入块；
                # 失败项只报原因、保留原文，不挡语言保存
                if "locale" in kw and saved_data.get("locale") != old_locale:
                    try:
                        if hasattr(self.store, "sync_agents_locale"):
                            out["locale_sync"] = self.store.sync_agents_locale(
                                saved_data.get("locale") or "zh-CN")
                        else:
                            out["locale_sync"] = {"locale": saved_data.get("locale"),
                                                  "skipped_custom": False, "checked": 0,
                                                  "updated": [], "failed": []}
                    except Exception as e:         # noqa: BLE001
                        out["locale_sync"] = {"locale": saved_data.get("locale"),
                                              "skipped_custom": False, "checked": 0,
                                              "updated": [], "failed": [],
                                              "error": str(e)[:200]}
                return 200, _j(out)
            if path == "/api/agents/sync_locale":
                # 台账 #86 续：失败项逐项重试（只同步已登记项目的默认注入块，不收路径 / 命令）
                code = str(body.get("code") or "").strip()
                loc = self._ledger_locale()
                if not hasattr(self.store, "sync_agents_locale"):
                    return 200, _j({"locale": loc, "skipped_custom": False,
                                    "checked": 0, "updated": [], "failed": []})
                res = self.store.sync_agents_locale(loc, only_code=code)
                return 200, _j(res)
            if path == "/api/item":
                project = str(body.get("project") or "").strip()
                if not project:
                    return 400, _j({"error": "缺 project（项目名 / 别名都行）"})
                p = self.projects.ensure(project)
                spark = bool(body.get("spark"))
                fields = {}
                if not spark:
                    for k in CREATE_FIELDS:
                        if k in body and body[k] not in (None, ""):
                            fields[k] = _tags(body[k]) if k == "tags" else body[k]
                    if fields.get("tags"):
                        # 台账 #75：建卡时用到还没建档的新标签，必须带描述一起建档
                        descs = body.get("tag_descriptions") or {}
                        if not isinstance(descs, dict):
                            raise ValueError("tag_descriptions 要是对象：{标签名: 一句描述}")
                        fields["tags"] = self.store.prepare_new_card_tags(
                            p.code, fields["tags"], descs)
                    if not str(fields.get("owner") or "").strip():
                        # 台账 #77（2026-12-15 用户定）：非 Spark 卡片必须有指派对象 —— 没传就默认
                        # 当前用户（设置里的用户名）；没设用户名就用这次的操作人；都没有就交给 core 报错
                        fields["owner"] = (self._ledger_owner()
                                           or (actor if actor and actor != "user" else ""))
                item = self.board.create(
                    p.code, str(body.get("title") or ""),
                    kind=self._kind_for(p.code, body.get("kind")),
                    actor=actor, spark=spark,
                    description=str(body.get("description") or ""),
                    owner=str(fields.get("owner") or ""))
                if not spark:
                    fields.pop("owner", None)          # owner 建卡时已经写进去了
                    if fields:
                        item = self.board.update(item.id, actor=actor,
                                                 project=p.code, **fields)
                # 2026-12-05 #7：建卡可以带附件 —— 落盘后作为第一条「更新」记进时间线
                files = [] if spark else (body.get("files") or [])
                if files:
                    ts = clock.now()
                    metas = self.store.add_attachments(item.id, files, actor=actor,
                                                       at=ts, project=p.code)
                    self.board.comment(item.id, "", actor=actor, attachments=metas,
                                       project=p.code)
                    item, _ = self.board.show(item.id, project=p.code)
                return 200, _j(self._item_dict(item))

            if path == "/api/item/update":
                iid = norm_item_id(body.pop("id", ""))
                project = str(body.pop("project", "") or "") or None
                fields = {k: v for k, v in body.items() if k not in ("actor", "tag_descriptions")}
                if "tags" in fields:
                    self._guard_agent_tags(actor, self._ledger_owner())
                    fields["tags"] = _tags(fields["tags"])
                if "links" in fields:
                    fields["links"] = _tags(fields["links"])
                if not fields:
                    return 400, _j({"error": "没有要改的字段"})
                if "kind" in fields:
                    item0, _ = self.board.show(iid, project=project)
                    project = item0.project
                    fields["kind"] = self._kind_for(project, fields["kind"])
                return 200, _j(self._item_dict(
                    self.board.update(iid, actor=actor, project=project, **fields)))

            if path == "/api/item/move":
                project = str(body.get("project") or "") or None
                item = self.board.move(norm_item_id(body["id"]), str(body["status"]),
                                       actor=actor, note=str(body.get("note") or ""),
                                       project=project)
                return 200, _j(self._item_dict(item))

            if path == "/api/item/read":
                # 台账 #36：把一张卡标记为「已读到此刻」（actor 名下；不进台账事件）
                project = str(body.get("project") or "") or None
                item, _evs = self.board.show(norm_item_id(body["id"]), project=project)
                ts = read_state.mark_read(actor, item.project, item.id)
                return 200, _j({"ok": True, "read_at": ts})

            if path == "/api/item/reattribute":
                # 更正署名：只追加 correction 事件（历史不可改写，见 2026-12-05 口径）
                try:
                    ev = self.board.reattribute(
                        norm_item_id(body.get("id", "")),
                        reason=str(body.get("reason") or ""),
                        project=str(body.get("project") or "") or None,
                        actor=self._actor(body))
                except ValueError as e:
                    return 400, _j({"error": str(e)})
                return 200, _j({"ok": True, "event": ev.to_dict()})

            if path == "/api/item/comment":
                iid = norm_item_id(body.get("id", ""))
                project = str(body.get("project") or "") or None
                text = str(body.get("text") or "").strip()
                files = body.get("files") or []
                changes = body.get("changes") or {}
                if not isinstance(changes, dict):
                    return 400, _j({"error": "changes 要是对象"})
                if "tags" in changes:
                    self._guard_agent_tags(actor, self._ledger_owner())
                    changes["tags"] = _tags(changes["tags"])
                if "links" in changes:
                    changes["links"] = _tags(changes["links"])
                if "kind" in changes:
                    item0, _ = self.board.show(iid, project=project)
                    project = item0.project
                    changes["kind"] = self._kind_for(project, changes["kind"])
                if not text and not files and not changes:
                    return 400, _j({"error": "更新要有文字、附件或字段改动"})
                ts = clock.now()
                metas = (self.store.add_attachments(iid, files, actor=actor, at=ts,
                                                    project=project) if files else [])
                if changes:
                    ev = self.board.journal(iid, project=project, actor=actor, text=text,
                                            attachments=metas, **changes)
                else:
                    ev = self.board.comment(iid, text, actor=actor, attachments=metas,
                                            project=project)
                return 200, _j({"ok": True, "event": ev.to_dict(),
                                "attachments": metas})

            if path == "/api/item/note":              # 老接口，保留给旧脚本
                self.board.note(norm_item_id(body["id"]), str(body.get("text") or ""),
                                actor=actor, project=str(body.get("project") or "") or None)
                return 200, _j({"ok": True})

            if path == "/api/project":
                # 台账 #84：新建仓库默认把当前用户加进成员（一个仓库至少有一个用户）→ 没设用户名不能建
                if not str(self.settings.user_name() or "").strip():
                    return 400, _j({"error": "还没设「我的用户名」：先在 设置 → 个人信息 里填好再新建仓库"
                                             "（新仓库默认把当前用户加进成员，一个仓库至少要有一个用户）"})
                # db 原样交给 MultiStore：目录 / 不存在的无扩展名路径 → <目录>/issues.db，
                # 带扩展名 → 当库文件。这里不再重复一套 isdir 判断。
                db = str(body.get("db") or "").strip() or None
                repo = str(body.get("repo") or body.get("repo_path") or "").strip()
                name = str(body.get("name") or body.get("code") or "").strip()
                p = self.projects.add(name, alias=str(body.get("alias") or ""),
                                      repo_path=repo, db_path=db)
                agents = str(body.get("agents_md") or "").strip()
                if repo or agents:
                    # 2026-12-06 #15：建项目时顺手链接仓库并注入 AGENTS.md
                    self.store.link_agents(p.code, repo=repo, agents_md=agents,
                                           template=self._ledger_template(),
                                           owner=self._ledger_owner(),
                                           locale=self._ledger_locale())
                return 200, _j(self._project_dict(p))

            if path == "/api/tag":
                token = str(body.get("project") or "").strip()
                name = str(body.get("name") or "").strip()
                if not token or not name:
                    return 400, _j({"error": "缺 project / name"})
                p = self.projects.ensure(token)   # 和建卡一样：项目没登记就顺手建
                desc = catalog_rules.clean_description(body.get("description"),
                                                       what="标签「%s」的描述" % name)
                self.store.add_tag(p.code, name, desc)
                return 200, _j({"ok": True, "name": name, "description": desc})

            if path == "/api/tag/remove":
                self._guard_user(actor, "标签清单（只能创建标签，不能删已有标签）")
                token = str(body.get("project") or "").strip()
                name = str(body.get("name") or "").strip()
                p = self.projects.get(token)
                self.store.remove_tag(p.code, name)
                return 200, _j({"ok": True, "name": name})

            if path == "/api/tag/description":
                # 台账 #75：用户给已有标签补 / 改一句简短描述
                self._guard_user(actor, "标签描述")
                token = str(body.get("project") or "").strip()
                name = str(body.get("name") or "").strip()
                if not token or not name:
                    return 400, _j({"error": "缺 project / name"})
                p = self.projects.get(token)
                desc = self.store.set_tag_description(p.code, name,
                                                      str(body.get("description") or ""))
                return 200, _j({"ok": True, "name": name, "description": desc})

            if path == "/api/type":
                self._guard_user(actor, "卡片类型")
                token = str(body.get("project") or "").strip()
                name = str(body.get("name") or "").strip()
                if not token or not name:
                    return 400, _j({"error": "缺 project / name"})
                p = self.projects.ensure(token)
                self.store.add_type(p.code, name, str(body.get("description") or ""))
                return 200, _j({"ok": True, "name": name,
                                "description": str(body.get("description") or "").strip()})

            if path == "/api/type/remove":
                self._guard_user(actor, "卡片类型")
                token = str(body.get("project") or "").strip()
                name = str(body.get("name") or "").strip()
                p = self.projects.get(token)
                self.store.remove_type(p.code, name)
                return 200, _j({"ok": True, "name": name})

            if path == "/api/type/description":
                # 台账 #75：用户在仓库设置里右键卡片类型「编辑描述…」
                self._guard_user(actor, "卡片类型")
                token = str(body.get("project") or "").strip()
                name = str(body.get("name") or "").strip()
                if not token or not name:
                    return 400, _j({"error": "缺 project / name"})
                p = self.projects.get(token)
                desc = self.store.set_type_description(p.code, name,
                                                       str(body.get("description") or ""))
                return 200, _j({"ok": True, "name": name, "description": desc})

            if path in ("/api/type/template/apply", "/api/type/template/save",
                        "/api/type/template/remove"):
                if path.endswith("/apply"):
                    # 应用模板会改卡片类型清单 → 仅用户
                    self._guard_user(actor, "卡片类型")
                    token = str(body.get("project") or "").strip()
                    if not token:
                        return 400, _j({"error": "缺 project"})
                    p = self.projects.get(token)
                    tpl_name = str(body.get("name") or body.get("template") or "").strip()
                    custom = self.settings.load().get("type_templates") or []
                    tpl = catalog_rules.find_template(tpl_name, custom)
                    if not tpl:
                        raise ValueError("模板不存在：%s" % tpl_name)
                    res = self.store.apply_type_template(p.code, tpl)
                    return 200, _j(dict({"ok": True}, **res))
                if path.endswith("/save"):
                    self._guard_user(actor, "卡片类型模板")
                    custom = list(self.settings.load().get("type_templates") or [])
                    tpl = catalog_rules.clean_template(body.get("name"), body.get("types"))
                    original = str(body.get("original") or "").strip()
                    if original:
                        hit = [i for i, t in enumerate(custom)
                               if str(t.get("name") or "") == original]
                        if not hit:
                            raise ValueError("模板不存在：%s" % original)
                        if tpl["name"] != original and any(
                                str(t.get("name") or "") == tpl["name"] for t in custom):
                            raise ValueError("模板名已经存在：%s" % tpl["name"])
                        custom[hit[0]] = tpl
                    else:
                        if any(str(t.get("name") or "") == tpl["name"] for t in custom):
                            raise ValueError("模板名已经存在：%s" % tpl["name"])
                        if len(custom) >= catalog_rules.MAX_CUSTOM_TEMPLATES:
                            raise ValueError("自定义模板最多 %d 个"
                                             % catalog_rules.MAX_CUSTOM_TEMPLATES)
                        custom.append(tpl)
                    self.settings.save(type_templates=custom)
                    saved = self.settings.load().get("type_templates") or []
                    return 200, _j({"ok": True, "name": tpl["name"],
                                    "templates": catalog_rules.all_templates(saved),
                                    "max_custom": catalog_rules.MAX_CUSTOM_TEMPLATES})
                # remove
                self._guard_user(actor, "卡片类型模板")
                tpl_name = str(body.get("name") or "").strip()
                if tpl_name == catalog_rules.DEFAULT_TEMPLATE_NAME:
                    raise ValueError("「%s」是内置模板，不能删除或修改"
                                     % catalog_rules.DEFAULT_TEMPLATE_NAME)
                custom = list(self.settings.load().get("type_templates") or [])
                keep = [t for t in custom if str(t.get("name") or "") != tpl_name]
                if len(keep) == len(custom):
                    raise ValueError("模板不存在：%s" % tpl_name)
                self.settings.save(type_templates=keep)
                saved = self.settings.load().get("type_templates") or []
                return 200, _j({"ok": True, "templates": catalog_rules.all_templates(saved),
                                "max_custom": catalog_rules.MAX_CUSTOM_TEMPLATES})

            if path in ("/api/user", "/api/user/rename", "/api/user/kind", "/api/user/remove"):
                # 台账 #84：全局用户池 —— 只由用户维护（AI Agent 一律拒）
                self._guard_user(actor, "用户池")
                name = str(body.get("name") or "").strip()
                if path == "/api/user":
                    if not name:
                        return 400, _j({"error": "缺 name"})
                    user = self.store.add_user(name, str(body.get("kind") or "user"))
                    return 200, _j({"ok": True, "user": user})
                if not name:
                    return 400, _j({"error": "缺 name"})
                if path == "/api/user/rename":
                    new_name = str(body.get("new_name") or "").strip()
                    if not new_name:
                        return 400, _j({"error": "缺 new_name"})
                    return 200, _j(dict({"ok": True}, **self.store.rename_user(name, new_name)))
                if path == "/api/user/kind":
                    kind = str(body.get("kind") or "").strip()
                    if not kind:
                        return 400, _j({"error": "缺 kind（user 普通用户 / agent AI Agent）"})
                    return 200, _j({"ok": True, "user": self.store.set_user_kind(name, kind)})
                return 200, _j(self.store.remove_user(name))

            if path == "/api/member":
                # 台账 #84：只能把用户池里已有的用户加进仓库（不能在仓库里凭空建新名字）
                token = str(body.get("project") or "").strip()
                name = str(body.get("name") or "").strip()
                if not token or not name:
                    return 400, _j({"error": "缺 project / name"})
                p = self.projects.ensure(token)
                final = self.store.add_member(p.code, name, at=clock.now())
                hit = next((m for m in self.store.list_members(p.code) if m["name"] == final), {})
                return 200, _j({"ok": True, "name": final, "kind": hit.get("kind", "user")})

            if path == "/api/member/remove":
                token = str(body.get("project") or "").strip()
                name = str(body.get("name") or "").strip()
                p = self.projects.get(token)
                self.store.remove_member(p.code, name)
                return 200, _j({"ok": True, "name": name})

            # 2026-12-05 #8：设置清单可拖动排序；order 必须正好是现有清单的全量新顺序
            if path in ("/api/type/reorder", "/api/tag/reorder", "/api/member/reorder"):
                if path.startswith("/api/type"):
                    self._guard_user(actor, "卡片类型")
                elif path.startswith("/api/tag"):
                    self._guard_user(actor, "标签清单（只能创建标签，不能改已有标签）")
                token = str(body.get("project") or "").strip()
                order = body.get("order")
                if not token or not isinstance(order, list):
                    return 400, _j({"error": "缺 project / order（数组）"})
                p = self.projects.get(token)
                fn = {"type": self.store.reorder_types,
                      "tag": self.store.reorder_tags,
                      "member": self.store.reorder_members}[path.split("/")[2]]
                return 200, _j({"ok": True, "order": fn(p.code, order)})

            # 2026-12-05 #14：标签 / 卡片类型改名，条目同步替换；台账 #76：新名已有 = 合并（标签和类型都是）
            if path in ("/api/tag/rename", "/api/type/rename"):
                if path.startswith("/api/tag"):
                    self._guard_user(actor, "标签清单（只能创建标签，不能改已有标签）")
                else:
                    self._guard_user(actor, "卡片类型")
                token = str(body.get("project") or "").strip()
                old = str(body.get("name") or "").strip()
                new = str(body.get("new_name") or "").strip()
                if not token or not old or not new:
                    return 400, _j({"error": "缺 project / name / new_name"})
                p = self.projects.get(token)
                if path.startswith("/api/tag"):
                    merged = (old != new
                              and any(t["name"] == new for t in self.store.list_tags(p.code)))
                    return 200, _j({"ok": True, "name": self.store.rename_tag(p.code, old, new),
                                    "merged": merged})
                merged = (old != new
                          and any(t["name"] == new for t in self.store.list_types(p.code)))
                return 200, _j({"ok": True, "name": self.store.rename_type(p.code, old, new),
                                "merged": merged})

            if path == "/api/attachment/reveal":
                project = str(body.get("project") or body.get("p") or "").strip()
                att_id = int(body.get("id") or 0)
                if not project or not att_id:
                    return 400, _j({"error": "缺 project / id"})
                target = self.store.attachment_path(project, att_id)
                if os.name == "nt":
                    subprocess.Popen(["explorer", "/select,", os.path.normpath(target)])
                else:
                    subprocess.Popen(["xdg-open", os.path.dirname(target)])
                return 200, _j({"ok": True, "path": target})

            if path == "/api/project/import":
                p = self.store.import_project(
                    str(body.get("dir") or body.get("folder") or ""),
                    alias=str(body.get("alias") or ""),
                    name=str(body.get("name") or ""))
                return 200, _j(self._project_dict(p))

            if path == "/api/project/remove":
                token = str(body.get("project") or body.get("code") or "").strip()
                row = self.store.ws_row(token)
                if not row:
                    return 404, _j({"error": "找不到项目 %s" % token})
                self.store.remove_project(row["code"])
                return 200, _j({"ok": True, "code": row["code"], "name": row["name"]})

            if path == "/api/project/update":
                p = self.projects.rename(str(body.get("code") or body.get("name") or ""),
                                         str(body.get("new_name") or ""))
                if body.get("alias") is not None:
                    alias = str(body.get("alias") or "").strip()
                    hit = self.store.ws_row(alias) if alias else None
                    if hit and hit["code"] != p.code:
                        raise ValueError("别名 %s 已经被别的项目占了" % alias)
                    self.store.set_project(p.code, alias=alias)
                return 200, _j(self._project_dict(self.projects.get(p.code)))

            # 2026-12-06 #15：链接 / 解除链接项目仓库的 AGENTS.md（注入 / 删除迭代说明）
            if path == "/api/project/link_agents":
                token = str(body.get("code") or body.get("project") or "").strip()
                if not token:
                    return 400, _j({"error": "缺 code"})
                p = self.projects.get(token)
                res = self.store.link_agents(
                    p.code, repo=str(body.get("repo") or ""),
                    agents_md=str(body.get("agents_md") or ""),
                    template=self._ledger_template(),
                    owner=self._ledger_owner(),
                    locale=self._ledger_locale())
                return 200, _j(dict(self._project_dict(self.projects.get(p.code)), **res))

            if path == "/api/project/unlink_agents":
                token = str(body.get("code") or body.get("project") or "").strip()
                if not token:
                    return 400, _j({"error": "缺 code"})
                p = self.projects.get(token)
                res = self.store.unlink_agents(p.code)
                return 200, _j(dict(self._project_dict(self.projects.get(p.code)), **res))

            return 404, _j({"error": "not found"})
        except KeyError as e:
            return 404, _j({"error": "找不到：%s" % (e.args[0] if e.args else "")})
        except ValueError as e:
            return 400, _j({"error": str(e)})


def _quote(s: str) -> str:
    from urllib.parse import quote
    return quote(str(s or "file"))
