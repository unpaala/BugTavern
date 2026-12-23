# -*- coding: utf-8 -*-
"""项目：只是一个分组 + 一块自己的库文件；**不再决定条目编号**。

口径（2026-12-01 用户 2 / 5）：
  · 建项目只要一个**名字**，中文英文都行，不必先起简称；
  · `code` 是创建时定下的稳定标识（默认 = 名字），之后改 `name` 不动任何东西；
  · `alias` 可选，纯为省敲字（`bt ls -p tt`）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 名字 / code 允许中文、字母、数字、空格与 - _ . ；不能含路径分隔符等（要拿来当目录名）
NAME_RE = re.compile(r"^[^\x00-\x1f\\/:*?\"<>|]{1,40}$")
# 旧版短码规则：只用于「敲起来方便」的建议，不再强制
CODE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,7}$")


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
