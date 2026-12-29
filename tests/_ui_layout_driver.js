// 真实 WebUI 回归驱动（headless Edge + CDP）。
// 环境变量：EDGE / BT_URL / BT_MODE=timeline|header / BT_CDP_PORT / BT_PROFILE。
// 只把测量结果 JSON 打到 stdout；不碰真实配置 / 台账。
const { spawn } = require('child_process');
const http = require('http');

const EDGE = process.env.EDGE;
const MODE = process.env.BT_MODE || 'timeline';
const PORT = Number(process.env.BT_CDP_PORT);
const APP_URL = process.env.BT_URL;
const PROFILE = process.env.BT_PROFILE;
const sleep = ms => new Promise(r => setTimeout(r, ms));

function getJson(url) {
  return new Promise((resolve, reject) => {
    http.get(url, res => {
      let b = '';
      res.on('data', d => b += d);
      res.on('end', () => { try { resolve(JSON.parse(b)); } catch (e) { reject(e); } });
    }).on('error', reject);
  });
}

(async () => {
  const edge = spawn(EDGE, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--disable-extensions', '--window-size=1400,900',
    `--remote-debugging-port=${PORT}`, `--user-data-dir=${PROFILE}`, 'about:blank',
  ], { stdio: 'ignore' });
  let ws;
  try {
    let pageTarget = null;
    for (let i = 0; i < 100; i++) {
      try {
        const list = await getJson(`http://127.0.0.1:${PORT}/json/list`);
        pageTarget = list.find(t => t.type === 'page');
        if (pageTarget) break;
      } catch (e) {}
      await sleep(200);
    }
    if (!pageTarget) throw new Error('Edge CDP endpoint not ready');
    ws = new WebSocket(pageTarget.webSocketDebuggerUrl);
    await new Promise((res, rej) => {
      ws.addEventListener('open', res, { once: true });
      ws.addEventListener('error', rej, { once: true });
    });
    let nextId = 0;
    const pending = new Map();
    ws.addEventListener('message', ev => {
      const m = JSON.parse(String(ev.data));
      if (m.id && pending.has(m.id)) {
        const p = pending.get(m.id); pending.delete(m.id);
        if (m.error) p.rej(new Error(JSON.stringify(m.error)));
        else p.res(m.result);
      }
    });
    const send = (method, params = {}) => new Promise((res, rej) => {
      const id = ++nextId; pending.set(id, { res, rej });
      ws.send(JSON.stringify({ id, method, params }));
    });
    const ev = async (expr, awaitPromise = false) => {
      const r = await send('Runtime.evaluate', { expression: expr, awaitPromise, returnByValue: true });
      if (r.exceptionDetails) throw new Error('JS exception: ' + JSON.stringify(r.exceptionDetails));
      return r.result ? r.result.value : undefined;
    };
    const waitFor = async (expr, timeout = 20000) => {
      const t0 = Date.now();
      while (Date.now() - t0 < timeout) {
        try { if (await ev(expr)) return; } catch (e) {}
        await sleep(120);
      }
      throw new Error('waitFor timeout: ' + expr);
    };
    const setViewport = async (width, height) => {
      await send('Emulation.setDeviceMetricsOverride', {
        width, height, deviceScaleFactor: 1, mobile: false,
      });
      await sleep(350);
    };

    await send('Page.enable');
    await send('Runtime.enable');
    await setViewport(1400, 900);
    await send('Page.navigate', { url: APP_URL });
    await waitFor(`document.readyState === 'complete' && location.origin === ${JSON.stringify(new URL(APP_URL).origin)}`);
    await sleep(500);
// 自动登录应直接进入台账；登录层仍开着时点第一位普通用户进入。
    const loginOpen = `!!document.querySelector('#loginScreen') && !document.querySelector('#loginScreen').hidden`;
    for (let i = 0; i < 60; i++) {
      if (await ev(`!!document.querySelector('#rows .row')`)) break;
      if (await ev(loginOpen)) {
        await ev(`(() => { const b = document.querySelector('.login-user'); if (b) b.click(); })()`);
        await sleep(120);
        await ev(`document.querySelector('#loginEnter').click()`);
      }
      await sleep(200);
    }
    await waitFor(`!!document.querySelector('#rows .row')`, 20000);
    await sleep(400);

    if (MODE === 'timeline') {
      await ev(`document.querySelector('#rows .row').click()`);
      await waitFor(`!!document.querySelector('#tlScroll')`);
      await sleep(600);
      const measure = async label => ev(`(() => {
        const sc = document.querySelector('#tlScroll');
        const cs = getComputedStyle(sc);
        const scR = sc.getBoundingClientRect();
        const innerL = scR.left + (parseFloat(cs.borderLeftWidth) || 0) + sc.clientLeft;
        const innerR = innerLeftRight();
        function innerLeftRight() {
          return scR.right - (parseFloat(cs.borderRightWidth) || 0)
            - (sc.offsetWidth - sc.clientWidth - (parseFloat(cs.borderLeftWidth) || 0)
               - (parseFloat(cs.borderRightWidth) || 0));
        }
        const texts = [...sc.querySelectorAll('.cmt-text')];
        const comments = [...sc.querySelectorAll('.e-comment')];
        const atts = [...sc.querySelectorAll('.att-file')];
        const bad = [];
        sc.querySelectorAll('*').forEach(el => {
          if (!(el instanceof HTMLElement)) return;
          const r = el.getBoundingClientRect();
          if (r.width > 0 && r.height > 0 && (r.right > innerR + 1 || r.left < innerL - 1)) {
            bad.push({ cls: String(el.className || el.tagName), left: r.left, right: r.right });
          }
        });
        sc.scrollLeft = sc.scrollWidth;
        const maxScrollLeft = sc.scrollLeft;
        sc.scrollLeft = 0;
        return {
          label: ${JSON.stringify(label)},
          viewport: { w: innerWidth, h: innerHeight },
          clientWidth: sc.clientWidth, scrollWidth: sc.scrollWidth,
          maxScrollLeft,
          tlRight: scR.right,
          textRects: texts.map(el => ({ left: el.getBoundingClientRect().left,
            right: el.getBoundingClientRect().right,
            overflowWrap: getComputedStyle(el).overflowWrap,
            whiteSpace: getComputedStyle(el).whiteSpace })),
          commentRects: comments.map(el => ({ left: el.getBoundingClientRect().left,
            right: el.getBoundingClientRect().right })),
          attRects: atts.map(el => ({ left: el.getBoundingClientRect().left,
            right: el.getBoundingClientRect().right, text: el.textContent })),
          bad: bad.slice(0, 10),
          fullText: texts.map(el => el.textContent).join('\\n'),
        };
      })()`);
      const out = { mode: 'timeline', views: [] };
      out.views.push(await measure('wide-1400x900'));
      await setViewport(900, 600);
      out.views.push(await measure('narrow-900x600'));
      await setViewport(560, 820);
      out.views.push(await measure('narrow-560x820'));
// 窄窗下再切到详情加宽（max-width:calc(100vw - 210px) = 350px）
      await ev(`document.querySelector('#dwide').click()`);
      await sleep(450);
      out.views.push(await measure('narrow-560x820-wide'));
      console.log(JSON.stringify(out));
    } else {
      const out = {};
      await setViewport(1400, 900);
      out.header = await ev(`(() => {
        const header = document.querySelector('header.top');
        const visible = el => !!(el && !el.hidden && el.getClientRects().length);
        const txt = sel => (document.querySelector(sel)?.innerText || '');
        return {
          hasSwitchUserBtnDom: !!document.querySelector('#switchUserBtn'),
          hasUserPillDom: !!document.querySelector('.userpill'),
          headerHasSwitchText: /切换|切換|switch/i.test(header?.innerText || ''),
          tabs: [...document.querySelectorAll('.tabs button')].map(b => b.innerText.trim()),
          hasSearch: !!document.querySelector('#q') && visible(document.querySelector('#q')),
          hasNewBtn: !!document.querySelector('#newBtn') && visible(document.querySelector('#newBtn')),
          hasSettingsBtn: !!document.querySelector('#settingsBtn') && visible(document.querySelector('#settingsBtn')),
          hasSwitchUserSetting: !!document.querySelector('#switchUserSetting'),
          hasLogoutUser: !!document.querySelector('#logoutUser'),
          switchSettingInSettings: !!(document.querySelector('#switchUserSetting')
            && document.querySelector('#settingsView')?.contains(document.querySelector('#switchUserSetting'))),
          hasLogoutInSettings: !!(document.querySelector('#logoutUser')
            && document.querySelector('#settingsView')?.contains(document.querySelector('#logoutUser'))),
        };
      })()`);

      await ev(`document.querySelector('#settingsBtn').click()`);
      await waitFor(`!document.querySelector('#settingsView').hidden`);
      await sleep(500);
      out.settings = await ev(`(() => {
        const b = document.querySelector('#switchUserSetting');
        return { visible: !!(b && b.getClientRects().length), text: b ? b.innerText : '',
                 currentInfo: document.querySelector('#currentUserInfo')?.innerText || '' };
      })()`);

// 设置里「切换用户」只打开选择层；取消保持原会话
      await ev(`document.querySelector('#switchUserSetting').click()`);
      await waitFor(`!!document.querySelector('#loginScreen') && !document.querySelector('#loginScreen').hidden`);
      await sleep(250);
      out.switchLayer = await ev(`(() => ({
        visible: !document.querySelector('#loginScreen').hidden,
        cancelVisible: !document.querySelector('#loginCancel').hidden,
        hint: document.querySelector('#loginHint')?.innerText || '',
        users: [...document.querySelectorAll('.login-user')].map(b => ({
          name: b.dataset.name, current: b.dataset.current === '1' })),
      }))()`);
      await ev(`document.querySelector('#loginCancel').click()`);
      await sleep(250);
      out.afterCancel = await ev(`(async () => ({
        loginHidden: document.querySelector('#loginScreen').hidden,
        statusUser: (await (await fetch('/api/auth/status')).json()).user,
      }))()`, true);

// 再从设置真正切换到另一位普通用户
      await ev(`document.querySelector('#switchUserSetting').click()`);
      await waitFor(`!!document.querySelector('#loginScreen') && !document.querySelector('#loginScreen').hidden`);
      await waitFor(`document.querySelectorAll('.login-user').length >= 2`);
      await ev(`(() => {
        const cur = document.querySelector('.login-user.current')?.dataset.name || '';
        const b = [...document.querySelectorAll('.login-user')].find(x => x.dataset.name !== cur);
        if (b) b.click();
      })()`);
      await sleep(150);
      await ev(`document.querySelector('#loginEnter').click()`);
      await waitFor(`document.querySelector('#loginScreen').hidden && !document.body.classList.contains('login-open')`, 15000);
      await waitFor(`!!document.querySelector('#rows .row')`, 15000);
      await sleep(400);
      await ev(`document.querySelector('#settingsBtn').click()`);
      await waitFor(`!document.querySelector('#settingsView').hidden`);
      await sleep(400);
      out.afterSwitch = await ev(`(async () => ({
        statusUser: (await (await fetch('/api/auth/status')).json()).user,
        currentInfo: document.querySelector('#currentUserInfo')?.innerText || '',
        hasSwitchUserBtnDom: !!document.querySelector('#switchUserBtn'),
        hasNewBtn: !!document.querySelector('#newBtn'),
      }))()`, true);
      console.log(JSON.stringify(out));
    }
  } finally {
    try { if (ws) ws.close(); } catch (e) {}
    try { edge.kill(); } catch (e) {}
  }
})().catch(e => { console.error(e && e.stack || String(e)); process.exit(1); });
