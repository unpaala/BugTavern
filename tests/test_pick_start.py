# -*- coding: utf-8 -*-
"""台账 #72 追修：选目录/重定向对话框从代码仓库打开，没有链接就回到 BugTavern 仓库根。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters import gui  # noqa: E402


def test_pick_start_uses_repo_or_falls_back_to_bugtavern_root():
    api = gui.GuiApi()
    assert api._pick_start("") == gui.ROOT
    assert api._pick_start("Z:/definitely/not/here") == gui.ROOT
    assert api._pick_start(gui.ROOT) == gui.ROOT
    assert api._pick_start(os.path.dirname(gui.ROOT)) == os.path.dirname(gui.ROOT)


if __name__ == "__main__":
    test_pick_start_uses_repo_or_falls_back_to_bugtavern_root()
    print("ok")
