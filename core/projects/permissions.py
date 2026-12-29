# -*- coding: utf-8 -*-
"""登录身份 / 系统管理员 / 仓库管理员与成员权限的说明（纯规则，不碰 IO）。

 · 首个普通用户 = 系统管理员；判权顺序：系统管理员 > 仓库管理员 > 普通用户 > AI Agent；
 · 系统管理员管理全局用户池，并可查看并像仓库管理员一样管理全部已登记仓库
 （含非成员仓库的成员增减 / 设置 / 移交 / 卡片操作）；系统管理权独立于成员关系：
 不自动加入成员、不自动替换仓库管理员；
 · 仓库成员与唯一普通用户管理员存各自 issues.db；新建仓库的创建人任管理员；
 · 仓库管理员或系统管理员能配置仓库、增减 / 排序成员；可原子移交给本库其他普通用户，
 原管理员降为成员，移交前不能退出；
 · 普通成员可查看 / 建卡 / 更新 / 评论 / 附件 / 指派，可自行退出；
 · AI Agent 必须是池内成员 + 仓库成员才能操作，不能任管理员；
 · 普通用户（非系统管理员）看不到非成员仓库（跨库查询只算可见仓库，直接访问拒绝）；
 · 系统管理员不能从用户池删除 / 改成 AI Agent（最后系统管理员保护）。

这里只做判断，不读写任何存储；具体落库 / 清缓存由 adapters 负责。
"""
from __future__ import annotations

from . import members as member_rules


class AccessDenied(Exception):
    """当前身份没有这个仓库 / 操作权限（HTTP 403）。"""


class LoginRequired(Exception):
    """还没有登录身份（HTTP 401）。"""


# 角色码（界面短标 / 接口输出用）：系统管理员 > 仓库管理员 > 普通用户 > AI Agent
ROLE_SYSTEM_ADMIN = "system_admin"
ROLE_REPO_ADMIN = "repo_admin"
ROLE_MEMBER = "member"
ROLE_USER = "user"
ROLE_AGENT = "agent"

ROLE_RANK = {
    ROLE_SYSTEM_ADMIN: 0,
    ROLE_REPO_ADMIN: 1,
    ROLE_USER: 2,
    ROLE_MEMBER: 2,          # 普通用户成员：仓库上下文里显示「成员」
    ROLE_AGENT: 3,
}


# ---------- 身份 ----------
def user_kind(pool, name) -> str | None:
    """名字在用户池里的类型（user / agent）；不在池子里返回 None。"""
    u = member_rules.find_user(pool, name)
    return u.kind if u else None


def actor_kind(pool, actor) -> str | None:
    """操作人类型：必须是用户池成员；不在池子里返回 None（无权操作）。"""
    return user_kind(pool, str(actor or "").strip())


def is_agent(pool, actor) -> bool:
    return actor_kind(pool, actor) == member_rules.KIND_AGENT


def is_regular(pool, actor) -> bool:
    return actor_kind(pool, actor) == member_rules.KIND_USER


# ---------- 系统管理员 ----------
def valid_system_admin(pool, name) -> bool:
    """系统管理员必须是池里的普通用户。"""
    return is_regular(pool, name)


def is_system_admin(pool, system_admin, actor) -> bool:
    a = str(actor or "").strip()
    return bool(a) and a == str(system_admin or "").strip() and valid_system_admin(pool, a)


def pick_system_admin(pool, current: str = "", preferred: str = "") -> str:
    """系统管理员缺失 / 失效时的接管人选：现有有效不动 → 本机原用户名（普通用户）→ 池里第一个普通用户。"""
    if valid_system_admin(pool, current):
        return str(current).strip()
    pref = str(preferred or "").strip()
    if is_regular(pool, pref):
        return pref
    for u in pool or ():
        if u.kind == member_rules.KIND_USER:
            return u.name
    return ""


def global_role(pool, system_admin, actor) -> str:
    """非仓库上下文的身份码：system_admin / user / agent；不在池里返回空串。

 非仓库上下文里的普通用户就是 user（不显示成仓库管理员 / 成员）。
    """
    if actor_kind(pool, actor) is None:
        return ""
    if is_system_admin(pool, system_admin, actor):
        return ROLE_SYSTEM_ADMIN
    if is_agent(pool, actor):
        return ROLE_AGENT
    return ROLE_USER


