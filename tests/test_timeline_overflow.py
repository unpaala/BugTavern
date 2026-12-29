# -*- coding: utf-8 -*-
"""时间线记录自动换行，不出现横向滚动条。

 部分卡片的记录（时间线更新 / 评论）出现横向滚动条、文字越出文本框，应不出现横滚且完整换行。

说明：
 · 记录正文里的路径 / 长连续字符 / 行内代码 / 链接 / 附件名必须在记录框内自动换行
 （overflow-wrap:anywhere，继承到 b / i / code / a / 标题 / 列表项），内容一字不丢；
 · 时间线不出现横向滚动条、文字不越出更新框 / 时间线；窄窗口与窄详情（含 wide 受
 max-width:calc(100vw - 210px) 限制）同样成立；
 · 不靠 overflow-x:hidden 掩盖；保留时间线纵向滚动与图片缩略尺寸。

验证：源码 CSS / JS 检查 +（有 node + Edge 时）真实 WebUI 布局实测，全部隔离临时数据。
"""
from __future__ import annotations

import gc
import io
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                               # noqa: E402
from _ui_layout_common import (edge_path, make_base_fixture,     # noqa: E402
                               run_ui_driver)

UI = os.path.join(ROOT, "adapters", "ui")
APP_JS = os.path.join(UI, "app.js")
STYLE_CSS = os.path.join(UI, "style.css")

LONG_TOKEN = "A" * 240
PATH_TOKEN = ("C:/Users/example/Workspace/BugTavern/project/temp/"
              "sample/report.md")
URL_TOKEN = "https://example.invalid/" + "b" * 160
COMMENT_TEXT = ("路径：%s\n连续字符：%s\n行内长串：%s\n短行结尾"
                % (PATH_TOKEN, LONG_TOKEN, URL_TOKEN))
LONG_FILE_NAME = "long_" + "x" * 70 + ".txt"


def _rules(css, selector):
    pat = r"(?m)^%s\s*\{([^}]*)\}" % re.escape(selector)
    return [m.group(1) for m in re.finditer(pat, css)]


def test_css_wraps_timeline_text_without_hiding_overflow():
    css = io.open(STYLE_CSS, encoding="utf-8").read()
    assert css.count("/*") == css.count("*/")
    assert css.count("{") == css.count("}")

    cmt = _rules(css, ".tl .e-comment .cmt-text")
    assert len(cmt) == 1, cmt
    body = cmt[0]
    for needle in ("white-space:pre-wrap", "overflow-wrap:anywhere",
                   "min-width:0", "max-width:100%"):
        assert needle in body, "时间线记录正文缺少 %s：%s" % (needle, body)
    assert "overflow-x" not in body, "不能靠 overflow-x:hidden 掩盖"

    # 继承到 markdown 行内元素 / 标题 / 变更行，以及通用时间线条目
    assert any("overflow-wrap:anywhere" in b for b in _rules(css, ".tl .e"))
    md_css = css[css.index(".cmt-text .mdh"):css.index(".cmt-text .mdli") + 120]
    assert "white-space" not in md_css  # 行内 markdown 元素不另设 nowrap

    # 记录框与时间线内容盒不撑破容器
    comment = _rules(css, ".tl .e-comment")[0]
    assert "min-width:0" in comment and "max-width:100%" in comment
    tl_inner = _rules(css, ".tlscroll .tl")
    assert tl_inner and "min-width:0" in tl_inner[0] and "max-width:100%" in tl_inner[0]
    att_wrap = _rules(css, ".att-wrap")[0]
    assert "flex-wrap:wrap" in att_wrap and "min-width:0" in att_wrap
    att_file = _rules(css, ".att-file")[0]
    assert "overflow-wrap:anywhere" in att_file and "max-width:100%" in att_file

    # 时间线仍可纵向滚动，没有用 overflow-x:hidden 遮盖
    tlscroll = _rules(css, ".tlscroll")[0]
    assert "overflow:auto" in tlscroll and "overflow-x" not in tlscroll
    assert ".tlscroll .tl{min-width:0;max-width:100%}" in css


