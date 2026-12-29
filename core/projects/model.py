# -*- coding: utf-8 -*-
"""项目：只是一个分组 + 一块自己的库文件；**不再决定条目编号**。

说明：
 · 建项目只要一个**名字**，中文英文都行，不必先起简称；
 · `code` 是创建时定下的稳定标识（默认 = 名字），之后改 `name` 不动任何东西；
 · `alias` 可选，纯为省敲字（`bt ls -p tt`）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 名字 / code 允许中文、字母、数字、空格与 - _ .；不能含路径分隔符等（要拿来当目录名）
NAME_RE = re.compile(r"^[^\x00-\x1f\\/:*?\"<>|]{1,40}$")
# 旧版短码规则：只用于「敲起来方便」的建议，不再强制
CODE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,7}$")

# 仓库名 = 仓库文件夹名。Windows 保留设备名不能当目录名。
_WIN_RESERVED = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + ["COM%d" % i for i in range(1, 10)]
    + ["LPT%d" % i for i in range(1, 10)]
)


def repo_name_problem(name: str) -> str:
    """仓库名能否原样当文件夹名；能就返回空串，否则返回给用户看的原因。

 纯规则（不碰文件系统）：空 / 超 40 字 / 含路径分隔符或控制字符 / 以空格或点结尾 /
 `.`、`..` / Windows 保留设备名（含带扩展名形式，如 `CON.txt`）都不行。
    """
    s = "" if name is None else str(name)
    if not s.strip():
        return "仓库名字不能为空"
    if s != s.strip():
        return "仓库名字不能以空格开头或结尾（不能用作文件夹名）"
    if len(s) > 40:
        return "仓库名字不能超过 40 字"
    if any(ord(c) < 32 for c in s) or any(c in '\\/:*?"<>|' for c in s):
        return "仓库名字不能含 \\ / : * ? \" < > | 或控制字符（文件夹名必须与仓库名完全一致）"
    if s in (".", "..") or s.endswith((" ", ".")):
        return "仓库名字不能是 . / ..，也不能以空格或句点结尾（不能用作文件夹名）"
    if s.split(".")[0].strip().upper() in _WIN_RESERVED:
        return "「%s」是 Windows 保留设备名，不能用作仓库文件夹名" % s
    return ""


@dataclass(frozen=True)
class Project:
    code: str              # 稳定标识（创建时定，默认同名字）
    name: str
    repo_path: str = ""    # 软件项目：本地 git 仓库（可选）
    note: str = ""
    alias: str = ""        # 可选短别名，方便 CLI 敲
    created_at: str = ""

    def to_dict(self) -> dict:
        return {"code": self.code, "name": self.name, "alias": self.alias,
                "repo_path": self.repo_path, "note": self.note,
                "created_at": self.created_at}
