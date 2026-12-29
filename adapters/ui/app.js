/* BugTavern 面板：只做展示与转发，说明全在 core（状态可去哪以 /api/meta 的 transitions 为准）*/
const $ = (s, r = document) => r.querySelector(s);
/*弹窗每次打开把中间滚动区回到顶部（标题 / 底部按钮固定不滚）*/
function resetSheetScroll(sel) {
  const root = typeof sel === "string" ? $(sel) : sel;
  const body = root && root.querySelector ? root.querySelector(".sheet-body") : null;
  if (body) body.scrollTop = 0;
}
const state = {
  meta: null, projects: [], project: "", status: "", q: "", tag: "", tags: [],
// 周报自定义时间段（空 = 本周）；每次点顶部页签进周报都复位为空
  weekStart: "", weekEnd: "", weekSeq: 0,
  items: [], mine: [], mineCount: 0, cur: null, curTags: [], curTypes: [], curMembers: [], view: "board", pending: [],
  users: [], repoMembers: [], userRepos: null,   // 全局用户池 / 当前仓库成员 / 右键「管理所在仓库」弹窗数据
  newPending: [],
  tlAll: false, setting: null, newKind: "", editKind: "", userName: "", dinfoOpen: false,
  collapsed: {update: true, timeline: false, desc: false}, maxSec: null, preMax: null,
  uninjectPending: false, ledgerDefault: "", swarmInKey: "", agentsMd: "",
  newSpark: false, counts: null, detailWide: false, uiCodeAtBoot: "",
  templates: [], tplMax: 64, tplCur: 0, tplEditingOriginal: "",
// （三语界面）：当前界面语言（规范码 zh-CN / zh-TW / en）；设置页上随语言变的文字的状态
  locale: "zh-CN", ledgerTitleKey: "ledger.titleDefault", ledgerCustom: false, health: {},
// 界面语言保存队列 —— confirmed=最近确认落盘的语言，want=最后一次选择
  localeSave: { confirmed: "zh-CN", want: "zh-CN", busy: false },
// Windows 集成状态 / 切语言后 AGENTS.md 同步失败清单
  autostart: null, agentsSyncFailures: [],
  codeBarKind: "",
// 登录状态 / 系统管理员 / 数据目录信息 / 启动标记
  auth: null, appStarted: false, timersStarted: false, loginUsers: [], loginPicked: "",
  isSystemAdmin: false, systemAdmin: "", dataDirInfo: null, currentRole: "", hasPassword: false,
  adminLog: [], adminLogLoaded: false,
// 新建仓库默认父目录（软件目录下 REPOSITORY；从 /api/settings 取）
  defaultRepoParent: "",
// 登录页是否由「切换用户」打开（不结束当前会话）
  loginSwitching: false,
// 每次切换 / 退出递增；异步回填发现 epoch 变了就丢弃，不能把上一用户的数据画回来
  sessionEpoch: 0,
// 弹窗缓存代际 / 单次请求序号：防过期 types/tags/members/详情响应污染新用户或新仓库弹窗
  newModalSeq: 0, newTypesReq: 0, newTagsReq: 0, newMembersReq: 0,
  detailSeq: 0, detailTagsReq: 0,
// 新建卡片默认指派给的自动值（按当前用户 + 仓库隔离记忆）
  newOwnerAuto: "", newOwnerUser: "", newOwnerRepo: "",
};

const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
/*界面文案一律走三语键表 adapters/ui/i18n.json（运行时 adapters/ui/i18n.js）。
 T(键, 参数) 按当前语言取词，缺省简体 —— 现有文案一字不变。用户填的内容（标题 / 描述 / 名字 /
 自定义标签类型）永远原文显示，不经过 T。*/
const T = BTI18N.t;

/*角色短标（系统管理员 > 仓库管理员 > 普通用户 > AI Agent）
 非仓库上下文普通用户显示 user（用户）；悬停 title 用完整角色名称；三语走键表。*/
const ROLE_META = {
  system_admin: {short: "role.short.systemAdmin", full: "role.systemAdmin", cls: "sysadmin"},
  repo_admin: {short: "role.short.repoAdmin", full: "role.repoAdmin", cls: "admin"},
  member: {short: "role.short.member", full: "role.member", cls: "member"},
  agent: {short: "role.short.agent", full: "role.agent", cls: "agent"},
  user: {short: "role.short.user", full: "role.user", cls: "user"},
};
function roleShort(role) {
  const m = ROLE_META[role];
  return m ? T(m.short) : "";
}
function roleFull(role) {
  const m = ROLE_META[role];
  return m ? T(m.full) : "";
}
function roleBadgeHtml(role) {
  const m = ROLE_META[role];
  if (!m) return "";
  return `<i class="ukind ${m.cls}" title="${esc(T(m.full))}">${esc(T(m.short))}</i>`;
}
function globalUserRole(m) {
  if (!m) return "";
  if (m.system_admin) return "system_admin";
  return m.kind === "agent" ? "agent" : "user";
}
function repoMemberRole(m, systemAdmin) {
  if (!m) return "";
  if (m.system_admin || (systemAdmin && m.name === systemAdmin)) return "system_admin";
  if (m.admin) return "repo_admin";
  return m.kind === "agent" ? "agent" : "member";
}
function currentGlobalRole() {
  return state.isSystemAdmin ? "system_admin" : "user";
}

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

/* 合并说明：新条目只有一个 description；旧条目没迁移时把四个旧字段拼出来*/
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

/* ---------- 深色下拉：WebView2 的原生 select 弹层会闪白，改成按钮 + 深色菜单 ----------*/
function closePickers(except) {
  document.querySelectorAll(".selwrap").forEach(w => {
    if (w === except) return;
    const m = w.querySelector(".selmenu");
    const b = w.querySelector(".selbtn");
    if (m) m.hidden = true;
    if (b) b.setAttribute("aria-expanded", "false");
  });
}

/*选中项在菜单里上下滑动（先加速再减速）—— 点一项后选中框滑过去（DUR.menu），
 滑到位再收起菜单并还焦点；动效关闭时和原来一样立刻收起*/
function syncPicker(sel, slide) {
  const p = sel && sel._picker;
  if (!p) return;
  const cur = sel.options[sel.selectedIndex];
  p.btn.querySelector(".seltxt").textContent = cur ? cur.textContent : "";
  const from = frameBefore(p.menu);
  p.menu.innerHTML = [...sel.options].map((o, i) =>
    `<button type="button" role="option" data-v="${esc(o.value)}"${
      i === sel.selectedIndex ? ' class="on"' : ""}${o.disabled ? " disabled" : ""}>${
      esc(o.textContent)}</button>`).join("");
  p.menu.querySelectorAll("button").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    const next = b.dataset.v;
    const changed = next !== sel.value;
    sel.value = next;
    sel.dispatchEvent(new Event("change", { bubbles: true }));
    syncPicker(sel, changed);
    const menu = p.menu, btn = p.btn;
    const done = () => {
      closePickers();
      const ae = document.activeElement;
      if (!ae || ae === document.body || menu.contains(ae)) { try { btn.focus(); } catch (e) {} }
    };
    const slideAnim = menu._frame && menu._frame._mo;
    if (changed && slideAnim) setTimeout(done, DUR.menu);
    else done();
  });
  frameMenu(p.menu, from, !!slide);
}

/* 下拉菜单用 fixed：详情板块内部滚动后，absolute 菜单会被卡片裁掉*/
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
    if (on) {
      positionPicker(sel);
      frameMenu(menu, null, false);          // 打开时选中框直接贴住当前项（不滑）
    }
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

/* ---------- 深色对话框：替代 WebView2 原生 prompt / confirm（原生会带“127.0.0.1 显示”） ----------*/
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
    /*列表选择（从用户池添加已有用户）—— 点一项即选中，不需要「确定」*/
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
    /*类型二选一用原生 radio（accent-color 上色，不自造控件）*/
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
    resetSheetScroll("#dialog");
    modalEnter($("#dialog"));           // 从点击的控件处长出来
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
  modalExit($("#dialog"), () => {        // 原路缩回点击的控件，收完再复位内部区块
    $("#dlgListWrap").hidden = true;
    $("#dlgChoiceWrap").hidden = true;
    $("#dlgOk").hidden = false;
  });
  st.resolve(value);
}

function askText(title, message = "", opts = {}) {
  return showDialog({
    title, message, okText: opts.okText || T("common.ok"),
    input: {value: opts.value || "", placeholder: opts.placeholder || "",
            maxLength: opts.maxLength || 40},
  });
}

/*名字 + 一句简短描述（卡片类型 / 标签创建时用）；返回 {text, desc} 或 null*/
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

/*新增用户 —— 名字 + 类型（普通用户 / AI Agent）；返回 {text, choice} 或 null*/
function askUser(title, message = "", opts = {}) {
  return showDialog({
    title, message, okText: opts.okText || T("common.add"),
    input: {value: opts.value || "", placeholder: opts.placeholder || T("field.username"), maxLength: 40},
    choice: {label: T("field.type"), value: opts.kind || "user",
             options: [{value: "user", label: T("userkind.user")},
                       {value: "agent", label: T("userkind.agent")}]},
  });
}

/*从列表里挑一个（如「从用户池添加已有用户」）；返回 {choice} 或 null*/
function askPick(title, message, options, emptyText) {
  return showDialog({title, message,
                     list: {options: options || [], empty: emptyText || T("dialog.noOptions")}});
}

/* 中文输入法：选字时按的 Enter（isComposing / keyCode 229）不能当提交*/
function isImeEnter(ev) {
  return ev.key === "Enter" && (ev.isComposing || ev.keyCode === 229);
}

function askConfirm(title, message, opts = {}) {
  return showDialog({title, message, okText: opts.okText || T("common.ok"), danger: !!opts.danger});
}

function validTag(name) { return /^[^\s,，]{1,20}$/.test(name || ""); }
function validMember(name) { return /^[^\x00-\x1f,，]{1,40}$/.test(name || ""); }

/* ---------- 指派给：可下拉选仓库成员，也可直接手写临时名字 ----------*/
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
// 成员带类型（{name, kind}）；老调用方传字符串也认（按普通用户）
  if (input) input._members = (members || []).map(m => typeof m === "string"
    ? {name: m, kind: "user", role: "member"}
    : {name: m.name, kind: m.kind || "user", role: m.role || "", admin: !!m.admin,
       system_admin: !!m.system_admin});
}

/*新建卡片的「上次指派给」按当前用户 + 仓库隔离记忆。
 旧版共享键 bt_new_owner 不再读取，看到就清掉；已退出成员在成员清单回来后回退当前用户。*/
function newOwnerMemoryKey(user, repo) {
  const u = String(user || "").trim();
  const p = String(repo || "").trim();
  return u && p ? `bt_new_owner:v2:${encodeURIComponent(u)}:${encodeURIComponent(p)}` : "";
}

function readNewOwnerMemory(user, repo) {
  try {
    localStorage.removeItem("bt_new_owner");
    const key = newOwnerMemoryKey(user, repo);
    return key ? String(localStorage.getItem(key) || "").trim() : "";
  } catch (e) { return ""; }
}

function writeNewOwnerMemory(user, repo, owner) {
  try {
    localStorage.removeItem("bt_new_owner");
    const key = newOwnerMemoryKey(user, repo);
    if (key) localStorage.setItem(key, String(owner || "").trim());
  } catch (e) { /* localStorage 被禁用就忽略*/ }
}

function applyNewOwnerDefault(form) {
  if (!form || !form.owner) return;
  const user = state.userName || "";
  const repo = (form.project.value || "").trim();
  /*上次指派给了别人就沿用那个人，没有记忆（或记忆是空的）就默认当前用户自己*/
  const seed = readNewOwnerMemory(user, repo) || user;
  form.owner.value = seed;
  state.newOwnerAuto = seed;
  state.newOwnerUser = user;
  state.newOwnerRepo = repo;
}

function ownerNamesFromMembers(list) {
  return (list || []).map(m => typeof m === "string" ? m : ((m && m.name) || ""))
    .filter(Boolean);
}

/*自动默认指派对象不是本仓成员（如非成员系统管理员）时，回退到本仓管理员 / 首个成员*/
function fallbackOwnerFromMembers(list, prefer) {
  const names = ownerNamesFromMembers(list);
  const pref = String(prefer || "").trim();
  if (pref && names.includes(pref)) return pref;
  const adm = (list || []).find(m => m && typeof m === "object" && m.admin && m.name);
  if (adm && names.includes(adm.name)) return adm.name;
  return names[0] || "";
}

/*指派给下拉里的一项 —— 带角色短标*/
function ownerOptionHtml(m, current) {
  const name = typeof m === "string" ? m : m.name;
  const kind = typeof m === "object" && m && m.kind === "agent" ? "agent" : "user";
  const role = typeof m === "string" ? "member"
    : (m.role || (m.system_admin ? "system_admin"
      : (m.admin ? "repo_admin" : (kind === "agent" ? "agent" : "member"))));
  const labels = {
    system_admin: [T("role.short.systemAdmin"), T("role.systemAdmin"), "sysadmin"],
    repo_admin: [T("role.short.repoAdmin"), T("role.repoAdmin"), "admin"],
    member: [T("role.short.member"), T("role.member"), "member"],
    agent: [T("role.short.agent"), T("userkind.agentUser"), "agent"],
    user: [T("role.short.user"), T("role.user"), "user"],
  };
  const r = labels[role] || labels.member;
  return `<button type="button" data-v="${esc(name)}"${
    name === current ? ' class="on"' : ""}>${esc(name)}<i class="ukind ${r[2]}" title="${esc(r[1])}">${esc(r[0])}</i></button>`;
}

function renderOwnerMenu(wrap, slide) {
  const input = wrap.querySelector("input");
  const menu = wrap.querySelector(".ownmenu");
  if (!input || !menu) return;
  const members = input._members || [];
  const from = frameBefore(menu);
  menu.innerHTML = members.length
    ? members.map(m => ownerOptionHtml(m, input.value.trim())).join("")
    : `<span class="hint">${T("owner.noMembers")}</span>`;
  menu.querySelectorAll("button").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    const next = b.dataset.v;
    const changed = next !== input.value;
    input.value = next;
    input.dispatchEvent(new Event("change", { bubbles: true }));
    renderOwnerMenu(wrap, changed);
    const done = () => { closeOwnerMenus(); try { input.focus(); } catch (e) {} };
    const slideAnim = menu._frame && menu._frame._mo;
    if (changed && slideAnim) setTimeout(done, DUR.menu);
    else done();
  });
  frameMenu(menu, from, !!slide);
}

function setupOwnerCombo(wrap) {
  if (!wrap || wrap._ownBound) return;
  wrap._ownBound = true;
  const input = wrap.querySelector("input");
  const btn = wrap.querySelector(".ownbtn");
  const menu = wrap.querySelector(".ownmenu");
  if (!input || !btn || !menu) return;
  const setOpen = on => {
    if (on) closeOwnerMenus(menu);
    menu.hidden = !on;
    btn.setAttribute("aria-expanded", on ? "true" : "false");
    if (!on) return;
    const r = input.getBoundingClientRect();
    const below = window.innerHeight - r.bottom - 8;
    const above = r.top - 8;
    const up = below < 120 && above > below;
    menu.style.width = Math.round(r.width) + "px";
    menu.style.left = Math.round(r.left) + "px";
    menu.style.top = up ? "auto" : Math.round(r.bottom + 2) + "px";
    menu.style.bottom = up ? Math.round(window.innerHeight - r.top + 2) + "px" : "auto";
    menu.style.maxHeight = Math.max(80, Math.min(220, up ? above : below)) + "px";
    renderOwnerMenu(wrap);                 // 打开时选中框直接贴住当前指派对象（不滑）
  };
  btn.onclick = ev => { ev.stopPropagation(); setOpen(menu.hidden); };
  input.addEventListener("keydown", ev => { if (ev.key === "Escape") setOpen(false); });
}

function setupOwnerCombos(root = document) {
  root.querySelectorAll(".owncombo").forEach(setupOwnerCombo);
}

/* ---------- 内置看图：缩放 + 放大后拖动 + 同组图片左右翻 ----------*/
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
  try { ev.target.setPointerCapture(ev.pointerId); } catch (e) { /* 老 WebView 不支持下也能拖*/ }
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

/* ---------- 附件：左键打开所在文件夹并选中；右键菜单可下载 ----------*/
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

/* ---------- 标签 / 卡片类型 / 用户：右键 chip 打开菜单 ----------*/
let chipMenuTarget = null;

/*用户 / 仓库成员右键菜单里有哪些项（纯函数，node 可实测） ——
 只有 AI Agent 用户才有「查看提示词」；
 · 仓库设置里（inRepo）： —— 只留「查看提示词…」（仅 AI Agent）和
 「从本仓库移除」（非最后一个成员）；改名 / 改类型 / 管理所在仓库都只在软件设置里做；
 · 软件设置「用户管理」里（!inRepo）：改名、改类型（「我」不能改）、管理所在仓库…（所有用户都有）。*/
function userMenuActs(kind, opts) {
  const o = opts || {};
  const acts = [];
  if (kind === "agent") acts.push("prompt");
  if (o.inRepo) {
// 只有仓库管理员能移除其他成员（不能移除管理员自己）
    if (o.canManage !== false && !o.last && !o.isAdmin) acts.push("unassign");
    return acts;
  }
  acts.push("rename");
  if (!o.self) acts.push("kind");
  acts.push("repos");
  return acts;
}

/*用户 / 仓库成员 chip（角色短标 系管 / 仓管 / 成员 / AI；非仓库上下文普通用户=用户；
 悬停 title 是完整角色名称；管理员带标记；非管理员或管理员本人没有移除 ×）。
 函数内部自带角色表，便于 node 单测只抽这一个函数运行。*/
function userChipHtml(m, opts) {
  const o = opts || {};
  const name = String(m.name || "");
  const kind = m.kind === "agent" ? "agent" : "user";
  const role = m.role || (o.inRepo
    ? (m.system_admin ? "system_admin"
      : (m.admin ? "repo_admin" : (kind === "agent" ? "agent" : "member")))
    : (m.system_admin ? "system_admin" : (kind === "agent" ? "agent" : "user")));
  const roles = {
    system_admin: [T("role.short.systemAdmin"), T("role.systemAdmin"), "sysadmin"],
    repo_admin: [T("role.short.repoAdmin"), T("role.repoAdmin"), "admin"],
    member: [T("role.short.member"), T("role.member"), "member"],
    agent: [T("role.short.agent"), T("userkind.agentUser"), "agent"],
    user: [T("role.short.user"), T("role.user"), "user"],
  };
  const r = roles[role] || roles.user;
  const badge = m.self
    ? `<i class="ukind me" title="${T("userbadge.meTip")}">${T("userbadge.me")}</i>`
    : "";
  const roleBadge = `<i class="ukind ${r[2]}" title="${esc(r[1])}">${esc(r[0])}</i>`;
// 仓库里：管理员看其他非管理员成员才有移除 ×；用户池里：不是「我」才给删除
  const rmAllowed = o.inRepo
    ? (o.canManage !== false && !o.last && !m.admin && !m.self)
    : !m.self;
  const rm = rmAllowed
    ? (o.inRepo
      ? `<button type="button" class="rmtype rmmember" data-member="${esc(name)}" title="${T("chip.unassign")}">×</button>`
      : `<button type="button" class="rmtype rmuser" data-member="${esc(name)}" title="${T("user.removeFromPool")}">×</button>`)
    : "";
  const projects = (m.projects || []);
  const tip = o.inRepo
    ? T("user.inUseTip", {n: m.count || 0, kind: kind === "agent" ? T("userkind.agentSuffix") : ""})
    : (projects.length ? T("user.reposTip", {list: projects.join("、")})
      : T(kind === "agent" ? "userkind.agentNoRepo" : "userkind.userNoRepo"));
  const fullTip = r[1] + (tip ? " · " + tip : "");
  return `<span class="typechip userchip ${kind}" draggable="${o.inRepo && o.canManage !== false ? "true" : "false"}" data-name="${esc(name)}" data-kind="${kind}" data-role="${esc(role)}" title="${esc(fullTip)}">${esc(name)}${badge}${roleBadge}${rm}</span>`;
}

function userMenuTarget(kind, name) {
  const pool = state.users || [];
  const hit = pool.find(x => x.name === name) || {};
  if (kind !== "member") {
    return {userKind: hit.kind || "user", self: !!hit.self, inRepo: false};
  }
  const list = state.repoMembers || [];
  const m = list.find(x => x.name === name) || {};
  const canManage = !!(state.setting && state.setting.is_admin);
  return {userKind: m.kind || hit.kind || "user", self: !!hit.self,
          inRepo: true, last: list.length <= 1, isAdmin: !!m.admin, canManage};
}

function openChipMenu(ev, kind, name) {
  const m = $("#chipmenu");
  const isUser = kind === "user" || kind === "member";
  const t = isUser ? userMenuTarget(kind, name) : null;
  chipMenuTarget = Object.assign({kind, name}, t ? {userKind: t.userKind, inRepo: t.inRepo} : {});
// 用户 / 成员按 userMenuActs 显示项；标签 / 卡片类型只有 改名 + 编辑描述
  const acts = isUser ? userMenuActs(t.userKind, {self: t.self, inRepo: t.inRepo, last: t.last,
                                                  isAdmin: t.isAdmin, canManage: t.canManage})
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
  /*后端报错是简体原文；非简体界面按键表里 err.* 的简体模板对照着翻成当前语言，
 对不上的原样显示（HTTP 接口和后端一个字不动）*/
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

/* ----------界面动效 ----------
 只动 transform / opacity（合成器动画，不触发布局、每帧不跑 JS）；统一在本段的小工具里：
 · play：一段 Web Animation；同一元素上的上一段先取消 —— 快速连续操作从当前位置接着来；
 · motionAllowed：系统开了「减少动态效果」，或正在切换用户 / 退出登录（MOTION.suppress）→ 一律瞬时完成；
 · 缓动：滑块 / 选中框 / 详情切卡 = 先加速再减速（EASE_INOUT）；
 浮窗从点击源展开减速落定（EASE_OUT）、收回加速离场（EASE_IN）；*/
const MOTION = {suppress: 0, lastClick: null};
const EASE_INOUT = "cubic-bezier(.45,.05,.25,1)";
const EASE_OUT = "cubic-bezier(.2,.8,.3,1)";
const EASE_IN = "cubic-bezier(.5,0,.75,.25)";
const DUR = {tab: 240, list: 200, menu: 150, detailIn: 200, detailOut: 160, detailSwap: 240,
             modalIn: 240, modalOut: 180};
const DUR_FOLD = 200, DUR_WIDE = 220;   /* 续：展开条 / 详情加宽双向动画*/

function motionAllowed() {
  if (MOTION.suppress) return false;
  try { return !(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches); }
  catch (e) { return true; }
}

function stopAnim(el) {
  if (el && el._mo) {
    try { el._mo.cancel(); } catch (e) { /* 已结束 / 不支持*/ }
    el._mo = null;
  }
}

/* 播一段动画；被更新的一段顶掉时不回调（新的一段负责收尾）。动效关闭 / 不支持时立刻同步回调*/
function play(el, frames, opts, onDone) {
  if (!el) { if (onDone) onDone(); return null; }
  stopAnim(el);
  if (!motionAllowed() || typeof el.animate !== "function") { if (onDone) onDone(); return null; }
  const a = el.animate(frames, opts);
  el._mo = a;
  a.finished.then(() => { if (el._mo === a) el._mo = null; if (onDone) onDone(); }, () => {});
  return a;
}

/* FLIP：元素已经按最终位置布好（含内联 transform，如 translate(offsetLeft, offsetTop)），
 从「from 那个可视矩形」先加速再减速挪过来（只动 transform）。
 关键帧写成「基准盒（去掉 transform）→ 目标」的绝对变换：Web Animation 的 transform
 会盖掉内联 transform，不能直接写相对 to 的位移，否则滑块会从基准位置（左上角）滑。*/
function flipRect(el, from, duration, easing) {
  if (!el || !from || !from.width || !from.height || !motionAllowed()) return null;
  stopAnim(el);
  const to = el.getBoundingClientRect();
  if (!to.width || !to.height) return null;
  const dx = from.left - to.left, dy = from.top - to.top;
  const sx = from.width / to.width, sy = from.height / to.height;
  if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5 && Math.abs(sx - 1) < 0.001 && Math.abs(sy - 1) < 0.001) return null;
  const kept = el.style.transform;
  let base;
  try {
    el.style.transform = "none";
    base = el.getBoundingClientRect();
  } finally {
    el.style.transform = kept;
  }
  if (!base.width || !base.height) return null;
  const endX = to.left - base.left, endY = to.top - base.top;
  const esx = to.width / base.width, esy = to.height / base.height;
  const prevOrigin = el.style.transformOrigin;
  el.style.transformOrigin = "0 0";
  return play(el, [
    {transform: `translate(${endX + dx}px,${endY + dy}px) scale(${esx * sx},${esy * sy})`},
    {transform: `translate(${endX}px,${endY}px) scale(${esx},${esy})`}],
    {duration, easing}, () => { if (el.style.transformOrigin === "0 0") el.style.transformOrigin = prevOrigin; });
}

/* ---- 顶栏页签滑块（台账 / 工作台 / 周报）：选中块左右滑动，先加速再减速 ----*/
function setupTabs() {
  const nav = document.querySelector(".tabs");
  if (!nav || nav._thumb) return;
  const thumb = document.createElement("span");
  thumb.className = "tabthumb";
  thumb.setAttribute("aria-hidden", "true");
  nav.insertBefore(thumb, nav.firstChild);
  nav._thumb = thumb;
  const sync = () => syncTabThumb(false);
  if (window.ResizeObserver) {
    try {
      const ro = new ResizeObserver(sync);
      ro.observe(nav);
      nav.querySelectorAll("button").forEach(b => ro.observe(b));
    } catch (e) { /* 老引擎没有 ResizeObserver：靠切视图 / 切语言时手动同步*/ }
  }
  window.addEventListener("resize", sync);
  sync();
}

function syncTabThumb(animate) {
  const nav = document.querySelector(".tabs");
  const thumb = nav && nav._thumb;
  if (!thumb) return;
  const btn = nav.querySelector("button.on");
  if (!btn) { nav.classList.remove("has-thumb"); return; }   // 设置页没有选中页签：滑块不显示
  const from = nav.classList.contains("has-thumb") ? thumb.getBoundingClientRect() : null;
  nav.classList.add("has-thumb");
  stopAnim(thumb);
  thumb.style.width = btn.offsetWidth + "px";
  thumb.style.height = btn.offsetHeight + "px";
  thumb.style.transform = `translate(${btn.offsetLeft}px,${btn.offsetTop}px)`;
  if (animate) flipRect(thumb, from, DUR.tab, EASE_INOUT);
}

/* ---- 竖向选中框（侧栏仓库 / 状态清单、深色下拉菜单）：选中框上下滑动，同页签滑块 ----*/
function frameBefore(box) {
  const f = box && box._frame;
  return f && f.isConnected && f.style.visibility !== "hidden" ? f.getBoundingClientRect() : null;
}

/*选中框按「全精度」几何贴住选中项。
 侧栏清单 / 下拉菜单 / 自绘下拉都是 overflow:auto 的滚动容器，取整的 offsetWidth / offsetHeight /
 offsetLeft / offsetTop 在高缩放下会比选中项多出零点几个像素，容器就凭空长出横向滚动条。
 这里一律用 getBoundingClientRect 的浮点值：宽高取选中项自身（长文本换行后变高也照样贴住），
 位移 = 选中项相对容器内容盒原点（扣掉边框、加上自身滚动偏移）。*/
function placeFrame(box, frame, on) {
  const br = box.getBoundingClientRect(), cs = getComputedStyle(box);
  const r = on.getBoundingClientRect();
  const padLeft = br.left + (parseFloat(cs.borderLeftWidth) || 0);
  const padTop = br.top + (parseFloat(cs.borderTopWidth) || 0);
  frame.style.left = "0px";
  frame.style.right = "";
  frame.style.width = r.width + "px";
  frame.style.height = r.height + "px";
  frame.style.transform = `translate(${r.left - padLeft + box.scrollLeft}px,${r.top - padTop + box.scrollTop}px)`;
  box._frameBoxW = br.width; box._frameBoxH = br.height;     // 这次贴齐时容器的边框盒尺寸（watchFrame 据此判断尺寸变没变）
}

/*选中框跟着容器尺寸走 —— 窗口跨布局断点（侧栏变宽 / 变窄、选中项换行变高）时
 不重新渲染也要把选中框重新贴到选中项上：否则它留着旧宽高 / 旧位移，把 overflow:auto 的容器撑出横向滚动条。
 尺寸一变就让滑动中的选中框直接落到当前选中项上（窗口正在变、整块布局都在动，不必把那 200ms 滑完）；
 之后切换照常重新起滑。容器尺寸没变的通知（比如刚重渲染过、高度在贴齐时已经算进去）
 不打断正在滑的动画。*/
let frameRO = null;
function syncFrame(box) {
  const f = box && box._frame;
  if (!f || !f.isConnected || box.hidden || f.style.visibility === "hidden") return;
  const on = box.querySelector(".it.on") || box.querySelector("button.on");
  if (!on) return;
  stopAnim(f);
  placeFrame(box, f, on);
}

function watchFrame(box) {
  if (!box || !window.ResizeObserver) return;          // 老引擎没 ResizeObserver：靠切视图 / 切语言时重渲染同步
  if (!frameRO) {
    frameRO = new ResizeObserver(entries => {
      for (const en of entries) {
        const b = en.target;
        if (!b._frame || !b._frame.isConnected || b.hidden || b._frame.style.visibility === "hidden") continue;
        const r = b.getBoundingClientRect();
        if (!r.width || !r.height) continue;           // 没在屏幕上（被 display:none 之类藏着）：显示出来时再贴
        if (b._frameBoxW != null && Math.abs(r.width - b._frameBoxW) < 0.01 &&
            Math.abs(r.height - b._frameBoxH) < 0.01) continue;   // 尺寸和上次贴齐时一样：别打断正在滑的选中框
        syncFrame(b);
      }
    });
  }
  if (!box._frameWatched) { box._frameWatched = true; frameRO.observe(box); }
}

