# -*- coding: utf-8 -*-
"""新建 / 详情截止日期显示统一、三语一致。

 无效编辑须保留最近一次有效值，只有三段全空才是主动清空。

说明：
 1. 新建卡片与详情更新框的截止日期，在简体 / 繁体 / English 三种界面语言下统一使用
 `yyyy/mm/dd` 占位；空值未聚焦 / 聚焦 / 点各段 / 打开日历 / 取消 / 清空重开都显示该占位；
 2. 真正键入时逐键显示自定义分段草稿（如 `2026/mm/dd`、`2026/03/dd`），退格 / 删除 / 上下 /
 左右 / 粘贴 / 失焦都只显示这一套掩码，不露出原生日期的 `yyyy/mm/日` 混排，不重影；
 3. 已有日期显示 `2026/03/04`；保存与 API 仍传 `2026-03-04`；空值可保存，半截或非法日期不得误存；
 4. 原生 date 输入仍保留（仅作为值 / 日历选择器），原生分段整块透明，由 .dueph 负责可见文字。
"""
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

UI = os.path.join(ROOT, "adapters", "ui")
APP_JS = os.path.join(UI, "app.js")
STYLE_CSS = os.path.join(UI, "style.css")
INDEX_HTML = os.path.join(UI, "index.html")
I18N_JSON = os.path.join(UI, "i18n.json")


def _fn(src, sig):
    a = src.index(sig)
    b = src.index("\n}\n", a)
    return src[a:b]


def test_i18n_placeholder_keys_are_literal_slash_format():
    table = json.load(open(I18N_JSON, encoding="utf-8"))
    for lang in ("zh-CN", "zh-TW", "en"):
        assert table[lang]["field.duePlaceholder"] == "yyyy/mm/dd", (lang, table[lang].get("field.duePlaceholder"))
    assert table["en"]["field.duePlaceholder"] == table["zh-CN"]["field.duePlaceholder"]


def test_new_card_and_detail_due_markup_and_wiring():
    html = open(INDEX_HTML, encoding="utf-8").read()
    m = re.search(r'<span class="duewrap due-empty">.*?name="due".*?</span>\s*</span>', html, re.S)
    assert m, "新建卡片截止日期未包在 .duewrap 里"
    block = m.group(0)
    assert 'type="date"' in block and "required" not in block
    assert 'data-i18n="field.duePlaceholder"' in block and ">yyyy/mm/dd<" in block
    src = open(APP_JS, encoding="utf-8").read()
    assert "wireDueInput(document.querySelector('#form input[name=\"due\"]'))" in src
    open_new = src[src.index("function openNew()"):src.index("\nfunction closeNew()")]
    assert 'form.due.value = ""' in open_new and "resetDueInput(form.due)" in open_new
    assert "todayISO()" not in open_new, "新建卡片回归：不默认填今天"
    assert 'id="upDue"' in src and 'T("field.duePlaceholder")' in src
    assert "replace(/\\//g, \"-\")" not in src, "UI 不反向改写 API 日期"


