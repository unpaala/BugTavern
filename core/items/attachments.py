# -*- coding: utf-8 -*-
"""附件命名的口径（纯函数：不碰文件，只算名字）。

台账 #60（2026-12-09 用户）：更新正文里用 [文件名] 指向同一条更新的某个附件，
所以**一条更新内附件名必须唯一**。粘贴进来的图片浏览器一律叫 image.png，
不处理的话三个附件同名、[image.png] 说不清指谁。
"""
from __future__ import annotations

from typing import Sequence


def split_ext(name: str) -> tuple[str, str]:
    """拆成（主名，扩展名）。没有扩展名、或只有前导点（.gitignore）时扩展名为空。"""
    i = name.rfind(".")
    if i <= 0:
        return name, ""
    return name[:i], name[i:]


def unique_attachment_names(names: Sequence[str]) -> list[str]:
    """一条更新里的附件名去重：先来的保留原名，后来的同名加 -2、-3…（插在扩展名前）。

    比较不分大小写（Windows 上 Image.png 和 image.png 是同一个名字）。
    序号取「还没被占用的最小值」—— 列表里本来就有 image-2.png 时自动跳到 -3。
    输入顺序 = 输出顺序，长度相同；不含同名时原样返回。
    """
    used: set[str] = set()
    out: list[str] = []
    for raw in names:
        name = str(raw)
        stem, ext = split_ext(name)
        cand, n = name, 2
        while cand.casefold() in used:
            cand = "%s-%d%s" % (stem, n, ext)
            n += 1
        used.add(cand.casefold())
        out.append(cand)
    return out