function frameList(box, key, from, animating) {
  if (!box) return;
  let frame = box._frame;
  if (!frame) {
    frame = document.createElement("span");
    frame.className = "selframe";
    frame.setAttribute("aria-hidden", "true");
    box._frame = frame;
  }
  watchFrame(box);
  const on = box.querySelector(".it.on");
  box.appendChild(frame);
  box.classList.toggle("framed", !!on);
  const changed = box._frameKey !== undefined && box._frameKey !== key;
  box._frameKey = key;
  if (!on) { frame.style.visibility = "hidden"; return; }
  stopAnim(frame);
  placeFrame(box, frame, on);
  frame.style.visibility = "";
  if (from && (changed || animating)) flipRect(frame, from, DUR.list, EASE_INOUT);
}

function frameMenu(menu, from, animate) {
  if (!menu || menu.hidden) return null;
  let frame = menu._frame;
  if (!frame) {
    frame = document.createElement("span");
    frame.className = "selframe menuframe";
    frame.setAttribute("aria-hidden", "true");
    menu._frame = frame;
  }
  watchFrame(menu);
  const on = menu.querySelector("button.on");
  menu.appendChild(frame);
  menu.classList.toggle("framed", !!on);
  if (!on) { frame.style.visibility = "hidden"; return null; }
  stopAnim(frame);
  placeFrame(menu, frame, on);
  frame.style.visibility = "";
  if (animate && from) return flipRect(frame, from, DUR.menu, EASE_INOUT);
  return null;
}

/* ---- 浮窗（弹层）从点击的控件处长出来；关闭时原路缩回那个控件 ----*/
const modalMotion = new WeakMap();

function motionState(el) {
  let st = modalMotion.get(el);
  if (!st) { st = {from: null, exit: null, rest: null}; modalMotion.set(el, st); }
  return st;
}

function liveRect(el) {
  if (!el || !el.isConnected) return null;
  const r = el.getBoundingClientRect();
  return (r.width > 0 && r.height > 0) ? {left: r.left, top: r.top, width: r.width, height: r.height} : null;
}

/* 点击源：显式给的控件 → 最近一次真实点击（1.2s 内；鼠标和键盘激活按钮都会派发 click）→ fallback*/
function clickSource(explicit, fallback) {
  const now = (typeof performance !== "undefined" ? performance.now() : Date.now());
  let el = explicit || null;
  let rect = null;
  if (!el) {
    const lc = MOTION.lastClick;
    if (lc && lc.el && (now - lc.t) < 1200) { el = lc.el; rect = lc.rect; }
  }
  if (!el && fallback) el = fallback;
  if (!el) return null;
  const r = liveRect(el) || rect;
  return r ? {el, rect: r} : null;
}

function modalEnter(el, explicit, fallback) {
  if (!el) return;
  const st = motionState(el);
  const sheet = el.querySelector(".sheet");
  /*浮窗还在收回（或展开途中又被连点）就再次打开 —— 不停成隐藏、也不回到原位重来，
 先记下此刻实际的可视矩形 / 透明度，取消旧动画后从当前状态续着长回落定。*/
  let cur = null;
  if (!el.hidden && sheet && (el._mo || sheet._mo || st.exit)) {
    let r = liveRect(sheet);
    /*收回途中被叫回来时，调用方可能先改了浮窗内容 / 布局（如 openNew 先 form.reset
 把撑高的描述框缩回单行）。旧收回矩阵是按旧基准 st.rest 算的，直接量当前矩形会差一截 ——
 用「旧基准 × 当前计算矩阵」还原点击前真正在屏幕上的矩形，续接首帧才不跳。*/
    if (st.exit && st.rest && r) {
      try {
        const tf = getComputedStyle(sheet).transform;
        const m = tf && tf !== "none" ? /matrix\(([^)]+)\)/.exec(tf) : null;
        if (m) {
          const v = m[1].split(",").map(parseFloat);
          const [a, b, c, d, e, f] = v;
          if (v.length === 6 && Math.abs(b) < 1e-4 && Math.abs(c) < 1e-4) {
            r = {left: st.rest.left + e, top: st.rest.top + f,
                 width: Math.max(0, st.rest.width * a), height: Math.max(0, st.rest.height * d)};
          }
        }
      } catch (err) {}
    }
    let op = 1, opEl = 1;
    try {
      const a = parseFloat(getComputedStyle(sheet).opacity); if (isFinite(a)) op = a;
      const b = parseFloat(getComputedStyle(el).opacity); if (isFinite(b)) opEl = b;
    } catch (e) {}
    if (r) cur = {rect: r, op, opEl};
  }
  const wasExit = !!st.exit;
  st.exit = null;                             // 旧的收回作废：不跑它的收尾回调（重开方自己重置）
  st.done = null;
  if (sheet) { stopAnim(sheet); sheet.style.transformOrigin = ""; }
  stopAnim(el);
  el.style.opacity = "";
  el.hidden = false;
  el.classList.remove("leaving");
  const src = clickSource(explicit, fallback);
// 续接时没给新点击源（如程序化重开）就保留原来的收回目标，别把「缩回哪儿」丢掉
  if (src || !wasExit || !st.from) st.from = src ? {el: src.el, rect: src.rect} : null;
  st.rest = null;
  if (!motionAllowed() || typeof el.animate !== "function") return;
  const to = sheet ? sheet.getBoundingClientRect() : null;
  if (!sheet || !to || !to.width || !to.height) return;
  st.rest = {left: to.left, top: to.top, width: to.width, height: to.height};
  sheet.style.transformOrigin = "0 0";
  if (cur) {
    const start = {dx: cur.rect.left - to.left, dy: cur.rect.top - to.top,
                   sx: Math.max(0.02, cur.rect.width / to.width), sy: Math.max(0.02, cur.rect.height / to.height)};
    if (Math.abs(start.dx) < 0.5 && Math.abs(start.dy) < 0.5 &&
        Math.abs(start.sx - 1) < 0.001 && Math.abs(start.sy - 1) < 0.001 && cur.op >= 0.999) {
      sheet.style.transformOrigin = "";
      if (cur.opEl < 0.999) play(el, [{opacity: cur.opEl}, {opacity: 1}],
        {duration: Math.round(DUR.modalIn * 0.75), easing: "linear"});
      return;
    }
    play(sheet, [
      {transform: `translate(${start.dx}px,${start.dy}px) scale(${start.sx},${start.sy})`, opacity: cur.op},
      {transform: "translate(0px,0px) scale(1,1)", opacity: 1}],
      {duration: DUR.modalIn, easing: EASE_OUT}, () => { sheet.style.transformOrigin = ""; });
    if (cur.opEl < 0.999) play(el, [{opacity: cur.opEl}, {opacity: 1}],
      {duration: Math.round(DUR.modalIn * 0.75), easing: "linear"});
    return;
  }
  const f = src ? src.rect : null;
  const start = f
    ? {dx: f.left - to.left, dy: f.top - to.top,
       sx: Math.max(0.02, f.width / to.width), sy: Math.max(0.02, f.height / to.height)}
    : {dx: to.width * 0.03, dy: to.height * 0.03, sx: 0.94, sy: 0.94};
  play(el, [{opacity: 0}, {opacity: 1}], {duration: Math.round(DUR.modalIn * 0.75), easing: "linear"});
  play(sheet, [
    {transform: `translate(${start.dx}px,${start.dy}px) scale(${start.sx},${start.sy})`, opacity: 0, offset: 0},
    {opacity: 0.55, offset: 0.4},
    {transform: "translate(0px,0px) scale(1,1)", opacity: 1, offset: 1}],
    {duration: DUR.modalIn, easing: EASE_OUT}, () => { sheet.style.transformOrigin = ""; });
}

function finishModalExit(el, fromEnter) {
  const st = modalMotion.get(el);
  const sheet = el.querySelector(".sheet");
  if (sheet) { stopAnim(sheet); sheet.style.transformOrigin = ""; }
  stopAnim(el);
  el.style.opacity = "";
  el.classList.remove("leaving");
  el.hidden = true;
  const done = st && st.done;
  if (st) { st.exit = null; st.from = null; st.rest = null; st.done = null; }
// 收完才做的收尾（如清空新建表单）：被「还没收完又打开」打断时不做，由重开方自己重置
  if (done && !fromEnter) { try { done(); } catch (e) {} }
}

function modalExit(el, done) {
  if (!el || el.hidden) { if (done) { try { done(); } catch (e) {} } return; }
  const st = motionState(el);
  if (st.exit) { if (done) st.done = done; return; }   // 已经在收回
  st.done = done || null;
  if (!motionAllowed() || typeof el.animate !== "function") { finishModalExit(el); return; }
  const sheet = el.querySelector(".sheet");
  /*先把此刻的可视矩形与两层透明度读全（可能停在展开 / 收回到一半，或内容刚把窗体
 撑高 / 压矮 / 被手工拉高 / 窗口尺寸变了），再取消旧动画、现量当前布局的静止矩形作基准。
 不能拿展开时记下的旧 st.rest 高度当分母 —— 内容变高后首帧会按旧高再放大一次（如 603→688）。*/
  const curRect = sheet ? liveRect(sheet) : null;
  let sheetOp = 1, backOp = 1;
  try {
    if (sheet) { const o = parseFloat(getComputedStyle(sheet).opacity); if (isFinite(o)) sheetOp = o; }
    const b = parseFloat(getComputedStyle(el).opacity); if (isFinite(b)) backOp = b;
  } catch (e) {}
  if (sheet) { stopAnim(sheet); sheet.style.transformOrigin = ""; }
  const rest = sheet ? (liveRect(sheet) || st.rest) : null;
  if (sheet && rest && rest.width && rest.height) {
    st.rest = rest;                         // 以这次布局的静止位为准（收回途中重开也按当前布局接续）
    const cur = curRect || rest;
    const a0 = {dx: cur.left - rest.left, dy: cur.top - rest.top,
                sx: cur.width / rest.width, sy: cur.height / rest.height};
// 目标：点击源现在的矩形（触发控件重绘 / 窗口尺寸变化后也用它的当前位置；都没有就居中收小）
    const f = (st.from && liveRect(st.from.el)) || (st.from && st.from.rect) || null;
    const t = f
      ? {dx: f.left - rest.left, dy: f.top - rest.top,
         sx: Math.max(0.02, f.width / rest.width), sy: Math.max(0.02, f.height / rest.height)}
      : {dx: rest.width * 0.03, dy: rest.height * 0.03, sx: 0.94, sy: 0.94};
    sheet.style.transformOrigin = "0 0";
    play(sheet, [
      {transform: `translate(${a0.dx}px,${a0.dy}px) scale(${a0.sx},${a0.sy})`, opacity: sheetOp, offset: 0},
      {opacity: sheetOp * 0.5, offset: 0.55},
      {transform: `translate(${t.dx}px,${t.dy}px) scale(${t.sx},${t.sy})`, opacity: 0, offset: 1}],
      {duration: DUR.modalOut, easing: EASE_IN}, () => { sheet.style.transformOrigin = ""; });
  }
  const token = {};
  st.exit = token;
  el.classList.add("leaving");
  play(el, [{opacity: backOp}, {opacity: 0}], {duration: DUR.modalOut, easing: "linear"}, () => {
    if (st.exit === token) finishModalExit(el);
  });
}

/* ----------登录 / 切换用户 / 清缓存 ----------*/
async function fetchAuthStatus() {
  try { return await api("/api/auth/status"); }
  catch (e) { return {authenticated: false, locale: "zh-CN"}; }
}

/*主界面顶部不再放用户切换框，切换用户只在设置 → 个人信息。*/
function refreshPasswordRow() {
  const hint = $("#passwordHint");
  const setB = $("#setPasswordBtn"), chgB = $("#changePasswordBtn"), canB = $("#cancelPasswordBtn");
  if (hint) hint.textContent = T(state.hasPassword ? "password.statusSet" : "password.statusUnset");
  if (setB) setB.hidden = !!state.hasPassword;
  if (chgB) chgB.hidden = !state.hasPassword;
  if (canB) canB.hidden = !state.hasPassword;
}

/* 切换 / 退出后立即清掉界面上的仓库列表、状态统计、标签、卡片、详情、待传状态等会话缓存；
 递增 sessionEpoch 让还在飞的异步回填全部丢弃（服务端 /api/auth/* 也会清连接缓存）*/
function clearUserCaches() {
  state.sessionEpoch = (state.sessionEpoch || 0) + 1;
  state.appStarted = false;
  state.project = ""; state.status = ""; state.q = ""; state.tag = "";
  state.projects = []; state.tags = []; state.items = []; state.mine = []; state.mineCount = 0;
  state.counts = null; state.cur = null; state.curTags = []; state.curTypes = []; state.curMembers = [];
  state.users = []; state.repoMembers = []; state.userRepos = null;
  state.setting = null; state.newPending = []; state.pending = [];
  state.view = "board"; state.tplCur = 0; state.agentsSyncFailures = [];
  state.collapsed = { update: true, timeline: false, desc: false };
  state.tlAll = false; state.newKind = ""; state.editKind = ""; state.newSpark = false;
  state.dinfoOpen = false; state.maxSec = null; state.preMax = null; state.detailWide = false;
  state.ledgerDefault = ""; state.ledgerCustom = false; state.templates = [];
  state.newOwnerAuto = ""; state.newOwnerUser = ""; state.newOwnerRepo = "";
  state.tplEditingOriginal = ""; state.autostart = null; state.agentsMd = "";
  state.uninjectPending = false; state.swarmInKey = ""; state.health = {};
  state.dataDirInfo = null; state.currentRole = "";
  state.hasPassword = false; state.adminLog = []; state.adminLogLoaded = false;
  state.isSystemAdmin = false; state.systemAdmin = "";
  state.loginUsers = []; state.loginPicked = ""; state.loginSwitching = false;
  unreadKeys = new Set();
  softRefreshing = false;
// 先关弹窗 / 详情（closeDetail 会重绘底部栏），再统一清空容器，避免残留上一用户内容
// 切换 / 退出时详情与浮窗一律瞬时收起，不播动效；行移动 / 跟滚一并作废
  dropRowMotion();
  MOTION.suppress++;
  try {
    try { settleAllFoldMotion(); } catch (e) {}
    try { stopDetailWidth($("#detail")); } catch (e) {}
    try { closeDetail(); } catch (e) {}
    try { closeProjectSettings(); } catch (e) {}
    try { closeNew(); } catch (e) {}
    try { closeProject(); } catch (e) {}
    try { closeImport(); } catch (e) {}
    try { closeTypeTemplates(); } catch (e) {}
    try { closeTplEdit(); } catch (e) {}
    try { closeUserRepos(); } catch (e) {}
    try { closeChipMenu(); } catch (e) {}
  } finally { MOTION.suppress--; }
  ["#q", "#userName", "#ledgerTpl", "#loginName", "#loginPassword"].forEach(s => { const el = $(s); if (el) el.value = ""; });
  ["#loginUsers", "#loginErr", "#loginPasswordWrap"].forEach(s => { const el = $(s); if (el) el.hidden = true; });
// 侧栏仓库 B / 状态统计 / 筛选条 / 标签 / 列表 / 工作台 / 周报 / 设置里的用户数据立即清空
  ["#projects", "#statuses", "#filterbar", "#tags", "#rows", "#foot", "#detail",
   "#mineBar", "#mineRows", "#weekBox", "#setUsers", "#setTypes", "#setTags",
   "#setMembers", "#reposList", "#tplList", "#tplPreview", "#agentsSyncList",
   "#newTypes", "#newTags", "#newPend", "#adminLogList"].forEach(s => {
    const el = $(s); if (el) el.innerHTML = "";
  });
  const newOwnerMenu = document.querySelector("#form .ownmenu"); if (newOwnerMenu) newOwnerMenu.innerHTML = "";
  ["#empty", "#mineEmpty"].forEach(s => { const el = $(s); if (el) { el.hidden = true; el.innerHTML = ""; } });
  const tagSec = $("#tagSection"); if (tagSec) tagSec.hidden = true;
  ["#currentUserInfo", "#setAdmin", "#setRole", "#setCode", "#setProjectDb", "#usersTitle"].forEach(s => {
    const el = $(s); if (el) { el.textContent = ""; el.title = ""; }
  });
  const pc = $("#setProjCount"); if (pc) pc.textContent = "0";
  const ag = $("#adminLogGroup"); if (ag) ag.hidden = true;
  setMineBadge(0);
  ["#settingsView", "#mineView", "#weekView"].forEach(s => { const el = $(s); if (el) el.hidden = true; });
  const bv = $("#boardView"); if (bv) bv.hidden = false;
  const sb = $("#settingsBtn"); if (sb) sb.classList.remove("on");
  document.querySelectorAll(".tabs button").forEach(b => b.classList.toggle("on", b.dataset.view === "board"));
  syncTabThumb(false);
// 浏览器端用户相关缓存
  try {
    localStorage.removeItem("bt_new_owner");
    Object.keys(localStorage).forEach(k => {
      if (k !== "bt_locale" && k !== "bt_autoreload_s" && k.indexOf("bt_user_") === 0) localStorage.removeItem(k);
    });
  } catch (e) {}
}

function sessionStale(epoch) {
  return epoch !== state.sessionEpoch;
}

function syncLoginChrome() {
  const sw = !!state.loginSwitching;
  const cancel = $("#loginCancel");
  if (cancel) cancel.hidden = !sw;
  const enter = $("#loginEnter");
  if (enter) enter.textContent = T(sw ? "login.switchGo" : "login.enter");
  const hint = $("#loginHint");
  if (hint) hint.textContent = T(sw ? "login.switchHint" : "login.hint");
}

function syncLoginPassword() {
  const wrap = $("#loginPasswordWrap"), inp = $("#loginPassword");
  const u = (state.loginUsers || []).find(x => x.name === state.loginPicked);
// 切换层里仍选当前用户 = 保持原会话，不需要重新输入密码
  const isCurrent = !!(state.loginSwitching && state.loginPicked === state.userName);
  const need = !!(u && u.has_password) && !isCurrent;
  if (wrap) wrap.hidden = !need;
  if (inp) {
    if (!need) inp.value = "";
    if (need) setTimeout(() => { try { inp.focus(); } catch (e) {} }, 20);
  }
}

function renderLoginUsers() {
  const box = $("#loginUsers");
  if (!box) return;
  const users = state.loginUsers || [];
  const empty = !users.length;
  box.hidden = empty;
  if (empty) { box.innerHTML = ""; syncLoginPassword(); return; }
  const sysAdmin = (state.auth && state.auth.system_admin) || "";
  box.innerHTML = users.map(u => {
    const role = u.role || ((u.system_admin || (sysAdmin && u.name === sysAdmin)) ? "system_admin" : "user");
    const meta = ROLE_META[role];
    const badge = meta
      ? `<i class="ukind ${meta.cls}" title="${esc(T(meta.full))}">${esc(T(meta.short))}</i>` : "";
    const isCurrent = !!(state.loginSwitching && u.name === state.userName);
    const need = (u.has_password && !isCurrent)
      ? `<span class="last pwneed">${esc(T("login.passwordNeed"))}</span>` : "";
    const mark = isCurrent
      ? `<span class="last curtag">${esc(T("login.currentTag"))}</span>`
      : (u.last ? `<span class="last">${esc(T("login.last"))}</span>` : "");
    return `<button type="button" class="login-user${u.name === state.loginPicked ? " on" : ""}${isCurrent ? " current" : ""}" data-name="${esc(u.name)}" data-pwd="${u.has_password ? "1" : "0"}" data-current="${isCurrent ? "1" : "0"}">
        <span>${esc(u.name)}${badge}</span><span class="lur">${need}${mark}</span></button>`;
  }).join("");
  box.querySelectorAll(".login-user").forEach(b => b.onclick = () => {
    state.loginPicked = b.dataset.name;
    box.querySelectorAll(".login-user").forEach(x => x.classList.toggle("on", x === b));
    syncLoginPassword();
  });
  syncLoginPassword();
  syncLoginChrome();
  const sel = box.querySelector(".login-user.on");
  if (sel) setTimeout(() => { try { sel.focus(); } catch (e) {} }, 30);
}

async function showLogin(opts = {}) {
  const ep = state.sessionEpoch;
  const st = await fetchAuthStatus();
  if (sessionStale(ep)) return;
  state.auth = st;
  const loc = BTI18N.setLocale(BTI18N.canon((st && st.locale) || state.locale || "zh-CN"));
  state.locale = loc;
  const sel0 = $("#userLocale"); if (sel0) { sel0.value = loc; syncPicker(sel0); }
  BTI18N.apply(document);
  let data = {users: [], pool_empty: true};
  try { data = await api("/api/auth/users"); } catch (e) { /* 拿不到就当空池*/ }
  if (sessionStale(ep)) return;
  state.loginUsers = data.users || [];
// 切换用户只开选择层，不退出当前会话；取消 / 同用户直接返回
  state.loginSwitching = !!(opts.switch && st && st.authenticated && state.userName);
  const empty = !state.loginUsers.length;
  $("#loginScreen").hidden = false;
  document.body.classList.add("login-open");
  const err = $("#loginErr"); if (err) { err.hidden = true; err.textContent = ""; }
  $("#loginCreateWrap").hidden = !empty;
  const box = $("#loginUsers");
  if (empty) {
    box.innerHTML = "";
    $("#loginName").value = "";
    syncLoginPassword();
    syncLoginChrome();
    setTimeout(() => { const el = $("#loginName"); if (el) el.focus(); }, 30);
  } else {
    const curOk = state.loginSwitching && state.loginUsers.some(u => u.name === state.userName);
    state.loginPicked = curOk ? state.userName : state.loginUsers[0].name;
    renderLoginUsers();
  }
}

async function onLoginEnter() {
  const err = $("#loginErr");
  err.hidden = true; err.textContent = "";
  const name = (state.loginUsers && state.loginUsers.length)
    ? state.loginPicked : $("#loginName").value.trim();
  if (!name) { err.textContent = T("login.pickFirst"); err.hidden = false; return; }
// 切换层里仍选当前用户 = 取消切换，保持原会话 / 页面，不调接口
  if (state.loginSwitching && name === state.userName) { cancelSwitchUser(); return; }
  const u = (state.loginUsers || []).find(x => x.name === name) || {};
  const password = u.has_password ? ($("#loginPassword") ? $("#loginPassword").value : "") : "";
  try {
    await doLogin(name, password);
  } catch (e) {
    err.textContent = e.message; err.hidden = false;
    toast(e.message, true);
  }
}

async function doLogin(name, password) {
  const body = {name};
  if (password) body.password = password;
  const out = await api("/api/auth/login", body);
  const pw = !!out.has_password;
  state.auth = out;
  state.userName = out.user || name;
  state.loginSwitching = false;
  clearUserCaches();
  state.userName = out.user || name;
  state.auth = out;
  state.hasPassword = pw;
  await enterApp();
}

/*点「切换用户」只打开选择层；不退出、不清缓存、不刷新*/
async function openSwitchUser() {
  if (!state.userName) { await showLogin(); return; }
  await showLogin({switch: true});
}

/*取消切换 / 仍选当前用户 —— 直接关掉选择层，原会话与界面状态原样保留*/
function cancelSwitchUser() {
  state.loginSwitching = false;
  const ls = $("#loginScreen"); if (ls) ls.hidden = true;
  document.body.classList.remove("login-open");
  const err = $("#loginErr"); if (err) { err.hidden = true; err.textContent = ""; }
  const pw = $("#loginPassword"); if (pw) pw.value = "";
  syncLoginChrome();
}

/*「退出登录」仍是单独的显式动作（清缓存 + 服务端注销 + 回登录页）*/
async function logoutUser() {
// 先同步清空上一用户的界面 / 状态并递增 epoch（不等网络），再退出并回登录页；
// 在飞的 loadProjects / loadBoard / refreshUnread 等回来时发现 epoch 变了会直接丢弃，不能回填。
  state.appStarted = false;
  clearUserCaches();
  state.auth = null;
  state.meta = null;
  state.userName = "";
  state.loginUsers = []; state.loginPicked = "";
  const ls = $("#loginScreen"); if (ls) ls.hidden = false;
  document.body.classList.add("login-open");
  const box = $("#loginUsers"); if (box) box.innerHTML = "";
  try { await api("/api/auth/logout", {}); } catch (e) { /* 登录态已经失效也照样回登录页*/ }
  await showLogin();
}

/*选父目录 → 实际数据目录为 <父目录>\BugTavern_System（本身叫它则直接用）*/
function managedDataDirPath(target) {
  const t = String(target || "").trim().replace(/[\\/]+$/, "");
  if (!t) return "";
  const base = t.split(/[\\/]/).pop() || "";
  if (base.toLowerCase() === "bugtavern_system") return t;
  const sep = t.includes("/") && !t.includes("\\") ? "/" : "\\";
  return t + sep + "BugTavern_System";
}

async function onChangeDataDir() {
  const info = state.dataDirInfo || {};
  if (!state.isSystemAdmin) return toast(T("data.adminOnly"), true);
  if (info.bt_data_dir || info.can_change === false) return toast(T("data.envLocked"), true);
  let target = "";
  const a = window.pywebview && window.pywebview.api;
  if (a && a.pick_folder) {
    try { target = await a.pick_folder(); } catch (e) { target = ""; }
    if (!target) return;
  } else {
    const got = await askText(T("data.changeTitle"), T("data.changeMsg"),
                              {okText: T("common.ok"), placeholder: T("data.pathTip"),
                               maxLength: 500});
    if (got === null) return;
    target = String(got || "").trim();
    if (!target) return;
  }
  const finalDir = managedDataDirPath(target);
  const ok = await askConfirm(T("data.changeTitle"), T("data.changeConfirm", {path: finalDir}),
                              {okText: T("data.changeGo")});
  if (!ok) return;
  try {
    const r = await api("/api/data_dir/change", {path: target});
    const moved = (r && r.result && r.result.to) || finalDir;
    toast(T("data.changed", {path: moved}));
    clearUserCaches();
    location.reload();
  } catch (e) { toast(e.message, true); }
}

async function onRestoreDataDir() {
  if (!state.isSystemAdmin) return toast(T("data.adminOnly"), true);
  const info = state.dataDirInfo || {};
  if (info.bt_data_dir || info.can_change === false) return toast(T("data.envLocked"), true);
  if (info.mode === "default") return toast(T("data.alreadyDefault"));
  const ok = await askConfirm(T("data.restoreTitle"), T("data.restoreMsg"), {okText: T("data.restoreGo")});
  if (!ok) return;
  try {
    await api("/api/data_dir/restore", {});
    toast(T("data.restored"));
    clearUserCaches();
    location.reload();
  } catch (e) { toast(e.message, true); }
}

/* ----------可选登录密码弹窗 ----------*/
let pwdMode = "";
function showPwdErr(msg) {
  const el = $("#pwdErr");
  if (!el) return;
  el.textContent = msg || "";
  el.hidden = !msg;
}
function applyPasswordModalTexts(mode) {
  const set = mode === "set", chg = mode === "change";
  const title = $("#pwdTitle"), msg = $("#pwdMsg");
  if (title) title.textContent = T(set ? "password.setTitle" : chg ? "password.changeTitle" : "password.cancelTitle");
  if (msg) msg.textContent = T(set ? "password.setMsg" : chg ? "password.changeMsg" : "password.cancelMsg");
}
function openPasswordModal(mode) {
  pwdMode = mode;
  const set = mode === "set", cancel = mode === "cancel";
  applyPasswordModalTexts(mode);
  const oldW = $("#pwdOldWrap"), newW = $("#pwdNewWrap"), confW = $("#pwdConfirmWrap");
  if (oldW) oldW.hidden = set;
  if (newW) newW.hidden = cancel;
  if (confW) confW.hidden = cancel;
  ["#pwdOld", "#pwdNew", "#pwdConfirm"].forEach(s => { const el = $(s); if (el) el.value = ""; });
  showPwdErr("");
  const modal = $("#pwdModal");
  if (modal) modal.hidden = false;
  resetSheetScroll("#pwdModal");
  if (modal) modalEnter(modal);
  setTimeout(() => { const el = $(set ? "#pwdNew" : "#pwdOld"); if (el) { try { el.focus(); } catch (e) {} } }, 30);
}
function closePasswordModal() {
  const modal = $("#pwdModal");
  if (modal) modalExit(modal);
  pwdMode = "";
  showPwdErr("");
}
async function submitPasswordModal(ev) {
  if (ev) ev.preventDefault();
  const mode = pwdMode;
  if (!mode) return;
  const oldPw = ($("#pwdOld") && $("#pwdOld").value) || "";
  const newPw = ($("#pwdNew") && $("#pwdNew").value) || "";
  const confirmPw = ($("#pwdConfirm") && $("#pwdConfirm").value) || "";
  if (mode !== "cancel") {
    if (!newPw) return showPwdErr(T("password.empty"));
    if (newPw !== confirmPw) return showPwdErr(T("password.mismatch"));
  }
  if (mode !== "set" && !oldPw) return showPwdErr(T("err.oldPasswordRequired"));
  const path = mode === "set" ? "/api/password/set"
    : (mode === "change" ? "/api/password/change" : "/api/password/cancel");
  const body = mode === "set" ? {new_password: newPw}
    : (mode === "change" ? {current_password: oldPw, new_password: newPw}
      : {current_password: oldPw});
  try {
    const res = await api(path, body);
    state.hasPassword = !!res.has_password;
    closePasswordModal();
    refreshPasswordRow();
    toast(T(mode === "set" ? "password.savedSet"
      : (mode === "change" ? "password.savedChange" : "password.savedCancel")));
    await loadSettings();
  } catch (e) { showPwdErr(e.message); }
}

