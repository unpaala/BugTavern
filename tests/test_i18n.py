# -*- coding: utf-8 -*-
"""三语界面（简体中文 / 繁體中文 / English）。

 · 语言说明（core/locales.py）与前端运行时（adapters/ui/i18n.js）两套归一规则一致；
 · 设置落盘 / HTTP：旧配置缺 locale、未知 locale 都安全回落简体（读不改盘）；
 保存只收 zh-CN / zh-TW / en；只改语言的请求不动「我的用户名」；
 · 单一三语键表（adapters/ui/i18n.json）：三种语言键齐全、占位符一致、单复数只在英文；
 · index.html 里带 data-i18n* 的静态原文 == 键表 zh-CN；中文静态文字都在键表或 JS 动态节点里；
 · 桌面壳（gui / tray / shell.js）取词走同一张表；
 · 前端运行时 node 实测：canon 对拍、t 占位符 / 清单 / 单复数 / 转义花括号、
 error 把后端真实报错翻成当前语言、applyEl 套静态 DOM；
 · 用临时目录跑，不碰真实配置 / 真库。没装 node 时跳过 JS 部分。

直接跑：python tests/test_i18n.py
"""
from __future__ import annotations

import gc
import html.parser
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from core import locales as loc_rules                                # noqa: E402
from adapters import ui_text                                         # noqa: E402

UI = os.path.join(ROOT, "adapters", "ui")
I18N_JS = os.path.join(UI, "i18n.js")
I18N_JSON = os.path.join(UI, "i18n.json")
INDEX_HTML = os.path.join(UI, "index.html")
APP_JS = os.path.join(UI, "app.js")
SHELL_JS = os.path.join(UI, "shell.js")
STYLE_CSS = os.path.join(UI, "style.css")

NODE = shutil.which("node")
TABLE = json.load(io.open(I18N_JSON, encoding="utf-8"))
ZH = TABLE["zh-CN"]


def _node(script: str):
    assert NODE, "需要 node"
    out = subprocess.run([NODE, "-"], input=script, capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout


def _node_req(req: dict) -> dict:
    """把 req 交给 i18n.js 跑（装真键表），返回 {键: 结果}。"""
    script = (
        "const I = require(%s);\n" % json.dumps(I18N_JS)
        + "I.install(JSON.parse(require('fs').readFileSync(%s, 'utf8')));\n" % json.dumps(I18N_JSON)
        + "const req = %s;\n" % json.dumps(req, ensure_ascii=False)
        + "const out = {};\n"
        + "for (const [name, c] of Object.entries(req)) {\n"
        + "  if (c.loc) I.setLocale(c.loc);\n"
        + "  out[name] = I[c.fn](...c.args);\n"
        + "}\n"
        + "process.stdout.write(JSON.stringify(out));\n"
    )
    return json.loads(_node(script))


def _expect_value_error(fn, *args, needle: str = "", **kw):
    try:
        fn(*args, **kw)
    except ValueError as e:
        assert needle in str(e), "报错应含 %r：%s" % (needle, e)
        return e
    raise AssertionError("应该抛 ValueError：%r %r" % (args, kw))


# ---------- 1. core 说明 ----------
def test_core_locales_rules():
    assert loc_rules.LOCALES == ("zh-CN", "zh-TW", "en")
    assert loc_rules.DEFAULT_LOCALE == "zh-CN"

    # 读配置：宽容归一，认不出 / 类型不对 → 简体，永不抛错
    for raw, want in [
        ("zh-CN", "zh-CN"), ("zh_cn", "zh-CN"), ("ZH-CN", "zh-CN"), (" zh-cn ", "zh-CN"),
        ("zh-Hans", "zh-CN"), ("zh-Hans-CN", "zh-CN"), ("zh-SG", "zh-CN"), ("zh", "zh-CN"),
        ("zh-TW", "zh-TW"), ("zh_tw", "zh-TW"), ("ZH-TW", "zh-TW"),
        ("zh-Hant", "zh-TW"), ("zh-Hant-TW", "zh-TW"), ("zh-HK", "zh-TW"), ("zh-MO", "zh-TW"),
        ("en", "en"), ("EN", "en"), ("en-US", "en"), ("en_GB", "en"),
        ("", "zh-CN"), ("   ", "zh-CN"), (None, "zh-CN"), (123, "zh-CN"), ([], "zh-CN"),
        ("fr", "zh-CN"), ("fr-FR", "zh-CN"), ("de", "zh-CN"), ("xx-YY", "zh-CN"),
    ]:
        assert loc_rules.normalize_locale(raw) == want, (raw, loc_rules.normalize_locale(raw), want)

    # 存配置：只收三个规范码（大小写 / 下划线不计）；None / 空 = 恢复缺省；别的拒绝
    for raw, want in [("zh-CN", "zh-CN"), ("zh_cn", "zh-CN"), ("zh-TW", "zh-TW"),
                      ("zh_tw", "zh-TW"), ("en", "en"), ("EN", "en"),
                      (None, "zh-CN"), ("", "zh-CN"), ("  ", "zh-CN")]:
        assert loc_rules.check_locale(raw) == want, (raw, want)
    for bad in ("fr", "fr-FR", "zh-Hant", "zh-HK", "en-US", "zh", "x", 123, ["en"]):
        err = _expect_value_error(loc_rules.check_locale, bad, needle="不支持的语言")
        assert "zh-CN / zh-TW / en" in str(err)
    # 存进去的码再读回来一定等于自己
    for code in loc_rules.LOCALES:
        assert loc_rules.normalize_locale(loc_rules.check_locale(code)) == code


# ---------- 2. 设置落盘（兼容旧配置、异常值） ----------
def test_user_settings_locale_persistence():
    from adapters.user_settings import UserSettings
    from adapters.system_db import SystemDB
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "settings.json")
        us = UserSettings(path)

        # 设置库还不存在 / 还没写 locale：缺省简体
        assert us.load()["locale"] == "zh-CN"

        # 旧配置（没有 locale 这个键）：缺省简体，load 不写盘
        us.save(user_name="unpaala")                      # 首个普通用户：先建一位
        before = us.load()
        assert before["locale"] == "zh-CN"

        # 手改坏了 / 未知语言：读的时候安全回落简体，原值先不被读改写
        db = SystemDB(us.db_path)
        for bad in ("fr-FR", "Klingon", "", 123, None):
            db.settings_update({"locale": bad})
            assert us.load()["locale"] == "zh-CN", bad
        db.settings_update({"locale": "zh-Hant"})          # 认得的写法：归一到 zh-TW
        assert us.load()["locale"] == "zh-TW"

        # 正常保存 / 重开保留
        for code in ("zh-TW", "en", "zh-CN"):
            us.save(locale=code)
            assert UserSettings(path).load()["locale"] == code
            assert SystemDB(us.db_path).settings_all()["locale"] == code

        # 只改别的设置不动已有语言
        us.save(locale="en")
        us.save(last_attach_dir=r"D:\附件")
        assert us.load()["locale"] == "en"
        assert us.load()["last_attach_dir"] == r"D:\附件"

        # 非法值：抛 ValueError，库里值不动
        before = SystemDB(us.db_path).settings_all()
        _expect_value_error(us.save, locale="fr-FR", needle="不支持的语言")
        assert SystemDB(us.db_path).settings_all()["locale"] == before["locale"], "非法语言不能写盘"
        # 空 / None = 恢复缺省
        us.save(locale="")
        assert us.load()["locale"] == "zh-CN"
        us.save(locale=None)
        assert us.load()["locale"] == "zh-CN"
        # 下划线 / 大写写法存成规范码
        us.save(locale="zh_tw")
        assert SystemDB(us.db_path).settings_all()["locale"] == "zh-TW"


