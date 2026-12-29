# -*- coding: utf-8 -*-
"""新建卡片描述框按内容自适应高度。

说明：
 1. 一行起；内容有几行就长几行；最高 10 行，超过后框内自己出滚动条；
 2. 手动拖过右下角之后，本次新建内不再自动改高度；关掉重开恢复「一行起、最多 10 行」；
 3. 原有滚动复位、尺寸不持久化、截止日期默认空保持不变。
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

UI = os.path.join(ROOT, "adapters", "ui")
APP_JS = os.path.join(UI, "app.js")
STYLE_CSS = os.path.join(UI, "style.css")
INDEX_HTML = os.path.join(UI, "index.html")


def _block(src, start, end):
    i = src.index(start)
    j = src.index(end, i + len(start))
    return src[i:j]


def test_autogrow_function_and_cap():
    src = open(APP_JS, encoding="utf-8").read()
    fn = _block(src, "function wireAutoGrowNew(ta)", "\nfunction insertAtCursor(")
    for needle in ("ta.style.height = \"auto\"", "ta.scrollHeight", "Math.min(m.tenRows",
                   "Math.max(m.oneRow", "ta.dataset.manual === \"1\"", "ta.dataset.autoH",
                   "ta._fitAuto = fit", "ta.addEventListener(\"input\", fit)",
                   "lh * 10"):
        assert needle in fn, "wireAutoGrowNew 缺少：%s" % needle
    assert "Math.min(m.tenRows" in fn and "lh * 10" in fn, "最高 10 行上限"
    # 只在输入时改高度（不挂定时器 / 不监听全局）
    assert "setInterval" not in fn and "requestAnimationFrame" not in fn


def test_wired_once_and_reset_on_reopen():
    src = open(APP_JS, encoding="utf-8").read()
    bind = _block(src, "  $(\"#cancelNew\").onclick = closeNew;", "/* 深色对话框")
    assert 'textarea[name="description"]' in bind and "wireAutoGrowNew(descTa)" in bind
    open_new = _block(src, "function openNew()", "\nfunction closeNew()")
    assert "delete descTa.dataset.manual" in open_new, "重开要清掉手动拖过的标记"
    assert "descTa._fitAuto()" in open_new, "重开要按当前内容（空）复位成一行起"
    assert "descTa.style.height = \"\"" in open_new, "尺寸不持久化仍在"


def test_css_and_html_default_one_row():
    css = open(STYLE_CSS, encoding="utf-8").read()
    rule = re.search(r"(?m)^#form textarea\[name=\"description\"\]\{([^}]*)\}", css)
    assert rule, "找不到新建描述框样式"
    body = rule.group(1)
    assert "min-height:0" in body, "min-height 不能把自动高度撑回 11em"
    assert "min-height:11em" not in body
    assert "resize:vertical" in body, "手动竖向拉伸点保留"
    assert "overflow-y:auto" in body, "超过 10 行后框内出滚动条"
    html = open(INDEX_HTML, encoding="utf-8").read()
    ta = re.search(r'<textarea name="description"[^>]*>', html)
    assert ta and 'rows="1"' in ta.group(0), "新建描述框默认一行起"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
