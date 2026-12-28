const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const URL = (process.env.KESTREL_URL || 'http://127.0.0.1:8000').replace(/\/$/, '') + '/';

const VIEWPORTS = [
  { name: 'desktop-2560', width: 2560, height: 1438, mobile: false, dsf: 1 },
  { name: 'desktop-1920', width: 1920, height: 1080, mobile: false, dsf: 1 },
  { name: 'laptop-1440', width: 1440, height: 900, mobile: false, dsf: 1 },
  { name: 'laptop-1366', width: 1366, height: 768, mobile: false, dsf: 1 },
  { name: 'tablet-landscape', width: 1024, height: 768, mobile: true, dsf: 2 },
  { name: 'tablet-portrait', width: 768, height: 1024, mobile: true, dsf: 2 },
  { name: 'phone-landscape', width: 844, height: 390, mobile: true, dsf: 2 },
  { name: 'phone-portrait', width: 390, height: 844, mobile: true, dsf: 2 },
];

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const only = process.env.ONLY ? process.env.ONLY.split(',') : null;
  for (const vp of VIEWPORTS) {
    if (only && !only.includes(vp.name)) continue;
    const context = await browser.newContext({
      viewport: { width: vp.width, height: vp.height },
      isMobile: vp.mobile,
      hasTouch: vp.mobile,
      deviceScaleFactor: vp.dsf,
    });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto(URL, { waitUntil: 'domcontentloaded' });
    await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForSelector('.media-column.video-live', { timeout: 15000 }).catch(() => {});
    await page.waitForTimeout(900);

    const closed = await page.evaluate(() => {
      const rect = (sel) => {
        const el = document.querySelector(sel);
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)];
      };
      const fs = (sel) => {
        const el = document.querySelector(sel);
        return el ? Math.round(parseFloat(getComputedStyle(el).fontSize) * 10) / 10 : null;
      };
      const feed = document.querySelector('.video-feed');
      return {
        scroll: [document.documentElement.scrollWidth, document.documentElement.scrollHeight],
        live: document.querySelector('.media-column').classList.contains('video-live'),
        feedFit: getComputedStyle(feed).objectFit,
        feedRect: rect('.video-feed'),
        brand: fs('.brand'),
        pill: fs('.status-pill'),
        axisBox: rect('.axis-box'),
        caption: fs('.axis-caption'),
        readout: fs('.axes-readout'),
        handle: rect('.controls-handle'),
        handleLabel: fs('.handle-label'),
      };
    });
    await page.screenshot({ path: `adapt_${vp.name}_closed.png` });

    await page.locator('#controls-toggle').click();
    await page.waitForTimeout(500);
    const open = await page.evaluate(() => {
      const panel = document.getElementById('controls-panel');
      const r = panel.getBoundingClientRect();
      const btn = panel.querySelector('.ctl-btn');
      const toggle = panel.querySelector('.segmented .q-btn');
      const title = panel.querySelector('.panel-title');
      const close = panel.querySelector('.panel-close');
      const rr = btn.getBoundingClientRect();
      return {
        panel: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)],
        panelScroll: [panel.scrollHeight, panel.clientHeight],
        btn: [Math.round(rr.width), Math.round(rr.height)],
        btnFont: Math.round(parseFloat(getComputedStyle(btn).fontSize) * 10) / 10,
        toggleH: Math.round(toggle.getBoundingClientRect().height),
        toggleFont: Math.round(parseFloat(getComputedStyle(toggle).fontSize) * 10) / 10,
        titleFont: Math.round(parseFloat(getComputedStyle(title).fontSize) * 10) / 10,
        close: [Math.round(close.getBoundingClientRect().width), Math.round(close.getBoundingClientRect().height)],
      };
    });
    await page.screenshot({ path: `adapt_${vp.name}_open.png` });
    console.log(vp.name, '\n  closed', JSON.stringify(closed), '\n  open  ', JSON.stringify(open), '\n  errors', JSON.stringify(errors));
    await context.close();
  }
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