# ---------- 3. HTTP API ----------
def _j(body):
    return json.loads(body.decode("utf-8"))


def _close(store) -> None:
    """Windows：sqlite 连接靠 GC 关闭；临时目录删除前先回收，否则报文件占用。"""
    store._cache.clear()
    gc.collect()


def _store_in(td: str, user_name: str = "unpaala"):
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.workspaces import Workspaces
    us = UserSettings(os.path.join(td, "settings.json"))
    if user_name:
        us.save(user_name=user_name)
    return MultiStore(Workspaces(os.path.join(td, "workspaces.json")), settings=us), us


def _api(ms):
    from adapters.web_api import Api
    api = Api(ms)
    api.settings = ms.settings
    return api


def test_http_settings_locale():
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store_in(td)
        api = _api(ms)

        # GET 带 locale，缺省简体
        st, body = api.handle("/api/settings")
        assert st == 200 and _j(body)["locale"] == "zh-CN", body

        # 只带 locale：改语言，不动「我的用户名」
        st, body = api.post("/api/settings", {"locale": "en"})
        assert st == 200 and _j(body)["locale"] == "en" and _j(body)["user_name"] == "unpaala", body
        assert us.load()["locale"] == "en" and us.load()["user_name"] == "unpaala"

        # 只带 user_name：不动已有语言
        st, body = api.post("/api/settings", {"user_name": "unpaala"})
        assert st == 200 and _j(body)["locale"] == "en", body

        # 用户池只由系统管理员维护 —— 不在池里的名字不能靠改设置凭空创建
        st, body = api.post("/api/settings", {"locale": "zh_tw", "user_name": "Reviewer"})
        assert st == 400 and "用户池" in _j(body)["error"], (st, body)
        # 系统管理员（unpaala）先在用户池里新增 Reviewer，之后才能切到 Reviewer
        st, body = api.post("/api/user", {"name": "Reviewer"})
        assert st == 200, body
        st, body = api.post("/api/settings", {"locale": "zh_tw", "user_name": "Reviewer"})
        assert st == 200 and _j(body)["locale"] == "zh-TW" and _j(body)["user_name"] == "Reviewer", body

        # 非法 locale：400 + 报错，设置不变
        before = us.load()
        st, body = api.post("/api/settings", {"locale": "fr-FR"})
        assert st == 400 and "不支持的语言" in _j(body)["error"], (st, body)
        assert us.load() == before

        # 空串 = 恢复缺省
        st, body = api.post("/api/settings", {"locale": ""})
        assert st == 200 and _j(body)["locale"] == "zh-CN", body
        _close(ms)

    # 没设登录用户：未登录不能改设置；登录页创建首个普通用户（系统管理员）后才能改
    with tempfile.TemporaryDirectory() as td:
        ms, us = _store_in(td, user_name="")
        api = _api(ms)
        st, body = api.post("/api/settings", {"locale": "zh-TW"})
        assert st == 401 and "登录" in _j(body)["error"], (st, body)
        st, body, _ct, hdr = api.post("/api/auth/login", {"name": "Reviewer"})
        assert st == 200 and _j(body)["user"] == "Reviewer" and _j(body)["is_system_admin"] is True
        cookie = {"Cookie": hdr["Set-Cookie"].split(";")[0]}
        st, body = api.post("/api/settings", {"locale": "zh-TW"}, headers=cookie)
        assert st == 200 and _j(body)["locale"] == "zh-TW", body
        assert us.load()["user_name"] == "Reviewer"
        _close(ms)


# ---------- 4. 键表完整性 ----------
def test_key_table_complete_and_parity():
    assert set(TABLE.keys()) == set(loc_rules.LOCALES), TABLE.keys()
    zh_keys = set(TABLE["zh-CN"])
    assert len(zh_keys) >= 400
    ph = re.compile(r"\{\{(\w+)\}\}|\{(\w+)(?::(\w+))?\}")

    def phs(v):
        return {(m.group(2), m.group(3) or "") for m in ph.finditer(v) if m.group(1) is None}

    for loc in loc_rules.LOCALES:
        assert set(TABLE[loc]) == zh_keys, "%s 缺/多键：%s" % (
            loc, sorted(zh_keys ^ set(TABLE[loc]))[:10])

    for key in sorted(zh_keys):
        vals = {loc: TABLE[loc][key] for loc in loc_rules.LOCALES}
        for loc, v in vals.items():
            if isinstance(v, dict):
                assert loc == "en", "%s 只有英文分单复数" % key
                assert set(v) == {"one", "other"}, key
                assert "n" in {n for n, _ in phs(v["one"])}, "%s 单复数要带 {n}" % key
                for part in v.values():
                    assert part.strip()
            else:
                assert isinstance(v, str) and v.strip(), "%s / %s 为空" % (key, loc)
        # 占位符集合三种语言一致
        want = phs(vals["zh-CN"])
        for loc in ("zh-TW", "en"):
            v = vals[loc]
            parts = [v["one"], v["other"]] if isinstance(v, dict) else [v]
            got = set()
            for p in parts:
                got |= phs(p)
            assert got == want, "%s / %s 占位符不一致：%s vs %s" % (key, loc, sorted(got), sorted(want))
        # 非 err.* 会原样进 innerHTML / textContent：不准带 HTML 特殊字符。
        # prompt.member.* 只写进 textarea.value（不是 innerHTML），允许命令示例里的 <仓库> 和引号。
        if not key.startswith("err.") and not key.startswith("prompt.member."):
            for loc in loc_rules.LOCALES:
                v = vals[loc]
                for part in ((v["one"], v["other"]) if isinstance(v, dict) else (v,)):
                    for ch in "<>&\"":
                        assert ch not in part, "%s / %s 含 %r" % (key, loc, ch)

    # 三种语言的文案不能互相「偷懒」：同一键里英文与中文至少要不同（数字 / 缩写类除外）
    cjk = re.compile(r"[一-鿿]")
    same_as_zh = [k for k in zh_keys if isinstance(TABLE["en"][k], str) and TABLE["en"][k] == ZH[k]
                  and len(ZH[k]) >= 4 and not re.fullmatch(r"[\W\d]+", ZH[k])]
    # 「AI Agent」「Spark」这类专有名词可以相同，但不应成片
    assert len(same_as_zh) <= 12, same_as_zh[:20]
    for k in ("lang.hint", "lang.label", "settings.username", "settings.usernameHint"):
        assert cjk.search(ZH[k]) and not cjk.search(TABLE["en"][k]), k
    # 繁体与简体不能整表一样（抽查常用词）
    assert TABLE["zh-TW"]["lang.label"] == "介面語言" or "介面" in TABLE["zh-TW"]["lang.hint"]
    assert TABLE["zh-TW"]["common.delete"] == "刪除" and TABLE["zh-CN"]["common.delete"] == "删除"


