/* BugTavern 面板：只做展示与转发，口径全在 core（状态可去哪以 /api/meta 的 transitions 为准） */
const $ = (s, r = document) => r.querySelector(s);
const state = {
  meta: null, projects: [], project: "", status: "", q: "", tag: "", tags: [],
  items: [], mine: [], mineCount: 0, cur: null, curTags: [], curTypes: [], curMembers: [], view: "board", pending: [],
  users: [], repoMembers: [], userRepos: null,   // 台账 #84：全局用户池 / 当前仓库成员 / 右键「管理所在仓库」弹窗数据
  newPending: [],
  tlAll: false, setting: null, newKind: "", editKind: "", userName: "", dinfoOpen: false,
  collapsed: {update: true, timeline: false, desc: false}, maxSec: null, preMax: null,
  uninjectPending: false, ledgerDefault: "", swarmInKey: "", agentsMd: "",
  newSpark: false, counts: null, detailWide: false, uiCodeAtBoot: "",
  templates: [], tplMax: 64, tplCur: 0, tplEditingOriginal: "",
  // 台账 #85（三语界面）：当前界面语言（规范码 zh-CN / zh-TW / en）；设置页上随语言变的文字的状态
  locale: "zh-CN", ledgerTitleKey: "ledger.titleDefault", ledgerCustom: false, health: {},
  // 台账 #85/Codex 复核：界面语言保存队列 —— confirmed=最近确认落盘的语言，want=最后一次选择
  localeSave: { confirmed: "zh-CN", want: "zh-CN", busy: false },
  // 台账 #86 续：Windows 集成状态 / 切语言后 AGENTS.md 同步失败清单
  autostart: null, agentsSyncFailures: [],
  codeBarKind: "",
};

const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
/* 台账 #85：界面文案一律走三语键表 adapters/ui/i18n.json（运行时 adapters/ui/i18n.js）。
   T(键, 参数) 按当前语言取词，缺省简体 —— 现有文案一字不变。用户填的内容（标题 / 描述 / 名字 /
   自定义标签类型）永远原文显示，不经过 T。 */
const T = BTI18N.t;
const fmtTime = s => s ? String(s).replace("T", " ") : "—";
const lastActor = d => {
  const evs = d.events || [];
  return (evs.length ? evs[evs.length - 1].actor : "") || d.author || "";
};
const label = k => (state.meta?.statuses.find(s => s.key === k)?.label) || k;
const prioCls = p => (p ? "chip " + p.toLowerCase() : "chip");
const stCls = s => "st st-" + s;
const fmtSize = n => {
  n = Number(n || 0);
  if (n < 1024) return n + "B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + "KB";
  return (n / 1048576).toFixed(1) + "MB";
};
const pName = code => (state.projects.find(p => p.code === code)?.name) || code;
const GEAR_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"
  stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"></circle>
  <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"></path></svg>`;
const MAX_SVG = `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"
  stroke-linecap="round" aria-hidden="true"><path d="M6 2H2v4M10 2h4v4M6 14H2v-4M10 14h4v-4"/></svg>`;

/* 2026-12-02 合并口径：新条目只有一个 description；旧条目没迁移时把四个旧字段拼出来 */
function descText(d) {
  if ((d.description || "").trim()) return d.description;
  return [["legacy.env", d.env], ["legacy.repro", d.repro],
          ["legacy.expected", d.expected], ["legacy.actual", d.actual]]
    .filter(([, v]) => (v || "").trim())
    .map(([k, v]) => T(k) + T("legacy.sep") + v).join("\n\n");
}

function todayISO() {
  const d = new Date();
  return d.getFullYear() + "-" +
    String(d.getMonth() + 1).padStart(2, "0") + "-" +
    String(d.getDate()).padStart(2, "0");
}

/* ---------- 深色下拉：WebView2 的原生 select 弹层会闪白，改成按钮 + 深色菜单 ---------- */
function closePickers(except) {
  document.querySelectorAll(".selwrap").forEach(w => {
    if (w === except) return;
    const m = w.querySelector(".selmenu");
    const b = w.querySelector(".selbtn");
    if (m) m.hidden = true;
    if (b) b.setAttribute("aria-expanded", "false");
  });
}

function syncPicker(sel) {
  const p = sel && sel._picker;
  if (!p) return;
  const cur = sel.options[sel.selectedIndex];
  p.btn.querySelector(".seltxt").textContent = cur ? cur.textContent : "";
  p.menu.innerHTML = [...sel.options].map((o, i) =>
    `<button type="button" role="option" data-v="${esc(o.value)}"${
      i === sel.selectedIndex ? ' class="on"' : ""}${o.disabled ? " disabled" : ""}>${
      esc(o.textContent)}</button>`).join("");
  p.menu.querySelectorAll("button").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    sel.value = b.dataset.v;
    sel.dispatchEvent(new Event("change", { bubbles: true }));
    syncPicker(sel);
    closePickers();
    p.btn.focus();
  });
}

/* 下拉菜单用 fixed：详情板块内部滚动后，absolute 菜单会被卡片裁掉 */
function positionPicker(sel) {
  const p = sel && sel._picker;
  if (!p) return;
  const r = p.btn.getBoundingClientRect();
  const m = p.menu;
  m.style.width = Math.round(r.width) + "px";
  m.style.left = Math.round(r.left) + "px";
  m.style.maxHeight = "240px";
  m.style.top = "0px";
  const h = Math.min(m.scrollHeight || 0, 240);
  const below = window.innerHeight - r.bottom - 8;
  const above = r.top - 8;
  const up = below < h && above > below;
  m.style.maxHeight = Math.max(72, Math.min(240, up ? above : below)) + "px";
  const top = up ? r.top - Math.min(h, above) - 2 : r.bottom + 2;
  m.style.top = Math.max(4, Math.min(top, window.innerHeight - Math.min(h, 240) - 4)) + "px";
}

function enhanceSelect(sel) {
  if (!sel || sel._picker) return;
  sel.required = false;              // 原生控件被藏起来后没法聚焦，必填改在提交时检查
  const wrap = document.createElement("span");
  wrap.className = "selwrap";
  sel.parentNode.insertBefore(wrap, sel);
  wrap.appendChild(sel);
  sel.classList.add("sel-native");
  sel.tabIndex = -1;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "selbtn";
  btn.setAttribute("aria-haspopup", "listbox");
  btn.setAttribute("aria-expanded", "false");
  btn.innerHTML = '<span class="seltxt"></span><span class="caret"></span>';
  const menu = document.createElement("div");
  menu.className = "selmenu";
  menu.setAttribute("role", "listbox");
  menu.hidden = true;
  wrap.append(btn, menu);
  sel._picker = { btn, menu };

  const isOpen = () => !menu.hidden;
  const setOpen = (on, focusItem) => {
    if (on) closePickers(wrap);
    menu.hidden = !on;
    btn.setAttribute("aria-expanded", on ? "true" : "false");
    if (on) positionPicker(sel);
    if (on && focusItem) {
      const items = [...menu.querySelectorAll("button:not([disabled])")];
      (menu.querySelector("button.on") || items[0])?.focus();
    }
  };
  btn.addEventListener("click", ev => { ev.stopPropagation(); setOpen(!isOpen()); });
  btn.addEventListener("keydown", ev => {
    if (["ArrowDown", "ArrowUp", "Enter", " "].includes(ev.key)) {
      ev.preventDefault(); setOpen(true, true);
    } else if (ev.key === "Escape") {
      ev.stopPropagation(); setOpen(false);
    }
  });
  menu.addEventListener("keydown", ev => {
    const items = [...menu.querySelectorAll("button:not([disabled])")];
    const i = items.indexOf(document.activeElement);
    if (ev.key === "ArrowDown") {
      ev.preventDefault(); items[Math.min(i + 1, items.length - 1)]?.focus();
    } else if (ev.key === "ArrowUp") {
      ev.preventDefault(); items[Math.max(i - 1, 0)]?.focus();
    } else if (ev.key === "Escape") {
      ev.preventDefault(); ev.stopPropagation(); setOpen(false); btn.focus();
    } else if (ev.key === "Tab") {
      setOpen(false);
    }
  });
  syncPicker(sel);
}

function enhanceAllSelects(root = document) {
  root.querySelectorAll("select").forEach(enhanceSelect);
}

function refreshPickers(root = document) {
  root.querySelectorAll("select").forEach(s => (s._picker ? syncPicker(s) : enhanceSelect(s)));
}

/* ---------- 深色对话框：替代 WebView2 原生 prompt / confirm（原生会带“127.0.0.1 显示”） ---------- */
let dialogState = null;

function showDialog({title, message = "", input = null, second = null, choice = null,
                    list = null, okText = T("common.ok"), danger = false}) {
  return new Promise(resolve => {
    if (dialogState) settleDialog(false);
    dialogState = {resolve, hasInput: input !== null, hasSecond: second !== null,
                   hasChoice: !!choice, hasList: !!list,
                   picked: choice ? (choice.value || "") : ""};
    $("#dlgTitle").textContent = title;
    const msg = $("#dlgMsg");
    msg.textContent = message || "";
    msg.hidden = !message;
    let focusEl = null;
    /* 台账 #84：列表选择（从用户池添加已有用户）—— 点一项即选中，不需要「确定」 */
    const lwrap = $("#dlgListWrap");
    lwrap.hidden = !list;
    if (list) {
      const box = $("#dlgList");
      const opts = list.options || [];
      box.innerHTML = opts.length
        ? opts.map(o => `<button type="button" data-v="${esc(o.value)}">${esc(o.label)}${
            o.hint ? `<span class="hint">${esc(o.hint)}</span>` : ""}</button>`).join("")
        : `<span class="hint">${esc(list.empty || T("dialog.noOptions"))}</span>`;
      box.querySelectorAll("button").forEach(b => b.onclick = () => {
        if (!dialogState) return;
        dialogState.picked = b.dataset.v;
        settleDialog(true);
      });
      focusEl = box.querySelector("button");
    }
    const wrap = $("#dlgInputWrap");
    wrap.hidden = input === null;
    if (input !== null) {
      const el = $("#dlgInput");
      el.value = input.value || "";
      el.placeholder = input.placeholder || "";
      el.maxLength = input.maxLength || 40;
      focusEl = focusEl || el;
    }
    /* 台账 #84：类型二选一用原生 radio（accent-color 上色，不自造控件） */
    const cwrap = $("#dlgChoiceWrap");
    cwrap.hidden = !choice;
    if (choice) {
      const copts = choice.options || [];
      const cur = choice.value || (copts[0] && copts[0].value) || "";
      dialogState.picked = cur;
      $("#dlgChoiceLabel").textContent = choice.label || "";
      const box = $("#dlgChoice");
      box.innerHTML = copts.map(o => `<label><input type="radio" name="dlgChoice" value="${
          esc(o.value)}"${o.value === cur ? " checked" : ""}>${esc(o.label)}</label>`).join("");
      box.querySelectorAll("input").forEach(r => r.onchange = () => {
        if (dialogState && r.checked) dialogState.picked = r.value;
      });
    }
    const wrap2 = $("#dlgSecondWrap");
    wrap2.hidden = second === null;
    if (second !== null) {
      const el2 = $("#dlgSecond");
      el2.value = second.value || "";
      el2.placeholder = second.placeholder || "";
      el2.maxLength = second.maxLength || 120;
    }
    const ok = $("#dlgOk");
    ok.textContent = okText;
    ok.hidden = !!list;                 // 列表点一项就选中了
    ok.className = "primary" + (danger ? " danger" : "");
    $("#dialog").hidden = false;
    setTimeout(() => (focusEl || ok).focus(), 30);
  });
}

function settleDialog(ok) {
  const st = dialogState;
  if (!st) return;
  dialogState = null;
  let value;
  if (!ok) value = null;
  else if (st.hasList) value = st.picked ? {choice: st.picked} : null;
  else if (st.hasSecond) value = {text: $("#dlgInput").value.trim(), desc: $("#dlgSecond").value.trim(),
                                  ...(st.hasChoice ? {choice: st.picked} : {})};
  else if (st.hasChoice) value = {text: st.hasInput ? $("#dlgInput").value.trim() : "",
                                  choice: st.picked};
  else if (st.hasInput) value = $("#dlgInput").value.trim();
  else value = true;
  $("#dialog").hidden = true;
  $("#dlgListWrap").hidden = true;
  $("#dlgChoiceWrap").hidden = true;
  $("#dlgOk").hidden = false;
  st.resolve(value);
}

function askText(title, message = "", opts = {}) {
  return showDialog({
    title, message, okText: opts.okText || T("common.ok"),
    input: {value: opts.value || "", placeholder: opts.placeholder || "",
            maxLength: opts.maxLength || 40},
  });
}

/* 台账 #75：名字 + 一句简短描述（卡片类型 / 标签创建时用）；返回 {text, desc} 或 null */
function askTwo(title, message = "", opts = {}) {
  return showDialog({
    title, message, okText: opts.okText || T("common.ok"),
    input: {value: opts.value || "", placeholder: opts.placeholder || "",
            maxLength: opts.maxLength || 20},
    second: {value: opts.descValue || "",
             placeholder: opts.descPlaceholder || T("dialog.descPlaceholder"),
             maxLength: opts.descMaxLength || 120},
  });
}

/* 台账 #84：新增用户 —— 名字 + 类型（普通用户 / AI Agent）；返回 {text, choice} 或 null */
function askUser(title, message = "", opts = {}) {
  return showDialog({
    title, message, okText: opts.okText || T("common.add"),
    input: {value: opts.value || "", placeholder: opts.placeholder || T("field.username"), maxLength: 40},
    choice: {label: T("field.type"), value: opts.kind || "user",
             options: [{value: "user", label: T("userkind.user")},
                       {value: "agent", label: T("userkind.agent")}]},
  });
}

/* 台账 #84：从列表里挑一个（如「从用户池添加已有用户」）；返回 {choice} 或 null */
function askPick(title, message, options, emptyText) {
  return showDialog({title, message,
                     list: {options: options || [], empty: emptyText || T("dialog.noOptions")}});
}

/* 中文输入法：选字时按的 Enter（isComposing / keyCode 229）不能当提交 */
function isImeEnter(ev) {
  return ev.key === "Enter" && (ev.isComposing || ev.keyCode === 229);
}

function askConfirm(title, message, opts = {}) {
  return showDialog({title, message, okText: opts.okText || T("common.ok"), danger: !!opts.danger});
}

function validTag(name) { return /^[^\s,，]{1,20}$/.test(name || ""); }
function validMember(name) { return /^[^\x00-\x1f,，]{1,40}$/.test(name || ""); }

/* ---------- 指派给：可下拉选仓库成员，也可直接手写临时名字 ---------- */
function closeOwnerMenus(except) {
  document.querySelectorAll(".ownmenu").forEach(m => {
    if (m === except) return;
    m.hidden = true;
  });
  document.querySelectorAll(".ownbtn").forEach(b => b.setAttribute("aria-expanded", "false"));
}

function setOwnerMembers(wrap, members) {
  if (!wrap) return;
  const input = wrap.querySelector("input");
  // 台账 #84：成员带类型（{name, kind}）；老调用方传字符串也认（按普通用户）
  if (input) input._members = (members || []).map(m => typeof m === "string"
    ? {name: m, kind: "user"} : {name: m.name, kind: m.kind || "user"});
}

/* 台账 #84：指派给下拉里的一项 —— AI Agent 用户带个冷色小标（纯函数，node 可实测） */
function ownerOptionHtml(m, current) {
  const name = typeof m === "string" ? m : m.name;
  const agent = typeof m === "object" && m && m.kind === "agent";
  return `<button type="button" data-v="${esc(name)}"${
    name === current ? ' class="on"' : ""}>${esc(name)}${
    agent ? `<i class="ukind agent" title="${T("userkind.agentUser")}">AI</i>` : ""}</button>`;
}

function renderOwnerMenu(wrap) {
  const input = wrap.querySelector("input");
  const menu = wrap.querySelector(".ownmenu");
  if (!input || !menu) return;
  const members = input._members || [];
  menu.innerHTML = members.length
    ? members.map(m => ownerOptionHtml(m, input.value.trim())).join("")
    : `<span class="hint">${T("owner.noMembers")}</span>`;
  menu.querySelectorAll("button").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    input.value = b.dataset.v;
    input.dispatchEvent(new Event("change", { bubbles: true }));
    closeOwnerMenus();
    input.focus();
  });
}

function setupOwnerCombo(wrap) {
  if (!wrap || wrap._ownBound) return;
  wrap._ownBound = true;
  const input = wrap.querySelector("input");
  const btn = wrap.querySelector(".ownbtn");
  const menu = wrap.querySelector(".ownmenu");
  if (!input || !btn || !menu) return;
  const setOpen = on => {
    if (on) {
      closeOwnerMenus(menu);
      const r = input.getBoundingClientRect();
      const below = window.innerHeight - r.bottom - 8;
      const above = r.top - 8;
      const up = below < 120 && above > below;
      menu.style.width = Math.round(r.width) + "px";
      menu.style.left = Math.round(r.left) + "px";
      menu.style.top = up ? "auto" : Math.round(r.bottom + 2) + "px";
      menu.style.bottom = up ? Math.round(window.innerHeight - r.top + 2) + "px" : "auto";
      menu.style.maxHeight = Math.max(80, Math.min(220, up ? above : below)) + "px";
      renderOwnerMenu(wrap);
    }
    menu.hidden = !on;
    btn.setAttribute("aria-expanded", on ? "true" : "false");
  };
  btn.onclick = ev => { ev.stopPropagation(); setOpen(menu.hidden); };
  input.addEventListener("keydown", ev => { if (ev.key === "Escape") setOpen(false); });
}

function setupOwnerCombos(root = document) {
  root.querySelectorAll(".owncombo").forEach(setupOwnerCombo);
}

/* ---------- 内置看图：缩放 + 放大后拖动 + 同组图片左右翻（台账 #64） ---------- */
const viewerState = {zoom: 1, x: 0, y: 0, dragging: false, sx: 0, sy: 0, ox: 0, oy: 0,
                     list: [], idx: 0};

function applyViewerZoom() {
  const z = viewerState.zoom;
  $("#vimg").style.transform =
    `translate(${viewerState.x}px, ${viewerState.y}px) scale(${z})`;
  $("#vzoomPct").textContent = Math.round(z * 100) + "%";
  $("#vimg").classList.toggle("can-pan", z > 1.001);
}

function resetViewerZoom() {
  viewerState.zoom = 1;
  viewerState.x = 0;
  viewerState.y = 0;
  applyViewerZoom();
}

function setViewerZoom(z) {
  viewerState.zoom = Math.min(5, Math.max(0.25, z));
  if (viewerState.zoom <= 1.001) { viewerState.x = 0; viewerState.y = 0; }
  applyViewerZoom();
}

function showViewerAt(i) {
  const list = viewerState.list || [];
  if (!list.length) return;
  const n = list.length;
  viewerState.idx = ((i % n) + n) % n;
  const it = list[viewerState.idx];
  const img = $("#vimg");
  if (img.getAttribute("src") !== it.url) img.src = it.url;
  img.alt = it.name || "";
  $("#vname").textContent = n > 1
    ? `${it.name || ""}　${viewerState.idx + 1} / ${n}`
    : (it.name || "");
  $("#vprev").hidden = n < 2;
  $("#vnext").hidden = n < 2;
  resetViewerZoom();
}

function viewerStep(d) {
  if ((viewerState.list || []).length < 2) return;
  showViewerAt(viewerState.idx + d);
}

function viewImage(url, name, list) {
  const all = (list && list.length) ? list : [{url, name}];
  viewerState.list = all;
  let i = all.findIndex(x => x.url === url);
  if (i < 0) { viewerState.list = [{url, name}]; i = 0; }
  showViewerAt(i);
  $("#viewer").hidden = false;
  document.body.classList.add("viewing");
  $("#vclose").focus();
}

function closeViewer() {
  if ($("#viewer").hidden) return;
  $("#viewer").hidden = true;
  document.body.classList.remove("viewing");
  viewerState.dragging = false;
  $("#vimg").classList.remove("grabbing");
}

function viewerDragStart(ev) {
  if (viewerState.zoom <= 1.001 || ev.button !== 0) return;
  viewerState.dragging = true;
  viewerState.sx = ev.clientX;
  viewerState.sy = ev.clientY;
  viewerState.ox = viewerState.x;
  viewerState.oy = viewerState.y;
  $("#vimg").classList.add("grabbing");
  try { ev.target.setPointerCapture(ev.pointerId); } catch (e) { /* 老 WebView 不支持下也能拖 */ }
  ev.preventDefault();
}

function viewerDragMove(ev) {
  if (!viewerState.dragging) return;
  viewerState.x = viewerState.ox + (ev.clientX - viewerState.sx);
  viewerState.y = viewerState.oy + (ev.clientY - viewerState.sy);
  applyViewerZoom();
}

function viewerDragEnd() {
  if (!viewerState.dragging) return;
  viewerState.dragging = false;
  $("#vimg").classList.remove("grabbing");
}

/* ---------- 附件：左键打开所在文件夹并选中；右键菜单可下载 ---------- */
let attMenuTarget = null;

async function revealAttachment(project, id) {
  try {
    await api("/api/attachment/reveal", {project, id: Number(id)});
  } catch (e) { toast(e.message, true); }
}

