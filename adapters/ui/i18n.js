/* BugTavern 界面文案运行时（台账 #85，2026-12-21 用户定：简体中文 / 繁體中文 / English 三语界面）。
   三语键表在 i18n.json（纯数据，键 → zh-CN / zh-TW / en）；这里只做四件事，不含任何文案：
     ① 取词 t()：占位符 {name}；清单 {names:list}（把「、」连接的名字按语言重排）；
        嵌套报错 {what:msg}（参数本身也是一句后端报错，再对照一遍）；
        值写成 {one, other} 时按 n 分单复数（英文用；中文不分）；要原样显示花括号写两道 {{code}}。
     ② 后端报错对照 error()：core / adapters 抛的简体报错，按键表里 err.* 的 zh-CN 模板反解出
        参数，再用当前语言重说一遍；对不上原样返回（HTTP 协议与后端一个字不动）。
     ③ 套到静态 DOM apply()：index.html 里带 data-i18n / data-i18n-title / data-i18n-placeholder /
        data-i18n-aria-label 的元素。
     ④ html lang + localStorage 镜像：非简体时键表到位前先别画出简体原文（early）。
   浏览器：index.html 同步加载本文件 → 全局 BTI18N（app.js 里 const T = BTI18N.t）。
   node（tests/）：require 同一个文件，install(表) 后和浏览器同一套逻辑。
   支持哪些语言、缺省、回落规则与 core/locales.py 一致（tests/test_i18n.py 两侧对拍）。 */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.BTI18N = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const LOCALES = ["zh-CN", "zh-TW", "en"];
  const DEFAULT = "zh-CN";
  const LOCALE_KEY = "bt_locale";           // localStorage 镜像的键
  const ERR_PREFIX = "err.";                // 键表里「后端报错对照」的键前缀
  const NOT_FOUND = "找不到：";               // HTTP 404 统一加的前缀（adapters/web_api.py）
  const PENDING_ATTR = "data-i18n-pending";
  const PENDING_MS = 1500;                  // 键表迟迟不到：最晚这么久一定把界面画出来
  // 与语言绑定的标点（不是文案，不进键表）：清单连接符、冒号
  const SEPARATORS = {"zh-CN": {list: "、", colon: "："}, "zh-TW": {list: "、", colon: "："},
                      "en": {list: ", ", colon: ": "}};
  // 读配置时认得的写法 → 规范码；长的排前面（zh-tw 不能被泛写的 zh 抢先），认不出回缺省
  const ALIASES = [
    ["zh-hant", "zh-TW"], ["zh-hk", "zh-TW"], ["zh-mo", "zh-TW"], ["zh-tw", "zh-TW"],
    ["zh-hans", DEFAULT], ["zh-sg", DEFAULT], ["zh-cn", DEFAULT], ["zh", DEFAULT],
    ["en", "en"],
  ];

  let byKey = null;                         // {键: {zh-CN, zh-TW, en}}
  let locale = DEFAULT;
  let errRules = null;                      // [[正则, 键, [占位符名…]], …]
  let pendingTimer = null;

  const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const escRe = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  /* 文案里要原样显示花括号时写两道：{{code}} → {code}（注入模板的占位符说明就用它） */
  const protect = tpl => String(tpl).replace(/\{\{(\w+)\}\}/g, "\u0001$1\u0002");
  const restore = s => s.replace(/\u0001(\w+)\u0002/g, "{$1}");
  const PLACEHOLDER = /\{(\w+)(?::(\w+))?\}/g;

  function canon(raw) {
    if (typeof raw !== "string") return DEFAULT;
    const tag = raw.trim().replace(/_/g, "-").toLowerCase();
    if (!tag) return DEFAULT;
    for (const [prefix, code] of ALIASES) {
      if (tag === prefix || tag.startsWith(prefix + "-")) return code;
    }
    return DEFAULT;
  }

  function install(json) {
    if (!json || typeof json !== "object") throw new Error("i18n: 键表格式不对");
    const out = {};
    Object.keys(json).forEach(loc => {
      const msgs = json[loc];
      if (!msgs || typeof msgs !== "object") return;
      Object.keys(msgs).forEach(key => { (out[key] = out[key] || {})[loc] = msgs[key]; });
    });
    byKey = out;
    errRules = null;
    return out;
  }

  /* 浏览器用：键表和页面放在一起（adapters/ui/），相对路径取；服务端一律 no-store，不会拿到旧的 */
  function load() {
    return fetch("i18n.json", {cache: "no-store"})
      .then(r => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(install);
  }

  function has(key) { return !!byKey && own(byKey, key); }

  function listSep() { return (SEPARATORS[locale] || SEPARATORS[DEFAULT]).list; }
  function colon() { return (SEPARATORS[locale] || SEPARATORS[DEFAULT]).colon; }

  function fmt(tpl, params) {
    return restore(protect(tpl).replace(PLACEHOLDER, (all, name, spec) => {
      if (!own(params, name)) return all;
      const val = params[name];
      if (val === null || val === undefined) return "";
      if (spec === "list") {
        const parts = String(val).split("、").filter(Boolean);
        return parts.length ? parts.join(listSep()) : String(val);
      }
      if (spec === "msg") return error(String(val));
      return String(val);
    }));
  }

  function t(key, params) {
    if (!byKey || !own(byKey, key)) return key;        // 没写这条：原样给键名，看得见是哪条漏了
    const p = params || {};
    let v = byKey[key][locale];
    if (v && typeof v === "object") v = String(p.n) === "1" ? v.one : v.other;
    if (v === null || v === undefined || v === "") v = byKey[key][DEFAULT];
    return v === null || v === undefined ? key : fmt(v, p);
  }

  /* 后端报错对照：键表里 err.* 的 zh-CN 模板 → 整条匹配的正则（占位符 = 非贪婪捕获）。
     原文里固定文字多的排前面：「找不到条目 #12（项目 A）」要先于「找不到条目 #12」对上。 */
  function rules() {
    if (errRules) return errRules;
    const list = [];
    Object.keys(byKey || {}).forEach(key => {
      if (key.indexOf(ERR_PREFIX) !== 0) return;
      const tpl = protect(String(byKey[key][DEFAULT]));
      const names = [];
      let re = "^";
      let last = 0;
      let fixed = 0;
      for (const m of tpl.matchAll(PLACEHOLDER)) {
        const lit = tpl.slice(last, m.index);
        re += restore(escRe(lit)) + "(.*?)";
        fixed += lit.length;
        names.push({name: m[1], spec: m[2] || ""});
        last = m.index + m[0].length;
      }
      const tail = tpl.slice(last);
      list.push([new RegExp(re + restore(escRe(tail)) + "$", "s"), key, names, fixed + tail.length]);
    });
    list.sort((a, b) => b[3] - a[3] || (a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0));
    errRules = list;
    return errRules;
  }

  function matchError(msg) {
    if (!byKey || typeof msg !== "string" || !msg) return null;
    for (const [re, key, names] of rules()) {
      const m = re.exec(msg);
      if (!m) continue;
      const params = {};
      names.forEach((n, i) => { params[n.name] = n.spec === "msg" ? error(m[i + 1]) : m[i + 1]; });
      return {key, params};
    }
    return null;
  }

  /* 一条后端报错 → 当前语言；键表里对不上就原样返回 */
  function error(msg) {
    if (typeof msg !== "string" || !msg || locale === DEFAULT || !byKey) return msg;
    const hit = matchError(msg);
    if (hit) return t(hit.key, hit.params);
    if (msg.indexOf(NOT_FOUND) === 0) {                  // 404：前缀后面才是真正的报错
      const inner = msg.slice(NOT_FOUND.length);
      const hit2 = matchError(inner);
      if (hit2) return t(hit2.key, hit2.params);
    }
    return msg;
  }

  /* ---------- 静态 DOM ---------- */
  function one(node) {
    const d = node.dataset || {};
    if (d.i18n && has(d.i18n)) {
      if (node.tagName === "TITLE") document.title = t(d.i18n);
      else node.textContent = t(d.i18n);
    }
    if (d.i18nTitle && has(d.i18nTitle)) node.title = t(d.i18nTitle);
    if (d.i18nPlaceholder && has(d.i18nPlaceholder)) node.placeholder = t(d.i18nPlaceholder);
    if (d.i18nAriaLabel && has(d.i18nAriaLabel)) node.setAttribute("aria-label", t(d.i18nAriaLabel));
  }

  const SEL = "[data-i18n],[data-i18n-title],[data-i18n-placeholder],[data-i18n-aria-label]";

  /* 把一个元素（含它自己）上的文案换成当前语言；动态生成的节点（标题栏按钮等）套完就能用 */
  function applyEl(el) {
    if (!byKey || !el) return;
    if (el.matches && el.matches(SEL)) one(el);
    if (el.querySelectorAll) el.querySelectorAll(SEL).forEach(one);
  }

  function apply(root) { applyEl(root || document); }

  /* ---------- 语言状态 ---------- */
  function setLocale(code) {
    locale = canon(code);
    if (typeof document !== "undefined" && document.documentElement) {
      document.documentElement.lang = locale;
    }
    return locale;
  }

  function getLocale() { return locale; }

  function remember(code) {
    try { localStorage.setItem(LOCALE_KEY, locale); } catch (e) { /* 禁用了 localStorage 就不记 */ }
  }

  function clearPending() {
    if (pendingTimer) { clearTimeout(pendingTimer); pendingTimer = null; }
    if (typeof document !== "undefined") document.documentElement.removeAttribute(PENDING_ATTR);
  }

  /* 浏览器里脚本一加载（<head> 内）就跑：上次用的是非简体 → 先把 lang 摆正、别急着画简体原文；
     app.js 套完键表后 clearPending()。键表迟迟不到（最晚 1.5s）也照样画，不能白屏。 */
  function early() {
    if (typeof document === "undefined" || !document.documentElement) return locale;
    let saved = "";
    try { saved = localStorage.getItem(LOCALE_KEY) || ""; } catch (e) { saved = ""; }
    if (canon(saved) === DEFAULT) return locale;
    setLocale(saved);
    document.documentElement.setAttribute(PENDING_ATTR, "");
    pendingTimer = setTimeout(clearPending, PENDING_MS);
    return locale;
  }

  early();

  return {LOCALES, DEFAULT, LOCALE_KEY, canon, install, load, has, t, error, matchError,
          apply, applyEl, setLocale, getLocale, listSep, colon, remember, clearPending,
          keys: () => Object.keys(byKey || {})};
});
