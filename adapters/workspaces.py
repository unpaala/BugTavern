# -*- coding: utf-8 -*-
"""项目注册表：每个项目 = 一个独立的 sqlite 文件，路径自己挑（可以放在云盘目录里）。

仓库清单、移除记录从 `workspaces.json` 合并进数据目录的
`system.db`（`projects` / `removed` 表），`Workspaces` 的对外接口保持不变。
"""
from __future__ import annotations

import os
import re

from . import data_dir as data_dir_mod
from .system_db import SystemDB, db_path_for_hint

# 项目名 / 代号要能当文件夹名：不许路径分隔符与控制字符
_BAD = re.compile(r'[\x00-\x1f\\/:*?"<>|]')


def default_repo_parent() -> str:
    """新仓库默认父目录 = 软件目录下的 REPOSITORY。

 软件目录：源码 = 仓库根目录；便携版 = exe 所在目录（runtime.install_root）。
 不是系统数据目录（%LOCALAPPDATA%\\BugTavern_System / BT_DATA_DIR）；自动化隔离测试可用
 BT_REPOSITORY_ROOT 覆盖默认父目录。
    """
    override = str(os.environ.get("BT_REPOSITORY_ROOT") or "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    from . import runtime
    return os.path.join(runtime.install_root(), "REPOSITORY")


def _clean(s: str) -> str:
    return (s or "").strip()


def valid_key(s: str) -> bool:
    s = _clean(s)
    return bool(s) and len(s) <= 40 and not _BAD.search(s)


def config_dir() -> str:
    """当前数据目录（与 sqlite_repo.data_dir 一致）：BT_DATA_DIR → location.json → 默认。"""
    return data_dir_mod.resolve_data_dir()


def _safe_dirname(s: str) -> str:
    """把项目代号变成安全的文件夹名（中文原样保留，只挡掉非法字符）。"""
    out = _BAD.sub("_", _clean(s)).strip(" .") or "project"
    return out[:40]


class Workspaces:
    """项目清单（顺序 = 界面里显示的顺序）。"""

    def __init__(self, path: str | None = None):
        base = data_dir_mod.ensure_data_dir() if not path else None
        self.path = path or os.path.join(base, "workspaces.json")
        self._db = SystemDB(db_path_for_hint(self.path))

    # ---------- 读写 ----------
    def _read(self) -> dict:
        return {"version": 2, "projects": self._db.projects_all(),
                "removed": self._db.removed_all()}

    def load(self) -> list[dict]:
        out = []
        for r in self._db.projects_all():
            code = _clean(str(r.get("code") or ""))
            db = str(r.get("db") or "")
            if not code or not db:
                continue
            out.append({
                "code": code,
                "name": _clean(str(r.get("name") or code)) or code,
                "alias": _clean(str(r.get("alias") or "")),
                "db": db,
                "color": str(r.get("color") or ""),
                "repo": str(r.get("repo") or ""),
                "agents_md": str(r.get("agents_md") or ""),
            })
        return out

    def removed_codes(self) -> set[str]:
        """用户主动移除过的项目代号（小写）—— 存在 system.db 的 removed 表。"""
        return {_clean(str(c)).casefold() for c in self._db.removed_all() if _clean(str(c))}

    def save(self, rows: list[dict]) -> None:
        self._db.projects_replace(rows or [])

    # ---------- 增删查 ----------
    def get(self, code: str) -> dict | None:
        want = _clean(code).casefold()
        for r in self.load():
            if r["code"].casefold() == want:
                return r
        return None

    def db_for(self, code: str) -> str | None:
        r = self.get(code)
        return r["db"] if r else None

    def add(self, code: str, name: str, db: str, color: str = "", alias: str = "",
            repo: str = "", agents_md: str = "") -> dict:
        code = _clean(code)
        if not valid_key(code):
            raise ValueError("项目标识不合法：%r（不能含 \\ / : * ? \" < > |，也不要超 40 字）" % code)
        db = os.path.abspath(db)
        rows = self.load()
        if any(r["code"].casefold() == code.casefold() for r in rows):
            raise ValueError("项目标识 %s 已存在" % code)
        if any(os.path.normcase(r["db"]) == os.path.normcase(db) for r in rows):
            raise ValueError("这个库文件已经被另一个项目占用了：%s" % db)
        row = {"code": code, "name": _clean(name) or code, "alias": _clean(alias),
               "db": db, "color": color, "repo": str(repo or "").strip(),
               "agents_md": str(agents_md or "").strip()}
        rows.append(row)
        # 登记新仓库与撤销移除标记同一事务：要么都成功，要么都回滚
        self._db.projects_replace_with_removed(rows, clear_removed=code)
        return row

    def update(self, code: str, **kw) -> dict | None:
        want = _clean(code).casefold()
        rows = self.load()
        hit = None
        for r in rows:
            if r["code"].casefold() == want:
                for k in ("name", "db", "color", "alias", "repo", "agents_md"):
                    if k in kw and kw[k] is not None:
                        r[k] = os.path.abspath(kw[k]) if k == "db" else _clean(str(kw[k]))
                hit = r
                break
        if hit:
            self.save(rows)
        return hit

    def remove(self, code: str, tombstone: bool = True) -> bool:
        """从清单移除。tombstone=True（用户移除）时记一条标记，防止旧单库 bootstrap 又加回来；
 导入失败回滚这类内部调用传 False，不落标记。"""
        want = _clean(code).casefold()
        rows = self.load()
        keep = [r for r in rows if r["code"].casefold() != want]
        if len(keep) == len(rows):
            return False
        if tombstone:
            # 摘除项目与落移除标记同一事务，避免半截状态
            self._db.projects_replace_with_removed(keep, add_removed=_clean(code))
        else:
            self.save(keep)
        return True

    def default_db(self, code: str) -> str:
        """新项目的默认落点：软件目录下 REPOSITORY/<仓库名>/issues.db。

 文件夹名必须与仓库名完全一致；不合法名字（只可能来自旧数据兜底）才退化成安全名。
        """
        from core.projects.model import repo_name_problem
        name = _clean(code)
        if repo_name_problem(name):
            name = _safe_dirname(name)
        return os.path.join(default_repo_parent(), name, "issues.db")

    def legacy_data_db(self, code: str) -> str:
        """旧单库拆库（历史兼容）：放本清单所在数据目录的 projects/<项目名>/issues.db。

以 `self.path` 所在目录为准（不再取全局 ensure_data_dir）——
 显式传入临时 / 外部清单路径时不会把旧单库拆到别处（真实默认目录）去，避免覆盖哨兵 / 既有库。
        """
        base = os.path.dirname(os.path.abspath(self.path))
        return os.path.join(base, "projects", _safe_dirname(code), "issues.db")