function downloadAttachment(url) {
  const a = document.createElement("a");
  a.href = url;
  a.download = "";
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function openAttMenu(ev, el) {
  attMenuTarget = {
    project: el.dataset.attProject || "",
    id: el.dataset.attId || "",
    url: el.dataset.attUrl || "",
  };
  const m = $("#attmenu");
  m.hidden = false;
  const w = m.offsetWidth, h = m.offsetHeight;
  m.style.left = Math.max(4, Math.min(ev.clientX, window.innerWidth - w - 8)) + "px";
  m.style.top = Math.max(4, Math.min(ev.clientY, window.innerHeight - h - 8)) + "px";
  m.querySelector("button").focus();
}

function closeAttMenu() {
  const m = $("#attmenu");
  if (!m || m.hidden) return;
  m.hidden = true;
  attMenuTarget = null;
}

/* ---------- #14 标签 / 卡片类型 / 用户：右键 chip 打开菜单 ---------- */
let chipMenuTarget = null;

/* 台账 #84：用户 / 仓库成员右键菜单里有哪些项（纯函数，node 可实测） ——
   只有 AI Agent 用户才有「查看提示词」；
   · 仓库设置里（inRepo）：2026-12-20 23:13 用户定 —— 只留「查看提示词…」（仅 AI Agent）和
     「从本仓库移除」（非最后一个成员）；改名 / 改类型 / 管理所在仓库都只在软件设置里做；
   · 软件设置「用户管理」里（!inRepo）：改名、改类型（「我」不能改）、管理所在仓库…（所有用户都有）。 */
function userMenuActs(kind, opts) {
  const o = opts || {};
  const acts = [];
  if (kind === "agent") acts.push("prompt");
  if (o.inRepo) {
    if (!o.last) acts.push("unassign");
    return acts;
  }
  acts.push("rename");
  if (!o.self) acts.push("kind");
  acts.push("repos");
  return acts;
}

/* 台账 #84：用户 / 仓库成员 chip 的 HTML（纯函数，node 可实测）。
   m = {name, kind, self?, projects?, count?}；opts = {inRepo, last} */
function userChipHtml(m, opts) {
  const o = opts || {};
  const name = String(m.name || "");
  const kind = m.kind === "agent" ? "agent" : "user";
  const badge = m.self
    ? `<i class="ukind me" title="${T("userbadge.meTip")}">${T("userbadge.me")}</i>`
    : (kind === "agent" ? `<i class="ukind agent" title="${T("userkind.agentUser")}">AI</i>` : "");
  // 仓库里：不是最后一个才给「从本仓库移除」；用户池里：不是「我」才给「从用户池删除」
  const rm = o.inRepo
    ? (o.last ? ""
      : `<button type="button" class="rmtype rmmember" data-member="${esc(name)}" title="${T("chip.unassign")}">×</button>`)
    : (m.self ? ""
      : `<button type="button" class="rmtype rmuser" data-member="${esc(name)}" title="${T("user.removeFromPool")}">×</button>`);
  const projects = (m.projects || []);
  const tip = o.inRepo
    ? T("user.inUseTip", {n: m.count || 0, kind: kind === "agent" ? T("userkind.agentSuffix") : ""})
    : (projects.length ? T("user.reposTip", {list: projects.join("、")})
      : T(kind === "agent" ? "userkind.agentNoRepo" : "userkind.userNoRepo"));
  return `<span class="typechip userchip ${kind}" draggable="${o.inRepo ? "true" : "false"}" data-name="${esc(name)}" data-kind="${kind}" title="${esc(tip)}">${esc(name)}${badge}${rm}</span>`;
}

function userMenuTarget(kind, name) {
  const pool = state.users || [];
  const hit = pool.find(x => x.name === name) || {};
  if (kind !== "member") {
    return {userKind: hit.kind || "user", self: !!hit.self, inRepo: false};
  }
  const list = state.repoMembers || [];
  const m = list.find(x => x.name === name) || {};
  return {userKind: m.kind || hit.kind || "user", self: !!hit.self,
          inRepo: true, last: list.length <= 1};
}

function openChipMenu(ev, kind, name) {
  const m = $("#chipmenu");
  const isUser = kind === "user" || kind === "member";
  const t = isUser ? userMenuTarget(kind, name) : null;
  chipMenuTarget = Object.assign({kind, name}, t ? {userKind: t.userKind, inRepo: t.inRepo} : {});
  // 台账 #84：用户 / 成员按 userMenuActs 显示项；标签 / 卡片类型只有 改名 + 编辑描述
  const acts = isUser ? userMenuActs(t.userKind, {self: t.self, inRepo: t.inRepo, last: t.last})
                      : ["rename", "desc"];
  if (!acts.length) { closeChipMenu(); return; }   // 例：仓库设置里最后一位普通成员，没有可做的操作
  const show = (act, on) => {
    const b = m.querySelector('[data-act="' + act + '"]');
    if (b) b.hidden = !on;
  };
  ["prompt", "rename", "kind", "repos", "desc", "unassign"].forEach(a => show(a, acts.includes(a)));
  const kb = m.querySelector('[data-act="kind"]');
  if (kb && acts.includes("kind")) {
    kb.textContent = t.userKind === "agent" ? T("userkind.toUser") : T("userkind.toAgent");
  }
  const rb = m.querySelector('[data-act="rename"]');
  if (rb) rb.textContent = isUser ? T("user.renameAll") : T("chip.rename");
  m.hidden = false;
  const w = m.offsetWidth, h = m.offsetHeight;
  m.style.left = Math.max(4, Math.min(ev.clientX, window.innerWidth - w - 8)) + "px";
  m.style.top = Math.max(4, Math.min(ev.clientY, window.innerHeight - h - 8)) + "px";
  const first = m.querySelector("button:not([hidden])");
  if (first) first.focus();
}

function closeChipMenu() {
  const m = $("#chipmenu");
  if (!m || m.hidden) return;
  m.hidden = true;
  chipMenuTarget = null;
}

async function api(path, body) {
  const opt = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {};
  const r = await fetch(path, opt);
  const j = await r.json().catch(() => ({}));
  /* 台账 #85：后端报错是简体原文；非简体界面按键表里 err.* 的简体模板对照着翻成当前语言，
     对不上的原样显示（HTTP 接口和后端一个字不动） */
  if (!r.ok) throw new Error(BTI18N.error(j.error) || ("HTTP " + r.status));
  return j;
}

function toast(msg, err) {
  const d = document.createElement("div");
  d.className = "toast" + (err ? " err" : "");
  d.textContent = msg;
  document.body.appendChild(d);
  setTimeout(() => d.remove(), 2800);
}

/* ---------- 载入 ---------- */
async function boot() {
  /* 台账 #85：先定语言 —— 取键表、读设置里的 locale、套到静态 DOM 上，之后的文案都按它取词。
     键表读不到不挡台账：文案退化成键名（看得见是哪条），语言回落简体。 */
  try { await BTI18N.load(); } catch (e) { console.error("i18n.json load failed", e); }
  await loadSettings();
  state.locale = BTI18N.setLocale(state.locale);
  const sel0 = $("#userLocale");                // 开机就把下拉摆到设置里的语言（设置页还没打开也一致）
  if (sel0) { sel0.value = state.locale; syncPicker(sel0); }
  BTI18N.remember();
  BTI18N.apply(document);
  BTI18N.clearPending();
  state.meta = await api("/api/meta");
  try {
    const h = await api("/api/health");
    state.uiCodeAtBoot = h.ui_code || "";      // 这一页加载时的界面文件指纹（台账 #78）
  } catch (e) { /* 健康接口拿不到不影响台账 */ }
  await loadProjects();
  await loadTags();
  await loadSettings();
  await loadBoard();
  bind();
  checkCodeUpdate();
  setInterval(checkCodeUpdate, 30000);         // 台账 #78：一直开着也能发现有人刚提交了新代码
}

/* 台账 #78（2026-12-15 用户）：代码更新提示条 ——
   面板一直开着时有人提交了新代码：页面刷新后界面脚本是新的，后台服务却还是进程启动时那份旧代码
   （#76 复盘：在仓库设置里把标签改成已有名字，「没报改名错、也没合并」）。/api/health 带三个指纹：
   code=后台服务启动时的代码、code_now=磁盘上现在的后台代码、ui_code=磁盘上现在的界面文件。
   对不上就在顶上挂一条常驻提示条（非模态，不挡操作）；点了才重启软件 / 刷新页面。 */
function renderCodeBar(kind) {
  const bar = $("#codeBar");
  if (!bar) return;
  state.codeBarKind = kind || "";          // 台账 #85：切语言时照原样重画这条提示
  document.body.classList.toggle("has-codebar", !!kind);
  if (!kind) { bar.hidden = true; return; }
  const msg = $("#codeBarMsg"), btn = $("#codeBarAct");
  const desk = !!(window.pywebview && window.pywebview.api && window.pywebview.api.restart_app);
  if (kind === "restart") {
    msg.textContent = desk ? T("codebar.restartDesk") : T("codebar.restartWeb");
    btn.hidden = !desk;
    btn.textContent = T("codebar.restartBtn");
    btn.onclick = onRestartApp;
  } else {
    msg.textContent = T("codebar.reloadMsg");
    btn.hidden = false;
    btn.textContent = T("codebar.reloadBtn");
    btn.onclick = () => location.reload();
  }
  bar.hidden = false;
}

async function checkCodeUpdate() {
  let h;
  try { h = await api("/api/health"); } catch (e) { return; }
  if (h.code && h.code_now && h.code !== h.code_now) return renderCodeBar("restart");
  if (h.ui_code && state.uiCodeAtBoot && h.ui_code !== state.uiCodeAtBoot) return renderCodeBar("reload");
  renderCodeBar("");
}

async function loadSettings() {
  try {
    const s = await api("/api/settings");
    state.userName = s.user_name || "";
    const loc = BTI18N.canon(s.locale || "");      // 台账 #85：界面语言（设置里没有 / 坏了 = 简体）
    // 台账 #85/Codex 复核：语言保存飞行中别用旧的 GET 结果盖掉最新选择 / 已确认值
    if (!state.localeSave.busy) {
      state.locale = loc;
      state.localeSave.confirmed = loc;
      state.localeSave.want = loc;
    }
  } catch (e) { /* 设置读不到不影响台账 */ }
}

/* 台账 #80（2026-12-20 用户）：点顶部页签切换视图时筛选复位为「全部仓库 / 全部状态」，
   项目 / 状态 / 标签 / 搜索一起清掉（纯函数，方便 node 实测）。 */
function resetFilterState(s) {
  s.project = ""; s.status = ""; s.q = ""; s.tag = "";
}

async function loadProjects() {
  state.projects = await api("/api/projects");
  const box = $("#projects");
  box.innerHTML = `<div class="it ${state.project ? "" : "on"}" data-p="">${esc(T("repo.all"))}</div>` +
    state.projects.map(p => `<div class="it ${state.project === p.code ? "on" : ""}" data-p="${esc(p.code)}">
      <span class="pn">${esc(p.name)}</span>
      <button type="button" class="pgear" data-set="${esc(p.code)}" title="${esc(T("repo.settings"))}">${GEAR_SVG}</button></div>`).join("");
  box.querySelectorAll(".it").forEach(el => el.onclick = () => {
    state.project = el.dataset.p; state.tag = "";
    leaveSettings(); resetListScroll(); loadProjects(); loadBoard(); loadTags();
    if (state.view === "mine") loadMine();          // 台账 #55：工作台跟随仓库筛选
    else if (state.view === "week") loadWeek();     // 台账 #81：周报跟随仓库筛选
  });
  box.querySelectorAll(".pgear").forEach(btn => btn.onclick = ev => {
    ev.stopPropagation();
    openProjectSettings(btn.dataset.set);
  });
}

async function removeProject(code) {
  const p = state.projects.find(x => x.code === code);
  const name = p ? p.name : code;
  const ok = await askConfirm(T("repo.removeTitle"),
    T("repo.removeMsg", {name}) + (p && p.agents_md ? "\n" + T("repo.removeAgentsNote") : ""),
    {okText: T("common.remove"), danger: true});
  if (!ok) return false;
  try {
    await api("/api/project/remove", { project: code });
    if (state.project === code) { state.project = ""; state.tag = ""; }
    if (state.cur && state.cur.project === code) closeDetail();
    toast(T("repo.removed", {name}));
    await loadProjects(); await loadTags(); await loadBoard();
    return true;
  } catch (e) { toast(e.message, true); return false; }
}

/* ---------- 仓库标签 ---------- */
async function loadTags() {
  const section = $("#tagSection");
  if (!state.project) { section.hidden = true; state.tags = []; return; }
  section.hidden = false;
  try { state.tags = await api("/api/tags?project=" + encodeURIComponent(state.project)); }
  catch (e) { state.tags = []; }
  renderTags();
}

function renderTags() {
  const box = $("#tags");
  box.innerHTML = `<div class="it ${state.tag ? "" : "on"}" data-t="">
      <span class="pn">${esc(T("tag.all"))}</span><span class="n">${state.tags.length}</span></div>` +
    state.tags.map(t => `<div class="it ${state.tag === t.name ? "on" : ""}" data-t="${esc(t.name)}" title="${esc(t.description || "")}">
      <span class="pn">${esc(t.name)}</span><span class="n">${t.count || 0}</span>
      <button class="rmproj rmtag" data-rm="${esc(t.name)}" title="${esc(T("tag.delete"))}">×</button></div>`).join("");
  box.querySelectorAll(".it").forEach(el => el.onclick = () => {
    state.tag = el.dataset.t; leaveSettings(); resetListScroll(); renderTags(); loadBoard();
  });
  box.querySelectorAll(".rmtag").forEach(btn => btn.onclick = ev => {
    ev.stopPropagation(); removeTag(btn.dataset.rm);
  });
}

async function addTag() {
  const res = await askTwo(T("tag.newTitle"), T("tag.newMsg"),
    {placeholder: T("tag.namePlaceholder"), okText: T("common.create"), maxLength: 20});
  if (res === null) return;
  const name = res.text, desc = res.desc;
  if (!name) return toast(T("tag.nameRequired"), true);
  if (!validTag(name)) return toast(T("tag.nameRule"), true);
  if (!desc) return toast(T("tag.descRequired"), true);
  try {
    await api("/api/tag", { project: state.project, name, description: desc });
    toast(T("tag.created", {name}));
    await loadTags();
  } catch (e) { toast(e.message, true); }
}

async function removeTag(name) {
  const t = state.tags.find(x => x.name === name);
  const ok = await askConfirm(T("tag.deleteTitle"),
    T("tag.deleteMsg", {name}) + (t && t.count ? "\n" + T("tag.deleteInUse", {n: t.count}) : ""),
    {okText: T("common.delete"), danger: true});
  if (!ok) return;
  try {
    await api("/api/tag/remove", { project: state.project, name });
    if (state.tag === name) state.tag = "";
    toast(T("tag.deleted", {name}));
    await loadTags(); await loadBoard();
  } catch (e) { toast(e.message, true); }
}

function checkedNames(box) {
  return [...box.querySelectorAll("input:checked")].map(x => x.value);
}

function sameList(a, b) {
  const x = [...(a || [])].sort(), y = [...(b || [])].sort();
  return x.length === y.length && x.every((v, i) => v === y[i]);
}

function tagChoices(list, selected) {
  const sel = new Set(selected || []);
  return (list || []).map(t => {
    const name = typeof t === "string" ? t : t.name;
    const desc = typeof t === "string" ? "" : (t.description || "");
    return `<label title="${esc(desc || T("field.tags"))}"><input type="checkbox" value="${esc(name)}"${sel.has(name) ? " checked" : ""}>${esc(name)}</label>`;
  }).join("") || `<span class="hint">${esc(T("tag.noneYet"))}</span>`;
}

/* ---------- 卡片类型：仓库自己的清单，标签形状单选 ---------- */
function typeChoices(list, selected) {
  return (list || []).map(t => {
    const name = typeof t === "string" ? t : t.name;
    const desc = typeof t === "string" ? "" : (t.description || "");
    return `<button type="button" class="typechip${name === selected ? " on" : ""}" data-type="${esc(name)}" title="${esc(desc || T("field.cardType"))}">${esc(name)}</button>`;
  }).join("") || `<span class="hint">${esc(T("type.none"))}</span>`;
}

async function createTypeInline(token, after) {
  const res = await askTwo(T("type.newTitle"), T("type.newMsg"),
    {placeholder: T("type.namePlaceholder"), okText: T("common.create"), maxLength: 20});
  if (res === null) return;
  const name = res.text, desc = res.desc;
  if (!name) return toast(T("type.nameRequired"), true);
  if (!/^[^,，]{1,20}$/.test(name)) return toast(T("type.nameRule"), true);
  if (!desc) return toast(T("type.descRequired"), true);
  try {
    await api("/api/type", { project: token, name, description: desc });
    toast(T("type.created", {name}));
    await after(name);
  } catch (e) { toast(e.message, true); }
}

async function refreshNewTypes(selectName) {
  const box = $("#newTypes");
  const hidden = $("#newKind");
  if (!box || !hidden) return;
  const token = ($("#form").project.value || "").trim();
  if (!token) {
    box.innerHTML = `<span class="hint">${esc(T("hint.pickRepoFirst"))}</span>`;
    hidden.value = ""; state.newKind = "";
    return;
  }
  let list = [];
  try { list = await api("/api/types?project=" + encodeURIComponent(token)); }
  catch (e) { list = []; }
  const names = list.map(t => t.name);
  if (!names.length) {
    box.innerHTML = `<span class="hint">${esc(T("type.noneInRepo"))}</span>`;
    hidden.value = ""; state.newKind = "";
    return;
  }
  let cur = selectName || hidden.value || state.newKind;
  if (!names.includes(cur)) cur = names.includes("Bug") ? "Bug" : names[0];
  state.newKind = cur;
  hidden.value = cur;
  box.innerHTML = typeChoices(list, cur) +
    `<button type="button" class="mini" id="newTypeMini" title="${esc(T("type.new"))}">＋</button>`;
  box.querySelectorAll(".typechip").forEach(b => b.onclick = () => {
    state.newKind = b.dataset.type;
    hidden.value = b.dataset.type;
    box.querySelectorAll(".typechip").forEach(x => x.classList.toggle("on", x === b));
  });
  $("#newTypeMini").onclick = () => createTypeInline(token, (n) => refreshNewTypes(n));
}

async function createTagInline(token, after) {
  const res = await askTwo(T("tag.newTitle"), T("tag.newMsg"),
    {placeholder: T("tag.namePlaceholder"), okText: T("common.create"), maxLength: 20});
  if (res === null) return;
  const name = res.text, desc = res.desc;
  if (!name) return toast(T("tag.nameRequired"), true);
  if (!validTag(name)) return toast(T("tag.nameRule"), true);
  if (!desc) return toast(T("tag.descRequired"), true);
  try {
    await api("/api/tag", { project: token, name, description: desc });
    toast(T("tag.created", {name}));
    await after(name);
    await loadTags();
  } catch (e) { toast(e.message, true); }
}

async function refreshNewTags(selectName) {
  const box = $("#newTags");
  if (!box) return;
  const token = ($("#form").project.value || "").trim();
  if (!token) { box.innerHTML = `<span class="hint">${esc(T("hint.pickRepoFirst"))}</span>`; return; }
  let list = [];
  try { list = await api("/api/tags?project=" + encodeURIComponent(token)); } catch (e) { list = []; }
  const keep = checkedNames(box);
  if (selectName) keep.push(selectName);
  box.innerHTML = tagChoices(list, keep) +
    `<button type="button" class="mini" id="newTagMini" title="${esc(T("tag.new"))}">＋</button>`;
  $("#newTagMini").onclick = () => createTagInline(token, (n) => refreshNewTags(n));
}

async function fetchMembers(token) {
  if (!token) return [];
  try { return await api("/api/members?project=" + encodeURIComponent(token)); }
  catch (e) { return []; }
}

async function refreshNewMembers() {
  const form = $("#form");
  if (!form) return;
  const token = (form.project.value || "").trim();
  const list = await fetchMembers(token);
  setOwnerMembers(form.querySelector(".owncombo"), list);
}

async function refreshDetailTags(selectName) {
  const box = $("#detailTags");
  if (!box || !state.cur) return;
  const keep = checkedNames(box);
  if (selectName) keep.push(selectName);
  state.curTags = await api("/api/tags?project=" + encodeURIComponent(state.cur.project));
  box.innerHTML = tagChoices(state.curTags, keep);
}

/* 台账 #73 追修：筛选后只剩一两行时，列表容器的旧 scrollTop 会把那一行顶到视口外，
   看起来像「Spark 卡片不显示」。切筛选 / 仓库 / 标签时回到顶部。 */
function resetListScroll() {
  const c = document.querySelector(".content:not([hidden])");
  if (c) c.scrollTop = 0;
}

function boardQuery() {
  const qs = new URLSearchParams();
  if (state.project) qs.set("project", state.project);
  if (state.q) qs.set("q", state.q);
  if (state.tag) qs.set("tag", state.tag);
  qs.set("all", "1");                 // 已结束也拿回来；core 排序把它沉到底
  if (state.status) qs.set("status", state.status);
  return qs;
}

function unreadQuery() {
  /* 台账 #49：一直跨仓库查。之前跟当前仓库走，选了单仓库后键集被替换，
     工作台（跨仓库）就会漏掉其它仓库的未读小虫。 */
  return new URLSearchParams({ actor: state.userName, limit: "50" });
}

async function loadBoard() {
  const statsUrl = "/api/stats" + (state.project
    ? "?project=" + encodeURIComponent(state.project) : "");
  const [items, counts] = await Promise.all([
    api("/api/board?" + boardQuery()),
    api(statsUrl).catch(() => null),          // 统计拿不到不影响列表
  ]);
  state.items = items;
  if (counts) state.counts = counts;
  renderRows();
  renderStatuses();
  renderFilterBar();
  refreshUnread();                    // 台账 #36：当前用户的未读圆点
}

/* 台账 #36：未读机制 —— 当前用户名下「晚于自己读点、且非自己写的」更新。
   行上画小虫；closed 不算；打开详情即标已读。失败静默（没设用户名/接口挂了不影响看板）。
   台账 #39：小虫代替原来的小圆点；点卡片时它沿一条弧线爬到随机边界藏起来。 */
let unreadKeys = new Set();

const BUG_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true">'
  + '<g stroke="currentColor" stroke-width="1.5" stroke-linecap="round" fill="none">'
  + '<path d="M9.2 6.4 6.2 3.6M14.8 6.4 17.8 3.6"/>'
  + '<path d="M6.6 11.6H3.6M6.4 15.4H3.8M17.4 11.6h3M17.6 15.4h2.6"/></g>'
  + '<circle cx="12" cy="6.6" r="2.5" fill="currentColor"/>'
  + '<ellipse cx="12" cy="14.4" rx="4.6" ry="5.6" fill="currentColor"/>'
  + '<path d="M12 9.4v10.4" stroke="#100c09" stroke-width="1.1"/></svg>';

/* 台账 #53 六轮（2026-12-09 用户：虫子要「钻进夹缝」，越过夹缝的部分消失、
   不要多跑一段再整只淡出）：飞出去的虫子装进一个只覆盖**总览区域**的蒙版容器
   （overflow:hidden）。虫子越过总览边界、爬进顶栏 / 侧栏 / 底栏 / 详情时，
   越过的那部分直接被裁掉 —— 越钻越少，看起来就是钻进了缝里。
   容器层级（CSS z-index:4）在顶栏(5) / 详情(6)之下，边缘不会被画到面板上面。 */
function bugClipBox() {
  let box = document.getElementById("bugClip");
  if (!box) {
    box = document.createElement("div");
    box.id = "bugClip";
    document.body.appendChild(box);
  }
  const host = document.querySelector(".content:not([hidden])") ||
               document.querySelector(".wrap");
  const r0 = host ? host.getBoundingClientRect()
    : {left: 0, top: 0, right: innerWidth, bottom: innerHeight};
  const left = Math.max(0, r0.left), top = Math.max(0, r0.top);
  const right = Math.min(innerWidth, r0.right), bottom = Math.min(innerHeight, r0.bottom);
  box.style.left = left + "px";
  box.style.top = top + "px";
  box.style.width = Math.max(0, right - left) + "px";
  box.style.height = Math.max(0, bottom - top) + "px";
  return {box, left, top, right, bottom};
}

/* 小虫的随机藏身处：顶栏下沿 / 侧栏右沿 / 窗口底边，详情开着时还有详情左缝。
   opts.seam=true 才允许「详情将出现的那道缝」（点卡片飞走专用：浮层随后盖上来）。
   台账 #53 五轮（2026-12-09 用户：小虫要跑到夹缝才消失，不要半路消失）：
   详情没开时那道缝只是一条看不见的线（实测约 27% 的虫子落进去 = 在列表中间凭空消失），
   所以默认不给；谢幕的虫子只去看得见的结构边。
   台账 #53 六轮：藏身点放在**边界外** DIP 像素处（顶栏在总览上方 → 往上钻，
   侧栏在左边 → 往左钻；y/x 方向别搞反，反了就变成停在缝前多跑一段）—— 配合
   蒙版容器，虫子是一点点被夹缝「吃掉」的。 */
const BUG_DIP = 14;                 // 越过总览边界多深（CSS px）：虫 18px，14 足够整只钻进去
function pickBugHideout(opts) {
  opts = opts || {};
  const spots = [];
  const top = document.querySelector(".top");
  const side = document.querySelector(".side");
  const detail = document.querySelector(".detail:not([hidden])");
  if (top) {
    const r = top.getBoundingClientRect();
    if (r.width > 80) spots.push({axis: "h", x0: r.left + 20, x1: r.right - 20,
                                  y: r.bottom - BUG_DIP});
  }
  if (side) {
    const r = side.getBoundingClientRect();
    if (r.height > 80) spots.push({axis: "v", x: r.right - BUG_DIP, y0: r.top + 30, y1: r.bottom - 30});
  }
  spots.push({axis: "h", x0: 20, x1: Math.max(40, window.innerWidth - 20),
              y: window.innerHeight + BUG_DIP});
  if (detail) {
    const r = detail.getBoundingClientRect();
    if (r.height > 80) spots.push({axis: "v", x: r.left + BUG_DIP, y0: r.top + 20, y1: r.bottom - 20});
  } else if (opts.seam) {
    // 点卡片会打开右侧 430px 详情浮层：把「详情与列表的交界」也作为候选，
    // 小虫就先爬到那道缝里藏起来（浮层随后盖上来）。
    const wrap = document.querySelector(".wrap");
    if (wrap) {
      const r = wrap.getBoundingClientRect();
      const seamX = r.right - 430 - 1;
      if (seamX > r.left + 120) {
        spots.push({axis: "v", x: seamX, y0: r.top + 40, y1: r.bottom - 40});
      }
    }
  }
  const s = spots[Math.floor(Math.random() * spots.length)];
  if (s.axis === "h") return {x: s.x0 + Math.random() * (s.x1 - s.x0), y: s.y};
  return {x: s.x, y: s.y0 + Math.random() * (s.y1 - s.y0)};
}

/* 通用小虫飞行：二次贝塞尔曲线 + easeInOutCubic 缓动 + 轻微摆动，非直线。
   opts: duration / fadeIn / fadeOut / onDone / size / mask / delayMs / fadeMs。
   mask=true（台账 #53 六轮）：装进 bugClipBox 的蒙版容器里飞，越过总览边界的
   部分被裁掉；坐标换成相对容器的绝对定位。
   delayMs / fadeMs（台账 #53 七轮，2026-12-10 用户）：先在起点原地淡入 fadeMs
   毫秒（透明度和影行互补），delayMs 之后才开始飞、duration 之内到边界。
   speedProfile（台账 #53 八轮，2026-12-10 用户）：速度不是匀速 —— 起步慢、匀加速
   到上限后匀速（模拟劲有限），远的飞得久一点；典型距离的平均时长约 750ms。 */
function launchBugFlight(sx, sy, target, opts) {
  opts = opts || {};
  const size = opts.size || 15;
  let host = document.body, ox = 0, oy = 0;
  if (opts.mask) {
    const m = bugClipBox();
    host = m.box; ox = m.left; oy = m.top;
  }
  const flier = document.createElement("div");
  flier.className = opts.mask ? "bug-flier inclip" : "bug-flier";
  flier.innerHTML = BUG_SVG;
  flier.style.width = flier.style.height = size + "px";
  host.appendChild(flier);

  const dx = target.x - sx, dy = target.y - sy;
  const dist = Math.hypot(dx, dy) || 1;
  const bend = (Math.random() < 0.5 ? -1 : 1) * (36 + Math.random() * Math.min(130, dist * 0.5));
  const cx = (sx + target.x) / 2 - (dy / dist) * bend;
  const cy = (sy + target.y) / 2 + (dx / dist) * bend;
  const delayMs = Math.max(0, opts.delayMs || 0);
  const fadeMs = Math.max(0, opts.fadeMs || 0);
  const speedProfile = !!opts.speedProfile;
  /* 八轮速度模型：起步加速度 a，达到 VMAX 后匀速（不再加速、也不减速）。
     距离短的只走加速段；长的先加速到上限再匀速 —— 距离越远用时越长。 */
  const RAMP = 250;                    // ms：0 → 最快所需时间
  const VMAX = 1.0;                   // CSS px/ms：速度上限（实测平均距离 594px → 约 750ms）
  const ACC = VMAX / RAMP;
  let dur;
  if (speedProfile) {
    dur = dist <= 0.5 * ACC * RAMP * RAMP
      ? Math.sqrt(2 * dist / ACC)
      : RAMP + (dist - 0.5 * VMAX * RAMP) / VMAX;
  } else {
    dur = opts.duration || (650 + Math.random() * 350);
  }

  function progress(t) {
    if (!speedProfile) return Math.max(0, Math.min(1, t / dur));
    t = Math.max(0, t);
    const s = t < RAMP ? 0.5 * ACC * t * t
                       : 0.5 * VMAX * RAMP + VMAX * (t - RAMP);
    return Math.min(1, s / dist);
  }

  const t0 = performance.now();

  function frame(now) {
    const t = now - t0;
    // 下限 0 必须夹（台账 #53 五轮实测）：首帧 rAF 的时间戳可能略早于 t0，p 为负时
    // 算出负的 opacity —— CSS 当无效值丢弃，虫子出生那一帧会满不透明闪一下。
    // 七轮：delayMs 期间 p=0（停在起点），只按时间淡入（fadeMs）。
    const p = t < delayMs ? 0 : progress(t - delayMs);
    // 八轮：speedProfile 的进度本身就是「距离/总距离」，再套 easeInOutCubic 会二次缓动
    // （起步更慢、末端又减速），所以有速度模型时直接用 p。
    const e = speedProfile ? p
      : (p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2);  // easeInOutCubic
    const q = 1 - e;
    const x = q * q * sx + 2 * q * e * cx + e * e * target.x;
    const y = q * q * sy + 2 * q * e * cy + e * e * target.y;
    const tx = 2 * q * (cx - sx) + 2 * e * (target.x - cx);
    const ty = 2 * q * (cy - sy) + 2 * e * (target.y - cy);
    const ang = Math.atan2(ty, tx) * 180 / Math.PI + 90;   // SVG 虫头朝上
    const wob = Math.sin(p * Math.PI * 7) * 10 * (1 - p);  // 爬行感的小幅摆动
    flier.style.transform = "translate(" + (x - ox - size / 2) + "px," + (y - oy - size / 2)
      + "px) rotate(" + (ang + wob) + "deg)";
    let op = 1;
    if (fadeMs) op = Math.max(0, Math.min(1, t / fadeMs));      // 与影行互补的淡入
    if (opts.fadeIn && p < 0.18) op = Math.min(op, p / 0.18);
    /* 淡出只在**到了藏身处之后**（台账 #53 五轮）：缓动末段走得很慢，进度 92% 时
       离目标已不到 3px（窗口对角线那么远也一样）；再早开始变透明就是「半路消失」。 */
    if (opts.fadeOut !== false && p > 0.92) op = Math.min(op, Math.max(0, (1 - p) / 0.08));
    flier.style.opacity = op.toFixed(3);
    if (p < 1) {
      requestAnimationFrame(frame);
    } else {
      flier.remove();
      if (opts.onDone) opts.onDone();
    }
  }
  requestAnimationFrame(frame);
  return flier;
}

/* 点卡片时复刻 Magpie 那种「小东西飞走」：钻进夹缝里藏起来（蒙版裁掉越界部分）。 */
function flyBugAway(src) {
  try {
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const r = src.getBoundingClientRect();
    src.style.visibility = "hidden";            // 起飞后原位置不再留一只
    launchBugFlight(r.left + r.width / 2, r.top + r.height / 2,
                    pickBugHideout({seam: true}), {fadeOut: false, mask: true});
  } catch (e) { /* 动画失败不影响打开详情 */ }
}

/* 软刷新出现新未读：一只小虫从随机角落爬出来，落到标题前再显形。 */
function bugCrawlIn(rowEl) {
  try {
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const bug = rowEl.querySelector(".unread-bug");
    if (!bug) return;
    const r = bug.getBoundingClientRect();
    const pad = 6;
    const corners = [
      {x: pad, y: window.innerHeight - pad},
      {x: window.innerWidth - pad, y: window.innerHeight - pad},
      {x: pad, y: pad},
      {x: window.innerWidth - pad, y: pad},
    ];
    const start = corners[Math.floor(Math.random() * corners.length)];
    bug.style.visibility = "hidden";
    launchBugFlight(start.x, start.y, {x: r.left + r.width / 2, y: r.top + r.height / 2}, {
      fadeIn: true,
      fadeOut: false,
      duration: 800 + Math.random() * 300,
      onDone: () => { bug.style.visibility = ""; },
    });
  } catch (e) { /* 动画失败不影响列表 */ }
}

function applyUnread(rows) {
  unreadKeys = new Set((rows || []).map(r => `${r.project}:${r.id}`));
  /* 台账 #62（2026-12-09 用户）：工作台按钮上的数字不再数未读，改成「指派给我的
     未闭卡片数」——见 refreshMineCount()。这里只负责行上的未读小虫。 */
}

/* 台账 #62：工作台按钮上的数字 = 指派给我、还没关闭的卡片数（跨仓库，不跟左侧筛选）。
   「未处理」的卡片就是工作台里列出来的那些（工作台只列未闭卡，台账 #47）。 */
function setMineBadge(n) {
  const badge = $("#unreadN");
  if (!badge) return;
  const v = Math.max(0, Number(n) || 0);
  badge.textContent = v ? String(v) : "";
  badge.hidden = !v;
}

async function refreshMineCount() {
  if (!state.userName) { state.mineCount = 0; setMineBadge(0); return; }
  try {
    const items = await api("/api/board?" + new URLSearchParams({ owner: state.userName }));
    state.mineCount = items.length;
  } catch (e) { return; }                     /* 读不到就保持上一次的数 */
  setMineBadge(state.mineCount);
}

async function refreshUnread() {
  try {
    if (!state.userName) {
      applyUnread([]); renderRows(); refreshMineCount();
      if (state.view === "mine") renderMine();          // 台账 #49
      return;
    }
    const rows = await api("/api/unread?" + unreadQuery());
    applyUnread(rows);
    renderRows();
    refreshMineCount();                                 // 台账 #62
    /* 台账 #49：工作台正开着时未读变了也要重绘，不然小虫停在旧状态 */
    if (state.view === "mine") renderMine();
  } catch (e) { /* 静默 */ }
}

/* 台账 #41：自动刷新改成「软刷新」——只拉数据、按差量动画面板，不重载整个页面。 */
let softRefreshing = false;

function uiBusyForRefresh() {
  return state.view === "settings" ||
    !$("#modal").hidden || !$("#projModal").hidden || !$("#impModal").hidden ||
    !$("#projSetModal").hidden || !$("#promptdlg").hidden ||
    !$("#agentsSyncDlg").hidden ||
    !$("#detail").hidden || !$("#viewer").hidden || !$("#dialog").hidden ||
    /input|textarea|select/i.test(document.activeElement.tagName);
}

async function softRefresh(opts) {
  opts = opts || {};
  if (softRefreshing) return false;
  if (!opts.force && uiBusyForRefresh()) return false;
  if (state.view === "settings") return false;      // 设置页不自动刷，避免打断编辑
  softRefreshing = true;
  try {
    if (state.view === "mine") {
      /* 台账 #49：工作台也要带上未读刷新，不然小虫一直停在旧状态 */
      await Promise.all([loadMine(), state.userName ? refreshUnread() : Promise.resolve(null)]);
      return true;
    }
    if (state.view === "week") { await loadWeek(); return true; }
    const prevItems = state.items.slice();
    const prevUnread = new Set(unreadKeys);
    const jobs = [api("/api/board?" + boardQuery())];
    jobs.push(state.userName ? api("/api/unread?" + unreadQuery()) : Promise.resolve(null));
    const [items, rows] = await Promise.all(jobs);
    const beforeSig = JSON.stringify(prevItems);
    const afterSig = JSON.stringify(items);
    const beforeUnread = [...prevUnread].sort().join("|");
    state.items = items;
    applyUnread(rows || []);
    refreshMineCount();                         // 台账 #62：徽标 = 我的未处理卡数
    if (beforeSig === afterSig && beforeUnread === [...unreadKeys].sort().join("|")) {
      return true;                              // 数据没变：不动 DOM，避免每 300 秒闪一下
    }
    renderRows({animate: true, prevItems, prevUnread});
    renderStatuses();
    renderFilterBar();
    return true;
  } catch (e) {
    return false;
  } finally {
    softRefreshing = false;
  }
}

function renderFilterBar() {
  const bits = [];
  bits.push(state.project ? pName(state.project) : T("repo.all"));
  bits.push(state.status ? label(state.status) : T("status.all"));
  if (state.tag) bits.push(T("filter.tag", {name: state.tag}));
  if (state.q) bits.push(T("filter.search", {q: state.q}));
  $("#filterbar").innerHTML =
    bits.map((b, idx) => `<span class="fb${idx === 0 ? " on" : ""}">${esc(b)}</span>`).join("") +
    (state.project || state.status || state.tag || state.q
      ? `<button class="clear" onclick="clearFilters()">${esc(T("filter.clear"))}</button>` : "") +
    `<span class="fb-n">${esc(T("common.cards", {n: state.items.length}))}</span>`;
}

function renderStatuses() {
  const counts = {};
  state.items.forEach(i => counts[i.status] = (counts[i.status] || 0) + 1);
  /* 台账 #73：Spark 默认不在列表里，计数从 /api/stats 来，不能按当前 items 算。 */
  Object.keys(state.counts || {}).forEach(k => { counts[k] = state.counts[k]; });
  const box = $("#statuses");
  const all = (state.meta?.statuses || []).map(s => s.key);
  const keys = all;
  box.innerHTML = `<div class="it ${state.status ? "" : "on"}" data-s="">${esc(T("status.any"))}</div>` + keys.map(s =>
    `<div class="it ${state.status === s ? "on" : ""}" data-s="${s}">
       <span class="${stCls(s)}">${label(s)}</span><span class="n">${counts[s] || 0}</span></div>`).join("");
  box.querySelectorAll(".it").forEach(el => el.onclick = () => {
    state.status = el.dataset.s; leaveSettings(); resetListScroll(); loadBoard();
  });
}

function rowHTML(i) {
  const unread = unreadKeys.has(`${i.project}:${i.id}`);
  /* 台账 #70：新建卡先以 0 高度入场，等小虫汇聚到齐再展开 —— 新卡插入时
     不会先把整列挤一下，邻居也不用 FLIP 硬按住。 */
  const waiting = state.swarmInKey === `${i.project}:${i.id}`;
  // 台账 #82（2026-12-20 用户）：closed 卡片标题置灰（暖调褐灰），一眼区分已关闭与未闭
  return `<div class="row${waiting ? " row-wait" : ""}${unread ? " unread" : ""}${
    i.status === "closed" ? " row-closed" : ""}${
    state.cur && state.cur.id === i.id && state.cur.project === i.project ? " on" : ""}" data-id="${esc(i.id)}" data-project="${esc(i.project)}">
    <span class="cid" title="${esc(pName(i.project))}${esc(i.id)}">${esc(pName(i.project))}${esc(i.id)}</span>
    <span class="title" title="${esc(i.title)}">${unread ? `<span class="unread-bug" title="${esc(T("row.unreadTip"))}">${BUG_SVG}</span>` : ""}${esc(i.title)}</span>
    <span><span class="${stCls(i.status)}">${esc(label(i.status))}</span></span>
    <span><span class="${prioCls(i.priority)}">${esc(i.priority || "—")}</span></span>
    <span class="tags"><span class="kindtag" title="${esc(T("field.cardType"))}">${esc(i.kind)}</span>${(i.tags || []).map(t => `<span class="tag" data-t="${esc(t)}">${esc(t)}</span>`).join("")}</span>
    <span class="upd">${esc(fmtTime(i.updated_at))}</span>
    <span class="own">${esc(i.owner || "—")}</span></div>`;
}

function bindRowClicks(box, onTag) {
  box.querySelectorAll(".row").forEach(el => el.onclick = () => {
    const bug = el.querySelector(".unread-bug");
    if (bug) flyBugAway(bug);
    openDetail(el.dataset.id, el.dataset.project);
  });
  box.querySelectorAll(".row .tag").forEach(el => el.onclick = ev => {
    ev.stopPropagation();
    if (onTag) onTag(el.dataset.t);
  });
}

function rowKeyOf(el) {
  return el.dataset.project + ":" + el.dataset.id;
}

/* 软刷新差量动画：新卡片从顶部滑入、位置变化做 FLIP、状态 / 字段变化闪一下，
   新出现的未读让小虫从角落爬到标题前。 */
function animateRowDiff(box, prevRects, prevItems, prevUnread) {
  const prevMap = new Map((prevItems || []).map(i => [`${i.project}:${i.id}`, i]));
  const curMap = new Map(state.items.map(i => [`${i.project}:${i.id}`, i]));
  const crawl = [];
  /* 台账 #70（2026-12-12 改）：新建卡先以 .row-wait（0 高度）进场，邻居位置不动，
     所以不用 FLIP 按住；虫子到齐后 swarmInRow 展开这一行，下面的卡自然被推开。 */
  const swarmKey = state.swarmInKey;
  let swarmEl = null;
  if (swarmKey) {
    box.querySelectorAll(".row").forEach(el => { if (rowKeyOf(el) === swarmKey) swarmEl = el; });
  }
  /* 台账 #70 根因：content-visibility:auto 的行在 innerHTML 重建后的第一帧会先报
     一个「中间行高」（实测 61px，下一帧才回到 41px）。所以 FLIP 不再量新 DOM 的
     坐标，改成「旧行序号 - 新行序号」× 行高：插入/删除/重排都能算对，也不受
     中间布局影响。等待中的新卡（.row-wait）不占序号，邻居因此不动。 */
  const prevHeights = [...prevRects.values()].map(r => r.height).filter(h => h > 0)
    .sort((a, b) => a - b);
  const step = prevHeights.length ? prevHeights[Math.floor(prevHeights.length / 2)] : 41;
  let curIndex = 0;
  box.querySelectorAll(".row").forEach(el => {
    const k = rowKeyOf(el);
    const old = prevMap.get(k);
    const cur = curMap.get(k);
    const prevRect = prevRects.get(k);
    if (!prevRect) {
      if (el !== swarmEl) {
        el.classList.add("row-enter");
        setTimeout(() => el.classList.remove("row-enter"), 520);
      }
    } else {
      const dy = (prevRect.index - curIndex) * step;
      if (Math.abs(dy) > 1) {                    // FLIP：从旧位置平滑挪到新位置
        el.style.transition = "none";
        el.style.transform = "translateY(" + dy + "px)";
        requestAnimationFrame(() => {
          el.style.transition = "transform .38s cubic-bezier(.2,.8,.25,1)";
          el.style.transform = "";
          setTimeout(() => { el.style.transition = ""; }, 420);
        });
      }
      if (old && cur) {
        if (old.status !== cur.status) {
          el.classList.add("row-status-changed");
          setTimeout(() => el.classList.remove("row-status-changed"), 820);
        } else if (old.priority !== cur.priority || old.owner !== cur.owner ||
                   old.title !== cur.title || old.kind !== cur.kind ||
                   old.updated_at !== cur.updated_at) {
          el.classList.add("row-updated");
          setTimeout(() => el.classList.remove("row-updated"), 1000);
        }
      }
    }
    if (!el.classList.contains("row-wait")) curIndex++;
    if (cur && unreadKeys.has(k) && prevUnread && !prevUnread.has(k)) crawl.push(el);
  });
  if (swarmKey) state.swarmInKey = "";
  if (swarmEl) {
    const target = swarmEl;
    /* 台账 #70 四轮（2026-12-12 用户）：中间插入时不能量新 DOM 的 r.top ——
       重建后的第一帧行高还是 61px，前面的行会把接缝往下推，看起来落到下一道
       缝里。接缝改用**上一张卡的旧几何**算（它插入前后位置不变）；插在最前面
       时用下一张卡的旧 top。 */
    let seamY = null;
    const pv = target.previousElementSibling;
    if (pv && pv.classList.contains("row")) {
      const pr = prevRects.get(rowKeyOf(pv));
      if (pr) seamY = pr.top + pr.height;
    }
    if (seamY == null) {
      const nx = target.nextElementSibling;
      if (nx && nx.classList.contains("row")) {
        const nr = prevRects.get(rowKeyOf(nx));
        if (nr) seamY = nr.top;
      }
    }
    /* 下一帧再启动（等布局落定），接缝位置已经由旧几何给定。 */
    requestAnimationFrame(() => { if (target.isConnected) swarmInRow(target, seamY); });
    /* 后台标签页 rAF 不跑时兜底：别让新卡一直 0 高度藏着。 */
    setTimeout(() => {
      if (target.isConnected && target.classList.contains("row-wait")
          && !target.dataset.swarmStarted) swarmInRow(target);
    }, 600);
  }
  crawl.slice(0, 6).forEach(bugCrawlIn);          // 一次最多爬 6 只，别糊满屏
}

/* 台账 #70：新建卡的「小虫汇聚」进场（#53 谢幕的反向）。
   新卡在列表里先占 0 高度（.row-wait），24 只虫子从看得见的结构夹缝出发，
   飞到「新卡将要出现」的那条缝里，越钻越显（mask）、到点淡出；全部到达后
   把这一行展开到自然高度并淡入，下面的卡片被高度撑开、自然滑下去。 */
function swarmInRow(el, seamY) {
  if (el.dataset.swarmStarted) return;
  el.dataset.swarmStarted = "1";
  const settle = () => {
    try {
      el.classList.remove("row-wait");
      el.style.height = ""; el.style.overflow = ""; el.style.transition = "";
      el.style.opacity = ""; el.style.pointerEvents = "";
    } catch (e) { /* 忽略 */ }
  };
  try {
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      el.classList.remove("row-wait");
      el.classList.add("row-enter");
      setTimeout(() => el.classList.remove("row-enter"), 520);
      return;
    }
    const box = el.parentElement;
    const sample = [...box.querySelectorAll(".row")].find(
      x => x !== el && !x.classList.contains("row-wait") && x.getBoundingClientRect().height > 0);
    const fullH = sample ? sample.getBoundingClientRect().height : 41;
    const r = el.getBoundingClientRect();
    if (!r.width) { settle(); return; }          // 当前筛选里看不到这张卡
    const total = 24;
    let left = total, begun = false, done = false;
    /* 第一只虫子到达就开始占位：卡片一边长高一边淡入，不再等全部到齐后顿一下。 */
    function begin() {
      if (begun) return;
      begun = true;
      try {
        el.classList.remove("row-wait");
        const h = el.getBoundingClientRect().height || fullH;
        el.style.height = "0px";
        el.style.overflow = "hidden";
        el.style.opacity = "0";
        el.style.pointerEvents = "none";
        void el.offsetHeight;
        requestAnimationFrame(() => {
          /* 第一只虫子到就快速弹开（用户 2026-12-12）：高度 180ms、透明度 140ms，
             不要「聚拢 → 停顿 → 再淡入」的三段式。 */
          el.style.transition = "height .18s cubic-bezier(.2,.9,.3,1.15), opacity .14s linear";
          el.style.height = h + "px";
          el.style.opacity = "1";
        });
      } catch (e) { settle(); }
    }
    function finish() {
      if (done) return;
      done = true;
      begin();
      try {
        el.style.opacity = "1";
        el.style.pointerEvents = "";
        setTimeout(() => {
          el.style.transition = ""; el.style.height = ""; el.style.overflow = "";
          el.style.opacity = ""; el.style.pointerEvents = "";
        }, 260);
      } catch (e) { settle(); }
    }
    function arrive() {
      left -= 1;
      if (!begun) begin();
      try {
        el.style.pointerEvents = left <= 0 ? "" : "none";
      } catch (e) { /* 行被重绘了就忽略 */ }
      if (left <= 0) finish();
    }
    for (let i = 0; i < total; i++) {
      const from = pickBugHideout();
      const tx = r.left + 8 + Math.random() * Math.max(1, r.width - 16);
      /* 聚到「插入的那条缝」：优先用调用方按旧几何算好的 seamY。 */
      const seam = (seamY == null) ? r.top : seamY;
      const ty = seam + (Math.random() - 0.5) * 4;
      /* 到达时间拉开约 300ms，卡片才有「越来越不透明」的过程，而不是一闪。 */
      launchBugFlight(from.x, from.y, {x: tx, y: ty},
                      {fadeIn: true, mask: true, duration: 560 + Math.random() * 300,
                       size: 18, onDone: arrive});
    }
    setTimeout(finish, 1800);                 // 兜底：虫子飞丢了也别把卡片藏着
  } catch (e) { settle(); }
}