/* ----------系统管理员移交 ----------*/
async function transferSysAdminInline() {
  if (!state.isSystemAdmin) return;
  const pool = await fetchUsers();
  state.users = pool;
  const others = pool.filter(u => u.kind === "user" && !u.self && u.name !== state.systemAdmin);
  if (!others.length) return toast(T("sysadmin.noTarget"), true);
  const res = await askPick(T("sysadmin.transferTitle"), T("sysadmin.transferMsg"),
    others.map(u => ({value: u.name, label: u.name + (u.has_password ? " · " + T("login.passwordNeed") : "")})));
  if (!res || !res.choice) return;
  const target = res.choice;
  const ok = await askConfirm(T("sysadmin.transferTitle"),
    T("sysadmin.transferConfirm", {name: target}),
    {okText: T("sysadmin.transfer"), danger: true});
  if (!ok) return;
  try {
    await api("/api/system_admin/transfer", {name: target});
    toast(T("sysadmin.transferred", {name: target}));
    await loadSettings();
    await loadProjects();
    if (state.view === "settings") await renderSettings();
  } catch (e) { toast(e.message, true); }
}

/* ----------管理员操作日志（系统管理员看全局；仓管限本仓） ----------*/
const LOG_ACTION_KEYS = {
  "user.add": "log.act.user.add", "user.kind": "log.act.user.kind",
  "user.remove": "log.act.user.remove", "user.rename": "log.act.user.rename",
  "user.merge": "log.act.user.merge", "system_admin.transfer": "log.act.system_admin.transfer",
  "member.add": "log.act.member.add", "member.remove": "log.act.member.remove",
  "member.leave": "log.act.member.leave", "member.reorder": "log.act.member.reorder",
  "repo_admin.transfer": "log.act.repo_admin.transfer",
  "project.add": "log.act.project.add", "project.import": "log.act.project.import",
  "repo.rename": "log.act.repo.rename", "repo.update": "log.act.repo.update",
  "repo.remove": "log.act.repo.remove", "repo.link_agents": "log.act.repo.link_agents",
  "repo.unlink_agents": "log.act.repo.unlink_agents",
  "type.add": "log.act.type.add", "type.remove": "log.act.type.remove",
  "type.rename": "log.act.type.rename", "type.desc": "log.act.type.desc",
  "type.reorder": "log.act.type.reorder", "type.apply_template": "log.act.type.apply_template",
  "tag.add": "log.act.tag.add", "tag.remove": "log.act.tag.remove",
  "tag.rename": "log.act.tag.rename", "tag.desc": "log.act.tag.desc",
  "tag.reorder": "log.act.tag.reorder",
  "type_template.save": "log.act.type_template.save",
  "type_template.remove": "log.act.type_template.remove",
  "settings.ledger_template": "log.act.settings.ledger_template",
  "settings.type_templates": "log.act.settings.type_templates",
  "data_dir.change": "log.act.data_dir.change",
  "data_dir.restore": "log.act.data_dir.restore",
  "password.set": "log.act.password.set", "password.change": "log.act.password.change",
  "password.cancel": "log.act.password.cancel",
  "item.transfer": "log.act.item.transfer",
};
function logActionLabel(action) {
  const key = LOG_ACTION_KEYS[action];
  return key ? T(key) : String(action || "");
}
function canViewAdminLog() {
  if (state.isSystemAdmin) return true;
  return (state.projects || []).some(p => p.role === "repo_admin");
}
function renderAdminLogRows(rows) {
  const box = $("#adminLogList");
  if (!box) return;
  if (!rows || !rows.length) {
    box.innerHTML = `<span class="hint">${esc(T("log.empty"))}</span>`;
    return;
  }
  const head = `<div class="logrow loghead"><span>${esc(T("log.col.time"))}</span><span>${esc(T("log.col.actor"))}</span><span>${esc(T("log.col.action"))}</span><span>${esc(T("log.col.repo"))}</span><span>${esc(T("log.col.target"))}</span><span>${esc(T("log.col.changes"))}</span></div>`;
  box.innerHTML = head + rows.map(r => {
    const repo = r.project ? (r.project_name || r.project) : T("log.global");
    const changes = JSON.stringify(r.changes || {});
    return `<div class="logrow"><span>${esc(String(r.at || "").replace("T", " "))}</span><span>${esc(r.actor || "")}</span><span>${esc(logActionLabel(r.action))}</span><span>${esc(repo)}</span><span>${esc(r.target || "—")}</span><span class="logchanges">${esc(changes)}</span></div>`;
  }).join("");
}
async function loadAdminLog() {
  const box = $("#adminLogList");
  if (!box || !canViewAdminLog()) return;
  const ep = state.sessionEpoch;
  try {
    const rows = await api("/api/admin_log?limit=200");
    if (sessionStale(ep) || !state.appStarted) return;
    state.adminLog = rows || [];
    state.adminLogLoaded = true;
    renderAdminLogRows(state.adminLog);
  } catch (e) {
    if (sessionStale(ep)) return;
    state.adminLogLoaded = false;
    box.innerHTML = `<span class="hint">${esc(T("log.loadFailed", {msg: e.message}))}</span>`;
  }
}
function refreshAdminLogVisibility() {
  const grp = $("#adminLogGroup");
  const can = canViewAdminLog();
  if (grp) grp.hidden = !can;
  if (can) loadAdminLog();
  else { const box = $("#adminLogList"); if (box) box.innerHTML = ""; state.adminLog = []; state.adminLogLoaded = false; }
}

/* ---------- 载入 ----------*/
async function enterApp() {
  const ep = state.sessionEpoch;
  state.appStarted = true;
  document.body.classList.remove("login-open");
  $("#loginScreen").hidden = true;
  await loadSettings();                       // 拿到 user_name / locale / 管理员标记
  if (sessionStale(ep) || !state.appStarted) return;
  state.locale = BTI18N.setLocale(BTI18N.canon(state.locale || ""));
  const sel0 = $("#userLocale");
  if (sel0) { sel0.value = state.locale; syncPicker(sel0); }
  BTI18N.remember();
  BTI18N.apply(document);
  BTI18N.clearPending();
  state.meta = state.meta || await api("/api/meta");
  if (sessionStale(ep) || !state.appStarted) return;
  try {
    const h = await api("/api/health");
    if (sessionStale(ep) || !state.appStarted) return;
    state.uiCodeAtBoot = h.ui_code || "";      // 这一页加载时的界面文件指纹
    state.health = h;
  } catch (e) { /* 健康接口拿不到不影响台账*/ }
  await loadProjects();
  if (sessionStale(ep) || !state.appStarted) return;
  await loadTags();
  if (sessionStale(ep) || !state.appStarted) return;
  await loadSettings();
  if (sessionStale(ep) || !state.appStarted) return;
  await loadBoard();
  if (sessionStale(ep) || !state.appStarted) return;
  if (!state.timersStarted) {
    state.timersStarted = true;
    checkCodeUpdate();
    setInterval(checkCodeUpdate, 30000);       // 一直开着也能发现有人刚提交了新代码
  }
}

async function boot() {
  /*页面一起就把详情层的 GPU 渲染管线在后台编译好（登录页 / 载入台账期间并行），
 首次点开详情不再现场编译卡顿。*/
  try { prewarmDetail(); } catch (e) { /* 预热失败不影响台账*/ }
  /*先定语言 —— 取键表、读设置里的 locale、套到静态 DOM 上，之后的文案都按它取词。
 键表读不到不挡台账：文案退化成键名（看得见是哪条），语言回落简体。*/
  try { await BTI18N.load(); } catch (e) { console.error("i18n.json load failed", e); }
  const st = await fetchAuthStatus();
  state.auth = st;
  const loc = BTI18N.setLocale(BTI18N.canon((st && st.locale) || "zh-CN"));
  state.locale = loc;
  const sel0 = $("#userLocale");                // 开机就把下拉摆到设置里的语言（设置页还没打开也一致）
  if (sel0) { sel0.value = loc; syncPicker(sel0); }
  BTI18N.remember();
  BTI18N.apply(document);
  BTI18N.clearPending();
  bind();
  /*启动不再先停登录页询问 —— 有效会话直接进（上面已处理）；
 没有会话时，本机记住的上次登录用户（未显式退出、未设密码、仍在用户池）由服务端
 auto_login 给出，这里仍走正式 /api/auth/login 拿会话令牌 / Cookie 再进；受保护账户、
 首次 / 空池、已退出登录等情况 auto_login 为空，回落原登录页按原路径验证。*/
  if (!st.authenticated) {
    if (st.auto_login) {
      try { await doLogin(st.auto_login, ""); return; } catch (e) { /* 自动进入失败 → 回登录页*/ }
    }
    await showLogin(); return;
  }
  await enterApp();
}

/*代码更新提示条 ——
 面板一直开着时有人提交了新代码：页面刷新后界面脚本是新的，后台服务却还是进程启动时那份旧代码
。/api/health 带三个指纹：
 code=后台服务启动时的代码、code_now=磁盘上现在的后台代码、ui_code=磁盘上现在的界面文件。
 对不上就在顶上挂一条常驻提示条（非模态，不挡操作）；点了才重启软件 / 刷新页面。*/
function renderCodeBar(kind) {
  const bar = $("#codeBar");
  if (!bar) return;
  state.codeBarKind = kind || "";          // 切语言时照原样重画这条提示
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
  if (!state.appStarted) return;
  let h;
  try { h = await api("/api/health"); } catch (e) { return; }
  if (!state.appStarted) return;
  if (h.code && h.code_now && h.code !== h.code_now) return renderCodeBar("restart");
  if (h.ui_code && state.uiCodeAtBoot && h.ui_code !== state.uiCodeAtBoot) return renderCodeBar("reload");
  renderCodeBar("");
}

async function loadSettings() {
  const ep = state.sessionEpoch;
  try {
    const s = await api("/api/settings");
    if (sessionStale(ep)) return;
    const sys = s.system || {};
// 当前会话身份看 system.actor（/api/settings 也按会话回 user_name）；
// 全局记住的上次登录用户名只给登录页用，不能当成当前页面用户。
    state.userName = sys.actor || s.user_name || "";
    state.systemAdmin = sys.system_admin || s.system_admin || "";
    state.isSystemAdmin = !!sys.is_system_admin;
    state.hasPassword = !!(s.has_password || sys.has_password);
    if (sys.data_dir) state.dataDirInfo = sys.data_dir;
    if (s.default_repo_parent) state.defaultRepoParent = s.default_repo_parent;
    const loc = BTI18N.canon(s.locale || "");      // 界面语言（设置里没有 / 坏了 = 简体）
// 语言保存飞行中别用旧的 GET 结果盖掉最新选择 / 已确认值
    if (!state.localeSave.busy) {
      state.locale = loc;
      state.localeSave.confirmed = loc;
      state.localeSave.want = loc;
    }
  } catch (e) { /* 设置读不到不影响台账*/ }
}

/*点顶部页签切换视图时筛选复位为「全部仓库 / 全部状态」，
 项目 / 状态 / 标签 / 搜索一起清掉（纯函数，方便 node 实测）。*/
function resetFilterState(s) {
  s.project = ""; s.status = ""; s.q = ""; s.tag = "";
}

async function loadProjects() {
  const ep = state.sessionEpoch;
  if (!state.appStarted) return;
  const list = await api("/api/projects");
  if (sessionStale(ep) || !state.appStarted) return;
  state.projects = list;
  const box = $("#projects");
  const frameFrom = frameBefore(box);
  const frameAnim = !!(box._frame && box._frame._mo);
  box.innerHTML = `<div class="it ${state.project ? "" : "on"}" data-p="">${esc(T("repo.all"))}</div>` +
    state.projects.map(p => `<div class="it ${state.project === p.code ? "on" : ""}" data-p="${esc(p.code)}">
      <span class="pn">${esc(p.name)}</span>
      <button type="button" class="pgear" data-set="${esc(p.code)}" title="${esc(T("repo.settings"))}">${GEAR_SVG}</button></div>`).join("");
  frameList(box, state.project, frameFrom, frameAnim);   // 选中框上下滑到新仓库
  box.querySelectorAll(".it").forEach(el => el.onclick = () => {
    state.project = el.dataset.p; state.tag = "";
    leaveSettings(); resetListScroll(); loadProjects(); loadBoard(); loadTags();
    if (state.view === "mine") loadMine();          // 工作台跟随仓库筛选
    else if (state.view === "week") loadWeek();     // 周报跟随仓库筛选
  });
  box.querySelectorAll(".pgear").forEach(btn => btn.onclick = ev => {
    ev.stopPropagation();
    openProjectSettings(btn.dataset.set, btn);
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

/* ---------- 仓库标签 ----------*/
async function loadTags() {
  const ep = state.sessionEpoch;
  if (!state.appStarted) return;
  const section = $("#tagSection");
  if (!state.project) { section.hidden = true; state.tags = []; return; }
  section.hidden = false;
  let list;
  try { list = await api("/api/tags?project=" + encodeURIComponent(state.project)); }
  catch (e) { list = []; }
  if (sessionStale(ep) || !state.appStarted) return;
  state.tags = list;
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

function pickedTagNames(box) {
  return [...box.querySelectorAll(".tagchip.on")].map(x => x.dataset.tag);
}

/*标签与卡片类型一致 —— 可多选 chip，点击切换高亮（不再用复选框）*/
function wireTagChips(box) {
  if (!box) return;
  box.querySelectorAll(".tagchip").forEach(b => b.onclick = () => {
    const on = !b.classList.contains("on");
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", on ? "true" : "false");
  });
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
    const on = sel.has(name);
    return `<button type="button" class="typechip tagchip${on ? " on" : ""}" data-tag="${esc(name)}" aria-pressed="${on ? "true" : "false"}" title="${esc(desc || T("field.tags"))}">${esc(name)}</button>`;
  }).join("") || `<span class="hint">${esc(T("tag.noneYet"))}</span>`;
}

/* ---------- 卡片类型：仓库自己的清单，标签形状单选 ----------*/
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
  const ep = state.sessionEpoch;
  const modalEp = state.newModalSeq;
  const req = (state.newTypesReq = (state.newTypesReq || 0) + 1);
  const box = $("#newTypes");
  const hidden = $("#newKind");
  const form = $("#form");
  if (!box || !hidden || !form) return;
  const token = (form.project.value || "").trim();
  const valid = () => !sessionStale(ep) && state.appStarted
    && modalEp === state.newModalSeq && req === state.newTypesReq
    && !$("#modal").hidden && form === $("#form")
    && (form.project.value || "").trim() === token;
  if (!token) {
    box.innerHTML = `<span class="hint">${esc(T("hint.pickRepoFirst"))}</span>`;
    hidden.value = ""; state.newKind = "";
    return;
  }
  let list = [];
  try { list = await api("/api/types?project=" + encodeURIComponent(token)); }
  catch (e) { list = []; }
  if (!valid()) return;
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
  const ep = state.sessionEpoch;
  const modalEp = state.newModalSeq;
  const req = (state.newTagsReq = (state.newTagsReq || 0) + 1);
  const box = $("#newTags");
  const form = $("#form");
  if (!box || !form) return;
  const token = (form.project.value || "").trim();
  const valid = () => !sessionStale(ep) && state.appStarted
    && modalEp === state.newModalSeq && req === state.newTagsReq
    && !$("#modal").hidden && form === $("#form")
    && (form.project.value || "").trim() === token;
  if (!token) { box.innerHTML = `<span class="hint">${esc(T("hint.pickRepoFirst"))}</span>`; return; }
  let list = [];
  try { list = await api("/api/tags?project=" + encodeURIComponent(token)); } catch (e) { list = []; }
  if (!valid()) return;
  const keep = pickedTagNames(box);
  if (selectName) keep.push(selectName);
  box.innerHTML = tagChoices(list, keep) +
    `<button type="button" class="mini" id="newTagMini" title="${esc(T("tag.new"))}">＋</button>`;
  wireTagChips(box);
  $("#newTagMini").onclick = () => createTagInline(token, (n) => refreshNewTags(n));
}

async function fetchMembers(token) {
  if (!token) return [];
  try { return await api("/api/members?project=" + encodeURIComponent(token)); }
  catch (e) { return []; }
}

async function refreshNewMembers() {
  const ep = state.sessionEpoch;
  const modalEp = state.newModalSeq;
  const req = (state.newMembersReq = (state.newMembersReq || 0) + 1);
  const form = $("#form");
  if (!form) return;
  const token = (form.project.value || "").trim();
  const list = await fetchMembers(token);
  if (sessionStale(ep) || !state.appStarted || modalEp !== state.newModalSeq
      || req !== state.newMembersReq || $("#modal").hidden || form !== $("#form")
      || (form.project.value || "").trim() !== token) return;
  const combo = form.querySelector(".owncombo");
  if (combo) {
    setOwnerMembers(combo, list);
    const input = combo.querySelector("input");
    const names = ownerNamesFromMembers(list);
    /* 记忆里的旧成员已退出 / 不在本仓库，或默认值是当前用户但 TA 不是本仓成员（如非成员系统管理员）：
 自动默认值回退到合法成员（本仓管理员 / 首个成员），并清掉这条失效记忆；
 用户手动改过的值不在这里覆盖，提交时由后端统一校验。*/
    if (input && names.length && state.newOwnerAuto
        && input.value.trim() === state.newOwnerAuto
        && !names.includes(state.newOwnerAuto)) {
      const fallback = fallbackOwnerFromMembers(list, state.userName);
      input.value = fallback;
      state.newOwnerAuto = fallback;
      try {
        const key = newOwnerMemoryKey(state.newOwnerUser, token);
        if (key) localStorage.removeItem(key);
      } catch (e) {}
    }
  }
}

async function refreshDetailTags(selectName) {
  const ep = state.sessionEpoch;
  const d = state.cur;
  const box = $("#detailTags");
  if (!box || !d) return;
  const req = (state.detailTagsReq = (state.detailTagsReq || 0) + 1);
  const keep = pickedTagNames(box);
  if (selectName) keep.push(selectName);
  let list;
  try { list = await api("/api/tags?project=" + encodeURIComponent(d.project)); }
  catch (e) { return; }
  if (sessionStale(ep) || !state.appStarted || req !== state.detailTagsReq
      || state.cur !== d || $("#detail").hidden) return;
  state.curTags = list;
  box.innerHTML = tagChoices(list, keep);
  wireTagChips(box);
}

/*筛选后只剩一两行时，列表容器的旧 scrollTop 会把那一行顶到视口外，
 看起来像「Spark 卡片不显示」。切筛选 / 仓库 / 标签时回到顶部。*/
function resetListScroll() {
  dropRowMotion();                     // 换筛选 / 换视图 = 整张列表换掉，进行中的行移动 / 跟滚作废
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
  /*一直跨仓库查。之前跟当前仓库走，选了单仓库后键集被替换，
 工作台（跨仓库）就会漏掉其它仓库的未读小虫。*/
  return new URLSearchParams({ actor: state.userName, limit: "50" });
}

async function loadBoard(opts) {
  opts = opts || {};
  const ep = state.sessionEpoch;
  if (!state.appStarted) return;
  /*数据更新后的重排要移动动画 —— 先记下这次刷新前的卡片清单与未读，
 拿到新顺序后交给 renderRows 做差量（行移动 / 闪烁 / 新行滑入）；follow = 用户刚改的那张卡*/
  const animate = !!opts.animate;
  const prevItems = animate ? state.items.slice() : null;
  const prevUnread = animate ? new Set(unreadKeys) : null;
  const statsUrl = "/api/stats" + (state.project
    ? "?project=" + encodeURIComponent(state.project) : "");
  const [items, counts] = await Promise.all([
    api("/api/board?" + boardQuery()),
    api(statsUrl).catch(() => null),          // 统计拿不到不影响列表
  ]);
  if (sessionStale(ep) || !state.appStarted) return;
  state.items = items;
  if (counts) state.counts = counts;
  /*先画侧栏 / 筛选条（它们要量自己的选中框），最后重建行列表 ——
 重建行列表之后同一个任务里不再量布局（content-visibility:auto 的行刚重建时量到的是中间布局）*/
  renderStatuses();
  renderFilterBar();
  renderRows({animate, prevItems, prevUnread, follow: opts.follow});
  refreshUnread();                    // 当前用户的未读圆点
}

/*未读机制 —— 当前用户名下「晚于自己读点、且非自己写的」更新。
 行上画小虫；closed 不算；打开详情即标已读。失败静默（没设用户名/接口挂了不影响看板）。
小虫代替原来的小圆点；点卡片时它沿一条弧线爬到随机边界藏起来。*/
let unreadKeys = new Set();

const BUG_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true">'
  + '<g stroke="currentColor" stroke-width="1.5" stroke-linecap="round" fill="none">'
  + '<path d="M9.2 6.4 6.2 3.6M14.8 6.4 17.8 3.6"/>'
  + '<path d="M6.6 11.6H3.6M6.4 15.4H3.8M17.4 11.6h3M17.6 15.4h2.6"/></g>'
  + '<circle cx="12" cy="6.6" r="2.5" fill="currentColor"/>'
  + '<ellipse cx="12" cy="14.4" rx="4.6" ry="5.6" fill="currentColor"/>'
  + '<path d="M12 9.4v10.4" stroke="#100c09" stroke-width="1.1"/></svg>';

/* 用户：虫子要「钻进夹缝」，越过夹缝的部分消失、
 不要多跑一段再整只淡出）：飞出去的虫子装进一个只覆盖**总览区域**的蒙版容器
 （overflow:hidden）。虫子越过总览边界、爬进顶栏 / 侧栏 / 底栏 / 详情时，
 越过的那部分直接被裁掉 —— 越钻越少，看起来就是钻进了缝里。
 容器层级（CSS z-index:4）在顶栏(5) / 详情(6)之下，边缘不会被画到面板上面。*/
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

 详情没开时那道缝只是一条看不见的线（实测约 27% 的虫子落进去 = 在列表中间凭空消失），
 所以默认不给；谢幕的虫子只去看得见的结构边。
藏身点放在**边界外** DIP 像素处（顶栏在总览上方 → 往上钻，
 侧栏在左边 → 往左钻；y/x 方向别搞反，反了就变成停在缝前多跑一段）—— 配合
 蒙版容器，虫子是一点点被夹缝「吃掉」的。*/
const BUG_DIP = 14;                 // 越过总览边界多深（CSS px）：虫 18px，14 足够整只钻进去
function pickBugHideout(opts) {
  opts = opts || {};
  const spots = [];
  const top = document.querySelector(".top");
  const side = document.querySelector(".side");
  const detail = document.querySelector(".detail:not([hidden]):not(#detailPrewarm)");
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
 mask=true：装进 bugClipBox 的蒙版容器里飞，越过总览边界的
 部分被裁掉；坐标换成相对容器的绝对定位。
 delayMs / fadeMs：先在起点原地淡入 fadeMs
 毫秒（透明度和影行互补），delayMs 之后才开始飞、duration 之内到边界。
 speedProfile：速度不是匀速 —— 起步慢、匀加速
 到上限后匀速（模拟劲有限），远的飞得久一点；典型距离的平均时长约 750ms。*/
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
  /* 距离短的只走加速段；长的先加速到上限再匀速 —— 距离越远用时越长。*/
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
// 下限 0 必须夹：首帧 rAF 的时间戳可能略早于 t0，p 为负时
// 算出负的 opacity —— CSS 当无效值丢弃，虫子出生那一帧会满不透明闪一下。
// delayMs 期间 p=0（停在起点），只按时间淡入（fadeMs）。
    const p = t < delayMs ? 0 : progress(t - delayMs);
// speedProfile 的进度本身就是「距离/总距离」，再套 easeInOutCubic 会二次缓动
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
    /* 淡出只在**到了藏身处之后**：缓动末段走得很慢，进度 92% 时
 离目标已不到 3px（窗口对角线那么远也一样）；再早开始变透明就是「半路消失」。*/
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

/* 点卡片时复刻 Magpie 那种「小东西飞走」：钻进夹缝里藏起来（蒙版裁掉越界部分）。*/
function flyBugAway(src) {
  try {
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const r = src.getBoundingClientRect();
    src.style.visibility = "hidden";            // 起飞后原位置不再留一只
    launchBugFlight(r.left + r.width / 2, r.top + r.height / 2,
                    pickBugHideout({seam: true}), {fadeOut: false, mask: true});
  } catch (e) { /* 动画失败不影响打开详情*/ }
}

/* 软刷新出现新未读：一只小虫从随机角落爬出来，落到标题前再显形。*/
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
  } catch (e) { /* 动画失败不影响列表*/ }
}

function applyUnread(rows) {
  unreadKeys = new Set((rows || []).map(r => `${r.project}:${r.id}`));
  /*工作台按钮上的数字不再数未读，改成「指派给我的
 未闭卡片数」——见 refreshMineCount。这里只负责行上的未读小虫。*/
}

/*工作台按钮上的数字 = 指派给我、还没关闭的卡片数（跨仓库，不跟左侧筛选）。
 「未处理」的卡片就是工作台里列出来的那些。*/
function setMineBadge(n) {
  const badge = $("#unreadN");
  if (!badge) return;
  const v = Math.max(0, Number(n) || 0);
  badge.textContent = v ? String(v) : "";
  badge.hidden = !v;
}

async function refreshMineCount() {
  const ep = state.sessionEpoch;
  if (!state.appStarted) return;
  if (!state.userName) { state.mineCount = 0; setMineBadge(0); return; }
  let items;
  try {
    items = await api("/api/board?" + new URLSearchParams({ owner: state.userName }));
  } catch (e) { return; }                     /* 读不到就保持上一次的数*/
  if (sessionStale(ep) || !state.appStarted) return;
  state.mineCount = items.length;
  setMineBadge(state.mineCount);
}

async function refreshUnread() {
  const ep = state.sessionEpoch;
  if (!state.appStarted) return;
  const sig = () => [...unreadKeys].sort().join("|");
  try {
    if (!state.userName) {
      const before = sig();
      applyUnread([]);
      /*未读真变了才重建行列表 —— 没变时重建会打断正在移动的行*/
      if (sig() !== before) renderRows();
      refreshMineCount();
      if (state.view === "mine") renderMine();
      return;
    }
    const rows = await api("/api/unread?" + unreadQuery());
    if (sessionStale(ep) || !state.appStarted) return;
    const before = sig();
    applyUnread(rows);
    if (sig() !== before) renderRows();
    refreshMineCount();
    /*工作台正开着时未读变了也要重绘，不然小虫停在旧状态*/
    if (state.view === "mine") renderMine();
  } catch (e) { /* 静默*/ }
}

/*自动刷新改成「软刷新」——只拉数据、按差量动画面板，不重载整个页面。*/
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
  const ep = state.sessionEpoch;
  if (!state.appStarted) return false;
  if (softRefreshing) return false;
  if (!opts.force && uiBusyForRefresh()) return false;
  if (state.view === "settings") return false;      // 设置页不自动刷，避免打断编辑
  softRefreshing = true;
  try {
    if (state.view === "mine") {
      /*工作台也要带上未读刷新，不然小虫一直停在旧状态*/
      await Promise.all([loadMine(), state.userName ? refreshUnread() : Promise.resolve(null)]);
      return true;
    }
    if (state.view === "week") { await loadWeek(); return true; }
    const prevItems = state.items.slice();
    const prevUnread = new Set(unreadKeys);
    const jobs = [api("/api/board?" + boardQuery())];
    jobs.push(state.userName ? api("/api/unread?" + unreadQuery()) : Promise.resolve(null));
    const [items, rows] = await Promise.all(jobs);
    if (sessionStale(ep) || !state.appStarted) return false;
    const beforeSig = JSON.stringify(prevItems);
    const afterSig = JSON.stringify(items);
    const beforeUnread = [...prevUnread].sort().join("|");
    state.items = items;
    applyUnread(rows || []);
    refreshMineCount();                         // 徽标 = 我的未处理卡数
    if (beforeSig === afterSig && beforeUnread === [...unreadKeys].sort().join("|")) {
      return true;                              // 数据没变：不动 DOM，避免每 300 秒闪一下
    }
    renderStatuses();
    renderFilterBar();
    renderRows({animate: true, prevItems, prevUnread});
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
  /*Spark 默认不在列表里，计数从 /api/stats 来，不能按当前 items 算。*/
  Object.keys(state.counts || {}).forEach(k => { counts[k] = state.counts[k]; });
  const box = $("#statuses");
  const all = (state.meta?.statuses || []).map(s => s.key);
  const keys = all;
  const frameFrom = frameBefore(box);
  const frameAnim = !!(box._frame && box._frame._mo);
  box.innerHTML = `<div class="it ${state.status ? "" : "on"}" data-s="">${esc(T("status.any"))}</div>` + keys.map(s =>
    `<div class="it ${state.status === s ? "on" : ""}" data-s="${s}">
       <span class="${stCls(s)}">${label(s)}</span><span class="n">${counts[s] || 0}</span></div>`).join("");
  frameList(box, state.status, frameFrom, frameAnim);   // 选中框上下滑到新状态
  box.querySelectorAll(".it").forEach(el => el.onclick = () => {
    state.status = el.dataset.s; leaveSettings(); resetListScroll(); loadBoard();
  });
}

/*
 指派给当前登录用户且未 closed 的卡片 —— 详情头部（.detail.mine）与卡片总览行（.row.row-mine）
 共用这一个说明；切用户 / 关闭重开 / 改指派后按新数据重绘，自然跟着变。*/
function isMyOpenCard(i) {
  return !!(state.userName && i && i.owner === state.userName && i.status !== "closed");
}