def test_due_mask_logic_node():
    node = shutil.which("node")
    if not node:
        print("（没装 node，跳过掩码纯逻辑测试）")
        return
    src = open(APP_JS, encoding="utf-8").read()
    names = ("dueBlankDraft", "dueDraftFromISO", "duePartText", "dueDraftText", "dueTypeDigit",
             "dueBackspace", "dueClearSeg", "dueStepDraft", "dueDraftISO", "dueDraftFromText",
             "dueDraftKind", "dueSubmitValue", "commitDueDraft", "settleDueDraft")
    chunks = [_fn(src, "function %s(" % n) + "\n}" for n in names]
    script = ("const DUE_MAX = [4, 2, 2];\nconst DUE_PH = ['yyyy', 'mm', 'dd'];\n"
              "function syncDuePh(){}\n" + "\n".join(chunks) + r"""
const assert = require('assert');
let d = dueBlankDraft();
assert.strictEqual(dueDraftText(d), 'yyyy/mm/dd');
for (const k of '2026') d = dueTypeDigit(d, k);
assert.strictEqual(dueDraftText(d), '2026/mm/dd');
for (const k of '03') d = dueTypeDigit(d, k);
assert.strictEqual(dueDraftText(d), '2026/03/dd');
for (const k of '04') d = dueTypeDigit(d, k);
assert.strictEqual(dueDraftText(d), '2026/03/04');
assert.strictEqual(dueDraftISO(d), '2026-03-04');
d = dueBackspace(d);
assert.strictEqual(dueDraftText(d), '2026/03/0d');
assert.strictEqual(dueDraftISO(d), '');
d = dueClearSeg(d);
assert.strictEqual(dueDraftText(d), '2026/03/dd');
d = dueDraftFromISO('2026-03-04');
d.seg = 1;
assert.strictEqual(dueDraftText(d), '2026/03/04');
d = dueStepDraft(d, 1);
assert.strictEqual(dueDraftText(d), '2026/04/04');
d = dueStepDraft(d, -1);
assert.strictEqual(dueDraftText(d), '2026/03/04');
d = dueDraftFromText('2026/03/04');
assert.strictEqual(dueDraftISO(d), '2026-03-04');
d = dueDraftFromText('2026-02-31');
assert.strictEqual(dueDraftISO(d), '', '非法日历日期不得产出可保存值');
d = dueDraftFromText('20260304');
assert.strictEqual(dueDraftISO(d), '2026-03-04');
d = dueDraftFromText('2026/03');
assert.strictEqual(dueDraftText(d), '2026/03/dd');
assert.strictEqual(dueDraftISO(d), '', '半截日期不得产出可保存值');
assert.strictEqual(dueDraftISO(dueDraftFromISO('')), '');
assert.strictEqual(dueDraftKind(dueBlankDraft()), 'empty');
assert.strictEqual(dueDraftKind(dueDraftFromISO('2026-03-04')), 'valid');
assert.strictEqual(dueDraftKind({y:'2026', m:'0', d:'04', seg:1}), 'invalid');
assert.strictEqual(dueDraftKind(dueDraftFromText('2026-02-31')), 'invalid');
// 已有日期的无效草稿：原生值 / 提交值都保留最近一次有效值，不能误清
const inp = {value:'2026-03-04', _dueBase:'2026-03-04', _dueDraft:{y:'2026', m:'0', d:'04', seg:1}};
assert.strictEqual(dueSubmitValue(inp), '2026-03-04');
commitDueDraft(inp);
assert.strictEqual(inp.value, '2026-03-04');
assert.strictEqual(inp._dueBase, '2026-03-04');
// 主动全清：三段都空才是清空
inp._dueDraft = dueBlankDraft();
assert.strictEqual(dueSubmitValue(inp), '');
commitDueDraft(inp);
assert.strictEqual(inp.value, '');
assert.strictEqual(inp._dueBase, '');
// 有效输入：提交新 ISO 并成为新的回退值
inp._dueDraft = {y:'2026', m:'03', d:'05', seg:2};
assert.strictEqual(dueSubmitValue(inp), '2026-03-05');
commitDueDraft(inp);
assert.strictEqual(inp.value, '2026-03-05');
assert.strictEqual(inp._dueBase, '2026-03-05');
// 之后又改成非法：回退到刚才的新有效值
inp._dueDraft = {y:'2026', m:'02', d:'31', seg:2};
commitDueDraft(inp);
assert.strictEqual(inp.value, '2026-03-05');
settleDueDraft(inp);
assert.strictEqual(inp.value, '2026-03-05');
assert.strictEqual(inp._dueDraft, null);
console.log('OK');
""")
    r = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr


