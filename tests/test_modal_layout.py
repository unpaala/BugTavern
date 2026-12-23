# -*- coding: utf-8 -*-
"""台账 #86（2026-12-24 用户）：窗口变小时，软件内弹窗不能超出窗口底边。

口径：
  1. 弹层上下留白随窗口高度缩放（vh），底部始终留出间距；
  2. 小窗最大高度 = 窗口高度 − 上下留白，内容超出时小窗内部滚动（滚动条 + 滚轮）；
  3. 通用对话框（.modal.dlg）沿用同一套留白，不再写死 24px。
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STYLE_CSS = os.path.join(ROOT, "adapters", "ui", "style.css")


def _rule(src, selector):
    m = re.search(r"(?m)^%s\{([^}]*)\}" % re.escape(selector), src)
    assert m, "找不到 CSS 规则：%s" % selector
    return m.group(1)


def test_modal_padding_scales_with_window_height():
    src = open(STYLE_CSS, encoding="utf-8").read()
    modal = _rule(src, ".modal")
    assert "--modal-top:max(28px,5vh)" in modal
    assert "--modal-bottom:max(24px,8vh)" in modal
    sheet = _rule(src, ".sheet")
    assert "max-height:calc(100vh - var(--modal-top) - var(--modal-bottom))" in sheet
    assert "overflow-y:auto" in sheet
    assert "overscroll-behavior:contain" in sheet


def test_generic_dialog_uses_same_padding():
    src = open(STYLE_CSS, encoding="utf-8").read()
    dlg = _rule(src, ".modal.dlg")
    assert "padding:" not in dlg, ".modal.dlg 不应再写死 padding，否则小窗底部间距失效"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")