function rowHTML(i) {
  const unread = unreadKeys.has(`${i.project}:${i.id}`);
  const mine = isMyOpenCard(i);
  /*新建卡先以 0 高度入场，等小虫汇聚到齐再展开 —— 新卡插入时
 不会先把整列挤一下，邻居也不用 FLIP 硬按住。*/
  const waiting = state.swarmInKey === `${i.project}:${i.id}`;
// closed 卡片标题置灰（暖调褐灰），一眼区分已关闭与未闭
  return `<div class="row${waiting ? " row-wait" : ""}${unread ? " unread" : ""}${
    i.status === "closed" ? " row-closed" : ""}${mine ? " row-mine" : ""}${
    state.cur && state.cur.id === i.id && state.cur.project === i.project ? " on" : ""}" data-id="${esc(i.id)}" data-project="${esc(i.project)}">
    <span class="cid" title="${esc(pName(i.project))}${esc(i.id)}">${esc(pName(i.project))}${esc(i.id)}</span>
    <span class="title" title="${esc(i.title)}">${unread ? `<span class="unread-bug" title="${esc(T("row.unreadTip"))}">${BUG_SVG}</span>` : ""}${esc(i.title)}</span>
    <span><span class="${stCls(i.status)}">${esc(label(i.status))}</span></span>
    <span><span class="${prioCls(i.priority)}">${esc(i.priority || "—")}</span></span>
    <span class="tags"><span class="kindtag" title="${esc(T("field.cardType"))}">${esc(i.kind)}</span>${(i.tags || []).map(t => `<span class="tag" data-t="${esc(t)}">${esc(t)}</span>`).join("")}${
      i.moved_to_project ? `<span class="movedtag out" title="${esc(T("transfer.movedTo", {ref: `${i.moved_to_project}${i.moved_to_id}`}))}">${esc(T("row.movedTo", {ref: `${i.moved_to_project}${i.moved_to_id}`}))}</span>` : ""}${
      i.moved_out && !i.moved_to_project ? `<span class="movedtag out" title="${esc(T("transfer.movedOutHidden"))}">${esc(T("row.movedOutHidden"))}</span>` : ""}${
      i.moved_from_project ? `<span class="movedtag in" title="${esc(T("transfer.movedFrom", {ref: `${i.moved_from_project}${i.moved_from_id}`}))}">${esc(T("row.movedFrom", {ref: `${i.moved_from_project}${i.moved_from_id}`}))}</span>` : ""}${
      i.moved_in && !i.moved_from_project ? `<span class="movedtag in" title="${esc(T("transfer.movedInHidden"))}">${esc(T("row.movedInHidden"))}</span>` : ""}</span>
    <span class="upd">${esc(fmtTime(i.updated_at))}</span>
    <span class="own"><span class="ownname">${esc(i.owner || "—")}</span>${
      mine ? `<span class="minebadge" title="${esc(T("detail.mineBadge"))}">${esc(T("detail.mineBadge"))}</span>` : ""}</span></div>`;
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

/* ----------台账里卡片换了排序位置时的移动动画 ----------
 在详情里改了状态 / 优先级（或任何影响排序的字段）之后，这张卡从原位置连续滑到新的排序位置，
 被它挤动、让位的行也一起滑到各自的新位置；自动软刷新发现别处改了数据时也走这一套。
 · FLIP 版：重建行列表之前先记下每行此刻的屏幕位置（内容坐标，带着还没放完的 transform），重建后
 立刻按新顺序给每行从 translateY(旧位置 − 新位置) 滑到 0（WAAPI，只动 transform）。
 · 新位置不量重建后的 DOM：content-visibility:auto 的行在重建后的同一任务里量到的是中间布局
，所以按「旧行高 + 新顺序」从旧几何直接算出来。
 · 快速连续更新：列表刚重建、来不及可信地量 DOM 时（重建后两帧内）用上的模型推算此刻的视觉
 位置；平时直接量 DOM（含进行中的 transform）—— 两种都是从当前位置接着滑，不回跳。
 · 真实滚动容器：位置一律用相对 .content 内容顶部的坐标，滚动位置怎么变都不影响；只给可视区上下
 各多留一屏的行播动画，离得远的行直接到位。
 · 用户自己刚改的那张卡落到可视区外（或压在列标题下面）时，列表同时平滑跟滚过去，让用户看得见
 它落在哪儿（同一缓动、同一时长；用户一动滚轮 / 键盘就立刻停下让出控制）。自动软刷新不跟滚。
 · 跟滚性能：飞行中只给「起步慢速区」与「被跟的那张卡」播动画（落点那边飞到跟前
 动画已走完八九成；中段全速掠过的行不播），在飞的行加 .row-warm 解开 content-visibility 跳过（c-v:auto
 的离屏行动画 tick 每帧解锁 / 回收 → 每帧一次整页布局），首帧曲线没起步不写 scrollTop。
 · 「减少动态效果」或切换用户时瞬时到位；状态 / 字段闪烁沿用软刷新那一套 CSS 动画（减弱动效时关）。*/
const DUR_ROW = 340;                 // ms：行滑到新位置
const rowMove = {
  seq: 0,                            // 每次重建行列表 +1（过两帧才算布局落定）
  settled: true,
  until: 0,                          // 本轮移动动画的结束时刻（performance.now）
  plan: null,                        // 上模型 {top, h, anim, listTop, scrollTop, clientH, maxScroll, headH}
  follow: 0,                         // 正在跑的跟滚
};

/* 三次贝塞尔缓动求值（与 EASE_INOUT 同一条曲线）：跟滚用 rAF 逐帧写 scrollTop，要和行的 WAAPI 动画同节奏*/
function rowEase(x1, y1, x2, y2) {
  const cx = a => 3 * a, bx = (a, b) => 3 * b - 6 * a, ax = (a, b) => 1 - 3 * b + 3 * a;
  const val = (t, a, b) => ((ax(a, b) * t + bx(a, b)) * t + cx(a)) * t;
  const slope = (t, a, b) => 3 * ax(a, b) * t * t + 2 * bx(a, b) * t + cx(a);
  return x => {
    let t = Math.max(0, Math.min(1, x));
    for (let i = 0; i < 6; i++) {
      const s = slope(t, x1, x2);
      if (Math.abs(s) < 1e-6) break;
      t -= (val(t, x1, x2) - x) / s;
    }
    return val(Math.max(0, Math.min(1, t)), y1, y2);
  };
}
const EASE_INOUT_FN = rowEase(.45, .05, .25, 1);

/* 行新位置落在「起步这一屏」附近（跟滚时只给起步慢速区里看得见的行播位移动画，见 startRowMove）才播*/
function inRowWin(win, y) {
  for (const w of win) if (y >= w[0] && y <= w[1]) return true;
  return false;
}

function cancelRowFollow() {
  const f = rowMove.follow;
  if (!f) return;
  rowMove.follow = 0;
  try { cancelAnimationFrame(f.raf); } catch (e) {}
  try { f.off(); } catch (e) {}
  /* 跟滚结束 / 被用户接管 / 被新重建顶掉：过一会儿再撤掉预热标记（别把撤样式算进最后一帧），离屏行重新跳过布局*/
  if (f.warmed && f.warmed.length) {
    const els = f.warmed;
    f.warmed = [];
    setTimeout(() => { for (const el of els) { try { el.classList.remove("row-warm"); } catch (e) {} } }, 140);
  }
}

/* 换筛选 / 换视图 / 换用户：进行中的行移动与跟滚一并作废*/
function dropRowMotion() {
  rowMove.until = 0;
  rowMove.plan = null;
  cancelRowFollow();
}

/* 用户自己刚改的那张卡落到可视区外（或压进列标题下面）→ 列表跟滚到哪儿（不用跟滚返回 null）*/
function planRowFollow(prev, top, h, maxScroll) {
  const S = prev.scrollTop, head = prev.headH || 0;
  if (top >= S + head && top + h <= S + prev.clientH) return null;     // 落点已经在可视区里
  const visH = Math.max(1, prev.clientH - head);
  const ctx = Math.min(3 * h, Math.max(0, (visH - h) / 2));           // 落点旁边留几行上下文
  const want = top + h > S + prev.clientH
    ? prev.clientH - ctx - h                                          // 往下：落在视口下沿上方，下面露出几行
    : head + Math.min(2 * h, ctx);                                    // 往上：落在列标题下方
  const target = Math.max(0, Math.min(maxScroll, top - want));
  const delta = target - S;
  if (Math.abs(delta) < 2) return null;
  const screens = Math.abs(delta) / Math.max(1, prev.clientH);
  return {target, dur: Math.round(Math.min(560, DUR_ROW + Math.max(0, screens - 1) * 80))};
}

function startRowFollow(sc, from, to, dur, animEl, base, warm) {
  cancelRowFollow();
  /* warm：在飞的行（见 startRowMove）—— 提前加 .row-warm 解开 content-visibility 跳过；没有就不预热*/
  const f = {raf: 0, off: null, warmed: []};
  rowMove.follow = f;
  if (warm && warm.length) {
    for (const el of warm) { el.classList.add("row-warm"); f.warmed.push(el); }
  }
  const t0 = performance.now();
  base = Math.max(0, Math.min(dur, base || 0));          // 半路接续：这条曲线已经走了 base 毫秒（= 动画的已播量）
  const e0 = base > 0 ? EASE_INOUT_FN(base / dur) : 0;
  const span = 1 - e0;
  /* 用户自己一动滚轮 / 键盘就停下让出控制；停下的同时撤掉接续标记，别让之后的半路重建又把滚动抢回去*/
  const stop = () => { if (rowMove.follow === f) { if (rowMove.plan) rowMove.plan.followKey = ""; cancelRowFollow(); } };
  const onKey = ev => { if (/^(Arrow|Page|Home|End| |Spacebar)/.test(ev.key || "")) stop(); };
  sc.addEventListener("wheel", stop, {passive: true});
  sc.addEventListener("touchmove", stop, {passive: true});
  window.addEventListener("keydown", onKey);
  f.off = () => {
    sc.removeEventListener("wheel", stop);
    sc.removeEventListener("touchmove", stop);
    window.removeEventListener("keydown", onKey);
  };
  /* 进度跟着被跟那一行的 WAAPI 动画走（读它自己的 currentTime），滚和行才严格同拍：
 WAAPI 的 startTime 落在下一帧，和 performance.now 的起点会差出几毫秒到几十毫秒*/
  let last = from;                                       // 上一次写进去的滚动位置（首帧曲线还没起步，别写：写了会逼出一次全量布局）
  const step = now => {
    if (rowMove.follow !== f) return;
    const a = animEl && animEl._mo;
    let p;
    if (a) {
      let ct = NaN;
      try { ct = Number(a.currentTime); } catch (e) { /* 取不到就按墙钟*/ }
      if (!isFinite(ct)) ct = (typeof now === "number" ? now : performance.now()) - t0;
      p = Math.max(0, Math.min(1, (ct + base) / dur));
    } else {
      p = Math.max(0, Math.min(1, (performance.now() - t0 + base) / dur));
    }
    /* 接续段把剩下的曲线重新归一：从当前滚动位置（from）沿同一条缓动的剩余部分走到 to，不跳*/
    const e = EASE_INOUT_FN(p);
    const next = span > 0.0001 ? from + (to - from) * (e - e0) / span : to;
    if (p >= 1 || Math.abs(next - last) > 0.01) { sc.scrollTop = next; last = next; }
    if (p < 1) f.raf = requestAnimationFrame(step); else cancelRowFollow();
  };
  f.raf = requestAnimationFrame(step);
}

/* 行列表重建前这一刻的几何（内容坐标 = 相对滚动容器 .content 内容顶部，含滚动偏移）。
 可信时直接量 DOM（rect 带着进行中的 transform，就是此刻的视觉位置）；重建后两帧内量到的是
 中间布局，改用上模型推算此刻的视觉位置（进行中的动画读它自己的进度）。台账页没显示时返回 null。*/
function rowSnapshot(box) {
  const sc = box && box.parentElement;
  if (!sc || !sc.clientHeight || !box.getClientRects().length) return null;
  if (MOTION.suppress) return null;
  if (rowMove.settled) {
    const cr = sc.getBoundingClientRect();
    const st = sc.scrollTop;
    const top = new Map(), h = new Map();
    box.querySelectorAll(".row").forEach(el => {
      const r = el.getBoundingClientRect();
      top.set(rowKeyOf(el), r.top - cr.top + st);
      h.set(rowKeyOf(el), r.height);
    });
    const head = sc.querySelector(".colhead");
    return {top, h, listTop: box.getBoundingClientRect().top - cr.top + st, scrollTop: st,
            clientH: sc.clientHeight, maxScroll: Math.max(0, sc.scrollHeight - sc.clientHeight),
            headH: head ? head.getBoundingClientRect().height : 0, crTop: cr.top, exact: true};
  }
  const p = rowMove.plan;
  if (!p) return null;
  const top = new Map();
  p.top.forEach((_, k) => top.set(k, rowModelTop(p, k)));
  return {top, h: p.h, listTop: p.listTop, scrollTop: p.scrollTop, clientH: p.clientH,
          maxScroll: p.maxScroll, headH: p.headH, crTop: null, exact: false};
}

/* 行在「上模型」里此刻的视觉位置（内容坐标）：进行中的动画按它自己的已播时间套同一条缓动曲线求值。
 被换下的旧元素上的 WAAPI 动画照样在跑，所以模型只认它自己的 currentTime，不再量任何 DOM。*/
function rowModelTop(p, k) {
  const to = p.top.get(k);
  if (to == null) return null;
  const a = p.anim.get(k);
  if (!a) return to;
  let prog = 1;
  try {
    const mo = a.el && a.el._mo;
    if (mo && mo.playState === "running" && a.dur > 0) {
      const ct = Number(mo.currentTime) + (a.cut || 0);      // 负延迟的接续段：active time = currentTime + 已播
      if (isFinite(ct)) prog = EASE_INOUT_FN(Math.max(0, Math.min(1, ct / a.dur)));
    }
  } catch (e) { /* 取不到进度就按到位算*/ }
  return to + (a.from - to) * (1 - prog);
}

/* 重建后调：两帧（或 150ms 兜底）之内布局不算落定 —— 这期间不量新 DOM 的几何*/
function markRowsBuilt() {
  const seq = ++rowMove.seq;
  rowMove.settled = false;
  const done = () => { if (seq === rowMove.seq) rowMove.settled = true; };
  try { requestAnimationFrame(() => requestAnimationFrame(done)); } catch (e) {}
  setTimeout(done, 150);
}

/* 重建后紧接着调（同一任务里只改样式、不量布局）：把还在飞的行接到新列表上，旧位置 → 新位置。
 prev 是重建前量到（或模型推算）的旧几何；动效关闭 / 台账页没显示时直接清掉。*/
function startRowMove(box, prev, opts) {
  opts = opts || {};
  const animate = !!opts.animate;
  const now = performance.now();
  const rows = [...box.querySelectorAll(".row")];
  const moving = rowMove.until > now;
  const oldPlan = moving ? rowMove.plan : null;
  cancelRowFollow();
  if (!rows.length) { rowMove.plan = null; rowMove.until = 0; return; }
  const allow = !!prev && motionAllowed();
  /* 新位置：列表顶端 + 之前各行的高度（老行沿用重建前量到的行高，新行按中位行高，等待展开的新卡 0）*/
  let plan = null, follow = null, dur = 0, lo = 0, hi = 0, moved = 0;
  if (allow) {
    const hs = [...prev.h.values()].filter(x => x > 0).sort((a, b) => a - b);
    const hTyp = hs.length ? hs[Math.floor(hs.length / 2)] : 40;
    const top = new Map(), hNew = new Map();
    let y = prev.listTop, sumNew = 0, sumOld = 0;
    prev.h.forEach(x => { sumOld += x; });
    for (const el of rows) {
      const k = rowKeyOf(el);
      const known = prev.h.get(k);
      const h = known > 0 ? known : (el.classList.contains("row-wait") ? 0 : hTyp);
      top.set(k, y); hNew.set(k, h);
      y += h; sumNew += h;
    }
    const maxScroll = Math.max(0, prev.maxScroll + (sumNew - sumOld));
    if (animate && opts.follow && top.has(opts.follow) && prev.top.has(opts.follow)) {
      follow = planRowFollow(prev, top.get(opts.follow), hNew.get(opts.follow), maxScroll);
    }
    /* 半路接续（软刷新 / 未读变化等重建撞上跟滚）：上一段是替用户跟某张卡，这张卡还没落进可视区 →
 接着把剩下的跟滚走完（用户一动滚轮 / 键盘就撤掉 followKey，不会抢回控制）*/
    const contKey = !follow && moving && oldPlan && oldPlan.followKey ? oldPlan.followKey : "";
    if (contKey && top.has(contKey) && hNew.get(contKey) > 0) {
      follow = planRowFollow(prev, top.get(contKey), hNew.get(contKey), maxScroll);
    }
    const fKey = follow ? (opts.follow || contKey) : "";
    dur = animate ? Math.max(DUR_ROW, follow ? follow.dur : 0)
                  : Math.max(80, Math.min(DUR_ROW, moving ? rowMove.until - now : DUR_ROW));
    plan = {top, h: hNew, anim: new Map(), listTop: prev.listTop, scrollTop: prev.scrollTop,
            clientH: prev.clientH, maxScroll, headH: prev.headH, followKey: fKey};
    const S = prev.scrollTop;
    lo = S - prev.clientH; hi = S + 2 * prev.clientH;      // 只给可视区上下各多留一屏的行播动画
    if (follow) {
      /* 跟滚飞行：只给「看得见它们动」的行播位移动画 —— 缓动两头是慢速区（前 ~15% 的时间只走全程 6% 的距离），
 起步这一屏里、外加慢速起步时还要滚进来四分之一屏的行都要滑；被跟的那张卡（跟滚让它一直待在视口里）也滑。
 其余在飞的行不播：中段全速掠过的行每帧掠过 3~7 行高；落点那边的行等视口飞到跟前时动画早已走完八九成
 （到达时离落点只剩几 px），直接到位看不出差别 —— 同时挂着的位移动画 / 合成层从八九十个降到 1~25 个，
 重建那一帧的布局、绘制与分层跟着降。*/
      const c = prev.clientH, T = follow.target, up = T < S, slow = c * 0.25;
      plan.win = up ? [[S - slow, S + c]] : [[S, S + c + slow]];
    }
  }
  const prevMap = new Map((opts.prevItems || []).map(i => [`${i.project}:${i.id}`, i]));
  const curMap = new Map(state.items.map(i => [`${i.project}:${i.id}`, i]));
  const swarmKey = state.swarmInKey;
  let swarmEl = null;
  if (swarmKey) rows.forEach(el => { if (rowKeyOf(el) === swarmKey) swarmEl = el; });
  const crawl = [];
  for (const el of rows) {
    const k = rowKeyOf(el);
    const oldTop = prev ? prev.top.get(k) : null;
    if (oldTop == null) {
      /*新建卡先以 .row-wait（0 高度）进场，等小虫汇聚到齐再展开，邻居位置不动*/
      if (animate && el !== swarmEl) {
        el.classList.add("row-enter");
        setTimeout(() => el.classList.remove("row-enter"), 520);
      }
      continue;
    }
    if (curMap.has(k) && unreadKeys.has(k) && opts.prevUnread && !opts.prevUnread.has(k)) crawl.push(el);
    if (!plan) continue;
    if (animate) {
      const old = prevMap.get(k), cur = curMap.get(k);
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
    const to = plan.top.get(k);
    /* 这一段重建撞上上一段滑到半路（别处更新引发的软刷新 / 未读变化 / 连续两次提交）：
 落点没变就沿用原动画的起止点、时长和曲线，用负延迟从「已经播了多久」接着播 ——
 新元素在当前位置以原速度直接接上，不重新从静止起步（否则会顿两帧再慢慢加速）。
 落点变了（第二次更新又换了顺序）才从当前视觉位置新起一段。*/
    const oa = oldPlan ? oldPlan.anim.get(k) : null;
    if (oa && Math.abs(oa.to - to) < 0.01) {
      let elapsed = NaN, zero = null;
      try {
        const om = oa.el && oa.el._mo;
        if (om) {
          const dl = om.effect && om.effect.getTiming ? (Number(om.effect.getTiming().delay) || 0) : 0;
          elapsed = Number(om.currentTime) - dl;               // active time：负延迟的段要把已播的那截加回来
          if (typeof om.startTime === "number" && isFinite(om.startTime)) zero = om.startTime + dl;   // 曲线零点（active=0 的时间线时刻）
        }
      } catch (e) { /* 按已播 0 算*/ }
      if (!isFinite(elapsed) || elapsed < 0) elapsed = 0;
      if (elapsed < oa.dur - 16) {
        const cut = Math.min(elapsed, oa.dur - 16);
        plan.anim.set(k, {el, from: oa.from, to, dur: oa.dur, cut});
        const ca = play(el, [{transform: `translateY(${oa.from - to}px)`}, {transform: "translateY(0px)"}],
                        {duration: oa.dur, easing: EASE_INOUT, delay: -cut});
        /* 负延迟 −cut 让缓动从「已播 cut 毫秒」处接着走；startTime 默认要等下一帧才定（新元素原地多停一帧），
 所以直接把起点钉在原动画的曲线上：startTime = 曲线零点 + cut —— 新动画在每个时间线时刻的
 active time 都等于原动画继续播下去的值（位置、速度都接得上，不跳也不停；连着接续也对）。*/
        try {
          if (ca && zero != null) ca.startTime = zero + cut;
        } catch (e) { /* 钉不上就按默认（下一帧起步，仍不跳）*/ }
        moved++;
        continue;
      }
    }
    const dy = oldTop - to;
    if (Math.abs(dy) < 0.5) continue;                         // 没动
    /* 离得远的行直接到位：跟滚飞行按「起步慢速区」窗口（被跟的那张卡始终滑），其余按可视区上下各一屏*/
    if (plan.win ? (!inRowWin(plan.win, to) && k !== plan.followKey) : (to < lo || to > hi)) continue;
    plan.anim.set(k, {el, from: oldTop, to, dur});
    play(el, [{transform: `translateY(${dy}px)`}, {transform: "translateY(0px)"}],
         {duration: dur, easing: EASE_INOUT});
    moved++;
  }
  rowMove.plan = plan;
  rowMove.until = moved ? now + dur : 0;
  let warm = null;
  if (follow && moved && plan) {
    /* 预热在飞的行（加 .row-warm → content-visibility:visible）：c-v:auto 的行挂着 WAAPI 动画时，每帧动画 tick
 的样式失效都会让它解锁 / 回收一次（每帧一次整页布局，实测 4~8ms 的强制布局，连动画本身都被拖慢）。没挂
 动画的行被视口扫过时不会触发重排（实测纯滚动逐帧布局 ≈ 0），不用预热。*/
    const seen = new Set();
    warm = [];
    for (const [k, a] of plan.anim) {
      if (a.el && !seen.has(a.el)) { seen.add(a.el); warm.push(a.el); }
    }
    if (!warm.length) warm = null;
  }
  if (follow && moved) {
    const fa = plan.anim.get(plan.followKey);
    startRowFollow(box.parentElement, prev.scrollTop, follow.target, fa ? fa.dur : dur, fa ? fa.el : null, fa ? fa.cut : 0, warm);
  }
  if (swarmKey) state.swarmInKey = "";
  if (swarmEl) {
    const target = swarmEl;
    /*中间插入时接缝改用上一张卡的旧几何算（插入前后位置不变）；插在最前时用下一张卡的旧 top*/
    let seamY = null;
    if (prev && prev.exact && prev.crTop != null) {
      const vp = (k, bottom) => prev.top.get(k) - prev.scrollTop + prev.crTop + (bottom ? prev.h.get(k) : 0);
      const pv = target.previousElementSibling;
      if (pv && pv.classList.contains("row") && prev.top.has(rowKeyOf(pv))) seamY = vp(rowKeyOf(pv), true);
      if (seamY == null) {
        const nx = target.nextElementSibling;
        if (nx && nx.classList.contains("row") && prev.top.has(rowKeyOf(nx))) seamY = vp(rowKeyOf(nx), false);
      }
    }
    requestAnimationFrame(() => { if (target.isConnected) swarmInRow(target, seamY); });
    setTimeout(() => {                     // 后台标签页 rAF 不跑时兜底：别让新卡一直 0 高度藏着
      if (target.isConnected && target.classList.contains("row-wait")
          && !target.dataset.swarmStarted) swarmInRow(target);
    }, 600);
  }
  crawl.slice(0, 6).forEach(bugCrawlIn);          // 一次最多爬 6 只，别糊满屏
}

/*新建卡的「小虫汇聚」进场。
 新卡在列表里先占 0 高度（.row-wait），24 只虫子从看得见的结构夹缝出发，
 飞到「新卡将要出现」的那条缝里，越钻越显（mask）、到点淡出；全部到达后
 把这一行展开到自然高度并淡入，下面的卡片被高度撑开、自然滑下去。*/
function swarmInRow(el, seamY) {
  if (el.dataset.swarmStarted) return;
  el.dataset.swarmStarted = "1";
  const settle = () => {
    try {
      el.classList.remove("row-wait");
      el.style.height = ""; el.style.overflow = ""; el.style.transition = "";
      el.style.opacity = ""; el.style.pointerEvents = "";
    } catch (e) { /* 忽略*/ }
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
    /* 第一只虫子到达就开始占位：卡片一边长高一边淡入，不再等全部到齐后顿一下。*/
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
          /* 第一只虫子到就快速弹开：高度 180ms、透明度 140ms，
 不要「聚拢 → 停顿 → 再淡入」的三段式。*/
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
      } catch (e) { /* 行被重绘了就忽略*/ }
      if (left <= 0) finish();
    }
    for (let i = 0; i < total; i++) {
      const from = pickBugHideout();
      const tx = r.left + 8 + Math.random() * Math.max(1, r.width - 16);
      /* 聚到「插入的那条缝」：优先用调用方按旧几何算好的 seamY。*/
      const seam = (seamY == null) ? r.top : seamY;
      const ty = seam + (Math.random() - 0.5) * 4;
      /* 到达时间拉开约 300ms，卡片才有「越来越不透明」的过程，而不是一闪。*/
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
  const now = performance.now();
  const inFlight = rowMove.until > now && !!rowMove.plan;
  if (opts.fresh) dropRowMotion();                  // 换筛选 / 换视图：整张列表换掉，不接续
  /*要播移动（数据更新后的重排）或还有行没滑到位（别的重建，如已读标记 / 未读变化）
 → 重建前先记下此刻的几何；重建后按新顺序接着滑。同一任务里重建后不再量布局。*/
  const keep = !opts.fresh && (animate || (inFlight && opts.keepMotion !== false));
  const prev = keep ? rowSnapshot(box) : null;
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
  markRowsBuilt();                                  // 之后到落定前（两帧）不量新行的几何
  if (keep) startRowMove(box, prev, opts);
  else { rowMove.plan = null; rowMove.until = 0; }
}

/* ---------- 工作台：指派给「我」的卡片（跨仓库） ----------*/
async function loadMine(animate = true) {
  const ep = state.sessionEpoch;
  if (!state.appStarted) return;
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
// 工作台只列未闭卡片；closed 不再提醒被指派的人
// 跟随左侧仓库筛选——选了仓库只列该仓库的卡，
// 「全部仓库」才列全部。
    const q = new URLSearchParams({owner: state.userName});
    if (state.project) q.set("project", state.project);
    const mine = await api("/api/board?" + q);
    if (sessionStale(ep) || !state.appStarted) return;
    state.mine = mine;
  } catch (e) {
    if (sessionStale(ep) || !state.appStarted) return;
    state.mine = [];
    toast(e.message, true);
    return;
  }
  if (sessionStale(ep) || !state.appStarted) return;
  renderMineBar();
  /*没选仓库时这份清单就是「我的全部未闭卡」，顺手把标题栏徽标同步掉；
 选了仓库只列该仓库，徽标仍以跨仓库总数（refreshMineCount）为准。*/
  if (!state.project) { state.mineCount = state.mine.length; setMineBadge(state.mineCount); }
  renderMine(animate);
}

/*工作台里卡片离开（转派给别人 / 关闭）→ 化作一撮小虫，各自沿弧线
 爬向随机角落（和未读小虫飞走同一套 Bezier 飞行器）。
 明：
 · 虫子 24 只，从这一行的**各个位置**随机冒出；
 · 虫子先散开、卡片后消失——旧行克隆成固定定位的「影行」留在原位，
 虫子飞走后影行淡出（营造「卡片变成虫子飞走」）；
 · 消失行为抄未读小虫（飞到 pickBugHideout 的夹缝藏身点，钻进缝里就没了）。
 总览区域的蒙版容器（launchBugFlight 的 mask），藏身点放在边界外 14px ——
 越钻越少，不会在缝前多跑一段、也不整只淡出。
 prefers-reduced-motion 或行不可见（陈旧 DOM）时直接不放。*/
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
    /*
 · 影行（卡片）透明度 100% → 0 在 100ms 内完成；
 · 小虫透明度与影行**互补**（虫 10% ↔ 卡 90%），同一 100ms 内淡入；
 · 影行掉到 50%（即 50ms 时）小虫才开始移动。
 24 只同时淡入/起飞（不再错峰），起点分散在整行各处。*/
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
                       delayMs: 50, fadeMs: 100, size: 18});   // 卡片 50% 时起飞
    }
  } catch (e) { /* 动画失败不影响列表*/ }
}

/*工作台上面那行摘要（工作台 · 指派给谁 · [仓库] · N 条）单独画 ——
 切语言时只重画它，不用重新拉数据。没设用户名时是「工作台 · 未设置用户名 · 0 条」。*/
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
  /*谢幕动画只给**语义上消失**的卡——
 转派给别人 / 关闭（仍在当前筛选范围内却没了）。
 切仓库筛选导致别的仓库的行消失时静默移除，不放小虫

在别的页面（台账 / 周报）处理掉的卡，
 切回工作台时也不放小虫——只有停在工作台时发生的离开才放动画。
 实现：切进工作台那一次 loadMine(false)，只静默换列表、不触发谢幕。*/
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
  if (state.view === "mine") loadMine();
  else if (state.view === "week") loadWeek();
}