function renderRows(opts) {
  opts = opts || {};
  const animate = !!opts.animate;
  const box = $("#rows");
  const empty = $("#empty");
  const prevRects = new Map();
  if (animate) {
    let _i = 0;
    box.querySelectorAll(".row").forEach(el => {
      const r = el.getBoundingClientRect();
      prevRects.set(rowKeyOf(el), {top: r.top, height: r.height, index: _i++});
    });
  }
  empty.hidden = state.items.length > 0;
  if (empty.hidden === false) {
    const filtered = !!(state.project || state.status || state.q);
    empty.innerHTML = filtered
      ? `<div class="et">${esc(T("board.emptyFiltered"))}</div>
         <div class="es">${esc(state.project ? pName(state.project) : T("repo.all"))} · ${esc(state.status ? label(state.status) : T("status.all"))}</div>
         <button class="primary" onclick="clearFilters()">${esc(T("board.clearFilters"))}</button>`
      : `<div class="et">${esc(T("board.emptyTitle"))}</div>
         <div class="es">${esc(T("board.emptyHint"))}</div>
         <button class="primary" onclick="openNew()">${esc(T("board.emptyAction"))}</button>`;
  }
  box.innerHTML = state.items.map(rowHTML).join("");
  bindRowClicks(box, t => {
    state.tag = state.tag === t ? "" : t;
    resetListScroll(); renderTags(); loadBoard();
  });
  $("#foot").innerHTML = state.items.length
    ? T("board.total", {n: "<b>" + state.items.length + "</b>"}) +
      `<span class="kbd">${T("board.kbdNew", {k: "<b>n</b>"})} · ${T("board.kbdEsc", {k: "<b>Esc</b>"})}</span>`
    : `<span class="kbd">${T("board.kbdNew", {k: "<b>n</b>"})}</span>`;
  if (animate) animateRowDiff(box, prevRects, opts.prevItems, opts.prevUnread);
}

/* ---------- 工作台：指派给「我」的卡片（跨仓库） ---------- */
async function loadMine(animate = true) {
  const bar = $("#mineBar");
  const box = $("#mineRows");
  const empty = $("#mineEmpty");
  if (!state.userName) {
    state.mine = [];
    box.innerHTML = "";
    renderMineBar();
    empty.hidden = false;
    empty.innerHTML = `<div class="et">${esc(T("mine.noUsernameTitle"))}</div>
      <div class="es">${esc(T("mine.noUsernameHint"))}</div>
      <button class="primary" onclick="switchView('settings')">${esc(T("mine.goSettings"))}</button>`;
    return;
  }
  try {
    // 台账 #47：工作台只列未闭卡片；closed 不再提醒被指派的人
    // 台账 #55（2026-12-08 用户）：跟随左侧仓库筛选——选了仓库只列该仓库的卡，
    // 「全部仓库」才列全部。
    const q = new URLSearchParams({owner: state.userName});
    if (state.project) q.set("project", state.project);
    state.mine = await api("/api/board?" + q);
  } catch (e) {
    state.mine = [];
    toast(e.message, true);
  }
  renderMineBar();
  /* 台账 #62：没选仓库时这份清单就是「我的全部未闭卡」，顺手把标题栏徽标同步掉；
     选了仓库只列该仓库，徽标仍以跨仓库总数（refreshMineCount）为准。 */
  if (!state.project) { state.mineCount = state.mine.length; setMineBadge(state.mineCount); }
  renderMine(animate);
}

/* 台账 #53：工作台里卡片离开（转派给别人 / 关闭）→ 化作一撮小虫，各自沿弧线
   爬向随机角落（和未读小虫飞走同一套 Bezier 飞行器）。
   2026-12-08 用户三轮口径：
     · 虫子 24 只，从这一行的**各个位置**随机冒出；
     · 虫子先散开、卡片后消失——旧行克隆成固定定位的「影行」留在原位，
       虫子飞走后影行淡出（营造「卡片变成虫子飞走」）；
     · 消失行为抄未读小虫（飞到 pickBugHideout 的夹缝藏身点，钻进缝里就没了）。
   六轮（2026-12-09 用户：要在夹缝处立即消失、越过夹缝的部分被遮挡）：虫子装进
   总览区域的蒙版容器（launchBugFlight 的 mask），藏身点放在边界外 14px ——
   越钻越少，不会在缝前多跑一段、也不整只淡出。
   prefers-reduced-motion 或行不可见（陈旧 DOM）时直接不放。 */
function swarmAwayRow(el) {
  try {
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return;
    // 影行：克隆留在原位，列表让位后它再淡出
    const ghost = el.cloneNode(true);
    ghost.classList.add("row-ghost");
    ghost.style.cssText = "position:fixed;z-index:75;pointer-events:none;margin:0;"
      + "left:" + r.left + "px;top:" + r.top + "px;width:" + r.width + "px;";
    document.body.appendChild(ghost);
    /* 台账 #53 七轮（2026-12-10 用户）：
       · 影行（卡片）透明度 100% → 0 在 100ms 内完成；
       · 小虫透明度与影行**互补**（虫 10% ↔ 卡 90%），同一 100ms 内淡入；
       · 影行掉到 50%（即 50ms 时）小虫才开始移动（九轮，2026-12-10 用户：原为 25%）。
       24 只同时淡入/起飞（不再错峰），起点分散在整行各处。 */
    ghost.style.opacity = "1";
    requestAnimationFrame(() => {
      ghost.style.transition = "opacity .1s linear";
      ghost.style.opacity = "0";
    });
    setTimeout(() => ghost.remove(), 700);
    const N = 24;
    for (let i = 0; i < N; i++) {
      // 整行宽度内随机起点、行内随机高度：像从卡片的各个角落爬出来
      const sx = r.left + 6 + Math.random() * Math.max(1, r.width - 12);
      const sy = r.top + 4 + Math.random() * Math.max(1, r.height - 8);
      launchBugFlight(sx, sy, pickBugHideout(),
                      {fadeOut: false, mask: true, speedProfile: true,
                       delayMs: 50, fadeMs: 100, size: 18});   // 九轮：卡片 50% 时起飞
    }
  } catch (e) { /* 动画失败不影响列表 */ }
}

/* 台账 #85：工作台上面那行摘要（工作台 · 指派给谁 · [仓库] · N 条）单独画 ——
   切语言时只重画它，不用重新拉数据。没设用户名时是「工作台 · 未设置用户名 · 0 条」。 */
