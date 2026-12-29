# -*- coding: utf-8 -*-
"""☆外部：本机用户偏好 + 全局用户池 + 系统管理员。存数据目录的 `system.db`。

说明：
 · `settings` 表存 user_name（当前 / 上次
 登录用户）、members（用户池 [{name, kind}]）、system_admin（系统管理员）、
 ledger_template、last_attach_dir、type_templates、locale 等偏好；
 · 用户名系统：用户池分普通用户 user / AI Agent agent；我的用户名 / 登录用户一定
 是池里的普通用户；
 ·：首个普通用户 = 系统管理员；
 普通用户只能从池里选（首个普通用户创建除外）；系统管理员不能删 / 不能改成 AI Agent；
 规则在 core/projects/members.py、core/projects/permissions.py，这里只管存盘与校验。
"""
from __future__ import annotations

from .system_db import SystemDB, db_path_for_hint
from . import data_dir as data_dir_mod

from core.projects import members as member_rules
from core.projects import permissions as perm_rules
from core.locales import DEFAULT_LOCALE, check_locale, normalize_locale
from core.projects.catalog import clean_custom_templates

_MAX_TEMPLATE = 4000
_MAX_DIR = 500


class UserSettings:
    def __init__(self, path: str | None = None):
        # path 可为旧 settings.json 路径（映射到同目录 system.db）或缺省（当前数据目录）
        self.path = path or data_dir_mod.system_db_path()
        self._db = SystemDB(db_path_for_hint(self.path))
        self.db_path = self._db.path

    # ---------- 读 ----------
    def _normalize(self, raw: dict) -> dict:
        data = dict(raw or {})
        uname = str(data.get("user_name") or "").strip()
        pool = member_rules.normalize_pool(data.get("members"), uname)
        tpls = data.get("type_templates")
        if not isinstance(tpls, list):
            tpls = []
        tpls = [t for t in tpls if isinstance(t, dict) and isinstance(t.get("types"), list)]
        admin = str(data.get("system_admin") or "").strip()
        if not perm_rules.valid_system_admin(pool, admin):
            admin = perm_rules.pick_system_admin(pool, "", uname)
        out = dict(data)
        out.update({
            "user_name": uname,
            "last_user": str(data.get("last_user") or "").strip(),
            "members": member_rules.to_dicts(pool),
            "system_admin": admin,
            "ledger_template": str(data.get("ledger_template") or ""),
            "last_attach_dir": str(data.get("last_attach_dir") or "").strip(),
            "locale": normalize_locale(data.get("locale")),
            "type_templates": tpls,
        })
        return out

    def load(self) -> dict:
        return self._normalize(self._db.settings_all())

    # ---------- 写 ----------
    def save(self, **kw) -> dict:
        with self._db._lock:
            cur = self._normalize(self._db.settings_all())
            old_name = cur["user_name"]
            new_name = None
            if "user_name" in kw:
                new_name = str(kw.get("user_name") or "").strip()
            pool = [member_rules.User(m["name"], m["kind"]) for m in cur["members"]]
            admin = cur["system_admin"]

            if "members" in kw:
                # 整份用户池换掉（池子里增删 / 改名 / 改类型都走这里）
                raw_pool = kw.get("members")
                pool = member_rules.normalize_pool(raw_pool)
            if new_name is not None:
                if not new_name:
                    pass                               # 退出登录 / 清空当前用户
                else:
                    try:
                        new_name = member_rules.clean_member_name(new_name)
                    except ValueError:
                        raise
                    hit = member_rules.find_user(pool, new_name)
                    if hit is None:
                        # 首个普通用户（池里还没有普通用户）创建时自动成为普通用户；
                        # 之后新增用户只能由系统管理员在用户管理里维护
                        if perm_rules.valid_system_admin(pool, admin):
                            raise ValueError("用户「%s」不在用户池里；请系统管理员先在设置 → 用户管理里新增"
                                             % new_name)
                        pool = list(pool) + [member_rules.User(new_name, member_rules.KIND_USER)]
                        hit = member_rules.find_user(pool, new_name)
                    if hit is not None and hit.kind != member_rules.KIND_USER:
                        raise ValueError("「%s」是 AI Agent 用户，不能当登录用户；"
                                         "先在用户管理里把它改成普通用户" % new_name)
                cur["user_name"] = new_name
                if new_name:
                    cur["last_user"] = new_name   # 记住上次登录的用户名（退出后登录页仍标「上次」）
                uname_now = new_name
            elif "members" in kw:
                uname_now = old_name
            else:
                uname_now = old_name

            # 我的用户名不变量：不能从池子里删掉、不能改成 AI Agent
            me = str(uname_now or "").strip()
            if me:
                hit = member_rules.find_user(pool, me)
                if hit is None:
                    raise ValueError("「%s」是我的用户名，不能从用户池里删掉（要换名字就先改用户名）" % me)
                if hit.kind != member_rules.KIND_USER:
                    raise ValueError("「%s」是我的用户名，必须是普通用户，不能改成 AI Agent" % me)

            # 系统管理员不变量：必须是池里的普通用户；已有的有效管理员不被动
            if "system_admin" in kw:
                want_admin = str(kw.get("system_admin") or "").strip()
                if want_admin and not perm_rules.valid_system_admin(pool, want_admin):
                    raise ValueError("系统管理员必须是用户池里的普通用户：%s" % want_admin)
                admin = want_admin
            if not perm_rules.valid_system_admin(pool, admin):
                # 已有管理员被移出 / 改成 AI Agent → 拒绝（不能悄悄换管理员）
                if admin and member_rules.find_user(pool, admin) is not None:
                    raise ValueError("系统管理员「%s」必须是普通用户，不能改成 AI Agent" % admin)
                if admin and member_rules.find_user(pool, admin) is None:
                    raise ValueError("系统管理员「%s」不能从用户池删除" % admin)
                admin = perm_rules.pick_system_admin(pool, "", me)
            cur["system_admin"] = admin

            if "ledger_template" in kw:
                tpl = str(kw.get("ledger_template") or "").replace("\r\n", "\n").replace("\r", "\n")
                if len(tpl) > _MAX_TEMPLATE:
                    raise ValueError("注入模板不要超过 %d 字" % _MAX_TEMPLATE)
                bad = [ch for ch in tpl if ord(ch) < 32 and ch not in "\n\t"]
                if bad:
                    raise ValueError("注入模板不能含控制字符（换行除外）")
                cur["ledger_template"] = tpl.strip("\n")
            if "last_attach_dir" in kw:
                d = str(kw.get("last_attach_dir") or "").strip()
                if len(d) > _MAX_DIR:
                    raise ValueError("目录路径不要超过 %d 字" % _MAX_DIR)
                cur["last_attach_dir"] = d
            if "locale" in kw:
                cur["locale"] = check_locale(kw.get("locale"))
            if "type_templates" in kw:
                cur["type_templates"] = clean_custom_templates(kw.get("type_templates"))
            if "last_user" in kw:
                last = str(kw.get("last_user") or "").strip()
                if last:
                    try:
                        last = member_rules.clean_member_name(last)
                    except ValueError:
                        last = ""
                cur["last_user"] = last

            cur["members"] = member_rules.to_dicts(pool)
            cur["user_name"] = str(cur.get("user_name") or "").strip()
            self._db.settings_replace(cur)
            return cur

    def user_name(self) -> str:
        return self.load()["user_name"]

    def system_admin(self) -> str:
        return self.load()["system_admin"]

    # ---------- 可选登录密码 / 会话 / 操作日志----------
    def has_password(self, name: str) -> bool:
        return self._db.password_get(name) is not None

    def password_get(self, name: str) -> dict | None:
        return self._db.password_get(name)

    def password_set(self, name: str, record: dict, updated: str = "") -> None:
        self._db.password_set(name, record, updated)

    def password_delete(self, name: str) -> None:
        self._db.password_delete(name)

    def password_users(self) -> set[str]:
        return self._db.password_users()

    def create_session(self, token_hash: str, user: str, boot: str, at: str = "") -> None:
        self._db.session_create(token_hash, user, boot, at)

    def session_user(self, token_hash: str, boot: str) -> str:
        return self._db.session_user(token_hash, boot)

    def delete_session(self, token_hash: str) -> None:
        self._db.session_delete(token_hash)

    def revoke_sessions(self, user: str) -> None:
        self._db.session_revoke_user(user)

    def clear_other_sessions(self, boot: str) -> None:
        self._db.sessions_clear_except(boot)

    def log_admin(self, entry: dict) -> int:
        return self._db.admin_log_append(entry)

    def log_admin_once(self, entry: dict, dedupe_key: str) -> int:
        return self._db.admin_log_append_once(entry, dedupe_key)

    def admin_log_has_key(self, dedupe_key: str) -> bool:
        return self._db.admin_log_has_dedupe(dedupe_key)

    def admin_log(self, project: str | None = None, limit: int = 200,
                  projects: list[str] | None = None) -> list[dict]:
        return self._db.admin_log_list(project=project, projects=projects, limit=limit)
