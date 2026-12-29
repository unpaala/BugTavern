# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Callable

from .model import NAME_RE, Project, repo_name_problem
from .repository import ProjectRepository


def _key(s: str) -> str:
    """比对用的键：ASCII 不分大小写，中文原样。"""
    return (s or "").strip().casefold()


class ProjectBook:
    def __init__(self, repo: ProjectRepository, now: Callable[[], str]):
        self.repo = repo
        self.now = now

    def add(self, name: str, alias: str = "", repo_path: str = "", note: str = "",
            db_path: str | None = None, parent: str | None = None) -> Project:
        """建项目：只给名字就够（中文 / 英文都行），code 默认取名字。

 alias 可选，纯为省敲字；db_path 可选（旧的显式库路径兼容）；
 parent 可选 = 仓库父目录。
        """
        raw_name = "" if name is None else str(name)
        if not raw_name.strip():
            raise ValueError("项目名字不能为空")
        if raw_name != raw_name.strip():
            raise ValueError("仓库名字不能以空格开头或结尾（不能用作文件夹名）")
        name = raw_name.strip()
        if not NAME_RE.match(name):
            raise ValueError("项目名字不能含 \\ / : * ? \" < > | 这些字符，也不要超 40 字")
        # 新建仓库时仓库名必须能原样当文件夹名
        problem = repo_name_problem(name)
        if problem:
            raise ValueError(problem)
        if self.repo.get_project(name) or self.resolve(name):
            raise ValueError("项目 %s 已存在" % name)
        alias = (alias or "").strip()
        if alias and self.resolve(alias):
            raise ValueError("别名 %s 已经被别的项目占了" % alias)
        p = Project(code=name, name=name, repo_path=repo_path, note=note,
                    alias=alias, created_at=self.now())
        # 每个项目一个独立库；不传路径时由仓储落在默认父目录的 <仓库名>/issues.db
        try:
            if parent is not None:
                self.repo.add_project(p, db_path=db_path, parent=parent)
            else:
                self.repo.add_project(p, db_path=db_path)
        except TypeError:                    # 老仓储（单库）没有这个参数
            self.repo.add_project(p)
        return p

    def list(self) -> list[Project]:
        return self.repo.list_projects()

    def resolve(self, token: str) -> Project | None:
        """按 code / 名字 / 别名任一匹配（ASCII 不分大小写）。"""
        want = _key(token)
        if not want:
            return None
        for p in self.repo.list_projects():
            if want in (_key(p.code), _key(p.name), _key(p.alias)):
                return p
        return None

    def get(self, token: str) -> Project:
        p = self.resolve(token)
        if p is None:
            raise KeyError("找不到项目 %s；先 bt project add \"项目名\"" % token)
        return p

    def ensure(self, token: str, name: str = "") -> Project:
        """看板 / API 里用：有就取，没有就建（避免「项目必须先建」的摩擦）。"""
        token = (token or "").strip()
        p = self.resolve(token)
        return p if p else self.add(token or name)

    def rename(self, token: str, name: str) -> Project:
        """只改显示名，不动 code，也不动任何条目编号。"""
        p = self.get(token)
        name = (name or "").strip()
        if not name or not NAME_RE.match(name):
            raise ValueError("项目名字不合法")
        self.repo.rename_project(p.code, name)
        return self.get(p.code)