def test_typing_and_mask_events_have_no_native_mixed_text():
    src = open(APP_JS, encoding="utf-8").read()
    sync = _fn(src, "function syncDuePh(inp)")
    assert "renderDuePh" in sync and ".dueph" in _fn(src, "function renderDuePh(inp)")
    assert "focus" in _fn(src, "function wireDueInput(inp)")
    wire = _fn(src, "function wireDueInput(inp)")
    assert 'inp.addEventListener("keydown"' in wire
    assert 'inp.addEventListener("paste"' in wire
    assert 'inp.addEventListener("blur"' in wire
    assert 'inp.addEventListener("blur", () => settleDueDraft(inp));' in wire
    assert 'inp._dueBase = inp.value' in wire, "日历 / 外部 input 改值后同步回退值"
    assert 'inp.addEventListener("input"' in wire
    assert 'inp.addEventListener("change"' in wire
    assert 'inp.addEventListener("click"' in wire
    assert "ev.preventDefault()" in wire
    commit = _fn(src, "function commitDueDraft(inp)")
    assert "dueDraftKind" in commit and "dueDraftISO" in commit
    assert 'if (kind === "valid")' in commit and 'else if (kind === "empty")' in commit
    assert 'else inp.value = inp._dueBase || ""' in commit, \
        "半截 / 非法草稿保留最近一次有效值，不能把原生 date 写空"
    assert "inp._dueBase = inp.value" in commit, "有效输入 / 主动全清后更新回退值"
    settle = _fn(src, "function settleDueDraft(inp)")
    assert "commitDueDraft(inp)" in settle and "inp._dueDraft = null" in settle
    ensure = _fn(src, "function dueEnsureDraft(inp)")
    assert "inp._dueBase = inp.value" in ensure
    submit_value = _fn(src, "function dueSubmitValue(inp)")
    assert "dueDraftKind" in submit_value and "inp._dueBase" in submit_value
    assert "due-empty" in sync
    # 外部恢复（撤销 / 重放）走 resetDueInput，旧草稿与旧回退值不残留
    assert "resetDueInput(due)" in src
    reset = _fn(src, "function resetDueInput(inp)")
    assert "inp._dueBase = inp.value" in reset
    # 详情提交 / 切语言快照 / 新建提交都只取「已提交值」，无效草稿不会变成清空
    post = _fn(src, "async function postComment()")
    assert 'const due = dueSubmitValue($("#upDue"));' in post
    capture = _fn(src, "function captureDetailDraft()")
    assert 'due: dueSubmitValue($("#upDue"))' in capture
    new_submit = _fn(src, "async function submitNew(ev)")
    assert "settleDueDraft(form.due)" in new_submit
    assert new_submit.index("settleDueDraft(form.due)") < new_submit.index("new FormData(form)")


def test_css_hides_all_native_segments_and_shows_mask():
    css = open(STYLE_CSS, encoding="utf-8").read()
    assert ".duewrap{position:relative;display:flex;align-items:center;width:100%}" in css
    assert '.duewrap input[type="date"]::-webkit-datetime-edit{opacity:0}' in css, \
        "原生分段在占位、草稿、已有值三种状态都隐藏，防混排重影"
    assert ".duewrap.due-empty input[type=\"date\"]::-webkit-datetime-edit" not in css
    assert ".duewrap .dueph{position:absolute;left:9px;top:50%;transform:translateY(-50%);pointer-events:none;" in css
    assert ".dueph .on{" in css, "当前编辑段有独立高亮，不依赖原生蓝色选中段"
    assert "opacity:1" not in css[css.index(".duewrap{position:relative"):css.index("#q{")], \
        "不能重新露出原生 date 分段"
    assert ":focus-within .dueph" not in css
    assert ':focus::-webkit-datetime-edit' not in css
    assert ".duewrap.empty" not in css, "样式类名不要和全局 .empty 冲突"
    assert 'class="duewrap empty"' not in open(INDEX_HTML, encoding="utf-8").read()
    # 占位 / 草稿文字颜色对输入框底 #0d0a08 达到 AA
    def lum(c):
        h = c.lstrip("#")
        rgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
        lin = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    la, lb = sorted((lum("#8a7a68"), lum("#0d0a08")), reverse=True)
    assert (la + 0.05) / (lb + 0.05) >= 4.5


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