/* ---------- 详情 ----------*/
/*详情浮层的进退与切卡动效 ----------
 · 打开：浮层从软件右侧滑出（先加速再减速，快一些）；关闭：滑回右侧；
 · 面板开着时点另一张卡：按目标卡在当前列表里比当前卡靠上还是靠下决定方向 ——
 目标在上方 → 当前内容往下滑出、目标内容从上方滑入；目标在下方 → 内容往上滑、新内容从下方滑入；
 列表里找不到上下关系（引用跳转 / 跨仓库）→ 淡入淡出；
 · 只动 transform / opacity；「减少动态效果」或切换用户时瞬时完成。*/
const detailMotion = {shown: false};

function detailSwapDir(id, project) {
  const cur = state.cur;
  if (!cur || !detailMotion.shown) return "";
  const box = state.view === "mine" ? $("#mineRows") : $("#rows");
  if (!box) return "fade";
  const rows = [...box.querySelectorAll(".row")];
  const from = rows.findIndex(r => rowKeyOf(r) === `${cur.project}:${cur.id}`);
  const to = rows.findIndex(r => rowKeyOf(r) === `${project}:${id}`);
  if (from < 0 || to < 0) return "fade";
  if (to === from) return "";                       // 同一张卡重绘：不切
  return to < from ? "down" : "up";
}

/*详情头部「↔」加宽 / 还原双向动画。
 只切 .wide 样式（不重绘内容），从当前实际宽度接续到目标宽度；快速连点先读当前宽度再取消旧动画，
 从停止处反向接续；减少动态效果 / 切换用户瞬时到位。宽度受 .wide 的 max-width 限制，目标以切换后实测为准。*/
function stopDetailWidth(box) {
  if (box && box._wmo) {
    try { box._wmo.cancel(); } catch (e) {}
    box._wmo = null;
  }
}

function applyDetailWideUi(box, wide) {
  if (box) box.classList.toggle("wide", !!wide);
  const wb = $("#dwide");
  if (wb) {
    wb.classList.toggle("on", !!wide);
    wb.title = wide ? T("detail.restoreWidth") : T("detail.widen");
    wb.setAttribute("aria-pressed", wide ? "true" : "false");
  }
}

function toggleDetailWide(force) {
  const box = $("#detail");
  const want = typeof force === "boolean" ? force : !state.detailWide;
  if (!box || box.hidden) { state.detailWide = want; applyDetailWideUi(box, want); return; }
  const curW = box.getBoundingClientRect().width;
  stopDetailWidth(box);
  state.detailWide = want;
  applyDetailWideUi(box, want);
  if (!curW) return;
  const targetW = box.getBoundingClientRect().width;
  if (!targetW || Math.abs(targetW - curW) < 0.5) return;
  if (!motionAllowed() || typeof box.animate !== "function") return;
  const a = box.animate([{width: curW + "px"}, {width: targetW + "px"}],
    {duration: DUR_WIDE, easing: EASE_INOUT, fill: "both"});
  box._wmo = a;
  a.finished.then(() => {
    if (box._wmo !== a) return;
    try { a.cancel(); } catch (e) {}
    box._wmo = null;
  }, () => {});
}

function detailPanelIn() {
  const box = $("#detail");
  const wrap = document.querySelector(".wrap");
  if (!box || box.hidden) return;
  detailMotion.shown = true;
  box.classList.remove("leaving");
  if (box._atRest) return;                          // 已在原位（同卡重绘）：不动
  let dx = 0;
  if (box._mo && wrap) {                            // 正往外滑的半路被叫回来：从当前可视位置滑回去
    dx = Math.max(0, box.getBoundingClientRect().right - wrap.getBoundingClientRect().right);
  } else {
    dx = box.offsetWidth || 430;                    // 从软件右侧滑出
  }
  box._atRest = true;
  stopAnim(box);
  box.style.transform = "";
  if (!motionAllowed() || dx <= 0) return;
  play(box, [{transform: `translateX(${dx}px)`}, {transform: "translateX(0px)"}],
       {duration: DUR.detailIn, easing: EASE_INOUT});
}

function detailPanelOut() {
  const box = $("#detail");
  const wrap = document.querySelector(".wrap");
  detailMotion.shown = false;
  if (!box || box.hidden) return;
  box._atRest = false;
  const finish = () => {
    if (detailMotion.shown) return;                 // 期间又被打开：面板留在原地
    stopAnim(box);
    box.classList.remove("leaving");
    box.style.transform = "";
    box.hidden = true;
  };
  if (!motionAllowed() || typeof box.animate !== "function") { finish(); return; }
  let dx0 = 0;
  if (box._mo && wrap) dx0 = Math.max(0, box.getBoundingClientRect().right - wrap.getBoundingClientRect().right);
  box.classList.add("leaving");
  play(box, [{transform: `translateX(${dx0}px)`}, {transform: "translateX(100%)"}],
       {duration: DUR.detailOut, easing: EASE_INOUT}, finish);
}

/*冷启动第一次打开详情时，详情浮层第一次成为独立合成层做 GPU 光栅化 ——
 WebView2 要现场编译 Skia Graphite / Dawn 渲染管线（实测在 GPU 进程阻塞合成器 100ms 以上，
 滑入被卡成几大跳）；同一进程里这些管线只编译一次（热开每块瓦片 0.2ms 以内）。
 进主界面后在后台挂一份同结构、同 CSS 的静态详情，1% 透明度、点不到、不碰任何状态，
 0.9 秒后移除：把首次编译挪出点击路径，首次打开和后续打开一样顺。*/
let _prewarmTimer = 0;
function prewarmDetail() {
  if (document.getElementById("detailPrewarm")) return;
  try {
    const host = document.createElement("div");
    host.id = "detailPrewarm";
    host.className = "detail mine";
    host.setAttribute("aria-hidden", "true");
    host.setAttribute("inert", "");
    const card = (sec, body, extraCls) => `<section class="card${extraCls || ""}" data-sec="${sec}">
      <div class="ct"><button type="button" class="cttitle" tabindex="-1"><span>${sec === "update" ? "更新" : sec === "timeline" ? "时间线" : "描述"}</span><span class="hint"></span></button>
      <button type="button" class="ctbtn maxbtn" tabindex="-1">${MAX_SVG}</button>
      <button type="button" class="ctbtn foldbtn" tabindex="-1"><span class="fold"></span></button></div>
      <div class="cb${sec === "timeline" ? " tlcb" : ""}">${body}</div></section>`;
    const tl = `<div class="e e-created"><time>2026-12-27 09:00:00 · unpaala</time>创建了卡片</div>` + Array.from({length: 10}, (_, i) => `<div class="e e-comment"><time>2026-12-27 10:00:00 · Hera</time>
      <div class="cmt-text">第 ${i + 1} 条进展：排查界面白屏与详情滑入，附一行 <code class="mdcode">renderDetail()</code>、<b>加粗文字</b> 与英文 sample text。</div></div>`).join("")
      + `<div class="e e-changed"><time>2026-12-27 10:05:00 · Hera</time><div class="chg"><span>状态 <b>Open</b> → <b>In Progress</b></span><span>指派给 <b>Hera</b></span></div></div>`;
    host.innerHTML = `<button class="xwide" tabindex="-1">↔</button>
      <button class="x" tabindex="-1">×</button>
      <div class="dcontent"><div class="dhead">
        <h2><span class="did">BugTavern#1</span>界面偶发白屏 sample title</h2>
        <div class="dmeta"><span class="st st-new">Open</span><span class="pmark p0">P0</span>
          <span class="dm own"><i>指派给</i>unpaala</span><span class="minebadge">我的</span>
          <span class="dm upd"><i>更新</i>2026-12-27 10:00</span>
          <button type="button" class="dmore-btn" tabindex="-1">▾</button></div>
        <div class="dmore"><span><b>类型</b>Bug</span><span><b>作者</b>unpaala</span><span><b>创建</b>2026-12-27 09:00</span></div>
      </div>
      <div class="body">
        ${card("update", `<div class="upgrid">
          <label class="upf"><span class="upk">状态</span><span class="upv"><select tabindex="-1"><option>Open</option><option>In Progress</option></select></span></label>
          <label class="upf"><span class="upk">优先级</span><span class="upv"><select tabindex="-1"><option>P0</option></select></span></label>
          <label class="upf"><span class="upk">指派给</span><span class="upv"><span class="owncombo"><input value="unpaala" tabindex="-1"><button type="button" class="ownbtn" tabindex="-1">▾</button></span></span></label>
          <label class="upf"><span class="upk">截止</span><span class="upv"><span class="duewrap due-empty"><input type="date" aria-label="截止" tabindex="-1"><span class="dueph">年/月/日</span></span></span></label>
        </div>
        <div class="typefield"><div class="k">类型</div><div class="typepick"><button type="button" class="typechip on" tabindex="-1">Bug</button><button type="button" class="typechip" tabindex="-1">Add</button></div></div>
        <div class="tagfield"><div class="k">标签 <button type="button" class="mini" tabindex="-1">＋</button></div><div class="tagpick"><button type="button" class="typechip tagchip on" tabindex="-1">UI</button><button type="button" class="typechip tagchip" tabindex="-1">动画</button></div></div>
        <div class="composer"><textarea rows="3" tabindex="-1">示例更新文本 sample text</textarea>
          <div class="pend"><span class="pf"><span class="pn">附件文件名.txt</span><span class="ps">1.2 KB</span><button type="button" class="px" tabindex="-1">×</button></span></div>
          <div class="cact"><label class="pick">选择文件</label><span class="grow"></span><button type="button" class="primary" tabindex="-1">记下更新</button></div></div>`)}
        <div class="splitter"></div>
        ${card("timeline", `<div class="tlscroll"><div class="tl">${tl}<button class="tl-more" tabindex="-1">更早的 2 条</button></div></div><div class="tlrail">${Array.from({length: 8}, (_, i) => `<button type="button" class="tlnode${i ? "" : " on"}" tabindex="-1"><span></span></button>`).join("")}</div>`)}
        <div class="splitter"></div>
        ${card("desc", `<div class="field"><div class="k"></div><div class="v">描述正文：打开设置页再切回台账时偶发白屏。期望不白屏。<br><b>加粗标题</b>　<code class="mdcode">sample()</code><br><div class="mdli">• 复现步骤一：打开设置</div><div class="mdli">• 复现步骤二：按 Esc 切回</div><div class="mdli">• 期望：不白屏 expectations</div><div class="mdli">• 补充说明：多行文字用来撑出滚动条</div><div class="mdli">• 再补一行</div><div class="mdli">• 最后一行</div></div></div>`, " main")}
      </div></div>`;
    const wrap = document.querySelector(".wrap");
    (wrap || document.body).appendChild(host);
// 像真实详情那样当一次独立合成层从右侧滑入（1% 不透明度看不见）：让光栅化走同一条
// 合成层 / 裁剪 / 变换管线，而不是根层里的普通绘制。
    try {
      if (motionAllowed() && typeof host.animate === "function") {
        host.animate([{transform: "translateX(430px)"}, {transform: "translateX(0px)"}],
                     {duration: DUR.detailIn, easing: EASE_INOUT});
      }
    } catch (e) {}
    clearTimeout(_prewarmTimer);
    _prewarmTimer = setTimeout(() => {
      const n = document.getElementById("detailPrewarm");
      if (n) n.remove();
    }, 900);
  } catch (e) { /* 预热失败不影响台账*/ }
}

function saveDetailScrolls(root) {
  return [...root.querySelectorAll("*")].filter(el => el.scrollTop || el.scrollLeft)
    .map(el => [el, el.scrollTop, el.scrollLeft]);
}

/* 切卡：旧内容整块搬进盖在上面的影层 .dghost，和新内容一起上下滑（连续快速切卡时从当前位置接着滑）*/
function slideDetailContent(box, old, dir) {
  if (!old || !motionAllowed() || typeof box.animate !== "function") return;
  box.querySelectorAll(".dghost").forEach(g => g.remove());   // 上一段没放完的影层直接丢弃
  const cur = box.querySelector(".dcontent");
  if (!cur) return;
  const boxRect = box.getBoundingClientRect();
  const offY = cur.getBoundingClientRect().top - boxRect.top;  // 新内容可能正从半路滑入：接着这个位置走
  const saved = saveDetailScrolls(old);
  stopAnim(cur);
  cur.style.transform = "";
  cur.style.opacity = "";
  const ghost = document.createElement("div");
  ghost.className = "dghost";
  old.style.transform = "";
  old.style.opacity = "";
  ghost.appendChild(old);
  saved.forEach(([el, top, left]) => { el.scrollTop = top; el.scrollLeft = left; });
  box.appendChild(ghost);
  if (dir === "fade") {
    play(ghost, [{opacity: 1}, {opacity: 0}], {duration: 180, easing: "linear"}, () => ghost.remove());
    play(cur, [{opacity: 0}, {opacity: 1}], {duration: 180, easing: "linear"});
    return;
  }
  const h = box.clientHeight || 1;
  const s = dir === "down" ? 1 : -1;               // 目标在上方 → 旧内容往下（+h）滑出，新内容从上方（-h）滑入
  ghost.classList.add(s > 0 ? "line-top" : "line-bottom");
  play(ghost, [{transform: `translateY(${offY}px)`}, {transform: `translateY(${s * h}px)`}],
       {duration: DUR.detailSwap, easing: EASE_INOUT}, () => ghost.remove());
  play(cur, [{transform: `translateY(${offY - s * h}px)`}, {transform: "translateY(0px)"}],
       {duration: DUR.detailSwap, easing: EASE_INOUT});
}

async function openDetail(id, project) {
  const ep = state.sessionEpoch;
  const seq = (state.detailSeq = (state.detailSeq || 0) + 1);
  const stale = () => sessionStale(ep) || !state.appStarted || seq !== state.detailSeq;
  const dir = detailSwapDir(id, project);       // 点下去那一刻先定方向（列表还没被重绘）
  const qs = new URLSearchParams({ id });
  if (project) qs.set("project", project);
  const d = await api("/api/item?" + qs);
  if (stale()) return;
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
  let curTags = [];
  try { curTags = await api("/api/tags?project=" + encodeURIComponent(d.project)); }
  catch (e) { /* 标签清单拿不到不影响看详情*/ }
  if (stale()) return;
  state.curTags = curTags;
  let curTypes = [];
  try { curTypes = await api("/api/types?project=" + encodeURIComponent(d.project)); }
  catch (e) { /* 类型清单拿不到不影响看详情*/ }
  if (stale()) return;
  state.curTypes = curTypes;
  const curMembers = await fetchMembers(d.project);
  if (stale()) return;
  state.curMembers = curMembers;
// 打开详情 = 对当前用户标记已读（失败静默）
  if (state.userName) {
    api("/api/item/read", { id: d.id, project: d.project, actor: state.userName })
      .then(() => {
        if (stale()) return;
        unreadKeys.delete(`${d.project}:${d.id}`); renderRows(); refreshUnread();
      })
      .catch(() => {});
  }
  renderRows();
  if (state.view === "mine") renderMine();
  document.querySelector(".wrap").classList.add("withDetail");
  const box = $("#detail");
// 面板还在往里滑时点到别的卡：只换内容，不再叠一层上下切卡（免得两种动作挤在一起）
  const old = (dir && detailMotion.shown && !box._mo) ? box.querySelector(".dcontent") : null;
  renderDetail();                             // 画新内容（面板原本没开时随后从右侧滑出）
  if (old) slideDetailContent(box, old, dir);
  detailPanelIn();
}

/* 详情板块头：标题（点击折叠）+ 最大化 + 收起/展开*/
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

/* 时间线右侧目录节点的悬浮说明*/
function timelineNodeTitle(e) {
  const p = e.payload || {};
  let what = "";
  if (e.kind === "comment") what = (p.text || T("timeline.update")).replace(/\s+/g, " ").slice(0, 48);
  else if (e.kind === "status") what = `${label(p.from)} → ${label(p.to)}`;
  else if (e.kind === "changed") what = Object.entries(p)
    .map(([k, v]) => `${fieldLabel(k)}=${fmtChange(k, v)}`).join(BTI18N.listSep()).slice(0, 48);
  else if (e.kind === "created") what = T("timeline.created");
  else if (e.kind === "transfer") {
    const fp = e.payload || {};
    if (fp.hidden) {
      what = fp.direction === "out" ? T("transfer.movedOutHidden") : T("transfer.movedInHidden");
    } else {
      const ref = fp.direction === "out"
        ? `${fp.to_project || ""}${fp.to_id || ""}`
        : `${fp.from_project || ""}${fp.from_id || ""}`;
      what = fp.direction === "out" ? T("transfer.movedTo", {ref}) : T("transfer.movedFrom", {ref});
    }
  }
  else what = String(p.text || p.note || e.kind);
  return `${String(e.at || "").replace("T", " ")} · ${e.actor || "user"} · ${what}`;
}

function refText(r, fallbackProject) {
  if (!r) return "";
  const p = r.project || fallbackProject || "";
  return `${r.name || p}${r.id || ""}`;
}

function renderDetail() {
  const d = state.cur;
  const box = $("#detail");
  box.hidden = false;
  const f = (k, v, refs) => v ? `<div class="field"><div class="k">${k}</div><div class="v">${mdRender(v, refs || {}).replace(/\n/g, "<br>")}</div></div>` : "";
  const desc = descText(d);
  const tr = d.transfer || {};
  const movedOut = !!(d.moved_to_project || d.moved_out || tr.moved_out);
  const movedIn = !!(d.moved_from_project || d.moved_in || tr.moved_in);
  const targetVisible = !!(d.moved_to_project && d.moved_to_id && d.moved_out_visible !== false);
  const originVisible = !!(d.moved_from_project && d.moved_from_id && d.moved_in_visible !== false);
  const mvTo = targetVisible
    ? (tr.moved_to || {project: d.moved_to_project, id: d.moved_to_id}) : null;
  const mvFrom = originVisible
    ? (tr.moved_from || {project: d.moved_from_project, id: d.moved_from_id}) : null;
  const movedToRef = mvTo ? refText(mvTo, d.moved_to_project) : "";
  const movedFromRef = mvFrom ? refText(mvFrom, d.moved_from_project) : "";
  const originRepo = originVisible
    ? ((mvFrom && (mvFrom.name || mvFrom.project)) || d.moved_from_project) : "";
  const canTransfer = !movedOut && !!(tr.can_transfer && (tr.targets || []).length);
  const movedBanner = movedOut
    ? (mvTo
      ? `<div class="moved-banner out"><b>${esc(T("transfer.historyTitle"))}</b> <span>${esc(T("transfer.movedTo", {ref: movedToRef}))}</span>
        <button type="button" class="mv-btn" onclick="openMovedTarget()">${esc(T("transfer.openTarget", {ref: movedToRef}))}</button>
        <div class="hint">${esc(T("transfer.readonlyHint"))}</div></div>`
      : `<div class="moved-banner out hidden"><b>${esc(T("transfer.historyTitle"))}</b> <span>${esc(T("transfer.movedOutHidden"))}</span>
        <div class="hint">${esc(T("transfer.readonlyHint"))}</div></div>`)
    : (movedIn
      ? (mvFrom
        ? `<div class="moved-banner in"><span>${esc(T("transfer.movedFrom", {ref: movedFromRef}))}</span>
          <div class="hint">${esc(T("transfer.originNote", {repo: originRepo}))}</div></div>`
        : `<div class="moved-banner in hidden"><span>${esc(T("transfer.movedInHidden"))}</span>
          <div class="hint">${esc(T("transfer.originNoteHidden"))}</div></div>`)
      : "");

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
      body = renderComment(e.payload || {}, d.project, e.refs || {});
      if (e.payload && e.payload.changes) body += renderChanges(e.payload.changes);
    } else if (e.kind === "status") {
      body = `${label(e.payload.from)} → ${label(e.payload.to)}` +
        (e.payload.note ? BTI18N.colon() + esc(e.payload.note) : "");
    } else if (e.kind === "changed") {
      body = Object.entries(e.payload).map(([k, v]) => `${esc(fieldLabel(k))}=${esc(fmtChange(k, v))}`)
        .join(BTI18N.listSep());
    } else if (e.kind === "created") {
      body = esc(T("timeline.created"));
    } else if (e.kind === "transfer") {
      const fp = e.payload || {};
      if (fp.hidden) {
        body = esc(fp.direction === "out" ? T("transfer.movedOutHidden") : T("transfer.movedInHidden"));
      } else {
        const fref = `${fp.from_project || ""}${fp.from_id || ""}`;
        const tref = `${fp.to_project || ""}${fp.to_id || ""}`;
        body = esc(fp.direction === "out"
          ? T("transfer.movedTo", {ref: tref})
          : T("transfer.movedFrom", {ref: fref}));
      }
    } else {
      body = esc(e.payload.text || e.payload.note || "");
    }
    const origin = e.origin_project
      ? `<span class="origin-tag" title="${esc(T("transfer.originNote", {repo: e.origin_project}))}">${esc(T("transfer.originTag", {ref: `${e.origin_project}${e.origin_item_id || d.id}`}))}</span>`
      : (e.origin_hidden
        ? `<span class="origin-tag" title="${esc(T("transfer.originNoteHidden"))}">${esc(T("transfer.originHidden"))}</span>`
        : "");
    return `<div class="e e-${esc(e.kind)}" id="tl-e-${i}" data-idx="${i}"><time>${esc(e.at.replace("T", " "))} · ${esc(e.actor)}</time>${origin}${body}</div>`;
  }).join("");
  const tlMore = collapsed
    ? `<button class="tl-more" onclick="expandTimeline()">${esc(T("timeline.showOlder", {n: nEvents - TL_LIMIT}))}</button>` : "";
  const rail = events.map((e, i) =>
    `<button type="button" class="tlnode${i === 0 ? " on" : ""}" data-i="${i}"
       title="${esc(timelineNodeTitle(e))}" onclick="jumpTimeline(${i})"><span></span></button>`).join("");

  const statusOpts = [d.status, ...nextStatuses(d.status)]
    .filter((v, i, a) => a.indexOf(v) === i);
  const prioOpts = ["", "P0", "P1", "P2", "P3"];
  /*指派给当前登录用户且未 closed 的卡片，详情头部轻量强调
 （琥珀色左侧细条 + 渐淡暖底 + 「我的」小徽标），一眼和非指派给我的卡分开，不新增配色。
 说明与卡片总览行共用 isMyOpenCard。*/
  const isMine = isMyOpenCard(d);

  box.innerHTML = `<button class="xwide${state.detailWide ? " on" : ""}" id="dwide"
    title="${esc(state.detailWide ? T("detail.restoreWidth") : T("detail.widen"))}"
    aria-pressed="${state.detailWide ? "true" : "false"}">↔</button>
  <button class="x" onclick="closeDetail()">×</button>
  <div class="dcontent">
  <div class="dhead">
    <h2><span class="did">${esc(d.project_name || d.project)}${esc(d.id)}</span>${esc(d.title)}</h2>
    <div class="dmeta">
      <span class="${stCls(d.status)}">${esc(label(d.status))}</span>
      <span class="pmark ${d.priority ? d.priority.toLowerCase() : ""}">${esc(d.priority || T("prio.unset"))}</span>
      <span class="dm own"><i>${esc(T("field.assignee"))}</i>${esc(d.owner || T("detail.unassigned"))}</span>${
        isMine ? `<span class="minebadge" title="${esc(T("detail.mineBadge"))}">${esc(T("detail.mineBadge"))}</span>` : ""}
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
      ${d.due ? `<span><b>${esc(T("field.due"))}</b>${esc(String(d.due).replace(/-/g, "/"))}</span>` : ""}
    </div>
    ${movedBanner}
    ${movedOut || !canTransfer ? "" : `<div class="moves"><button type="button" class="mv-btn" onclick="openTransfer()">${esc(T("transfer.action"))}</button></div>`}
  </div>

  <div class="body">
    <section class="card${state.collapsed.update ? " collapsed" : ""}${
      d.status === "spark" ? " spark-card" : ""}" data-sec="update">
      ${sectionHead("update", T("sec.update"), "")}
      ${movedOut
        ? `<div class="cb"><div class="moved-hint">${esc(T("transfer.readonlyHint"))}</div></div>`
        : `<div class="cb">
        <div class="upgrid">
          <label class="upf"><span class="upk">${esc(T("field.status"))}</span><span class="upv"><select id="upStatus">${statusOpts.map(s =>
            `<option value="${s}"${s === d.status ? " selected" : ""}>${label(s)}</option>`).join("")}</select></span></label>
          <label class="upf"><span class="upk">${esc(T("field.priority"))}</span><span class="upv"><select id="upPrio">${prioOpts.map(p =>
            `<option value="${p}"${p === d.priority ? " selected" : ""}>${esc(p || T("prio.unset"))}</option>`).join("")}</select></span></label>
          <label class="upf"><span class="upk">${esc(T("field.assignTo"))}</span><span class="upv"><span class="owncombo"><input id="upOwner" maxlength="40" autocomplete="off" value="${esc(d.owner || "")}" placeholder="${esc(T("newCard.ownerTip"))}"><button type="button" class="ownbtn" tabindex="-1" title="${esc(T("field.pickMember"))}">▾</button><div class="ownmenu" hidden></div></span></span></label>
          <label class="upf"><span class="upk">${esc(T("field.due"))}</span><span class="upv"><span class="duewrap${d.due ? "" : " due-empty"}"><input id="upDue" type="date" value="${esc(d.due || "")}" aria-label="${esc(T("field.due"))}"><span class="dueph" aria-hidden="true">${esc(T("field.duePlaceholder"))}</span></span></span></label>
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
      </div>`}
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
          ? f("", desc, d.description_refs || {})
          : (movedOut
            ? `<div class="hint">${esc(T("detail.descMissing"))}</div>`
            : `<div class="descadd"><textarea id="descIn" rows="7"
                 placeholder="${esc(T("detail.descTip"))}"></textarea>
               <div class="cact"><span class="grow"></span>
                 <button type="button" class="primary" onclick="saveDescription()">${esc(T("detail.saveDesc"))}</button></div></div>`)}</div>
      </section>
  </div>
  </div>`;

  if (box._wmo && box.classList.contains("wide") !== !!state.detailWide) stopDetailWidth(box);
  applyDetailWideUi(box, !!state.detailWide);
  box.classList.toggle("mine", isMine);   // 指给我且未 closed → 详情头部强调
  wireDueInput($("#upDue"));              // 三语统一显示 yyyy/mm/dd 占位 / 斜杠日期
  const wideBtn = $("#dwide");
  if (wideBtn) wideBtn.onclick = () => toggleDetailWide();

  const moreBtn = $("#dmoreBtn");
  if (moreBtn) moreBtn.onclick = () => {
    state.dinfoOpen = !state.dinfoOpen;
    const more = $("#dmore");
    moreBtn.classList.toggle("on", state.dinfoOpen);
    moreBtn.setAttribute("aria-expanded", state.dinfoOpen ? "true" : "false");
    moreBtn.title = state.dinfoOpen ? T("detail.collapseInfo") : T("detail.moreInfo");
    if (more) setCollapseOpen(more, state.dinfoOpen, true);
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
  /*灵感卡选成 Open 时，把优先级/指派/类型/标签这些选项露出来。
转 Open 后指派给空着 → 默认填当前用户自己（可改）*/
  const upStatus = $("#upStatus");
  if (upStatus) upStatus.addEventListener("change", () => {
    const sec = box.querySelector('section[data-sec="update"]');
    const sparkOn = upStatus.value === "spark";
    if (sec) sec.classList.toggle("spark-card", sparkOn);
    const oi = $("#upOwner");
    if (!sparkOn && oi && !oi.value.trim() && state.userName) oi.value = state.userName;
  });
  const ta = $("#cmtIn");
  if (ta) {
    wireAutoGrowComment(ta);            // 一行起、最多 10 行
    ta.addEventListener("paste", onPaste);
    ta.addEventListener("keydown", ev => {
      if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); postComment(); }
    });
  }
  box.querySelectorAll("#editTypes .typechip").forEach(b => b.onclick = () => {
    state.editKind = b.dataset.type;
    box.querySelectorAll("#editTypes .typechip").forEach(x =>
      x.classList.toggle("on", x === b));
  });
  wireTagChips($("#detailTags"));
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
    /*同一张卡片里的所有图片连成一串，看图时左右键翻上一张/下一张*/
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
  if (ta) ["dragover", "drop"].forEach(t => ta.addEventListener(t, onDrop));
}

async function openTransfer() {
  const d = state.cur;
  if (!d) return;
  const tr = d.transfer || {};
  const targets = tr.targets || [];
  if (!targets.length) return toast(tr.reason || T("transfer.noTargets"), true);
  const fromRef = `${d.project_name || d.project}${d.id}`;
  const picked = await askPick(T("transfer.title"),
    T("transfer.pickMsg", {ref: fromRef}),
    targets.map(t => ({value: t.code, label: t.name || t.code, hint: t.code})),
    T("transfer.noTargets"));
  if (!picked || !picked.choice) return;
  const target = targets.find(t => t.code === picked.choice) || {code: picked.choice, name: picked.choice};
  const toName = target.name || target.code;
  const ok = await askConfirm(T("transfer.confirmTitle"),
    T("transfer.confirmMsg", {from: fromRef, to: toName}),
    {okText: T("transfer.confirmOk"), danger: true});
  if (!ok) return;
  let r;
  try {
    r = await api("/api/item/transfer", {id: d.id, project: d.project, target: target.code});
  } catch (e) {
    toast(e.message, true);
    return;
  }
  const dst = r.target || {project: r.target_project || target.code, id: r.target_id, name: target.name};
  toast(T("transfer.done", {from: fromRef, to: refText(dst, target.code)}));
  await loadBoard();
  if (state.view === "mine") { try { await loadMine(); } catch (e) { /* 刷新失败不影响已转移*/ } }
  refreshMineCount();
  try { await openDetail(d.id, d.project); } catch (e) { /* 详情刷新失败不影响列表*/ }
}

