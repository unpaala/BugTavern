# -*- coding: utf-8 -*-
"""用户池 / 仓库成员的口径（纯规则，不碰 IO）。

台账 #84（2026-12-20 用户）—— 重新设计用户名系统：
  · 用户先登记进**全局用户池**（设置 → 个人信息 → 用户管理），分两种类型：
    普通用户 `user` / AI Agent `agent`；只有 AI Agent 用户右键才有「查看提示词」；
  · 仓库成员只能从池子里加 / 减，**不能在仓库里凭空建新名字**；
  · 每个仓库**至少保留一个成员**；新建仓库默认把当前用户（设置里的用户名）加进去；
  · 设置里的用户名一定是池子里的**普通用户**：不能删、不能改成 AI Agent；
  · 在池子里改名 = 所有仓库的成员 + 卡片的指派（owner）一起换；
    改成已有名字 = 两个用户**合并**（同标签 / 卡片类型口径，台账 #76）；
  · 升级时把各仓库已有成员按名字并进池子（缺的才加，已有的类型不动）。

池子本身存在哪、仓库成员怎么落库由 adapters 决定；这里只认 list[User]。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 用户名 / 成员名：1–40 字，可带空格，不能带逗号（中英文都算）或控制字符
MEMBER_NAME_RE = re.compile(r"^[^\x00-\x1f,，]{1,40}$")

KIND_USER = "user"
KIND_AGENT = "agent"
MEMBER_KINDS = (KIND_USER, KIND_AGENT)
KIND_LABELS = {KIND_USER: "普通用户", KIND_AGENT: "AI Agent"}

NAME_RULE = "1–40 字，不能带逗号或控制字符"


@dataclass(frozen=True)
class User:
    """用户池里的一位：名字 + 类型（user 普通用户 / agent AI Agent）。"""
    name: str
    kind: str = KIND_USER

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind}


def clean_member_name(name) -> str:
    """用户 / 成员名字：去首尾空白后必须合法，否则 ValueError。"""
    name = str(name or "").strip() if isinstance(name, str) else ""
    if not MEMBER_NAME_RE.match(name):
        raise ValueError("用户名 %s" % NAME_RULE)
    return name


def clean_kind(kind, default: str = KIND_USER) -> str:
    """类型只认 user / agent；空的用 default，别的报错。"""
    k = str(kind or "").strip() or default
    if k not in MEMBER_KINDS:
        raise ValueError("用户类型只能是 %s（普通用户）或 %s（AI Agent）"
                         % (KIND_USER, KIND_AGENT))
    return k


def kind_label(kind) -> str:
    return KIND_LABELS.get(str(kind or ""), KIND_LABELS[KIND_USER])


def find_user(pool, name) -> User | None:
    want = str(name or "").strip()
    for u in pool or ():
        if u.name == want:
            return u
    return None


def _as_user(item) -> User | None:
    """把存下来的一条（dict / User / 裸名字）规整成 User；不合法的返回 None（直接丢）。"""
    if isinstance(item, User):
        name, kind = item.name, item.kind
    elif isinstance(item, dict):
        name, kind = item.get("name"), item.get("kind")
    elif isinstance(item, str):
        name, kind = item, KIND_USER
    else:
        return None
    s = str(name or "").strip()
    if not MEMBER_NAME_RE.match(s):
        return None
    return User(s, kind if kind in MEMBER_KINDS else KIND_USER)


def normalize_pool(items, self_name: str = "") -> list[User]:
    """把存下来的池子规整成 list[User]：不合法的丢掉、重名去重（先出现的在前）。

    self_name（设置里的用户名）给了就一定在池子里、且一定是普通用户：
    已在池子里但是 AI Agent → 原位拉回普通用户；不在 → 补在末尾。
    """
    out: list[User] = []
    for item in (items if isinstance(items, (list, tuple)) else ()):
        u = _as_user(item)
        if u is not None and find_user(out, u.name) is None:
            out.append(u)
    me = str(self_name or "").strip()
    if MEMBER_NAME_RE.match(me):
        out = [User(me, KIND_USER) if u.name == me else u for u in out]
        if find_user(out, me) is None:
            out.append(User(me, KIND_USER))
    return out


def merge_pool(pool, names) -> tuple[list[User], int]:
    """把一批名字并进池子（升级 / 导入时用）：缺的才加成普通用户，已有的类型不动。

    返回 (新池子, 新加了几个人)；入参不被改。跑多少遍都一样。
    """
    out = list(pool or ())
    added = 0
    if isinstance(names, str):                   # 手滑传了一个名字：当成一个，别按字符拆
        names = [names]
    for raw in (names if isinstance(names, (list, tuple)) else ()):
        u = _as_user(raw)
        if u is None or find_user(out, u.name) is not None:
            continue
        out.append(u)
        added += 1
    return out, added


def _case_clash(pool, name: str) -> User | None:
    """和 name 只差 ASCII 大小写的已有用户（显式新增 / 改名时算重名，免得出现长得一样的两个人）。"""
    low = name.casefold()
    for u in pool or ():
        if u.name != name and u.name.casefold() == low:
            return u
    return None


def add_user(pool, name, kind: str = KIND_USER) -> list[User]:
    """往池子里加一位（排在末尾）。重名（含只差大小写）、名字 / 类型不合法都拒绝。"""
    name = clean_member_name(name)
    kind = clean_kind(kind)
    hit = find_user(pool, name)
    if hit is not None:
        raise ValueError("用户「%s」已经在用户池里了" % name)
    twin = _case_clash(pool, name)
    if twin is not None:
        raise ValueError("用户「%s」已经在用户池里了（名字不分大小写算重名）" % twin.name)
    return list(pool or ()) + [User(name, kind)]


def rename_user(pool, old, new, self_name: str = "") -> tuple[list[User], bool]:
    """给一位用户改名：新名字没人用 → 原位换；已经有同名用户 → 两个**合并**。

    返回 (新池子, 是否合并)。合并 = 被改名的这位删掉，已有的那位位置 / 类型不变
    （调用方据此把各仓库成员和卡片指派并过去，同标签 / 卡片类型改名的口径，台账 #76）。
    self_name 是我的用户名：它改名后调用方要把用户名一起换掉；
    它只能并进普通用户，不能并进 AI Agent。
    """
    old_s = str(old or "").strip()
    src = find_user(pool, old_s)
    if src is None:
        raise KeyError("用户不存在：%s" % old_s)
    new_s = clean_member_name(new)
    if new_s == old_s:
        return list(pool or ()), False
    dst = find_user(pool, new_s)
    if dst is None:
        twin = _case_clash(pool, new_s)
        if twin is not None:
            raise ValueError("用户「%s」已经在用户池里了（名字不分大小写算重名）" % twin.name)
        return [User(new_s, u.kind) if u.name == old_s else u for u in pool or ()], False
    if old_s == str(self_name or "").strip() and dst.kind != KIND_USER:
        raise ValueError("「%s」是 AI Agent 用户；我的用户名必须是普通用户，不能并进去" % dst.name)
    return [u for u in pool or () if u.name != old_s], True


def set_user_kind(pool, name, kind, self_name: str = "") -> list[User]:
    """改类型（普通用户 ↔ AI Agent）。我的用户名只能是普通用户。"""
    kind = clean_kind(kind)
    name = str(name or "").strip()
    if find_user(pool, name) is None:
        raise KeyError("用户不存在：%s" % name)
    if name == str(self_name or "").strip() and kind != KIND_USER:
        raise ValueError("「%s」是我的用户名，必须是普通用户，不能改成 AI Agent" % name)
    return [User(u.name, kind) if u.name == name else u for u in pool or ()]


def remove_user(pool, name, self_name: str = "", in_projects=()) -> list[User]:
    """从池子里删一位。我的用户名不能删；还是仓库成员的不能删（in_projects = 仓库名清单）。"""
    name = str(name or "").strip()
    if find_user(pool, name) is None:
        raise KeyError("用户不存在：%s" % name)
    if name == str(self_name or "").strip():
        raise ValueError("「%s」是我的用户名，不能删除（要换名字就右键改名）" % name)
    refs = [str(p) for p in (in_projects or ()) if str(p)]
    if refs:
        raise ValueError("「%s」还是 %d 个仓库的成员（%s），先在仓库设置里把它移除再删"
                         % (name, len(refs), "、".join(refs)))
    return [u for u in pool or () if u.name != name]


def set_self(pool, user_name: str) -> list[User]:
    """用户名框 = 切换「我是池子里的谁」：不在池子里就建一位普通用户（旧名字留在池子里）。

    名字是 AI Agent 用户时拒绝（我的用户名必须是普通用户）；清空用户名不动池子。
    """
    name = str(user_name or "").strip()
    if not name:
        return list(pool or ())
    name = clean_member_name(name)
    hit = find_user(pool, name)
    if hit is None:
        return list(pool or ()) + [User(name, KIND_USER)]
    if hit.kind != KIND_USER:
        raise ValueError("「%s」是 AI Agent 用户，不能当我的用户名；先在用户管理里把它改成普通用户"
                         % name)
    return list(pool or ())


def check_removable(names, name: str, project: str = "") -> None:
    """从仓库成员清单里移除一位前的检查：每个仓库至少保留一个成员。"""
    left = [str(n) for n in (names or ()) if str(n) != str(name or "").strip()]
    if names and not left:
        where = "仓库「%s」" % project if project else "仓库"
        raise ValueError("%s至少保留一个成员，不能移除「%s」" % (where, name))


def to_dicts(pool) -> list[dict]:
    """出口用：list[User] → 可存盘 / 可 JSON 的 list[dict]。"""
    return [u.to_dict() for u in pool or ()]


def member_kinds(pool, names) -> dict[str, str]:
    """给一批名字标类型：池子里有的按池子，没有的按普通用户（升级中途 / 手改过配置时不至于报错）。"""
    return {str(n): (find_user(pool, n).kind if find_user(pool, n) else KIND_USER)
            for n in (names or ())}
