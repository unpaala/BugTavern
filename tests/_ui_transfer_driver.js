// UI 实测驱动（headless Edge + CDP；由 tests/test_transfer_ui_e2e.py 调用）。
// 环境变量：EDGE / BT_URL / BT_CDP_PORT / BT_PROFILE。只输出结果 JSON 到 stdout。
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

    await click('.row[data-project="S"][data-id="#2"]');
    await waitFor(`!document.querySelector('#detail').hidden && document.querySelector('#detail h2') && document.querySelector('#detail h2').textContent.includes('UI 待转移卡')`);
    const before = await ev(`(()=>{
      const mv = document.querySelector('#detail .moves .mv-btn');
      return {button: !!mv, disabled: mv ? mv.disabled : null,
              hasComposer: !!document.querySelector('#cmtIn'),
              tlCount: document.querySelectorAll('#detail .tl .e[data-idx]').length};
    })()`);
    await click('#detail .moves .mv-btn');
    await waitFor(`!document.querySelector('#dialog').hidden && document.querySelector('#dlgList button[data-v="T"]')`);
    const pickText = await ev(`document.querySelector('#dlgTitle').textContent + '|' + document.querySelector('#dlgMsg').textContent`);
    await click('#dlgList button[data-v="T"]');
    await waitFor(`!document.querySelector('#dialog').hidden && document.querySelector('#dlgOk') && !document.querySelector('#dlgOk').hidden`);
    const confirmText = await ev(`document.querySelector('#dlgTitle').textContent + '|' + document.querySelector('#dlgMsg').textContent`);
    await click('#dlgOk');
    await waitFor(`typeof state !== 'undefined' && state.cur && state.cur.project === 'S' && state.cur.moved_to_project === 'T' && document.querySelector('.moved-banner.out')`, 20000);
    await sleep(250);
    const source = await ev(`(()=>{
      const d = state.cur;
      const b = document.querySelector('.moved-banner.out');
      return {movedTo: d.moved_to_project, movedToId: d.moved_to_id,
              banner: b ? b.innerText : '', hasComposer: !!document.querySelector('#cmtIn'),
              hasUpdateForm: !!document.querySelector('#upStatus') || !!document.querySelector('#detailTags') || !!document.querySelector('#cmtPick'),
              openBtn: !!document.querySelector('.moved-banner.out .mv-btn'),
              tlKinds: (d.events || []).map(e => e.kind),
              attUrls: [...document.querySelectorAll('#detail .att[data-img], #detail .att-file')].map(x => x.dataset.img || x.dataset.attUrl || '')};
    })()`);
    await click('.moved-banner.out .mv-btn');
    await waitFor(`typeof state !== 'undefined' && state.cur && state.cur.project === 'T' && state.cur.moved_from_project === 'S' && document.querySelector('.moved-banner.in')`, 20000);
    await sleep(300);
    const target = await ev(`(()=>{
      const d = state.cur;
      return {project: d.project, id: d.id, movedFrom: d.moved_from_project, movedFromId: d.moved_from_id,
              banner: document.querySelector('.moved-banner.in') ? document.querySelector('.moved-banner.in').innerText : '',
              hasComposer: !!document.querySelector('#cmtIn'), hasUpdateForm: !!document.querySelector('#upStatus'),
              originTags: [...document.querySelectorAll('#detail .origin-tag')].map(x => x.textContent.trim()),
              attUrls: [...document.querySelectorAll('#detail .att[data-img], #detail .att-file')].map(x => x.dataset.img || x.dataset.attUrl || ''),
              events: (d.events || []).map(e => ({kind: e.kind, origin: e.origin_project || '', oid: e.origin_item_id || ''})),
              detailText: document.querySelector('#detail').innerText};
    })()`);
    await ev('closeDetail()');
    await waitFor(`${q('.row[data-project="S"][data-id="#2"] .movedtag.out')} && ${q('.row[data-project="T"][data-id="#1"] .movedtag.in')}`);
    const rows = await ev(`(()=>{
      const so = document.querySelector('.row[data-project="S"][data-id="#2"] .movedtag.out');
      const ti = document.querySelector('.row[data-project="T"][data-id="#1"] .movedtag.in');
      return {out: so ? so.textContent : '', inn: ti ? ti.textContent : ''};
    })()`);
    process.stdout.write(JSON.stringify({before, pickText, confirmText, source, target, rows}));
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
