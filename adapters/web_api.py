# -*- coding: utf-8 -*-
"""☆外部：JSON API（路径 → core 用例）。UI、CLI、AI Agent 都走这里。

给 agent 的说明见 `AGENT_API.md`：
 GET /api/feed?since=<ISO>&limit= 读增量事件流
 GET /api/item?id= 读一条（含时间线 + 附件）
 POST /api/item/comment 写一条更新（文字 + base64 附件）
 POST /api/item 记一条新条目
 POST /api/item/move 改状态
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import secrets
import subprocess
import threading
from urllib.parse import parse_qs, quote as _urlquote, unquote, urlparse

from adapters import auth as auth_mod
from adapters import clock
from adapters import data_dir as data_dir_mod
from adapters import read_state
from adapters.sqlite_repo import data_dir
from adapters.user_settings import UserSettings
from adapters.workspaces import default_repo_parent
from core import __version__
from core.items import DEFAULT_KIND, LABELS, PRIORITIES, STATUSES
from core.items.model import norm_item_id
from core.items.states import ALLOWED
from core.items.use_case import ItemBoard
from core.projects import catalog as catalog_rules
from core.projects import members as member_rules
from core.projects import permissions as perm_rules
from core.projects.use_case import ProjectBook
from core.reports.use_case import Reporter

# 周报端点参数严格 YYYY-MM-DD（Python 3.11 的 date.fromisoformat 还会接受
# 紧凑写法 20261227、周日期 2026-W52-1 等，契约只认 YYYY-MM-DD，格式不对一律 400）。
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

CREATE_FIELDS = ("priority", "description", "owner", "due", "tags", "links")
SESSION_COOKIE = "bt_user"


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
        # 跟 MultiStore 共用同一份设置（用户池也在里面）；老仓储 / 测试注入时自建
        self.settings = getattr(store, "settings", None) or UserSettings()
        # 会话按服务实例 boot 隔离 —— 重启 / 新实例后旧令牌一律失效（须重新验证密码）
        self._boot_id = secrets.token_hex(16)
        try:
            self.settings.clear_other_sessions(self._boot_id)
        except Exception:                          # noqa: BLE001
            pass
        # 请求级跨进程数据目录锁 + 旧连接重定位
        self._bind_lock = threading.Lock()
        self._resolved_store = bool(getattr(store, "resolved_data_dir", False))
        self._bound_dir = data_dir_mod.store_data_dir(store)
        # 这个进程启动时加载的代码是哪一版（/api/health 的 code）；之后磁盘上再改就是 code_now
        try:
            from adapters import code_version
            self.code_start = code_version.backend()
        except Exception:                        # noqa: BLE001
            self.code_start = ""

    # ---------- 内部 ----------
    @staticmethod
    def _header(headers, name: str) -> str:
        if not headers:
            return ""
        low = str(name).lower()
        for k, v in dict(headers).items():
            if str(k).lower() == low:
                return str(v or "")
        return ""

    @staticmethod
    def _cookie(headers, name: str) -> str:
        raw = Api._header(headers, "Cookie")
        for part in raw.split(";"):
            if "=" not in part:
                continue
            k, v = part.split("=", 1)
            if k.strip() == name:
                try:
                    return unquote(v.strip())
                except Exception:                  # noqa: BLE001
                    return v.strip()
        return ""

    @staticmethod
    def _cookie_header(name: str, value: str, max_age: int | None = None) -> str:
        parts = ["%s=%s" % (name, _urlquote(str(value or ""))), "Path=/", "SameSite=Lax",
                 "HttpOnly"]
        if max_age is not None:
            parts.append("Max-Age=%d" % int(max_age))
        return "; ".join(parts)

    def _pool_state(self):
        prefs = self.settings.load()
        me = str(prefs.get("user_name") or "")
        pool = member_rules.normalize_pool(prefs.get("members"), me)
        admin = str(prefs.get("system_admin") or "")
        return pool, me, admin

    def _session_cookie(self, headers) -> str:
        """浏览器会话 Cookie 里的原始值（不透明令牌，或旧版直接写的用户名）。"""
        return self._cookie(headers, SESSION_COOKIE).strip()

    def _has_password(self, name: str) -> bool:
        try:
            return bool(self.settings.has_password(str(name or "").strip()))
        except Exception:                          # noqa: BLE001
            return False

    def _issue_session(self, name: str) -> str:
        """给已验证的身份发一个随机会话令牌（系统库只存令牌哈希）。"""
        token = auth_mod.new_session_token()
        self.settings.create_session(auth_mod.token_hash(token), name, self._boot_id,
                                     clock.now())
        return token

    def _drop_session(self, headers) -> None:
        raw = self._session_cookie(headers)
        if not raw:
            return
        try:
            self.settings.delete_session(auth_mod.token_hash(raw))
        except Exception:                          # noqa: BLE001
            pass

    def _session_lookup(self, headers) -> tuple[str, bool]:
        """Cookie → (用户名, 是否不透明令牌会话)；无效 / 旧用户名 Cookie 对应受保护账户返回空。"""
        raw = self._session_cookie(headers)
        if not raw:
            return "", False
        try:
            pool, _me, _admin = self._pool_state()
        except Exception:                          # noqa: BLE001
            return "", False
        try:
            user = self.settings.session_user(auth_mod.token_hash(raw), self._boot_id)
        except Exception:                          # noqa: BLE001
            user = ""
        if user and perm_rules.is_regular(pool, user):
            return user, True
        # 旧版 Cookie 直接写用户名：只对没有设置密码的普通用户兼容；受保护账户一律无效
        if perm_rules.is_regular(pool, raw) and not self._has_password(raw):
            return raw, False
        return "", False

    def _explicit_actor(self, headers=None, query=None, body=None) -> str:
        b = body if isinstance(body, dict) else {}
        q = query if isinstance(query, dict) else {}
        return (str(b.get("actor") or "").strip()
                or str(q.get("actor") or "").strip()
                or self._header(headers, "X-BT-Actor").strip())

    def _actor_requires_password(self, name: str) -> bool:
        """该名字是池内普通用户且已设置登录密码：仅凭用户名声明身份不可行。"""
        try:
            pool, _me, _admin = self._pool_state()
        except Exception:                          # noqa: BLE001
            return False
        return perm_rules.is_regular(pool, name) and self._has_password(name)

    def _session_actor(self, headers) -> str:
        """会话 Cookie 对应的当前登录用户；Cookie 无效 / 受保护账户的旧用户名 Cookie 返回空串。

 重要：只要带了 bt_user Cookie，就走会话通道，绝不退回显式 actor 或全局记住的
 user_name —— 否则 bob 的页面带了 stale 的 ?actor=alice 就会变成 alice 的身份。
        """
        return self._session_lookup(headers)[0]

    def _guard_actor_override(self, headers=None, query=None, body=None) -> None:
        """登录会话权威：有会话 Cookie 时，显式 actor 只能与之一致，不能被用来切身份。"""
        raw = self._session_cookie(headers)
        if not raw:
            return
        explicit = self._explicit_actor(headers=headers, query=query, body=body)
        if not explicit:
            return                                 # 无显式 actor 不必重复查会话
        user, _via = self._session_lookup(headers)
        if explicit != user:
            if not user:
                raise perm_rules.AccessDenied(
                    "当前登录会话无效，不能用 actor「%s」操作；请重新验证登录" % explicit)
            raise perm_rules.AccessDenied(
                "当前登录会话是「%s」，不能用 actor「%s」操作" % (user, explicit))

    def _resolve_identity(self, headers=None, query=None, body=None) -> str:
        """当前操作人：会话 Cookie 权威 → 显式 actor（body / query / X-BT-Actor）→ 本机记住的登录用户。