async function openMovedTarget() {
  const d = state.cur;
  const tr = (d && d.transfer) || {};
  const mv = tr.moved_to || (d && d.moved_to_project && d.moved_out_visible !== false
    ? {project: d.moved_to_project, id: d.moved_to_id} : null);
  if (!mv || !mv.project || !mv.id) return;
  try { await openDetail(mv.id, mv.project); } catch (e) { toast(e.message, true); }
}

/* 相对 #N 引用：点击走正常详情接口（服务端再次鉴权）；返回 false 阻止链接跳页。*/
function openRef(el) {
  const project = el && el.getAttribute ? (el.getAttribute("data-ref-project") || "") : "";
  const id = el && el.getAttribute ? (el.getAttribute("data-ref-id") || "") : "";
  if (project && id) {
    openDetail(id, project).catch(e => toast(e.message, true));
  }
  return false;
}

/* 字段名走三语键表：时间线里「改了什么」= 字段名 + 旧值 → 新值*/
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

/*支持一小撮 markdown——先 esc 再做语法替换，绝不放行原始 HTML。
 支持：行首 #/##/### 标题、**粗体**、*斜体*、`行内代码`、行首 "- " 列表。*/
function mdRender(src, refs) {
// 先 esc 再做语法替换，绝不放行原始 HTML；相对 #N 只在服务端授权且存在的
// 引用描述下生成锚点（href 带 project / id，点击由 openRef 走服务端鉴权）。
  let t = esc(src || "");
  t = t.replace(/^### (.*)$/gm, '<div class="mdh mdh3">$1</div>');
  t = t.replace(/^## (.*)$/gm, '<div class="mdh mdh2">$1</div>');
  t = t.replace(/^# (.*)$/gm, '<div class="mdh mdh1">$1</div>');
  t = t.replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>");
  t = t.replace(/\*([^*\n]+)\*/g, "<i>$1</i>");
  t = t.replace(/`([^`\n]+)`/g, '<code class="mdcode">$1</code>');
  t = t.replace(/^[-•] (.*)$/gm, '<div class="mdli">• $1</div>');
  const map = refs || {};
  t = t.replace(/(^|[^A-Za-z0-9_#])#(\d+)(?!\d)/g, (m, pre, num) => {
    const key = "#" + String(parseInt(num, 10));
    const r = map[key];
    if (r && r.visible && r.exists && r.project && r.id) {
      const href = "?project=" + encodeURIComponent(r.project)
        + "&id=" + encodeURIComponent(r.id);
      return pre + `<a href="${esc(href)}" class="ref-link" data-ref-project="${esc(r.project)}"`
        + ` data-ref-id="${esc(r.id)}" title="${esc(T("ref.jump", {ref: `${r.project}${r.id}`}))}"`
        + ` onclick="return openRef(this)">#${esc(num)}</a>`;
    }
    return pre + "#" + num;
  });
  return t;
}

function renderComment(p, project, refs) {
  const text = mdRender(p.text || "", refs || {}).replace(/\n/g, "<br>");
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

/* 时间线右侧目录：点击节点跳到对应更新；滚动时高亮当前条目*/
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

/* ---------- 板块折叠 / 最大化 / 拖动改高度 ----------*/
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

function refreshSectionChrome(skipSplitters) {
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
  if (!skipSplitters) refreshSplitters();
}

/* ----------展开条双向展开 / 收起动画 ----------
 · 统一的 setCollapseOpen：.foldsec 的 .foldbody、详情头「⋯」更多信息 .dmore 都用它；
 · 展开 / 收起都从当前实际高度 / 透明度 / 内边距接续到目标（取消上一段，快速反向不跳回）；
 · 高度、padding、margin、border-top 一并走完，收起真正到 0，不会在末尾剩一段 padding 再跳掉；
 · 收尾清掉临时样式交还自然布局（展开后内容再变高不被固定高度裁切），并恢复 hidden；
 · 只改显示状态，不重绘 / 重置表单，不动焦点与滚动位置；减少动态效果 / 切用户瞬时完成。*/
function stopCollapseMo(el) {
  if (el && el._cmo) {
    try { el._cmo.cancel(); } catch (e) { /* 已结束 / 不支持*/ }
    el._cmo = null;
  }
}

function clearCollapseInline(el) {
  if (!el) return;
  el.style.height = "";
  el.style.overflow = "";
  el.style.opacity = "";
  el.style.paddingTop = "";
  el.style.paddingBottom = "";
  el.style.marginTop = "";
  el.style.borderTopWidth = "";
}

function collapseProps(el) {
  const cs = getComputedStyle(el);
  const num = (k) => { const v = parseFloat(cs[k]); return isFinite(v) ? v : 0; };
  return {h: el.getBoundingClientRect().height, op: num("opacity"),
          pt: num("paddingTop"), pb: num("paddingBottom"), mt: num("marginTop"), bt: num("borderTopWidth")};
}

function finishCollapseEl(el, open) {
  stopCollapseMo(el);
  clearCollapseInline(el);
  el.hidden = !open;
  el._cOpen = !!open;
}

function setCollapseOpen(el, open, animate) {
  if (!el) return;
  open = !!open;
  if (el._cOpen === undefined) el._cOpen = !el.hidden;
  const curVisible = !el.hidden;
  const dirty = el._cmo || el.style.height || el.style.overflow || el.style.opacity ||
                el.style.paddingTop || el.style.paddingBottom || el.style.marginTop || el.style.borderTopWidth;
  if (!dirty && el.hidden === !open) { el._cOpen = open; return; }
  const cur = curVisible ? collapseProps(el) : {h: 0, op: 0, pt: 0, pb: 0, mt: 0, bt: 0};
  stopCollapseMo(el);
  clearCollapseInline(el);
  el._cOpen = open;
  let tgt;
  if (open) {
    el.hidden = false;
    tgt = collapseProps(el);
  } else {
    if (el.hidden) { finishCollapseEl(el, false); return; }
    tgt = {h: 0, op: 0, pt: 0, pb: 0, mt: 0, bt: 0};
  }
  const same = Math.abs(tgt.h - cur.h) < 0.5 && Math.abs(tgt.op - cur.op) < 0.001 &&
               Math.abs(tgt.pt - cur.pt) < 0.01 && Math.abs(tgt.pb - cur.pb) < 0.01 &&
               Math.abs(tgt.mt - cur.mt) < 0.01 && Math.abs(tgt.bt - cur.bt) < 0.01;
  if (!animate || !motionAllowed() || typeof el.animate !== "function" || same) {
    finishCollapseEl(el, open);
    return;
  }
  el.style.overflow = "hidden";
  const a = el.animate([
    {height: cur.h + "px", opacity: cur.op,
     paddingTop: cur.pt + "px", paddingBottom: cur.pb + "px",
     marginTop: cur.mt + "px", borderTopWidth: cur.bt + "px"},
    {height: tgt.h + "px", opacity: tgt.op,
     paddingTop: tgt.pt + "px", paddingBottom: tgt.pb + "px",
     marginTop: tgt.mt + "px", borderTopWidth: tgt.bt + "px"}],
    {duration: DUR_FOLD, easing: EASE_INOUT, fill: "both"});
  el._cmo = a;
  a.finished.then(() => { if (el._cmo === a) finishCollapseEl(el, open); }, () => {});
}

function syncFoldSectionChrome(sec, open) {
  if (!sec) return;
  const head = sec.querySelector(".foldhead");
  if (head) head.setAttribute("aria-expanded", open ? "true" : "false");
  sec.classList.toggle("open", !!open);
}

function setFoldSection(sec, open, animate) {
  if (!sec) return;
  const body = sec.querySelector(".foldbody");
  if (!body) return;
  open = !!open;
  syncFoldSectionChrome(sec, open);
  setCollapseOpen(body, open, animate);
}

/* 详情三块（更新 / 时间线 / 描述）折叠、展开、最大化、还原：
 只给状态有变化的卡片动画 flex-grow（卡头高度用 min-height 兜住，卡身 .cb 仍显示并由卡片 overflow 裁切），
 其它打开卡片按既有 flex 权重自动补位；相邻拖动条同步高度 / 透明度展开收起。
 快速反向时读当前 flex-grow / 透明度接续；收尾清掉临时样式交还 CSS 权重；折叠时保留内部滚动，展开时还原。*/
function cardHeadMinH(card) {
  const ct = card.querySelector(":scope > .ct");
  if (!ct) return 0;
  const cs = getComputedStyle(card);
  return ct.getBoundingClientRect().height + (parseFloat(cs.borderTopWidth) || 0) + (parseFloat(cs.borderBottomWidth) || 0);
}

function stopCbFold(card) {
  const cb = card && card.querySelector(":scope > .cb");
  if (cb && cb._foldMo) {
    try { cb._foldMo.cancel(); } catch (e) {}
    cb._foldMo = null;
  }
}

function stopCardFold(card) {
  if (card && card._foldMo) {
    try { card._foldMo.cancel(); } catch (e) {}
    card._foldMo = null;
  }
  stopCbFold(card);
}

function stopSplitterFold(sp) {
  if (sp && sp._foldMo) {
    try { sp._foldMo.cancel(); } catch (e) {}
    sp._foldMo = null;
  }
}

function restoreCardScroll(card) {
  const saved = card && card._foldScroll;
  if (!saved) return;
  card._foldScroll = null;
  saved.forEach(([el, top, left]) => {
    if (el && el.isConnected) { el.scrollTop = top; el.scrollLeft = left; }
  });
}

function finishDetailCardFold(card, collapsed) {
  stopCardFold(card);
  card.classList.remove("folding");
  card.style.minHeight = "";
  const cb = card.querySelector(":scope > .cb");
  if (cb) cb.style.opacity = "";
  if (!collapsed) restoreCardScroll(card);
}

function setDetailFoldState(nextMap, animate) {
  const cards = [...document.querySelectorAll("#detail .card[data-sec]")];
  if (!cards.length) return;
  clearResizeStyles();
  const starts = new Map();
  cards.forEach(card => {
    const sec = card.dataset.sec;
    const wasCollapsed = card.classList.contains("collapsed");
    const hadAnim = !!card._foldMo || card.classList.contains("folding");
    let g = 0, op = 1;
    try { const v = parseFloat(getComputedStyle(card).flexGrow); g = isFinite(v) ? v : 0; } catch (e) {}
    const cb = card.querySelector(":scope > .cb");
    if (cb) {
      if (wasCollapsed && !hadAnim) op = 0;
      else { try { const v = parseFloat(getComputedStyle(cb).opacity); op = isFinite(v) ? v : 1; } catch (e) { op = 1; } }
    }
    starts.set(sec, {g, op, wasCollapsed, hadAnim, scrolls: saveDetailScrolls(card)});
  });
  const splitters = [...document.querySelectorAll("#detail .splitter")];
  const splStarts = splitters.map(sp => {
    let curH = 0, curOp = 0;
    if (!sp.hidden) {
      curH = sp.getBoundingClientRect().height;
      try { const v = parseFloat(getComputedStyle(sp).opacity); curOp = isFinite(v) ? v : 1; } catch (e) { curOp = 1; }
    }
    return {sp, curH, curOp};
  });
  cards.forEach(card => stopCardFold(card));
  splStarts.forEach(o => stopSplitterFold(o.sp));
  const animOn = !!animate && motionAllowed() && typeof cards[0].animate === "function";
  const infos = [];
  cards.forEach(card => {
    const sec = card.dataset.sec;
    const st = starts.get(sec);
    const toCollapsed = !!nextMap[sec];
    if (toCollapsed && !st.wasCollapsed) card._foldScroll = st.scrolls;
    card.classList.toggle("collapsed", toCollapsed);
    state.collapsed[sec] = toCollapsed;
    let tg = 0;
    if (!toCollapsed) {
      try { const v = parseFloat(getComputedStyle(card).flexGrow); tg = isFinite(v) ? v : 0; } catch (e) { tg = 0; }
    }
    const targetOp = toCollapsed ? 0 : 1;
    const stateChanged = toCollapsed !== st.wasCollapsed;
    const needs = animOn && (st.hadAnim || stateChanged ||
      Math.abs(st.g - tg) > 0.001 || Math.abs(st.op - targetOp) > 0.001);
    infos.push({card, sec, toCollapsed, fromG: st.g, toG: tg, fromOp: st.op, needs,
                hadAnim: st.hadAnim});
  });
  refreshSectionChrome(true);
  const splInfos = splStarts.map(o => {
    const sp = o.sp;
    const show = !(nextMap[sp.dataset.above] || nextMap[sp.dataset.below]);
    return {...o, show};
  });
  if (!animOn) {
    splInfos.forEach(o => {
      const sp = o.sp;
      stopSplitterFold(sp);
      sp.style.height = ""; sp.style.overflow = ""; sp.style.opacity = "";
      sp.hidden = !o.show;
    });
    infos.forEach(info => finishDetailCardFold(info.card, info.toCollapsed));
    return;
  }
  splInfos.forEach(o => {
    const sp = o.sp;
    let natural = 9;
    try { const v = parseFloat(getComputedStyle(sp).height); if (isFinite(v) && v > 0) natural = v; } catch (e) {}
    const targetH = o.show ? natural : 0;
    const targetOp = o.show ? 1 : 0;
    if (o.show) sp.hidden = false;
    const changed = Math.abs(o.curH - targetH) > 0.01 || Math.abs(o.curOp - targetOp) > 0.001;
    if (!changed) {
      if (sp.hidden === !o.show) return;
      sp.style.height = ""; sp.style.overflow = ""; sp.style.opacity = "";
      sp.hidden = !o.show;
      return;
    }
    sp.style.overflow = "hidden";
    const a = sp.animate([
      {height: o.curH + "px", opacity: o.curOp},
      {height: targetH + "px", opacity: targetOp}],
      {duration: DUR_FOLD, easing: EASE_INOUT, fill: "both"});
    sp._foldMo = a;
    a.finished.then(() => {
      if (sp._foldMo !== a) return;
      try { a.cancel(); } catch (e) {}
      sp._foldMo = null;
      sp.style.height = ""; sp.style.overflow = ""; sp.style.opacity = "";
      sp.hidden = !o.show;
    }, () => {});
  });
  infos.forEach(info => {
    const {card, toCollapsed, fromG, toG, fromOp, needs} = info;
    if (!needs) {
      if (info.hadAnim) finishDetailCardFold(card, toCollapsed);
      return;
    }
    const cb = card.querySelector(":scope > .cb");
    const minH = cardHeadMinH(card);
    card.classList.add("folding");
    card.style.minHeight = minH + "px";
    if (!toCollapsed) restoreCardScroll(card);
    const targetOp = toCollapsed ? 0 : 1;
    if (cb) {
      cb.style.opacity = "";
      const ca = cb.animate([{opacity: fromOp}, {opacity: targetOp}],
        {duration: DUR_FOLD, easing: EASE_INOUT, fill: "both"});
      cb._foldMo = ca;
      ca.finished.then(() => {
        if (cb._foldMo !== ca || card._foldMo) return;
        try { ca.cancel(); } catch (e) {}
        cb._foldMo = null;
        cb.style.opacity = "";
      }, () => {});
    }
    const a = card.animate([{flexGrow: String(fromG)}, {flexGrow: String(toG)}],
      {duration: DUR_FOLD, easing: EASE_INOUT, fill: "both"});
    card._foldMo = a;
    a.finished.then(() => {
      if (card._foldMo !== a) return;
      try { a.cancel(); } catch (e) {}
      card._foldMo = null;
      card.classList.remove("folding");
      card.style.minHeight = "";
      if (cb) {
        if (cb._foldMo) { try { cb._foldMo.cancel(); } catch (e) {} cb._foldMo = null; }
        cb.style.opacity = "";
      }
      if (!toCollapsed) restoreCardScroll(card);
    }, () => {});
  });
}

function toggleSection(sec) {
  const card = document.querySelector(`#detail .card[data-sec="${sec}"]`);
  if (!card) return;
  const next = { ...state.collapsed };
  next[sec] = !card.classList.contains("collapsed");
  state.maxSec = null;                     // 手动折叠/展开 → 退出最大化态
  setDetailFoldState(next, true);
}

function toggleMaximize(sec) {
  const cards = [...document.querySelectorAll("#detail .card[data-sec]")];
  if (!cards.length) return;
  const next = {};
  if (state.maxSec === sec) {              // 再点一次 = 还原之前的展开状态
    const prev = state.preMax || {};
    cards.forEach(card => {
      const k = card.dataset.sec;
      next[k] = Object.prototype.hasOwnProperty.call(prev, k) ? !!prev[k] : false;
    });
    state.maxSec = null;
  } else {                                 // 只展开当前块，其余收成标题条
    state.preMax = { ...state.collapsed };
    cards.forEach(card => {
      const k = card.dataset.sec;
      next[k] = k !== sec;
    });
    state.maxSec = sec;
  }
  setDetailFoldState(next, true);
}

function settleAllFoldMotion() {
  document.querySelectorAll(".foldsec[data-fold]").forEach(sec => {
    const body = sec.querySelector(".foldbody");
    if (!body) return;
    const open = body._cOpen !== undefined ? !!body._cOpen : !body.hidden;
    finishCollapseEl(body, open);
    syncFoldSectionChrome(sec, open);
  });
  const more = document.querySelector("#dmore");
  if (more) finishCollapseEl(more, more._cOpen !== undefined ? !!more._cOpen : !more.hidden);
  document.querySelectorAll("#detail .card[data-sec]").forEach(card => {
    if (card._foldMo || card.classList.contains("folding")) {
      finishDetailCardFold(card, card.classList.contains("collapsed"));
    }
  });
  document.querySelectorAll("#detail .splitter").forEach(sp => {
    if (sp._foldMo) {
      stopSplitterFold(sp);
      sp.style.height = ""; sp.style.overflow = ""; sp.style.opacity = "";
      const a = document.querySelector(`#detail .card[data-sec="${sp.dataset.above}"]`);
      const b = document.querySelector(`#detail .card[data-sec="${sp.dataset.below}"]`);
      sp.hidden = !(a && b && !a.classList.contains("collapsed") && !b.classList.contains("collapsed"));
    }
  });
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
  try { sp.setPointerCapture(ev.pointerId); } catch (e) { /* 老 WebView 不支持下也能拖*/ }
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

/* 合法去向以 core 为准（/api/meta 的 transitions），这里不再写一套*/
function nextStatuses(s) {
  const t = state.meta?.transitions || {};
  return t[s] || [];
}

function closeDetail(opts) {
  opts = opts || {};
  state.detailSeq = (state.detailSeq || 0) + 1;
  state.detailTagsReq = (state.detailTagsReq || 0) + 1;
  document.querySelector(".wrap").classList.remove("withDetail");
  state.cur = null;
  state.pending = [];
  /*调用方紧接着就要按新顺序重排列表时传 keepRows —— 只重绘那一次（行高亮随之撤掉）*/
  if (!opts.keepRows) renderRows();
  detailPanelOut();                 // 滑回软件右侧再隐藏（切换用户 / 减少动态效果时瞬时）
}

/* ---------- 更新（文字 + 附件）；建卡复用同一套 pending 逻辑 ----------*/
function addFiles(files, list) {
  const arr = [...(files || [])];
  if (!arr.length) return;
  const target = list || state.pending;
  Promise.all(arr.map(f => fileToPending(f, target))).then(() => renderAllPending());
}

/*桌面壳用 pywebview 的多选文件框（能记住上次目录）；
 它返回 base64，这里还原成 File 再走 addFiles 同一套 pending。*/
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

/*
 同一条更新里附件名要唯一，[文件名] 标记才对得上唯一一个附件。
 规则与后端 core/items/attachments.py 一致：后来的同名文件在扩展名前加 -2、-3…
 （比较不分大小写；序号取还没被占用的最小值）。*/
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

/*在文本区光标处插入附件指引标记。
 标记 = [文件名]：尽量精简，且与附件名一一对应（上传后附件就叫这个名字），
 写卡的人 / AI agent 都能直接对上。附件名在一条更新内唯一（见 uniqName），
 所以标记也唯一。*/
/*更新框自适应高度。
 · 默认只占一行；文字到第二行 / Enter 换行 → 长到两行，最多 10 行；
 · 超过 10 行不再长高，框里自己滚（右下角拉伸点还在，常驻）；
 · 拖过右下角之后，这次详情里就不再自动改高度（重开详情恢复「一行起、最多 10 行」）。
 限制按「一次详情渲染」算：textarea 每次 renderDetail 都是新 DOM，天然会复位。*/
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
  /*更新卡不是无限高，框长到把「记下更新」顶出可视区，
 打字时浏览器还要追光标，整块内容上下跳。两件事：
 ① 框的长高上限按**更新卡可视高度**算：上方内容 + 框 + 操作行都要放得下，
 放不下时框内自己滚（仍保证 1~10 行之间）；
 ② 每次输入后把操作行（选文件 / 记下更新）滚进可视区——打完字就能直接点。*/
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

/*新建卡片的描述框也按内容自适应高度：
 · 一行起，有多少行就多高；最多 10 行，再多框里自己出滚动条；
 · 拖过右下角之后，本次新建不再自动改高度（重开新建恢复「一行起、最多 10 行」）。
 尺寸每次 fit 现算（绑定在弹窗隐藏时进行，不能依赖当时量到的行高）。*/
function wireAutoGrowNew(ta) {
  if (!ta) return;
  function metrics() {
    const cs = getComputedStyle(ta);
    const lh = parseFloat(cs.lineHeight) || 20;
    const padV = (parseFloat(cs.paddingTop) || 0) + (parseFloat(cs.paddingBottom) || 0);
    const bord = (parseFloat(cs.borderTopWidth) || 0) + (parseFloat(cs.borderBottomWidth) || 0);
    return {oneRow: Math.ceil(lh + padV + bord), tenRows: Math.ceil(lh * 10 + padV + bord), bord};
  }
  function fit() {
    if (ta.dataset.manual === "1") return;   // 手动拖过：本次新建内不再改高度
    const m = metrics();
    ta.style.height = "auto";                // 先松开量内容，再夹到 1~10 行
    const want = Math.max(m.oneRow, Math.min(m.tenRows, ta.scrollHeight + m.bord));
    ta.style.height = want + "px";
    ta.dataset.autoH = String(want);
  }
  ta._fitAuto = fit;
  fit();
  ta.addEventListener("input", fit);
// 与更新框同一套「手动拖过」判定：按下在右下角、松手时高度偏离自动值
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

/*
 原生 date 的可见分段按 WebView2 系统语言混排（yyyy/mm/日），不能跟界面语言一致。三语统一改由
 .dueph 显示 yyyy/mm/dd 占位、逐键掩码草稿（2026/mm/dd → 2026/03/dd → 2026/03/04）和已有值的
 斜杠显示；原生 date 分段整块透明，只承担聚焦 / 日历 / ISO 值。存储与 API 仍为 YYYY-MM-DD；
 半截或非法草稿把 input.value 清空，不能误存。新建与详情共用这一套。*/
const DUE_MAX = [4, 2, 2];
const DUE_PH = ["yyyy", "mm", "dd"];
function dueBlankDraft() {
  return {y: "", m: "", d: "", seg: 0};
}
function dueDraftFromISO(value) {
  const m = String(value || "").trim().match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return dueBlankDraft();
  return {y: m[1], m: m[2], d: m[3], seg: 0};
}
function duePartText(v, i) {
  const ph = DUE_PH[i] || "";
  const s = v || "";
  return s + ph.slice(Math.min(ph.length, s.length));
}
function dueDraftText(d) {
  d = d || dueBlankDraft();
  return `${duePartText(d.y, 0)}/${duePartText(d.m, 1)}/${duePartText(d.d, 2)}`;
}
function dueTypeDigit(d, key) {
  const n = Object.assign(dueBlankDraft(), d || {});
  let seg = Math.max(0, Math.min(2, Number(n.seg) || 0));
  const arr = [n.y || "", n.m || "", n.d || ""];
  if (arr[seg].length >= DUE_MAX[seg]) arr[seg] = key;
  else arr[seg] = (arr[seg] + key).slice(0, DUE_MAX[seg]);
  if (arr[seg].length >= DUE_MAX[seg] && seg < 2) seg++;
  return {y: arr[0], m: arr[1], d: arr[2], seg};
}
function dueBackspace(d) {
  const n = Object.assign(dueBlankDraft(), d || {});
  const arr = [n.y || "", n.m || "", n.d || ""];
  let seg = Math.max(0, Math.min(2, Number(n.seg) || 0));
  if (arr[seg]) arr[seg] = arr[seg].slice(0, -1);
  else if (seg > 0) { seg--; arr[seg] = arr[seg].slice(0, -1); }
  return {y: arr[0], m: arr[1], d: arr[2], seg};
}
function dueClearSeg(d) {
  const n = Object.assign(dueBlankDraft(), d || {});
  const seg = Math.max(0, Math.min(2, Number(n.seg) || 0));
  const arr = [n.y || "", n.m || "", n.d || ""];
  arr[seg] = "";
  return {y: arr[0], m: arr[1], d: arr[2], seg};
}
function dueDraftFromText(text) {
  const raw = String(text || "").trim();
  const full = raw.match(/^(\d{4})[\/\-.](\d{1,2})[\/\-.](\d{1,2})$/);
  if (full) {
    return {y: full[1], m: full[2].padStart(2, "0"), d: full[3].padStart(2, "0"), seg: 2};
  }
  let d = dueBlankDraft();
  for (const ch of raw.replace(/\D/g, "").slice(0, 8)) d = dueTypeDigit(d, ch);
  return d;
}
function dueDraftISO(d) {
  if (!d) return "";
  if (!/^\d{4}$/.test(d.y || "") || !/^\d{2}$/.test(d.m || "") || !/^\d{2}$/.test(d.d || "")) return "";
  const y = Number(d.y), m = Number(d.m), day = Number(d.d);
  if (y < 1 || y > 9999 || m < 1 || m > 12 || day < 1) return "";
  const leap = y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  if (day > days[m - 1]) return "";
  return `${d.y}-${d.m}-${d.d}`;
}
function dueDraftKind(d) {
  const any = !!(d && (d.y || d.m || d.d));
  if (!any) return "empty";          // 三段全空 = 用户主动清空
  return dueDraftISO(d) ? "valid" : "invalid";
}
function dueStepDraft(d, delta) {
  const n = Object.assign(dueBlankDraft(), d || {});
  const seg = Math.max(0, Math.min(2, Number(n.seg) || 0));
  const now = new Date();
  let y = Number(n.y) || now.getFullYear();
  let m = Number(n.m) || 1;
  let day = Number(n.d) || 1;
  if (seg === 0) {
    y = Math.max(1, Math.min(9999, y + delta));
  } else if (seg === 1) {
    m = ((m - 1 + delta) % 12 + 12) % 12 + 1;
  } else {
    const leap = y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0);
    const max = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][Math.max(1, Math.min(12, m)) - 1];
    day = ((day - 1 + delta) % max + max) % max + 1;
  }
  return {
    y: String(y).padStart(4, "0").slice(-4),
    m: String(m).padStart(2, "0"),
    d: String(day).padStart(2, "0"),
    seg,
  };
}
function dueSegmentAt(inp, clientX) {
  const r = inp.getBoundingClientRect();
  const start = r.left + 9;
  const width = Math.max(48, r.width - 42);
  const rel = Math.max(0, Math.min(width - 1, clientX - start));
  return Math.min(2, Math.floor(rel / (width / 3)));
}
function dueEnsureDraft(inp) {
  if (!inp._dueDraft) {
    inp._dueDraft = dueDraftFromISO(inp.value);
    inp._dueBase = inp.value;        // 最近一次可提交值；无效草稿回退到它
  }
  return inp._dueDraft;
}
function renderDuePh(inp) {
  const wrap = inp && inp.closest(".duewrap");
  const ph = wrap && wrap.querySelector(".dueph");
  if (!ph) return;
  const d = inp._dueDraft;
  const base = dueDraftFromISO(inp.value);
  const vals = d ? [d.y || "", d.m || "", d.d || ""] : [base.y, base.m, base.d];
  ph.replaceChildren();
  vals.forEach((v, i) => {
    const span = document.createElement("span");
    if (d && (Number(d.seg) || 0) === i) span.className = "on";
    span.textContent = duePartText(v, i);
    ph.appendChild(span);
    if (i < 2) ph.appendChild(document.createTextNode("/"));
  });
}
function syncDuePh(inp) {
  if (!inp) return;
  const wrap = inp.closest(".duewrap");
  if (!wrap) return;
  if (document.activeElement !== inp) inp._dueDraft = null;
  wrap.classList.toggle("due-empty", !inp.value && !inp._dueDraft);
  wrap.classList.toggle("due-typing", !!inp._dueDraft);
  renderDuePh(inp);
}
function resetDueInput(inp) {
  if (!inp) return;
  inp._dueDraft = null;
  inp._dueBase = inp.value;
  syncDuePh(inp);
}
function commitDueDraft(inp) {
  const kind = dueDraftKind(inp._dueDraft);
  if (kind === "valid") inp.value = dueDraftISO(inp._dueDraft);
  else if (kind === "empty") inp.value = "";
  else inp.value = inp._dueBase || "";
  inp._dueBase = inp.value;
  syncDuePh(inp);
}
function settleDueDraft(inp) {
  if (!inp) return;
  if (inp._dueDraft) commitDueDraft(inp);
  inp._dueDraft = null;
  syncDuePh(inp);
}
function dueSubmitValue(inp) {
  if (!inp) return "";
  if (!inp._dueDraft) return inp.value;
  const kind = dueDraftKind(inp._dueDraft);
  if (kind === "valid") return dueDraftISO(inp._dueDraft);
  if (kind === "empty") return "";
  return inp._dueBase || "";
}
function dueEditKey(k) {
  return !!k && (k === "Backspace" || k === "Delete" || k === "ArrowUp" || k === "ArrowDown" ||
                 (k.length === 1 && k >= "0" && k <= "9"));
}
function wireDueInput(inp) {
  if (!inp || inp._dueWired) { syncDuePh(inp); return; }
  inp._dueWired = true;
  inp.addEventListener("focus", () => { dueEnsureDraft(inp); syncDuePh(inp); });
  inp.addEventListener("click", ev => {
    const r = inp.getBoundingClientRect();
    if (ev.clientX >= r.right - 32) { dueEnsureDraft(inp); syncDuePh(inp); return; }
    const d = dueEnsureDraft(inp);
    inp._dueDraft = Object.assign({}, d, {seg: dueSegmentAt(inp, ev.clientX)});
    syncDuePh(inp);
  });
  inp.addEventListener("keydown", ev => {
    const k = ev.key;
    if (ev.altKey) return;                 // Alt+↓ 等留给原生日历弹层
    if (k.length === 1 && k >= "0" && k <= "9") {
      ev.preventDefault();
      inp._dueDraft = dueTypeDigit(dueEnsureDraft(inp), k);
      commitDueDraft(inp);
    } else if (k === "Backspace") {
      ev.preventDefault();
      inp._dueDraft = dueBackspace(dueEnsureDraft(inp));
      commitDueDraft(inp);
    } else if (k === "Delete") {
      ev.preventDefault();
      inp._dueDraft = dueClearSeg(dueEnsureDraft(inp));
      commitDueDraft(inp);
    } else if (k === "ArrowUp" || k === "ArrowDown") {
      ev.preventDefault();
      inp._dueDraft = dueStepDraft(dueEnsureDraft(inp), k === "ArrowUp" ? 1 : -1);
      commitDueDraft(inp);
    } else if (k === "ArrowLeft" || k === "ArrowRight") {
      ev.preventDefault();
      const d = Object.assign({}, dueEnsureDraft(inp));
      d.seg = Math.max(0, Math.min(2, (Number(d.seg) || 0) + (k === "ArrowRight" ? 1 : -1)));
      inp._dueDraft = d;
      syncDuePh(inp);
    }
  });
  inp.addEventListener("paste", ev => {
    const text = (ev.clipboardData && ev.clipboardData.getData("text")) || "";
    if (!text.trim()) return;
    ev.preventDefault();
    inp._dueDraft = dueDraftFromText(text);
    commitDueDraft(inp);
  });
  inp.addEventListener("input", () => { inp._dueDraft = null; inp._dueBase = inp.value; syncDuePh(inp); });
  inp.addEventListener("change", () => { inp._dueDraft = null; inp._dueBase = inp.value; syncDuePh(inp); });
  inp.addEventListener("blur", () => settleDueDraft(inp));
  inp._dueBase = inp.value;
  syncDuePh(inp);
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
  /*还没提交的图片也能点开放大（复用详情的查看器）； 左右翻同组图片*/
  const pics = (list || []).filter(f => f.isImage).map(f => ({url: f.dataUrl, name: f.name}));
  box.querySelectorAll("img.pv").forEach(img => img.onclick = () => {
    const f = (list || [])[Number(img.dataset.i)];
    if (f) viewImage(f.dataUrl, f.name, pics);
  });
  /*右击某个待传文件 → 在文本区光标处插 [文件名] 指引*/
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
  /*详情里描述模块始终显示，空描述就地补写（写进 description 字段）*/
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
  try { await loadBoard({animate: true, follow: `${d.project}:${d.id}`}); }   // 改描述也会换更新时间 / 排序
  catch (e) { renderRows(); }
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
  const due = dueSubmitValue($("#upDue"));
  const kind = state.editKind || d.kind;
  const tags = pickedTagNames($("#detailTags"));
  const changes = {};
  if (status !== d.status) changes.status = status;
  if (priority !== d.priority) changes.priority = priority;
  if (owner !== (d.owner || "")) changes.owner = owner;
  if (due !== (d.due || "")) changes.due = due;
  if (kind !== d.kind) changes.kind = kind;
  if (!sameList(tags, d.tags || [])) changes.tags = tags;
  /*除 Spark 灵感卡外，每张卡都要有指派对象 ——
 不能把指派给清空；Spark 转成正式卡片前要先指派给谁（旧库里本来就空着的卡不拦）*/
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
  /*记下更新后不再停在卡片详情，
 回到列表（与新建卡片后的行为一致）。
回列表时这张卡从原位置滑到新排序位置、被挤动的行一起滑；
 详情浮层先滑回，列表只重排一次；落点掉出可视区时列表跟滚过去，让用户看得见它落在哪。
工作台开着就立即重算——转派/关闭的卡片当场化身小虫飞走，
 不用等刷新键。*/
  const mine = state.view === "mine";
  closeDetail({keepRows: true});            // 只收起浮层（行高亮由下面这次重排一并撤掉）
  try { await loadBoard({animate: true, follow: `${project}:${id}`}); }
  catch (e) { renderRows(); }
  if (mine) {
    try { await loadMine(); } catch (e) { /* 刷新失败不影响已保存*/ }
  }
  refreshMineCount();                 // 转派 / 关闭会改变「我的未处理卡数」
}

/* ---------- 周报 ----------*/
/*周报默认本周，可选时间段 —— 查询串带仓库筛选与可选的
 start / end（含首尾，YYYY-MM-DD）；两者都空则只带仓库，由服务端按本周算（纯函数，node 可测）。*/
function weekQuery(project, start, end) {
  const parts = [];
  if (project) parts.push("project=" + encodeURIComponent(project));
  if (start && end) {
    parts.push("start=" + encodeURIComponent(start));
    parts.push("end=" + encodeURIComponent(end));
  }
  return parts.length ? "?" + parts.join("&") : "";
}

/*周报页头的日期区间控件 —— 改任一日期即按新范围重算；开始晚于结束提示并还原；
 清空任一日期回到本周；「本周」按钮（选了自定义才出现）一键复位。*/
function wireWeekRange(r) {
  const ws = $("#wkStart"), we = $("#wkEnd"), wb = $("#wkThisWeek");
  if (!ws || !we) return;
  const fail = err => toast(T("load.weekFailed", {msg: err.message}), true);
  const apply = () => {
    const wasCustom = !!(state.weekStart && state.weekEnd);
    const s = ws.value, e = we.value;
    if (!s || !e) {                       // 清空任一日期 = 回到本周
      state.weekStart = ""; state.weekEnd = "";
      return loadWeek().catch(fail);
    }
    if (s > e) {                          // 起晚于止：提示并还原成当前显示的范围
      toast(T("week.rangeErr"), true);
      ws.value = r.start; we.value = r.end;
      return;
    }
    if (!wasCustom && s === r.start && e === r.end) return;   // 仍是本周默认，不标自定义
    state.weekStart = s; state.weekEnd = e;
    return loadWeek().catch(fail);
  };
  ws.onchange = apply;
  we.onchange = apply;
  if (wb) wb.onclick = () => {
    state.weekStart = ""; state.weekEnd = "";
    loadWeek().catch(fail);
  };
}

async function loadWeek() {
  const ep = state.sessionEpoch;
  if (!state.appStarted) return;
  const seq = (state.weekSeq = (state.weekSeq || 0) + 1);   // 快速改范围：旧响应不覆盖新结果
  const r = await api("/api/week" + weekQuery(state.project, state.weekStart, state.weekEnd));
  if (sessionStale(ep) || !state.appStarted || seq !== state.weekSeq) return;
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
  const custom = !!(state.weekStart && state.weekEnd);     // 当前看的是自定义时间段还是本周
// 自定义时间段时标题改说「时间段内新增 / 关闭 / 已结束」，不再写「本周」（实际起止见页头日期）
  const lblNew = T(custom ? "week.newRange" : "week.new");
  const lblClosed = T(custom ? "week.closedRange" : "week.closed");
  const lblClosedSec = T(custom ? "week.closedSectionRange" : "week.closedSection");
  const stats = [
    [lblNew, k.new], [lblClosed, k.closed], [T("week.open"), k.open],
    [T("week.blocked"), k.blocked], [T("week.overdue"), k.overdue], [T("week.reopened"), k.reopened],
  ];
  $("#weekBox").innerHTML = `
    <div class="wk-head">
      <h2>${esc(T("tab.week"))} <span class="range">${esc(r.start)} ~ ${esc(r.end)}</span>${
        custom ? `<span class="sttag wk-custom">${esc(T("week.custom"))}</span>` : ""}</h2>
      <div class="wk-range" role="group" aria-label="${esc(T("week.rangeLabel"))}">
        <input type="date" id="wkStart" class="wkin" value="${esc(r.start)}" title="${esc(T("week.from"))}" aria-label="${esc(T("week.from"))}">
        <span class="sep">~</span>
        <input type="date" id="wkEnd" class="wkin" value="${esc(r.end)}" title="${esc(T("week.to"))}" aria-label="${esc(T("week.to"))}">
        <button type="button" id="wkThisWeek" class="ghost"${custom ? "" : " hidden"}>${esc(T("week.thisWeek"))}</button>
      </div>
      <div class="wk-sub">${esc(state.project ? pName(state.project) : T("repo.all"))}</div>
    </div>
    <div class="wk-stats">${stats.map(([n, v]) =>
      `<span class="wk-stat${v ? "" : " zero"}"><b>${v}</b>${esc(n)}</span>`).join("")}</div>
    ${sec(lblNew, r.new)}${sec(lblClosedSec, r.closed, "Closed")}
    ${sec(T("week.blocked"), r.blocked, "Blocked")}${sec(T("week.overdue"), r.overdue, T("week.overdueNote"))}
    ${sec(T("week.open"), r.open.slice(0, 30), "Open + In Progress")}
    ${dist(T("week.byRepo"), r.by_project.map(([p, n]) => [pName(p), n]), "—")}
    ${dist(T("week.byAssignee"), r.by_owner || [], "—")}`;
  wireWeekRange(r);                                        // 选了自定义就标出来 + 绑定日期框
}

/* 侧栏状态计数按当前仓库刷新（顶部页签复位筛选后同步「全部状态」高亮）。*/
async function refreshStatusCounts() {
  const ep = state.sessionEpoch;
  if (!state.appStarted) return;
  let counts;
  try {
    counts = await api("/api/stats" + (state.project
      ? "?project=" + encodeURIComponent(state.project) : ""));
  } catch (e) { return; }
  if (sessionStale(ep) || !state.appStarted) return;
  state.counts = counts;
  renderStatuses();
}

/* ---------- 设置页（钉在侧栏左下角，参照同类桌面应用：分组 + 左名右控件） ----------*/
function switchView(view, opts = {}) {
  /*点顶部页签（台账 / 工作台 / 周报）切换时，筛选复位为全部仓库、全部状态*/
  if (opts.resetFilters) {
    resetFilterState(state);
// 每次点顶部页签进周报都回默认本周（自定义时间段不在页签切换后保留）
    state.weekStart = ""; state.weekEnd = "";
    const q = $("#q");
    if (q) q.value = "";
    const qc = $("#qClear");
    if (qc) qc.hidden = true;
    resetListScroll();
    loadProjects();
    loadTags();
// 切到台账时 loadBoard 自己会拉 /api/stats 更新状态计数，不再重复发一次
    if (view !== "board") refreshStatusCounts();
  }
  state.view = view;
  document.querySelectorAll(".tabs button").forEach(b =>
    b.classList.toggle("on", b.dataset.view === view));
  syncTabThumb(true);                 // 顶栏滑块左右滑到选中的页签
  $("#settingsBtn").classList.toggle("on", view === "settings");
  $("#boardView").hidden = view !== "board";
  $("#mineView").hidden = view !== "mine";
  $("#weekView").hidden = view !== "week";
  $("#settingsView").hidden = view !== "settings";
  if (view === "settings") {
    closeDetail();
    renderSettings().catch(e => toast(T("load.settingsFailed", {msg: e.message}), true));
  } else if (view === "mine") {
// 从别的页面切进来只换列表，不给「在别处处理掉的卡」放谢幕动画
    loadMine(false).catch(e => toast(T("load.mineFailed", {msg: e.message}), true));
  } else if (view === "week") {
    loadWeek().catch(e => toast(T("load.weekFailed", {msg: e.message}), true));
  } else {
    loadBoard();
  }
}

/* 从设置页点仓库 / 标签 / 状态时回到台账；loadBoard 由调用方继续跑*/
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
  syncTabThumb(true);
}