def repo_role(pool, names, repo_admin, actor, system_admin="") -> str:
    """仓库上下文的角色码（按系统管理员 > 仓库管理员 > 普通用户 > AI Agent 取最高）：
 system_admin / repo_admin / member / agent；不是成员也不是系统管理员返回空串。

 系统管理员即使不是该仓库成员，在仓库上下文里仍是 system_admin（可管理）；
 仓库管理员字段本身仍是原来的唯一普通用户管理员，不因系统管理员身份改变。
    """
    if actor_kind(pool, actor) is None:
        return ""
    if is_system_admin(pool, system_admin, actor):
        return ROLE_SYSTEM_ADMIN
    if not is_member(names, actor):
        return ""
    if is_repo_admin(repo_admin, actor) and is_regular(pool, actor):
        return ROLE_REPO_ADMIN
    if is_regular(pool, actor):
        return ROLE_MEMBER
    if is_agent(pool, actor):
        return ROLE_AGENT
    return ""


def can_manage_pool(pool, system_admin, actor) -> bool:
    return is_system_admin(pool, system_admin, actor)


def require_manage_pool(pool, system_admin, actor):
    if not actor:
        raise LoginRequired("请先登录")
    if actor_kind(pool, actor) is None:
        raise AccessDenied("「%s」不在用户池里，不能操作系统用户池" % actor)
    if is_agent(pool, actor):
        raise AccessDenied("AI Agent 不能管理用户池（只能由系统管理员维护；当前操作人：%s）" % actor)
    if not is_system_admin(pool, system_admin, actor):
        raise AccessDenied("只有系统管理员能管理用户池（当前操作人：%s）" % actor)


def check_kind_change(pool, name, kind, system_admin: str = "", repo_admins=()):
    """改类型前的保护：系统管理员 / 任何仓库管理员不能改成 AI Agent。"""
    name = str(name or "").strip()
    if str(kind or "") != member_rules.KIND_AGENT:
        return
    if name and name == str(system_admin or "").strip():
        raise ValueError("「%s」是系统管理员，必须是普通用户，不能改成 AI Agent" % name)
    if name and name in {str(a) for a in (repo_admins or ()) if a}:
        raise ValueError("「%s」是仓库管理员，不能改成 AI Agent；先在仓库里移交管理员" % name)


def check_remove_pool_user(pool, name, system_admin: str = "", repo_admins=(), in_projects=()):
    name = str(name or "").strip()
    if name and name == str(system_admin or "").strip():
        raise ValueError("「%s」是系统管理员，不能从用户池删除" % name)
    if name and name in {str(a) for a in (repo_admins or ()) if a}:
        raise ValueError("「%s」是仓库管理员，不能从用户池删除；先在仓库里移交管理员" % name)


def check_transfer_system_admin(pool, current_admin, actor, target) -> str:
    """系统管理员原子移交：现任系管发起；目标必须是池内已有普通用户。

 拒绝 AI Agent、自己、空名字、不在池里；系统管理员始终唯一。
    """
    a = str(actor or "").strip()
    if not a:
        raise LoginRequired("请先选择用户名登录")
    if actor_kind(pool, a) is None:
        raise AccessDenied("「%s」不在用户池里" % a)
    if is_agent(pool, a):
        raise AccessDenied("AI Agent 不能移交系统管理员（当前操作人：%s）" % a)
    if not is_system_admin(pool, current_admin, a):
        raise AccessDenied("只有现任系统管理员能移交系统管理员（当前操作人：%s）" % a)
    t = str(target or "").strip()
    if not t:
        raise ValueError("缺新系统管理员名字")
    if t == a or t == str(current_admin or "").strip():
        raise ValueError("不能把系统管理员移交给自己")
    hit = member_rules.find_user(pool, t)
    if hit is None:
        raise ValueError("「%s」不在用户池里，不能接任系统管理员" % t)
    if hit.kind == member_rules.KIND_AGENT:
        raise ValueError("AI Agent 不能担任系统管理员：%s" % t)
    if hit.kind != member_rules.KIND_USER:
        raise ValueError("新系统管理员必须是普通用户：%s" % t)
    return hit.name


_PASSWORD_MAX = 128


def clean_password(value) -> str:
    """登录密码说明：非空字符串，1–128 字，不能含控制字符；原样返回（不去首尾空格）。"""
    if not isinstance(value, str) or not value:
        raise ValueError("密码不能为空")
    if len(value) > _PASSWORD_MAX:
        raise ValueError("密码不要超过 %d 字" % _PASSWORD_MAX)
    if any(ord(ch) < 32 for ch in value):
        raise ValueError("密码不能含控制字符")
    return value


# ---------- 仓库成员 / 管理员 ----------
def is_member(names, actor) -> bool:
    a = str(actor or "").strip()
    return bool(a) and a in {str(n) for n in (names or ())}