function renderMineBar() {
  const bar = $("#mineBar");
  const noUser = !state.userName;
  bar.innerHTML = `<span class="fb on">${esc(T("tab.mine"))}</span><span class="fb">${
    esc(noUser ? T("mine.noUsername") : T("mine.assignedTo", {name: state.userName}))}</span>${
    !noUser && state.project ? `<span class="fb">${esc(pName(state.project))}</span>` : ""}
    <span class="fb-n">${esc(T("common.cards", {n: (state.mine || []).length}))}</span>`;
}

function renderMine(animate = true) {
  const box = $("#mineRows");
  const empty = $("#mineEmpty");
  /* 台账 #53 三轮（2026-12-08 用户）：谢幕动画只给**语义上消失**的卡——
     转派给别人 / 关闭（仍在当前筛选范围内却没了）。
     切仓库筛选导致别的仓库的行消失时静默移除，不放小虫
     （用户报过：点进一个空仓库会误触发一次散开动画）。
     台账 #68（2026-12-11 用户）：在别的页面（台账 / 周报）处理掉的卡，
     切回工作台时也不放小虫——只有停在工作台时发生的离开才放动画。
     实现：切进工作台那一次 loadMine(false)，只静默换列表、不触发谢幕。 */
  const nowKeys = new Set(state.mine.map(i => `${i.project}:${i.id}`));
  const inScope = proj => !state.project || proj === state.project;
  box.querySelectorAll(".row").forEach(el => {
    if (nowKeys.has(rowKeyOf(el))) return;
    if (animate && inScope(el.dataset.project)) swarmAwayRow(el);
    el.remove();
  });
  box.innerHTML = state.mine.map(rowHTML).join("");
  empty.hidden = state.mine.length > 0;
  if (!state.mine.length) {
    empty.innerHTML = `<div class="et">${esc(T("mine.emptyTitle"))}</div>
      <div class="es">${esc(T("mine.emptyHint"))}</div>`;
  }
  bindRowClicks(box);
}

function clearFilters() {
  resetFilterState(state);
  $("#q").value = "";
  const qc = $("#qClear");
  if (qc) qc.hidden = true;
  resetListScroll();
  loadProjects(); loadTags(); loadBoard();
  if (state.view === "mine") loadMine();           // 台账 #55
  else if (state.view === "week") loadWeek();      // 台账 #81
}

/* ---------- 详情 ---------- */
async function openDetail(id, project) {
  const qs = new URLSearchParams({ id });
  if (project) qs.set("project", project);
  const d = await api("/api/item?" + qs);
  const sameCard = state.cur && state.cur.id === d.id && state.cur.project === d.project;
  if (!sameCard) {                        // 打开另一张卡片：恢复默认折叠 / 默认高度
    state.collapsed = {update: true, timeline: false, desc: false};
    state.maxSec = null;
    state.preMax = null;
    state.dinfoOpen = false;
    state.detailWide = false;
  }
  state.cur = d;
  state.pending = [];
  state.tlAll = false;
  state.curTags = [];
  state.curTypes = [];
  state.curMembers = [];
  state.editKind = d.kind;
  try { state.curTags = await api("/api/tags?project=" + encodeURIComponent(d.project)); }
  catch (e) { /* 标签清单拿不到不影响看详情 */ }
  try { state.curTypes = await api("/api/types?project=" + encodeURIComponent(d.project)); }
  catch (e) { /* 类型清单拿不到不影响看详情 */ }
  state.curMembers = await fetchMembers(d.project);
  // 台账 #36：打开详情 = 对当前用户标记已读（失败静默）
  if (state.userName) {
    api("/api/item/read", { id: d.id, project: d.project, actor: state.userName })
      .then(() => { unreadKeys.delete(`${d.project}:${d.id}`); renderRows(); refreshUnread(); })
      .catch(() => {});
  }
  renderRows();
  if (state.view === "mine") renderMine();
  document.querySelector(".wrap").classList.add("withDetail");
  renderDetail();
}

/* 详情板块头：标题（点击折叠）+ 最大化 + 收起/展开 */
function sectionHead(sec, title, hint) {
  const collapsed = !!state.collapsed[sec];
  const max = state.maxSec === sec;
  return `<div class="ct">
    <button type="button" class="cttitle" onclick="toggleSection('${sec}')">
      <span>${esc(title)}</span><span class="hint">${esc(hint || "")}</span>
    </button>
    <button type="button" class="ctbtn maxbtn${max ? " on" : ""}" title="${esc(max ? T("section.restore") : T("section.maximize"))}"
      aria-pressed="${max ? "true" : "false"}" onclick="toggleMaximize('${sec}')">${MAX_SVG}</button>
    <button type="button" class="ctbtn foldbtn" title="${esc(collapsed ? T("section.expand") : T("section.collapse"))}"
      onclick="toggleSection('${sec}')"><span class="fold"></span></button>
  </div>`;
}

function splitter(above, below) {
  const show = !state.collapsed[above] && !state.collapsed[below];
  return `<div class="splitter" data-above="${above}" data-below="${below}"${
    show ? "" : " hidden"} title="${esc(T("section.dragTip"))}"></div>`;
}

/* 时间线右侧目录节点的悬浮说明 */
function timelineNodeTitle(e) {
  const p = e.payload || {};
  let what = "";
  if (e.kind === "comment") what = (p.text || T("timeline.update")).replace(/\s+/g, " ").slice(0, 48);
  else if (e.kind === "status") what = `${label(p.from)} → ${label(p.to)}`;
  else if (e.kind === "changed") what = Object.entries(p)
    .map(([k, v]) => `${fieldLabel(k)}=${fmtChange(k, v)}`).join(BTI18N.listSep()).slice(0, 48);
  else if (e.kind === "created") what = T("timeline.created");
  else what = String(p.text || p.note || e.kind);
  return `${String(e.at || "").replace("T", " ")} · ${e.actor || "user"} · ${what}`;
}

function renderDetail() {
  const d = state.cur;
  const box = $("#detail");
  box.hidden = false;
  const f = (k, v) => v ? `<div class="field"><div class="k">${k}</div><div class="v">${mdRender(v).replace(/\n/g, "<br>")}</div></div>` : "";
  const desc = descText(d);

  // 时间线：新的在上；同一次 journal 的 status 事件并进 comment 的 changes，不重复显示
  const allEvents = d.events || [];
  const absorbed = new Set(allEvents.filter(e => e.kind === "comment" &&
    e.payload && e.payload.changes && e.payload.changes.status).map(e => e.at));
  const events = allEvents.filter(e =>
    !(e.kind === "status" && absorbed.has(e.at))).reverse();
  const nEvents = events.length;
  const TL_LIMIT = 6;
  const collapsed = nEvents > TL_LIMIT && !state.tlAll;
  const shown = collapsed ? events.slice(0, TL_LIMIT) : events;
  const tlShown = shown.map((e, i) => {
    let body = "";
    if (e.kind === "comment") {
      body = renderComment(e.payload || {}, d.project);
      if (e.payload && e.payload.changes) body += renderChanges(e.payload.changes);
    } else if (e.kind === "status") {
      body = `${label(e.payload.from)} → ${label(e.payload.to)}` +
        (e.payload.note ? BTI18N.colon() + esc(e.payload.note) : "");
    } else if (e.kind === "changed") {
      body = Object.entries(e.payload).map(([k, v]) => `${esc(fieldLabel(k))}=${esc(fmtChange(k, v))}`)
        .join(BTI18N.listSep());
    } else if (e.kind === "created") {
      body = esc(T("timeline.created"));
    } else {
      body = esc(e.payload.text || e.payload.note || "");
    }
    return `<div class="e e-${esc(e.kind)}" id="tl-e-${i}" data-idx="${i}"><time>${esc(e.at.replace("T", " "))} · ${esc(e.actor)}</time>${body}</div>`;
  }).join("");
  const tlMore = collapsed
    ? `<button class="tl-more" onclick="expandTimeline()">${esc(T("timeline.showOlder", {n: nEvents - TL_LIMIT}))}</button>` : "";
  const rail = events.map((e, i) =>
    `<button type="button" class="tlnode${i === 0 ? " on" : ""}" data-i="${i}"
       title="${esc(timelineNodeTitle(e))}" onclick="jumpTimeline(${i})"><span></span></button>`).join("");

  const statusOpts = [d.status, ...nextStatuses(d.status)]
    .filter((v, i, a) => a.indexOf(v) === i);
  const prioOpts = ["", "P0", "P1", "P2", "P3"];

  box.innerHTML = `<button class="xwide${state.detailWide ? " on" : ""}" id="dwide"
    title="${esc(state.detailWide ? T("detail.restoreWidth") : T("detail.widen"))}"
    aria-pressed="${state.detailWide ? "true" : "false"}">↔</button>
  <button class="x" onclick="closeDetail()">×</button>
  <div class="dhead">
    <h2><span class="did">${esc(d.project_name || d.project)}${esc(d.id)}</span>${esc(d.title)}</h2>
    <div class="dmeta">
      <span class="${stCls(d.status)}">${esc(label(d.status))}</span>
      <span class="pmark ${d.priority ? d.priority.toLowerCase() : ""}">${esc(d.priority || T("prio.unset"))}</span>
      <span class="dm own"><i>${esc(T("field.assignee"))}</i>${esc(d.owner || T("detail.unassigned"))}</span>
      <span class="dm upd"><i>${esc(T("field.updated"))}</i>${esc(fmtTime(d.updated_at))}</span>
      <button type="button" class="dmore-btn${state.dinfoOpen ? " on" : ""}" id="dmoreBtn"
        title="${esc(state.dinfoOpen ? T("detail.collapseInfo") : T("detail.moreInfo"))}"
        aria-expanded="${state.dinfoOpen ? "true" : "false"}">▾</button>
    </div>
    <div class="dmore" id="dmore"${state.dinfoOpen ? "" : " hidden"}>
      <span><b>${esc(T("field.type"))}</b>${esc(d.kind)}</span>
      <span><b>${esc(T("field.author"))}</b>${esc(d.author || "—")}</span>
      <span><b>${esc(T("field.editedBy"))}</b>${esc(lastActor(d) || "—")}</span>
      <span><b>${esc(T("field.created"))}</b>${esc(fmtTime(d.created_at))}</span>
      ${d.due ? `<span><b>${esc(T("field.due"))}</b>${esc(d.due)}</span>` : ""}
    </div>
  </div>

  <div class="body">
    <section class="card${state.collapsed.update ? " collapsed" : ""}${
      d.status === "spark" ? " spark-card" : ""}" data-sec="update">
      ${sectionHead("update", T("sec.update"), "")}
      <div class="cb">
        <div class="upgrid">
          <label class="upf"><span class="upk">${esc(T("field.status"))}</span><span class="upv"><select id="upStatus">${statusOpts.map(s =>
            `<option value="${s}"${s === d.status ? " selected" : ""}>${label(s)}</option>`).join("")}</select></span></label>
          <label class="upf"><span class="upk">${esc(T("field.priority"))}</span><span class="upv"><select id="upPrio">${prioOpts.map(p =>
            `<option value="${p}"${p === d.priority ? " selected" : ""}>${esc(p || T("prio.unset"))}</option>`).join("")}</select></span></label>
          <label class="upf"><span class="upk">${esc(T("field.assignTo"))}</span><span class="upv"><span class="owncombo"><input id="upOwner" maxlength="40" autocomplete="off" value="${esc(d.owner || "")}" placeholder="${esc(T("newCard.ownerTip"))}"><button type="button" class="ownbtn" tabindex="-1" title="${esc(T("field.pickMember"))}">▾</button><div class="ownmenu" hidden></div></span></span></label>
          <label class="upf"><span class="upk">${esc(T("field.due"))}</span><span class="upv"><input id="upDue" type="date" value="${esc(d.due || "")}"></span></label>
        </div>
        <div class="typefield">
          <div class="k">${esc(T("field.cardType"))}</div>
          <div id="editTypes" class="typepick">${typeChoices(state.curTypes, d.kind)}</div>
        </div>
        <div class="tagfield">
          <div class="k">${esc(T("field.tags"))} <button type="button" class="mini" id="detailTagAdd" title="${esc(T("tag.new"))}">＋</button></div>
          <div id="detailTags" class="tagpick">${tagChoices(state.curTags, d.tags || [])}</div>
        </div>
        <div class="composer">
          <textarea id="cmtIn" rows="1" placeholder="${esc(T("detail.commentTip"))}"></textarea>
          <div id="pend" class="pend"></div>
          <div class="cact">
            <label class="pick">${T("common.pickFiles")}<input type="file" id="cmtPick" multiple hidden></label>
            <span class="grow"></span>
            <button class="primary" onclick="postComment()">${esc(T("detail.submit"))}</button>
          </div>
        </div>
      </div>
    </section>

    ${splitter("update", "timeline")}

    <section class="card${state.collapsed.timeline ? " collapsed" : ""}" data-sec="timeline">
      ${sectionHead("timeline", T("sec.timeline"), "")}
      <div class="cb tlcb">
        <div id="tlScroll" class="tlscroll">
          <div class="tl">${tlShown || `<div class="e">${esc(T("timeline.noEvents"))}</div>`}</div>
          ${tlMore}
        </div>
        <div class="tlrail" aria-label="${esc(T("timeline.rail"))}">${rail}</div>
      </div>
    </section>

    ${splitter("timeline", "desc")}
      <section class="card main${state.collapsed.desc ? " collapsed" : ""}" data-sec="desc">
        ${sectionHead("desc", T("sec.desc"), desc ? "" : T("detail.descMissing"))}
        <div class="cb">${desc
          ? f("", desc)
          : `<div class="descadd"><textarea id="descIn" rows="7"
               placeholder="${esc(T("detail.descTip"))}"></textarea>
             <div class="cact"><span class="grow"></span>
               <button type="button" class="primary" onclick="saveDescription()">${esc(T("detail.saveDesc"))}</button></div></div>`}</div>
      </section>
  </div>`;

  box.classList.toggle("wide", !!state.detailWide);
  const wideBtn = $("#dwide");
  if (wideBtn) wideBtn.onclick = () => {
    state.detailWide = !state.detailWide;
    box.classList.toggle("wide", state.detailWide);
    wideBtn.classList.toggle("on", state.detailWide);
    wideBtn.title = state.detailWide ? T("detail.restoreWidth") : T("detail.widen");
    wideBtn.setAttribute("aria-pressed", state.detailWide ? "true" : "false");
  };

  const moreBtn = $("#dmoreBtn");
  if (moreBtn) moreBtn.onclick = () => {
    state.dinfoOpen = !state.dinfoOpen;
    const more = $("#dmore");
    if (more) more.hidden = !state.dinfoOpen;
    moreBtn.classList.toggle("on", state.dinfoOpen);
    moreBtn.setAttribute("aria-expanded", state.dinfoOpen ? "true" : "false");
    moreBtn.title = state.dinfoOpen ? T("detail.collapseInfo") : T("detail.moreInfo");
  };

  renderPending();
  enhanceAllSelects(box);
  setupOwnerCombos(box);
  setOwnerMembers(box.querySelector(".owncombo"), state.curMembers);
  box.querySelectorAll(".splitter").forEach(sp =>
    sp.addEventListener("pointerdown", startSplitterDrag));
  refreshSectionChrome();
  const tlScroll = $("#tlScroll");
  if (tlScroll) {
    tlScroll.addEventListener("scroll", updateTimelineRail, { passive: true });
    updateTimelineRail();
  }
  /* 台账 #73：灵感卡选成 Open 时，把优先级/指派/类型/标签这些选项露出来。
     台账 #77（2026-12-15 用户）：转 Open 后指派给空着 → 默认填当前用户自己（可改） */
  const upStatus = $("#upStatus");
  if (upStatus) upStatus.addEventListener("change", () => {
    const sec = box.querySelector('section[data-sec="update"]');
    const sparkOn = upStatus.value === "spark";
    if (sec) sec.classList.toggle("spark-card", sparkOn);
    const oi = $("#upOwner");
    if (!sparkOn && oi && !oi.value.trim() && state.userName) oi.value = state.userName;
  });
  const ta = $("#cmtIn");
  wireAutoGrowComment(ta);            // 台账 #63：一行起、最多 10 行
  ta.addEventListener("paste", onPaste);
  ta.addEventListener("keydown", ev => {
    if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); postComment(); }
  });
  box.querySelectorAll("#editTypes .typechip").forEach(b => b.onclick = () => {
    state.editKind = b.dataset.type;
    box.querySelectorAll("#editTypes .typechip").forEach(x =>
      x.classList.toggle("on", x === b));
  });
  const tagAdd = $("#detailTagAdd");
  if (tagAdd) tagAdd.onclick = () =>
    createTagInline(state.cur.project, (n) => refreshDetailTags(n));
  const cmtPick = $("#cmtPick");
  if (cmtPick) {
    cmtPick.addEventListener("change", ev => addFiles([...ev.target.files]));
    cmtPick.addEventListener("click", ev => {
      if (nativePickFiles(state.pending)) ev.preventDefault();
    });
  }
  box.querySelectorAll(".att[data-img]").forEach(a => a.onclick = ev => {
    ev.preventDefault();
    /* 台账 #64：同一张卡片里的所有图片连成一串，看图时左右键翻上一张/下一张 */
    const all = [...document.querySelectorAll("#detail .att[data-img]")]
      .map(x => ({url: x.dataset.img, name: x.dataset.name}));
    viewImage(a.dataset.img, a.dataset.name, all);
  });
  box.querySelectorAll(".att-file[data-att-id]").forEach(a => a.onclick = ev => {
    ev.preventDefault();
    ev.stopPropagation();
    revealAttachment(a.dataset.attProject, a.dataset.attId);
  });
  box.querySelectorAll("[data-att-id]").forEach(a => a.oncontextmenu = ev => {
    ev.preventDefault();
    ev.stopPropagation();
    openAttMenu(ev, a);
  });
  ["dragover", "drop"].forEach(t => ta.addEventListener(t, onDrop));
}

/* 字段名走三语键表（台账 #85）：时间线里「改了什么」= 字段名 + 旧值 → 新值 */
const FIELD_LABEL_KEYS = {
  status: "field.status", priority: "field.priority", owner: "field.assignee", due: "field.due",
  kind: "field.cardType", tags: "field.tags", title: "field.title", description: "field.description",
};
function fieldLabel(k) { return FIELD_LABEL_KEYS[k] ? T(FIELD_LABEL_KEYS[k]) : k; }
function fmtChange(k, v) {
  if (v === null || v === undefined || v === "") return "—";
  if (k === "status") return label(v);
  if (Array.isArray(v)) return v.length ? v.join(BTI18N.listSep()) : "—";
  return String(v);
}
function renderChanges(changes) {
  const items = Object.entries(changes || {}).map(([k, pair]) => {
    const [a, b] = Array.isArray(pair) ? pair : [null, pair];
    return `<span>${fieldLabel(k)} <b>${esc(fmtChange(k, a))}</b> → <b>${esc(fmtChange(k, b))}</b></span>`;
  });
  return items.length ? `<div class="chg">${items.join("")}</div>` : "";
}

/* 台账 #35（2026-12-06 用户定）：支持一小撮 markdown——先 esc 再做语法替换，绝不放行原始 HTML。
   支持：行首 #/##/### 标题、**粗体**、*斜体*、`行内代码`、行首 "- " 列表。 */
function mdRender(src) {
  let t = esc(src || "");
  t = t.replace(/^### (.*)$/gm, '<div class="mdh mdh3">$1</div>');
  t = t.replace(/^## (.*)$/gm, '<div class="mdh mdh2">$1</div>');
  t = t.replace(/^# (.*)$/gm, '<div class="mdh mdh1">$1</div>');
  t = t.replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>");
  t = t.replace(/\*([^*\n]+)\*/g, "<i>$1</i>");
  t = t.replace(/`([^`\n]+)`/g, '<code class="mdcode">$1</code>');
  t = t.replace(/^[-•] (.*)$/gm, '<div class="mdli">• $1</div>');
  return t;
}

function renderComment(p, project) {
  const text = mdRender(p.text || "").replace(/\n/g, "<br>");
  const atts = (p.attachments || []).map(a => a.is_image
    ? `<button type="button" class="att" data-img="${esc(a.url)}" data-name="${esc(a.name)}"
         data-att-project="${esc(project || "")}" data-att-id="${esc(a.id)}" data-att-url="${esc(a.url)}"
         title="${esc(a.name)} · ${esc(T("att.imageTip"))}">
         <img class="att-img" src="${a.url}" alt="${esc(a.name)}" loading="lazy" decoding="async"></button>`
    : `<button type="button" class="att-file" data-att-project="${esc(project || "")}"
         data-att-id="${esc(a.id)}" data-att-url="${esc(a.url)}"
         title="${esc(T("att.fileTip"))}">📎 ${esc(a.name)} · ${fmtSize(a.size)}</button>`).join("");
  return `${text ? `<div class="cmt-text">${text}</div>` : ""}${atts ? `<div class="att-wrap">${atts}</div>` : ""}`;
}

function expandTimeline() { state.tlAll = true; renderDetail(); }

/* 时间线右侧目录：点击节点跳到对应更新；滚动时高亮当前条目 */
function updateTimelineRail() {
  const sc = $("#tlScroll");
  if (!sc) return;
  const nodes = [...document.querySelectorAll("#detail .tlnode")];
  const entries = [...sc.querySelectorAll(".e[data-idx]")];
  if (!nodes.length || !entries.length) return;
  const top = sc.getBoundingClientRect().top + 10;
  let active = 0;
  entries.forEach(el => {
    if (el.getBoundingClientRect().top <= top) active = Number(el.dataset.idx);
  });
  nodes.forEach(n => n.classList.toggle("on", Number(n.dataset.i) === active));
}

function jumpTimeline(i) {
  let el = document.getElementById("tl-e-" + i);
  if (!el) {
    if (!state.tlAll) {                 // 节点属于还没展开的更早条目
      state.tlAll = true;
      renderDetail();
      setTimeout(() => jumpTimeline(i), 60);
    }
    return;
  }
  const sc = $("#tlScroll");
  if (!sc) return;
  const y = el.getBoundingClientRect().top - sc.getBoundingClientRect().top + sc.scrollTop - 6;
  sc.scrollTo({ top: Math.max(0, y), behavior: "smooth" });
  setTimeout(updateTimelineRail, 320);
}

/* ---------- 板块折叠 / 最大化 / 拖动改高度 ---------- */
function clearResizeStyles() {
  document.querySelectorAll("#detail .card").forEach(c => { c.style.flex = ""; });
}

function refreshSplitters() {
  document.querySelectorAll("#detail .splitter").forEach(sp => {
    const a = document.querySelector(`#detail .card[data-sec="${sp.dataset.above}"]`);
    const b = document.querySelector(`#detail .card[data-sec="${sp.dataset.below}"]`);
    sp.hidden = !(a && b && !a.classList.contains("collapsed") && !b.classList.contains("collapsed"));
  });
}

function refreshSectionChrome() {
  document.querySelectorAll("#detail .card[data-sec]").forEach(card => {
    const sec = card.dataset.sec;
    const col = card.classList.contains("collapsed");
    const fb = card.querySelector(".foldbtn");
    if (fb) fb.title = col ? T("section.expand") : T("section.collapse");
    const mb = card.querySelector(".maxbtn");
    if (mb) {
      const max = state.maxSec === sec;
      mb.classList.toggle("on", max);
      mb.title = max ? T("section.restore") : T("section.maximize");
      mb.setAttribute("aria-pressed", max ? "true" : "false");
    }
  });
  refreshSplitters();
}

function toggleSection(sec) {
  const card = document.querySelector(`#detail .card[data-sec="${sec}"]`);
  if (!card) return;
  clearResizeStyles();
  card.classList.toggle("collapsed");
  state.collapsed[sec] = card.classList.contains("collapsed");
  state.maxSec = null;                     // 手动折叠/展开 → 退出最大化态
  refreshSectionChrome();
}

function toggleMaximize(sec) {
  const cards = [...document.querySelectorAll("#detail .card[data-sec]")];
  if (!cards.length) return;
  clearResizeStyles();
  if (state.maxSec === sec) {              // 再点一次 = 还原之前的展开状态
    const prev = state.preMax || {};
    cards.forEach(card => {
      const k = card.dataset.sec;
      const col = Object.prototype.hasOwnProperty.call(prev, k) ? !!prev[k] : false;
      card.classList.toggle("collapsed", col);
      state.collapsed[k] = col;
    });
    state.maxSec = null;
  } else {                                 // 只展开当前块，其余收成标题条
    state.preMax = { ...state.collapsed };
    cards.forEach(card => {
      const k = card.dataset.sec;
      const on = k === sec;
      card.classList.toggle("collapsed", !on);
      state.collapsed[k] = !on;
    });
    state.maxSec = sec;
  }
  refreshSectionChrome();
}

function startSplitterDrag(ev) {
  if (ev.button !== 0) return;
  const sp = ev.currentTarget;
  const a = document.querySelector(`#detail .card[data-sec="${sp.dataset.above}"]`);
  const b = document.querySelector(`#detail .card[data-sec="${sp.dataset.below}"]`);
  if (!a || !b || a.classList.contains("collapsed") || b.classList.contains("collapsed")) return;
  clearResizeStyles();
  const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
  a.style.flex = `0 0 ${ra.height}px`;
  b.style.flex = `0 0 ${rb.height}px`;
  sp._drag = {y: ev.clientY, ha: ra.height, hb: rb.height, a, b};
  sp.classList.add("_drag");
  try { sp.setPointerCapture(ev.pointerId); } catch (e) { /* 老 WebView 不支持下也能拖 */ }
  document.body.classList.add("row-resizing");
  ev.preventDefault();
}