def test_locale_options_use_native_names():
    """语言选项永远用各自语言写：简体中文 / 繁體中文 / English，值是 zh-CN / zh-TW / en。"""
    html = io.open(INDEX_HTML, encoding="utf-8").read()
    m = re.search(r'<select[^>]*id="userLocale"[^>]*>(.*?)</select>', html, re.S)
    assert m, "settings 里找不到 #userLocale"
    opts = re.findall(r'<option value="([^"]+)"[^>]*>([^<]+)</option>', m.group(1))
    assert opts == [("zh-CN", "简体中文"), ("zh-TW", "繁體中文"), ("en", "English")], opts
    # 选项文字不带 data-i18n（不跟着界面语言变）
    assert "data-i18n" not in m.group(1)


# ---------- 5. index.html 静态文案 == 键表 zh-CN；中文都在键表里 ----------
# 这些节点的文字由 app.js 渲染时写入（renderSettings / renderSettingsUsers / openMemberPrompt 等）
JS_MANAGED_IDS = {"setMode", "setDataDir", "setProjectDb", "usersTitle", "tplTitle",
                  "agentsHint", "tplEditTitle", "promptTitle", "reposTitle",
                  "autostartState", "shortcutState"}


class _HtmlScan(html.parser.HTMLParser):
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
            "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []           # [{"tag","i18n","keep"}] keep=文字是否免查（script/style/JS 节点/选项）
        self.captures = []        # [(key, text)]
        self.bad_attr = []
        self.bad_key = []
        self.orphan_cjk = []
        self.attr_count = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for attr, keyattr in (("data-i18n", None), ("data-i18n-title", "title"),
                              ("data-i18n-placeholder", "placeholder"),
                              ("data-i18n-aria-label", "aria-label")):
            if attr not in a:
                continue
            key = a[attr]
            self.attr_count += 1
            if key not in ZH:
                self.bad_key.append((attr, key))
                continue
            if keyattr and keyattr in a:
                if " ".join(a[keyattr].split()) != " ".join(ZH[key].split()):
                    self.bad_attr.append((tag, key, a[keyattr], ZH[key]))
        parent_keep = self.stack[-1]["keep"] if self.stack else False
        keep = parent_keep or tag in ("script", "style") or a.get("id") in JS_MANAGED_IDS \
            or (self.stack and self.stack[-1].get("langselect")) or tag == "option" or "data-i18n" in a
        node = {"tag": tag, "i18n": a.get("data-i18n") if tag != "option" else None,
                "keep": keep, "text": [], "langselect": a.get("id") == "userLocale"}
        if node["i18n"]:
            self.captures.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        # 弹栈到匹配的 tag（容忍 HTML 里少量省略闭合）
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag:
                self.stack = self.stack[:i]
                break

    def handle_data(self, data):
        if not self.stack:
            return
        node = self.stack[-1]
        if node["i18n"]:
            node["text"].append(data)
        if not node["keep"] and re.search(r"[一-鿿]", data):
            self.orphan_cjk.append(data.strip()[:60])


def test_index_html_matches_table():
    html = io.open(INDEX_HTML, encoding="utf-8").read()
    scan = _HtmlScan()
    scan.feed(html)
    assert not scan.bad_key, "data-i18n* 用了键表里没有的键：%r" % scan.bad_key[:10]
    assert not scan.bad_attr, "静态原文与键表 zh-CN 不一致：%r" % scan.bad_attr[:10]
    assert not scan.orphan_cjk, "还有没走键表的静态中文：%r" % scan.orphan_cjk[:10]
    assert scan.attr_count >= 100, scan.attr_count
    # 每个 data-i18n 元素的文字 == 键表 zh-CN
    bad = []
    for node in scan.captures:
        key = node["i18n"]
        text = " ".join("".join(node["text"]).split())
        if not text:
            continue                        # 空元素（如由 JS 填的空 span）
        if text != " ".join(ZH[key].replace("{{", "{").replace("}}", "}").split()):
            bad.append((key, text, ZH[key]))
    assert not bad, bad[:10]


def test_table_keys_all_used():
    """键表里不该有没人用的键（err.* 由 error 模板匹配用，单独算）。"""
    srcs = ""
    for p in (INDEX_HTML, APP_JS, SHELL_JS,
              os.path.join(ROOT, "adapters", "gui.py"), os.path.join(ROOT, "adapters", "tray.py"),
              os.path.join(ROOT, "adapters", "ui_text.py")):
        srcs += io.open(p, encoding="utf-8").read() + "\n"
    unused = sorted(k for k in ZH if not k.startswith("err.")
                    and ('"%s"' % k) not in srcs and ("'%s'" % k) not in srcs)
    assert not unused, "键表里有没用上的键：%r" % unused


def test_app_js_keys_exist():
    src = io.open(APP_JS, encoding="utf-8").read()
    used = set(m.group(1) for m in re.finditer(r'\bT\(\s*"([^"]+)"', src))
    for m in re.finditer(r'\bT\(\s*[^,()]+\?\s*"([^"]+)"\s*:\s*"([^"]+)"', src):
        used.update(m.groups())
    for m in re.finditer(r'\bT\(\s*[^,()]+\?\s*"([^"]+)"\s*:\s*"[^"]+"\s*\)', src):
        used.add(m.group(1))
    miss = sorted(k for k in used if k not in ZH)
    assert not miss, "app.js 用了键表里没有的键：%r" % miss
    assert len(used) >= 200, len(used)


