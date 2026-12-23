# -*- coding: utf-8 -*-
"""多库路由：把「一个项目一个 sqlite」拼成同一个 Repository 接口。

口径（2026-12-03 用户）：
  · 项目库放在哪由用户挑（本地盘 / 云盘都行），上层不该知道有几个库、库在哪；
  · 条目编号**按项目**从 #1 递增，跨项目可以重号 —— 所以操作编号时必须带项目上下文；
  · 附件真身落在各库文件旁边的 `attachments/<编号>/` 下，跟库一起搬走；
  · 卡片类型 / 标签都是项目自己的清单。

台账 #84（2026-12-20 用户）：仓库成员不再各管各的 —— 用户先登记进**全局用户池**
（配置目录 settings.json 的 `members`，规则见 core/projects/members.py），仓库成员只能从池子里加 / 减；
每个仓库至少保留一个成员，新建仓库默认把当前用户加进去。启动时把各仓库已有成员并进池子（升级迁移）。
"""
from __future__ import annotations

import base64
import mimetypes
import os
import re

from core.items.attachments import unique_attachment_names
from core.items.model import Event, Item, norm_item_id
from core.projects import catalog as catalog_rules
from core.projects import members as member_rules
from core.projects.model import Project

from . import clock
from .sqlite_repo import SqliteStore
from .user_settings import UserSettings
from .workspaces import Workspaces
from . import ledger_inject

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico"}
MAX_FILE = 20 * 1024 * 1024          # 单个附件 20MB
MAX_TOTAL = 100 * 1024 * 1024        # 一次更新 100MB
_BADNAME = re.compile(r'[\x00-\x1f\\/:*?"<>|]')


def _safe_label(item_id: str) -> str:
    """条目编号 → 安全的文件夹名（`#12` → `12`）。"""
    return _BADNAME.sub("_", str(item_id).lstrip("#")).strip(" .") or "item"


def _safe_filename(name: str) -> str:
    out = _BADNAME.sub("_", os.path.basename(str(name or "file"))).strip(" .")
    return (out or "file")[:80]