async function renderSettings() {
  const ep = state.sessionEpoch;
  if (!state.appStarted) return;
  let h = {};
  try { h = await api("/api/health"); } catch (e) { /* 健康接口拿不到也要显示静态项*/ }
  if (sessionStale(ep)) return;
  await loadSettings();
  if (sessionStale(ep)) return;
  /*别处（浏览器面板等）改过语言 → 打开设置页时跟着换，不用等重开*/
  if (state.locale !== BTI18N.getLocale()) applyLanguage(state.locale);
  state.health = h;
  $("#userName").value = state.userName;
  try {
    const s = await api("/api/settings");
    if (sessionStale(ep)) return;
    state.ledgerDefault = s.ledger_default || "";
    state.ledgerCustom = !!(s.ledger_template || "").trim();
    state.ledgerTitleKey = state.ledgerCustom ? "ledger.titleCustom" : "ledger.titleDefault";
    $("#ledgerTpl").value = s.ledger_template || state.ledgerDefault;   // 默认模板也显示出来
    const sys = s.system || {};
    state.systemAdmin = sys.system_admin || "";
    state.isSystemAdmin = !!sys.is_system_admin;
    state.hasPassword = !!(s.has_password || sys.has_password);
    if (sys.data_dir) state.dataDirInfo = sys.data_dir;
    if (s.default_repo_parent) state.defaultRepoParent = s.default_repo_parent;
  } catch (e) { /* 模板读不到不影响其它设置*/ }
  refreshSettingsTexts();
// 全局用户池只由系统管理员管理；模板 / 数据目录迁移也只给系统管理员操作
  const ufold = document.querySelector(".users-fold");
  if (ufold) ufold.hidden = !state.isSystemAdmin;
  const tpl = $("#ledgerTpl"), saveTpl = $("#saveLedgerTpl"), resetTpl = $("#resetLedgerTpl");
  if (tpl) tpl.readOnly = !state.isSystemAdmin;
  if (saveTpl) saveTpl.hidden = !state.isSystemAdmin;
  if (resetTpl) resetTpl.hidden = !state.isSystemAdmin;
  refreshPasswordRow();
  refreshAdminLogVisibility();
  await renderSettingsUsers();                // 全局用户池（我的用户名下面那条；仅管理员可见）
  await refreshIntegration();                 // 登录自启状态 / 桌面快捷方式检查
}

function updateCurrentUserInfo() {
  const cu = $("#currentUserInfo");
  if (!cu) return;
  if (!state.userName) {
    cu.textContent = T("login.notLoggedIn");
    cu.title = "";
    return;
  }
  const role = currentGlobalRole();
  cu.innerHTML = `${esc(state.userName)}${roleBadgeHtml(role)}`;
  cu.title = T("login.currentInfo", {name: state.userName, role: roleFull(role)});
}

/*设置页上跟着语言变的文字都集中在这里 —— 切语言时只重算这些，
 不碰输入框里的内容（用户名、注入模板、自动刷新秒数都可能是用户还没保存的输入）。*/
function refreshSettingsTexts() {
  const h = state.health || {};
  const tpl = $("#tplTitle");
  if (tpl) tpl.textContent = T(state.ledgerTitleKey);
  const p = state.projects.find(x => x.code === state.project);
  const dinfo = state.dataDirInfo || {};
  $("#setDataDir").textContent = dinfo.data_dir || h.data_dir || "—";
  const modeEl = $("#setDataDirMode");
  if (modeEl) {
    modeEl.textContent = dinfo.mode === "env" ? T("data.modeEnv")
      : (dinfo.mode === "custom" ? T("data.modeCustom")
        : (dinfo.mode === "legacy" ? T("data.modeLegacy") : T("data.modeDefault")));
  }
  const manageRow = $("#dataDirManageRow");
  if (manageRow) manageRow.hidden = !state.isSystemAdmin;
  const locked = !!dinfo.bt_data_dir || dinfo.can_change === false;
  const chg = $("#changeDataDir"), rst = $("#restoreDataDir");
  if (chg) chg.disabled = locked;
  if (rst) rst.disabled = locked || dinfo.mode === "default";
  const dirHint = $("#setDataDirHint");
  if (dirHint) dirHint.textContent = locked ? T("data.envLocked") : T("data.changeDirHint");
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
  updateCurrentUserInfo();
  refreshPasswordRow();
  const tr = $("#transferSysAdmin");
  if (tr) tr.hidden = !state.isSystemAdmin;
  refreshRepoRoleLabels();
}

/*仓库设置里的管理员 / 我的角色 徽标（系管 / 仓管 / 成员 / AI）
 角色反馈：名字旁默认显示最高角色，但「我的角色」列全当前用户
 在本仓库具备的全部角色（例如同时是系统管理员 + 仓库管理员 → 「系统管理员 · 仓库管理员」）。*/
function repoRoleList(p) {
  if (!p) return [];
  const name = state.userName || "";
  const out = [];
  const sys = p.role === "system_admin" || p.is_system_admin === true ||
    ((!p.role) && !!state.isSystemAdmin);
  const isRepoAdmin = !!(p.admin && name && p.admin === name);
  const isMember = !!p.is_member;
  if (sys) out.push("system_admin");
  if (isRepoAdmin) out.push("repo_admin");
  if (isMember && !isRepoAdmin) {
    const u = (state.users || []).find(x => x.name === name);
    const isAgent = p.role === "agent" || !!(u && u.kind === "agent");
    out.push(isAgent ? "agent" : "member");
  }
  if (!out.length && p.role) out.push(p.role);
  return out;
}
function refreshRepoRoleLabels() {
  const p = state.setting;
  const adm = $("#setAdmin"), sr = $("#setRole");
  if (!p) { if (adm) adm.textContent = "—"; if (sr) sr.textContent = "—"; return; }
  if (adm) {
    adm.innerHTML = p.admin ? `${esc(p.admin)}${roleBadgeHtml("repo_admin")}` : "—";
    adm.title = p.admin ? T("role.repoAdmin") + " · " + p.admin : "";
  }
  if (sr) {
    const roles = repoRoleList(p);
    const names = roles.map(r => roleFull(r)).filter(Boolean);
    sr.dataset.roles = roles.join(",");
    sr.innerHTML = names.length
      ? `<span class="rolefull">${names.map(n => `<span class="rolename">${esc(n)}</span>`).join('<span class="rolesep">·</span>')}</span>`
      : "—";
    sr.title = names.length ? names.join(" · ") : "";
  }
}

/*设置页「界面语言」下拉 —— 选中即保存（POST /api/settings 只带 locale，不碰用户名）；
 存上了再换界面（applyLanguage），存不上就退回已确认的语言并提示。
 · 连续快速切换时必须保住最后意图，旧完成不能覆盖新选择 ——
 · 同一时刻只有一个 POST 在飞；飞行期间的选择只更新 state.localeSave.want（合并中间选择），
 当前响应回来后接着送最新的 want；旧请求完成时若 want 已变就不套旧结果；
 · 选回已落盘的值（want === confirmed）不能因为「等于旧 state.locale」被丢掉：
 记住这次意图，飞行中的请求若把服务端改成别的，回来后会再发一次存回 confirmed；
 · 保存失败时用 GET /api/settings 对一下服务端实际值（响应丢了也可能已经落盘）：
 实际值 == 目标语言 → 当成功；否则退回实际值 + 提示；GET 也失败（落盘不明）→
 退回上次确认值 + 明确提示（lang.saveUnknown）。*/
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
        /* 保存请求失败：响应可能丢在落盘之后 —— 读一次设置，以服务端实际值为准*/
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
            try { maybeShowAgentsSync(await api("/api/agents/sync_locale", {})); } catch (e3) { /* 忽略*/ }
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

/*换界面语言（不重载页面）—— 已选仓库 / 状态 / 标签 / 搜索、所在视图、设置页里还没保存的输入、
 可折叠块的展开状态都留着；只把文字按新语言重画一遍，并记住到 localStorage（只为下次开机先摆对方向）。
 桌面壳（窗口标题 / 托盘菜单）经 pywebview.api.set_locale 同步换。*/
function applyLanguage(locale) {
  state.locale = BTI18N.setLocale(locale);
  const sel = $("#userLocale");                 // 失败退回 / 切语言：下拉也跟着当前语言（不在设置页时也同步）
  if (sel && sel.value !== state.locale) { sel.value = state.locale; syncPicker(sel); }
  BTI18N.remember();
  BTI18N.apply(document);
  BTI18N.clearPending();
  syncTabThumb(false);            // 文案换语言后页签宽度变了，滑块重新贴住（不滑）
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
    refreshAdminLogVisibility();
    refreshLedgerDefaultForLocale();       // 默认模板跟语言换；手写模板 / 已改草稿不动
    if (!$("#agentsSyncDlg").hidden) renderAgentsSyncList();
    refreshIntegration().catch(() => {});
  }
  if (!$("#promptdlg").hidden) renderMemberPrompt();     // 提示词小窗开着也跟着换
  if (!$("#loginScreen").hidden) { renderLoginUsers(); syncLoginChrome(); }
  if (pwdMode && !$("#pwdModal").hidden) applyPasswordModalTexts(pwdMode);
  if (state.setting) {
    refreshRepoRoleLabels();
    renderSettingsMembers();
    refreshSettingAgentsPreview().catch(() => {});
  }
  if (state.cur) {                // 详情通常已关（切到设置页会关详情）；留着也按新语言重画、草稿不丢
    const draft = captureDetailDraft();
    renderDetail();
    restoreDetailDraft(draft);
  }
  const a = window.pywebview && window.pywebview.api;
  if (a && a.set_locale) {
    try { Promise.resolve(a.set_locale(state.locale)).catch(() => {}); } catch (e) { /* 老壳没有*/ }
  }
}

/* 重画详情前把没提交的草稿收起来，画完放回去*/
function captureDetailDraft() {
  const val = id => { const el = document.getElementById(id); return el ? el.value : undefined; };
  const box = document.getElementById("detailTags");
  return {
    comment: val("cmtIn"), status: val("upStatus"), priority: val("upPrio"),
    owner: val("upOwner"), due: dueSubmitValue($("#upDue")), editKind: state.editKind,
    tags: box ? pickedTagNames(box) : null,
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
  if (due && typeof d.due === "string") { due.value = d.due; resetDueInput(due); }
  if (Array.isArray(d.tags)) {
    document.querySelectorAll("#detailTags .tagchip").forEach(x => {
      const on = d.tags.includes(x.dataset.tag);
      x.classList.toggle("on", on);
      x.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }
}

/* AGENTS.md 注入模板（全局，settings.json；与内置默认相同就存空，默认更新能跟着走）*/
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

/*切语言时默认模板跟着换；自定义模板、正在编辑且已改动的草稿原样保留*/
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
  } catch (e) { /* 读不到设置不影响其它界面文字*/ }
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
  } catch (e) { /* 窗口已经在重启，桥可能先断*/ }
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
  try { await a.quit_app(); } catch (e) { /* 窗口已经关了*/ }
}

async function saveUserName() {
  const v = $("#userName").value.trim();
  if (v.length > 40) return toast(T("settings.nameTooLong"), true);
  if (!v) return toast(T("login.pickFirst"), true);
  try {
// 用户名就是登录身份 —— 走登录 / 切换接口（校验池内普通用户 + 清缓存）
    await doLogin(v);
    toast(T("settings.nameSaved", {name: state.userName}));
  } catch (e) { toast(e.message, true); }
}

/* ----------切语言后 AGENTS.md 同步失败清单（逐项重试） ----------*/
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
    if (!$("#agentsSyncDlg").hidden) modalExit($("#agentsSyncDlg"));
    return;
  }
  renderAgentsSyncList();
  $("#agentsSyncDlg").hidden = false;
  modalEnter($("#agentsSyncDlg"));
}
function renderAgentsSyncList() {
  const box = $("#agentsSyncList");
  const list = state.agentsSyncFailures || [];
  if (!box) return;
  if (!list.length) { modalExit($("#agentsSyncDlg")); return; }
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
      modalExit($("#agentsSyncDlg"));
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
      modalExit($("#agentsSyncDlg"));
      toast(T("agentsSync.allFixed"));
    } else {
      renderAgentsSyncList();
    }
  } catch (e) { toast(e.message, true); }
}

/* ----------Windows 集成（仅受信桌面壳桥；浏览器端只提示不可用） ----------*/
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
    try { renderShortcutCheck(await a.desktop_shortcut_check()); } catch (e2) { /* 忽略*/ }
  } catch (e) {
    toast(shortcutErrText("internal", {detail: e && e.message ? e.message : String(e)}), true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ---------- 新建 ----------*/
/*新建仓库时仓库文件夹名 = 仓库名；预览实际会创建的文件夹路径*/
function updateProjPathPreview() {
  const form = $("#projForm");
  const el = $("#projPathPreview");
  if (!form || !el) return;
  const parentEl = form.querySelector('[name="parent"]');
  const nameEl = form.querySelector('[name="name"]');
  const parent = String(parentEl?.value || "").trim() || state.defaultRepoParent || "";
  const name = String(nameEl?.value || "").trim();
  if (!name) { el.textContent = ""; return; }
  const base = parent.replace(/[\\/]+$/, "");
  const sep = base.includes("\\") ? "\\" : "/";
  const path = base ? (base + sep + name) : name;
  el.textContent = T("newRepo.folderPreview", {path});
}

function openProject() {
// 新建仓库默认把当前用户（我的用户名）加进成员 —— 一个仓库至少要有一个用户
  if (!state.userName) {
    toast(T("newRepo.needUsername"), true);
    switchView("settings");
    return;
  }
  $("#projModal").hidden = false;
  $("#projForm").reset();
  const parentInp = $("#projForm").querySelector('[name="parent"]');
  if (parentInp) parentInp.value = state.defaultRepoParent || "";
  $("#projOwnerHint").textContent = T("newRepo.ownerHint", {name: state.userName});
  updateProjPathPreview();
  /* / 续：代码仓库链接每次打开都默认折叠（瞬时归位，不播动画）*/
  document.querySelectorAll("#projForm .foldsec[data-fold]").forEach(sec => setFoldSection(sec, false, false));
  const body = $("#projForm").querySelector(".sheet-body");
  if (body) body.scrollTop = 0;
  const nameInp = $("#projForm").querySelector('[name="name"]');
  if (nameInp) try { nameInp.focus({preventScroll: true}); } catch (e) {}
  if (body) body.scrollTop = 0;
  modalEnter($("#projModal"), null, $("#addProj"));   // 从点击的「新建仓库」处长出来
}
function closeProject() { modalExit($("#projModal")); }

/*AGENTS.md 不再单独选路径 —— 代码仓库路径确定后默认用仓库根目录的
 AGENTS.md；用户点「重定义」才换成别的 .md。提示里显示相对路径。*/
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

/* ---------- 仓库设置（齿轮） ----------*/
function openProjectSettings(code, from) {
  const p = state.projects.find(x => x.code === code);
  if (!p) return toast(T("error.repoMissing"), true);
  state.setting = p;
  const form = $("#projSetForm");
  form.reset();
  const nameInput = form.querySelector('input[name="name"]');
  nameInput.value = p.name;
  $("#setCode").textContent = p.code;
  refreshRepoRoleLabels();
  const isAdmin = !!p.is_admin;
  $("#repoReadOnlyHint").hidden = isAdmin;
  ["#addType", "#applyTypeTpl", "#addSetTag", "#addMember", "#pickSetRepo", "#pickAgentsFile",
   "#uninjectAgents", "#reinjectAgents", "#delProj", "#saveProjectSet"].forEach(sel => {
    const el = $(sel); if (el) el.hidden = !isAdmin;
  });
  nameInput.readOnly = !isAdmin;
  $("#setRepo").readOnly = true;
  const isRepoAdmin = !!(p.admin && p.admin === state.userName);
  $("#leaveRepo").hidden = isRepoAdmin || !p.is_member;
  $("#leaveRepo").disabled = isRepoAdmin || !p.is_member ||
    !(state.repoMembers || []).some(m => m.name === state.userName);
  $("#transferAdmin").hidden = !isAdmin;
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
  resetSheetScroll("#projSetModal");
  modalEnter($("#projSetModal"), from && from.nodeType === 1 ? from : null);   // 从齿轮处长出来
  renderSettingsTypes();
  renderSettingsTags();
  renderSettingsMembers();
  setTimeout(() => {
    try { nameInput.focus({preventScroll: true}); } catch (e) { /* 老浏览器忽略参数*/ }
    resetSheetScroll("#projSetModal");
  }, 30);
}

function closeProjectSettings() {
  modalExit($("#projSetModal"));
  state.setting = null;
}

async function submitProjectSettings(ev) {
  ev.preventDefault();
  const p = state.setting;
  if (!p) return;
  if (!p.is_admin) return toast(T("repoSettings.adminOnlyHint"), true);
  const fd = new FormData(ev.target);
  const name = String(fd.get("name") || "").trim();
  if (!name) return toast(T("error.repoNameEmpty"), true);
  const repo = String(fd.get("repo") || "").trim();
  const agents = String(state.agentsMd || "").trim();
  try {
// 仓库不再有短别名 —— 保存时一并清空旧值
    await api("/api/project/update", { code: p.code, new_name: name, alias: "" });
// 所有写入都等「保存」——填了路径就注入；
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

/*移除注入不再立即写盘 —— 只标记，等点「保存」一起生效*/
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

/*用设置里已保存的模板重新注入（改过默认模板 / 自定义模板后不用改路径再保存）。*/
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
  const ep = state.sessionEpoch;
  const p = state.setting;
  const box = $("#setTypes");
  if (!p || !box) return;
  const canEdit = !!p.is_admin;
  let list = [];
  try { list = await api("/api/types?project=" + encodeURIComponent(p.code)); }
  catch (e) { if (!sessionStale(ep) && state.setting === p) box.innerHTML = `<span class="hint">${esc(T("type.loadFailed"))}</span>`; return; }
  if (sessionStale(ep) || !state.appStarted || state.setting !== p) return;
  box.innerHTML = list.map(t => `<span class="typechip" draggable="${canEdit ? "true" : "false"}" data-name="${esc(t.name)}" title="${esc(T("catalog.chipTip", {desc: t.description || T("catalog.noDesc"), n: t.count || 0}))}">${esc(t.name)}${
    (canEdit && list.length > 1) ? `<button type="button" class="rmtype" data-type="${esc(t.name)}" title="${esc(T("common.delete"))}">×</button>` : ""
  }</span>`).join("") || `<span class="hint">${esc(T("type.none"))}</span>`;
  box.querySelectorAll(".typechip").forEach(ch => ch.oncontextmenu = ev => {
    if (!canEdit) return;
    ev.preventDefault(); ev.stopPropagation();
    openChipMenu(ev, "type", ch.dataset.name);
  });
  box.querySelectorAll(".rmtype").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    removeTypeInline(b.dataset.type);
  });
}

/* ---------- 仓库标签（仓库设置里增删 / 拖动排序） ----------*/
async function renderSettingsTags() {
  const ep = state.sessionEpoch;
  const p = state.setting;
  const box = $("#setTags");
  if (!p || !box) return;
  const canEdit = !!p.is_admin;
  let list = [];
  try { list = await api("/api/tags?project=" + encodeURIComponent(p.code)); }
  catch (e) { if (!sessionStale(ep) && state.setting === p) box.innerHTML = `<span class="hint">${esc(T("tag.loadFailed"))}</span>`; return; }
  if (sessionStale(ep) || !state.appStarted || state.setting !== p) return;
  box.innerHTML = list.map(t => `<span class="typechip" draggable="${canEdit ? "true" : "false"}" data-name="${esc(t.name)}" title="${esc(T("catalog.chipTip", {desc: t.description || T("catalog.noDesc"), n: t.count || 0}))}">${esc(t.name)}${
    canEdit ? `<button type="button" class="rmtype rmsettag" data-name="${esc(t.name)}" title="${esc(T("common.delete"))}">×</button>` : ""
  }</span>`).join("") || `<span class="hint">${esc(T("tag.noneYet"))}</span>`;
  box.querySelectorAll(".typechip").forEach(ch => ch.oncontextmenu = ev => {
    if (!canEdit) return;
    ev.preventDefault(); ev.stopPropagation();
    openChipMenu(ev, "tag", ch.dataset.name);
  });
  box.querySelectorAll(".rmsettag").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    removeSetTagInline(b.dataset.name);
  });
}