# ---------- 6. 桌面壳（Python 侧取同一张表） ----------
def test_ui_text_python_reader():
    assert ui_text.text("zh-CN", "common.ok") == "确定"
    assert ui_text.text("zh-TW", "common.ok") == "確定"
    assert ui_text.text("en", "common.ok") == "OK"
    # 认得的写法归一；认不出回简体；键不存在给键名
    assert ui_text.text("en-US", "common.ok") == "OK"
    assert ui_text.text("zh_Hant", "common.ok") == "確定"
    assert ui_text.text("fr-FR", "common.ok") == "确定"
    assert ui_text.text("en", "no.such.key") == "no.such.key"
    # 占位符 / 清单连接符 / 转义花括号 / 单复数
    assert ui_text.text("zh-CN", "board.total", n=3) == "共 3 条"
    assert ui_text.text("en", "board.total", n=1) == "1 card in total"
    assert ui_text.text("en", "board.total", n=3) == "3 cards in total"
    assert ui_text.text("en", "user.reposTip", list="A、B") == "Repositories: A, B"
    assert ui_text.text("zh-CN", "user.reposTip", list="A、B") == "所在仓库：A、B"
    assert "{code}" in ui_text.text("en", "ledger.hint") and "{{" not in ui_text.text("en", "ledger.hint")
    # 窗口标题 / 托盘提示三种语言都以 BugTavern 开头（找窗口、单实例靠前缀）
    for code in loc_rules.LOCALES:
        t = ui_text.product_title(code)
        assert t.startswith("BugTavern"), (code, t)
    assert ui_text.product_title("en") != ui_text.product_title("zh-CN")
    # 读不到键表也不炸：回落键名
    assert ui_text.text("en", "common.ok") and ui_text.table(os.path.join(ROOT, "nope.json")) == {}


def test_shell_wiring():
    gui = io.open(os.path.join(ROOT, "adapters", "gui.py"), encoding="utf-8").read()
    tray = io.open(os.path.join(ROOT, "adapters", "tray.py"), encoding="utf-8").read()
    shell = io.open(SHELL_JS, encoding="utf-8").read()
    css = io.open(STYLE_CSS, encoding="utf-8").read()
    # gui.py：启动按设置里的 locale 取窗口标题；set_locale 同步窗口标题 + 托盘
    assert "def shell_locale" in gui and "def set_locale" in gui
    assert 'ui_text.product_title(WIN["locale"])' in gui
    assert "tray.set_locale(loc)" in gui and 'WIN["locale"] = loc' in gui
    assert 'ui_text.text(WIN.get("locale"), "shell.allFiles")' in gui
    # tray.py：菜单 / 悬停提示按当前语言取
    assert "def set_locale" in tray and "update_menu()" in tray
    for key in ("tray.show", "tray.quit"):
        assert '"%s"' % key in tray
    # shell.js：标题栏按钮走 data-i18n-title / BTI18N
    for key in ("shell.reload", "shell.minimize", "shell.maximize", "shell.close", "shell.resizeNeedsRestart"):
        assert key in shell and key in ZH
    assert "BTI18N.applyEl(bar)" in shell
    # style.css：非简体等键表时不闪简体原文；繁体字体栈
    assert 'html[data-i18n-pending] body{visibility:hidden}' in css
    assert 'html[lang="zh-TW"] body' in css and "Microsoft JhengHei" in css


def test_gui_shell_locale_sync():
    """桌面壳：启动按设置里的 locale 取窗口标题；界面切语言后 set_locale 同步窗口标题 + 托盘。"""
    from adapters import gui
    from adapters.user_settings import UserSettings
    old_env = os.environ.get("BT_DATA_DIR")
    old_win, old_tray, old_find = gui.WIN.get("win"), gui.TRAY.get("tray"), gui.find_window
    old_loc = gui.WIN.get("locale")
    with tempfile.TemporaryDirectory() as td:
        os.environ["BT_DATA_DIR"] = td
        try:
            assert gui.shell_locale() == "zh-CN", "旧配置缺 locale → 简体"
            UserSettings(os.path.join(td, "settings.json")).save(locale="zh-TW")
            assert gui.shell_locale() == "zh-TW"
            # 手改坏的值 → 简体（不挡启动）
            from adapters.system_db import SystemDB
            SystemDB(os.path.join(td, "system.db")).settings_update({"locale": "fr-FR"})
            assert gui.shell_locale() == "zh-CN"

            titles = []
            class _W:
                def set_title(self, t):
                    titles.append(t)
            class _T:
                loc = None
                def set_locale(self, loc):
                    self.loc = loc
            win, tray = _W(), _T()
            gui.WIN["win"] = win
            gui.TRAY["tray"] = tray
            gui.find_window = lambda prefix: 0             # 没有真窗口：别去碰 Win32
            api = gui.GuiApi()
            assert api.set_locale("en") == "en"
            assert gui.WIN["locale"] == "en"
            assert titles == [ui_text.product_title("en")] and tray.loc == "en"
            assert ui_text.product_title("en").startswith("BugTavern")
            # 界面传来的怪值归一：zh_TW → zh-TW；认不出 → 简体
            assert api.set_locale("zh_TW") == "zh-TW" and tray.loc == "zh-TW"
            assert api.set_locale("fr-FR") == "zh-CN" and tray.loc == "zh-CN"
            assert titles[-1] == ui_text.product_title("zh-CN")
        finally:
            gui.WIN["win"], gui.TRAY["tray"], gui.find_window = old_win, old_tray, old_find
            gui.WIN["locale"] = old_loc
            if old_env is None:
                os.environ.pop("BT_DATA_DIR", None)
            else:
                os.environ["BT_DATA_DIR"] = old_env


# ---------- 7. 前端运行时（node 实测） ----------
def test_js_canon_matches_python():
    if not NODE:
        return
    samples = ["zh-CN", "zh-TW", "en", "zh_cn", "ZH-cn", "ZH-TW", "zh_tw", "zh-TW-x",
               "zh-Hant", "zh-Hans", "zh-HK", "zh-MO", "zh-SG", "zh", "ZH",
               "en", "EN", "en-US", "en_GB", "fr", "fr-FR", "de", "xx-YY", "", "  ", " zh-cn "]
    req = {"c%d" % i: {"fn": "canon", "args": [s]} for i, s in enumerate(samples)}
    req["null"] = {"fn": "canon", "args": [None]}
    req["num"] = {"fn": "canon", "args": [123]}
    got = _node_req(req)
    for i, s in enumerate(samples):
        assert got["c%d" % i] == loc_rules.normalize_locale(s), (s, got["c%d" % i])
    assert got["null"] == "zh-CN" and got["num"] == "zh-CN"