function moveSplitter(ev) {
  const sp = document.querySelector("#detail .splitter._drag");
  if (!sp || !sp._drag) return;
  const d = sp._drag;
  const total = d.ha + d.hb;
  const ha = Math.max(56, Math.min(total - 56, d.ha + (ev.clientY - d.y)));
  const hb = total - ha;
  d.a.style.flex = `0 0 ${ha}px`;
  d.b.style.flex = `0 0 ${hb}px`;
}

function endSplitterDrag() {
  const sp = document.querySelector("#detail .splitter._drag");
  if (!sp) return;
  sp.classList.remove("_drag");
  sp._drag = null;
  document.body.classList.remove("row-resizing");
}

/* 合法去向以 core 为准（/api/meta 的 transitions），这里不再写一套 */
function nextStatuses(s) {
  const t = state.meta?.transitions || {};
  return t[s] || [];
}

function closeDetail() {
  $("#detail").hidden = true;
  document.querySelector(".wrap").classList.remove("withDetail");
  state.cur = null;
  state.pending = [];
  renderRows();
}

/* ---------- 更新（文字 + 附件）；建卡（#7）复用同一套 pending 逻辑 ---------- */
function addFiles(files, list) {
  const arr = [...(files || [])];
  if (!arr.length) return;
  const target = list || state.pending;
  Promise.all(arr.map(f => fileToPending(f, target))).then(() => renderAllPending());
}

/* 台账 #45：桌面壳用 pywebview 的多选文件框（能记住上次目录）；
   它返回 base64，这里还原成 File 再走 addFiles 同一套 pending。 */
function filesFromData(items) {
  return (items || []).map(it => {
    const bin = atob(it.data || "");
    const arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return new File([arr], it.name || T("att.defaultName"), {type: it.mime || ""});
  });
}

function nativePickFiles(list) {
  const a = window.pywebview && window.pywebview.api;
  if (!a || !a.pick_files) return false;
  a.pick_files().then(items => {
    if (items && items.length) addFiles(filesFromData(items), list);
  }).catch(() => {});
  return true;
}

/* 台账 #60 二轮（2026-12-09 用户：粘贴的图片都叫 image.png，没法区分）：
   同一条更新里附件名要唯一，[文件名] 标记才对得上唯一一个附件。
   规则与后端 core/items/attachments.py 一致：后来的同名文件在扩展名前加 -2、-3…
   （比较不分大小写；序号取还没被占用的最小值）。 */
function uniqName(name, list) {
  const used = new Set((list || []).map(f => String(f.name || "").toLowerCase()));
  if (!used.has(name.toLowerCase())) return name;
  const i = name.lastIndexOf(".");
  const stem = i > 0 ? name.slice(0, i) : name;
  const ext = i > 0 ? name.slice(i) : "";
  for (let n = 2; ; n++) {
    const cand = stem + "-" + n + ext;
    if (!used.has(cand.toLowerCase())) return cand;
  }
}

function fileToPending(file, list) {
  const target = list || state.pending;
  return new Promise(res => {
    const fr = new FileReader();
    fr.onload = () => {
      const dataUrl = String(fr.result || "");
      const b64 = dataUrl.includes(",") ? dataUrl.split(",")[1] : dataUrl;
      const stamp = new Date().toISOString().replace(/[-:T.]/g, "").slice(0, 14);
      target.push({
        name: uniqName(file.name || ("paste-" + stamp + ".png"), target),
        mime: file.type || "",
        size: file.size || 0,
        b64, dataUrl,
        isImage: /^image\//.test(file.type || ""),
      });
      res();
    };
    fr.readAsDataURL(file);
  });
}

function onPaste(ev, list) {
  const items = [...((ev.clipboardData && ev.clipboardData.items) || [])];
  const files = items.filter(it => it.kind === "file").map(it => it.getAsFile()).filter(Boolean);
  if (files.length) {
    ev.preventDefault();
    addFiles(files, list);
  }
}

function onDrop(ev, list) {
  const files = [...((ev.dataTransfer && ev.dataTransfer.files) || [])];
  if (!files.length) return;
  ev.preventDefault();
  addFiles(files, list);
}

/* 台账 #60（2026-12-09 用户）：在文本区光标处插入附件指引标记。
   标记 = [文件名]：尽量精简，且与附件名一一对应（上传后附件就叫这个名字），
   写卡的人 / AI agent 都能直接对上。附件名在一条更新内唯一（见 uniqName），
   所以标记也唯一。 */
/* 台账 #63（2026-12-09 用户）：更新框自适应高度。
   · 默认只占一行；文字到第二行 / Enter 换行 → 长到两行，最多 10 行；
   · 超过 10 行不再长高，框里自己滚（右下角拉伸点还在，常驻）；
   · 拖过右下角之后，这次详情里就不再自动改高度（重开详情恢复「一行起、最多 10 行」）。
   限制按「一次详情渲染」算：textarea 每次 renderDetail 都是新 DOM，天然会复位。 */
function wireAutoGrowComment(ta) {
  if (!ta) return;
  const cs = getComputedStyle(ta);
  const lh = parseFloat(cs.lineHeight) || 20;
  const padV = (parseFloat(cs.paddingTop) || 0) + (parseFloat(cs.paddingBottom) || 0);
  const bord = (parseFloat(cs.borderTopWidth) || 0) + (parseFloat(cs.borderBottomWidth) || 0);
  const oneRow = Math.ceil(lh + padV + bord);
  const tenRows = Math.ceil(lh * 10 + padV + bord);
  const composer = ta.closest(".composer");
  const cact = composer && composer.querySelector(".cact");
  const card = ta.closest(".card");
  const cb = card && card.querySelector(".cb");              // 更新卡自己的滚动区
  ta.dataset.autoH = String(oneRow);
  /* 台账 #67（2026-12-11 用户）：更新卡不是无限高，框长到把「记下更新」顶出可视区，
     打字时浏览器还要追光标，整块内容上下跳。两件事：
       ① 框的长高上限按**更新卡可视高度**算：上方内容 + 框 + 操作行都要放得下，
          放不下时框内自己滚（仍保证 1~10 行之间）；
       ② 每次输入后把操作行（选文件 / 记下更新）滚进可视区——打完字就能直接点。 */
  function maxByCard() {
    if (!cb || !cact) return tenRows;
    const cbs = getComputedStyle(cb);
    const inner = cb.clientHeight - (parseFloat(cbs.paddingTop) || 0)
      - (parseFloat(cbs.paddingBottom) || 0);
    const cr = cb.getBoundingClientRect();
    const tr = ta.getBoundingClientRect();
    const above = tr.top - cr.top + cb.scrollTop;            // 框顶在滚动内容里的位置
    const actH = cact.offsetHeight + (parseFloat(getComputedStyle(cact).marginTop) || 0);
    return Math.max(oneRow, inner - above - actH - 4);
  }
  function fit() {
    if (ta.dataset.manual === "1") return;   // 手动拖过：本次详情内不再改高度
    ta.style.height = "auto";                // 先松开量内容，再夹到 1~10 行
    const cap = Math.min(tenRows, maxByCard());
    const want = Math.max(oneRow, Math.min(cap, ta.scrollHeight + bord));
    ta.style.height = want + "px";
    ta.dataset.autoH = String(want);
  }
  function showActions() {
    if (!cb || !cact) return;
    const cr = cb.getBoundingClientRect();
    const ar = cact.getBoundingClientRect();
    const pad = 6;
    if (ar.bottom > cr.bottom - pad) {
      cb.scrollTop += ar.bottom - (cr.bottom - pad);          // 只往下补到刚好露出
    } else if (ar.top < cr.top + pad) {
      cb.scrollTop -= (cr.top + pad) - ar.top;
    }
  }
  ta.style.height = "";
  fit();
  showActions();
  ta.addEventListener("input", () => { fit(); showActions(); });
  // 原生拉伸点在右下角：按下在角上、松手时高度离开了自动值 → 视为手动，本次详情不再自动改
  ta.addEventListener("mousedown", ev => {
    const r = ta.getBoundingClientRect();
    ta._grip = ev.clientX > r.right - 20 && ev.clientY > r.bottom - 20;
  });
  ta.addEventListener("mouseup", () => {
    if (ta._grip && String(Math.round(ta.getBoundingClientRect().height)) !== ta.dataset.autoH) {
      ta.dataset.manual = "1";
    }
    ta._grip = false;
  });
}

function insertAtCursor(ta, text) {
  if (!ta) return false;
  const start = ta.selectionStart != null ? ta.selectionStart : ta.value.length;
  const end = ta.selectionEnd != null ? ta.selectionEnd : ta.value.length;
  ta.value = ta.value.slice(0, start) + text + ta.value.slice(end);
  ta.selectionStart = ta.selectionEnd = start + text.length;
  ta.focus();
  return true;
}

function renderPendingInto(box, list) {
  if (!box) return;
  box.innerHTML = (list || []).map((f, i) => `<span class="pf" title="${esc(f.name)}">
      ${f.isImage ? `<img class="pv" data-i="${i}" src="${f.dataUrl}" alt="" title="${esc(T("att.clickZoom"))}">` : "📎"}
      <span class="pn">${esc(f.name)}</span><span class="ps">${fmtSize(f.size)}</span>
      <button class="px" onclick="dropPending('${box.id}',${i})">×</button></span>`).join("");
  /* 台账 #50：还没提交的图片也能点开放大（复用详情的查看器）；#64 左右翻同组图片 */
  const pics = (list || []).filter(f => f.isImage).map(f => ({url: f.dataUrl, name: f.name}));
  box.querySelectorAll("img.pv").forEach(img => img.onclick = () => {
    const f = (list || [])[Number(img.dataset.i)];
    if (f) viewImage(f.dataUrl, f.name, pics);
  });
  /* 台账 #60：右击某个待传文件 → 在文本区光标处插 [文件名] 指引 */
  const ta = box.id === "pend"
    ? document.querySelector("#cmtIn")
    : document.querySelector('#form textarea[name="description"]');
  box.querySelectorAll(".pf").forEach((el, i) => {
    el.addEventListener("contextmenu", ev => {
      ev.preventDefault();
      const f = (list || [])[i];
      if (!f) return;
      insertAtCursor(ta, "[" + f.name + "]");
    });
  });
}

function renderAllPending() {
  renderPendingInto($("#pend"), state.pending);
  renderPendingInto($("#newPend"), state.newPending);
}

function renderPending() { renderAllPending(); }

function dropPending(boxId, i) {
  const list = boxId === "newPend" ? state.newPending : state.pending;
  list.splice(i, 1);
  renderAllPending();
}

async function saveDescription() {
  /* 台账 BugTavern #26：详情里描述模块始终显示，空描述就地补写（写进 description 字段） */
  const d = state.cur;
  const ta = $("#descIn");
  const text = (ta ? ta.value : "").trim();
  if (!text) return toast(T("detail.descEmpty"), true);
  try {
    await api("/api/item/update", { id: d.id, project: d.project, description: text });
  } catch (e) {
    toast(e.message, true);
    return;
  }
  toast(T("detail.descSaved"));
  await loadBoard();
  try {
    await openDetail(d.id, d.project);
  } catch (e) { console.error("刷新详情失败", e); }
}

async function postComment() {
  const d = state.cur;
  const text = $("#cmtIn").value.trim();
  const status = $("#upStatus").value;
  const priority = $("#upPrio").value;
  const owner = $("#upOwner").value.trim();
  const due = $("#upDue").value;
  const kind = state.editKind || d.kind;
  const tags = checkedNames($("#detailTags"));
  const changes = {};
  if (status !== d.status) changes.status = status;
  if (priority !== d.priority) changes.priority = priority;
  if (owner !== (d.owner || "")) changes.owner = owner;
  if (due !== (d.due || "")) changes.due = due;
  if (kind !== d.kind) changes.kind = kind;
  if (!sameList(tags, d.tags || [])) changes.tags = tags;
  /* 台账 #77（2026-12-15 用户）：除 Spark 灵感卡外，每张卡都要有指派对象 ——
     不能把指派给清空；Spark 转成正式卡片前要先指派给谁（旧库里本来就空着的卡不拦） */
  if (status !== "spark" && d.status !== "spark" && !owner && (d.owner || "")) {
    return toast(T("detail.ownerRequired"), true);
  }
  if (status !== "spark" && d.status === "spark" && !owner) {
    const oi = $("#upOwner");
    if (oi) oi.focus();
    return toast(T("detail.assignFirst"), true);
  }
  if (!text && !state.pending.length && !Object.keys(changes).length) {
    return toast(T("detail.noChanges"), true);
  }
  const files = state.pending.map(f => ({ name: f.name, mime: f.mime, data: f.b64 }));
  const id = d.id, project = d.project;
  try {
    await api("/api/item/comment", { id, project, text, files, changes });
  } catch (e) {
    toast(e.message, true);
    return;
  }
  state.pending = [];
  toast(T("detail.updateSaved"));
  await loadBoard();
  /* 台账 #59（2026-12-08 用户）：记下更新后不再停在卡片详情，
     回到列表（与新建卡片后的行为一致）。
     台账 #53 三轮：工作台开着就立即重算——转派/关闭的卡片当场化身小虫飞走，
     不用等刷新键。 */
  try { closeDetail(); } catch (e) { /* 详情没开也不影响 */ }
  if (state.view === "mine") {
    try { await loadMine(); } catch (e) { /* 刷新失败不影响已保存 */ }
  }
  refreshMineCount();                 // 台账 #62：转派 / 关闭会改变「我的未处理卡数」
}

/* ---------- 周报 ---------- */
function weekQuery(project) {
  return project ? "?project=" + encodeURIComponent(project) : "";
}

async function loadWeek() {
  const r = await api("/api/week" + weekQuery(state.project));
  const k = r.kpi;
  // 一行条目：编号（等宽）+ 优先级细色条 + 状态 + 标题 + 指派给，与台账同一套视觉语言
  const line = i => `<div class="wk-row${i.status === "closed" ? " wk-closed" : ""}">
      <span class="iid">${esc(i.id)}</span>
      <span class="pmark ${i.priority ? i.priority.toLowerCase() : ""}">${esc(i.priority || T("prio.unset"))}</span>
      <span class="${stCls(i.status)}">${esc(label(i.status))}</span>
      <span class="t" title="${esc(i.title)}"><span class="proj">${esc(pName(i.project))}</span>${esc(i.title)}</span>
      <span class="own">${esc(i.owner || T("detail.unassigned"))}</span>
    </div>`;
  // 分区标题后面挂上对应状态名，避免「受阻 / Blocked」这种中英各说各的
  const sec = (t, arr, note) => arr.length
    ? `<section class="card"><div class="ct">${esc(t)}${note ? `<span class="sttag">${esc(note)}</span>` : ""}<span class="hint">${arr.length}</span></div>
         <div class="cb tight">${arr.map(line).join("")}</div></section>`
    : "";
  const dist = (t, pairs, empty) => `<section class="card"><div class="ct">${esc(t)}</div>
      <div class="cb tight"><div class="kv wide">${
        pairs.length ? pairs.map(([n, c]) => `<span>${esc(n)} <b>${c}</b></span>`).join("") : `<span>${esc(empty)}</span>`
      }</div></div></section>`;
  const stats = [
    [T("week.new"), k.new], [T("week.closed"), k.closed], [T("week.open"), k.open],
    [T("week.blocked"), k.blocked], [T("week.overdue"), k.overdue], [T("week.reopened"), k.reopened],
  ];
  $("#weekBox").innerHTML = `
    <div class="wk-head">
      <h2>${esc(T("tab.week"))} <span class="range">${esc(r.start)} ~ ${esc(r.end)}</span></h2>
      <div class="wk-sub">${esc(state.project ? pName(state.project) : T("repo.all"))}</div>
    </div>
    <div class="wk-stats">${stats.map(([n, v]) =>
      `<span class="wk-stat${v ? "" : " zero"}"><b>${v}</b>${esc(n)}</span>`).join("")}</div>
    ${sec(T("week.new"), r.new)}${sec(T("week.closedSection"), r.closed, "Closed")}
    ${sec(T("week.blocked"), r.blocked, "Blocked")}${sec(T("week.overdue"), r.overdue, T("week.overdueNote"))}
    ${sec(T("week.open"), r.open.slice(0, 30), "Open + In Progress")}
    ${dist(T("week.byRepo"), r.by_project.map(([p, n]) => [pName(p), n]), "—")}
    ${dist(T("week.byAssignee"), r.by_owner || [], "—")}`;
}

/* 侧栏状态计数按当前仓库刷新（顶部页签复位筛选后同步「全部状态」高亮）。 */
async function refreshStatusCounts() {
  try {
    state.counts = await api("/api/stats" + (state.project
      ? "?project=" + encodeURIComponent(state.project) : ""));
  } catch (e) { return; }
  renderStatuses();
}

/* ---------- 设置页（钉在侧栏左下角，参照同类桌面应用：分组 + 左名右控件） ---------- */
function switchView(view, opts = {}) {
  /* 台账 #80：点顶部页签（台账 / 工作台 / 周报）切换时，筛选复位为全部仓库、全部状态 */
  if (opts.resetFilters) {
    resetFilterState(state);
    const q = $("#q");
    if (q) q.value = "";
    const qc = $("#qClear");
    if (qc) qc.hidden = true;
    resetListScroll();
    loadProjects();
    loadTags();
    refreshStatusCounts();
  }
  state.view = view;
  document.querySelectorAll(".tabs button").forEach(b =>
    b.classList.toggle("on", b.dataset.view === view));
  $("#settingsBtn").classList.toggle("on", view === "settings");
  $("#boardView").hidden = view !== "board";
  $("#mineView").hidden = view !== "mine";
  $("#weekView").hidden = view !== "week";
  $("#settingsView").hidden = view !== "settings";
  if (view === "settings") {
    closeDetail();
    renderSettings().catch(e => toast(T("load.settingsFailed", {msg: e.message}), true));
  } else if (view === "mine") {
    // 台账 #68：从别的页面切进来只换列表，不给「在别处处理掉的卡」放谢幕动画
    loadMine(false).catch(e => toast(T("load.mineFailed", {msg: e.message}), true));
  } else if (view === "week") {
    loadWeek().catch(e => toast(T("load.weekFailed", {msg: e.message}), true));
  } else {
    loadBoard();
  }
}

/* 从设置页点仓库 / 标签 / 状态时回到台账；loadBoard 由调用方继续跑 */
function leaveSettings() {
  if (state.view !== "settings") return;
  state.view = "board";
  $("#settingsView").hidden = true;
  $("#boardView").hidden = false;
  $("#mineView").hidden = true;
  $("#weekView").hidden = true;
  $("#settingsBtn").classList.remove("on");
  document.querySelectorAll(".tabs button").forEach(b =>
    b.classList.toggle("on", b.dataset.view === "board"));
}

async function renderSettings() {
  let h = {};
  try { h = await api("/api/health"); } catch (e) { /* 健康接口拿不到也要显示静态项 */ }
  await loadSettings();
  /* 台账 #85：别处（浏览器面板等）改过语言 → 打开设置页时跟着换，不用等重开 */
  if (state.locale !== BTI18N.getLocale()) applyLanguage(state.locale);
  state.health = h;
  $("#userName").value = state.userName;
  try {
    const s = await api("/api/settings");
    state.ledgerDefault = s.ledger_default || "";
    state.ledgerCustom = !!(s.ledger_template || "").trim();
    state.ledgerTitleKey = state.ledgerCustom ? "ledger.titleCustom" : "ledger.titleDefault";
    $("#ledgerTpl").value = s.ledger_template || state.ledgerDefault;   // #23 默认模板也显示出来
  } catch (e) { /* 模板读不到不影响其它设置 */ }
  refreshSettingsTexts();
  await renderSettingsUsers();                // 台账 #84：全局用户池（我的用户名下面那条）
  await refreshIntegration();                 // 台账 #86 续：登录自启状态 / 桌面快捷方式检查
}

/* 台账 #85：设置页上跟着语言变的文字都集中在这里 —— 切语言时只重算这些，
   不碰输入框里的内容（用户名、注入模板、自动刷新秒数都可能是用户还没保存的输入）。 */
function refreshSettingsTexts() {
  const h = state.health || {};
  const tpl = $("#tplTitle");
  if (tpl) tpl.textContent = T(state.ledgerTitleKey);
  const p = state.projects.find(x => x.code === state.project);
  $("#setDataDir").textContent = h.data_dir || "—";
  $("#setProjectDb").textContent = p ? (p.db || "—") : T("settings.noRepo");
  $("#setProjCount").textContent = h.projects ?? state.projects.length;
  $("#setVersion").textContent = h.version || state.meta?.version || "—";
  $("#setOrigin").textContent = location.origin;
  const desktop = !!(window.pywebview && window.pywebview.api);
  $("#setMode").textContent = desktop ? T("settings.modeDesktop") : T("settings.modeBrowser");
  $("#quitRow").hidden = !desktop;
  $("#openDataDir").disabled = !desktop;
  const sel = $("#userLocale");
  // 飞行中下拉显示最后一次选择；落定后显示已确认的语言
  if (sel) { sel.value = state.localeSave.busy ? state.localeSave.want : state.locale; syncPicker(sel); }
}

/* 台账 #85：设置页「界面语言」下拉 —— 选中即保存（POST /api/settings 只带 locale，不碰用户名）；
   存上了再换界面（applyLanguage），存不上就退回已确认的语言并提示。
   台账 #85/Codex 复核：连续快速切换时必须保住最后意图，旧完成不能覆盖新选择 ——
   · 同一时刻只有一个 POST 在飞；飞行期间的选择只更新 state.localeSave.want（合并中间选择），
     当前响应回来后接着送最新的 want；旧请求完成时若 want 已变就不套旧结果；
   · 选回已落盘的值（want === confirmed）不能因为「等于旧 state.locale」被丢掉：
     记住这次意图，飞行中的请求若把服务端改成别的，回来后会再发一次存回 confirmed；
   · 保存失败时用 GET /api/settings 对一下服务端实际值（响应丢了也可能已经落盘）：
     实际值 == 目标语言 → 当成功；否则退回实际值 + 提示；GET 也失败（落盘不明）→
     退回上次确认值 + 明确提示（lang.saveUnknown）。 */
async function onLocaleChange() {
  const sel = $("#userLocale");
  const want = BTI18N.canon(sel.value);
  const ls = state.localeSave;
  ls.want = want;
  if (ls.busy) return;                       // 飞行中的循环会接着处理最新的 want
  if (want === ls.confirmed) {               // 选回已确认的语言：不用发请求
    if (sel.value !== ls.confirmed) { sel.value = ls.confirmed; syncPicker(sel); }
    if (state.locale !== ls.confirmed) applyLanguage(ls.confirmed);
    return;
  }
  ls.busy = true;
  try {
    while (ls.want !== ls.confirmed) {
      const target = ls.want;
      let saved = null;
      let errMsg = "";
      let syncInfo = null;
      try {
        const s = await api("/api/settings", {locale: target});
        saved = BTI18N.canon((s && s.locale) || target);
        if (s && s.locale_sync) syncInfo = s.locale_sync;
      } catch (e) {
        errMsg = (e && e.message) ? e.message : String(e);
      }
      if (saved === null) {
        /* 保存请求失败：响应可能丢在落盘之后 —— 读一次设置，以服务端实际值为准 */
        let actual = null;
        try { actual = BTI18N.canon((await api("/api/settings")).locale || ""); }
        catch (e2) { actual = null; }
        if (actual === null) {
          // 连读都读不到：退回上次确认的落盘值，明确提示
          if (ls.want === target) ls.want = ls.confirmed;
          if (ls.want === ls.confirmed) {
            if (sel.value !== ls.confirmed) { sel.value = ls.confirmed; syncPicker(sel); }
            if (state.locale !== ls.confirmed) applyLanguage(ls.confirmed);
            toast(T("lang.saveUnknown", {msg: errMsg}), true);
            return;
          }
          continue;                            // 期间又有新选择 → 接着送最新
        }
        ls.confirmed = actual;
        if (actual === target) {               // 响应丢了，但服务端其实存上了
          if (ls.want === target) {
            if (sel.value !== actual) { sel.value = actual; syncPicker(sel); }
            applyLanguage(actual);
            // 保存响应丢了 → 重新问一次同步结果（幂等：只处理可确认的默认块）
            try { maybeShowAgentsSync(await api("/api/agents/sync_locale", {})); } catch (e3) { /* 忽略 */ }
            return;
          }
          continue;
        }
        if (ls.want === target) ls.want = actual;   // 失败：退回实际落盘值
        if (ls.want === ls.confirmed) {
          if (sel.value !== actual) { sel.value = actual; syncPicker(sel); }
          if (state.locale !== actual) applyLanguage(actual);
          toast(T("lang.saveFailed", {msg: errMsg}), true);
          return;
        }
        continue;                              // 期间又有新选择 → 接着送最新
      }
      ls.confirmed = saved;
      if (ls.want !== target) continue;        // 有更新的选择：不套旧结果
      if (saved !== target) ls.want = saved;   // 服务端规范化后的值
      if (sel.value !== saved) { sel.value = saved; syncPicker(sel); }
      applyLanguage(saved);
      maybeShowAgentsSync(syncInfo);
      return;
    }
    // 要的就是已落盘的值：确保下拉 / 界面跟上 confirmed
    if (sel.value !== ls.confirmed) { sel.value = ls.confirmed; syncPicker(sel); }
    if (state.locale !== ls.confirmed) applyLanguage(ls.confirmed);
  } finally {
    ls.busy = false;
  }
}

/* 台账 #85：换界面语言（不重载页面）—— 已选仓库 / 状态 / 标签 / 搜索、所在视图、设置页里还没保存的输入、
   可折叠块的展开状态都留着；只把文字按新语言重画一遍，并记住到 localStorage（只为下次开机先摆对方向）。
   桌面壳（窗口标题 / 托盘菜单）经 pywebview.api.set_locale 同步换。 */