/*改卡片类型 / 标签的一句简短描述（仓库设置右键「编辑描述…」）*/
async function editCatalogDesc(kind, name) {
  const p = state.setting;
  if (!p) return;
  const isTag = kind === "tag";
  const what = isTag ? T("catalog.tag") : T("catalog.cardType");
  let cur = "";
  try {
    const list = await api("/api/" + (isTag ? "tags" : "types") + "?project=" + encodeURIComponent(p.code));
    cur = (list.find(x => x.name === name) || {}).description || "";
  } catch (e) { /* 取不到就当空*/ }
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

/*类型 / 标签变动后，AGENTS.md 注入块已由后端自动重写；刷新设置里展示的文字*/
async function refreshSettingAgentsPreview() {
  const ep = state.sessionEpoch;
  const p = state.setting;
  if (!p) return;
  try {
    const list = await api("/api/projects");
    if (sessionStale(ep) || !state.appStarted || state.setting !== p) return;
    state.projects = list;
    const hit = list.find(x => x.code === p.code);
    if (hit) {
      state.setting = hit;
      if (hit.agents_md) $("#agentsPreview").value = hit.agents_text || "";
    }
  } catch (e) { /* 刷新失败不影响设置*/ }
}

/* ----------卡片类型模板（默认内置不可改 + 最多 64 个自定义模板） ----------*/
async function openTypeTemplates() {
  const ep = state.sessionEpoch;
  try {
    const r = await api("/api/type/templates");
    if (sessionStale(ep) || !state.appStarted) return;
    state.templates = r.templates || [];
    state.tplMax = r.max_custom || 64;
    if (state.tplCur >= state.templates.length) state.tplCur = 0;
    renderTplModal();
    $("#tplModal").hidden = false;
    resetSheetScroll("#tplModal");
    modalEnter($("#tplModal"));
  } catch (e) { toast(e.message, true); }
}
function closeTypeTemplates() { modalExit($("#tplModal")); }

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
  resetSheetScroll("#tplEditModal");
  modalEnter($("#tplEditModal"));
  setTimeout(() => { try { $("#tplEditName").focus({preventScroll: true}); } catch (e) {} }, 30);
}
function closeTplEdit() { modalExit($("#tplEditModal")); }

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

/*标签 / 卡片类型改名，条目上的标签 / kind 同步替换；
标签或卡片类型改成已有的名字 = 两个合并（条目都换成已有那个，被改名的删掉）；
用户 / 仓库成员改名走用户池（/api/user/rename）—— 所有仓库的成员 + 卡片指派一起换，
 改成已有用户的名字 = 两个用户合并。*/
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

/* ----------用户管理（设置 → 个人信息；全局用户池） ----------*/
async function fetchUsers() {
  try { return await api("/api/users"); }
  catch (e) { return []; }
}

async function renderSettingsUsers() {
  const ep = state.sessionEpoch;
  if (!state.appStarted) return;
  const box = $("#setUsers");
  if (!box) return;
  const list = await fetchUsers();
  if (sessionStale(ep) || !state.appStarted) return;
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

/*软件设置 → 用户管理右键「管理所在仓库…」——
 列出全部仓库 + 该用户是否成员，勾选 = 加进仓库成员，取消勾选 = 从仓库成员移除。
 只在软件设置的用户管理里能打开（仓库设置的成员右键菜单里没有这一项）。
 每个仓库至少保留一个成员：界面先用 repoRemoveBlockReason 拦，后端 /api/member/remove 也会拒。*/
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
  const ep = state.sessionEpoch;
  let projects, users, memberLists;
  try {
    [projects, users] = await Promise.all([api("/api/projects"), api("/api/users")]);
    if (!users.some(u => u.name === name)) return toast(T("error.userMissing", {name}), true);
    const lists = await Promise.all(projects.map(p =>
      api("/api/members?project=" + encodeURIComponent(p.code))));
    if (sessionStale(ep) || !state.appStarted) return;
    memberLists = lists;
  } catch (e) { return toast(e.message, true); }
  if (sessionStale(ep) || !state.appStarted) return;
  state.projects = projects;
  state.users = users;
  state.userRepos = {
    name,
    rows: projects.map((p, i) => {
      const ms = memberLists[i] || [];
      return {code: p.code, name: p.name, member: ms.some(m => m.name === name),
              count: ms.length, canManage: !!p.is_admin};
    }),
  };
  showRepoErr("");
  renderUserRepos();
  $("#userReposDlg").hidden = false;
  resetSheetScroll("#userReposDlg");
  modalEnter($("#userReposDlg"));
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
    const note = !r.canManage ? T("repos.notAdmin")
      : T(r.member && r.count <= 1 ? "repos.onlyMember" : (r.member ? "repos.isMember" : "repos.notMember"));
    return `<label class="repos-row" data-code="${esc(r.code)}">
      <input type="checkbox"${r.member ? " checked" : ""}${r.canManage ? "" : " disabled"}>
      <span class="repos-name">${esc(r.name)}${r.name !== r.code ? `<small>${esc(r.code)}</small>` : ""}</span>
      <span class="hint${r.member && r.count <= 1 ? " is-last" : ""}">${esc(note)} · ${esc(T("repos.memberCount", {n: r.count}))}</span>
    </label>`;
  }).join("");
  box.querySelectorAll(".repos-row input").forEach(cb => cb.onchange = () => toggleUserRepo(cb));
}

async function refreshUserRepos() {
  const ep = state.sessionEpoch;
  const ctx = state.userRepos;
  if (!ctx) return;
  let users, memberLists;
  try {
    [users, memberLists] = await Promise.all([
      api("/api/users"),
      Promise.all(ctx.rows.map(r => api("/api/members?project=" + encodeURIComponent(r.code)))),
    ]);
  } catch (e) { return toast(e.message, true); }
  if (sessionStale(ep) || !state.appStarted || state.userRepos !== ctx) return;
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
  modalExit($("#userReposDlg"));
  state.userRepos = null;
  showRepoErr("");
  renderSettingsUsers();
}

/*给某个成员的 Agent 提示词 —— 复制后发给它，让它把身份与卡片纪律写进
 自己的全局指令文件（公共注入模板没法表达「你是谁」，所以这段由用户逐 agent 转发）。
不自动注入 harness 原则文件，把卡片纪律完整写进这段提示词。
 globalUse：勾选「全局使用该身份」→ 这个名字对所有 BugTavern 仓库生效，
 不用再往每个仓库的 AGENTS.md 重复写。
 userName：设置里保存的用户名（汇报对象 / --owner 的值），空则用「用户的名字」占位。*/
function memberAgentPrompt(name, code, globalUse, userName) {
  const owner = String(userName || "").trim() || T("prompt.member.ownerFallback");
// 命令参数位置（--as / -p / --owner）含空格时加双引号；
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
// 整段提示词 / 作用域说明随界面语言（zh-CN / zh-TW / en），命令标志与状态码不变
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

/*「全局使用该身份」默认值按打开来源定 ——
 仓库设置里成员右键打开 → 默认不勾选（只写这个仓库，要用全局需主动勾选）；
 软件设置 → 用户管理里右键打开 → 默认勾选（全局身份）。纯函数，node 可实测。*/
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
  resetSheetScroll("#promptdlg");
  modalEnter(dlg);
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

/* ---------- 设置清单拖动排序：拖完立即按新顺序落库 ----------*/
/* 同一行 chips 的中心 y 几乎相同，光标在「缝隙」里时按 x 判定插到谁前/后，
 落在 chip 上则按左右半边判定，不再只能拖到最前 / 最后*/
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
    try { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", ch.dataset.name || ""); } catch (err) { /* 老壳没有 dataTransfer*/ }
  });
  box.addEventListener("dragend", () => {
    if (dragEl) { dragEl.classList.remove("dragging"); dragEl = null; }
  });
  box.addEventListener("dragover", e => {
    if (!dragEl) return;
    e.preventDefault();
    try { e.dataTransfer.dropEffect = "move"; } catch (err) { /* 同上*/ }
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

/* ----------仓库成员（仓库设置里；只能从用户池里加 / 减，至少保留一个） ----------*/
async function renderSettingsMembers() {
  const ep = state.sessionEpoch;
  const p = state.setting;
  const box = $("#setMembers");
  if (!p || !box) return;
  const list = await fetchMembers(p.code);
  if (sessionStale(ep) || !state.appStarted || state.setting !== p) return;
  state.repoMembers = list;
  const last = list.length <= 1;
  const canManage = !!p.is_admin;
  box.innerHTML = list.map(m => userChipHtml(m, {inRepo: true, last, canManage})).join("")
    || `<span class="hint">${esc(T("member.none"))}</span>`;
  box.querySelectorAll(".rmmember").forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    removeMemberInline(b.dataset.member);
  });
// 成员右键只有 AI Agent 才有「查看提示词…」；只有管理员有「从本仓库移除」
  box.querySelectorAll(".userchip").forEach(ch => ch.oncontextmenu = ev => {
    ev.preventDefault(); ev.stopPropagation();
    openChipMenu(ev, "member", ch.dataset.name);
  });
  const leave = $("#leaveRepo");
  if (leave) {
    const member = list.some(m => m.name === state.userName);
    const isRepoAdmin = !!(p.admin && p.admin === state.userName);
    leave.hidden = isRepoAdmin || !member;
    leave.disabled = isRepoAdmin || !member;
  }
  const tr = $("#transferAdmin");
  if (tr) tr.hidden = !canManage;
}

/*管理员移交给本库另一位普通用户（AI 不行；原管理员降为成员）*/
async function transferAdminInline() {
  const p = state.setting;
  if (!p) return;
  const cands = (state.repoMembers || []).filter(m => m.kind === "user" && m.name !== p.admin);
  if (!cands.length) {
    const pool = await fetchUsers();
    const regular = pool.filter(u => u.kind === "user" && u.name !== p.admin &&
      !(state.repoMembers || []).some(m => m.name === u.name));
    if (!regular.length) return toast(T("member.noTransferTarget"), true);
  }
  const options = (cands.length ? cands : []).map(m => ({
    value: m.name, label: m.name + (m.admin ? " · " + T("role.repoAdmin") : ""),
  }));
  let target = "";
  if (options.length) {
    const res = await askPick(T("member.transferTitle"), T("member.transferMsg"), options);
    if (!res || !res.choice) return;
    target = res.choice;
  } else {
    return toast(T("member.noTransferTarget"), true);
  }
  const ok = await askConfirm(T("member.transferTitle"),
    T("member.transferConfirm", {name: target, repo: p.name}), {okText: T("member.transferGo")});
  if (!ok) return;
  try {
    await api("/api/member/transfer_admin", {project: p.code, name: target});
    toast(T("member.transferred", {name: target}));
    await loadProjects();
    const fresh = state.projects.find(x => x.code === p.code);
    if (fresh) { state.setting = fresh; closeProjectSettings(); openProjectSettings(p.code); }
    await loadBoard();
  } catch (e) { toast(e.message, true); }
}

/*普通成员自行退出仓库*/
async function leaveRepoInline() {
  const p = state.setting;
  if (!p) return;
  const ok = await askConfirm(T("member.leaveTitle"), T("member.leaveMsg", {repo: p.name}),
                              {okText: T("member.leaveGo"), danger: true});
  if (!ok) return;
  try {
    await api("/api/member/leave", {project: p.code});
    toast(T("member.left", {repo: p.name}));
    if (state.project === p.code) { state.project = ""; state.tag = ""; }
    closeProjectSettings();
    await loadProjects(); await loadTags(); await loadBoard();
  } catch (e) { toast(e.message, true); }
}

/*仓库里不再能凭空新建用户名 —— 只能从用户池里挑一位已有的加进来*/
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
      if (d) {
        const inp = $("#projForm").querySelector('[name="parent"]');
        if (inp) inp.value = d;
        else $("#projForm").db.value = d;
        updateProjPathPreview();
      }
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
// 只传父目录 parent；服务端按 <父目录>/<仓库名>/issues.db 创建
    const p = await api("/api/project", {
      name, parent: String(fd.get("parent") || "").trim(),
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

/* ---------- 导入已有文件夹（Obsidian 式：链接 / 取消链接） ----------*/
function openImport() {
  $("#impModal").hidden = false;
  $("#impForm").reset();
  resetSheetScroll("#impModal");
  modalEnter($("#impModal"));           // 从「导入已有仓库…」按钮处长出来
  $("#impForm").dir?.focus?.({preventScroll: true});
}
function closeImport() { modalExit($("#impModal")); }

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
  state.newModalSeq = (state.newModalSeq || 0) + 1;
  state.newKind = "";
  $("#modal").hidden = false;
  const form = $("#form");
  form.reset();
  state.newSpark = false;
  form.classList.remove("spark-new");
  $("#newSpark").classList.remove("on");
  state.newPending = [];
  renderAllPending();
  ["#newTypes", "#newTags"].forEach(s => { const el = $(s); if (el) el.innerHTML = ""; });
  const ownMenu = form.querySelector(".ownmenu"); if (ownMenu) ownMenu.innerHTML = "";
  fillNewProjectSelect();
  /*记住上一次建卡选的优先级；指派给按当前用户 + 仓库隔离记忆*/
  try {
    const p = localStorage.getItem("bt_new_priority") || "";
    if (p && [...form.priority.options].some(o => o.value === p)) form.priority.value = p;
  } catch (e) { /* localStorage 被禁用就忽略*/ }
  applyNewOwnerDefault(form);
  /*上面直接改了原生 select 的值，增强下拉的显示层要再同步一次，
 不然界面上显示「未定」、提交出去却是记忆里的 P1*/
  refreshPickers(form);
  /*截止日期可留空，新建时默认不选中日期*/
  form.due.value = "";
  resetDueInput(form.due);                // 三语统一 yyyy/mm/dd 占位
  /* 重新新建总是回到内容顶部（不依赖聚焦自动滚动，也不动填写中滚动）*/
  const sheetBody = form.querySelector(".sheet-body");
  if (sheetBody) sheetBody.scrollTop = 0;
// 拖大的描述框在重新打开时回到默认高度（尺寸不持久化）
// 描述框自适应高度 —— 重开恢复「一行起、最多 10 行」，并清掉上次手动拖过的标记
  const descTa = form.querySelector('textarea[name="description"]');
  if (descTa) {
    descTa.style.height = ""; descTa.style.width = "";
    delete descTa.dataset.manual;
    if (descTa._fitAuto) descTa._fitAuto();
  }
  refreshNewTypes();
  refreshNewTags();
  refreshNewMembers();
  form.title?.focus?.({preventScroll: true});
  if (sheetBody) sheetBody.scrollTop = 0;
  modalEnter($("#modal"), null, $("#newBtn"));   // 从点击的「新建卡片」处长出来
}
function closeNew() {
  state.newModalSeq = (state.newModalSeq || 0) + 1;   // 取消 / 关闭 / 登录切换：让在飞的弹窗响应作废
  modalExit($("#modal"), () => {                      // 收完再清空表单（收回的半路不闪空）
    $("#form").reset();
    state.newPending = [];
    state.newKind = "";
    renderAllPending();
  });
}

/*新建卡片的灵感开关 —— 选中后只提交仓库 / 标题 / 描述。*/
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
  const ep = state.sessionEpoch;
  const form = ev.target;
  settleDueDraft(form.due);
  const fd = new FormData(form);
  const body = Object.fromEntries([...fd.entries()].filter(([, v]) => String(v).trim() !== ""));
  const spark = !!state.newSpark;
  if (!body.project) return toast(T("error.pickRepoFirst"), true);
  if (!spark && !body.kind) return toast(T("error.pickTypeFirst"), true);
  /*除 Spark 灵感卡外，每张卡都要有指派对象*/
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
    body.tags = pickedTagNames($("#newTags"));
    body.files = state.newPending.map(f => ({ name: f.name, mime: f.mime, data: f.b64 }));
// 自动默认指派对象不在成员表里（非成员系统管理员 / 已退出成员）：改用本仓管理员 / 首个成员
    const ownerInp = $("#form").owner;
    const mlist = (ownerInp && Array.isArray(ownerInp._members)) ? ownerInp._members : [];
    if (mlist.length && body.owner === state.newOwnerAuto
        && !ownerNamesFromMembers(mlist).includes(body.owner)) {
      const fb = fallbackOwnerFromMembers(mlist, state.userName);
      if (fb) { body.owner = fb; if (ownerInp) ownerInp.value = fb; }
    }
  }
  try {
    const it = await api("/api/item", body);
    if (sessionStale(ep) || !state.appStarted) return;
    /*成功建卡后记住这次的优先级；指派给按当前用户 + 仓库隔离保存*/
    try {
      localStorage.setItem("bt_new_priority", String(body.priority || ""));
    } catch (e) { /* 忽略*/ }
    writeNewOwnerMemory(state.userName, it.project || body.project, body.owner);
    closeNew(); toast(T(spark ? "newCard.sparkSaved" : "newCard.saved", {id: it.id}));
    /*新建卡的小虫汇聚进场（先做一版看效果）*/
    state.swarmInKey = `${it.project}:${it.id}`;
    /* 台账 TT：建完不再自动打开详情，让新卡自己滑进列表（软刷新差量动画）*/
    if (state.view === "week") { await loadWeek(); }
    else { await softRefresh({force: true}); }
    refreshMineCount();                 // 新建的卡指派给我时要进徽标
  } catch (e) { toast(e.message, true); }
}

/* ---------- 绑定 ----------*/
function bind() {
  enhanceAllSelects();
  setupOwnerCombos();
  setupTabs();
  /*记下最近一次真实点击（鼠标 / 键盘激活按钮都会派发 click）—— 浮窗从它那里长出来 / 缩回去*/
  document.addEventListener("click", ev => {
    const t = ev.target;
    if (!t || t.nodeType !== 1 || !t.closest) return;
    const el = t.closest("button, .it, .typechip, .pgear, label, a") || t;
    MOTION.lastClick = {el, rect: liveRect(el), t: (typeof performance !== "undefined" ? performance.now() : Date.now())};
  }, true);
  document.addEventListener("click", () => { closePickers(); closeAttMenu(); closeChipMenu(); closeOwnerMenus(); });
  window.addEventListener("scroll", ev => {
    const t = ev.target;
    if (t && t.closest && t.closest(".selmenu")) return;   // 菜单自己滚动别关
    closePickers();
  }, true);
  window.addEventListener("resize", () => closePickers());
  $("#q").oninput = debounce(() => { state.q = $("#q").value.trim(); dropRowMotion(); loadBoard(); }, 220);
// 搜索栏有字时右侧显示清空按钮
  {
    const q = $("#q"), qc = $("#qClear");
    const qSync = () => { if (qc) qc.hidden = !q.value; };
    q.addEventListener("input", qSync);
    if (qc) qc.onclick = () => {
      q.value = ""; qSync(); q.focus();
      if (state.q) { state.q = ""; dropRowMotion(); loadBoard(); }
    };
    qSync();
  }
  $("#newBtn").onclick = openNew;
  $("#newSpark").onclick = toggleNewSpark;
  $("#addProj").onclick = openProject;
  $("#toImport").onclick = () => { closeProject(); openImport(); };
  $("#addTag").onclick = addTag;
  $("#form").project.addEventListener("change", () => {
    state.newModalSeq = (state.newModalSeq || 0) + 1;
    state.newKind = "";
    ["#newTypes", "#newTags"].forEach(s => { const el = $(s); if (el) el.innerHTML = ""; });
    const ownMenu = $("#form .ownmenu"); if (ownMenu) ownMenu.innerHTML = "";
    applyNewOwnerDefault($("#form"));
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
  $("#agentsSyncClose").onclick = () => modalExit($("#agentsSyncDlg"));
  $("#agentsSyncRetryAll").onclick = retryAllAgentsSync;
  /* / 可折叠设置块：点标题展开 / 收起；aria-expanded 跟着同步（读屏 / 键盘能知道展开没）
 续：展开 / 收起走统一的 setCollapseOpen 双向动画*/
  document.querySelectorAll(".foldsec[data-fold]").forEach(sec => {
    const head = sec.querySelector(".foldhead");
    const body = sec.querySelector(".foldbody");
    if (!head || !body || head._foldBound) return;
    head._foldBound = true;
    body._cOpen = !body.hidden;
    syncFoldSectionChrome(sec, body._cOpen);
    head.onclick = () => setFoldSection(sec, !body._cOpen, true);
  });
  $("#projForm").onsubmit = submitProject;
  const pf = $("#projForm");
  const pfName = pf.querySelector('[name="name"]');
  const pfParent = pf.querySelector('[name="parent"]');
  if (pfName) pfName.addEventListener("input", updateProjPathPreview);
  if (pfParent) pfParent.addEventListener("input", updateProjPathPreview);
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
  $("#addMember").onclick = pickMemberFromPool;     // 只能从用户池里加已有用户
  $("#addUser").onclick = addUserInline;            // 设置 → 用户管理 → 新增用户
  /* 拖动排序：类型 / 标签 / 成员三块清单*/
  makeSortable($("#setTypes"), names => reorderSettings("type", names));
  makeSortable($("#setTags"), names => reorderSettings("tag", names));
  makeSortable($("#setMembers"), names => reorderSettings("member", names));
  $("#projSetForm").onsubmit = submitProjectSettings;
  $("#cancelNew").onclick = closeNew;
  $("#form").onsubmit = submitNew;
  { const descTa = document.querySelector('#form textarea[name="description"]'); if (descTa) wireAutoGrowNew(descTa); }
  wireDueInput(document.querySelector('#form input[name="due"]'));   // 新建卡片截止日期掩码
  /* 建卡带附件：粘贴 / 拖拽 / 选文件，和详情更新同一套 pending*/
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

  /* 深色对话框*/
  $("#dlgOk").onclick = () => settleDialog(true);
  $("#dlgCancel").onclick = () => settleDialog(false);
  $("#dialog").onclick = ev => { if (ev.target.id === "dialog") settleDialog(false); };
  $("#dialog").addEventListener("keydown", ev => {
    if (ev.key === "Enter") {
      if (isImeEnter(ev)) return;             // 中文输入法选字按的 Enter 不算提交
      ev.preventDefault(); ev.stopPropagation(); settleDialog(true);
    } else if (ev.key === "Escape") { ev.stopPropagation(); settleDialog(false); }
  });

  /* 内置看图：缩放 / 拖动 / 左右翻图 / 右键附件菜单*/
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
    else if (b.dataset.act === "repos") openUserRepos(t.name);   // 只在软件设置里出现
    else if (b.dataset.act === "unassign") removeMemberInline(t.name);
    else renameCatalogInline(t.kind, t.name);
  });
// 成员提示词小窗（复制发给 agent / 关闭 / 全局身份选项）
  $("#promptCopy").onclick = copyMemberPrompt;
  $("#promptGlobal").onchange = renderMemberPrompt;
  $("#promptClose").onclick = () => modalExit($("#promptdlg"));
// 管理某个用户的所在仓库（软件设置 → 用户管理右键）
  $("#reposClose").onclick = closeUserRepos;
  $("#userReposDlg").onclick = ev => { if (ev.target.id === "userReposDlg") closeUserRepos(); };
  document.querySelectorAll(".tabs button").forEach(b => b.onclick = () =>
    switchView(b.dataset.view, {resetFilters: true}));
  $("#settingsBtn").onclick = () => switchView("settings");
  $("#restartApp").onclick = onRestartApp;
  $("#saveUserName").onclick = saveUserName;
// 登录页 / 切换用户 / 数据目录迁移 / 仓库管理员移交与退出
  $("#loginEnter").onclick = onLoginEnter;
  $("#loginName").addEventListener("keydown", ev => {
    if (isImeEnter(ev)) return;
    if (ev.key === "Enter") { ev.preventDefault(); onLoginEnter(); }
  });
  const lpw = $("#loginPassword");
  if (lpw) lpw.addEventListener("keydown", ev => {
    if (ev.key === "Enter") { ev.preventDefault(); onLoginEnter(); }
  });
  $("#switchUserSetting").onclick = openSwitchUser;
  $("#logoutUser").onclick = logoutUser;
  $("#loginCancel").onclick = cancelSwitchUser;
  $("#transferSysAdmin").onclick = transferSysAdminInline;
  $("#setPasswordBtn").onclick = () => openPasswordModal("set");
  $("#changePasswordBtn").onclick = () => openPasswordModal("change");
  $("#cancelPasswordBtn").onclick = () => openPasswordModal("cancel");
  const pwdForm = $("#pwdForm");
  if (pwdForm) pwdForm.onsubmit = submitPasswordModal;
  $("#pwdCancel").onclick = closePasswordModal;
  const pwdModal = $("#pwdModal");
  if (pwdModal) pwdModal.onclick = ev => { if (ev.target === pwdModal) closePasswordModal(); };
  $("#adminLogRefresh").onclick = loadAdminLog;
  $("#changeDataDir").onclick = onChangeDataDir;
  $("#restoreDataDir").onclick = onRestoreDataDir;
  $("#leaveRepo").onclick = leaveRepoInline;
  $("#transferAdmin").onclick = transferAdminInline;
  $("#userLocale").onchange = onLocaleChange;    // 界面语言（选中即保存并立即生效）
  $("#userName").addEventListener("keydown", ev => {
    if (isImeEnter(ev)) return;
    if (ev.key === "Enter") { ev.preventDefault(); saveUserName(); }
  });
  $("#reloadUI").onclick = () => location.reload();
// 定时自动刷新（秒，0=关，存 localStorage；没设过 = 默认 300 秒）
// 不再 location.reload，改成 softRefresh —— 只拉数据、按差量动画面板。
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
    /*看图时 ←/→ 翻上一张 / 下一张（不抢输入框）*/
    if (!$("#viewer").hidden && !/input|textarea|select/i.test(document.activeElement.tagName)) {
      if (e.key === "ArrowLeft") { e.preventDefault(); viewerStep(-1); return; }
      if (e.key === "ArrowRight") { e.preventDefault(); viewerStep(1); return; }
    }
    if (e.key === "Escape") {
      if (!$("#loginScreen").hidden && state.loginSwitching) { cancelSwitchUser(); return; }
      if (!$("#attmenu").hidden) { closeAttMenu(); return; }
      if (!$("#chipmenu").hidden) { closeChipMenu(); return; }
      if (!$("#userReposDlg").hidden) { closeUserRepos(); return; }
      if (!$("#agentsSyncDlg").hidden) { modalExit($("#agentsSyncDlg")); return; }
      if (!$("#promptdlg").hidden) { modalExit($("#promptdlg")); return; }
      if (!$("#pwdModal").hidden) { closePasswordModal(); return; }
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
      !$("#pwdModal").hidden || !$("#dialog").hidden || !$("#viewer").hidden;
    if (e.key === "n" && !typing && !anyModal && state.view === "board") openNew();
  });
}

function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

boot().catch(e => toast(T("load.bootFailed", {msg: e.message}), true));