def test_js_t_placeholders_lists_plurals_fallback():
    if not NODE:
        return
    req = {
        "zh_ok": {"fn": "t", "loc": "zh-CN", "args": ["common.ok"]},
        "tw_ok": {"fn": "t", "loc": "zh-TW", "args": ["common.ok"]},
        "en_ok": {"fn": "t", "loc": "en", "args": ["common.ok"]},
        "en_n1": {"fn": "t", "loc": "en", "args": ["board.total", {"n": 1}]},
        "en_n3": {"fn": "t", "loc": "en", "args": ["board.total", {"n": 3}]},
        "zh_n3": {"fn": "t", "loc": "zh-CN", "args": ["board.total", {"n": 3}]},
        "en_list": {"fn": "t", "loc": "en", "args": ["user.reposTip", {"list": "A、B"}]},
        "zh_list": {"fn": "t", "loc": "zh-CN", "args": ["user.reposTip", {"list": "A、B"}]},
        "en_esc": {"fn": "t", "loc": "en", "args": ["ledger.hint"]},
        "en_miss": {"fn": "t", "loc": "en", "args": ["no.such.key"]},
        "en_sep": {"fn": "listSep", "loc": "en", "args": []},
        "zh_sep": {"fn": "listSep", "loc": "zh-CN", "args": []},
        "en_colon": {"fn": "colon", "loc": "en", "args": []},
        "zh_colon": {"fn": "colon", "loc": "zh-CN", "args": []},
        "bogus": {"fn": "setLocale", "args": ["xx-YY"]},
        "get_after_bogus": {"fn": "getLocale", "args": []},
        "underscore": {"fn": "setLocale", "args": ["zh_tw"]},
        "get_tw": {"fn": "getLocale", "args": []},
    }
    got = _node_req(req)
    assert got["zh_ok"] == "确定" and got["tw_ok"] == "確定" and got["en_ok"] == "OK"
    assert got["en_n1"] == "1 card in total" and got["en_n3"] == "3 cards in total"
    assert got["zh_n3"] == "共 3 条"
    assert got["en_list"] == "Repositories: A, B" and got["zh_list"] == "所在仓库：A、B"
    assert "{code}" in got["en_esc"] and "{{" not in got["en_esc"]
    assert got["en_miss"] == "no.such.key"
    assert got["en_sep"] == ", " and got["zh_sep"] == "、"
    assert got["en_colon"] == ": " and got["zh_colon"] == "："
    assert got["bogus"] == "zh-CN" and got["get_after_bogus"] == "zh-CN"
    assert got["underscore"] == "zh-TW" and got["get_tw"] == "zh-TW"

    # 某种语言缺这条 → 回落简体；键表没装 → 键名；假节点 applyEl 套 text / title / placeholder / aria-label
    script = (
        "const I = require(%s);\n" % json.dumps(I18N_JS)
        + "const out = {};\n"
        + "I.install({'zh-CN': {k: '简体'}, 'en': {}});\n"
        + "I.setLocale('en'); out.fallback = I.t('k'); out.missing = I.t('nope');\n"
        + "I.install(JSON.parse(require('fs').readFileSync(" + json.dumps(I18N_JSON) + ", 'utf8')));\n"
        + "I.setLocale('en');\n"
        + "const el = {tagName: 'BUTTON', dataset: {i18n: 'common.ok', i18nTitle: 'shell.close'},"
        + " textContent: '', title: '', matches: () => true, querySelectorAll: () => []};\n"
        + "I.applyEl(el); out.text = el.textContent; out.title = el.title;\n"
        + "const inp = {tagName: 'INPUT', dataset: {i18nPlaceholder: 'newCard.titleTip', i18nAriaLabel: 'lang.label'},"
        + " placeholder: '', attrs: {}, matches: () => true, querySelectorAll: () => [],"
        + " setAttribute(k, v) { this.attrs[k] = v; }};\n"
        + "I.applyEl(inp); out.placeholder = inp.placeholder; out.aria = inp.attrs['aria-label'];\n"
        + "process.stdout.write(JSON.stringify(out));\n"
    )
    got = json.loads(_node(script))
    assert got["fallback"] == "简体" and got["missing"] == "nope"
    assert got["text"] == "OK" and got["title"] == "Close"
    assert got["placeholder"] == "Briefly describe the problem" and got["aria"] == "Interface language"


def test_python_and_js_t_agree():
    """同一张表，Python（gui/tray）与 JS（网页）取出来的文字逐条一致。"""
    if not NODE:
        return
    cases = [
        ("common.ok", {}), ("common.cards", {"n": 1}), ("common.cards", {"n": 2}),
        ("board.total", {"n": 1}), ("board.total", {"n": 5}),
        ("tpl.appliedAdded", {"name": "BUG", "n": 1}),
        ("tpl.appliedAdded", {"name": "BUG", "n": 4}),
        ("tpl.appliedSkipped", {"n": 1}), ("tpl.appliedSkipped", {"n": 2}),
        ("user.reposTip", {"list": "A、B、C"}), ("ledger.hint", {}),
        ("repos.memberCount", {"n": 1}), ("repos.memberCount", {"n": 2}),
        ("timeline.showOlder", {"n": 1}), ("timeline.showOlder", {"n": 2}),
        ("settings.usernameHint", {}), ("week.byRepo", {}),
    ]
    req, expect = {}, {}
    for i, (key, params) in enumerate(cases):
        for loc in loc_rules.LOCALES:
            name = "%s-%s" % (i, loc)
            req[name] = {"fn": "t", "loc": loc, "args": [key, params]}
            expect[name] = ui_text.text(loc, key, **params)
    got = _node_req(req)
    diff = [(n, got[n], expect[n]) for n in expect if got[n] != expect[n]]
    assert not diff, diff[:5]


