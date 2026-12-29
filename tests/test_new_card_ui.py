# -*- coding: utf-8 -*-
"""新建卡片界面与表单行为。

 · 标签显示改为与卡片类型一致的可多选 chip（点击高亮，不用复选框）；
 · 新建卡片弹窗标题与底部按钮固定，只有中间内容滚动；
 · 新建卡片截止日期可留空、默认不选，最少字段即可建卡。

纯源码 / 隔离临时数据回归，不碰真实配置与台账。
"""
from __future__ import annotations

import contextlib
import gc
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")
INDEX_HTML = os.path.join(ROOT, "adapters", "ui", "index.html")
STYLE_CSS = os.path.join(ROOT, "adapters", "ui", "style.css")


def _block(src, start, end):
    a = src.index(start)
    b = src.index(end, a + len(start))
    return src[a:b]


def _node_tag_choices():
    node = shutil.which("node")
    if not node:
        return None
    src = open(APP_JS, encoding="utf-8").read()
    esc = re.search(r"^const esc = .*$", src, re.M)
    assert esc, "app.js 里找不到 esc"
    fn = re.search(r"function tagChoices\([^)]*\)\s*\{.*?\n\}\n", src, re.S)
    assert fn, "app.js 里找不到 tagChoices"
    script = "\n".join([
        esc.group(0),
        "const T = k => k;",
        fn.group(0),
        "const out = tagChoices("
        "[{name: 'UI', description: '界面'}, {name: '后端', description: ''}, '临时'], ['UI']);",
        "console.log(JSON.stringify(out));",
    ])
    r = subprocess.run([node, "-"], input=script, capture_output=True, text=True,
                       encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


class _FormStructure(HTMLParser):
    """记录 #form 的直接子节点，以及 .sheet-body / .actions 两个固定区。"""

    VOID = {"input", "br", "hr", "img", "meta", "link"}

    def __init__(self):
        super().__init__()
        self.active = False
        self.stack = []               # [(tag, kind)]，不含 form 本身
        self.direct = []              # form 的直接子节点 [(tag, class)]
        self.body_ids = set()
        self.action_ids = set()
        self.due_required = None
        self.body_closed = False
        self.actions_after_body = False
        self._body_active = False
        self._actions_active = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if not self.active:
            if tag == "form" and a.get("id") == "form":
                self.active = True
            return
        depth = len(self.stack)
        cls = (a.get("class") or "").split()
        kind = "body" if "sheet-body" in cls else ("actions" if "actions" in cls else None)
        if depth == 0 and tag not in self.VOID:
            self.direct.append((tag, " ".join(cls)))
        if tag == "input" and a.get("name") == "due":
            self.due_required = "required" in a
        if kind == "body" and depth == 0:
            self._body_active = True
        if kind == "actions" and depth == 0:
            self._actions_active = True
            if self.body_closed:
                self.actions_after_body = True
        if a.get("id"):
            if self._body_active and not self._actions_active:
                self.body_ids.add(a["id"])
            if self._actions_active:
                self.action_ids.add(a["id"])
        if tag not in self.VOID:
            self.stack.append((tag, kind))

    def handle_endtag(self, tag):
        if not self.active or tag in self.VOID:
            return
        if self.stack:
            t, kind = self.stack.pop()
            if kind == "body":
                self._body_active = False
                self.body_closed = True
            elif kind == "actions":
                self._actions_active = False


def test_tag_choices_are_toggle_chips_not_checkboxes():
    # 源码：标签渲染为带 .tagchip 的按钮，选中用 .on，不再输出 checkbox
    src = open(APP_JS, encoding="utf-8").read()
    fn = _block(src, "function tagChoices(", "\n/* ---------- 卡片类型")
    assert 'class="typechip tagchip' in fn, "标签应使用与卡片类型一致的 chip 外观"
    assert "data-tag=" in fn and 'aria-pressed=' in fn
    assert 'classList' not in fn  # 纯渲染函数
    assert "checkbox" not in fn, "标签不再显示复选框"
    # 多选读取 / 点击切换接线
    assert "function pickedTagNames(" in src and ".tagchip.on" in src
    assert "function wireTagChips(" in src and 'classList.toggle("on"' in src
    new_tags = _block(src, "async function refreshNewTags(", "\nasync function fetchMembers(")
    assert "pickedTagNames(box)" in new_tags and "wireTagChips(box)" in new_tags
    detail_tags = _block(src, "async function refreshDetailTags(", "\n/*筛选后只剩一两行时")
    assert "pickedTagNames(box)" in detail_tags and "wireTagChips(box)" in detail_tags
    submit_new = _block(src, "async function submitNew(", "\n/* ---------- 绑定")
    assert 'body.tags = pickedTagNames($("#newTags"))' in submit_new
    post_comment = _block(src, "async function postComment(", "\nasync function ")
    assert 'const tags = pickedTagNames($("#detailTags"))' in post_comment
    assert 'wireTagChips($("#detailTags"))' in src
    assert 'querySelectorAll("#detailTags input")' not in src
    assert 'querySelectorAll("input:checked")' not in src

    # 真跑 JS 渲染：选中项带 on，未选中不带，无 checkbox
    out = _node_tag_choices()
    if out is not None:
        assert "checkbox" not in out
        assert 'data-tag="UI"' in out and 'class="typechip tagchip on"' in out
        assert 'data-tag="后端"' in out and 'title="界面"' in out
        assert 'class="typechip tagchip"' in out
        # 临时（未建档）标签同样可选
        assert 'data-tag="临时"' in out
        # 空清单仍给提示
        # 通过再跑一次空清单确认
    # CSS：chip 高亮规则存在，旧复选框样式移除
    css = open(STYLE_CSS, encoding="utf-8").read()
    assert ".tagpick .typechip.on" in css and ".tagpick .typechip:hover" in css
    assert ".tagpick input[type=checkbox]" not in css
    assert ".card .tagpick .typechip" in css


def test_new_card_header_and_actions_fixed_body_scrolls():
    html = open(INDEX_HTML, encoding="utf-8").read()
    form = _block(html, '<form id="form" class="sheet">', "</form>")
    p = _FormStructure()
    p.feed(form)
    tags = [t for t, _c in p.direct]
    classes = [c for _t, c in p.direct]
    assert tags[0] == "h2", "标题是最上面的固定区：%r" % p.direct
    assert "sheet-body" in classes, "中间滚动区应包住所有字段：%r" % p.direct
    assert tags[-1] == "div" and "actions" in classes[-1], "底部按钮是最下面的固定区：%r" % p.direct
    assert classes.index("sheet-body") < len(classes) - 1 - classes[::-1].index("actions")
    # 所有字段都在 sheet-body 内，底部按钮不在
    for needle in ("newProject", "newPend", "newTypes", "newKind", "newTags"):
        assert needle in p.body_ids, "%s 应在中间滚动区" % needle
    assert "cancelNew" in p.action_ids
    assert "cancelNew" not in p.body_ids

    css = open(STYLE_CSS, encoding="utf-8").read()
    rule = re.search(r"(?m)^#form\.sheet\{([^}]*)\}", css)
    assert rule, "缺少 #form.sheet 固定布局规则"
    body = rule.group(1)
    assert "display:flex" in body and "flex-direction:column" in body
    assert "overflow:hidden" in body, "弹窗外层自身不滚动"
    body_rule = re.search(r"(?m)^#form\.sheet > \.sheet-body\{([^}]*)\}", css)
    assert body_rule and "overflow-y:auto" in body_rule.group(1)
    assert "flex:1 1 auto" in body_rule.group(1) and "min-height:0" in body_rule.group(1)
    head_rule = re.search(r"(?m)^#form\.sheet > h2\{([^}]*)\}", css)
    assert head_rule and "flex:none" in head_rule.group(1)
    act_rule = re.search(r"(?m)^#form\.sheet > \.actions\{([^}]*)\}", css)
    assert act_rule and "flex:none" in act_rule.group(1)
    # 原通用弹窗规则保留
    generic = re.search(r"(?m)^\.sheet\{([^}]*)\}", css)
    assert generic and "overflow-y:auto" in generic.group(1) and "max-height:calc(" in generic.group(1)


def test_reopen_resets_sheet_scroll_without_touching_editing_scroll():
    """滚到底取消 / 关闭后再新建必须回到 .sheet-body 顶部并聚焦标题；
 重置只在 openNew 做，填写中的输入 / 标签 / 成员刷新不得改滚动位置。"""
    src = open(APP_JS, encoding="utf-8").read()
    open_new = _block(src, "function openNew()", "\nfunction closeNew()")
    assert 'const sheetBody = form.querySelector(".sheet-body")' in open_new
    assert 'sheetBody.scrollTop = 0' in open_new
    assert 'preventScroll: true' in open_new, "聚焦标题不应依赖浏览器自动滚动"
    focus_pos = open_new.index("form.title?.focus?.")
    assert open_new.rfind("sheetBody.scrollTop = 0") > focus_pos, "聚焦后再兜底回到顶部"
    # 重置只见于 openNew：不干扰填写中手动滚动（标签 / 成员异步刷新、输入等都不重置）
    assert src.count("sheetBody.scrollTop") == 2
    for start, end in (
            ("async function refreshNewTypes(", "\nasync function createTagInline("),
            ("async function refreshNewTags(", "\nasync function fetchMembers("),
            ("async function refreshNewMembers(", "\n/*筛选后只剩一两行时"),
            ("async function submitNew(", "\n/* ---------- 绑定")):
        assert "sheetBody" not in _block(src, start, end), "%s 不应触碰 .sheet-body 滚动" % start


def test_new_card_due_defaults_blank_and_minimal_fields_work():
    src = open(APP_JS, encoding="utf-8").read()
    open_new = _block(src, "function openNew()", "\nfunction closeNew()")
    assert 'form.due.value = ""' in open_new, "新建卡片截止日期默认不选中"
    assert "todayISO()" not in open_new, "新建卡片不应默认填今天"
    html = open(INDEX_HTML, encoding="utf-8").read()
    due_inp = re.search(r'<input name="due"[^>]*>', html)
    assert due_inp and "required" not in due_inp.group(0)

    # 隔离临时目录：最小字段（仓库 / 标题 / 指派给 / 卡片类型）经 HTTP 建卡，due 为空
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.web_api import Api
    from adapters.workspaces import Workspaces
    from core.projects.model import Project

    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR",
            "BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT"]
    old = {k: os.environ.get(k) for k in keys}
    ms = None
    try:
        with tempfile.TemporaryDirectory(prefix="bt_new_card_") as root:
            os.environ["LOCALAPPDATA"] = os.path.join(root, "localappdata")
            os.makedirs(os.environ["LOCALAPPDATA"], exist_ok=True)
            os.environ["BT_DATA_DIR"] = os.path.join(root, "data")
            os.makedirs(os.environ["BT_DATA_DIR"], exist_ok=True)
            os.environ["BT_REPOSITORY_ROOT"] = os.path.join(root, "repos")
            os.makedirs(os.environ["BT_REPOSITORY_ROOT"], exist_ok=True)
            for k in ("BT_ACTOR", "BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT"):
                os.environ.pop(k, None)
            us = UserSettings()
            us.save(user_name="bob")
            ms = MultiStore(Workspaces(), settings=us)
            ms.add_project(Project(code="A", name="A"), creator="bob")
            api = Api(ms)
            st, body, _ct, hdr = api.post("/api/auth/login", {"name": "bob"})
            assert st == 200, body
            ck = hdr["Set-Cookie"].split(";")[0]
            st, body = api.post("/api/item", {
                "project": "A", "title": "最简卡片", "kind": "Bug", "owner": "bob",
            }, headers={"Cookie": ck})
            d = json.loads(body.decode("utf-8"))
            assert st == 200, d
            assert d["due"] == "" and d["description"] == "" and d["priority"] == ""
            assert d["tags"] == [] and d["kind"] == "Bug" and d["owner"] == "bob"
    finally:
        if ms is not None:
            ms.clear_cache()
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        gc.collect()


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                     # noqa: BLE001
            import traceback
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
            traceback.print_exc()
    print("\n%d/%d 通过" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