def is_repo_admin(admin, actor) -> bool:
    a = str(actor or "").strip()
    return bool(a) and a == str(admin or "").strip()


def require_identity(pool, actor) -> str:
    """操作人必须是池内成员；返回规范名字。"""
    a = str(actor or "").strip()
    if not a:
        raise LoginRequired("请先选择用户名登录")
    if actor_kind(pool, a) is None:
        raise AccessDenied("「%s」不在用户池里（请先在设置 → 用户管理里登记）" % a)
    return a


def require_member(pool, names, actor, project: str = "", system_admin: str = "") -> str:
    """必须是池内成员 + （该仓库成员 或 系统管理员）。

系统管理员可查看 / 操作全部已登记仓库，不要求是该仓库成员；
 系统管理员身份不会被写进成员表。
    """
    a = require_identity(pool, actor)
    if is_system_admin(pool, system_admin, a):
        return a
    if not is_member(names, a):
        where = "仓库「%s」" % project if project else "这个仓库"
        raise AccessDenied("「%s」不是%s的成员，不能访问" % (a, where))
    return a


def require_admin(pool, names, admin, actor, project: str = "",
                  system_admin: str = "") -> str:
    """必须是仓库管理员或系统管理员；AI 不能是管理员。"""
    a = require_member(pool, names, actor, project, system_admin=system_admin)
    if is_agent(pool, a):
        raise AccessDenied("AI Agent 不能管理仓库（当前操作人：%s）" % a)
    if is_repo_admin(admin, a) or is_system_admin(pool, system_admin, a):
        return a
    where = "仓库「%s」" % project if project else "这个仓库"
    raise AccessDenied("只有%s的管理员能执行这个操作（当前操作人：%s）" % (where, a))


def choose_initial_admin(names, pool, preferred: str = "") -> str:
    """存量仓库缺管理员时选接管人：本机原用户名（在成员里且是普通用户）→ 第一个普通用户成员 → 第一个成员。"""
    names = [str(n) for n in (names or ()) if str(n)]
    pref = str(preferred or "").strip()
    if pref and pref in names and is_regular(pool, pref):
        return pref
    for n in names:
        if is_regular(pool, n):
            return n
    return names[0] if names else ""


def check_leave(names, admin, actor, project: str = "") -> None:
    """普通成员可自行退出；管理员移交前不能退出；最后一个成员不能走。"""
    a = str(actor or "").strip()
    where = "仓库「%s」" % project if project else "仓库"
    if not is_member(names, a):
        raise AccessDenied("「%s」不是%s的成员" % (a, where))
    if is_repo_admin(admin, a):
        raise ValueError("%s的管理员不能直接退出，请先把管理员移交给本库另一位普通用户" % where)
    if len([str(n) for n in (names or ())]) <= 1:
        raise ValueError("%s至少保留一个成员，不能退出" % where)


def check_add_member(pool, name):
    """目标用户必须先在全局用户池里（调用方已确认操作人是仓库管理员）。"""
    target = str(name or "").strip()
    if not target:
        raise ValueError("缺用户名")
    if member_rules.find_user(pool, target) is None:
        raise ValueError("用户「%s」不在用户池里；先在 设置 → 用户管理 里新增"
                         "（CLI: bt user add \"%s\"）" % (target, target))


def check_transfer_admin(pool, names, admin, actor, target, project: str = "",
                         system_admin: str = "") -> str:
    """原子移交管理员：操作人必须是现管理员或系统管理员，目标必须是本库成员 + 池内普通用户（不能是 AI）。"""
    require_admin(pool, names, admin, actor, project, system_admin=system_admin)
    t = str(target or "").strip()
    if not t:
        raise ValueError("缺新管理员名字")
    if not is_member(names, t):
        raise ValueError("「%s」不是这个仓库的成员，不能接任管理员；先把 TA 加进仓库成员" % t)
    if t == str(admin or "").strip():
        raise ValueError("「%s」已经是这个仓库的管理员" % t)
    if is_agent(pool, t):
        raise ValueError("AI Agent 不能担任仓库管理员：%s" % t)
    if not is_regular(pool, t):
        raise ValueError("新管理员必须是普通用户：%s" % t)
    return t


def check_remove_member(admin, actor, name, project: str = "") -> None:
    """管理员可移除其他成员；不能移除自己（要退出走移交后退出）。"""
    a = str(actor or "").strip()
    t = str(name or "").strip()
    if t == a:
        raise ValueError("管理员不能移除自己；要把管理员移交出去后再退出")
    if is_repo_admin(admin, t):
        raise ValueError("不能移除仓库管理员「%s」" % t)