def test_js_error_localization_real_backend_messages():
    """core / adapters 真抛出来的报错 → error 按键表翻成当前语言；对不上的原样返回。"""
    from core.projects import catalog as cat
    from core.projects import members as mem
    from core.items import states

    msgs = []

    def grab(fn, *args, **kw):
        try:
            fn(*args, **kw)
        except Exception as e:                        # noqa: BLE001
            # KeyError 的 str 会带引号；HTTP 层用的是 e.args[0]（见 web_api 的 404 包装）
            msg = e.args[0] if isinstance(e, KeyError) and e.args else str(e)
            msgs.append((msg, type(e).__name__))
        else:
            raise AssertionError("应该抛错：%r" % (fn,))

    pool = mem.normalize_pool([{"name": "unpaala", "kind": "user"}, {"name": "Reviewer", "kind": "agent"}],
                              self_name="unpaala")
    grab(states.check_move, "spark", "closed")       # 状态机报错（带标签 / 可去清单）
    grab(states.check_move, "new", "nope")           # 未知状态
    grab(mem.add_user, pool, "Reviewer")                 # 重名
    grab(mem.add_user, pool, "reviewer")                 # 只差大小写
    grab(mem.add_user, pool, "a,b")                  # 名字规则
    grab(mem.add_user, pool, "新来的", "robot")      # 类型不认识
    grab(mem.set_self, pool, "Reviewer")                 # 我的用户名不能是 AI Agent
    grab(mem.set_user_kind, pool, "unpaala", "agent", self_name="unpaala")
    grab(mem.remove_user, pool, "unpaala", self_name="unpaala")   # 我 不能删
    grab(mem.remove_user, pool, "Reviewer", self_name="unpaala", in_projects=["A", "B"])
    grab(mem.check_removable, ["unpaala"], "unpaala", "probe")
    grab(mem.check_removable, ["unpaala"], "unpaala")
    grab(cat.clean_type_name, "a,b")
    grab(cat.clean_tag_name, "a b")
    grab(cat.clean_description, "x" * 121, what="标签「导出」的描述")
    grab(cat.clean_description, "", required=True, what="标签「导出」的描述")
    grab(cat.clean_template, "", [])
    grab(cat.clean_template, "BUG", [])
    grab(cat.clean_template, "T", [])

    with tempfile.TemporaryDirectory() as td:
        ms, us = _store_in(td)
        ms.add_project(__import__("core.projects.model", fromlist=["Project"]).Project(
            code="probe", name="probe"), db_path=os.path.join(td, "projects", "probe"))
        grab(ms.add_tag, "probe", "导出")             # 新标签没写描述
        grab(ms.add_tag, "probe", "导出", "x" * 121)  # 描述太长（嵌套报错）
        grab(ms.add_tag, "probe", "a b")              # 标签名规则
        grab(ms.remove_tag, "probe", "nope")          # KeyError：标签不存在
        grab(ms.events, "#999", project="probe")      # KeyError：项目里找不到条目
        grab(ms.events, "#999")                       # KeyError：条目不存在
        grab(us.save, locale="fr-FR")                 # 自己抛的「不支持的语言」
        _close(ms)

    # 再补两条只有 HTTP 层才包出来的（404 前缀 + 带项目名的找不到条目）
    raw_msgs = [m for m, _ in msgs]
    raw_msgs += [
        "找不到：标签不存在：nope",
        "找不到：项目 probe 里找不到条目 #999",
        "找不到条目 #12（项目 Demo）",
        "找不到条目 #12（编号不存在，或它的项目已被移出清单）",
        "编号 #1 在多个项目里都有：A、B；请带项目（CLI -p / HTTP project=）",
        "完全对不上的一条中文报错，原样返回",
    ]
    script = (
        "const I = require(%s);\n" % json.dumps(I18N_JS)
        + "I.install(JSON.parse(require('fs').readFileSync(%s, 'utf8')));\n" % json.dumps(I18N_JSON)
        + "const msgs = %s;\n" % json.dumps(raw_msgs, ensure_ascii=False)
        + "const out = {};\n"
        + "I.setLocale('zh-CN'); out.zh = msgs.map(m => I.error(m));\n"
        + "I.setLocale('en'); out.en = msgs.map(m => I.error(m));\n"
        + "I.setLocale('zh-TW'); out.tw = msgs.map(m => I.error(m));\n"
        + "I.setLocale('en'); out.matches = msgs.map(m => I.matchError(m) && I.matchError(m).key);\n"
        + "process.stdout.write(JSON.stringify(out));\n"
    )
    got = json.loads(_node(script))
    assert got["zh"] == raw_msgs, "简体下 error() 必须原样返回"
    for i, m in enumerate(raw_msgs):
        en, tw = got["en"][i], got["tw"][i]
        if m.startswith("完全对不上"):
            assert got["matches"][i] is None
            assert en == m and tw == m, "对不上的报错要原样返回"
            continue
        assert got["matches"][i] or m.startswith("找不到："), "没对上键表：%s" % m
        assert en != m, "英文没翻：%s → %s" % (m, en)
        assert tw != m, "繁体没翻：%s → %s" % (m, tw)
        if "导出" not in m:                          # 标签名是用户内容：保留原文
            assert not re.search(r"[一-鿿]", en), "英文里还夹中文：%s → %s" % (m, en)

    # 抽查几条译文（含参数 / 嵌套 what / 404 前缀 / 清单分隔符 / 带用户中文名保持原文）
    idx = {m: i for i, m in enumerate(raw_msgs)}
    en = got["en"]
    tw = got["tw"]
    assert en[idx["找不到：标签不存在：nope"]] == "Tag not found: nope"
    assert en[idx["找不到：项目 probe 里找不到条目 #999"]] == "Card #999 not found in repository probe"
    assert en[idx["找不到条目 #12（项目 Demo）"]] == "Card #12 not found (repository Demo)"
    assert en[idx["找不到条目 #12（编号不存在，或它的项目已被移出清单）"]] == (
        "Card not found: #12 (the number does not exist, or its repository was removed from the list)")
    assert en[idx["编号 #1 在多个项目里都有：A、B；请带项目（CLI -p / HTTP project=）"]] == (
        "Card number #1 exists in several repositories: A, B. Specify the repository (CLI -p / HTTP project=)")
    assert en[idx["标签「导出」的描述不要超过 120 字"]] == (
        "The description of tag “导出” is limited to 120 characters"), "标签名是用户内容：保留原文"
    assert tw[idx["标签「导出」的描述不要超过 120 字"]] == (
        "標籤「导出」的描述不要超過 120 字")
    assert en[idx["「Reviewer」还是 2 个仓库的成员（A、B），先在仓库设置里把它移除再删"]] == (
        "“Reviewer” is still a member of 2 repositories (A, B). Remove them there first, then delete")
    assert en[idx["仓库「probe」至少保留一个成员，不能移除「unpaala」"]] == (
        "Repository “probe” must keep at least one member, so “unpaala” cannot be removed")
    assert en[idx["不支持的语言：fr-FR（可选：zh-CN / zh-TW / en）"]] == (
        "Unsupported language: fr-FR (choose from zh-CN / zh-TW / en)")
    assert any("Status cannot go from spark (Spark) straight to closed (Closed). Allowed: new(Open)" in x
               for x in en), en[:6]
    assert any("Unknown status nope. Available: spark, new, in_progress, blocked, closed" in x for x in en)
    assert any("User type must be user (regular user) or agent (AI Agent)" in x for x in en)