class MultiStore:
    """Repository 协议的实现：内部持有 N 个 SqliteStore（一个项目一个库）。

    2026-12-04：全局编号总账（index.db / ItemIndex）已摘除 —— 编号改成项目内递增后它只剩
    「删项目时清一行」的副作用，纯僵尸数据。数据库文件由用户自己决定是否删除。
    """

    def __init__(self, workspaces: Workspaces | None = None, settings=None):
        self.ws = workspaces or Workspaces()
        # settings.json 跟 workspaces.json 放在同一个配置目录（默认 %LOCALAPPDATA%\BugTavern）。
        # 不直接用 UserSettings() 的全局缺省：测试里传的是临时目录的清单，设置也得落在那儿，
        # 不然启动时的用户池同步会去读写用户真实的 settings.json。
        self.settings = settings or UserSettings(os.path.join(
            os.path.dirname(os.path.abspath(self.ws.path)), "settings.json"))
        self._cache: dict[str, SqliteStore] = {}
        self.migrated = self._bootstrap_from_single_db()
        self.sync_user_pool()                  # 台账 #84：升级时把各仓库成员并进全局用户池

    # ---------- 一次性拆库（旧单库 → 每项目一个库）----------
    def _bootstrap_from_single_db(self) -> list[str]:
        """老版本所有项目挤在一个 bugtavern.db；清单还是空的就顺手拆开。

        可重复跑：只迁移清单里没有的项目，已有的不动。旧库原样留着当备份。
        """
        import sqlite3
        old_db = os.path.join(os.path.dirname(os.path.abspath(self.ws.path)), "bugtavern.db")
        if not os.path.exists(old_db):
            return []
        rows = self.ws.load()
        have = {r["code"].casefold() for r in rows}
        have |= self.ws.removed_codes()          # 用户移除过的项目别被旧单库再带回来
        try:
            c = sqlite3.connect(old_db)
            c.row_factory = sqlite3.Row
            names = {}
            try:
                for r in c.execute("SELECT code, name FROM projects"):
                    names[str(r["code"])] = r["name"] or str(r["code"])
            except sqlite3.Error:
                pass
            try:
                for r in c.execute("SELECT DISTINCT project FROM items"):
                    names.setdefault(str(r["project"]), str(r["project"]))
            except sqlite3.Error:
                pass
            todo = {k: v for k, v in names.items() if k.casefold() not in have}
            if not todo:
                c.close()
                return []
            moved = []
            for code, name in sorted(todo.items()):
                db = self.ws.default_db(code)
                os.makedirs(os.path.dirname(os.path.abspath(db)), exist_ok=True)
                dst = SqliteStore(db)
                dst_c = dst._conn()
                for r in c.execute("SELECT * FROM items WHERE project=?", (code,)):
                    cols = ", ".join(r.keys())
                    ph = ", ".join("?" * len(r.keys()))
                    dst_c.execute("INSERT OR REPLACE INTO items (%s) VALUES (%s)" % (cols, ph),
                                  tuple(r[k] for k in r.keys()))
                for t in ("events", "evidence"):
                    try:
                        src = c.execute("SELECT * FROM %s" % t).fetchall()
                    except sqlite3.Error:
                        continue
                    ids = {r["id"] for r in dst_c.execute("SELECT id FROM items")}
                    for r in src:
                        if r["item_id"] not in ids:
                            continue
                        cols = ", ".join(k for k in r.keys() if k != "rowid_")
                        vals = tuple(r[k] for k in r.keys() if k != "rowid_")
                        ph = ", ".join("?" * len(vals))
                        dst_c.execute("INSERT INTO %s (%s) VALUES (%s)" % (t, cols, ph), vals)
                dst._migrate(dst_c)          # 拷贝进来的老行也走一遍合并 / area→tags
                dst_c.commit()
                dst_c.close()
                self.ws.add(code, name, db)
                moved.append(code)
            c.close()
            return moved
        except Exception:                        # noqa: BLE001  拆库失败不能挡住启动
            return []

    # ---------- 内部 ----------
    def _store(self, code: str) -> SqliteStore:
        row = self.ws.get(code)
        if not row:
            raise KeyError("没有登记过项目 %s（先在界面上新建/导入项目）" % code)
        key, db = row["code"], row["db"]
        s = self._cache.get(key)
        if s is not None:
            return s
        s = SqliteStore(db)
        self._cache[key] = s
        return s

    def ws_row(self, token: str) -> dict | None:
        """按 代号 / 名字 / 别名 任一找到项目行（ASCII 不分大小写）。"""
        want = (token or "").strip().casefold()
        if not want:
            return None
        for r in self.ws.load():
            if want in (r["code"].casefold(), r["name"].casefold(), r["alias"].casefold()):
                return r
        return None

    def code_of_project(self, token: str) -> str:
        row = self.ws_row(token)
        if not row:
            raise KeyError("没有登记过项目 %s（先在界面上新建/导入项目）" % token)
        return row["code"]

    def _resolve_project(self, item_id: str,
                         project: str | None = None) -> tuple[str, str]:
        """编号 + 项目 → (项目代码, 规范编号)。

        带项目时直接查；不带项目时扫所有库，唯一命中才放行，多个项目重号就要求补项目。
        """
        iid = norm_item_id(item_id)
        if project:
            code = self.code_of_project(project)
            if self._store(code).get(iid) is None:
                raise KeyError("项目 %s 里找不到条目 %s" % (code, iid))
            return code, iid
        hits = []
        for code, st in self.all_stores():
            try:
                if st.get(iid):
                    hits.append(code)
            except Exception:                 # noqa: BLE001
                continue
        if len(hits) == 1:
            return hits[0], iid
        if not hits:
            raise KeyError("找不到条目 %s（编号不存在，或它的项目已被移出清单）" % iid)
        raise ValueError("编号 %s 在多个项目里都有：%s；请带项目（CLI -p / HTTP project=）"
                         % (iid, "、".join(hits)))

    def all_stores(self) -> list[tuple[str, SqliteStore]]:
        out = []
        for r in self.ws.load():
            try:
                out.append((r["code"], self._store(r["code"])))
            except Exception:                    # noqa: BLE001  某个库坏了不能拖垮其它项目
                continue
        return out

    def forget(self, code: str) -> None:
        self._cache.pop((code or ""), None)

    # ---------- 条目 ----------
    def next_id(self, project: str) -> str:
        code = self.code_of_project(project)
        return self._store(code).next_id(code)

    def save(self, item: Item) -> None:
        self._store(item.project).save(item)

    def update(self, item: Item) -> None:
        self._store(item.project).update(item)

    def get(self, item_id: str, project: str | None = None) -> Item | None:
        code, iid = self._resolve_project(item_id, project)
        return self._store(code).get(iid)

    def query(self, project=None, kind=None, statuses=None, owner=None,
              text=None, limit=None) -> list[Item]:
        if project:
            return self._store(self.code_of_project(project)).query(
                project=self.code_of_project(project), kind=kind, statuses=statuses,
                owner=owner, text=text, limit=limit)
        out: list[Item] = []
        for _code, st in self.all_stores():
            out.extend(st.query(kind=kind, statuses=statuses, owner=owner,
                                text=text, limit=limit))
        return out

    # ---------- 事件 ----------
    def add_event(self, item_id: str, event: Event, project: str | None = None) -> None:
        code, iid = self._resolve_project(item_id, project)
        self._store(code).add_event(iid, event)

    def events(self, item_id: str, project: str | None = None) -> list[Event]:
        code, iid = self._resolve_project(item_id, project)
        return self._store(code).events(iid)

    def feed(self, since: str = "", limit: int = 200) -> list[dict]:
        """跨项目的增量事件流：agent 定时读这个就知道「有什么新动静」。"""
        out: list[dict] = []
        for r in self.ws.load():
            try:
                st = self._store(r["code"])
            except Exception:                    # noqa: BLE001
                continue
            for e in st.events_since(since, limit):
                e["project"] = r["code"]
                e["project_name"] = r["name"]
                out.append(e)
        out.sort(key=lambda x: (x.get("at") or "", x.get("project") or "", x.get("item") or ""))
        return out[:int(limit)]

    # ---------- 标签（项目自己的清单；条目上的 tags 仍可自由写）----------
    def list_tags(self, project: str) -> list[dict]:
        """项目标签清单（设置里的顺序）+ 每个标签在用了多少条（含已结束）+ 描述。

        条目在用、但清单里没有的标签排在最后（按名字），保证不丢。
        """
        code = self.code_of_project(project)
        st = self._store(code)
        entries = st.list_tag_entries()
        catalog = [e["name"] for e in entries]
        desc = {e["name"]: e["description"] for e in entries}
        counts: dict[str, int] = {}
        for it in st.query():
            for t in it.tags:
                counts[t] = counts.get(t, 0) + 1
        extra = sorted(set(counts) - set(catalog))
        names = list(catalog) + extra
        return [{"name": n, "count": counts.get(n, 0), "catalog": n in catalog,
                 "description": desc.get(n, "")} for n in names]

    def add_tag(self, project: str, name: str, description: str = "") -> str:
        """建标签（台账 #75）：新建时必须写一句简短描述；Agent 也可以建，但优先复用已有。"""
        name = catalog_rules.clean_tag_name(name)
        desc = catalog_rules.clean_description(description, what="标签「%s」的描述" % name)
        code = self.code_of_project(project)
        st = self._store(code)
        if name not in st.list_tags() and not desc:
            raise ValueError("新建标签「%s」要写一句简短描述（说明它是干什么的）" % name)
        st.add_tag(name, desc)
        self._sync_agents(code)
        return name

    def remove_tag(self, project: str, name: str) -> None:
        name = (name or "").strip()
        code = self.code_of_project(project)
        st = self._store(code)
        used = [it.id for it in st.query() if name in it.tags]
        if used:
            raise ValueError("还有 %d 条在用标签「%s」，先把这些条目的标签取消" % (len(used), name))
        if not st.remove_tag(name):
            raise KeyError("标签不存在：%s" % name)
        self._sync_agents(code)

    def reorder_tags(self, project: str, names) -> list[str]:
        """按给定顺序重排标签清单；必须给全现有清单（条目在用、清单外的标签不参与）。"""
        code = self.code_of_project(project)
        st = self._store(code)
        want = [str(n).strip() for n in (names or [])]
        current = st.list_tags()
        if len(want) != len(current) or set(want) != set(current):
            raise ValueError("顺序清单要正好是现有的 %d 个标签：%s"
                             % (len(current), "、".join(current)))
        st.reorder_tags(want)
        self._sync_agents(code)
        return st.list_tags()

    def rename_tag(self, project: str, old: str, new: str) -> str:
        """标签改名（#14）：清单和所有条目一起换；pos 顺序不变。

        台账 #29：条目在用但不在清单里的标签也认（跟 remove_tag 的口径对齐）。
        台账 #76（2026-12-15 用户定）：新名和已有标签重名 → 两个标签合并（所有条目的旧标签换成
        那个已有标签，被改名的从清单删掉，已有标签的 pos 不变），不再拒绝。
        """
        old = (old or "").strip()
        new = catalog_rules.clean_tag_name(new)
        code = self.code_of_project(project)
        st = self._store(code)
        if old == new:
            return new
        if old not in st.list_tags() and not any(old in it.tags for it in st.query()):
            raise KeyError("标签不存在：%s" % old)
        st.rename_tag(old, new)
        self._sync_agents(code)
        return new

    def set_tag_description(self, project: str, name: str, description: str) -> str:
        """改标签的简短描述（允许清空；只改清单里的标签）。"""
        name = (name or "").strip()
        desc = catalog_rules.clean_description(description, what="标签「%s」的描述" % name)
        code = self.code_of_project(project)
        st = self._store(code)
        st.set_tag_description(name, desc)
        self._sync_agents(code)
        return desc

    def prepare_new_card_tags(self, project: str, tags, descriptions=None) -> tuple[str, ...]:
        """建卡用（台账 #75）：已有标签直接用；没建档的新标签必须带描述，顺手登记进清单。

        descriptions：{标签名: 一句描述}，来自 CLI --tag-desc / HTTP tag_descriptions。
        """
        code = self.code_of_project(project)
        st = self._store(code)
        want = [str(t).strip() for t in (tags or ()) if str(t).strip()]
        desc_map = {str(k).strip(): str(v)
                    for k, v in (descriptions or {}).items()}
        known = set(st.list_tags())
        added = False
        for t in want:
            if t in known:
                continue
            d = catalog_rules.clean_description(desc_map.get(t, ""),
                                                what="新标签「%s」的描述" % t)
            if not d:
                raise ValueError(
                    "新标签「%s」要写一句简短描述（CLI: --tag-desc 名字=描述；"
                    "HTTP: tag_descriptions）" % t)
            st.add_tag(t, d)
            known.add(t)
            added = True
        if added:
            self._sync_agents(code)
        return tuple(want)

    # ---------- 卡片类型（项目自己的清单）----------
    def list_types(self, project: str) -> list[dict]:
        code = self.code_of_project(project)
        st = self._store(code)
        entries = st.list_type_entries()
        catalog = [e["name"] for e in entries]
        desc = {e["name"]: e["description"] for e in entries}
        counts: dict[str, int] = {}
        for it in st.query():
            counts[it.kind] = counts.get(it.kind, 0) + 1
        extra = sorted(set(counts) - set(catalog))
        names = list(catalog) + extra
        return [{"name": n, "count": counts.get(n, 0), "catalog": n in catalog,
                 "description": desc.get(n, "")} for n in names]

    def add_type(self, project: str, name: str, description: str = "") -> str:
        """建卡片类型（台账 #75）：必须带一句描述；Agent 拦截在 CLI / HTTP 层。"""
        name = catalog_rules.clean_type_name(name)
        desc = catalog_rules.clean_description(description, required=True,
                                               what="卡片类型「%s」的描述" % name)
        code = self.code_of_project(project)
        self._store(code).add_type(name, desc)
        self._sync_agents(code)
        return name

    def remove_type(self, project: str, name: str) -> None:
        name = (name or "").strip()
        code = self.code_of_project(project)
        st = self._store(code)
        used = st.count_kind(name)
        if used:
            raise ValueError("还有 %d 条在用卡片类型「%s」，先把这些条目改类型" % (used, name))
        if len(st.list_types()) <= 1:
            raise ValueError("至少要保留一种卡片类型")
        if not st.remove_type(name):
            raise KeyError("卡片类型不存在：%s" % name)
        self._sync_agents(code)

    def reorder_types(self, project: str, names) -> list[str]:
        code = self.code_of_project(project)
        st = self._store(code)
        want = [str(n).strip() for n in (names or [])]
        current = st.list_types()
        if len(want) != len(current) or set(want) != set(current):
            raise ValueError("顺序清单要正好是现有的 %d 种卡片类型：%s"
                             % (len(current), "、".join(current)))
        st.reorder_types(want)
        self._sync_agents(code)
        return st.list_types()

    def rename_type(self, project: str, old: str, new: str) -> str:
        """卡片类型改名（#14）：清单和所有条目的 kind 一起换；pos 顺序不变。

        台账 #76（2026-12-15 用户定）：新名和已有卡片类型重名 → 两个类型合并（所有条目的旧类型
        换成那个已有类型，被改名的从清单删掉，已有类型的 pos 不变），不再拒绝。
        """
        old = (old or "").strip()
        new = catalog_rules.clean_type_name(new)
        code = self.code_of_project(project)
        st = self._store(code)
        if old == new:
            return new
        st.rename_type(old, new)
        self._sync_agents(code)
        return new

    def set_type_description(self, project: str, name: str, description: str) -> str:
        """改卡片类型的简短描述（允许清空；只改清单里的类型）。"""
        name = (name or "").strip()
        desc = catalog_rules.clean_description(description, what="卡片类型「%s」的描述" % name)
        code = self.code_of_project(project)
        st = self._store(code)
        st.set_type_description(name, desc)
        self._sync_agents(code)
        return desc

    def apply_type_template(self, project: str, template: dict | str) -> dict:
        """应用卡片类型模板（台账 #75）：只追加缺少的类型（带描述），已有的不动，同名跳过。

        template 可以传模板 dict（{name, types}）或模板名（从内置默认 + 自定义模板里找）。
        """
        if isinstance(template, str):
            tpl = catalog_rules.find_template(template, self.settings.load()
                                              .get("type_templates") or [])
            if not tpl:
                raise KeyError("模板不存在：%s" % template)
        else:
            tpl = template or {}
        code = self.code_of_project(project)
        st = self._store(code)
        add, skipped = catalog_rules.types_to_add(st.list_types(), tpl.get("types") or [])
        for item in add:
            name = catalog_rules.clean_type_name(item["name"])
            desc = catalog_rules.clean_description(item["description"], required=True,
                                                   what="类型「%s」的描述" % name)
            st.add_type(name, desc)
        if add:
            self._sync_agents(code)
        return {"template": tpl.get("name", ""),
                "added": [x["name"] for x in add],
                "skipped": skipped,
                "types": self.list_types(project)}

    # ---------- 用户池（全局，存 settings.json）----------
    def _pool(self) -> tuple[list[member_rules.User], str]:
        """(当前用户池, 我的用户名)。每次都从盘上读 —— CLI 和面板是两个进程，别信内存里的旧值。"""
        prefs = self.settings.load()
        me = str(prefs.get("user_name") or "")
        return member_rules.normalize_pool(prefs.get("members"), me), me

    def sync_user_pool(self) -> bool:
        """把各仓库的成员并进全局用户池（升级 / 导入后），没有成员的仓库补上当前用户。

        幂等：缺的才加（按普通用户），已有的类型不动；没变化就不写盘，返回这次有没有改。
        任何一步出错都不挡住启动 —— 老库 / 配置坏了照样能用，下次再并。
        """
        try:
            pool, me = self._pool()
            added = 0
            for row in self.ws.load():
                db = str(row.get("db") or "")
                if not db or not os.path.isfile(db):
                    continue                  # 库文件不在（挪走了 / 盘没挂上）：不碰，更不偷偷建空库
                try:
                    st = self._store(row["code"])
                    names = st.list_members()
                except Exception:             # noqa: BLE001  某个库坏了不能拖垮其它项目
                    continue
                pool, n = member_rules.merge_pool(pool, names)
                added += n
                if not names and me:
                    try:
                        member_rules.clean_member_name(me)
                    except ValueError:       # 老配置里的怪用户名（比如带逗号）：不往仓库里塞
                        continue
                    st.add_member(me, at=clock.now())
            if added:
                self.settings.save(members=member_rules.to_dicts(pool))
            return bool(added)
        except Exception:                     # noqa: BLE001  同步失败不能挡住启动
            return False

    def _projects_by_user(self) -> dict[str, list[str]]:
        """{用户名: [把它列为成员的仓库 code]}；库文件不在的仓库跳过。"""
        out: dict[str, list[str]] = {}
        for row in self.ws.load():
            db = str(row.get("db") or "")
            if not db or not os.path.isfile(db):
                continue
            try:
                names = self._store(row["code"]).list_members()
            except Exception:                 # noqa: BLE001
                continue
            for n in names:
                out.setdefault(n, []).append(row["code"])
        return out

    @staticmethod
    def _user_dict(u: member_rules.User, me: str, using: dict) -> dict:
        return {"name": u.name, "kind": u.kind, "kind_label": member_rules.kind_label(u.kind),
                "self": bool(me) and u.name == me, "projects": list(using.get(u.name, ()))}

    def list_users(self) -> list[dict]:
        """全局用户池：名字 / 类型 / 是不是我 / 是哪些仓库的成员。"""
        pool, me = self._pool()
        using = self._projects_by_user()
        return [self._user_dict(u, me, using) for u in pool]

    def add_user(self, name, kind: str = member_rules.KIND_USER) -> dict:
        """往用户池里加一位（只进池子，不自动进任何仓库）。"""
        pool, me = self._pool()
        pool = member_rules.add_user(pool, name, kind)
        self.settings.save(members=member_rules.to_dicts(pool))
        return self._user_dict(member_rules.find_user(pool, name), me, self._projects_by_user())

    def set_user_kind(self, name, kind) -> dict:
        """改类型（普通用户 ↔ AI Agent）；所有仓库成员的类型跟着变。"""
        pool, me = self._pool()
        pool = member_rules.set_user_kind(pool, name, kind, self_name=me)
        self.settings.save(members=member_rules.to_dicts(pool))
        return self._user_dict(member_rules.find_user(pool, name), me, self._projects_by_user())

    def remove_user(self, name) -> dict:
        """从用户池删一位：我的用户名、还是仓库成员的都不能删；已指派给这个人的卡片保留 owner 原文。"""
        name = str(name or "").strip()
        pool, me = self._pool()
        shown = {r["code"]: r["name"] for r in self.ws.load()}
        refs = [shown.get(c, c) for c in self._projects_by_user().get(name, ())]
        pool = member_rules.remove_user(pool, name, self_name=me, in_projects=refs)
        self.settings.save(members=member_rules.to_dicts(pool))
        return {"ok": True, "name": name}

    # ---------- 仓库成员（各库 members 表；只能引用用户池里的名字）----------
    def list_members(self, project: str) -> list[dict]:
        """仓库成员清单（类型取自用户池）+ 每人当前被指派了多少条（含已结束）。"""
        code = self.code_of_project(project)
        st = self._store(code)
        catalog = st.list_members()
        kinds = member_rules.member_kinds(self._pool()[0], catalog)
        counts: dict[str, int] = {}
        for it in st.query():
            if it.owner:
                counts[it.owner] = counts.get(it.owner, 0) + 1
        return [{"name": n, "kind": kinds[n], "kind_label": member_rules.kind_label(kinds[n]),
                 "count": counts.get(n, 0)} for n in catalog]

    def add_member(self, project: str, name: str, at: str = "") -> str:
        """把用户池里**已有**的用户加进仓库成员（台账 #84：不能在这里凭空建新名字）。重复加 = 幂等。"""
        name = str(name or "").strip()
        pool, _me = self._pool()
        if member_rules.find_user(pool, name) is None:
            raise ValueError("用户「%s」不在用户池里；先在 设置 → 用户管理 里新增"
                             "（CLI: bt user add \"%s\"）" % (name, name))
        self._store(self.code_of_project(project)).add_member(name, at=at)
        return name

    def remove_member(self, project: str, name: str) -> None:
        """从仓库成员清单摘掉；已经指派给这个人的卡片保留 owner 原文。每个仓库至少保留一个成员。"""
        name = str(name or "").strip()
        code = self.code_of_project(project)
        st = self._store(code)
        current = st.list_members()
        if name not in current:
            raise KeyError("仓库成员不存在：%s" % name)
        row = self.ws_row(code) or {}
        member_rules.check_removable(current, name, row.get("name") or code)
        st.remove_member(name)

    def rename_user(self, old, new) -> dict:
        """在用户池里给一位用户改名（台账 #84）：所有仓库的成员 + 所有卡片的指派一起换。

        · 新名字没人用 → 原位改名（成员位置 / 类型不变）；
        · 新名字已经有主 → 两个用户**合并**（被改名的删掉，已有的位置 / 类型不变，同 #76 标签口径）；
        · 改的是我的用户名 → 设置里的 user_name 跟着换（只能并进普通用户，core 拦）；
        · 返回 {"name": 最终名字, "merged": 是否合并}。
        """
        old = str(old or "").strip()
        new_in = str(new or "").strip()
        pool, me = self._pool()
        renamed, merged = member_rules.rename_user(pool, old, new_in, self_name=me)
        new = member_rules.clean_member_name(new_in)
        if new == old:
            return {"name": new, "merged": False}
        for row in self.ws.load():
            db = str(row.get("db") or "")
            if not db or not os.path.isfile(db):
                continue                  # 库文件不在：跳过，不偷偷建空库
            self._store(row["code"]).merge_member(old, new)
        if old == me:
            # 改的是我的用户名：用户名和池子一次写盘（合并进别人时用户名也换成最终的）
            self.settings.save(members=member_rules.to_dicts(renamed), user_name=new)
        else:
            self.settings.save(members=member_rules.to_dicts(renamed))
        return {"name": new, "merged": bool(merged)}

    def reorder_members(self, project: str, names) -> list[str]:
        code = self.code_of_project(project)
        st = self._store(code)
        want = [str(n).strip() for n in (names or [])]
        current = st.list_members()
        if len(want) != len(current) or set(want) != set(current):
            raise ValueError("顺序清单要正好是现有的 %d 个成员：%s"
                             % (len(current), "、".join(current)))
        st.reorder_members(want)
        return st.list_members()

    # ---------- 附件 ----------
    def add_attachments(self, item_id: str, files, actor: str = "user",
                        at: str = "", project: str | None = None) -> list[dict]:
        """把上传的文件写进库旁边的 attachments/<编号>/，返回可存进事件里的元数据。

        files 每项：{"name": 文件名, "data": bytes 或 base64 字符串, "mime": 可选}
        """
        code, iid = self._resolve_project(item_id, project)
        st = self._store(code)
        base = os.path.dirname(os.path.abspath(st.path))
        label = _safe_label(iid)
        folder = os.path.join(base, "attachments", label)
        os.makedirs(folder, exist_ok=True)
        seq = len(st.list_attachments(iid))
        metas: list[dict] = []
        total = 0
        # 先全部校验、算好名字，再落盘（中途出错不会留下写了一半的附件）。
        batch: list[tuple[str, bytes, str]] = []
        for f in files or ():
            name = _safe_filename(f.get("name") or "file")
            data = f.get("data")
            if isinstance(data, str):
                try:
                    data = base64.b64decode(data)
                except Exception as e:            # noqa: BLE001
                    raise ValueError("附件 %s 的 base64 解不开：%s" % (name, e))
            if not data:
                continue
            if len(data) > MAX_FILE:
                raise ValueError("附件 %s 超过 20MB，先压缩再传" % name)
            total += len(data)
            if total > MAX_TOTAL:
                raise ValueError("一次更新最多带 100MB 附件")
            batch.append((name, data, str(f.get("mime") or "")))
        # 台账 #60 二轮：一条更新内附件名唯一（粘贴图全叫 image.png → image-2.png…），
        # 规则在 core；UI 加入待传列表时按同一规则起名，这里是给 CLI / API 调用方兜底。
        final_names = unique_attachment_names([b[0] for b in batch])
        for (name, data, mime_in), uniq in zip(batch, final_names):
            seq += 1
            stored = "%02d_%s" % (seq, uniq)
            with open(os.path.join(folder, stored), "wb") as fh:
                fh.write(data)
            rel = "attachments/%s/%s" % (label, stored)
            mime = str(mime_in or mimetypes.guess_type(name)[0] or "")
            ext = os.path.splitext(name)[1].lower()
            is_image = mime.startswith("image/") or ext in IMAGE_EXT
            att_id = st.add_attachment(iid, uniq, rel, mime, len(data), is_image, at, actor)
            metas.append({"id": att_id, "name": uniq, "size": len(data),
                          "is_image": is_image, "mime": mime,
                          "url": self._url(code, att_id)})
        return metas

    def list_attachments(self, item_id: str, project: str | None = None) -> list[dict]:
        code, iid = self._resolve_project(item_id, project)
        out = []
        for a in self._store(code).list_attachments(iid):
            a.pop("rel_path", None)
            a["url"] = self._url(code, a["id"])
            out.append(a)
        return out

    def attachments_for_items(self, items) -> dict[tuple[str, str], list[dict]]:
        """总览用：一次取回一批条目的附件，按项目分组各发一条 SQL。

        台账 #69（2026-12-11）：/api/board 原来对每条调一次 list_attachments —
        每次 new 一个 sqlite 连接（≈3ms），96 条实测 308ms；改成按项目一次查完，
        同一个库 96 条约 3ms。返回 {(project_code, item_id): [附件...]}。
        """
        by_proj: dict[str, list[str]] = {}
        for it in items:
            by_proj.setdefault(it.project, []).append(it.id)
        out: dict[tuple[str, str], list[dict]] = {}
        for code, ids in by_proj.items():
            got = self._store(code).attachments_for_items(ids)
            for iid, alist in got.items():
                for a in alist:
                    a.pop("rel_path", None)
                    a["url"] = self._url(code, a["id"])
                out[(code, iid)] = alist
        return out

    def attachment_path(self, project: str, att_id: int) -> str:
        """附件真身的绝对路径；路径越界或文件不存在都拒绝（给「打开所在文件夹」用）。"""
        code = self.code_of_project(project)
        st = self._store(code)
        att = st.get_attachment(int(att_id))
        if not att:
            raise KeyError("找不到附件 %s" % att_id)
        base = os.path.dirname(os.path.abspath(st.path))
        path = os.path.abspath(os.path.join(base, att["rel_path"]))
        if not path.startswith(base + os.sep) or not os.path.isfile(path):
            raise KeyError("附件文件不见了：%s" % att["rel_path"])
        return path

    def read_attachment(self, project: str, att_id: int) -> tuple[bytes, str, str]:
        """(字节, mime, 文件名)。路径越界直接拒绝。"""
        code = self.code_of_project(project)
        st = self._store(code)
        att = st.get_attachment(int(att_id))
        if not att:
            raise KeyError("找不到附件 %s" % att_id)
        path = self.attachment_path(project, att_id)
        with open(path, "rb") as f:
            data = f.read()
        return data, (att["mime"] or "application/octet-stream"), att["name"]

    @staticmethod
    def _url(code: str, att_id: int) -> str:
        from urllib.parse import quote
        return "/api/file?p=%s&id=%d" % (quote(code), int(att_id))

    # ---------- 项目清单（以 workspaces.json 为准）----------
    def add_project(self, p: Project, db_path: str | None = None) -> str:
        """新建项目 = 建一个独立库文件 + 登记，返回库文件绝对路径。

        db_path 给了就用它（用户自己挑的目录，可指向云盘）；没给就落在配置目录下。
        `--db` 传一个**还不存在、又没有扩展名**的路径时按目录处理：先建目录，
        再在里面建 `issues.db`（2026-12-05 #3：以前会把文件夹名当库文件）。
        带扩展名的路径按库文件处理。
        """
        if self.ws.get(p.code):
            raise ValueError("项目 %s 已存在" % p.code)
        db = self._resolve_db_target(db_path) if db_path else self.ws.default_db(p.code)
        os.makedirs(os.path.dirname(os.path.abspath(db)), exist_ok=True)
        SqliteStore(db)                             # 建库建表（构造里就跑 SCHEMA）
        self.ws.add(p.code, p.name or p.code, db, alias=p.alias, repo=p.repo_path)
        self.forget(p.code)
        self._add_default_member(p.code)
        return os.path.abspath(db)

    def _add_default_member(self, code: str) -> None:
        """台账 #84：新建仓库默认把当前用户（设置里的用户名）加进成员；没设用户名就不加。"""
        name = str(self.settings.user_name() or "").strip()
        if not name:
            return
        try:
            name = member_rules.clean_member_name(name)
        except ValueError:                          # 老配置里的怪用户名：不往仓库里塞
            return
        self._store(code).add_member(name, at=clock.now())

    @staticmethod
    def _resolve_db_target(db_path: str) -> str:
        """`--db` / `db` 参数 → 真正的库文件路径。

        · 已存在的目录 → 目录/issues.db
        · 已存在的文件 → 原样当库文件（老用法）
        · 不存在且无扩展名 → 当目录：先建目录，再在里面建 issues.db
        · 不存在但有扩展名 → 当库文件（父目录不存在会补建）
        """
        path = os.path.abspath(os.path.expanduser(str(db_path).strip()))
        if os.path.isdir(path):
            return os.path.join(path, "issues.db")
        if os.path.exists(path):
            return path
        if not os.path.splitext(path)[1]:
            return os.path.join(path, "issues.db")
        return path

    def get_project(self, code: str) -> Project | None:
        r = self.ws_row(code)
        if not r:
            return None
        return Project(code=r["code"], name=r["name"], alias=r["alias"],
                       repo_path=r.get("repo", ""))

    def list_projects(self) -> list[Project]:
        out = []
        for r in self.ws.load():
            out.append(Project(code=r["code"], name=r["name"], alias=r["alias"],
                               repo_path=r.get("repo", "")))
        return out

    def rename_project(self, code: str, name: str) -> None:
        row = self.ws_row(code)
        if not row:
            raise KeyError("没有登记过项目 %s" % code)
        self.ws.update(row["code"], name=name)

    def set_project(self, code: str, **kw) -> dict | None:
        row = self.ws_row(code)
        if not row:
            return None
        hit = self.ws.update(row["code"], **kw)
        self.forget(row["code"])
        return hit

    def remove_project(self, code: str) -> bool:
        """只从清单里摘掉，不动用户磁盘上的库文件（数据是用户的，删文件得他自己动手）。

        2026-12-06 #15：如果项目链接过 AGENTS.md，移除时把自动注入的那段说明删掉。
        """
        row = self.ws_row(code)
        if not row:
            return False
        agents = str(row.get("agents_md") or "")
        if agents:
            try:
                ledger_inject.remove(agents)
            except OSError:
                pass                              # 注入文件坏了也不能挡住移除项目
        self.ws.remove(row["code"])
        self.forget(row["code"])
        return True

    # ---------- AGENTS.md 自动注入（#15）----------
    def _sync_agents(self, code: str) -> None:
        """类型 / 标签变动后，用当前模板原位重写已链接的 AGENTS.md 注入块（#75）。

        没链接、或块已被手工删掉的不动；块外内容一个字不改。写失败不挡住清单操作。
        台账 #86 续：按设置里的界面语言渲染三语默认模板 / 清单。
        """
        row = self.ws_row(code)
        if not row:
            return
        agents = str(row.get("agents_md") or "")
        if not agents:
            return
        try:
            if not ledger_inject.has_block(agents):
                return
            prefs = self.settings.load() or {}
            ledger_inject.inject(
                agents, row["code"], row.get("db", ""),
                template=prefs.get("ledger_template") or "",
                owner=prefs.get("user_name") or "",
                types=self.list_types(row["code"]), tags=self.list_tags(row["code"]),
                locale=prefs.get("locale") or "zh-CN")
        except (OSError, ValueError):
            pass

    def link_agents(self, project: str, repo: str = "", agents_md: str = "",
                    template: str = "", owner: str = "", locale: str = "zh-CN") -> dict:
        """链接项目仓库的 AGENTS.md 并注入迭代说明；agents_md 空 = 解除链接（不注入）。

        template：注入模板（调用方从设置里带进来，见 #20）；空 = 内置默认（按 locale）。
        owner：汇报对象（设置里的用户名，2026-12-08 #40）。
        locale：界面语言（台账 #86 续；默认简体）。
        """
        row = self.ws_row(project)
        if not row:
            raise KeyError("没有登记过项目 %s" % project)
        repo = str(repo or "").strip()
        path = str(agents_md or "").strip()
        if not path and repo:
            path = os.path.join(repo, "AGENTS.md")
        if path:
            ledger_inject.inject(path, row["code"], row.get("db", ""),
                                 template=template, owner=owner,
                                 types=self.list_types(row["code"]),
                                 tags=self.list_tags(row["code"]), locale=locale)
        else:
            old = str(row.get("agents_md") or "")
            if old:
                ledger_inject.remove(old)
        hit = self.ws.update(row["code"], repo=repo, agents_md=path) or {}
        return {"repo": hit.get("repo", ""), "agents_md": hit.get("agents_md", ""),
                "injected": bool(path)}

    def sync_agents_locale(self, target_locale: str, only_code: str = "") -> dict:
        """切语言后把已链接且由软件管理的默认注入块同步到 target_locale（台账 #86 续）。

        只用内置默认模板的项目参与；存了自定义模板时整项跳过（不重置 / 不改写手写模板，
        连历史默认块也不动）。每个块只在确认是自动生成时替换标记之间内容，失败保留原文并逐项报原因；
        不挡住语言保存。返回 {locale, skipped_custom, checked, updated, failed}。
        """
        try:
            prefs = self.settings.load() or {}
        except Exception:                          # noqa: BLE001
            prefs = {}
        locale = str(target_locale or "zh-CN")
        custom_active = bool(str(prefs.get("ledger_template") or "").strip())
        owner = prefs.get("user_name") or ""
        rows = self.ws.load()
        if only_code:
            rows = [r for r in rows if str(r.get("code") or "") == only_code]
            if not rows:
                raise KeyError("没有登记过项目 %s" % only_code)
        if custom_active:
            # 自定义模板生效时严格不改写任何注入块（即使是历史默认块），也不提示失败
            return {"locale": locale, "skipped_custom": True, "checked": 0,
                    "updated": [], "failed": []}
        checked = 0
        updated = []
        failed = []
        for row in rows:
            path = str(row.get("agents_md") or "").strip()
            if not path:
                continue
            code = str(row.get("code") or "")
            name = str(row.get("name") or code)
            try:
                types = self.list_types(code)
                tags = self.list_tags(code)
            except Exception:                      # noqa: BLE001
                types, tags = None, None
            res = ledger_inject.sync_block_locale(
                path, code, row.get("db", ""), owner=owner, types=types, tags=tags,
                target_locale=locale)
            if res.get("ok"):
                if res.get("reason") == "no_block":
                    continue
                checked += 1
                if res.get("changed"):
                    updated.append(code)
            else:
                checked += 1
                failed.append({"code": code, "name": name,
                               "reason": res.get("reason") or "write_failed"})
        return {"locale": locale, "skipped_custom": False, "checked": checked,
                "updated": updated, "failed": failed}

    def unlink_agents(self, project: str) -> dict:
        """解除 AGENTS.md 链接并删掉注入块；项目本身的库文件不动。"""
        row = self.ws_row(project)
        if not row:
            raise KeyError("没有登记过项目 %s" % project)
        old = str(row.get("agents_md") or "")
        if old:
            ledger_inject.remove(old)
        hit = self.ws.update(row["code"], agents_md="") or {}
        return {"repo": hit.get("repo", ""), "agents_md": "", "injected": False}

    # ---------- 导入已有文件夹（Obsidian 式：链接 / 取消链接）----------
    def import_project(self, folder: str, alias: str = "", name: str = "") -> Project:
        """把一个**已有项目文件夹**链接进来（只导入，不建库）。

        · 文件夹里必须有 `issues.db`；没有就报错 —— 建库是「新建项目」的事，
          导入和新建不混用。
        · 沿用库里条目的项目代码 / 显示名，不搬任何文件；
          编号按该项目自己的库从 #1 起（导入时自动跑一次迁移）。
        · 只登记清单；取消链接走 `remove_project`，同样不删文件。
        """
        folder = os.path.abspath((folder or "").strip())
        if not folder or not os.path.isdir(folder):
            raise ValueError("文件夹不存在：%s" % (folder or "（空）"))
        db = os.path.join(folder, "issues.db")
        if not os.path.isfile(db):
            raise ValueError("这个文件夹里没有 issues.db；导入只链接已有项目，"
                             "新建项目请用「新建」并指定存放文件夹")
        for r in self.ws.load():
            if os.path.normcase(os.path.abspath(r["db"])) == os.path.normcase(db):
                raise ValueError("这个文件夹已经导入过：%s（%s）" % (r["name"], r["code"]))
        db_code, db_name = self._inspect_project_db(db)
        base = os.path.basename(folder.rstrip("\\/")) or "project"
        code = db_code or (name or "").strip() or base
        hit = self.ws_row(code)
        if hit:
            raise ValueError("项目标识 %s 和现有项目 %s（%s）撞名 / 撞别名"
                             % (code, hit["name"], hit["code"]))
        if alias and self.ws_row(alias):
            raise ValueError("别名 %s 已经被别的项目占了" % alias)
        display = (name or "").strip() or db_name or code
        if display != code and self.ws_row(display):
            display = code                       # 显示名撞车就退回用代码
        self.ws.add(code, display, db, alias=alias)
        self.forget(code)
        try:
            SqliteStore(db)                      # 打开即跑迁移：类型清单 + 项目内编号
        except Exception:                        # noqa: BLE001  导入失败别留半截登记
            self.ws.remove(code, tombstone=False)
            self.forget(code)
            raise
        self.forget(code)
        self.sync_user_pool()                    # 台账 #84：导入库里的成员并进用户池（空成员补当前用户）
        return self.get_project(code)

    @staticmethod
    def _inspect_project_db(db: str) -> tuple[str, str]:
        """读导入库里的项目代码 / 显示名（单项目库才收）。"""
        import sqlite3
        try:
            c = sqlite3.connect(db)
            c.row_factory = sqlite3.Row
        except sqlite3.Error as e:                # noqa: BLE001
            raise ValueError("打不开库文件 %s：%s" % (db, e))
        try:
            try:
                codes = sorted({str(r["project"]) for r in
                                c.execute("SELECT DISTINCT project FROM items") if r["project"]})
            except sqlite3.Error:
                codes = []
            if len(codes) > 1:
                raise ValueError("这个库里有多个项目（%s），不是单项目库，先拆库再导入"
                                 % "、".join(codes[:5]))
            code = (codes[0] or "").strip() if codes else ""
            name = ""
            if code:
                try:
                    row = c.execute("SELECT name FROM projects WHERE code=?", (code,)).fetchone()
                    if row and row["name"]:
                        name = str(row["name"])
                except sqlite3.Error:
                    pass
            return code, name
        finally:
            c.close()

    def projects(self) -> list[tuple[str, str]]:
        return [(r["code"], r["name"]) for r in self.ws.load()]

    def project_names(self) -> dict[str, str]:
        return {r["code"]: r["name"] for r in self.ws.load()}