function applyLanguage(locale) {
  state.locale = BTI18N.setLocale(locale);
  const sel = $("#userLocale");                 // 失败退回 / 切语言：下拉也跟着当前语言（不在设置页时也同步）
  if (sel && sel.value !== state.locale) { sel.value = state.locale; syncPicker(sel); }
  BTI18N.remember();
  BTI18N.apply(document);
  BTI18N.clearPending();
  renderCodeBar(state.codeBarKind || "");
  loadProjects();                 // 侧栏仓库清单（全部仓库 / 齿轮提示）
  renderTags();                   // 标签条（全部标签 / 删除提示）
  renderRows();                   // 台账列表 + 空态 + 底部计数
  renderStatuses();               // 侧栏状态（全部）
  renderFilterBar();              // 筛选摘要
  if (state.view === "mine") { renderMine(false); renderMineBar(); }
  else if (state.view === "week") loadWeek().catch(() => {});
  else if (state.view === "settings") {
    refreshSettingsTexts();
    renderSettingsUsers().catch(() => {});
    refreshLedgerDefaultForLocale();       // 默认模板跟语言换；手写模板 / 已改草稿不动
    if (!$("#agentsSyncDlg").hidden) renderAgentsSyncList();
    refreshIntegration().catch(() => {});
  }
  if (!$("#promptdlg").hidden) renderMemberPrompt();     // 提示词小窗开着也跟着换
  if (state.setting) refreshSettingAgentsPreview().catch(() => {});
  if (state.cur) {                // 详情通常已关（切到设置页会关详情）；留着也按新语言重画、草稿不丢
    const draft = captureDetailDraft();
    renderDetail();
    restoreDetailDraft(draft);
  }
  const a = window.pywebview && window.pywebview.api;
  if (a && a.set_locale) {
    try { Promise.resolve(a.set_locale(state.locale)).catch(() => {}); } catch (e) { /* 老壳没有 */ }
  }
}

/* 重画详情前把没提交的草稿收起来，画完放回去（台账 #85：切语言不丢输入） */
function captureDetailDraft() {
  const val = id => { const el = document.getElementById(id); return el ? el.value : undefined; };
  const box = document.getElementById("detailTags");
  return {
    comment: val("cmtIn"), status: val("upStatus"), priority: val("upPrio"),
    owner: val("upOwner"), due: val("upDue"), editKind: state.editKind,
    tags: box ? [...box.querySelectorAll("input:checked")].map(x => x.value) : null,
  };
}

function restoreDetailDraft(d) {
  if (!d) return;
  const ta = $("#cmtIn");
  if (ta && typeof d.comment === "string" && d.comment) {
    ta.value = d.comment;
    ta.dispatchEvent(new Event("input"));
  }
  const setSel = (id, v) => {
    const el = document.getElementById(id);
    if (el && v !== undefined && [...el.options].some(o => o.value === v)) {
      el.value = v;
      syncPicker(el);
    }
  };
  setSel("upStatus", d.status);
  setSel("upPrio", d.priority);
  const oi = $("#upOwner");
  if (oi && typeof d.owner === "string") oi.value = d.owner;
  const due = $("#upDue");
  if (due && typeof d.due === "string") due.value = d.due;
  if (Array.isArray(d.tags)) {
    document.querySelectorAll("#detailTags input").forEach(x => { x.checked = d.tags.includes(x.value); });
  }
}

/* #20/#23：AGENTS.md 注入模板（全局，settings.json；与内置默认相同就存空，默认更新能跟着走） */
async function saveLedgerTpl() {
  const val = $("#ledgerTpl").value;
  const sameAsDefault = state.ledgerDefault !== undefined &&
    val.trim() === String(state.ledgerDefault || "").trim();
  const tpl = sameAsDefault ? "" : val;
  try {
    await api("/api/settings", { user_name: state.userName, ledger_template: tpl });
    state.ledgerCustom = !!tpl.trim();
    state.ledgerTitleKey = state.ledgerCustom ? "ledger.titleCustom" : "ledger.titleDefault";
    $("#tplTitle").textContent = T(state.ledgerTitleKey);
    toast(state.ledgerCustom ? T("ledger.saved") : T("ledger.savedAsDefault"));
  } catch (e) { toast(e.message, true); }
}

function resetLedgerTpl() {
  $("#ledgerTpl").value = state.ledgerDefault || "";
  state.ledgerTitleKey = "ledger.titleDefaultPending";
  $("#tplTitle").textContent = T(state.ledgerTitleKey);
}

/* 台账 #86 续：切语言时默认模板跟着换；自定义模板、正在编辑且已改动的草稿原样保留 */
async function refreshLedgerDefaultForLocale() {
  try {
    const s = await api("/api/settings");
    const oldDefault = state.ledgerDefault || "";
    const newDefault = s.ledger_default || "";
    state.ledgerCustom = !!(s.ledger_template || "").trim();
    state.ledgerDefault = newDefault;
    const ta = $("#ledgerTpl");
    if (ta && !state.ledgerCustom) {
      const cur = ta.value;
      if (cur === oldDefault || cur.trim() === oldDefault.trim()) ta.value = newDefault;
    }
    state.ledgerTitleKey = state.ledgerCustom ? "ledger.titleCustom" : "ledger.titleDefault";
    const tpl = $("#tplTitle");
    if (tpl) tpl.textContent = T(state.ledgerTitleKey);
  } catch (e) { /* 读不到设置不影响其它界面文字 */ }
}

async function onRestartApp() {
  const ok = await askConfirm(T("app.restart"), T("app.restartMsg"), {okText: T("app.restartBtn")});
  if (!ok) return;
  const a = window.pywebview && window.pywebview.api;
  if (!a || !a.restart_app) {
    toast(T("app.restartNoDesktop"), true);
    return;
  }
  try {
    const r = await a.restart_app();
    if (r === true) toast(T("app.restarting"));
    else toast(String(r || T("app.restartFailed")), true);
  } catch (e) { /* 窗口已经在重启，桥可能先断 */ }
}

async function onOpenDataDir() {
  const a = window.pywebview && window.pywebview.api;
  if (!a || !a.open_data_dir) return toast(T("app.openDirNoDesktop"), true);
  try {
    const r = await a.open_data_dir();
    if (r !== true) toast(String(r || T("app.openDirFailed")), true);
  } catch (e) { toast(e.message, true); }
}

async function onQuitApp() {
  const ok = await askConfirm(T("app.quit"), T("app.quitMsg"), {okText: T("app.quitNow")});
  if (!ok) return;
  const a = window.pywebview && window.pywebview.api;
  if (!a || !a.quit_app) return toast(T("app.quitNoDesktop"), true);
  try { await a.quit_app(); } catch (e) { /* 窗口已经关了 */ }
}

async function saveUserName() {
  const v = $("#userName").value.trim();
  if (v.length > 40) return toast(T("settings.nameTooLong"), true);
  try {
    const s = await api("/api/settings", {user_name: v});
    state.userName = s.user_name || "";
    $("#userName").value = state.userName;
    toast(state.userName ? T("settings.nameSaved", {name: state.userName}) : T("settings.nameCleared"));
    await renderSettingsUsers();              // 台账 #84：池子里「我」的标记跟着换
  } catch (e) { toast(e.message, true); }
}

/* ---------- 台账 #86 续：切语言后 AGENTS.md 同步失败清单（逐项重试） ---------- */
const AGENTS_SYNC_REASON_KEYS = {
  missing: "agentsSync.reason.missing",
  unreadable: "agentsSync.reason.unreadable",
  encoding: "agentsSync.reason.encoding",
  malformed: "agentsSync.reason.malformed",
  conflict: "agentsSync.reason.conflict",
  manual_edit: "agentsSync.reason.manual_edit",
  read_only: "agentsSync.reason.read_only",
  write_failed: "agentsSync.reason.write_failed",
};
function agentsSyncReasonText(reason) {
  return T(AGENTS_SYNC_REASON_KEYS[reason] || "agentsSync.reason.unknown");
}
function maybeShowAgentsSync(res) {
  const failed = (res && Array.isArray(res.failed)) ? res.failed : [];
  state.agentsSyncFailures = failed.map(f => ({
    code: f.code || "", name: f.name || f.code || "", reason: f.reason || "unknown",
  }));
  if (!state.agentsSyncFailures.length) {
    if (!$("#agentsSyncDlg").hidden) $("#agentsSyncDlg").hidden = true;
    return;
  }
  renderAgentsSyncList();
  $("#agentsSyncDlg").hidden = false;
}
function renderAgentsSyncList() {
  const box = $("#agentsSyncList");
  const list = state.agentsSyncFailures || [];
  if (!box) return;
  if (!list.length) { $("#agentsSyncDlg").hidden = true; return; }
  box.innerHTML = list.map((f, i) => `<div class="sync-row" data-i="${i}">
      <span class="sync-name"><b>${esc(f.name || f.code)}</b><small>${esc(agentsSyncReasonText(f.reason))}</small></span>
      <button type="button" class="ghost" data-sync-retry="${i}">${esc(T("agentsSync.retry"))}</button>
    </div>`).join("");
  box.querySelectorAll("[data-sync-retry]").forEach(b => b.onclick = () => retryOneAgentsSync(Number(b.dataset.syncRetry)));
}
async function retryOneAgentsSync(idx) {
  const f = (state.agentsSyncFailures || [])[idx];
  if (!f) return;
  try {
    const res = await api("/api/agents/sync_locale", {code: f.code});
    const still = (res && Array.isArray(res.failed)) ? res.failed : [];
    if (!still.length) {
      state.agentsSyncFailures.splice(idx, 1);
      toast(T("agentsSync.retrySuccess", {name: f.name || f.code}));
    } else {
      state.agentsSyncFailures[idx] = {
        code: still[0].code || f.code, name: still[0].name || f.name,
        reason: still[0].reason || "unknown",
      };
    }
    if (!state.agentsSyncFailures.length) {
      $("#agentsSyncDlg").hidden = true;
      toast(T("agentsSync.allFixed"));
    } else {
      renderAgentsSyncList();
    }
  } catch (e) { toast(e.message, true); }
}
async function retryAllAgentsSync() {
  try {
    const res = await api("/api/agents/sync_locale", {});
    const still = (res && Array.isArray(res.failed)) ? res.failed : [];
    state.agentsSyncFailures = still.map(f => ({
      code: f.code || "", name: f.name || f.code || "", reason: f.reason || "unknown",
    }));
    if (!state.agentsSyncFailures.length) {
      $("#agentsSyncDlg").hidden = true;
      toast(T("agentsSync.allFixed"));
    } else {
      renderAgentsSyncList();
    }
  } catch (e) { toast(e.message, true); }
}

/* ---------- 台账 #86 续：Windows 集成（仅受信桌面壳桥；浏览器端只提示不可用） ---------- */
const AUTOSTART_ERR_KEYS = {
  target_missing: "integration.autostartErr.target_missing",
  foreign_value: "integration.autostartErr.foreign_value",
  write_failed: "integration.autostartErr.write_failed",
  delete_failed: "integration.autostartErr.delete_failed",
  readback_mismatch: "integration.autostartErr.readback_mismatch",
  read_failed: "integration.autostartErr.read_failed",
  state_read_failed: "integration.autostartErr.state_read_failed",
  state_write_failed: "integration.autostartErr.state_write_failed",
  state_delete_failed: "integration.autostartErr.state_delete_failed",
  unsupported: "integration.autostartErr.unsupported",
  internal: "integration.autostartErr.internal",
  bad_request: "integration.autostartErr.bad_request",
};
function autostartErrText(code, d) {
  const key = AUTOSTART_ERR_KEYS[code] || "integration.autostartErr.internal";
  const target = (d && Array.isArray(d.missing) && d.missing.length)
    ? d.missing.join(T("integration.listSep"))
    : ((d && (d.expected_target || d.registered_target)) || "");
  const msg = (d && (d.detail || d.error || "")) || "";
  return T(key, {target, msg});
}
const SHORTCUT_ERR_KEYS = {
  exists: "integration.shortcutErr.exists",
  unsupported: "integration.shortcutErr.unsupported",
  target_missing: "integration.shortcutErr.target_missing",
  desktop_lookup_failed: "integration.shortcutErr.desktop_lookup_failed",
  desktop_missing: "integration.shortcutErr.desktop_missing",
  create_failed: "integration.shortcutErr.create_failed",
  verify_failed: "integration.shortcutErr.verify_failed",
  internal: "integration.shortcutErr.internal",
};
function shortcutWhereText(locs) {
  const arr = Array.isArray(locs) ? locs : [];
  if (!arr.length) return T("integration.shortcutWhereUser");
  return arr.map(x => T(x.scope === "public" ? "integration.shortcutWherePublic"
    : "integration.shortcutWhereUser")).join(T("integration.listSep"));
}
function shortcutErrText(code, d) {
  if (code === "exists") {
    const locs = (d && d.locations) || [];
    const conflicts = locs.filter(x => x && x.kind === "conflict");
    if (conflicts.length) return T("integration.shortcutErr.conflict", {where: shortcutWhereText(conflicts)});
    return T("integration.shortcutErr.exists", {where: shortcutWhereText(locs)});
  }
  const key = SHORTCUT_ERR_KEYS[code] || "integration.shortcutErr.internal";
  let detail = "";
  if (d) {
    if (Array.isArray(d.missing) && d.missing.length) detail = d.missing.join(T("integration.listSep"));
    else detail = d.detail || d.error || "";
  }
  return T(key, {detail, msg: detail});
}
function renderShortcutCheck(c) {
  const el = $("#shortcutState");
  if (!el) return;
  if (!c || !c.ok) {
    el.textContent = shortcutErrText(c && c.error, c || {});
    if (c && c.error === "unsupported") { const b = $("#createShortcut"); if (b) b.disabled = true; }
    return;
  }
  const locs = c.locations || [];
  const conflicts = locs.filter(x => x && x.kind === "conflict");
  if (conflicts.length) {
    el.textContent = T("integration.shortcutStateConflict", {where: shortcutWhereText(conflicts)});
    return;
  }
  const hasU = locs.some(x => x.scope === "user");
  const hasP = locs.some(x => x.scope === "public");
  let text = T("integration.shortcutStateFree");
  if (hasU && hasP) text = T("integration.shortcutStateUser") + T("integration.listSep") + T("integration.shortcutStatePublic");
  else if (hasP) text = T("integration.shortcutStatePublic");
  else if (hasU) text = T("integration.shortcutStateUser");
  el.textContent = text;
}
function renderAutostartStatus(s) {
  const st = $("#autostartState"), btn = $("#autostartToggle");
  if (!st || !btn) return;
  state.autostart = s || null;
  if (!s || !s.ok) {
    st.textContent = autostartErrText(s && s.error, s || {});
    btn.textContent = T("integration.autostartEnable");
    btn.disabled = true;
    return;
  }
  if (s.state === "on") {
    st.textContent = T("integration.autostartOn");
    btn.textContent = T("integration.autostartDisable"); btn.disabled = false;
  } else if (s.state === "off") {
    st.textContent = T("integration.autostartOff");
    btn.textContent = T("integration.autostartEnable"); btn.disabled = false;
  } else if (s.state === "stale") {
    st.textContent = T("integration.autostartStale", {target: s.registered_target || s.expected_target || ""});
    btn.textContent = T("integration.autostartEnable"); btn.disabled = false;
  } else if (s.state === "target_missing") {
    const target = (s.missing && s.missing.length)
      ? s.missing.join(T("integration.listSep")) : (s.expected_target || "");
    st.textContent = T("integration.autostartTargetMissing", {target});
    btn.textContent = T("integration.autostartDisable"); btn.disabled = false;
  } else if (s.state === "conflict") {
    st.textContent = T("integration.autostartConflict", {target: s.registered_target || ""});
    btn.textContent = T("integration.autostartEnable"); btn.disabled = true;
  } else {
    st.textContent = T("integration.autostartOff");
    btn.textContent = T("integration.autostartEnable"); btn.disabled = true;
  }
}
async function refreshIntegration() {
  const a = window.pywebview && window.pywebview.api;
  const st = $("#autostartState"), btn = $("#autostartToggle");
  const st2 = $("#shortcutState"), btn2 = $("#createShortcut");
  if (!st || !st2) return;
  if (!a || !a.autostart_status) {
    state.autostart = null;
    st.textContent = T("integration.desktopOnly");
    if (btn) btn.disabled = true;
    st2.textContent = T("integration.desktopOnly");
    if (btn2) btn2.disabled = true;
    return;
  }
  if (!st.textContent) st.textContent = T("integration.loading");
  if (btn) btn.disabled = true;
  try {
    renderAutostartStatus(await a.autostart_status());
  } catch (e) {
    state.autostart = null;
    st.textContent = autostartErrText("internal", {detail: e && e.message ? e.message : String(e)});
    if (btn) btn.disabled = true;
  }
  if (!a.desktop_shortcut_check) {
    if (btn2) btn2.disabled = true;
    st2.textContent = T("integration.desktopOnly");
    return;
  }
  if (btn2) btn2.disabled = false;
  try {
    renderShortcutCheck(await a.desktop_shortcut_check());
  } catch (e) {
    st2.textContent = shortcutErrText("internal", {detail: e && e.message ? e.message : String(e)});
  }
}
async function onToggleAutostart() {
  const a = window.pywebview && window.pywebview.api;
  if (!a || !a.set_autostart) return toast(T("integration.desktopOnly"), true);
  const s = state.autostart || {};
  const want = !(s.state === "on" || s.state === "target_missing");
  const btn = $("#autostartToggle");
  if (btn) btn.disabled = true;
  try {
    const r = await a.set_autostart(want);
    if (!r || !r.ok) toast(autostartErrText(r && r.error, r || {}), true);
    else toast(T(want ? "integration.autostartSavedOn" : "integration.autostartSavedOff"));
  } catch (e) {
    toast(autostartErrText("internal", {detail: e && e.message ? e.message : String(e)}), true);
  }
  await refreshIntegration();
}
async function onCreateShortcut() {
  const a = window.pywebview && window.pywebview.api;
  if (!a || !a.desktop_shortcut_check || !a.create_desktop_shortcut) {
    return toast(T("integration.desktopOnly"), true);
  }
  const btn = $("#createShortcut");
  if (btn) btn.disabled = true;
  try {
    const c = await a.desktop_shortcut_check();
    renderShortcutCheck(c);
    if (!c || !c.ok) return toast(shortcutErrText(c && c.error, c || {}), true);
    if (c.exists) return toast(shortcutErrText("exists", c));
    const dest = String(c.user_dir || "").replace(/[\\/]+$/, "") + "\\BugTavern.lnk";
    const ok = await askConfirm(T("integration.shortcutConfirmTitle"),
      T("integration.shortcutConfirmMsg", {dest}), {okText: T("integration.shortcutCreateBtn")});
    if (!ok) return;
    const r = await a.create_desktop_shortcut();
    if (!r || !r.ok) toast(shortcutErrText(r && r.error, r || {}), true);
    else toast(T("integration.shortcutCreated", {path: r.path || dest}));
    try { renderShortcutCheck(await a.desktop_shortcut_check()); } catch (e2) { /* 忽略 */ }
  } catch (e) {
    toast(shortcutErrText("internal", {detail: e && e.message ? e.message : String(e)}), true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ---------- 新建 ---------- */
function openProject() {
  // 台账 #84：新建仓库默认把当前用户（我的用户名）加进成员 —— 一个仓库至少要有一个用户
  if (!state.userName) {
    toast(T("newRepo.needUsername"), true);
    switchView("settings");
    return;
  }
  $("#projModal").hidden = false;
  $("#projForm").reset();
  $("#projOwnerHint").textContent = T("newRepo.ownerHint", {name: state.userName});
  /* #72：代码仓库链接每次打开都默认折叠 */
  document.querySelectorAll("#projForm .foldsec[data-fold]").forEach(sec => {
    sec.classList.remove("open");
    const body = sec.querySelector(".foldbody");
    if (body) body.hidden = true;
    const head = sec.querySelector(".foldhead");
    if (head) head.setAttribute("aria-expanded", "false");
  });
  $("#projForm").name?.focus?.();
}
function closeProject() { $("#projModal").hidden = true; }

/* 台账 #72：AGENTS.md 不再单独选路径 —— 代码仓库路径确定后默认用仓库根目录的
   AGENTS.md；用户点「重定义」才换成别的 .md。提示里显示相对路径。 */
function updateAgentsHint() {
  const norm = v => String(v || "").split("\\").join("/").replace(/\/+$/, "");
  const repo = norm($("#setRepo")?.value);
  const raw = String(state.agentsMd || "");
  const agents = norm(raw);
  const el = $("#agentsHint");
  if (!el) return;
  if (!agents) { el.textContent = T("repoSettings.injectNone"); return; }
  if (repo && agents.toLowerCase().startsWith(repo.toLowerCase() + "/")) {
    el.textContent = T("repoSettings.injectRelative", {path: agents.slice(repo.length + 1)});
  } else {
    el.textContent = T("repoSettings.injectPath", {path: raw});
  }
}

/* ---------- 仓库设置（齿轮） ---------- */
function openProjectSettings(code) {
  const p = state.projects.find(x => x.code === code);
  if (!p) return toast(T("error.repoMissing"), true);
  state.setting = p;
  const form = $("#projSetForm");
  form.reset();
  const nameInput = form.querySelector('input[name="name"]');
  nameInput.value = p.name;
  $("#setCode").textContent = p.code;
  $("#setFolder").value = p.folder || T("repoSettings.defaultFolder");
  $("#setDb").value = p.db || "—";
  $("#setRepo").value = p.repo || "";
  state.agentsMd = p.agents_md || "";
  $("#agentsState").textContent = p.agents_md ? T("repoSettings.linked") : T("repoSettings.notLinked");
  updateAgentsHint();
  $("#agentsPreview").value = (p.agents_md && p.agents_text)
    ? p.agents_text : T("repoSettings.previewNone");
  state.uninjectPending = false;
  state.repoMembers = [];
  $("#projSetModal").hidden = false;
  renderSettingsTypes();
  renderSettingsTags();
  renderSettingsMembers();
  setTimeout(() => nameInput.focus(), 30);
}

function closeProjectSettings() {
  $("#projSetModal").hidden = true;
  state.setting = null;
}

async function submitProjectSettings(ev) {
  ev.preventDefault();
  const p = state.setting;
  if (!p) return;
  const fd = new FormData(ev.target);
  const name = String(fd.get("name") || "").trim();
  if (!name) return toast(T("error.repoNameEmpty"), true);
  const repo = String(fd.get("repo") || "").trim();
  const agents = String(state.agentsMd || "").trim();
  try {
    // #72：仓库不再有短别名 —— 保存时一并清空旧值
    await api("/api/project/update", { code: p.code, new_name: name, alias: "" });
    // 2026-12-06 #15/#19：所有写入都等「保存」——填了路径就注入；
    // 点过「移除注入」且路径已清空才解除链接
    if (agents) {
      await api("/api/project/link_agents", { code: p.code, repo, agents_md: agents });
    } else if (state.uninjectPending && p.agents_md) {
      await api("/api/project/unlink_agents", { code: p.code });
    }
    state.uninjectPending = false;
    closeProjectSettings();
    toast(agents ? T("repoSettings.savedInjected") : T("repoSettings.saved"));
    await loadProjects();
    await loadBoard();
    if (state.cur) await openDetail(state.cur.id, state.cur.project);
  } catch (e) { toast(e.message, true); }
}

/* #19：移除注入不再立即写盘 —— 只标记，等点「保存」一起生效 */
function uninjectAgentsFromSettings() {
  const p = state.setting;
  if (!p) return;
  if (!p.agents_md && !state.agentsMd) {
    return toast(T("repoSettings.notLinkedYet"));
  }
  state.uninjectPending = true;
  state.agentsMd = "";
  updateAgentsHint();
  $("#agentsState").textContent = T("repoSettings.willUninject");
}

/* 台账 #40：用设置里已保存的模板重新注入（改过默认模板 / 自定义模板后不用改路径再保存）。 */
async function reinjectAgentsFromSettings() {
  const p = state.setting;
  if (!p) return;
  const agents = state.agentsMd || p.agents_md || "";
  if (!agents) return toast(T("repoSettings.linkFirst"), true);
  const repo = $("#setRepo").value.trim() || p.repo || "";
  try {
    await api("/api/project/link_agents", {code: p.code, repo, agents_md: agents});
    state.uninjectPending = false;
    $("#agentsState").textContent = T("repoSettings.reinjectedState");
    toast(T("repoSettings.reinjectedToast"));
    await loadProjects();
  } catch (e) { toast(e.message, true); }
}

async function copyAgentsPreview() {
  const ta = $("#agentsPreview");
  const text = ta ? (ta.value || "") : "";
  try {
    await navigator.clipboard.writeText(text);
    toast(T("repoSettings.copied"));
  } catch (e) {
    try { ta.select(); document.execCommand("copy"); toast(T("repoSettings.copied")); }
    catch (e2) { toast(T("repoSettings.copyFailed"), true); }
  }
}

async function pickAgentsFile() {
  try {
    const a = window.pywebview && window.pywebview.api;
    if (!a || !a.pick_file) return toast(T("error.typePathInBrowser"), true);
    const start = ($("#setRepo")?.value || state.setting?.repo || "").trim();
    const f = await a.pick_file(start);
    if (f) {
      state.agentsMd = f;
      updateAgentsHint();
      $("#agentsState").textContent = T("repoSettings.willInject");
    }
  } catch (e) { toast(e.message, true); }
}

async function deleteFromSettings() {
  const p = state.setting;
  if (!p) return;
  if (await removeProject(p.code)) closeProjectSettings();
}

async function renderSettingsTypes() {
  const p = state.setting;
  const box = $("#setTypes");
  if (!p || !box) return;
  let list = [];
  try { list = await api("/api/types?project=" + encodeURIComponent(p.code)); }
  catch (e) { box.innerHTML = `<span class="hint">${esc(T("type.loadFailed"))}</span>`; return; }
  box.innerHTML = list.map(t => `<span class="typechip" draggable="true" data-name="${esc(t.name)}" title="${esc(T("catalog.chipTip", {desc: t.description || T("catalog.noDesc"), n: t.count || 0}))}">${esc(t.name)}${
    list.length > 1 ? `<button type="button" class="rmtype" data-type="${esc(t.name)}" title="${esc(T("common.delete"))}">×</button>` : ""
  }</span>`).join("") || `<span class="hint">${esc(T("type.none"))}</span>`;
  box.querySelectorAll(".typechip").forEach(ch => ch.oncontextmenu = ev => {
    ev.preventDefault(); ev.stopPropagation();
    openChipMenu(ev, "type", ch.dataset.name);
  });
  box.querySelectorAll(".rmtype").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    removeTypeInline(b.dataset.type);
  });
}

/* ---------- 仓库标签（仓库设置里增删 / 拖动排序） ---------- */
async function renderSettingsTags() {
  const p = state.setting;
  const box = $("#setTags");
  if (!p || !box) return;
  let list = [];
  try { list = await api("/api/tags?project=" + encodeURIComponent(p.code)); }
  catch (e) { box.innerHTML = `<span class="hint">${esc(T("tag.loadFailed"))}</span>`; return; }
  box.innerHTML = list.map(t => `<span class="typechip" draggable="true" data-name="${esc(t.name)}" title="${esc(T("catalog.chipTip", {desc: t.description || T("catalog.noDesc"), n: t.count || 0}))}">${esc(t.name)}${
    `<button type="button" class="rmtype rmsettag" data-name="${esc(t.name)}" title="${esc(T("common.delete"))}">×</button>`
  }</span>`).join("") || `<span class="hint">${esc(T("tag.noneYet"))}</span>`;
  box.querySelectorAll(".typechip").forEach(ch => ch.oncontextmenu = ev => {
    ev.preventDefault(); ev.stopPropagation();
    openChipMenu(ev, "tag", ch.dataset.name);
  });
  box.querySelectorAll(".rmsettag").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    removeSetTagInline(b.dataset.name);
  });
}

