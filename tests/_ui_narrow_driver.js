// 真实 WebUI 回归驱动（headless Edge + CDP）。
// 环境变量：EDGE / BT_URL / BT_CDP_PORT / BT_PROFILE，
// 可选 BT_SHOT_DIR / BT_SHOT_PREFIX 保存关键视口截图。
// 只把测量结果 JSON 打到 stdout；隔离临时数据，不碰真实配置 / 台账。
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
        await sleep(100);
      }
      throw new Error('waitFor timeout: ' + expr);
    };
    const setViewport = async (width, height) => {
      await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false });
      await sleep(300);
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
      const cur = await ev(`document.querySelector('#detail')?.classList.contains('wide')`);
      if (!!cur === !!want) return;
      await ev(`document.querySelector('#dwide').click()`);
      await sleep(600);
    };
    const waitRows = async () => {
      await waitFor(`!!document.querySelector('#rows .row')`, 20000);
      await sleep(350);
    };
    const waitBoardIdle = async () => {
      await sleep(150);
      await waitFor(`!document.querySelector('#empty') || true`);
    };
    const setLocale = async loc => {
      const cur = await ev(`document.documentElement.lang`);
      if (cur === loc) return false;
      await ev(`(async () => {
        const r = await fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({locale: ${JSON.stringify(loc)}})});
        return r.status;
      })()`, true);
      await send('Page.reload', { ignoreCache: true });
      await waitFor(`document.readyState === 'complete'`);
      await sleep(450);
      for (let i = 0; i < 50; i++) {
        if (await ev(`!!document.querySelector('#rows .row') && document.documentElement.lang === ${JSON.stringify(loc)}`)) break;
        await sleep(200);
      }
      await waitRows();
      return true;
    };
    const resetToBoard = async () => {
      const dOpen = await ev(`!!document.querySelector('#detail') && !document.querySelector('#detail').hidden`);
      if (dOpen) {
        await ev(`document.querySelector('#detail .x')?.click()`);
        await sleep(300);
      }
      const inSettings = await ev(`!document.querySelector('#settingsView').hidden`);
      if (inSettings) {
        await ev(`document.querySelector('.tabs button[data-view="board"]').click()`);
        await sleep(300);
      }
// 回全部仓库 / 全部状态 / 清空搜索
      await ev(`(() => {
        const allP = document.querySelector('#projects .it[data-p=""]');
        if (allP && !allP.classList.contains('on')) allP.click();
        const allS = document.querySelector('#statuses .it[data-s=""]');
        if (allS && !allS.classList.contains('on')) allS.click();
        const q = document.querySelector('#q');
        if (q && q.value) { q.value = ''; q.dispatchEvent(new Event('input', {bubbles:true})); }
      })()`);
      await sleep(500);
      await waitRows();
    };

    const measure = async label => ev(`(() => {
      const vw = innerWidth, vh = innerHeight;
      const R = el => { if (!el) return null; const b = el.getBoundingClientRect();
        return { left: +b.left.toFixed(1), right: +b.right.toFixed(1), top: +b.top.toFixed(1),
                 bottom: +b.bottom.toFixed(1), width: +b.width.toFixed(1), height: +b.height.toFixed(1) }; };
      const visible = el => !!(el && el.getClientRects().length && getComputedStyle(el).display !== 'none'
        && getComputedStyle(el).visibility !== 'hidden');
      const box = sel => { const el = document.querySelector(sel); if (!el) return null;
        return Object.assign(R(el), { clientWidth: el.clientWidth, scrollWidth: el.scrollWidth,
          scrollLeft: el.scrollLeft, cw: el.clientWidth, sw: el.scrollWidth,
          overflowX: getComputedStyle(el).overflowX, overflowY: getComputedStyle(el).overflowY,
          hidden: !!el.hidden, display: getComputedStyle(el).display }); };
      const docEl = document.documentElement;
      window.scrollTo(99999, 0);
      const maxScrollX = scrollX;
      window.scrollTo(0, 0);
      const header = document.querySelector('header.top');
      const topKids = header ? [...header.children].map(el => Object.assign(R(el), {
        cls: String(el.className || el.tagName), text: (el.innerText || '').slice(0, 16),
        sw: el.scrollWidth, cw: el.clientWidth, display: getComputedStyle(el).display })) : [];
      const topBad = [];
      if (header) {
        const tr = header.getBoundingClientRect();
        header.querySelectorAll('*').forEach(el => {
          if (!(el instanceof HTMLElement) || !visible(el)) return;
          const b = el.getBoundingClientRect();
          if (b.width > 0 && b.height > 0 && (b.right > tr.right + 1 || b.left < tr.left - 1)) {
            topBad.push({ cls: String(el.className || el.tagName).slice(0, 36), id: el.id || '',
              left: +b.left.toFixed(1), right: +b.right.toFixed(1) });
          }
        });
      }
      const side = document.querySelector('.side');
      const sideR = side ? side.getBoundingClientRect() : null;
      const sideBad = [];
      if (side) {
        side.querySelectorAll('*').forEach(el => {
          if (!(el instanceof HTMLElement) || !visible(el)) return;
          const b = el.getBoundingClientRect();
          if (b.width > 0 && b.height > 0 && (b.right > sideR.right + 1 || b.left < sideR.left - 1)) {
            sideBad.push({ cls: String(el.className || el.tagName).slice(0, 36),
              left: +b.left.toFixed(1), right: +b.right.toFixed(1) });
          }
        });
      }
      let sideMaxSL = 0;
      if (side) { side.scrollLeft = 99999; sideMaxSL = side.scrollLeft; side.scrollLeft = 0; }
      const activeContent = [...document.querySelectorAll('.content')].find(el => visible(el));
      let contentMaxSL = 0;
      let contentV = null;
      if (activeContent) {
        activeContent.scrollLeft = 99999; contentMaxSL = activeContent.scrollLeft; activeContent.scrollLeft = 0;
        contentV = { cw: activeContent.clientWidth, ch: activeContent.clientHeight,
          sh: activeContent.scrollHeight, canScroll: activeContent.scrollHeight > activeContent.clientHeight + 2 };
      }
      const rowsBox = document.querySelector('#rows');
      const colhead = document.querySelector('#boardView .colhead');
      const rowEls = [...document.querySelectorAll('#rows .row')];
      const kidBad = [], tagBad = [], tagChecks = [];
      const titleLong = [];
      let multiLine = 0;
      rowEls.forEach((row, idx) => {
        const rr = row.getBoundingClientRect();
        [...row.children].forEach(ch => {
          if (!(ch instanceof HTMLElement)) return;
          const b = ch.getBoundingClientRect();
          if (b.width > 0 && b.height > 0 && (b.right > rr.right + 1 || b.left < rr.left - 1)) {
            kidBad.push({ i: idx, cls: String(ch.className || ch.tagName), left: +b.left.toFixed(1),
              right: +b.right.toFixed(1), rowRight: +rr.right.toFixed(1) });
          }
        });
        const title = row.querySelector('.title');
        if (title) {
          const ts = getComputedStyle(title);
          const tr = title.getBoundingClientRect();
          const lh = parseFloat(ts.lineHeight) || 18;
          const text = title.textContent || '';
          if (tr.height > lh * 1.6) multiLine++;
          if (text.length > 20) {
            titleLong.push({ i: idx, len: text.length, text: text.slice(0, 18),
              whiteSpace: ts.whiteSpace, overflow: ts.overflow, overflowWrap: ts.overflowWrap,
              display: ts.display, height: +tr.height.toFixed(1), lineHeight: +lh.toFixed(1),
              lines: Math.round(tr.height / lh), sw: title.scrollWidth, cw: title.clientWidth,
              left: +tr.left.toFixed(1), right: +tr.right.toFixed(1), rowRight: +rr.right.toFixed(1) });
          }
        }
        row.querySelectorAll('.tags .tag').forEach(t => {
          const b = t.getBoundingClientRect();
          const cs = getComputedStyle(t);
          const text = t.textContent || '';
          const bad = b.right > rr.right + 1 || b.left < rr.left - 1 || t.scrollWidth > t.clientWidth + 2;
          const rec = { i: idx, text, left: +b.left.toFixed(1), right: +b.right.toFixed(1),
            rowRight: +rr.right.toFixed(1), width: +b.width.toFixed(1), height: +b.height.toFixed(1),
            sw: t.scrollWidth, cw: t.clientWidth, whiteSpace: cs.whiteSpace, overflow: cs.overflow,
            bad };
          if (bad) tagBad.push(rec);
          if (bad || text.length >= 15) tagChecks.push(rec);
        });
      });
      const bad = [];
      const clippedByAncestor = el => {
        let p = el.parentElement;
        while (p && p !== document.body) {
          const st = getComputedStyle(p);
          if (['hidden', 'clip', 'auto', 'scroll'].includes(st.overflowX)) return true;
          p = p.parentElement;
        }
        return false;
      };
      document.body.querySelectorAll('*').forEach(el => {
        if (!(el instanceof HTMLElement) || el.id === 'detailPrewarm') return;
        if (el.closest('[hidden]')) return;
        if (!visible(el)) return;
        const b = el.getBoundingClientRect();
        if (b.width > 0 && b.height > 0 && (b.right > vw + 1 || b.left < -1) && !clippedByAncestor(el)) {
          bad.push({ cls: String(el.className || el.tagName).slice(0, 40), id: el.id || '',
            text: (el.innerText || '').slice(0, 14), left: +b.left.toFixed(1), right: +b.right.toFixed(1) });
        }
      });
      const tagbar = document.querySelector('#tagSection');
      const tagItems = tagbar && !tagbar.hidden ? [...tagbar.querySelectorAll('.tagbar-items .it')].map(el => {
        const b = el.getBoundingClientRect();
        const cs = getComputedStyle(el);
        return { text: (el.innerText || '').replace(/\\s+/g, ' ').trim(), left: +b.left.toFixed(1),
          right: +b.right.toFixed(1), width: +b.width.toFixed(1), height: +b.height.toFixed(1),
          sw: el.scrollWidth, cw: el.clientWidth, whiteSpace: cs.whiteSpace };
      }) : [];
      const foot = document.querySelector('#foot');
      const settingsBtn = document.querySelector('#settingsBtn');
      const r0 = rowEls[0];
      const row0Style = r0 ? getComputedStyle(r0) : null;
      const title0 = r0 ? r0.querySelector('.title') : null;
      return {
        label: ${JSON.stringify(label)}, vp: { w: vw, h: vh },
        doc: { cw: docEl.clientWidth, sw: docEl.scrollWidth, maxScrollX,
               ch: docEl.clientHeight, sh: docEl.scrollHeight,
               bodyCW: document.body.clientWidth, bodySW: document.body.scrollWidth,
               bodySH: document.body.scrollHeight },
        top: header ? Object.assign({}, box('header.top'), { kids: topKids, bad: topBad,
          brand: R(document.querySelector('header.top .brand')),
          tabs: R(document.querySelector('header.top .tabs')),
          q: R(document.querySelector('#q')), newBtn: R(document.querySelector('#newBtn')),
          qClearHidden: document.querySelector('#qClear')?.hidden,
          newText: document.querySelector('#newBtn')?.innerText || '' }) : null,
        side: side ? Object.assign({}, box('.side'), { maxSL: sideMaxSL, bad: sideBad,
          settingsBtn: R(settingsBtn), addProj: R(document.querySelector('#addProj')),
          projectCount: document.querySelectorAll('#projects .it').length,
          statusCount: document.querySelectorAll('#statuses .it').length,
          projectText: [...document.querySelectorAll('#projects .it')].map(x => (x.innerText || '').trim().slice(0, 20)),
          statusText: [...document.querySelectorAll('#statuses .it')].map(x => (x.innerText || '').trim().slice(0, 24)) }) : null,
        wrap: box('.wrap'),
        content: activeContent ? Object.assign({}, box('.content:not([hidden])'),
          { maxSL: contentMaxSL, v: contentV,
            cls: activeContent.id }) : null,
        filterbar: box('#filterbar'),
        tagbar: tagbar ? Object.assign({}, box('#tagSection'), { items: tagItems }) : null,
        colhead: colhead ? Object.assign({}, box('#boardView .colhead')) : null,
        rows: rowsBox ? Object.assign({}, box('#rows'), { count: rowEls.length,
          kidBad: kidBad.slice(0, 12), tagBad: tagBad.slice(0, 12), tagChecks: tagChecks.slice(0, 12),
          titleLong: titleLong.slice(0, 8), multiLine,
          row0: R(r0), row0Cols: row0Style ? row0Style.gridTemplateColumns : null,
          title0WhiteSpace: title0 ? getComputedStyle(title0).whiteSpace : null,
          title0Overflow: title0 ? getComputedStyle(title0).overflow : null,
          titles: rowEls.map(r => (r.querySelector('.title')?.textContent || '').slice(0, 130))
        }) : null,
        foot: foot ? Object.assign({}, box('#foot'), { rect: R(foot) }) : null,
        settingsBtn: R(settingsBtn),
        detail: box('#detail'),
        settings: box('#settingsView'),
        bad: bad.slice(0, 20),
      };
    })()`);

    const measureDetail = async label => ev(`(() => {
      const vw = innerWidth;
      const d = document.querySelector('#detail');
      const dr = d.getBoundingClientRect();
      const R = el => { const b = el.getBoundingClientRect();
        return { left: +b.left.toFixed(1), right: +b.right.toFixed(1), top: +b.top.toFixed(1),
                 bottom: +b.bottom.toFixed(1), width: +b.width.toFixed(1), height: +b.height.toFixed(1) }; };
      const visible = el => !!(el && el.getClientRects().length && getComputedStyle(el).display !== 'none'
        && getComputedStyle(el).visibility !== 'hidden');
      const bad = [];
      d.querySelectorAll('*').forEach(el => {
        if (!(el instanceof HTMLElement) || !visible(el)) return;
        const b = el.getBoundingClientRect();
        if (b.width > 0 && b.height > 0 && (b.right > dr.right + 1 || b.left < dr.left - 1)) {
          bad.push({ cls: String(el.className || el.tagName).slice(0, 40), id: el.id || '',
            text: (el.innerText || '').slice(0, 14), left: +b.left.toFixed(1), right: +b.right.toFixed(1),
            sw: el.scrollWidth, cw: el.clientWidth });
        }
      });
      const scrollerBad = [];
      d.querySelectorAll('.cb,.tlscroll,.upgrid,.dhead,.dmeta,.dmore,.dcontent').forEach(el => {
        if (!(el instanceof HTMLElement) || !visible(el)) return;
        if (el.scrollWidth > el.clientWidth + 1) {
          scrollerBad.push({ cls: String(el.className || el.tagName), cw: el.clientWidth,
            sw: el.scrollWidth, id: el.id || '' });
        }
      });
      const tl = d.querySelector('#tlScroll');
      let tlInfo = null;
      if (tl) {
        const cs = getComputedStyle(tl);
        const r = tl.getBoundingClientRect();
        tl.scrollLeft = 99999; const maxSL = tl.scrollLeft; tl.scrollLeft = 0;
        const innerL = r.left + (parseFloat(cs.borderLeftWidth) || 0) + tl.clientLeft;
        const innerR = r.left + (parseFloat(cs.borderLeftWidth) || 0) + tl.clientWidth;
        const tlBad = [];
        tl.querySelectorAll('*').forEach(el => {
          if (!(el instanceof HTMLElement) || !visible(el)) return;
          const b = el.getBoundingClientRect();
          if (b.width > 0 && b.height > 0 && (b.right > innerR + 1 || b.left < innerL - 1)) {
            tlBad.push({ cls: String(el.className || el.tagName).slice(0, 36),
              left: +b.left.toFixed(1), right: +b.right.toFixed(1) });
          }
        });
        const cmt = tl.querySelector('.cmt-text');
        tlInfo = { cw: tl.clientWidth, sw: tl.scrollWidth, maxSL, bad: tlBad.slice(0, 8),
          cmtWrap: cmt ? getComputedStyle(cmt).overflowWrap : null,
          cmtText: cmt ? cmt.textContent.slice(0, 60) : null };
      }
      const cards = [...d.querySelectorAll('.card')].map(c => {
        const cb = c.querySelector('.cb');
        const ug = c.querySelector('.upgrid');
        return { sec: c.dataset.sec || '', cw: c.clientWidth, sw: c.scrollWidth,
          cbCw: cb ? cb.clientWidth : null, cbSw: cb ? cb.scrollWidth : null,
          gridCw: ug ? ug.clientWidth : null, gridSw: ug ? ug.scrollWidth : null,
          collapsed: c.classList.contains('collapsed') };
      });
      const dwide = d.querySelector('#dwide');
      const dmore = d.querySelector('#dmoreBtn');
      const upd = d.querySelector('.dmeta .dm.upd');
      const due = d.querySelector('#detail .dueph');
      const cb = d.querySelector('#detail .card[data-sec="update"] .cb');
      return {
        label: ${JSON.stringify(label)}, vp: { w: vw, h: innerHeight },
        detail: Object.assign(R(d), { cw: d.clientWidth, sw: d.scrollWidth,
          wide: d.classList.contains('wide'), hidden: d.hidden }),
        dwide: R(dwide), dmore: R(dmore), upd: upd ? R(upd) : null,
        due: due ? Object.assign(R(due), { cbRight: cb ? R(cb).right : null,
          visible: visible(due), sw: due.scrollWidth, cw: due.clientWidth }) : null,
        cards, tl: tlInfo, bad: bad.slice(0, 20), scrollerBad: scrollerBad.slice(0, 12),
        dmeta: d.querySelector('.dmeta') ? Object.assign(R(d.querySelector('.dmeta')),
          { wrap: getComputedStyle(d.querySelector('.dmeta')).flexWrap }) : null,
        doc: { cw: document.documentElement.clientWidth, sw: document.documentElement.scrollWidth,
               ch: document.documentElement.clientHeight, sh: document.documentElement.scrollHeight },
        title: d.querySelector('.dhead h2') ? R(d.querySelector('.dhead h2')) : null,
      };
    })()`);

    const measureSettings = async label => ev(`(() => {
      const vw = innerWidth;
      const sv = document.querySelector('#settingsView');
      const sr = sv.getBoundingClientRect();
      const R = el => { const b = el.getBoundingClientRect();
        return { left: +b.left.toFixed(1), right: +b.right.toFixed(1), top: +b.top.toFixed(1),
                 bottom: +b.bottom.toFixed(1), width: +b.width.toFixed(1), height: +b.height.toFixed(1) }; };
      const visible = el => !!(el && el.getClientRects().length && getComputedStyle(el).display !== 'none'
        && getComputedStyle(el).visibility !== 'hidden' && !el.closest('[hidden]'));
      const bad = [];
      const innerRight = sr.left + sv.clientWidth;
      sv.querySelectorAll('*').forEach(el => {
        if (!(el instanceof HTMLElement) || !visible(el)) return;
        const b = el.getBoundingClientRect();
        if (b.width > 0 && b.height > 0 && (b.right > innerRight + 1 || b.left < sr.left - 1)) {
          bad.push({ cls: String(el.className || el.tagName).slice(0, 40), id: el.id || '',
            text: (el.innerText || '').slice(0, 14), left: +b.left.toFixed(1), right: +b.right.toFixed(1),
            innerRight: +innerRight.toFixed(1) });
        }
      });
      const docEl = document.documentElement;
      const ctrl = id => { const el = document.getElementById(id);
        return el ? Object.assign(R(el), { visible: visible(el) }) : null; };
      return {
        label: ${JSON.stringify(label)}, vp: { w: vw, h: innerHeight },
        doc: { cw: docEl.clientWidth, sw: docEl.scrollWidth, ch: docEl.clientHeight, sh: docEl.scrollHeight },
        settings: Object.assign(R(sv), { cw: sv.clientWidth, sw: sv.scrollWidth, innerRight: +innerRight.toFixed(1),
          maxSL: (() => { sv.scrollLeft = 99999; const m = sv.scrollLeft; sv.scrollLeft = 0; return m; })() }),
        bad: bad.slice(0, 20),
        switchUser: ctrl('switchUserSetting'), logout: ctrl('logoutUser'), userName: ctrl('userName'),
        saveUserName: ctrl('saveUserName'), settingsBtn: ctrl('settingsBtn'),
        lang: ctrl('userLocale'),
      };
    })()`);

    const measureModal = async label => ev(`(() => {
      const vw = innerWidth;
      const mo = document.querySelector('#modal');
      const sheet = document.querySelector('#form');
      const R = el => { const b = el.getBoundingClientRect();
        return { left: +b.left.toFixed(1), right: +b.right.toFixed(1), top: +b.top.toFixed(1),
                 bottom: +b.bottom.toFixed(1), width: +b.width.toFixed(1), height: +b.height.toFixed(1) }; };
      const visible = el => !!(el && el.getClientRects().length && getComputedStyle(el).display !== 'none'
        && getComputedStyle(el).visibility !== 'hidden' && !el.closest('[hidden]'));
      const sr = sheet.getBoundingClientRect();
      const bad = [];
      sheet.querySelectorAll('*').forEach(el => {
        if (!(el instanceof HTMLElement) || !visible(el)) return;
        const b = el.getBoundingClientRect();
        if (b.width > 0 && b.height > 0 && (b.right > sr.right + 1 || b.left < sr.left - 1)) {
          bad.push({ cls: String(el.className || el.tagName).slice(0, 36), id: el.id || '',
            left: +b.left.toFixed(1), right: +b.right.toFixed(1) });
        }
      });
      return {
        label: ${JSON.stringify(label)}, vp: { w: vw, h: innerHeight },
        hidden: mo.hidden, modal: R(mo), sheet: Object.assign(R(sheet), { cw: sheet.clientWidth,
          sw: sheet.scrollWidth, maxSL: (() => { sheet.scrollLeft = 99999; const m = sheet.scrollLeft; sheet.scrollLeft = 0; return m; })() }),
        body: sheet.querySelector('.sheet-body') ? R(sheet.querySelector('.sheet-body')) : null,
        titleInput: R(document.querySelector('#form input[name="title"]')),
        submit: R(document.querySelector('#form button[type="submit"]')),
        cancel: R(document.querySelector('#cancelNew')),
        bad: bad.slice(0, 12),
        doc: { cw: document.documentElement.clientWidth, sw: document.documentElement.scrollWidth },
      };
    })()`);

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
    await waitRows();

    const out = { mode: 'narrow', locales: [], shots: [] };
    const locs = ['zh-CN', 'zh-TW', 'en'];
    const widths = [[1400, 900], [900, 700], [840, 760], [700, 760], [560, 800], [480, 800], [390, 760]];
    for (const loc of locs) {
      await setLocale(loc);
      const L = { locale: loc, views: [], interactions: {} };
// 1) 各视口台账布局测量
      for (const [w, h] of widths) {
        await resetToBoard();
        await setViewport(w, h);
        await sleep(200);
        const m = await measure(`board-${loc}-${w}x${h}`);
        if (SHOT_DIR && ((loc === 'zh-CN' && [390, 480, 1400].includes(w)) || (loc === 'en' && w === 390)
                         || (loc === 'zh-TW' && w === 390))) {
          m.shot = await shot(`board-${loc}-${w}x${h}`);
          if (m.shot) out.shots.push(m.shot);
        }
        L.views.push(m);
      }

// 2) 390 下交互：切仓库 / 标签筛选 / 状态筛选 / 搜索 / 新建弹窗 / 设置 / 列表条目
      await setViewport(390, 760);
      await resetToBoard();
      const ix = {};
// 2a) 切换仓库（长仓库名）→ 标签条出现，长标签完整换行可读
      await ev(`(() => {
        const items = [...document.querySelectorAll('#projects .it')];
        const longItem = items.find(x => (x.dataset.p || '').length >= 8) || items[1];
        longItem.click();
      })()`);
      await sleep(700);
      await waitFor(`!document.querySelector('#tagSection').hidden`, 10000);
      await sleep(300);
      ix.projectSwitch = await ev(`(() => {
        const R = el => { if (!el) return null; const b = el.getBoundingClientRect();
          return { left: +b.left.toFixed(1), right: +b.right.toFixed(1), width: +b.width.toFixed(1) }; };
        const fb = document.querySelector('#filterbar');
        const tagbar = document.querySelector('#tagSection');
        const content = document.querySelector('#boardView');
        const tags = [...document.querySelectorAll('#tags .it')].map(el => {
          const b = el.getBoundingClientRect();
          const cs = getComputedStyle(el);
          const pn = el.querySelector('.pn');
          return { text: (pn ? pn.textContent : el.innerText || '').replace(/\\s+/g, ' ').trim(),
            left: +b.left.toFixed(1), right: +b.right.toFixed(1), width: +b.width.toFixed(1),
            height: +b.height.toFixed(1), sw: el.scrollWidth, cw: el.clientWidth,
            whiteSpace: cs.whiteSpace, overflow: cs.overflow,
            textSw: pn ? pn.scrollWidth : null, textCw: pn ? pn.clientWidth : null };
        });
        const cr = content.getBoundingClientRect();
        const tagBad = tags.filter(t => t.left < cr.left - 1 || t.right > cr.right + 1
          || t.sw > t.cw + 2 || (t.textSw != null && t.textSw > t.textCw + 2));
        return { filterText: fb.innerText, tagbarVisible: !tagbar.hidden,
          tagbar: R(tagbar), content: Object.assign(R(content), { cw: content.clientWidth,
            sw: content.scrollWidth, maxSL: (() => { content.scrollLeft = 99999;
              const m = content.scrollLeft; content.scrollLeft = 0; return m; })() }),
          contentCw: content.clientWidth, contentSw: content.scrollWidth,
          tags, tagBad, rowCount: document.querySelectorAll('#rows .row').length };
      })()`);
// 2b) 点击长标签筛选
      const longTagText = await ev(`(() => {
        const items = [...document.querySelectorAll('#tags .it')];
        const t = items.find(x => (x.querySelector('.pn')?.textContent || '').length >= 15) || items[1];
        if (!t) return '';
        const txt = t.querySelector('.pn')?.textContent || '';
        t.click(); return txt;
      })()`);
      await sleep(700);
      ix.tagFilter = await ev(`(() => {
        const fb = document.querySelector('#filterbar');
        const content = document.querySelector('#boardView');
        return { longTagText: ${JSON.stringify('')}, filterText: fb.innerText,
          rowCount: document.querySelectorAll('#rows .row').length,
          contentCw: content.clientWidth, contentSw: content.scrollWidth,
          fbCw: fb.clientWidth, fbSw: fb.scrollWidth,
          docCw: document.documentElement.clientWidth, docSw: document.documentElement.scrollWidth };
      })()`);
      ix.tagFilter.longTagText = longTagText;
      await ev(`(() => { const c = document.querySelector('#filterbar .clear'); if (c) c.click(); })()`);
      await sleep(600);
// 2c) 状态筛选
      await ev(`(() => {
        const st = document.querySelector('#statuses .it[data-s="closed"]');
        if (st) st.click();
      })()`);
      await sleep(700);
      ix.statusFilter = await ev(`(() => {
        const fb = document.querySelector('#filterbar');
        const rows = [...document.querySelectorAll('#rows .row')];
        const content = document.querySelector('#boardView');
        return { filterText: fb.innerText, rowCount: rows.length,
          statuses: rows.map(r => (r.querySelector('.st')?.textContent || '').trim()),
          contentCw: content.clientWidth, contentSw: content.scrollWidth,
          docCw: document.documentElement.clientWidth, docSw: document.documentElement.scrollWidth };
      })()`);
      await ev(`(() => { const all = document.querySelector('#statuses .it[data-s=""]'); if (all) all.click(); })()`);
      await sleep(600);
// 2d) 搜索（有效词 + 超长无空格词）
      await ev(`(() => {
        const q = document.querySelector('#q');
        q.value = 'LongUnbroken';
        q.dispatchEvent(new Event('input', {bubbles: true}));
      })()`);
      await sleep(900);
      ix.search = await ev(`(() => {
        const q = document.querySelector('#q');
        const fb = document.querySelector('#filterbar');
        return { query: q.value, filterText: fb.innerText,
          rowCount: document.querySelectorAll('#rows .row').length,
          emptyHidden: document.querySelector('#empty').hidden,
          contentCw: document.querySelector('#boardView').clientWidth,
          contentSw: document.querySelector('#boardView').scrollWidth,
          fbCw: fb.clientWidth, fbSw: fb.scrollWidth,
          docCw: document.documentElement.clientWidth, docSw: document.documentElement.scrollWidth,
          qRect: (() => { const b = q.getBoundingClientRect(); return { left: b.left, right: b.right, width: b.width }; })() };
      })()`);
      await ev(`(() => {
        const q = document.querySelector('#q');
        q.value = 'SearchQueryWithoutAnySpaces' + 'Q'.repeat(70);
        q.dispatchEvent(new Event('input', {bubbles: true}));
      })()`);
      await sleep(900);
      ix.searchLong = await ev(`(() => {
        const fb = document.querySelector('#filterbar');
        const content = document.querySelector('#boardView');
        return { filterText: fb.innerText, rowCount: document.querySelectorAll('#rows .row').length,
          contentCw: content.clientWidth, contentSw: content.scrollWidth,
          fbCw: fb.clientWidth, fbSw: fb.scrollWidth,
          docCw: document.documentElement.clientWidth, docSw: document.documentElement.scrollWidth };
      })()`);
      await ev(`(() => {
        const q = document.querySelector('#q');
        const qc = document.querySelector('#qClear');
        q.value = ''; q.dispatchEvent(new Event('input', {bubbles: true}));
        if (qc && !qc.hidden) qc.click();
      })()`);
      await sleep(700);
// 2e) 新建卡片弹窗
      await ev(`document.querySelector('#newBtn').click()`);
      await waitFor(`!document.querySelector('#modal').hidden`, 5000);
      await sleep(450);
      ix.newModal = await measureModal('newModal-390');
      ix.newModal.titleInputValue = await ev(`document.querySelector('#form input[name="title"]').value`);
      await ev(`document.querySelector('#cancelNew').click()`);
      await sleep(350);
      ix.newModalClosed = await ev(`document.querySelector('#modal').hidden`);
// 2f) 设置页
      await ev(`document.querySelector('#settingsBtn').click()`);
      await waitFor(`!document.querySelector('#settingsView').hidden`, 5000);
      await sleep(500);
      ix.settings = await measureSettings('settings-390');
      if (SHOT_DIR && loc === 'zh-CN') {
        const sp = await shot(`settings-${loc}-390x760`);
        if (sp) out.shots.push(sp);
      }
      await ev(`document.querySelector('.tabs button[data-view="board"]').click()`);
      await sleep(400);
// 2g) 列表条目点击 → 详情普通 / 宽模式（长标题/长评论文档）
      await resetToBoard();
      const rowIndex = await ev(`(() => {
        const rows = [...document.querySelectorAll('#rows .row')];
        let idx = rows.findIndex(r => (r.querySelector('.title')?.textContent || '').startsWith('LongUnbroken')
          || (r.querySelector('.title')?.textContent || '').length > 30);
        if (idx < 0) idx = 0;
        rows[idx].click();
        return idx;
      })()`);
      await waitFor(`!!document.querySelector('#detail') && !document.querySelector('#detail').hidden`, 10000);
      await sleep(500);
// 展开更新表单（默认收起）以检查表单 / 日期占位
      await ev(`(() => {
        const card = document.querySelector('#detail .card[data-sec="update"]');
        if (card && card.classList.contains('collapsed')) {
          card.querySelector('.cttitle')?.click();
        }
      })()`);
      await sleep(500);
      ix.detail390 = await measureDetail(`detail-${loc}-390x760`);
      if (SHOT_DIR && (loc === 'zh-CN' || loc === 'en')) {
        const p1 = await shot(`detail-${loc}-390x760`);
        if (p1) out.shots.push(p1);
      }
      await setWide(true);
      await sleep(350);
      ix.detail390Wide = await measureDetail(`detail-${loc}-390x760-wide`);
      if (SHOT_DIR && loc === 'zh-CN') {
        const p2 = await shot(`detail-${loc}-390x760-wide`);
        if (p2) out.shots.push(p2);
      }
      await setWide(false);
// 480 下详情普通 / 宽
      await setViewport(480, 800);
      await sleep(350);
      ix.detail480 = await measureDetail(`detail-${loc}-480x800`);
      await setWide(true);
      await sleep(350);
      ix.detail480Wide = await measureDetail(`detail-${loc}-480x800-wide`);
      await setWide(false);
      ix.rowIndex = rowIndex;
// 关闭详情，测垂直滚动 + 480 下新建弹窗 / 设置
      await ev(`document.querySelector('#detail .x').click()`);
      await sleep(350);
      await setViewport(390, 760);
      await sleep(250);
      ix.verticalScroll = await ev(`(() => {
        const c = document.querySelector('#boardView');
        c.scrollTop = 0;
        const before = c.scrollTop;
        const sh = c.scrollHeight, ch = c.clientHeight;
        c.scrollTop = sh;
        const after = c.scrollTop;
        const foot = document.querySelector('#foot').getBoundingClientRect();
        const res = { before, after, sh, ch, canScroll: sh > ch + 2,
          footVisible: foot.top >= -1 && foot.bottom <= innerHeight + 1 };
        c.scrollTop = 0;
        return res;
      })()`);
      await setViewport(480, 800);
      await sleep(300);
      if (loc === 'zh-CN') {
        await ev(`document.querySelector('#newBtn').click()`);
        await waitFor(`!document.querySelector('#modal').hidden`, 5000);
        await sleep(400);
        ix.newModal480 = await measureModal('newModal-480');
        await ev(`document.querySelector('#cancelNew').click()`);
        await sleep(300);
        await ev(`document.querySelector('#settingsBtn').click()`);
        await waitFor(`!document.querySelector('#settingsView').hidden`, 5000);
        await sleep(450);
        ix.settings480 = await measureSettings('settings-480');
        await ev(`document.querySelector('.tabs button[data-view="board"]').click()`);
        await sleep(300);
        const m480 = await measure('board-zh-CN-480x800-interact');
        if (SHOT_DIR) { const p3 = await shot('board-zh-CN-480x800-interact'); if (p3) out.shots.push(p3); }
        L.views.push(m480);
      }
      L.interactions = ix;
      out.locales.push(L);
    }
    console.log(JSON.stringify(out));
  } finally {
    try { if (ws) ws.close(); } catch (e) {}
    try { edge.kill(); } catch (e) {}
  }
})().catch(e => { console.error(e && e.stack || String(e)); process.exit(1); });