Cookie 存在时它优先于任何 actor 参数 / 请求头；
 必须有密码验证后的会话令牌。
        """
        ck = self._session_cookie(headers)
        if ck:
            return self._session_actor(headers)
        explicit = self._explicit_actor(headers=headers, query=query, body=body)
        if explicit:
            if self._actor_requires_password(explicit):
                raise perm_rules.LoginRequired(
                    "「%s」已设置登录密码，不能仅凭用户名声明身份；请先验证密码登录" % explicit)
            return explicit
        try:
            remembered = str(self.settings.load().get("user_name") or "").strip()
        except Exception:                          # noqa: BLE001
            return ""
        if remembered and self._actor_requires_password(remembered):
            return ""                              # 记住用户名不能免验
        return remembered

    def _require_login(self, actor: str) -> str:
        if not str(actor or "").strip():
            raise perm_rules.LoginRequired("请先选择用户名登录")
        return actor

    def _is_agent(self, actor: str) -> bool:
        pool, _me, _admin = self._pool_state()
        return perm_rules.is_agent(pool, actor)

    def _is_system_admin(self, actor: str) -> bool:
        pool, _me, admin = self._pool_state()
        return perm_rules.is_system_admin(pool, admin, actor)

    def _require_system_admin(self, actor: str) -> str:
        pool, _me, admin = self._pool_state()
        perm_rules.require_manage_pool(pool, admin, actor)
        return actor

    def _rebind_store(self) -> None:
        """数据目录迁移后：按新位置重建 MultiStore 与用例对象（同一进程立即生效）。"""
        with self._bind_lock:
            try:
                cur = data_dir_mod.resolve_data_dir()
            except Exception:                      # noqa: BLE001
                cur = ""
            if (self._resolved_store and cur
                    and os.path.normcase(os.path.abspath(cur))
                    == os.path.normcase(os.path.abspath(self._bound_dir))):
                return                               # 另一个请求已经重绑过：别再清掉正在用的连接
            try:
                self.store.clear_cache()
            except Exception:                      # noqa: BLE001
                pass
            from adapters.multi_store import MultiStore
            new_store = MultiStore()
            self.store = new_store
            self.board = ItemBoard(new_store, clock.now)
            self.projects = ProjectBook(new_store, clock.now)
            self.reporter = Reporter(new_store)
            self.settings = getattr(new_store, "settings", None) or UserSettings()
            self._resolved_store = bool(getattr(new_store, "resolved_data_dir", False))
            self._bound_dir = data_dir_mod.store_data_dir(new_store)

    def _sync_store_binding(self) -> None:
        """resolved store 跟着 location.json 走：数据目录切走后重新绑定到新位置。"""
        if not self._resolved_store:
            return
        cur = data_dir_mod.resolve_data_dir()
        if os.path.normcase(os.path.abspath(cur)) != os.path.normcase(
                os.path.abspath(self._bound_dir)):
            self._rebind_store()

    def _run_with_dir_lock(self, fn):
        """普通请求：整个操作持有数据目录独占锁；迁移期间明确返回 409（或等待后重定位）。"""
        try:
            if self._resolved_store:
                with data_dir_mod.hold_current_data_dir() as cur:
                    if os.path.normcase(os.path.abspath(cur)) != os.path.normcase(
                            os.path.abspath(self._bound_dir)):
                        self._rebind_store()
                    return fn()
            with data_dir_mod.hold_data_dirs([self._bound_dir]):
                return fn()
        except data_dir_mod.DataDirBusy as e:
            return 409, _j({"error": str(e)})

    def _remembered_user(self, me: str = "") -> str:
        """上次登录的用户名（优先当前 user_name，退出登录后再取 last_user）。"""
        if me:
            return me
        try:
            return str(self.settings.load().get("last_user") or "").strip()
        except Exception:                          # noqa: BLE001
            return ""

    def _auth_status(self, cookie_user: str = "") -> dict:
        pool, me, admin = self._pool_state()
        regular = [u.name for u in pool if u.kind == member_rules.KIND_USER]
        ck = str(cookie_user or "").strip()
        logged = bool(ck) and ck in regular
        # 启动免询问 —— 仅当本机记住的上次登录用户未显式退出
        # （settings.user_name 有值；退出登录会清空它、只留 last_user）、仍是池内普通用户、
        # 且没有设置登录密码时，界面才可走正式 /api/auth/login 自动进入；其余一律回登录页。
        auto = ""
        if not logged and me and me in regular and not self._has_password(me):
            auto = me
        return {
            "authenticated": logged,
            "user": ck if logged else "",
            "kind": (perm_rules.actor_kind(pool, ck) if logged else None),
            "last_user": (ck if logged else self._remembered_user(me)),
            "system_admin": admin,
            "is_system_admin": bool(logged and perm_rules.is_system_admin(pool, admin, ck)),
            "has_password": bool(logged and self._has_password(ck)),
            "auto_login": auto,
            "pool_empty": not regular,
            "regular_users": regular,
            "locale": self._ledger_locale(),
        }

    def _names(self) -> dict[str, str]:
        try:
            return self.store.project_names()
        except Exception:                        # noqa: BLE001
            return {}

    def _project_dict(self, p) -> dict:
        """项目 + 库文件位置（项目设置里要显示）+ 当前身份的角色。"""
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
        try:
            admin = self.store._store(p.code).get_admin()
        except Exception:                        # noqa: BLE001
            admin = ""
        actor = self.store._scope_actor()
        try:
            pool, _me, sys_admin = self.store._pool_and_admin()
            names = self.store._store(p.code).list_members()
            role = perm_rules.repo_role(pool, names, admin, actor, sys_admin) if actor else ""
            is_member = bool(actor) and perm_rules.is_member(names, actor)
        except Exception:                        # noqa: BLE001
            pool, sys_admin, role, is_member = [], "", "", bool(actor)
        d["admin"] = admin
        d["role"] = role
        d["is_admin"] = role in (perm_rules.ROLE_SYSTEM_ADMIN, perm_rules.ROLE_REPO_ADMIN)
        d["is_member"] = is_member
        d["is_system_admin"] = role == perm_rules.ROLE_SYSTEM_ADMIN
        # 项目设置里展示「实际会注入的文字」。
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

    def _item_dict(self, item, with_transfer: bool = False) -> dict:
        d = (self.store.public_item_dict(item)
             if hasattr(self.store, "public_item_dict") else item.to_dict())
        d["project_name"] = self._names().get(item.project, item.project)
        try:
            d["attachments"] = self.store.list_attachments(item.id, project=item.project)
        except Exception:                        # noqa: BLE001
            d["attachments"] = []
        if with_transfer and hasattr(self.store, "transfer_info"):
            try:
                d["transfer"] = self.store.transfer_info(item, project=item.project)
            except Exception:                    # noqa: BLE001
                d["transfer"] = {"moved_to": None, "moved_from": None,
                                 "can_transfer": False, "reason": "", "targets": []}
        return d

    def _item_dicts(self, items) -> list[dict]:
        """总览批量序列化：项目名只查一次、附件按项目一次查完。

 原来每条都走 _item_dict → project_names + list_attachments，后者每次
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
            d = (self.store.public_item_dict(it)
                 if hasattr(self.store, "public_item_dict") else it.to_dict())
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

    def _actor(self, body: dict, headers=None) -> str:
        """谁在操作：会话 Cookie 权威 → 显式 actor → 设置里的登录用户；都没有返回空串。

 设 BT_REQUIRE_ACTOR=1 时**没带 actor 直接拒**（抛 ValueError，端点转 400）。
身份必须来自用户池；写操作不再默默退回 `user`。
        """
        self._guard_actor_override(headers=headers, body=body)
        actor = self._resolve_identity(headers=headers, body=body)
        explicit = str((body or {}).get("actor") or "").strip()
        if not explicit and os.environ.get("BT_REQUIRE_ACTOR") == "1":
            raise ValueError("写入必须带 actor（谁在操作，例如 Scout）")
        return actor

    def _ledger_template(self) -> str:
        """设置页保存的 AGENTS.md 注入模板；空 = 内置默认。"""
        try:
            return self.settings.load().get("ledger_template") or ""
        except Exception:                        # noqa: BLE001
            return ""

    def _ledger_owner(self) -> str:
        """注入模板里的汇报对象：设置里保存的用户名；空 = 模板用占位。"""
        try:
            return self.settings.load().get("user_name") or ""
        except Exception:                        # noqa: BLE001
            return ""

    def _ledger_locale(self) -> str:
        """内置注入模板 / 预览 / Agent 提示词跟设置的界面语言走。"""
        try:
            return self.settings.load().get("locale") or "zh-CN"
        except Exception:                        # noqa: BLE001
            return "zh-CN"

    def _guard_agent_tags(self, actor: str) -> None:
        """Agent 只在新建卡片时选 / 建标签，不改已有卡片的标签。"""
        if self._is_agent(actor):
            raise perm_rules.AccessDenied(
                "AI Agent 不能修改已有卡片的标签（只在新建卡片时选择或创建标签）")

    def _guard_not_agent(self, actor: str, what: str = "这个操作") -> None:
        if self._is_agent(actor):
            raise perm_rules.AccessDenied("AI Agent 不能执行%s" % what)

    # ---------- GET ----------
    def handle(self, raw_path: str, headers=None):
        return self._run_with_dir_lock(lambda: self._handle_locked(raw_path, headers))

    def _handle_locked(self, raw_path: str, headers=None):
        u = urlparse(raw_path)
        q = {k: v[-1] for k, v in parse_qs(u.query).items()}
        path = u.path
        try:
            actor = self._resolve_identity(headers=headers, query=q)
            self._guard_actor_override(headers=headers, query=q)
            if path == "/api/health":
                # 全局编号总账已摘除，这里改成现算（项目数 / 条目数）
                # 只算当前身份可见的仓库（没登录 / 非成员不计）
                items = 0
                projects_n = 0
                if actor:
                    try:
                        with self.store.actor_scope(actor):
                            items = len(self.store.query())
                            projects_n = len(self.store.visible_project_rows())
                    except Exception:                # noqa: BLE001
                        items, projects_n = 0, 0
                # 带上代码指纹 —— 界面据此提示「后台服务还是旧代码」，
                # 壳据此认出端口上的旧服务。code=启动时、code_now=磁盘上现在、ui_code=界面文件现在
                try:
                    from adapters import code_version
                    code_now, ui_code = code_version.backend(), code_version.ui()
                except Exception:                    # noqa: BLE001
                    code_now, ui_code = "", ""
                info = data_dir_mod.data_dir_info()
                return 200, _j({"ok": True, "version": __version__, "data_dir": info["data_dir"],
                                "projects": projects_n,
                                "items": items, "pid": os.getpid(),
                                "code": getattr(self, "code_start", ""),
                                "code_now": code_now, "ui_code": ui_code})
            if path == "/api/meta":
                return 200, _j({"statuses": [{"key": s, "label": LABELS[s]} for s in STATUSES],
                                "transitions": {s: list(ALLOWED.get(s, ())) for s in STATUSES},
                                "priorities": list(PRIORITIES),
                                "priority_order": catalog_rules.PRIORITY_ORDER_TEXT,
                                "version": __version__})
            if path == "/api/auth/status":
                user, _via = self._session_lookup(headers)
                return 200, _j(self._auth_status(user))
            if path == "/api/auth/users":
                pool, me, admin = self._pool_state()
                last = self._remembered_user(me)
                users = [{"name": u.name, "last": u.name == last,
                          "has_password": self._has_password(u.name),
                          "system_admin": bool(admin and u.name == admin
                                               and perm_rules.is_system_admin(pool, admin, u.name)),
                          "role": (perm_rules.ROLE_SYSTEM_ADMIN
                                   if admin and u.name == admin else perm_rules.ROLE_USER)}
                         for u in pool if u.kind == member_rules.KIND_USER]
                users.sort(key=lambda x: (not x["last"], x["name"]))
                return 200, _j({"users": users, "last_user": last,
                                "pool_empty": not users})
            if path == "/api/data_dir":
                self._require_login(actor)
                info = data_dir_mod.data_dir_info()
                info["is_system_admin"] = self._is_system_admin(actor)
                return 200, _j(info)

            # 以下都需要登录身份
            self._require_login(actor)
            with self.store.actor_scope(actor):
                if path == "/api/settings":
                    d = self.settings.load()
                    # settings.user_name 是「本机记住的上次登录」，不是当前会话身份；
                    # 当前页面显示 / 后续请求用的都是本会话 actor（bob 的 Cookie 就回 bob）。
                    d["user_name"] = actor
                    # 新建仓库默认父目录（软件目录下 REPOSITORY，可被 BT_REPOSITORY_ROOT 覆盖）
                    d["default_repo_parent"] = default_repo_parent()
                    # 设置页要能显示「目前用的模板」—— 用默认时也把默认内容带出去
                    # 续：默认模板按当前语言给出；自定义模板原样
                    from . import ledger_inject
                    d["ledger_default"] = ledger_inject.default_template(d.get("locale"))
                    info = data_dir_mod.data_dir_info()
                    pool, _me, sys_admin = self._pool_state()
                    d["has_password"] = self._has_password(actor)
                    d["system"] = {"data_dir": info, "system_admin": d.get("system_admin", ""),
                                   "actor": actor,
                                   "role": perm_rules.global_role(pool, sys_admin, actor),
                                   "is_system_admin": self._is_system_admin(actor),
                                   "has_password": self._has_password(actor)}
                    return 200, _j(d)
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
                    # 内置默认模板（不可改）+ 自定义模板（最多 64 个）
                    custom = self.settings.load().get("type_templates") or []
                    return 200, _j({"templates": catalog_rules.all_templates(custom),
                                    "max_custom": catalog_rules.MAX_CUSTOM_TEMPLATES})
                if path == "/api/members":
                    token = q.get("project") or ""
                    if not token:
                        return 400, _j({"error": "缺 project（仓库成员归仓库所有）"})
                    try:
                        rows = self.store.list_members(token)
                    except KeyError:
                        return 200, _j([])            # 仓库还没建：先当空清单
                    return 200, _j(rows)
                if path == "/api/users":
                    # 全局用户池（只由系统管理员查看 / 维护；仓库映射只列可见仓库）
                    self._require_system_admin(actor)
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
                    d = self._item_dict(item, with_transfer=True)
                    if hasattr(self.store, "attach_reference_metadata"):
                        d["events"] = self.store.attach_reference_metadata(
                            item, d, events)
                    else:
                        d["events"] = [e.to_dict() for e in events]
                    return 200, _j(d)
                if path == "/api/week":
                    # 周报可手动选时间段（start / end，含首尾，YYYY-MM-DD）；
                    # 不传 = 本周。两个要么都给要么都不给；非法日期或起晚于止明确 400。
                    raw_start = str(q.get("start") or "").strip()
                    raw_end = str(q.get("end") or "").strip()
                    if bool(raw_start) != bool(raw_end):
                        return 400, _j({"error": "请同时填写开始日期和结束日期（YYYY-MM-DD）"})
                    if raw_start:
                        if not (_DATE_RE.fullmatch(raw_start) and _DATE_RE.fullmatch(raw_end)):
                            return 400, _j({"error": "日期格式应为 YYYY-MM-DD"})
                        try:
                            d0 = _dt.date.fromisoformat(raw_start)
                            d1 = _dt.date.fromisoformat(raw_end)
                        except ValueError:
                            return 400, _j({"error": "日期格式应为 YYYY-MM-DD"})
                        if d0 > d1:
                            return 400, _j({"error": "开始日期不能晚于结束日期"})
                    start = raw_start or clock.week_range()[0]
                    end = raw_end or clock.week_range()[1]
                    as_of = q.get("as_of") or min(end, clock.today())   # 逾期按「今天」算
                    rep = self.reporter.week(start, end, q.get("project") or None,
                                             as_of=as_of)
                    out = rep.to_dict()
                    if hasattr(self.store, "public_item_dict"):
                        for key, rows in (("new", rep.new), ("closed", rep.closed),
                                          ("reopened", rep.reopened),
                                          ("open", rep.open_items),
                                          ("blocked", rep.blocked),
                                          ("overdue", rep.overdue)):
                            out[key] = [self.store.public_item_dict(i) for i in rows]
                    return 200, _j(out)
                if path == "/api/stats":
                    return 200, _j(self.board.stats(q.get("project") or None))
                if path == "/api/feed":
                    return 200, _j(self.store.feed(q.get("since", ""),
                                                   int(q.get("limit") or 200)))
                if path == "/api/admin_log":
                    # 管理员操作日志（系统管理员看全局；仓库管理员限本仓）
                    return 200, _j(self.store.list_admin_log(
                        project=q.get("project") or None,
                        limit=int(q.get("limit") or 200)))
                if path == "/api/unread":
                    # 按 actor 算未读（closed 不算；上限 50 条）； 只算可见仓库
                    who = q.get("actor") or actor
                    if not who:
                        return 400, _j({"error": "缺 actor"})
                    if who != actor:
                        raise perm_rules.AccessDenied("只能看自己的未读（当前身份：%s）" % actor)
                    project = q.get("project") or None
                    items = self.board.board(project=project)
                    ev_map = None
                    if hasattr(self.store, "events_for_items"):
                        try:
                            ev_map = self.store.events_for_items(items)
                        except Exception:                # noqa: BLE001
                            ev_map = None
                    by_item = {}
                    for it in items:
                        if ev_map is not None:
                            events = ev_map.get((it.project, it.id), [])
                        else:
                            _item, events = self.board.show(it.id, project=it.project)
                        evs = (self.store.public_event_dicts(it, events)
                               if hasattr(self.store, "public_event_dicts")
                               else [e.to_dict() for e in events])
                        by_item["%s:%s" % (it.project, it.id)] = {
                            "project": it.project, "id": it.id, "status": it.status,
                            "title": it.title, "events": evs}
                    return 200, _j(read_state.unread_events(who, by_item,
                                                            limit=int(q.get("limit") or 50)))
                if path == "/api/file":
                    data, ctype, name = self.store.read_attachment(q["p"], int(q["id"]))
                    inline = "inline" if ctype.startswith("image/") else "attachment"
                    return 200, data, ctype, {
                        "Content-Disposition": "%s; filename*=UTF-8''%s"
                        % (inline, _quote(name))}
                return 404, _j({"error": "not found"})
        except perm_rules.LoginRequired as e:
            return 401, _j({"error": str(e)})
        except perm_rules.AccessDenied as e:
            return 403, _j({"error": str(e)})
        except KeyError as e:
            return 404, _j({"error": "找不到：%s" % (e.args[0] if e.args else "")})
        except ValueError as e:
            return 400, _j({"error": str(e)})

    # ---------- POST ----------
    def post(self, raw_path: str, body: dict, headers=None):
        path = urlparse(raw_path).path
        if path in ("/api/data_dir/change", "/api/data_dir/restore"):
            # 迁移自己拿旧 + 目标目录锁；不能先被普通请求锁包住（会自锁）
            try:
                self._sync_store_binding()
            except data_dir_mod.DataDirBusy as e:
                return 409, _j({"error": str(e)})
            try:
                return self._post_locked(raw_path, body, headers)
            except data_dir_mod.DataDirBusy as e:
                return 409, _j({"error": str(e)})
        return self._run_with_dir_lock(lambda: self._post_locked(raw_path, body, headers))

    def _post_locked(self, raw_path: str, body: dict, headers=None):
        path = urlparse(raw_path).path
        try:
            # ---------- 登录 / 切换（不需要已有身份）----------
            if path in ("/api/auth/login", "/api/auth/switch"):
                name = str(body.get("name") or "").strip()
                if not name:
                    return 400, _j({"error": "请选择一个用户名"})
                try:
                    name = member_rules.clean_member_name(name)
                except ValueError as e:
                    return 400, _j({"error": str(e)})
                pool, me, admin = self._pool_state()
                hit = member_rules.find_user(pool, name)
                if hit is not None and hit.kind != member_rules.KIND_USER:
                    return 400, _j({"error": "「%s」是 AI Agent 用户，不能从登录页登录；"
                                             "AI 请用 --as 名字 操作" % name})
                regular = [u.name for u in pool if u.kind == member_rules.KIND_USER]
                if hit is None and regular:
                    return 400, _j({"error": "用户「%s」不在用户池里；请系统管理员先在"
                                             "设置 → 用户管理里新增" % name})
                # 当前已是该用户的有效会话时，登录 / 切换同一用户
                # 保持原会话不刷新（不删旧令牌、不重发 Cookie、不清连接缓存、不要求重输密码）
                sess_user, _via = self._session_lookup(headers)
                if sess_user and sess_user == name:
                    return 200, _j(dict(self._auth_status(sess_user), ok=True, unchanged=True))
                # 受保护账户必须验证密码（记住用户名不能免验）
                if hit is not None and self._has_password(name):
                    password = body.get("password")
                    if not isinstance(password, str) or not password:
                        return 400, _j({"error": "「%s」已设置登录密码，请输入密码" % name})
                    rec = self.settings.password_get(name)
                    if not auth_mod.verify_password(password, rec):
                        return 403, _j({"error": "密码不正确"})
                self._drop_session(headers)
                try:
                    self.settings.save(user_name=name)
                except ValueError as e:
                    return 400, _j({"error": str(e)})
                # 登录 / 切换：刷新升级同步后清掉全部仓库连接缓存（切换清缓存）
                self.store.refresh()
                self.store.clear_cache()
                token = self._issue_session(name)
                status = self._auth_status(name)
                out = dict(status, ok=True)
                return (200, _j(out), "application/json; charset=utf-8",
                        {"Set-Cookie": self._cookie_header(SESSION_COOKIE, token)})
            if path == "/api/auth/logout":
                # 退出登录：只清当前会话（Cookie 身份）；记住这次会话的用户名供登录页标记
                user, _via = self._session_lookup(headers)
                try:
                    remember = (user or self._remembered_user(
                        str(self.settings.load().get("user_name") or "")))
                    self.settings.save(user_name="", last_user=remember)
                except Exception:                  # noqa: BLE001
                    pass
                self._drop_session(headers)
                self.store.clear_cache()
                status = self._auth_status("")
                return (200, _j(dict(status, ok=True)), "application/json; charset=utf-8",
                        {"Set-Cookie": self._cookie_header(SESSION_COOKIE, "", 0)})

            actor = self._actor(body, headers)
            self._require_login(actor)
            with self.store.actor_scope(actor):
                if path == "/api/data_dir/change":
                    self._require_system_admin(actor)
                    target = str(body.get("path") or body.get("dir")
                                 or body.get("data_dir") or "").strip()
                    if not target:
                        return 400, _j({"error": "缺目标目录 path"})
                    res = data_dir_mod.migrate_data_dir(
                        target, close_cb=lambda: self.store.clear_cache())
                    self._rebind_store()
                    if hasattr(self.store, "log_admin_admin"):
                        final_dir = (res or {}).get("to", target) if isinstance(res, dict) else target
                        self.store.log_admin_admin(
                            "data_dir.change", target=target,
                            changes={"data_dir": final_dir},
                            actor=actor)
                    return 200, _j({"ok": True, "result": res,
                                    "data_dir": data_dir_mod.data_dir_info()})
                if path == "/api/data_dir/restore":
                    self._require_system_admin(actor)
                    # 默认目录已生效但上次恢复在提交后硬退出：仍走 restore_default 做幂等补清理
                    if data_dir_mod.data_dir_info().get("mode") == "default" \
                            and not data_dir_mod.pending_committed_cleanup():
                        raise ValueError("当前已经是默认数据目录")
                    res = data_dir_mod.restore_default(
                        close_cb=lambda: self.store.clear_cache())
                    self._rebind_store()
                    if hasattr(self.store, "log_admin_admin"):
                        self.store.log_admin_admin(
                            "data_dir.restore",
                            target=str(data_dir_mod.data_dir_info().get("data_dir") or ""),
                            changes={"restored_default": True}, actor=actor)
                    return 200, _j({"ok": True, "result": res,
                                    "data_dir": data_dir_mod.data_dir_info()})
                if path in ("/api/password/set", "/api/password/change",
                            "/api/password/cancel"):
                    # 可选登录密码（要求真实登录会话；改 / 取消验证原密码）
                    raw = self._session_cookie(headers)
                    sess_user, _via = self._session_lookup(headers)
                    if not raw or not sess_user:
                        raise perm_rules.LoginRequired("请先登录后再管理登录密码")
                    if sess_user != actor:
                        raise perm_rules.AccessDenied(
                            "当前登录会话是「%s」，不能修改「%s」的密码" % (sess_user, actor))
                    has = self._has_password(actor)

                    def _new_password():
                        val = body.get("new_password")
                        if val is None:
                            val = body.get("password")
                        return perm_rules.clean_password(val)

                    def _check_old_password():
                        old = body.get("current_password")
                        if old is None:
                            old = body.get("old_password")
                        if not isinstance(old, str) or not old:
                            raise ValueError("请输入原密码")
                        if not auth_mod.verify_password(
                                old, self.settings.password_get(actor)):
                            raise perm_rules.AccessDenied("原密码不正确")

                    if path.endswith("/set"):
                        if has:
                            raise ValueError("「%s」已经设置密码；更改密码请验证原密码" % actor)
                        rec = auth_mod.hash_password(_new_password())
                        self.settings.password_set(actor, rec, clock.now())
                        action = "password.set"
                    elif path.endswith("/change"):
                        if not has:
                            raise ValueError("「%s」还没设置密码；先设置密码" % actor)
                        _check_old_password()
                        rec = auth_mod.hash_password(_new_password())
                        self.settings.password_set(actor, rec, clock.now())
                        action = "password.change"
                    else:
                        if not has:
                            raise ValueError("「%s」还没设置密码" % actor)
                        _check_old_password()
                        self.settings.password_delete(actor)
                        action = "password.cancel"
                    # 该用户所有旧会话失效（其他标签页 / 客户端）；当前已验证会话换发新令牌
                    self.settings.revoke_sessions(actor)
                    token = self._issue_session(actor)
                    if hasattr(self.store, "log_admin_admin"):
                        self.store.log_admin_admin(action, target=actor, actor=actor)
                    out = {"ok": True, "has_password": self._has_password(actor)}
                    return (200, _j(out), "application/json; charset=utf-8",
                            {"Set-Cookie": self._cookie_header(SESSION_COOKIE, token)})
                if path == "/api/system_admin/transfer":
                    # 系统管理员原子移交（现任系管；目标池内普通用户）
                    target = str(body.get("name") or body.get("new_admin")
                                 or body.get("to") or "").strip()
                    if not target:
                        return 400, _j({"error": "缺新系统管理员名字"})
                    res = self.store.transfer_system_admin(target)
                    self.store.refresh()
                    self.store.clear_cache()
                    return 200, _j(res)
                if path == "/api/settings":
                    # 全局偏好 / 模板 / 用户名：按新权限说明校验
                    self._guard_not_agent(actor, "修改系统设置")
                    sess = self._session_cookie(headers)
                    kw = {}
                    if "user_name" in body:
                        if sess:
                            # 登录会话权威：会话页不能把「记住的上次登录用户」改成别人；
                            # 本会话的用户名只由 /api/auth/login|switch 的 Cookie 决定。
                            want = str(body.get("user_name") or "").strip()
                            if want and want != actor:
                                raise perm_rules.AccessDenied(
                                    "当前登录会话是「%s」，不能把设置用户名改成「%s」"
                                    % (actor, want))
                        else:
                            want = str(body.get("user_name") or "").strip()
                            if want and self._actor_requires_password(want):
                                raise perm_rules.AccessDenied(
                                    "「%s」已设置登录密码，不能只改设置用户名来登录；"
                                    "请先验证密码登录" % want)
                            kw["user_name"] = body.get("user_name")
                    if "locale" in body:
                        kw["locale"] = body.get("locale")
                    if "ledger_template" in body:
                        self._require_system_admin(actor)
                        kw["ledger_template"] = body.get("ledger_template")
                    if "type_templates" in body:
                        self._require_system_admin(actor)
                        kw["type_templates"] = body.get("type_templates")
                    if "last_attach_dir" in body:
                        kw["last_attach_dir"] = body.get("last_attach_dir")
                    try:
                        old_locale = self.settings.load().get("locale") or "zh-CN"
                    except Exception:                  # noqa: BLE001
                        old_locale = "zh-CN"
                    saved_data = self.settings.save(**kw)
                    if "user_name" in kw:
                        self.store.refresh()
                        self.store.clear_cache()
                    if hasattr(self.store, "log_admin_admin") and (
                            "ledger_template" in kw or "type_templates" in kw):
                        changed = {}
                        if "ledger_template" in kw:
                            changed["ledger_template"] = {"length": len(
                                str(kw.get("ledger_template") or ""))}
                            self.store.log_admin_admin(
                                "settings.ledger_template", target="ledger_template",
                                changes=changed["ledger_template"], actor=actor)
                        if "type_templates" in kw:
                            self.store.log_admin_admin(
                                "settings.type_templates", target="type_templates",
                                changes={"count": len(saved_data.get("type_templates") or [])},
                                actor=actor)
                    out = dict(saved_data)
                    if sess:
                        out["user_name"] = actor
                    # 语言真正变化时同步已链接、软件管理的默认注入块；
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
                    # 失败项逐项重试（只同步当前身份有管理权的仓库）
                    self._guard_not_agent(actor, "同步 AGENTS.md 注入块")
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
                    existing = self.store.ws_row(project)
                    if existing:
                        self.store._require_member(existing["code"], actor)
                    p = self.projects.ensure(project)
                    spark = bool(body.get("spark"))
                    fields = {}
                    if not spark:
                        for k in CREATE_FIELDS:
                            if k in body and body[k] not in (None, ""):
                                fields[k] = _tags(body[k]) if k == "tags" else body[k]
                        if not str(fields.get("owner") or "").strip():
                            # 非 Spark 卡片必须有指派对象 —— 没传就默认当前用户；
                            # 浏览器登录会话里当前用户就是 Cookie 对应的 actor，不拿全局
                            # 记住的 user_name（另一个会话刚登录的用户）来填。
                            preferred = (actor if self._session_cookie(headers)
                                         else (self._ledger_owner() or actor))
                            # 非成员系统管理员默认指派回退到本仓管理员 / 首个成员
                            if hasattr(self.store, "default_owner"):
                                fields["owner"] = self.store.default_owner(
                                    p.code, preferred=preferred, actor=actor)
                            else:
                                fields["owner"] = preferred
                        # 先校验本仓库成员，再建新标签，拒绝时不留部分写入
                        fields["owner"] = self.board.check_new_owner(
                            p.code, fields.get("owner"))
                        if fields.get("tags"):
                            # 建卡时用到还没建档的新标签，必须带描述一起建档
                            descs = body.get("tag_descriptions") or {}
                            if not isinstance(descs, dict):
                                raise ValueError("tag_descriptions 要是对象：{标签名: 一句描述}")
                            fields["tags"] = self.store.prepare_new_card_tags(
                                p.code, fields["tags"], descs)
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
                    # 建卡可以带附件 —— 落盘后作为第一条「更新」记进时间线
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
                    fields = {k: v for k, v in body.items()
                              if k not in ("actor", "tag_descriptions")}
                    if "tags" in fields:
                        self._guard_agent_tags(actor)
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
                    # 把一张卡标记为「已读到此刻」（actor 名下；不进台账事件）
                    project = str(body.get("project") or "") or None
                    item, _evs = self.board.show(norm_item_id(body["id"]), project=project)
                    ts = read_state.mark_read(actor, item.project, item.id)
                    return 200, _j({"ok": True, "read_at": ts})

                if path == "/api/item/reattribute":
                    # 更正署名：只追加 correction 事件（历史不可改写）
                    try:
                        ev = self.board.reattribute(
                            norm_item_id(body.get("id", "")),
                            reason=str(body.get("reason") or ""),
                            project=str(body.get("project") or "") or None,
                            actor=actor)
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
                        self._guard_agent_tags(actor)
                        changes["tags"] = _tags(changes["tags"])
                    if "links" in changes:
                        changes["links"] = _tags(changes["links"])
                    if "kind" in changes:
                        item0, _ = self.board.show(iid, project=project)
                        project = item0.project
                        changes["kind"] = self._kind_for(project, changes["kind"])
                    if not text and not files and not changes:
                        return 400, _j({"error": "更新要有文字、附件或字段改动"})
                    if "owner" in changes:
                        # 先校验新指派给（含非法清空），再落附件
                        self.board.check_owner_change(iid, project=project,
                                                      owner=changes["owner"])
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

                if path == "/api/item/transfer":
                    # 跨仓库正式转移（保留源旧号 / 原历史 / 原附件链接；目标拿新号）
                    iid = norm_item_id(body.get("id", ""))
                    target = str(body.get("target") or body.get("target_project")
                                 or body.get("to") or "").strip()
                    if not target:
                        return 400, _j({"error": "缺 target（目标仓库）"})
                    project = str(body.get("project") or "") or None
                    res = self.store.transfer_item(iid, target, project=project, actor=actor)
                    return 200, _j(res)

                if path == "/api/project":
                    # 创建人 = 管理员 + 成员；需要已登录的普通用户（AI 被 MultiStore 拒）
                    db = str(body.get("db") or "").strip() or None
                    repo = str(body.get("repo") or body.get("repo_path") or "").strip()
                    # 不在 HTTP 层先 strip —— 仓库名首尾空格不能原样当文件夹名，由
                    # ProjectBook / core 规则统一拒绝（避免 "x " 被悄悄变成 "x" 通过）。
                    raw_name = body.get("name")
                    if raw_name is None or raw_name == "":
                        raw_name = body.get("code")
                    name = "" if raw_name is None else str(raw_name)
                    alias = str(body.get("alias") or "").strip()
                    if alias and self.store.ws_row(alias):
                        raise ValueError("别名 %s 已经被别的项目占了" % alias)
                    # 新建仓库支持自选父目录 parent（文件夹名 = 仓库名）；
                    # 旧字段 db 仍作显式路径兼容，但不能和 parent 同时给
                    has_parent = any(k in body for k in ("parent", "repo_parent", "parent_dir"))
                    parent = ""
                    for k in ("parent", "repo_parent", "parent_dir"):
                        if k in body and body.get(k) is not None:
                            parent = str(body.get(k) or "").strip()
                            break
                    if db and has_parent and parent:
                        raise ValueError("不能同时指定 db 和 parent：新用法只给 parent（仓库文件夹名 = 仓库名）")
                    p = self.projects.add(name, alias=alias, repo_path=repo, db_path=db,
                                          parent=(parent if (has_parent and not db) else None))
                    agents = str(body.get("agents_md") or "").strip()
                    if repo or agents:
                        # 建项目时顺手链接仓库并注入 AGENTS.md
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
                    existing = self.store.ws_row(token)
                    if existing:
                        self.store._require_member(existing["code"], actor)
                    p = self.projects.ensure(token)   # 和建卡一样：项目没登记就顺手建
                    desc = catalog_rules.clean_description(body.get("description"),
                                                           what="标签「%s」的描述" % name)
                    self.store.add_tag(p.code, name, desc)
                    return 200, _j({"ok": True, "name": name, "description": desc})

                if path == "/api/tag/remove":
                    token = str(body.get("project") or "").strip()
                    name = str(body.get("name") or "").strip()
                    p = self.projects.get(token)
                    self.store.remove_tag(p.code, name)
                    return 200, _j({"ok": True, "name": name})

                if path == "/api/tag/description":
                    # 给已有标签补 / 改一句简短描述（仓库管理员）
                    token = str(body.get("project") or "").strip()
                    name = str(body.get("name") or "").strip()
                    if not token or not name:
                        return 400, _j({"error": "缺 project / name"})
                    p = self.projects.get(token)
                    desc = self.store.set_tag_description(p.code, name,
                                                          str(body.get("description") or ""))
                    return 200, _j({"ok": True, "name": name, "description": desc})

                if path == "/api/type":
                    token = str(body.get("project") or "").strip()
                    name = str(body.get("name") or "").strip()
                    if not token or not name:
                        return 400, _j({"error": "缺 project / name"})
                    existing = self.store.ws_row(token)
                    if existing:
                        self.store._require_admin(existing["code"], actor)
                    else:
                        raise perm_rules.AccessDenied("只有仓库管理员能管理卡片类型")
                    p = self.projects.get(token)
                    self.store.add_type(p.code, name, str(body.get("description") or ""))
                    return 200, _j({"ok": True, "name": name,
                                    "description": str(body.get("description") or "").strip()})

                if path == "/api/type/remove":
                    token = str(body.get("project") or "").strip()
                    name = str(body.get("name") or "").strip()
                    p = self.projects.get(token)
                    self.store.remove_type(p.code, name)
                    return 200, _j({"ok": True, "name": name})

                if path == "/api/type/description":
                    # 仓库设置里右键卡片类型「编辑描述…」（仓库管理员）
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
                    self._require_system_admin(actor)
                    if path.endswith("/save"):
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
                        if hasattr(self.store, "log_admin_admin"):
                            self.store.log_admin_admin(
                                "type_template.save", target=tpl["name"],
                                changes={"count": len(saved), "original": original},
                                actor=actor)
                        return 200, _j({"ok": True, "name": tpl["name"],
                                        "templates": catalog_rules.all_templates(saved),
                                        "max_custom": catalog_rules.MAX_CUSTOM_TEMPLATES})
                    # remove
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
                    if hasattr(self.store, "log_admin_admin"):
                        self.store.log_admin_admin(
                            "type_template.remove", target=tpl_name,
                            changes={"count": len(saved)}, actor=actor)
                    return 200, _j({"ok": True, "templates": catalog_rules.all_templates(saved),
                                    "max_custom": catalog_rules.MAX_CUSTOM_TEMPLATES})

                if path in ("/api/user", "/api/user/rename", "/api/user/kind", "/api/user/remove"):
                    # 全局用户池 —— 只由系统管理员维护（AI 一律拒）
                    self._require_system_admin(actor)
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
                        res = self.store.rename_user(name, new_name)
                        if actor == name:
                            # 自己改名：旧会话已失效，给当前请求换发新令牌
                            self.store.refresh()
                            self.store.clear_cache()
                            token = self._issue_session(res["name"])
                            return (200, _j(dict({"ok": True}, **res)),
                                    "application/json; charset=utf-8",
                                    {"Set-Cookie": self._cookie_header(SESSION_COOKIE, token)})
                        return 200, _j(dict({"ok": True}, **res))
                    if path == "/api/user/kind":
                        kind = str(body.get("kind") or "").strip()
                        if not kind:
                            return 400, _j({"error": "缺 kind（user 普通用户 / agent AI Agent）"})
                        return 200, _j({"ok": True, "user": self.store.set_user_kind(name, kind)})
                    return 200, _j(self.store.remove_user(name))

                if path == "/api/member":
                    # 只有仓库管理员可从用户池加已有用户进仓库
                    token = str(body.get("project") or "").strip()
                    name = str(body.get("name") or "").strip()
                    if not token or not name:
                        return 400, _j({"error": "缺 project / name"})
                    existing = self.store.ws_row(token)
                    if not existing:
                        raise perm_rules.AccessDenied("只有仓库管理员能把用户加进仓库")
                    self.store._require_admin(existing["code"], actor)
                    p = self.projects.get(token)
                    final = self.store.add_member(p.code, name, at=clock.now())
                    hit = next((m for m in self.store.list_members(p.code)
                                if m["name"] == final), {})
                    return 200, _j({"ok": True, "name": final,
                                    "kind": hit.get("kind", "user")})

                if path == "/api/member/remove":
                    token = str(body.get("project") or "").strip()
                    name = str(body.get("name") or "").strip()
                    p = self.projects.get(token)
                    self.store.remove_member(p.code, name)
                    return 200, _j({"ok": True, "name": name})

                if path == "/api/member/leave":
                    # 普通成员可自行退出；管理员移交前不能退出
                    token = str(body.get("project") or "").strip()
                    if not token:
                        return 400, _j({"error": "缺 project"})
                    p = self.projects.get(token)
                    res = self.store.leave_member(p.code, actor)
                    return 200, _j(res)

                if path in ("/api/member/transfer_admin", "/api/member/transfer"):
                    # 管理员原子移交给本库另一位普通用户（AI 不行）
                    token = str(body.get("project") or "").strip()
                    target = str(body.get("name") or body.get("new_admin")
                                 or body.get("to") or "").strip()
                    if not token or not target:
                        return 400, _j({"error": "缺 project / name（新管理员）"})
                    p = self.projects.get(token)
                    res = self.store.transfer_admin(p.code, target)
                    return 200, _j(res)

                # 设置清单可拖动排序（仅仓库管理员）
                if path in ("/api/type/reorder", "/api/tag/reorder", "/api/member/reorder"):
                    token = str(body.get("project") or "").strip()
                    order = body.get("order")
                    if not token or not isinstance(order, list):
                        return 400, _j({"error": "缺 project / order（数组）"})
                    p = self.projects.get(token)
                    fn = {"type": self.store.reorder_types,
                          "tag": self.store.reorder_tags,
                          "member": self.store.reorder_members}[path.split("/")[2]]
                    return 200, _j({"ok": True, "order": fn(p.code, order)})

                # 标签 / 卡片类型改名（仅仓库管理员）； 重名 = 合并
                if path in ("/api/tag/rename", "/api/type/rename"):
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

                # 链接 / 解除链接项目仓库的 AGENTS.md（仅仓库管理员）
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
        except perm_rules.LoginRequired as e:
            return 401, _j({"error": str(e)})
        except perm_rules.AccessDenied as e:
            return 403, _j({"error": str(e)})
        except KeyError as e:
            return 404, _j({"error": "找不到：%s" % (e.args[0] if e.args else "")})
        except ValueError as e:
            return 400, _j({"error": str(e)})


def _quote(s: str) -> str:
    from urllib.parse import quote
    return quote(str(s or "file"))
