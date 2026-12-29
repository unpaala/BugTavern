# -*- coding: utf-8 -*-
"""仓库设置等弹窗同样标题与底部按钮固定，仅中间内容滚动。

 · 新建卡片（#form）既有规则保留；
 · 仓库设置 / 新建仓库 / 导入仓库 / 模板 / 模板编辑 / 密码 / 通用对话框 / 提示词 /
 同步失败清单 / 管理所在仓库：外层 .sheet.sheet-fixed 不滚动，h2 与 .actions 固定，
 中间 .sheet-body 滚动；每次打开回到内容顶部；
 · 小窗最大高度与上下留白不变。
"""
from __future__ import annotations

import os
import sys
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
INDEX_HTML = os.path.join(ROOT, "adapters", "ui", "index.html")
APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")
STYLE_CSS = os.path.join(ROOT, "adapters", "ui", "style.css")

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr"}


class _Node:
    def __init__(self, tag, attrs):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []
        self.text = []

    @property
    def classes(self):
        return (self.attrs.get("class") or "").split()

    @property
    def id(self):
        return self.attrs.get("id") or ""

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()

    def ids(self):
        return {n.id for n in self.walk() if n.id}


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {})
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        n = _Node(tag, attrs)
        self.stack[-1].children.append(n)
        if tag not in VOID:
            self.stack.append(n)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                self.stack = self.stack[:i]
                return

    def handle_data(self, data):
        self.stack[-1].text.append(data)


def _find(root, id_):
    for n in root.walk():
        if n.id == id_:
            return n
    raise AssertionError("找不到 #%s" % id_)


def _sheet_of(root, modal_id):
    m = _find(root, modal_id)
    for n in m.walk():
        if "sheet" in n.classes:
            return n
    raise AssertionError("弹窗 #%s 里找不到 .sheet" % modal_id)


# (modal id, 表单元件 id, 取 sheet 方式, 中间滚动区必须包含的 id, 底部固定区必须包含的 id)
CASES = [
    ("projModal", "projForm", "form", ["projOwnerHint", "projParent", "projPathPreview"],
     ["toImport", "cancelProj"]),
    ("projSetModal", "projSetForm", "form",
     ["setCode", "setAdmin", "setRole", "setTypes", "setTags",
      "setMembers", "agentsPreview"], ["delProj", "saveProjectSet", "cancelSet"]),
    ("impModal", "impForm", "form", [], ["cancelImp"]),
    ("tplEditModal", "tplEditForm", "form", ["tplEditName", "tplAddRow", "tplEditRows"],
     ["tplEditCancel"]),
    ("pwdModal", "pwdForm", "form",
     ["pwdMsg", "pwdOldWrap", "pwdNewWrap", "pwdConfirm", "pwdErr"],
     ["pwdCancel", "pwdOk"]),
    ("dialog", "", "div", ["dlgMsg", "dlgListWrap", "dlgInputWrap", "dlgChoiceWrap", "dlgSecondWrap"],
     ["dlgCancel", "dlgOk"]),
    ("tplModal", "", "div", ["tplList", "tplPreview"],
     ["tplNew", "tplEdit", "tplDel", "tplCancel", "tplApply"]),
    ("promptdlg", "", "div", ["promptGlobal", "promptText"], ["promptClose", "promptCopy"]),
    ("agentsSyncDlg", "", "div", ["agentsSyncList"], ["agentsSyncRetryAll", "agentsSyncClose"]),
    ("userReposDlg", "", "div", ["reposList", "reposErr"], ["reposClose"]),
]


