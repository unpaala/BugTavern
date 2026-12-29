// UI 驱动（headless Edge + CDP）：
// 旧描述 / 旧评论相对 #N 可点击导航 + XSS 文本安全 + 不可见目标/来源脱敏 + 三语键表。
// 环境变量：EDGE / BT_URL / BT_CDP_PORT / BT_PROFILE / BT_SHOT_TARGET（可选）。只输出结果 JSON。
const { spawn, spawnSync } = require('child_process');
const http = require('http');

const EDGE = process.env.EDGE;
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
    '--disable-extensions', '--hide-scrollbars', '--window-size=1400,900',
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
    const waitFor = async (expr, timeout = 15000) => {
      const t0 = Date.now();
      while (Date.now() - t0 < timeout) {
        try { if (await ev(expr)) return; } catch (e) {}
        await sleep(120);
      }
      throw new Error('waitFor timeout: ' + expr);
    };
    const q = sel => 'document.querySelector(' + JSON.stringify(sel) + ')';
    const click = sel => ev(q(sel) + '.click()');

    await send('Page.enable');
    await send('Runtime.enable');
    await send('Page.navigate', { url: APP_URL });
    await waitFor(`location.origin === ${JSON.stringify(new URL(APP_URL).origin)} && document.readyState === 'complete'`);
    await sleep(400);

    const loginStatus = await ev(`(async()=>{
      const r = await fetch('/api/auth/login', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name:'carol'})});
      return r.status;
    })()`, true);
    if (loginStatus !== 200) throw new Error('login status=' + loginStatus);
    await send('Page.reload');
    await waitFor(`${q('.row[data-project="S"][data-id="#2"]')} && typeof openDetail === 'function'`);
    await sleep(300);

// 走真实入口：打开 S#2 → 转移… → 选 Target → 确认
    await click('.row[data-project="S"][data-id="#2"]');
    await waitFor(`!document.querySelector('#detail').hidden && document.querySelector('#detail h2') && document.querySelector('#detail h2').textContent.includes('引用转移卡')`);
    await click('#detail .moves .mv-btn');
    await waitFor(`!document.querySelector('#dialog').hidden && document.querySelector('#dlgList button[data-v="T"]')`);
    await click('#dlgList button[data-v="T"]');
    await waitFor(`!document.querySelector('#dialog').hidden && document.querySelector('#dlgOk') && !document.querySelector('#dlgOk').hidden`);
    await click('#dlgOk');
    await waitFor(`typeof state !== 'undefined' && state.cur && state.cur.project === 'S' && state.cur.moved_to_project === 'T' && document.querySelector('.moved-banner.out')`, 20000);
    await sleep(200);
    await click('.moved-banner.out .mv-btn');
    await waitFor(`state.cur && state.cur.project === 'T' && state.cur.id === '#1' && document.querySelector('.moved-banner.in')`, 20000);
    await sleep(300);

    const visible = await ev(`(()=>{
      const links = [...document.querySelectorAll('#detail a.ref-link')].map(a => ({
        text: a.textContent, project: a.getAttribute('data-ref-project'),
        id: a.getAttribute('data-ref-id'), href: a.getAttribute('href')}));
      const description = document.querySelector('#detail .field .v');
      const comment = [...document.querySelectorAll('#detail .cmt-text')]
        .find(entry => entry.textContent.includes('旧评论'));
      return {
        project: state.cur.project, id: state.cur.id,
        banner: document.querySelector('.moved-banner.in')?.innerText || '',
        links,
        descAnchor: !!document.querySelector('#detail .field .v a.ref-link'),
        commentAnchor: !!document.querySelector('#detail .cmt-text a.ref-link'),
        descriptionText: description?.textContent || '',
        commentText: comment?.textContent || '',
        hasDescriptionMarkerElement: !!document.querySelector('#detail bt-history-description'),
        hasCommentMarkerElement: !!document.querySelector('#detail bt-history-comment')
      };
    })()`);
    if (process.env.BT_SHOT_TARGET) {
      const shot = await send('Page.captureScreenshot', {format: 'png'});
      require('fs').writeFileSync(process.env.BT_SHOT_TARGET, Buffer.from(shot.data, 'base64'));
    }

// 点旧描述里的 #1 → 应导航到来源仓库 S#1（服务端正常鉴权）
    await ev(`document.querySelector('#detail .field .v a.ref-link').click()`);
    await waitFor(`state.cur && state.cur.project === 'S' && state.cur.id === '#1' && document.querySelector('#detail h2')?.textContent.includes('被引用源卡')`, 15000);
    const afterDescClick = await ev(`({project: state.cur.project, id: state.cur.id,
      title: document.querySelector('#detail h2')?.innerText || ''})`);

