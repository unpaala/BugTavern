// 真实 WebUI 回归驱动（headless Edge + CDP）。
// 环境变量：EDGE / BT_URL / BT_CDP_PORT / BT_PROFILE，
// 可选 BT_SHOT_DIR / BT_SHOT_PREFIX 保存各视口截图。
// 只把测量结果 JSON 打到 stdout；不碰真实配置 / 台账。
const { spawn } = require('child_process');
const http = require('http');
const fs = require('fs');
const path = require('path');

const EDGE = process.env.EDGE;
const PORT = Number(process.env.BT_CDP_PORT);
const APP_URL = process.env.BT_URL;
const PROFILE = process.env.BT_PROFILE;
const SHOT_DIR = process.env.BT_SHOT_DIR || '';
const SHOT_PREFIX = process.env.BT_SHOT_PREFIX || 'shot';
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
      await sleep(400);
    };
    const shot = async label => {
      if (!SHOT_DIR) return null;
      fs.mkdirSync(SHOT_DIR, { recursive: true });
      const r = await send('Page.captureScreenshot', { format: 'png' });
      const p = path.join(SHOT_DIR, `${SHOT_PREFIX}-${label}.png`);
      fs.writeFileSync(p, Buffer.from(r.data, 'base64'));
      return p;
    };
    const setWide = async want => {
      const cur = await ev(`document.querySelector('#detail').classList.contains('wide')`);
      if (!!cur === !!want) return;
      await ev(`document.querySelector('#dwide').click()`);
      await sleep(550);                 // 加宽 / 还原动画 220ms，留足收尾时间
    };

    await send('Page.enable');
    await send('Runtime.enable');
    await setViewport(1400, 900);
    await send('Page.navigate', { url: APP_URL });
    await waitFor(`document.readyState === 'complete' && location.origin === ${JSON.stringify(new URL(APP_URL).origin)}`);
    await sleep(500);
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

    await ev(`document.querySelector('#rows .row').click()`);
    await waitFor(`!!document.querySelector('#tlScroll .att-img')`, 20000);
    await waitFor(`(() => {
      const im = document.querySelector('#tlScroll .att-img');
      return !!(im && im.complete && im.naturalWidth > 0);
    })()`, 20000);
    await sleep(500);

    const measure = async label => ev(`(() => {
      const detail = document.querySelector('#detail');
      const sc = document.querySelector('#tlScroll');
      const cs = getComputedStyle(sc);
      const scR = sc.getBoundingClientRect();
      const borderL = parseFloat(cs.borderLeftWidth) || 0;
      const borderR = parseFloat(cs.borderRightWidth) || 0;
      const innerL = scR.left + borderL + sc.clientLeft;
      const innerR = scR.left + borderL + sc.clientWidth;
      const img = sc.querySelector('.att-img');
      const att = sc.querySelector('.att');
      const wrap = sc.querySelector('.att-wrap');
      const ec = sc.querySelector('.e-comment');
      const cmt = sc.querySelector('.cmt-text');
      const r = el => {
        const b = el.getBoundingClientRect();
        return { left: b.left, top: b.top, right: b.right, bottom: b.bottom,
                 width: b.width, height: b.height };
      };
      const bad = [];
      sc.querySelectorAll('*').forEach(el => {
        if (!(el instanceof HTMLElement)) return;
        const b = el.getBoundingClientRect();
        if (b.width > 0 && b.height > 0 && (b.right > innerR + 1 || b.left < innerL - 1)) {
          bad.push({ cls: String(el.className || el.tagName), left: b.left, right: b.right,
                     width: b.width });
        }
      });
      sc.scrollLeft = sc.scrollWidth;
      const maxScrollLeft = sc.scrollLeft;
      sc.scrollLeft = 0;
      const csOf = el => {
        const c = getComputedStyle(el);
        return { overflowX: c.overflowX, overflowY: c.overflowY, objectFit: c.objectFit,
                 maxWidth: c.maxWidth, maxHeight: c.maxHeight };
      };
      const docEl = document.documentElement;
      const docBad = [];
      document.body.querySelectorAll('*').forEach(el => {
        if (!(el instanceof HTMLElement)) return;
        const b = el.getBoundingClientRect();
        if (b.width > 0 && b.height > 0 && (b.right > docEl.clientWidth + 1 || b.left < -1)) {
          docBad.push({ cls: String(el.className || el.tagName).slice(0, 60),
                        id: el.id || '', left: b.left, right: b.right, width: b.width });
        }
      });
      return {
        label: ${JSON.stringify(label)},
        viewport: { w: innerWidth, h: innerHeight },
        detail: Object.assign(r(detail), { wide: detail.classList.contains('wide'),
          scrollWidth: detail.scrollWidth, clientWidth: detail.clientWidth }),
        tl: { left: innerL, right: innerR, clientWidth: sc.clientWidth,
              scrollWidth: sc.scrollWidth, maxScrollLeft,
              rect: r(sc), style: csOf(sc) },
        wrap: Object.assign(r(wrap), { style: csOf(wrap) }),
        comment: r(ec),
        img: Object.assign(r(img), { naturalWidth: img.naturalWidth,
          naturalHeight: img.naturalHeight, complete: img.complete, style: csOf(img) }),
        att: Object.assign(r(att), { style: csOf(att) }),
        cmt: Object.assign(r(cmt), { text: cmt.textContent,
          overflowWrap: getComputedStyle(cmt).overflowWrap,
          whiteSpace: getComputedStyle(cmt).whiteSpace }),
        bad: bad.slice(0, 20),
        doc: { clientWidth: docEl.clientWidth, scrollWidth: docEl.scrollWidth,
               bodyScrollWidth: document.body.scrollWidth,
               bodyClientWidth: document.body.clientWidth,
               wrapScrollWidth: document.querySelector('.wrap')?.scrollWidth,
               wrapClientWidth: document.querySelector('.wrap')?.clientWidth },
        docBad: docBad.slice(0, 12),
      };
    })()`);

    const clickThumb = async label => {
      const before = await ev(`(() => {
        const a = document.querySelector('#tlScroll .att');
        return { url: a.dataset.img, name: a.dataset.name, viewerHidden: document.querySelector('#viewer').hidden };
      })()`);
      await ev(`document.querySelector('#tlScroll .att').click()`);
      await waitFor(`!document.querySelector('#viewer').hidden && (() => {
        const im = document.querySelector('#vimg');
        return !!(im && im.complete && im.naturalWidth > 0);
      })()`, 10000);
      await sleep(150);
      const open = await ev(`(() => {
        const im = document.querySelector('#vimg');
        const b = im.getBoundingClientRect();
        return { hidden: document.querySelector('#viewer').hidden,
                 src: im.getAttribute('src'), naturalWidth: im.naturalWidth,
                 rect: { left: b.left, top: b.top, right: b.right, bottom: b.bottom } };
      })()`);
      const viewerShot = label.includes('390x760-wide') ? await shot(label + '-viewer') : null;
      await ev(`document.querySelector('#vclose').click()`);
      await sleep(180);
      const closed = await ev(`document.querySelector('#viewer').hidden`);
      return { before, open, closed, viewerShot };
    };

    const out = { mode: 'thumb', views: [], shots: [] };
    const views = [
      { label: 'desktop-1400x900', w: 1400, h: 900, wide: false },
      { label: 'desktop-1400x900-wide', w: 1400, h: 900, wide: true },
      { label: 'mid-900x600', w: 900, h: 600, wide: false },
      { label: 'mid-480x760', w: 480, h: 760, wide: false },
      { label: 'mid-480x760-wide', w: 480, h: 760, wide: true },
      { label: 'narrow-390x760', w: 390, h: 760, wide: false },
      { label: 'narrow-390x760-wide', w: 390, h: 760, wide: true },
    ];
    for (const v of views) {
      await setViewport(v.w, v.h);
      await setWide(v.wide);
      await sleep(120);
      const m = await measure(v.label);
      m.shot = await shot(v.label);
      m.click = await clickThumb(v.label);
      if (m.shot) out.shots.push(m.shot);
      if (m.click.viewerShot) out.shots.push(m.click.viewerShot);
      out.views.push(m);
    }
    console.log(JSON.stringify(out));
  } finally {
    try { if (ws) ws.close(); } catch (e) {}
    try { edge.kill(); } catch (e) {}
  }
})().catch(e => { console.error(e && e.stack || String(e)); process.exit(1); });
