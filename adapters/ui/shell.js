// 桌面壳专用：只有 URL 带 ?shell=gui 时才接管窗口外观（网页版完全不受影响）。
//
// 口径（2026-11-30 用户定 1a）：**独立细条标题栏**。
//   · 新增一条 26px 的 #bt-titlebar（品牌位搬进来 + 右侧 – □ ×）；
//   · 页面自己的 .top 只留功能元素（页签 / 搜索 / 记一条），不再兼任标题栏；
//   · 拖动带 = 整条标题栏（按钮除外），双击 = 最大化/还原；
//   · 最大化后 body 加 .shell-max 让内容内缩，避免边缘被裁。
//
// 为什么不用上一版「拿 .top 当标题栏」：.top 里有页签/搜索/开关，做标题栏必然太厚，
// 三个酒馆放一起不像一家 —— 用户否掉的正是这一点。
(function () {
  if (!/[?&]shell=gui\b/.test(location.search)) return;

  var api = function () { return window.pywebview && window.pywebview.api; };
  var isMax = false;
  var BAR_H = 22;          // 细条标题栏统一高度（2026-11-30）

  // 三个按钮的符号统一 10×10 SVG（同一 viewBox / stroke-width）：
  // 原来最小化/关闭用字体字符、最大化用 SVG，字号→字形高度不同，三个键看着不一条线
  // （2026-12-01 用户：BT 也调整一下按钮对齐）
  var ICO_MIN = '<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">' +
    // y=5.5 而不是 5：1px 横线压在半像素上会被拆成两行各 50% 透明，看着比 □/× 暗一半
    '<line x1="1.5" y1="5.5" x2="8.5" y2="5.5" stroke="currentColor" stroke-width="1"/></svg>';
  var ICO_CLOSE = '<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">' +
    '<path d="M1.5 1.5L8.5 8.5M8.5 1.5L1.5 8.5" fill="none" stroke="currentColor" stroke-width="1"/></svg>';
  var ICO_MAX = '<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">' +
    '<rect x="1.5" y="1.5" width="7" height="7" fill="none" stroke="currentColor" stroke-width="1"/></svg>';
  var ICO_RESTORE = '<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">' +
    '<path d="M3.5 3.5H8.5V8.5H3.5z" fill="none" stroke="currentColor" stroke-width="1"/>' +
    '<path d="M1.5 6.5V1.5H6.5" fill="none" stroke="currentColor" stroke-width="1"/></svg>';
  var ICO_RELOAD = '<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">' +
    '<path d="M8.5 5A3.5 3.5 0 1 1 7.4 2.5" fill="none" stroke="currentColor" stroke-width="1"/>' +
    '<path d="M8.5 1v2H6.5" fill="none" stroke="currentColor" stroke-width="1"/></svg>';

  function boot() {
    if (!api()) return false;
    if (document.getElementById("bt-titlebar")) return true;

    var top = document.querySelector(".top");
    if (!top) return false;

    document.body.classList.add("shell");
    document.body.style.paddingTop = BAR_H + "px";
    document.documentElement.style.setProperty("--bt-top", BAR_H + "px");

    // 品牌位搬家：把 .top 里的 .brand 整个搬进标题栏（节点搬家 → 样式与 SVG 全复用）
    var bar = document.createElement("div");
    bar.id = "bt-titlebar";
    var brand = top.querySelector(".brand");
    if (brand) bar.appendChild(brand);

    var box = document.createElement("div");
    box.id = "winbtns";
    box.className = "winbtns";
    // 台账 BugTavern #27：刷新键放最小化左边（参照同类桌面应用）；定时刷新在设置页配
    // 台账 #85：按钮的 title 走三语键表（data-i18n-title，app.js 套键表时一起换；这里先套一次）
    box.innerHTML = '<button id="w-reload" data-i18n-title="shell.reload" title="刷新（重载页面，看 agent 新写的条目）">' + ICO_RELOAD + '</button>' +
      '<button id="w-min" data-i18n-title="shell.minimize" title="最小化">' + ICO_MIN + '</button>' +
      '<button id="w-max" data-i18n-title="shell.maximize" title="最大化">' + ICO_MAX + '</button>' +
      '<button id="w-close" class="x" data-i18n-title="shell.close" title="关闭">' + ICO_CLOSE + '</button>';
    bar.appendChild(box);
    BTI18N.applyEl(bar);
    document.body.insertBefore(bar, document.body.firstChild);

    // ---- 无边框窗口也能拉伸（台账 #38）----
    // 贴边 4px / 四角 10px 的透明把手；按下只发一次 resize_begin(edge)，Python 侧
    // 轮询光标 + 左键，用 SetWindowPos 跟手改矩形（不靠 WebView2 的 mousemove）。
    // 最大化时由 CSS（body.shell-max .bt-grip）隐藏，免得挡住滚轮 / 滚动条。
    (function addGrips() {
      var EDGE = 4, CORNER = 10;
      var defs = [
        ["n", "top:0;left:" + CORNER + "px;right:" + CORNER + "px;height:" + EDGE + "px;cursor:n-resize"],
        ["s", "bottom:0;left:" + CORNER + "px;right:" + CORNER + "px;height:" + EDGE + "px;cursor:s-resize"],
        ["w", "top:" + CORNER + "px;bottom:" + CORNER + "px;left:0;width:" + EDGE + "px;cursor:w-resize"],
        ["e", "top:" + CORNER + "px;bottom:" + CORNER + "px;right:0;width:" + EDGE + "px;cursor:e-resize"],
        ["nw", "top:0;left:0;width:" + CORNER + "px;height:" + CORNER + "px;cursor:nw-resize"],
        ["ne", "top:0;right:0;width:" + CORNER + "px;height:" + CORNER + "px;cursor:ne-resize"],
        ["sw", "bottom:0;left:0;width:" + CORNER + "px;height:" + CORNER + "px;cursor:sw-resize"],
        ["se", "bottom:0;right:0;width:" + CORNER + "px;height:" + CORNER + "px;cursor:se-resize"]
      ];
      defs.forEach(function (d) {
        var g = document.createElement("div");
        g.className = "bt-grip";
        g.dataset.edge = d[0];
        g.style.cssText = "position:fixed;z-index:70;background:transparent;" + d[1];
        g.addEventListener("mousedown", function (e) {
          if (e.button !== 0 || isMax) return;
          e.preventDefault();
          e.stopPropagation();
          if (api().resize_begin) api().resize_begin(d[0]);
          else if (typeof toast === "function") {
            // 页面刷新后 JS 是新的、Python 侧可能还是旧进程：别让用户以为拉伸坏了
            toast(BTI18N.t("shell.resizeNeedsRestart"), true);
          }
        });
        document.body.appendChild(g);
      });
    })();

    document.getElementById("w-reload").onclick = function () {
      // #41：台账页优先软刷新（不重载整页）；设置页等 softRefresh 返回 false 时退回硬刷新
      if (typeof softRefresh === "function") {
        softRefresh({force: true}).then(function (ok) { if (!ok) location.reload(); });
      } else {
        location.reload();
      }
    };
    document.getElementById("w-min").onclick = function () { api().minimize(); };
    document.getElementById("w-close").onclick = function () { api().close_app(); };
    var maxBtn = document.getElementById("w-max");
    function toggleMax() {
      api().toggle_max();
      // 状态以 Python 侧为准，稍后同步图标（按钮不能说谎）；200ms ≈ 动画结束
      setTimeout(function () {
        if (!api().is_max) return;
        api().is_max().then(function (m) {
          isMax = !!m;
          maxBtn.innerHTML = isMax ? ICO_RESTORE : ICO_MAX;
          maxBtn.title = BTI18N.t(isMax ? "shell.restore" : "shell.maximize");
          document.body.classList.toggle("shell-max", isMax);
        });
      }, 200);
    }
    maxBtn.onclick = toggleMax;

    // ---- 拖动：整条标题栏都是拖动带，按钮除外 ----
    // 移动交回系统：按下时只发一次 drag_begin，Python 侧 PostMessage(WM_NCLBUTTONDOWN,
    // HTCAPTION) 让 DefWindowProc 进 SC_MOVE 模态循环，全程 C 侧跟手。
    // （旧的「记坐标 + 每帧 win.move()」在 js_api 线程里静默失败 = 窗口化时拖不动。）
    // 双击自己判：系统移动循环会把第二次按下也吃掉，webview 收不到原生 dblclick。
    //
    // 2026-12-05 #6：按下时先**不**进移动循环，等光标真的移动超过阈值再 drag_begin。
    // 否则最大化时单击标题栏也会走「先还原再拖」——用户只是点了一下，窗口就退出最大化。
    var DRAG_PX = 4;
    var lastDown = { t: 0, x: 0, y: 0 };
    var pendingDrag = null;
    bar.addEventListener("mousedown", function (e) {
      if (e.button !== 0) return;
      if (e.target.closest && e.target.closest("button")) return;
      e.preventDefault();
      var now = Date.now();
      if (now - lastDown.t < 400 &&
          Math.abs(e.screenX - lastDown.x) < 6 && Math.abs(e.screenY - lastDown.y) < 6) {
        lastDown.t = 0;
        pendingDrag = null;
        toggleMax();
        return;
      }
      lastDown = { t: now, x: e.screenX, y: e.screenY };
      pendingDrag = { x: e.screenX, y: e.screenY };
    });
    window.addEventListener("mousemove", function (e) {
      if (!pendingDrag) return;
      if (Math.abs(e.screenX - pendingDrag.x) < DRAG_PX &&
          Math.abs(e.screenY - pendingDrag.y) < DRAG_PX) return;
      var start = pendingDrag;
      pendingDrag = null;
      lastDown.t = 0;                 // 已经进入拖动，别把下一次点击误判成双击
      api().drag_begin(start.x, start.y);
    }, true);
    window.addEventListener("mouseup", function () { pendingDrag = null; }, true);
    window.addEventListener("blur", function () { pendingDrag = null; });

    // 首次同步一次真实状态（窗口可能是被最大化后重启的）
    try {
      api().is_max().then(function (m) {
        isMax = !!m;
        document.body.classList.toggle("shell-max", isMax);
      });
    } catch (err) { /* 老壳没有 is_max，忽略 */ }
    return true;
  }

  var n = 0;
  var t = setInterval(function () { if (boot() || ++n > 60) clearInterval(t); }, 100);
  document.addEventListener("DOMContentLoaded", boot);
})();