// 打开 T#1 再点旧评论里的 #1 → 也应导航到 S#1
    await ev(`openDetail('#1', 'T')`, true);
    await waitFor(`state.cur && state.cur.project === 'T' && state.cur.id === '#1' && document.querySelector('#detail .cmt-text a.ref-link[data-ref-project="S"]')`, 15000);
    await sleep(150);
    await ev(`document.querySelector('#detail .cmt-text a.ref-link[data-ref-project="S"]').click()`);
    await waitFor(`state.cur && state.cur.project === 'S' && state.cur.id === '#1' && document.querySelector('#detail h2')?.textContent.includes('被引用源卡')`, 15000);
    const afterCommentClick = await ev(`({project: state.cur.project, id: state.cur.id,
      title: document.querySelector('#detail h2')?.innerText || ''})`);

// carol 退出目标仓 T（仍是 S 成员）：源卡详情/列表不能泄漏 Target/T#1，且无打开目标按钮
    const leaveStatus = await ev(`(async()=>{
      const r = await fetch('/api/member/leave', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({project:'T'})});
      return r.status;
    })()`, true);
    if (leaveStatus !== 200) throw new Error('leave status=' + leaveStatus);
    await send('Page.reload');
    await waitFor(q('.row[data-project="S"][data-id="#2"]'));
    await sleep(250);
    const hiddenRowOut = await ev(`(()=>{
      const el = document.querySelector('.row[data-project="S"][data-id="#2"] .movedtag.out');
      return el ? el.textContent : '';
    })()`);
    await click('.row[data-project="S"][data-id="#2"]');
    await waitFor(`state.cur && state.cur.project === 'S' && state.cur.id === '#2' && document.querySelector('.moved-banner.out.hidden')`, 15000);
    await sleep(200);
    const hiddenSource = await ev(`(()=>{
      const b = document.querySelector('.moved-banner.out.hidden');
      const body = document.querySelector('#detail').innerText;
      return {project: state.cur.project, id: state.cur.id,
        movedTo: state.cur.moved_to_project || '', banner: b ? b.innerText : '',
        openBtn: !!document.querySelector('.moved-banner.out .mv-btn'),
        rowOut: ${JSON.stringify(hiddenRowOut)},
        hasTargetMeta: /Target|T#1/.test(body)};
    })()`);

// 切到只有 T 权限的 frank：目标详情不能泄漏 Source/S#1；旧引用不是可点锚点
    const switchStatus = await ev(`(async()=>{
      const r = await fetch('/api/auth/switch', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name:'frank'})});
      return r.status;
    })()`, true);
    if (switchStatus !== 200) throw new Error('switch status=' + switchStatus);
    await send('Page.reload');
    await waitFor(q('.row[data-project="T"][data-id="#1"]'));
    await sleep(250);
    const hiddenRowIn = await ev(`(()=>{
      const el = document.querySelector('.row[data-project="T"][data-id="#1"] .movedtag.in');
      return el ? el.textContent : '';
    })()`);
    await click('.row[data-project="T"][data-id="#1"]');
    await waitFor(`state.cur && state.cur.project === 'T' && state.cur.id === '#1' && document.querySelector('.moved-banner.in.hidden')`, 15000);
    await sleep(250);
    const hiddenTarget = await ev(`(()=>{
      const b = document.querySelector('.moved-banner.in.hidden');
      const body = document.querySelector('#detail').innerText;
      const origins = [...document.querySelectorAll('#detail .origin-tag')].map(x => x.textContent.trim());
      const links = [...document.querySelectorAll('#detail a.ref-link')].map(a => ({
        project: a.getAttribute('data-ref-project'), id: a.getAttribute('data-ref-id')}));
      return {project: state.cur.project, id: state.cur.id,
        movedFrom: state.cur.moved_from_project || '', banner: b ? b.innerText : '',
        origins, links, rowIn: ${JSON.stringify(hiddenRowIn)},
        hasSourceMeta: /Source|S#1/.test(body)};
    })()`);
    const forbidden = await ev(`fetch('/api/item?project=S&id=%231').then(r => r.status)`, true);
    const locales = await ev(`(()=>{
      const out = {};
      for (const loc of ['zh-CN', 'zh-TW', 'en']) {
        BTI18N.setLocale(loc);
        out[loc] = {outHidden: T('transfer.movedOutHidden'),
                    inHidden: T('transfer.movedInHidden'),
                    originHidden: T('transfer.originHidden'),
                    refJump: T('ref.jump', {ref: 'S#1'})};
      }
      BTI18N.setLocale(state.locale || 'zh-CN');
      return out;
    })()`);

    process.stdout.write(JSON.stringify({
      visible, afterDescClick, afterCommentClick, hiddenSource, hiddenTarget,
      forbidden, locales
    }));
  } finally {
    try { if (ws) ws.close(); } catch (e) {}
    try {
      if (process.platform === 'win32' && edge.pid) {
        spawnSync('taskkill', ['/PID', String(edge.pid), '/T', '/F'], { stdio: 'ignore' });
      } else {
        edge.kill('SIGKILL');
      }
    } catch (e) {}
    await sleep(300);
  }
})().catch(e => { console.error(String(e.stack || e)); process.exit(1); });