def test_render_comment_keeps_full_long_text():
    node = shutil.which("node")
    if not node:
        return
    src = io.open(APP_JS, encoding="utf-8").read()
    esc_line = re.search(r"^const esc = .*$", src, re.M)
    assert esc_line, "找不到 esc"
    md = src[src.index("function mdRender("):src.index("function renderComment(")]
    rc = src[src.index("function renderComment("):src.index("function expandTimeline(")]
    script = "\n".join([
        esc_line.group(0),
        "const T = k => k;",
        "function fmtSize(n) { return n + 'B'; }",
        md,
        rc,
        "const p = { text: %s, attachments: [{id: 1, name: %s, size: 5, is_image: false,"
        " url: '/api/file?p=Demo&id=1'}] };" % (json.dumps(COMMENT_TEXT), json.dumps(LONG_FILE_NAME)),
        "const html = renderComment(p, 'Demo', {});",
        "console.log(JSON.stringify({ html, text: %s }));" % json.dumps(COMMENT_TEXT),
    ])
    r = subprocess.run([node, "-"], input=script, capture_output=True, text=True,
                       encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    html = got["html"]
    assert '<div class="cmt-text">' in html
    # 完整内容全部保留（没有被截断 / 省略 / 改写）
    for token in (PATH_TOKEN, LONG_TOKEN, URL_TOKEN, "短行结尾", LONG_FILE_NAME):
        assert token in html, "记录正文 / 附件名被截断：%s" % token[:40]
    assert "…" not in html


def test_real_browser_timeline_has_no_horizontal_scroll_or_overflow():
    if not shutil.which("node") or not edge_path():
        print("（没装 node 或 Edge，UI 浏览器实测跳过）")
        return
    with isolated_env(data_dir=True, repo_root=True) as root:
        ms, board = make_base_fixture()
        try:
            card = board.create("Demo", "记录横向滚动与文字越界", kind="Bug",
                                actor="alice", owner="alice", description="时间线长文本换行")
            metas = ms.add_attachments(card.id, [
                {"name": LONG_FILE_NAME, "data": b"hello world", "mime": "text/plain"}],
                actor="alice", project="Demo")
            board.comment(card.id, COMMENT_TEXT, actor="alice",
                          attachments=metas, project="Demo")
            got = run_ui_driver("timeline", ms, root)
        finally:
            try:
                ms._cache.clear()
            except Exception:                         # noqa: BLE001
                pass
            gc.collect()

    views = got["views"]
    assert [v["label"] for v in views] == [
        "wide-1400x900", "narrow-900x600", "narrow-560x820", "narrow-560x820-wide"]
    expected_flat = COMMENT_TEXT.replace("\n", "")
    for v in views:
        label = v["label"]
        assert v["scrollWidth"] <= v["clientWidth"], (
            "%s 时间线出现横向滚动：clientWidth=%s scrollWidth=%s"
            % (label, v["clientWidth"], v["scrollWidth"]))
        assert v["maxScrollLeft"] == 0, "%s 还能横向滚动：%s" % (label, v["maxScrollLeft"])
        assert v["bad"] == [], "%s 有元素越出时间线：%s" % (label, v["bad"])
        assert v["textRects"], "%s 时间线里没有记录正文" % label
        for tr in v["textRects"]:
            assert tr["overflowWrap"] == "anywhere", (label, tr)
            assert tr["right"] <= v["tlRight"] + 1, (label, tr, v["tlRight"])
        for cr in v["commentRects"]:
            assert cr["right"] <= v["tlRight"] + 1, (label, cr, v["tlRight"])
        assert v["attRects"], "%s 没有附件" % label
        for ar in v["attRects"]:
            assert ar["right"] <= v["tlRight"] + 1, (label, ar, v["tlRight"])
        assert LONG_FILE_NAME in v["attRects"][0]["text"], (label, v["attRects"][0]["text"])
        # 完整内容保留（<br> 不进入 textContent，所以去掉换行比较）
        assert v["fullText"] == expected_flat, (label, len(v["fullText"]), len(expected_flat))
        for token in (PATH_TOKEN, LONG_TOKEN, URL_TOKEN):
            assert token in v["fullText"], (label, token[:30])


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