/* 台账 #75：改卡片类型 / 标签的一句简短描述（仓库设置右键「编辑描述…」） */
async function editCatalogDesc(kind, name) {
  const p = state.setting;
  if (!p) return;
  const isTag = kind === "tag";
  const what = isTag ? T("catalog.tag") : T("catalog.cardType");
  let cur = "";
  try {
    const list = await api("/api/" + (isTag ? "tags" : "types") + "?project=" + encodeURIComponent(p.code));
    cur = (list.find(x => x.name === name) || {}).description || "";
  } catch (e) { /* 取不到就当空 */ }
  const desc = await askText(T("catalog.editDescTitle", {what}),
    T("catalog.editDescMsg", {name}),
    {value: cur, placeholder: T("catalog.descPlaceholder"), okText: T("common.save"), maxLength: 120});
  if (desc === null) return;
  try {
    await api("/api/" + kind + "/description", {project: p.code, name, description: desc});
    toast(T("catalog.descSaved", {what}));
    await renderSettingsTypes();
    await renderSettingsTags();
    await refreshSettingAgentsPreview();
  } catch (e) { toast(e.message, true); }
}

/* 台账 #75：类型 / 标签变动后，AGENTS.md 注入块已由后端自动重写；刷新设置里展示的文字 */
async function refreshSettingAgentsPreview() {
  const p = state.setting;
  if (!p) return;
  try {
    const list = await api("/api/projects");
    state.projects = list;
    const hit = list.find(x => x.code === p.code);
    if (hit) {
      state.setting = hit;
      if (hit.agents_md) $("#agentsPreview").value = hit.agents_text || "";
    }
  } catch (e) { /* 刷新失败不影响设置 */ }
}

/* ---------- 台账 #75：卡片类型模板（默认内置不可改 + 最多 64 个自定义模板） ---------- */
async function openTypeTemplates() {
  try {
    const r = await api("/api/type/templates");
    state.templates = r.templates || [];
    state.tplMax = r.max_custom || 64;
    if (state.tplCur >= state.templates.length) state.tplCur = 0;
    renderTplModal();
    $("#tplModal").hidden = false;
  } catch (e) { toast(e.message, true); }
}
function closeTypeTemplates() { $("#tplModal").hidden = true; }

function renderTplModal() {
  const list = state.templates || [];
  const box = $("#tplList");
  if (!box) return;
  const customCount = list.filter(t => !t.builtin).length;
  box.innerHTML = list.map((t, i) => `<button type="button" class="tpl-item${i === state.tplCur ? " on" : ""}" data-i="${i}">
      <span class="tpl-name">${esc(t.name)}</span>${t.builtin ? `<span class="tpl-badge">${esc(T("tpl.builtin"))}</span>` : ""}
      <span class="tpl-count">${esc(T("tpl.typeCount", {n: (t.types || []).length}))}</span></button>`).join("") +
    `<div class="hint tpl-usage">${esc(T("tpl.usage", {used: customCount, max: state.tplMax}))}</div>`;
  box.querySelectorAll(".tpl-item").forEach(b => b.onclick = () => {
    state.tplCur = Number(b.dataset.i);
    renderTplModal();
  });
  const cur = list[state.tplCur];
  const prev = $("#tplPreview");
  prev.innerHTML = cur ? (cur.types || []).map(t => `<div class="tpl-prev-row">
      <b>${esc(t.name)}</b><span>${esc(t.description || T("tpl.noDesc"))}</span></div>`).join("")
    : `<span class="hint">${esc(T("tpl.none"))}</span>`;
  const isBuiltin = !cur || cur.builtin;
  $("#tplEdit").disabled = isBuiltin;
  $("#tplDel").disabled = isBuiltin;
  $("#tplApply").disabled = !cur;
}

function readTplRows() {
  return [...document.querySelectorAll("#tplEditRows .tpl-row")].map(r => ({
    name: r.querySelector(".tpl-rname").value.trim(),
    description: r.querySelector(".tpl-rdesc").value.trim(),
  }));
}

function renderTplEditRows(rows) {
  const box = $("#tplEditRows");
  box.innerHTML = rows.map((r, i) => `<div class="tpl-row" data-i="${i}">
      <input class="tpl-rname" maxlength="20" placeholder="${esc(T("type.namePlaceholderShort"))}" value="${esc(r.name || "")}">
      <input class="tpl-rdesc" maxlength="120" placeholder="${esc(T("catalog.descPlaceholder"))}" value="${esc(r.description || "")}">
      <button type="button" class="mini tpl-rrm" title="${esc(T("tpl.removeRow"))}">×</button></div>`).join("");
  box.querySelectorAll(".tpl-rrm").forEach(b => b.onclick = () => {
    const vals = readTplRows();
    vals.splice(Number(b.closest(".tpl-row").dataset.i), 1);
    renderTplEditRows(vals.length ? vals : [{name: "", description: ""}]);
  });
}

function openTplEdit(tpl) {
  state.tplEditingOriginal = tpl ? tpl.name : "";
  $("#tplEditTitle").textContent = tpl ? T("tpl.editTitle") : T("tpl.newTitle");
  $("#tplEditName").value = tpl ? tpl.name : "";
  const rows = tpl && tpl.types && tpl.types.length
    ? tpl.types.map(t => ({name: t.name || "", description: t.description || ""}))
    : [{name: "", description: ""}];
  renderTplEditRows(rows);
  $("#tplEditModal").hidden = false;
  setTimeout(() => $("#tplEditName").focus(), 30);
}
function closeTplEdit() { $("#tplEditModal").hidden = true; }

async function submitTplEdit(ev) {
  ev.preventDefault();
  const name = $("#tplEditName").value.trim();
  const types = readTplRows().filter(r => r.name || r.description);
  if (!name) return toast(T("tpl.nameRequired"), true);
  if (!types.length) return toast(T("tpl.needType"), true);
  try {
    const res = await api("/api/type/template/save", {
      name, types, original: state.tplEditingOriginal || "",
    });
    state.templates = res.templates || [];
    const idx = state.templates.findIndex(t => t.name === (res.name || name));
    state.tplCur = idx >= 0 ? idx : 0;
    closeTplEdit();
    renderTplModal();
    toast(T("tpl.saved"));
  } catch (e) { toast(e.message, true); }
}

async function deleteTypeTemplate() {
  const cur = state.templates[state.tplCur];
  if (!cur || cur.builtin) return;
  const ok = await askConfirm(T("tpl.deleteTitle"), T("tpl.deleteMsg", {name: cur.name}),
    {okText: T("common.delete"), danger: true});
  if (!ok) return;
  try {
    const res = await api("/api/type/template/remove", {name: cur.name});
    state.templates = res.templates || [];
    state.tplCur = 0;
    renderTplModal();
    toast(T("tpl.deleted", {name: cur.name}));
  } catch (e) { toast(e.message, true); }
}

async function applyTypeTemplate() {
  const p = state.setting;
  const cur = state.templates[state.tplCur];
  if (!p || !cur) return;
  try {
    const res = await api("/api/type/template/apply", {project: p.code, name: cur.name});
    const added = (res.added || []).length;
    const skipped = (res.skipped || []).length;
    toast(added ? T("tpl.appliedAdded", {name: cur.name, n: added}) + (skipped ? T("tpl.appliedSkipped", {n: skipped}) : "")
                : T("tpl.appliedNone", {name: cur.name}));
    closeTypeTemplates();
    await loadProjects();
    state.setting = state.projects.find(x => x.code === p.code) || p;
    await renderSettingsTypes();
    if (state.setting.agents_md) $("#agentsPreview").value = state.setting.agents_text || "";
    await loadBoard();
  } catch (e) { toast(e.message, true); }
}

/* #14：标签 / 卡片类型改名，条目上的标签 / kind 同步替换；
   台账 #76：标签或卡片类型改成已有的名字 = 两个合并（条目都换成已有那个，被改名的删掉）；
   台账 #84：用户 / 仓库成员改名走用户池（/api/user/rename）—— 所有仓库的成员 + 卡片指派一起换，
   改成已有用户的名字 = 两个用户合并。 */
async function renameCatalogInline(kind, oldName) {
  const p = state.setting;
  const isUser = kind === "user" || kind === "member";
  if (!isUser && !p) return;
  const name = await askText(
    T(isUser ? "rename.title.user" : kind === "tag" ? "rename.title.tag" : "rename.title.type"),
    T(kind === "tag" ? "rename.tagMsg" : isUser ? "rename.userMsg" : "rename.typeMsg"),
    {value: oldName, placeholder: T("rename.placeholder"), okText: T("common.rename"),
     maxLength: isUser ? 40 : 20});
  if (name === null || !name || name === oldName) return;
  let res;
  try {
    if (isUser) {
      res = await api("/api/user/rename", { name: oldName, new_name: name });
    } else {
      res = await api("/api/" + kind + "/rename", { project: p.code, name: oldName, new_name: name });
    }
    if (isUser && res && res.merged) {
      toast(T("rename.userMerged", {old: oldName, name: res.name}));
    } else if ((kind === "tag" || kind === "type") && res && res.merged) {
      toast(T(kind === "tag" ? "rename.merged.tag" : "rename.merged.type", {old: oldName, name}));
    } else {
      toast(T(isUser ? "rename.renamed.user" : kind === "tag" ? "rename.renamed.tag" : "rename.renamed.type",
             {old: oldName, name}));
    }
  } catch (e) { toast(e.message, true); return; }
  await loadSettings();                       // 改的是我的用户名时，右上角 / 默认指派跟着换
  await loadBoard();                          // 行内徽标 / 标签 / 指派跟着换
  if (kind === "tag" && p && state.project === p.code) await loadTags();
  await renderSettingsUsers();
  if (p) { renderSettingsTypes(); renderSettingsTags(); renderSettingsMembers(); }
  if (kind === "tag" || kind === "type") await refreshSettingAgentsPreview();
}

/* ---------- 台账 #84：用户管理（设置 → 个人信息；全局用户池） ---------- */
async function fetchUsers() {
  try { return await api("/api/users"); }
  catch (e) { return []; }
}

async function renderSettingsUsers() {
  const box = $("#setUsers");
  if (!box) return;
  const list = await fetchUsers();
  state.users = list;
  const agents = list.filter(u => u.kind === "agent").length;
  const title = $("#usersTitle");
  if (title) {
    title.textContent = agents ? T("users.titleAgents", {n: list.length, agents}) : T("users.title", {n: list.length});
  }
  box.innerHTML = list.map(u => userChipHtml(u, {inRepo: false})).join("")
    || `<span class="hint">${esc(T("users.empty"))}</span>`;
  box.querySelectorAll(".userchip").forEach(ch => ch.oncontextmenu = ev => {
    ev.preventDefault(); ev.stopPropagation();
    openChipMenu(ev, "user", ch.dataset.name);
  });
  box.querySelectorAll(".rmuser").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    removeUserInline(b.dataset.member);
  });
}

async function addUserInline() {
  const res = await askUser(T("user.addTitle"), T("user.addMsg"));
  if (res === null) return;
  const name = (res.text || "").trim();
  if (!name) return toast(T("error.usernameEmpty"), true);
  if (!validMember(name)) return toast(T("error.usernameRule"), true);
  const kind = res.choice === "agent" ? "agent" : "user";
  try {
    await api("/api/user", { name, kind });
    toast(T("user.added", {name, kind: T(kind === "agent" ? "userkind.agentParen" : "userkind.userParen")}));
    await renderSettingsUsers();
  } catch (e) { toast(e.message, true); }
}

async function toggleUserKind(name, curKind) {
  const to = curKind === "agent" ? "user" : "agent";
  try {
    await api("/api/user/kind", { name, kind: to });
    toast(T("user.kindChanged", {name, kind: T(to === "agent" ? "userkind.agent" : "userkind.user")}));
  } catch (e) { toast(e.message, true); return; }
  await renderSettingsUsers();
  if (state.setting) await renderSettingsMembers();
}

async function removeUserInline(name) {
  const u = (state.users || []).find(x => x.name === name) || {};
  if (u.self) return toast(T("user.cannotDeleteSelf", {name}), true);
  const refs = (u.projects || []).map(c => pName(c));
  if (refs.length) {
    return toast(T("user.stillMember", {name, list: refs.join("、")}), true);
  }
  const ok = await askConfirm(T("user.deleteTitle"), T("user.deleteMsg", {name}),
    {okText: T("common.delete"), danger: true});
  if (!ok) return;
  try {
    await api("/api/user/remove", { name });
    toast(T("user.deleted", {name}));
    await renderSettingsUsers();
  } catch (e) { toast(e.message, true); }
}

/* 台账 #84 跟进（2026-12-20 23:16 用户定）：软件设置 → 用户管理右键「管理所在仓库…」——
   列出全部仓库 + 该用户是否成员，勾选 = 加进仓库成员，取消勾选 = 从仓库成员移除。
   只在软件设置的用户管理里能打开（仓库设置的成员右键菜单里没有这一项）。
   每个仓库至少保留一个成员：界面先用 repoRemoveBlockReason 拦，后端 /api/member/remove 也会拒。 */
function repoRemoveBlockReason(count, project, name) {
  if (Number(count) > 1) return "";
  return T("member.lastMember", {project: String(project || ""), name: String(name || "")});
}

function showRepoErr(msg) {
  const el = $("#reposErr");
  if (!el) return;
  el.textContent = msg || "";
  el.hidden = !msg;
}

async function openUserRepos(name) {
  let projects, users, memberLists;
  try {
    [projects, users] = await Promise.all([api("/api/projects"), api("/api/users")]);
    if (!users.some(u => u.name === name)) return toast(T("error.userMissing", {name}), true);
    memberLists = await Promise.all(projects.map(p =>
      api("/api/members?project=" + encodeURIComponent(p.code))));
  } catch (e) { return toast(e.message, true); }
  state.projects = projects;
  state.users = users;
  state.userRepos = {
    name,
    rows: projects.map((p, i) => {
      const ms = memberLists[i] || [];
      return {code: p.code, name: p.name, member: ms.some(m => m.name === name), count: ms.length};
    }),
  };
  showRepoErr("");
  renderUserRepos();
  $("#userReposDlg").hidden = false;
  setTimeout(() => { const cb = $("#reposList input"); if (cb) cb.focus(); }, 30);
}

function renderUserRepos() {
  const ctx = state.userRepos;
  if (!ctx) return;
  $("#reposTitle").textContent = T("repos.title", {name: ctx.name});
  const box = $("#reposList");
  if (!ctx.rows.length) {
    box.innerHTML = `<span class="hint">${esc(T("repos.none"))}</span>`;
    return;
  }
  box.innerHTML = ctx.rows.map(r => {
    const lastNote = T(r.member && r.count <= 1 ? "repos.onlyMember" : (r.member ? "repos.isMember" : "repos.notMember"));
    return `<label class="repos-row" data-code="${esc(r.code)}">
      <input type="checkbox"${r.member ? " checked" : ""}>
      <span class="repos-name">${esc(r.name)}${r.name !== r.code ? `<small>${esc(r.code)}</small>` : ""}</span>
      <span class="hint${r.member && r.count <= 1 ? " is-last" : ""}">${esc(lastNote)} · ${esc(T("repos.memberCount", {n: r.count}))}</span>
    </label>`;
  }).join("");
  box.querySelectorAll(".repos-row input").forEach(cb => cb.onchange = () => toggleUserRepo(cb));
}

async function refreshUserRepos() {
  const ctx = state.userRepos;
  if (!ctx) return;
  let users, memberLists;
  try {
    [users, memberLists] = await Promise.all([
      api("/api/users"),
      Promise.all(ctx.rows.map(r => api("/api/members?project=" + encodeURIComponent(r.code)))),
    ]);
  } catch (e) { return toast(e.message, true); }
  state.users = users;
  ctx.rows.forEach((r, i) => {
    const ms = memberLists[i] || [];
    r.member = ms.some(m => m.name === ctx.name);
    r.count = ms.length;
  });
  renderUserRepos();
}

async function toggleUserRepo(cb) {
  const ctx = state.userRepos;
  const rowEl = cb.closest(".repos-row");
  const row = ctx && rowEl ? ctx.rows.find(r => r.code === rowEl.dataset.code) : null;
  if (!ctx || !row) return;
  const want = cb.checked;
  if (!want) {
    const reason = repoRemoveBlockReason(row.count, row.name, ctx.name);
    if (reason) {
      cb.checked = true;
      showRepoErr(reason);
      toast(reason, true);
      return;
    }
  }
  cb.disabled = true;
  showRepoErr("");
  try {
    if (want) await api("/api/member", {project: row.code, name: ctx.name});
    else await api("/api/member/remove", {project: row.code, name: ctx.name});
    await refreshUserRepos();
    toast(T(want ? "repos.added" : "repos.removed", {name: row.name}));
  } catch (e) {
    cb.checked = !want;
    cb.disabled = false;
    showRepoErr(e.message);
    toast(e.message, true);
  }
}

function closeUserRepos() {
  $("#userReposDlg").hidden = true;
  state.userRepos = null;
  showRepoErr("");
  renderSettingsUsers();
}

/* 台账 #36：给某个成员的 Agent 提示词 —— 复制后发给它，让它把身份与卡片纪律写进
   自己的全局指令文件（公共注入模板没法表达「你是谁」，所以这段由用户逐 agent 转发）。
   台账 #79（2026-12-19 用户定）：不自动注入 harness 原则文件，把卡片纪律完整写进这段提示词。
   globalUse：勾选「全局使用该身份」→ 这个名字对所有 BugTavern 仓库生效，
   不用再往每个仓库的 AGENTS.md 重复写。
   userName：设置里保存的用户名（汇报对象 / --owner 的值），空则用「用户的名字」占位。 */
function memberAgentPrompt(name, code, globalUse, userName) {
  const owner = String(userName || "").trim() || T("prompt.member.ownerFallback");
  // 2026-12-23 复核：命令参数位置（--as / -p / --owner）含空格时加双引号；
  // 展示文本（「名字」/ 仓库名 / 汇报对象）保持原样；cmd / PowerShell / Git Bash 都认双引号。
  const q = (v) => {
    const s = String(v == null ? "" : v);
    if (!s) return '""';
    return /[\s"'&|<>()^%!;$`*?\[\]{}#~\\]/.test(s)
      ? '"' + s.replace(/"/g, '\\"') + '"' : s;
  };
  const nameQ = q(name);
  // 设置里没填用户名时 owner 是本地化占位文字，保持原样不当作真实名字加引号
  const ownerQ = String(userName || "").trim() ? q(owner) : owner;
  // 台账 #86 续：整段提示词 / 作用域说明随界面语言（zh-CN / zh-TW / en），命令标志与状态码不变
  const where = globalUse ? T("prompt.member.whereGlobal")
    : (code ? T("prompt.member.whereRepo", {code}) : T("prompt.member.whereUnspecified"));
  const repo = (globalUse || !code) ? T("prompt.member.repoPlaceholder") : q(code);
  const scope = globalUse ? T("prompt.member.scopeGlobal")
    : (code ? T("prompt.member.scopeRepo", {code}) : T("prompt.member.scopeUnspecified"));
  return T("prompt.member.body", {name, nameQ, where, repo, scope, owner, ownerQ});
}

function renderMemberPrompt() {
  const dlg = $("#promptdlg");
  if (dlg.dataset.member) $("#promptTitle").textContent = T("prompt.title", {name: dlg.dataset.member});
  $("#promptText").value = memberAgentPrompt(
    dlg.dataset.member || "", dlg.dataset.code || "", $("#promptGlobal").checked, state.userName);
}

/* 台账 #84 跟进（2026-12-20 23:16 用户定）：「全局使用该身份」默认值按打开来源定 ——
   仓库设置里成员右键打开 → 默认不勾选（只写这个仓库，要用全局需主动勾选）；
   软件设置 → 用户管理里右键打开 → 默认勾选（全局身份）。纯函数，node 可实测。 */
function promptGlobalDefault(from) {
  return from !== "repo";
}

function openMemberPrompt(name, from) {
  const p = state.setting;
  const code = from === "repo"
    ? ((p && p.code) || state.project || "")
    : (state.project || "");
  const dlg = $("#promptdlg");
  dlg.dataset.member = name;
  dlg.dataset.code = code;
  dlg.dataset.from = from || "user";
  $("#promptGlobal").checked = promptGlobalDefault(from);
  $("#promptTitle").textContent = T("prompt.title", {name});
  renderMemberPrompt();
  dlg.hidden = false;
  setTimeout(() => $("#promptCopy").focus(), 30);
}

async function copyMemberPrompt() {
  const ta = $("#promptText");
  const text = ta.value || "";
  try {
    await navigator.clipboard.writeText(text);
    toast(T("prompt.copied"));
  } catch (e) {
    ta.select();
    try { document.execCommand("copy"); toast(T("prompt.copiedShort")); }
    catch (e2) { toast(T("prompt.copyFailed"), true); }
  }
}

async function addSetTagInline() {
  const p = state.setting;
  if (!p) return;
  const res = await askTwo(T("tag.newTitle"), T("tag.newMsg"),
    {placeholder: T("tag.namePlaceholder"), okText: T("common.create"), maxLength: 20});
  if (res === null) return;
  const name = res.text, desc = res.desc;
  if (!name) return toast(T("tag.nameRequired"), true);
  if (!validTag(name)) return toast(T("tag.nameRule"), true);
  if (!desc) return toast(T("tag.descRequired"), true);
  try {
    await api("/api/tag", { project: p.code, name, description: desc });
    toast(T("tag.created", {name}));
    await renderSettingsTags();
    await refreshSettingAgentsPreview();
    if (state.project === p.code) await loadTags();
  } catch (e) { toast(e.message, true); }
}

async function removeSetTagInline(name) {
  const p = state.setting;
  if (!p) return;
  const ok = await askConfirm(T("tag.deleteTitle"),
    T("tag.deleteMsg", {name}) + "\n" + T("tag.deleteInUseHint"),
    {okText: T("common.delete"), danger: true});
  if (!ok) return;
  try {
    await api("/api/tag/remove", { project: p.code, name });
    toast(T("tag.deleted", {name}));
    await renderSettingsTags();
    await refreshSettingAgentsPreview();
    if (state.project === p.code) { if (state.tag === name) state.tag = ""; await loadTags(); await loadBoard(); }
  } catch (e) { toast(e.message, true); }
}

/* ---------- #8 设置清单拖动排序：拖完立即按新顺序落库 ---------- */
/* #12 修复：同一行 chips 的中心 y 几乎相同，光标在「缝隙」里时按 x 判定插到谁前/后，
   落在 chip 上则按左右半边判定，不再只能拖到最前 / 最后 */
function dropPosition(box, x, y) {
  const chips = [...box.querySelectorAll(".typechip:not(.dragging)")];
  if (!chips.length) return { el: null, before: false };
  const hit = document.elementFromPoint(x, y);
  const under = hit && hit.closest ? hit.closest(".typechip") : null;
  let el = under && chips.includes(under) ? under : null;
  if (!el) {
    let bestD = Infinity;
    for (const cand of chips) {
      const r = cand.getBoundingClientRect();
      const dx = x - (r.left + r.width / 2);
      const dy = y - (r.top + r.height / 2);
      const d = dx * dx + dy * dy;
      if (d < bestD) { bestD = d; el = cand; }
    }
  }
  const r = el.getBoundingClientRect();
  const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  const before = Math.abs(x - cx) >= Math.abs(y - cy) ? x < cx : y < cy;
  return { el, before };
}

function makeSortable(box, onReorder) {
  if (!box || box._sortable) return;
  box._sortable = true;
  let dragEl = null;
  box.addEventListener("dragstart", e => {
    const ch = e.target.closest && e.target.closest(".typechip");
    if (!ch) return;
    dragEl = ch;
    ch.classList.add("dragging");
    try { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", ch.dataset.name || ""); } catch (err) { /* 老壳没有 dataTransfer */ }
  });
  box.addEventListener("dragend", () => {
    if (dragEl) { dragEl.classList.remove("dragging"); dragEl = null; }
  });
  box.addEventListener("dragover", e => {
    if (!dragEl) return;
    e.preventDefault();
    try { e.dataTransfer.dropEffect = "move"; } catch (err) { /* 同上 */ }
    const pos = dropPosition(box, e.clientX, e.clientY);
    if (!pos.el || pos.el === dragEl) return;
    if (pos.before) box.insertBefore(dragEl, pos.el);
    else box.insertBefore(dragEl, pos.el.nextSibling);
  });
  box.addEventListener("drop", e => {
    if (!dragEl) return;
    e.preventDefault();
    const names = [...box.querySelectorAll(".typechip")].map(x => x.dataset.name).filter(Boolean);
    if (names.length) onReorder(names);
  });
}

async function reorderSettings(kind, names) {
  const p = state.setting;
  if (!p) return;
  try {
    await api("/api/" + kind + "/reorder", { project: p.code, order: names });
    if (kind === "tag" && state.project === p.code) await loadTags();
  } catch (e) { toast(e.message, true); }
  renderSettingsTypes(); renderSettingsTags(); renderSettingsMembers();
  if (kind === "tag" || kind === "type") await refreshSettingAgentsPreview();
}


async function removeTypeInline(name) {
  const p = state.setting;
  if (!p) return;
  const ok = await askConfirm(T("type.deleteTitle"), T("type.deleteMsg", {name}),
    {okText: T("common.delete"), danger: true});
  if (!ok) return;
  try {
    await api("/api/type/remove", { project: p.code, name });
    toast(T("type.deleted", {name}));
    await renderSettingsTypes();
    await refreshSettingAgentsPreview();
  } catch (e) { toast(e.message, true); }
}

/* ---------- 台账 #84：仓库成员（仓库设置里；只能从用户池里加 / 减，至少保留一个） ---------- */
async function renderSettingsMembers() {
  const p = state.setting;
  const box = $("#setMembers");
  if (!p || !box) return;
  const list = await fetchMembers(p.code);
  state.repoMembers = list;
  const last = list.length <= 1;
  box.innerHTML = list.map(m => userChipHtml(m, {inRepo: true, last})).join("")
    || `<span class="hint">${esc(T("member.none"))}</span>`;
  box.querySelectorAll(".rmmember").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    removeMemberInline(b.dataset.member);
  });
  // 台账 #84：右键成员 —— 只有 AI Agent 用户才有「查看提示词…」；改名 / 改类型在用户池里（全局同步）
  box.querySelectorAll(".userchip").forEach(ch => ch.oncontextmenu = ev => {
    ev.preventDefault(); ev.stopPropagation();
    openChipMenu(ev, "member", ch.dataset.name);
  });
}

/* 台账 #84：仓库里不再能凭空新建用户名 —— 只能从用户池里挑一位已有的加进来 */
async function pickMemberFromPool() {
  const p = state.setting;
  if (!p) return;
  const have = new Set((state.repoMembers || []).map(m => m.name));
  const pool = await fetchUsers();
  state.users = pool;
  const options = pool.filter(u => !have.has(u.name)).map(u => ({
    value: u.name,
    label: u.name + (u.self ? T("user.selfSuffix") : ""),
    hint: T(u.kind === "agent" ? "userkind.agent" : "userkind.user"),
  }));
  if (!options.length) {
    return toast(T(pool.length ? "member.allAlreadyIn" : "member.poolEmpty"), true);
  }
  const res = await askPick(T("member.pickTitle"), T("member.pickMsg"), options);
  if (!res || !res.choice) return;
  try {
    await api("/api/member", { project: p.code, name: res.choice });
    toast(T("member.added", {name: res.choice}));
    await renderSettingsMembers();
    if (state.project === p.code) await refreshNewMembers();
  } catch (e) { toast(e.message, true); }
}

async function removeMemberInline(name) {
  const p = state.setting;
  if (!p) return;
  if ((state.repoMembers || []).length <= 1) {
    return toast(T("member.cannotRemoveLast", {name}), true);
  }
  const ok = await askConfirm(T("member.removeTitle"), T("member.removeMsg", {name, repo: p.name}),
    {okText: T("common.remove"), danger: true});
  if (!ok) return;
  try {
    await api("/api/member/remove", { project: p.code, name });
    toast(T("member.removed", {name}));
    await renderSettingsMembers();
    if (state.project === p.code) await refreshNewMembers();
  } catch (e) { toast(e.message, true); }
}

async function pickDir() {
  try {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.pick_folder) {
      const d = await window.pywebview.api.pick_folder();
      if (d) $("#projForm").db.value = d;
    } else {
      toast(T("error.noFolderPicker"), true);
    }
  } catch (e) { toast(e.message, true); }
}