# ---------- 7.1 界面语言保存的并发 / 失败回归 ----------
def _locale_js(body: str) -> dict:
    """把 app.js 里的 onLocaleChange 原样抽出来，用可控的 api / applyLanguage 桩跑时序。
 返回 {..., snap: 最终快照}；body 是一段 async 函数体，可用 posts / sel / onLocaleChange / flush 等。"""
    src = io.open(APP_JS, encoding="utf-8").read()
    m = re.search(r"(?:async\s+)?function onLocaleChange\([^)]*\)\s*\{.*?\n\}\n", src, re.S)
    assert m, "app.js 里找不到 onLocaleChange"
    fn = m.group(0)
    script = (
        "const fs = require('fs');\n"
        "const I = require(" + json.dumps(I18N_JS) + ");\n"
        "I.install(JSON.parse(fs.readFileSync(" + json.dumps(I18N_JSON) + ", 'utf8')));\n"
        "const BTI18N = I;\n"
        "I.setLocale('zh-CN');\n"
        "const sel = { value: 'zh-CN' };\n"
        "const $ = s => (s === '#userLocale' ? sel : null);\n"
        "const state = { locale: 'zh-CN', view: 'settings',\n"
        "  localeSave: { confirmed: 'zh-CN', want: 'zh-CN', busy: false } };\n"
        "let server = 'zh-CN';\n"
        "const posts = [];\n"
        "const gets = { n: 0 };\n"
        "let getImpl = null;\n"
        "const applied = [];\n"
        "const toasts = [];\n"
        "function syncPicker(s) { /* 测试桩：只记调用，不改 sel */ }\n"
        "function toast(msg, err) { toasts.push({ msg: String(msg), err: !!err }); }\n"
        "function applyLanguage(code) {\n"
        "  applied.push(code);\n"
        "  state.locale = I.setLocale(code);\n"
        "  if (state.view === 'settings') sel.value = state.locale;\n"
        "}\n"
        "const T = (k, p) => I.t(k, p);\n"
        "function api(path, body) {\n"
        "  if (body) {\n"
        "    return new Promise((resolve, reject) => {\n"
        "      posts.push({ loc: body.locale,\n"
        "        resolve: (v) => { if (v && v.locale) server = v.locale; resolve(v); }, reject });\n"
        "    });\n"
        "  }\n"
        "  gets.n += 1;\n"
        "  if (getImpl) return getImpl();\n"
        "  return Promise.resolve({ locale: server });\n"
        "}\n"
        "const flush = async () => { for (let i = 0; i < 6; i++) await new Promise(r => setTimeout(r, 0)); };\n"
        "const snapshot = () => ({\n"
        "  posts: posts.map(p => p.loc), applied: applied.slice(), locale: state.locale, sel: sel.value,\n"
        "  html: I.getLocale(), server, gets: gets.n, toasts: toasts.slice(),\n"
        "  busy: !!(state.localeSave && state.localeSave.busy),\n"
        "});\n"
        + fn + "\n"
        "const body = async () => {\n" + body + "\n};\n"
        "body().then(out => {\n"
        "  console.log(JSON.stringify(Object.assign({}, out || {}, { snap: snapshot() })));\n"
        "}).catch(e => { console.error(e && e.stack || String(e)); process.exit(1); });\n"
    )
    out = _node(script)
    return json.loads(out)


def test_locale_save_slow_response_back_to_saved_wins():
    """ 最后意图不能丢：必须再发 zh-CN 且旧 en 完成不能把界面 / 下拉 / 配置留在 en。"""
    if not NODE:
        return
    got = _locale_js(r"""
      sel.value = "en";
      const p1 = onLocaleChange();
      await flush();
      const first = snapshot();
      sel.value = "zh-CN";
      const p2 = onLocaleChange();
      await flush();
      const mid = snapshot();
      if (posts.length >= 1) {
        posts[0].resolve({ locale: "en" });
        await flush();
      }
      const afterEn = snapshot();
      if (posts.length >= 2) {
        posts[1].resolve({ locale: "zh-CN" });
        await p1.catch(() => {});
        await flush();
      }
      return { first, mid, afterEn };
    """)
    assert got["first"]["posts"] == ["en"], got["first"]
    assert got["mid"]["posts"] == ["en"], "响应还没回来：期间不该另起并行请求 / 不该丢意图"
    after = got["afterEn"]
    assert after["posts"] == ["en", "zh-CN"], "旧请求回来后必须补发最新意图 zh-CN：%r" % after["posts"]
    assert after["applied"] == [], "旧完成（en）不能套到界面上：%r" % after["applied"]
    assert after["locale"] == "zh-CN" and after["html"] == "zh-CN" and after["sel"] == "zh-CN", after
    snap = got["snap"]
    assert snap["posts"] == ["en", "zh-CN"], snap
    assert snap["applied"] == ["zh-CN"], snap
    assert snap["locale"] == "zh-CN" and snap["sel"] == "zh-CN" and snap["html"] == "zh-CN", snap
    assert snap["server"] == "zh-CN", "落盘必须是最后的 zh-CN：%r" % snap["server"]
    assert snap["toasts"] == [] and snap["busy"] is False, snap


def test_locale_save_coalesces_and_newer_wins():
    """响应延迟期间连点多个选择：只保留一个在飞；中间选择合并，最新意图（zh-TW）不被旧 en 覆盖。"""
    if not NODE:
        return
    got = _locale_js(r"""
      sel.value = "en";
      const p1 = onLocaleChange();
      await flush();
      sel.value = "zh-TW";
      const p2 = onLocaleChange();
      await flush();
      sel.value = "zh-CN";
      const p3 = onLocaleChange();
      await flush();
      sel.value = "zh-TW";
      const p4 = onLocaleChange();
      await flush();
      const queued = snapshot();
      posts[0].resolve({ locale: "en" });
      await flush();
      const afterFirst = snapshot();
      if (posts.length >= 2) {
        posts[1].resolve({ locale: "zh-TW" });
        await p1.catch(() => {});
        await flush();
      }
      return { queued, afterFirst };
    """)
    assert got["queued"]["posts"] == ["en"], "同一时刻只能有一个 POST 在飞：%r" % got["queued"]["posts"]
    assert got["queued"]["busy"] is True and got["queued"]["sel"] == "zh-TW", got["queued"]
    af = got["afterFirst"]
    assert af["posts"] == ["en", "zh-TW"], "中间 zh-CN 合并掉，直接送最新 zh-TW：%r" % af["posts"]
    assert af["applied"] == [], "旧 en 完成不能覆盖最新选择：%r" % af["applied"]
    snap = got["snap"]
    assert snap["posts"] == ["en", "zh-TW"] and snap["applied"] == ["zh-TW"], snap
    assert snap["locale"] == "zh-TW" and snap["sel"] == "zh-TW" and snap["html"] == "zh-TW", snap
    assert snap["server"] == "zh-TW" and snap["toasts"] == [] and snap["busy"] is False, snap


def test_locale_save_previous_ok_then_fail_reverts_and_reselects():
    """前次成功 zh-TW、后次 en 失败：读服务端确认实际落盘值，下拉 / 界面 / html / 配置回到 zh-TW，
 之后还能再选 en 并保存成功。"""
    if not NODE:
        return
    got = _locale_js(r"""
      sel.value = "zh-TW";
      const pA = onLocaleChange();
      await flush();
      posts[0].resolve({ locale: "zh-TW" });
      await pA.catch(() => {});
      await flush();
      const afterTw = snapshot();
      sel.value = "en";
      const pB = onLocaleChange();
      await flush();
      const pendingEn = snapshot();
      posts[1].reject(new Error("HTTP 500"));
      await flush();
      const failed = snapshot();
      sel.value = "en";
      const pC = onLocaleChange();
      await flush();
      const reselectPending = snapshot();
      if (posts.length >= 3) {
        posts[2].resolve({ locale: "en" });
        await pC.catch(() => {});
        await flush();
      }
      return { afterTw, pendingEn, failed, reselectPending };
    """)
    assert got["afterTw"]["posts"] == ["zh-TW"] and got["afterTw"]["applied"] == ["zh-TW"], got["afterTw"]
    assert got["pendingEn"]["posts"] == ["zh-TW", "en"] and got["pendingEn"]["sel"] == "en", got["pendingEn"]
    failed = got["failed"]
    assert failed["posts"] == ["zh-TW", "en"], failed
    assert failed["gets"] == 1, "保存失败后用 GET /api/settings 校正服务端实际值：%r" % failed["gets"]
    assert failed["server"] == "zh-TW", failed
    assert failed["locale"] == "zh-TW" and failed["sel"] == "zh-TW" and failed["html"] == "zh-TW", \
        "失败后下拉 / 界面 / html 必须回到已确认的 zh-TW：%r" % failed
    assert len(failed["toasts"]) == 1 and failed["toasts"][0]["err"] is True and failed["toasts"][0]["msg"], failed
    assert failed["busy"] is False, "失败后必须解锁，能继续操作：%r" % failed
    rp = got["reselectPending"]
    assert rp["posts"] == ["zh-TW", "en", "en"] and rp["busy"] is True and rp["sel"] == "en", rp
    snap = got["snap"]
    assert snap["posts"] == ["zh-TW", "en", "en"] and snap["applied"] == ["zh-TW", "en"], snap
    assert snap["locale"] == "en" and snap["sel"] == "en" and snap["html"] == "en" and snap["server"] == "en", snap
    assert len(snap["toasts"]) == 1 and snap["busy"] is False, snap


