# -*- coding: utf-8 -*-
"""项目注册表：每个项目 = 一个独立的 sqlite 文件，路径自己挑（可以放在云盘目录里）。

为什么要这层（2026-11-30 用户 1b）：
  · 原来所有项目挤在 `%LOCALAPPDATA%\\BugTavern\\bugtavern.db` 一个库里，
    想「这个项目放本地、那个项目放云盘」做不到；
  · 参考 Obsidian 的 vault 思路：**库在哪由文件夹位置决定**，程序只记住路径。
    所以这里只有一张清单（code / name / alias / db 路径 / 颜色），不存业务数据。

名字口径（2026-12-01 用户 2 / 5）：建项目只要名字，中文英文都行；
`code` 是创建时定下的稳定标识（默认 = 名字），`alias` 可选、纯为省敲字。

配置文件默认 `%LOCALAPPDATA%\\BugTavern\\workspaces.json`（可用 BT_DATA_DIR 改）。
"""
from __future__ import annotations

import json
import os
import re

# 项目名 / 代号要能当文件夹名：不许路径分隔符与控制字符
_BAD = re.compile(r'[\x00-\x1f\\/:*?"<>|]')


def _clean(s: str) -> str:
    return (s or "").strip()


def valid_key(s: str) -> bool:
    s = _clean(s)
    return bool(s) and len(s) <= 40 and not _BAD.search(s)


def config_dir() -> str:
    """配置目录：与旧库同一个地方，BT_DATA_DIR 优先（与 sqlite_repo.data_dir 保持一致）。"""
    d = os.environ.get("BT_DATA_DIR")
    if d:
        return d
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "BugTavern")


def _safe_dirname(s: str) -> str:
    """把项目代号变成安全的文件夹名（中文原样保留，只挡掉非法字符）。"""
    out = _BAD.sub("_", _clean(s)).strip(" .") or "project"
    return out[:40]


class Workspaces:
    """项目清单（顺序 = 界面里显示的顺序）。"""

    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(config_dir(), "workspaces.json")
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)

    # ---------- 读写 ----------
    def _read(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {}
        except Exception:                       # noqa: BLE001  配置坏了不能让程序起不来
            return {}

    def load(self) -> list[dict]:
        data = self._read()
        rows = data.get("projects") or []
        out = []
        for r in rows:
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
        """用户主动移除过的项目代号（小写）。

        2026-12-05 #4：旧单库拆库的 bootstrap 每次启动都会把旧库里、清单里没有的项目
        重新加回来 —— 用户移除 TT 后它又冒出来。记一条 tombstone，bootstrap 就跳过它；
        以后显式重新 add 同名项目时再清掉。
        """
        data = self._read()
        return {_clean(str(c)).casefold() for c in (data.get("removed") or []) if _clean(str(c))}

    def save(self, rows: list[dict]) -> None:
        """原子写：先写临时文件再 replace，避免写一半断电留下半截 JSON。"""
        data = self._read()
        data["version"] = 2
        data["projects"] = rows
        self._write(data)

    def _write(self, data: dict) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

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
        self.save(rows)
        self._clear_tombstone(code)             # 显式重新加回来 = 撤销移除标记
        return row

    def _clear_tombstone(self, code: str) -> None:
        want = _clean(code).casefold()
        data = self._read()
        removed = [c for c in (data.get("removed") or [])
                   if _clean(str(c)).casefold() != want]
        if "removed" in data:
            data["removed"] = removed
            self._write(data)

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
        data = self._read()
        data["projects"] = keep
        if tombstone:
            removed = {_clean(str(c)) for c in (data.get("removed") or []) if _clean(str(c))}
            removed.add(_clean(code))
            data["removed"] = sorted(removed)
        self._write(data)
        return True

    def default_db(self, code: str) -> str:
        """新项目的默认落点：配置目录下 projects/<项目名>/issues.db（之后可整个文件夹搬走）。"""
        return os.path.join(config_dir(), "projects", _safe_dirname(code), "issues.db")