function agentsPathOf(dir) {
  return String(dir || "").replace(/[\\/]+$/, "") + "/AGENTS.md";
}

async function pickRepoDir() {
  try {
    const a = window.pywebview && window.pywebview.api;
    if (!a || !a.pick_folder) return toast(T("error.typePathInBrowser"), true);
    const d = await a.pick_folder();
    if (d) $("#projForm").repo.value = d;
  } catch (e) { toast(e.message, true); }
}

async function pickSetRepo() {
  try {
    const a = window.pywebview && window.pywebview.api;
    if (!a || !a.pick_folder) return toast(T("error.typePathInBrowser"), true);
    const start = ($("#setRepo")?.value || state.setting?.repo || "").trim();
    const d = await a.pick_folder(start);
    if (d) {
      $("#setRepo").value = d;
      state.agentsMd = agentsPathOf(d);
      updateAgentsHint();
      $("#agentsState").textContent = T("repoSettings.willInject");
    }
  } catch (e) { toast(e.message, true); }
}

async function submitProject(ev) {
  ev.preventDefault();
  const fd = new FormData(ev.target);
  const name = String(fd.get("name") || "").trim();
  if (!name) return toast(T("error.repoNameEmpty"), true);
  try {
    const p = await api("/api/project", {
      name, db: String(fd.get("db") || "").trim(),
      repo: String(fd.get("repo") || "").trim(),
    });
    closeProject();
    state.project = p.code; state.tag = "";
    toast(p.agents_md ? T("newRepo.createdInjected") : T("newRepo.created", {name: p.name}));
    await loadProjects();
    await loadTags();
    await loadBoard();
  } catch (e) { toast(e.message, true); }
}

/* ---------- 导入已有文件夹（Obsidian 式：链接 / 取消链接） ---------- */
function openImport() {
  $("#impModal").hidden = false;
  $("#impForm").reset();
  $("#impForm").dir?.focus?.();
}
function closeImport() { $("#impModal").hidden = true; }

async function pickImportDir() {
  try {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.pick_folder) {
      const d = await window.pywebview.api.pick_folder();
      if (d) $("#impForm").dir.value = d;
    } else {
      toast(T("error.typeFolderPathInBrowser"), true);
    }
  } catch (e) { toast(e.message, true); }
}

async function submitImport(ev) {
  ev.preventDefault();
  const fd = new FormData(ev.target);
  const dir = String(fd.get("dir") || "").trim();
  if (!dir) return toast(T("error.folderRequired"), true);
  try {
    const p = await api("/api/project/import", {
      dir,
    });
    closeImport();
    state.project = p.code; state.tag = "";
    toast(T("importRepo.done", {name: p.name}));
    await loadProjects();
    await loadTags();
    await loadBoard();
  } catch (e) { toast(e.message, true); }
}

function fillNewProjectSelect() {
  const sel = $("#newProject");
  if (!sel) return;
  const cur = state.project || (state.projects.length === 1 ? state.projects[0].code : "");
  sel.innerHTML = (state.projects.length
      ? `<option value="">${esc(T("newCard.pickRepo"))}</option>`
      : `<option value="">${esc(T("newCard.noRepo"))}</option>`) +
    state.projects.map(p => `<option value="${esc(p.code)}">${esc(p.name)}</option>`).join("");
  sel.value = state.projects.some(p => p.code === cur) ? cur : "";
  syncPicker(sel);
}

function openNew() {
  if (!state.projects.length) { toast(T("error.createRepoFirst"), true); openProject(); return; }
  $("#modal").hidden = false;
  const form = $("#form");
  form.reset();
  state.newSpark = false;
  form.classList.remove("spark-new");
  $("#newSpark").classList.remove("on");
  state.newPending = [];
  renderAllPending();
  fillNewProjectSelect();
  /* 台账 #46：记住上一次建卡选的优先级 / 指派给；不想用就手动改 */
  try {
    const p = localStorage.getItem("bt_new_priority") || "";
    if (p && [...form.priority.options].some(o => o.value === p)) form.priority.value = p;
    const o = localStorage.getItem("bt_new_owner") || "";
    /* 台账 #77（2026-12-15 用户）：不再有「不指派」——上次指派给了别人就沿用那个人，
       没有记忆（或记忆是空的）就默认当前用户自己 */
    form.owner.value = o || state.userName || "";
  } catch (e) { /* localStorage 被禁用就忽略 */ }
  /* 台账 #51：上面直接改了原生 select 的值，增强下拉的显示层要再同步一次，
     不然界面上显示「未定」、提交出去却是记忆里的 P1 */
  refreshPickers(form);
  form.due.value = todayISO();
  // 台账 BugTavern #25：拖大的描述框在重新打开时回到默认高度（尺寸不持久化）
  const descTa = form.querySelector('textarea[name="description"]');
  if (descTa) { descTa.style.height = ""; descTa.style.width = ""; }
  refreshNewTypes();
  refreshNewTags();
  refreshNewMembers();
  form.title?.focus?.();
}
function closeNew() {
  $("#modal").hidden = true;
  $("#form").reset();
  state.newPending = [];
  renderAllPending();
}

/* 台账 #73：新建卡片的灵感开关 —— 选中后只提交仓库 / 标题 / 描述。 */
function toggleNewSpark() {
  state.newSpark = !state.newSpark;
  const form = $("#form");
  const btn = $("#newSpark");
  form.classList.toggle("spark-new", state.newSpark);
  btn.classList.toggle("on", state.newSpark);
  btn.setAttribute("aria-pressed", state.newSpark ? "true" : "false");
}

async function submitNew(ev) {
  ev.preventDefault();
  const fd = new FormData(ev.target);
  const body = Object.fromEntries([...fd.entries()].filter(([, v]) => String(v).trim() !== ""));
  const spark = !!state.newSpark;
  if (!body.project) return toast(T("error.pickRepoFirst"), true);
  if (!spark && !body.kind) return toast(T("error.pickTypeFirst"), true);
  /* 台账 #77（2026-12-15 用户）：除 Spark 灵感卡外，每张卡都要有指派对象 */
  if (!spark && !String(body.owner || "").trim()) {
    const oi = $("#form").owner;
    if (oi) oi.focus();
    return toast(T("newCard.ownerRequired"), true);
  }
  if (spark) {
    body.spark = true;
    body.tags = [];
    body.files = [];
  } else {
    body.tags = checkedNames($("#newTags"));
    body.files = state.newPending.map(f => ({ name: f.name, mime: f.mime, data: f.b64 }));
  }
  try {
    const it = await api("/api/item", body);
    /* 台账 #46：成功建卡后记住这次的优先级 / 指派给 */
    try {
      localStorage.setItem("bt_new_priority", String(body.priority || ""));
      localStorage.setItem("bt_new_owner", String(body.owner || ""));
    } catch (e) { /* 忽略 */ }
    closeNew(); toast(T(spark ? "newCard.sparkSaved" : "newCard.saved", {id: it.id}));
    /* 台账 #70：新建卡的小虫汇聚进场（先做一版看效果） */
    state.swarmInKey = `${it.project}:${it.id}`;
    /* 台账 TT#20：建完不再自动打开详情，让新卡自己滑进列表（软刷新差量动画） */
    if (state.view === "week") { await loadWeek(); }
    else { await softRefresh({force: true}); }
    refreshMineCount();                 // 台账 #62：新建的卡指派给我时要进徽标
  } catch (e) { toast(e.message, true); }
}

/* ---------- 绑定 ---------- */
function bind() {
  enhanceAllSelects();
  setupOwnerCombos();
  document.addEventListener("click", () => { closePickers(); closeAttMenu(); closeChipMenu(); closeOwnerMenus(); });
  window.addEventListener("scroll", ev => {
    const t = ev.target;
    if (t && t.closest && t.closest(".selmenu")) return;   // 菜单自己滚动别关
    closePickers();
  }, true);
  window.addEventListener("resize", () => closePickers());
  $("#q").oninput = debounce(() => { state.q = $("#q").value.trim(); loadBoard(); }, 220);
  // 台账 #52：搜索栏有字时右侧显示清空按钮
  {
    const q = $("#q"), qc = $("#qClear");
    const qSync = () => { if (qc) qc.hidden = !q.value; };
    q.addEventListener("input", qSync);
    if (qc) qc.onclick = () => {
      q.value = ""; qSync(); q.focus();
      if (state.q) { state.q = ""; loadBoard(); }
    };
    qSync();
  }
  $("#newBtn").onclick = openNew;
  $("#newSpark").onclick = toggleNewSpark;
  $("#addProj").onclick = openProject;
  $("#toImport").onclick = () => { closeProject(); openImport(); };
  $("#addTag").onclick = addTag;
  $("#form").project.addEventListener("change", () => {
    refreshNewTypes(); refreshNewTags(); refreshNewMembers();
  });
  $("#cancelProj").onclick = closeProject;
  $("#pickDir").onclick = pickDir;
  $("#pickRepo").onclick = pickRepoDir;
  $("#pickSetRepo").onclick = pickSetRepo;
  $("#pickAgentsFile").onclick = pickAgentsFile;
  $("#uninjectAgents").onclick = uninjectAgentsFromSettings;
  $("#reinjectAgents").onclick = reinjectAgentsFromSettings;
  $("#copyAgentsPreview").onclick = copyAgentsPreview;
  $("#saveLedgerTpl").onclick = saveLedgerTpl;
  $("#resetLedgerTpl").onclick = resetLedgerTpl;
  $("#autostartToggle").onclick = onToggleAutostart;
  $("#createShortcut").onclick = onCreateShortcut;
  $("#agentsSyncClose").onclick = () => { $("#agentsSyncDlg").hidden = true; };
  $("#agentsSyncRetryAll").onclick = retryAllAgentsSync;
  /* #22/#23 可折叠设置块：点标题展开 / 收起；aria-expanded 跟着同步（读屏 / 键盘能知道展开没） */
  document.querySelectorAll(".foldsec[data-fold]").forEach(sec => {
    const head = sec.querySelector(".foldhead");
    const body = sec.querySelector(".foldbody");
    if (!head || head._foldBound) return;
    head._foldBound = true;
    const syncFold = () => {
      head.setAttribute("aria-expanded", body.hidden ? "false" : "true");
      sec.classList.toggle("open", !body.hidden);
    };
    syncFold();
    head.onclick = () => {
      body.hidden = !body.hidden;
      syncFold();
    };
  });
  $("#projForm").onsubmit = submitProject;
  $("#cancelImp").onclick = closeImport;
  $("#pickImpDir").onclick = pickImportDir;
  $("#impForm").onsubmit = submitImport;
  $("#cancelSet").onclick = closeProjectSettings;
  $("#delProj").onclick = deleteFromSettings;
  $("#addType").onclick = () => {
    const p = state.setting;
    if (p) createTypeInline(p.code, async () => {
      await renderSettingsTypes();
      await refreshSettingAgentsPreview();
    });
  };
  $("#applyTypeTpl").onclick = openTypeTemplates;
  $("#tplCancel").onclick = closeTypeTemplates;
  $("#tplNew").onclick = () => openTplEdit(null);
  $("#tplEdit").onclick = () => {
    const cur = state.templates[state.tplCur];
    if (cur && !cur.builtin) openTplEdit(cur);
  };
  $("#tplDel").onclick = deleteTypeTemplate;
  $("#tplApply").onclick = applyTypeTemplate;
  $("#tplAddRow").onclick = () => {
    const rows = readTplRows();
    rows.push({name: "", description: ""});
    renderTplEditRows(rows);
    const last = document.querySelector("#tplEditRows .tpl-row:last-child .tpl-rname");
    if (last) last.focus();
  };
  $("#tplEditCancel").onclick = closeTplEdit;
  $("#tplEditForm").onsubmit = submitTplEdit;
  $("#addSetTag").onclick = addSetTagInline;
  $("#addMember").onclick = pickMemberFromPool;     // 台账 #84：只能从用户池里加已有用户
  $("#addUser").onclick = addUserInline;            // 台账 #84：设置 → 用户管理 → 新增用户
  /* #8 拖动排序：类型 / 标签 / 成员三块清单 */
  makeSortable($("#setTypes"), names => reorderSettings("type", names));
  makeSortable($("#setTags"), names => reorderSettings("tag", names));
  makeSortable($("#setMembers"), names => reorderSettings("member", names));
  $("#projSetForm").onsubmit = submitProjectSettings;
  $("#cancelNew").onclick = closeNew;
  $("#form").onsubmit = submitNew;
  /* #7 建卡带附件：粘贴 / 拖拽 / 选文件，和详情更新同一套 pending */
  $("#newPick").addEventListener("change", ev => {
    addFiles([...ev.target.files], state.newPending);
    ev.target.value = "";
  });
  $("#newPick").addEventListener("click", ev => {
    if (nativePickFiles(state.newPending)) ev.preventDefault();
  });
  $("#form").addEventListener("paste", ev => onPaste(ev, state.newPending));
  $("#form").addEventListener("dragover", ev => ev.preventDefault());
  $("#form").addEventListener("drop", ev => onDrop(ev, state.newPending));

  /* 深色对话框 */
  $("#dlgOk").onclick = () => settleDialog(true);
  $("#dlgCancel").onclick = () => settleDialog(false);
  $("#dialog").onclick = ev => { if (ev.target.id === "dialog") settleDialog(false); };
  $("#dialog").addEventListener("keydown", ev => {
    if (ev.key === "Enter") {
      if (isImeEnter(ev)) return;             // 中文输入法选字按的 Enter 不算提交
      ev.preventDefault(); ev.stopPropagation(); settleDialog(true);
    } else if (ev.key === "Escape") { ev.stopPropagation(); settleDialog(false); }
  });

  /* 内置看图：缩放 / 拖动 / 左右翻图 / 右键附件菜单 */
  $("#vclose").onclick = closeViewer;
  $("#viewer").onclick = ev => {
    if (ev.target.id === "viewer" || ev.target.classList.contains("vstage")) closeViewer();
  };
  $("#vprev").onclick = ev => { ev.stopPropagation(); viewerStep(-1); };
  $("#vnext").onclick = ev => { ev.stopPropagation(); viewerStep(1); };
  $("#vzoomOut").onclick = () => setViewerZoom(viewerState.zoom / 1.25);
  $("#vzoomIn").onclick = () => setViewerZoom(viewerState.zoom * 1.25);
  $("#vzoomPct").onclick = resetViewerZoom;
  $("#vreset").onclick = resetViewerZoom;
  $("#vimg").addEventListener("pointerdown", viewerDragStart);
  $("#vimg").addEventListener("dragstart", ev => ev.preventDefault());
  $("#vimg").ondblclick = resetViewerZoom;
  window.addEventListener("pointermove", viewerDragMove);
  window.addEventListener("pointerup", viewerDragEnd);
  window.addEventListener("pointermove", moveSplitter);
  window.addEventListener("pointerup", endSplitterDrag);
  window.addEventListener("pointercancel", endSplitterDrag);
  $("#viewer").addEventListener("wheel", ev => {
    if ($("#viewer").hidden) return;
    ev.preventDefault();
    setViewerZoom(viewerState.zoom * (ev.deltaY < 0 ? 1.12 : 1 / 1.12));
  }, {passive: false});
  $("#attmenu").querySelectorAll("button").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    const t = attMenuTarget;
    closeAttMenu();
    if (!t) return;
    if (b.dataset.act === "download") downloadAttachment(t.url);
    else if (t.project && t.id) revealAttachment(t.project, t.id);
  });
  $("#chipmenu").querySelectorAll("button").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    const t = chipMenuTarget;
    closeChipMenu();
    if (!t) return;
    if (b.dataset.act === "prompt") openMemberPrompt(t.name, t.inRepo ? "repo" : "user");
    else if (b.dataset.act === "desc") editCatalogDesc(t.kind, t.name);
    else if (b.dataset.act === "kind") toggleUserKind(t.name, t.userKind);
    else if (b.dataset.act === "repos") openUserRepos(t.name);   // 台账 #84 跟进：只在软件设置里出现
    else if (b.dataset.act === "unassign") removeMemberInline(t.name);
    else renameCatalogInline(t.kind, t.name);
  });
  // 台账 #36：成员提示词小窗（复制发给 agent / 关闭 / 全局身份选项）
  $("#promptCopy").onclick = copyMemberPrompt;
  $("#promptGlobal").onchange = renderMemberPrompt;
  $("#promptClose").onclick = () => { $("#promptdlg").hidden = true; };
  // 台账 #84 跟进：管理某个用户的所在仓库（软件设置 → 用户管理右键）
  $("#reposClose").onclick = closeUserRepos;
  $("#userReposDlg").onclick = ev => { if (ev.target.id === "userReposDlg") closeUserRepos(); };
  document.querySelectorAll(".tabs button").forEach(b => b.onclick = () =>
    switchView(b.dataset.view, {resetFilters: true}));
  $("#settingsBtn").onclick = () => switchView("settings");
  $("#restartApp").onclick = onRestartApp;
  $("#saveUserName").onclick = saveUserName;
  $("#userLocale").onchange = onLocaleChange;    // 台账 #85：界面语言（选中即保存并立即生效）
  $("#userName").addEventListener("keydown", ev => {
    if (isImeEnter(ev)) return;
    if (ev.key === "Enter") { ev.preventDefault(); saveUserName(); }
  });
  $("#reloadUI").onclick = () => location.reload();
  // 台账 #27/#41：定时自动刷新（秒，0=关，存 localStorage；没设过 = 默认 300 秒）
  // #41：不再 location.reload()，改成 softRefresh() —— 只拉数据、按差量动画面板。
  const autoReloadIn = $("#autoReloadIn");
  const AUTO_RELOAD_DEFAULT = 300;
  const autoReloadSecs = () => {
    const raw = localStorage.getItem("bt_autoreload_s");
    if (raw === null) return AUTO_RELOAD_DEFAULT;
    const v = parseInt(raw || "0", 10);
    return Number.isFinite(v) ? Math.min(3600, Math.max(0, v)) : AUTO_RELOAD_DEFAULT;
  };
  let autoReloadTimer = null;
  const scheduleAutoReload = () => {
    if (autoReloadTimer) { clearInterval(autoReloadTimer); autoReloadTimer = null; }
    const v = autoReloadSecs();
    if (!v) return;
    autoReloadTimer = setInterval(() => { softRefresh(); }, v * 1000);
  };
  autoReloadIn.value = autoReloadSecs() || "";
  autoReloadIn.onchange = () => {
    const v = Math.min(3600, Math.max(0, parseInt(autoReloadIn.value, 10) || 0));
    localStorage.setItem("bt_autoreload_s", String(v));
    autoReloadIn.value = v || "";
    scheduleAutoReload();
  };
  scheduleAutoReload();
  $("#quitApp").onclick = onQuitApp;
  $("#openDataDir").onclick = onOpenDataDir;
  document.addEventListener("keydown", e => {
    /* 台账 #64：看图时 ←/→ 翻上一张 / 下一张（不抢输入框） */
    if (!$("#viewer").hidden && !/input|textarea|select/i.test(document.activeElement.tagName)) {
      if (e.key === "ArrowLeft") { e.preventDefault(); viewerStep(-1); return; }
      if (e.key === "ArrowRight") { e.preventDefault(); viewerStep(1); return; }
    }
    if (e.key === "Escape") {
      if (!$("#attmenu").hidden) { closeAttMenu(); return; }
      if (!$("#chipmenu").hidden) { closeChipMenu(); return; }
      if (!$("#userReposDlg").hidden) { closeUserRepos(); return; }
      if (!$("#agentsSyncDlg").hidden) { $("#agentsSyncDlg").hidden = true; return; }
      if (!$("#promptdlg").hidden) { $("#promptdlg").hidden = true; return; }
      if (!$("#viewer").hidden) { closeViewer(); return; }
      if (!$("#dialog").hidden) { settleDialog(false); return; }
      if (document.querySelector(".selmenu:not([hidden])")) { closePickers(); return; }
      if (document.querySelector(".ownmenu:not([hidden])")) { closeOwnerMenus(); return; }
      if (!$("#tplEditModal").hidden) { closeTplEdit(); return; }
      if (!$("#tplModal").hidden) { closeTypeTemplates(); return; }
      if (state.view === "settings") { switchView("board"); return; }
      closeNew(); closeProject(); closeImport(); closeProjectSettings(); closeDetail();
    }
    const typing = /input|textarea|select|button/i.test(document.activeElement.tagName);
    const anyModal = !$("#modal").hidden || !$("#projModal").hidden || !$("#impModal").hidden ||
      !$("#projSetModal").hidden || !$("#tplModal").hidden || !$("#tplEditModal").hidden ||
      !$("#userReposDlg").hidden || !$("#promptdlg").hidden || !$("#agentsSyncDlg").hidden ||
      !$("#dialog").hidden || !$("#viewer").hidden;
    if (e.key === "n" && !typing && !anyModal && state.view === "board") openNew();
  });
}

function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

boot().catch(e => toast(T("load.bootFailed", {msg: e.message}), true));