def test_locale_save_lost_response_and_unknown_state():
    """响应丢了但服务端已落盘 → GET 校正为实际值（当成功，不留错误界面）；
 POST 与 GET 都失败（落盘不明）→ 退回上次确认值 + 明确提示，之后还能继续选语言。"""
    if not NODE:
        return
    got = _locale_js(r"""
      sel.value = "en";
      const p1 = onLocaleChange();
      await flush();
      server = "en";                         // 服务端其实存上了，但响应丢了
      posts[0].reject(new Error("network reset"));
      await flush();
      const recovered = snapshot();
      sel.value = "zh-TW";
      const p2 = onLocaleChange();
      await flush();
      if (posts.length >= 2) {
        posts[1].resolve({ locale: "zh-TW" });
        await p2.catch(() => {});
        await flush();
      }
      const afterTw = snapshot();
      // POST 失败且 GET 也失败（落盘状态不明）
      getImpl = () => Promise.reject(new Error("offline"));
      sel.value = "en";
      const p3 = onLocaleChange();
      await flush();
      posts[2].reject(new Error("HTTP 502"));
      await flush();
      const unknown = snapshot();
      getImpl = null;
      sel.value = "zh-CN";
      const p4 = onLocaleChange();
      await flush();
      if (posts.length >= 4) {
        posts[3].resolve({ locale: "zh-CN" });
        await p4.catch(() => {});
        await flush();
      }
      return { recovered, afterTw, unknown };
    """)
    rec = got["recovered"]
    assert rec["gets"] == 1 and rec["server"] == "en", rec
    assert rec["locale"] == "en" and rec["sel"] == "en" and rec["html"] == "en", \
        "响应丢了但服务端已是 en：校正为实际值：%r" % rec
    assert rec["applied"] == ["en"] and rec["toasts"] == [] and rec["busy"] is False, rec
    tw = got["afterTw"]
    assert tw["server"] == "zh-TW" and tw["locale"] == "zh-TW" and tw["sel"] == "zh-TW" and tw["busy"] is False, tw
    unk = got["unknown"]
    assert unk["gets"] == 2, "POST 失败后应试探 GET（哪怕它也失败）：%r" % unk["gets"]
    assert unk["server"] == "zh-TW", unk
    assert unk["locale"] == "zh-TW" and unk["sel"] == "zh-TW" and unk["html"] == "zh-TW", \
        "落盘不明时退回上次确认值：%r" % unk
    assert len(unk["toasts"]) == 1 and unk["toasts"][0]["err"] is True, unk
    assert ("读不到" in unk["toasts"][0]["msg"]) or ("讀不到" in unk["toasts"][0]["msg"]), \
        "落盘不明要明确反馈：%r" % unk["toasts"][0]["msg"]
    assert unk["busy"] is False, unk
    snap = got["snap"]
    assert snap["server"] == "zh-CN" and snap["locale"] == "zh-CN" and snap["sel"] == "zh-CN" and snap["busy"] is False, \
        "失败后仍可继续选语言：%r" % snap


def test_locale_save_intermediate_failure_keeps_newer_intent():
    """飞行中用户已改选 zh-TW；前一个 en 失败（并已 GET 校正）不能把界面退回 / 卡死，
 应继续保存最新的 zh-TW。"""
    if not NODE:
        return
    got = _locale_js(r"""
      sel.value = "en";
      const p1 = onLocaleChange();
      await flush();
      sel.value = "zh-TW";
      const p2 = onLocaleChange();
      await flush();
      const queued = snapshot();
      posts[0].reject(new Error("HTTP 500"));
      await flush();
      const afterFail = snapshot();
      if (posts.length >= 2) {
        posts[1].resolve({ locale: "zh-TW" });
        await p1.catch(() => {});
        await flush();
      }
      return { queued, afterFail };
    """)
    assert got["queued"]["posts"] == ["en"], "中间选择不并行发：%r" % got["queued"]["posts"]
    af = got["afterFail"]
    assert af["gets"] == 1 and af["posts"] == ["en", "zh-TW"], af
    snap = got["snap"]
    assert snap["applied"] == ["zh-TW"] and snap["locale"] == "zh-TW" and snap["sel"] == "zh-TW", snap
    assert snap["html"] == "zh-TW" and snap["server"] == "zh-TW" and snap["busy"] is False, snap


# ---------- 8. 原有中文文案都进了键表（不漏翻） ----------
def test_user_content_untouched_by_design():
    """用户填的标题 / 描述 / 附件名 / 用户名 / 自定义标签类型 / 模板照原文显示（不经过 T）。"""
    src = io.open(APP_JS, encoding="utf-8").read()
    # 表格里的行渲染：标题 / 标签 / 卡片类型 / 用户名直接 esc，没有包 T
    for pat in (r'class="title" title="\$\{esc\(i\.title\)\}">', r'\$\{esc\(i\.title\)\}',
                r'<span class="tag" data-t="\$\{esc\(t\)\}">\$\{esc\(t\)\}</span>',
                r'class="kindtag"[^>]*>\$\{esc\(i\.kind\)\}',
                r'data-kind="\$\{kind\}"[^>]*>\$\{esc\(name\)\}'):
        assert re.search(pat, src), pat
    # 状态显示文案保持英文：走 /api/meta 的 label，不经过 T
    assert "const label = k => (state.meta?.statuses.find" in src
    for code in ("new", "in_progress", "blocked", "closed", "spark"):
        assert ("status.%s" % code) not in ZH, "状态显示名保持英文"
        assert 'T("status.%s")' % code not in src


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print("✓", fn.__name__)
    if not NODE:
        print("（没装 node，JS 实测部分已跳过）")
    print("全部通过：%d 条" % len(fns))