def test_all_modal_sheets_have_fixed_header_body_actions():
    tree = _Tree()
    tree.feed(open(INDEX_HTML, encoding="utf-8").read())
    for modal_id, form_id, kind, body_ids, action_ids in CASES:
        sheet = _sheet_of(tree.root, modal_id)
        if kind == "form":
            assert sheet.tag == "form" and sheet.id == form_id, (modal_id, sheet.tag, sheet.id)
        assert "sheet-fixed" in sheet.classes, "#%s 的 .sheet 应加 sheet-fixed" % modal_id

        elems = [c for c in sheet.children if c.tag not in ("script", "style")]
        assert elems, modal_id
        assert elems[0].tag == "h2", (modal_id, "第一个直接子节点应为标题 h2：%r" % [e.tag for e in elems])
        bodies = [c for c in elems if "sheet-body" in c.classes]
        actions = [c for c in elems if "actions" in c.classes]
        assert len(bodies) == 1, (modal_id, "应有且只有一个 .sheet-body")
        assert len(actions) == 1, (modal_id, "应有且只有一个 .actions")
        assert elems[-1] is actions[0], (modal_id, "底部按钮应是最后一个固定区")
        assert elems.index(bodies[0]) == 1, (modal_id, "标题下方紧跟中间滚动区")
        assert elems.index(bodies[0]) < elems.index(actions[0])
        b_ids, a_ids = bodies[0].ids(), actions[0].ids()
        for i in body_ids:
            assert i in b_ids, (modal_id, "%s 应在中间滚动区" % i)
            assert i not in a_ids, (modal_id, "%s 不应在底部固定区" % i)
        for i in action_ids:
            assert i in a_ids, (modal_id, "%s 应在底部固定区" % i)
            assert i not in b_ids, (modal_id, "%s 不应在中间滚动区" % i)


def test_css_fixed_sheet_rules_and_generic_window_limits_kept():
    css = open(STYLE_CSS, encoding="utf-8").read()
    # 小窗高度 / 内部滚动说明保留
    generic = css[css.index("\n.sheet{"):css.index("\n.sheet{") + 500]
    assert "max-height:calc(100vh - var(--modal-top) - var(--modal-bottom))" in generic
    assert "overflow-y:auto" in generic and "overscroll-behavior:contain" in generic

    def rule(sel):
        i = css.index(sel + "{")
        return css[i + len(sel) + 1:css.index("}", i)]

    outer = rule(".sheet.sheet-fixed")
    assert "display:flex" in outer and "flex-direction:column" in outer
    assert "overflow:hidden" in outer and "padding:0" in outer
    h2 = rule(".sheet.sheet-fixed > h2")
    assert "flex:none" in h2
    body = rule(".sheet.sheet-fixed > .sheet-body")
    assert "flex:1 1 auto" in body and "min-height:0" in body
    assert "overflow-y:auto" in body and "overscroll-behavior:contain" in body
    act = rule(".sheet.sheet-fixed > .actions")
    assert "flex:none" in act and "border-top" in act
    # #form 原有规则仍在
    assert "#form.sheet{" in css and "#form.sheet > .sheet-body{" in css


def test_js_resets_sheet_scroll_on_open():
    js = open(APP_JS, encoding="utf-8").read()
    assert "function resetSheetScroll(" in js
    # 仓库设置、新建仓库、导入、模板、模板编辑、用户仓库、提示词、通用对话框、密码弹窗打开都回顶部
    for fn, needle in (
            ("function openProjectSettings(", "resetSheetScroll(\"#projSetModal\")"),
            ("function openProject()", "sheet-body"),
            ("function openImport()", "resetSheetScroll(\"#impModal\")"),
            ("async function openTypeTemplates(", "resetSheetScroll(\"#tplModal\")"),
            ("function openTplEdit(", "resetSheetScroll(\"#tplEditModal\")"),
            ("async function openUserRepos(", "resetSheetScroll(\"#userReposDlg\")"),
            ("function openMemberPrompt(", "resetSheetScroll(\"#promptdlg\")"),
            ("function showDialog(", "resetSheetScroll(\"#dialog\")"),
            ("function openPasswordModal(", "resetSheetScroll(\"#pwdModal\")")):
        a = js.index(fn)
        b = js.index("\n}\n", a)
        block = js[a:b]
        assert needle in block, (fn, needle)
    # 仓库设置聚焦名字框不依赖浏览器自动滚动，聚焦后再兜底回顶部
    a = js.index("function openProjectSettings(")
    b = js.index("\nfunction closeProjectSettings", a)
    block = js[a:b]
    assert "preventScroll: true" in block
    assert block.rfind("resetSheetScroll(\"#projSetModal\")") > block.index("preventScroll: true")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                      # noqa: BLE001
            import traceback
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
            traceback.print_exc()
    print("\n%d/%d 通过" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
