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
  { name: 'small-phone-landscape', width: 667, height: 375, mobile: true, dsf: 2 },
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

    const info = await page.evaluate(() => {
      const rect = (el) => {
        const r = el.getBoundingClientRect();
        return { l: Math.round(r.left), r: Math.round(r.right), t: Math.round(r.top), b: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height) };
      };
      const vw = innerWidth;
      const axis = document.querySelector('.axis-overlay');
      const axisPair = document.querySelector('.axis-pair');
      const boxes = [...document.querySelectorAll('.axis-box')];
      const readout = document.querySelector('.axes-readout');
      const left = document.querySelector('.status-left');
      const right = document.querySelector('.status-right');
      const boxesR = boxes.map(rect);
      const axisDisplay = getComputedStyle(axis).display;
      const rRect = getComputedStyle(readout).display === 'none' ? null : rect(readout);
      const lR = rect(left);
      const rR = rect(right);
      return {
        scroll: [document.documentElement.scrollWidth, document.documentElement.scrollHeight],
        live: document.querySelector('.media-column').classList.contains('video-live'),
        axisDisplay,
        axisCenterOffset: axisDisplay === 'none' ? null : Math.round(rect(axisPair).l + rect(axisPair).w / 2 - vw / 2),
        boxRects: boxesR,
        boxesMidOffset: boxesR.length === 2 ? Math.round((boxesR[0].l + boxesR[0].r) / 2 + (boxesR[1].l + boxesR[1].r) / 2 - vw) : null,
        boxSize: boxesR[0] ? boxesR[0].w : null,
        readout: rRect,
        readoutCenterOffset: rRect ? Math.round((rRect.l + rRect.r) / 2 - vw / 2) : null,
        readoutOverlapLeft: rRect ? rRect.l < lR.r && rRect.r > lR.l && rRect.t < lR.b && rRect.b > lR.t : null,
        readoutOverlapRight: rRect ? rRect.l < rR.r && rRect.r > rR.l && rRect.t < rR.b && rRect.b > rR.t : null,
        statusOpacity: getComputedStyle(document.querySelector('.status-overlay')).opacity,
        axisOpacity: getComputedStyle(axis).opacity,
        readoutOpacity: getComputedStyle(readout).opacity,
        handleOpacity: getComputedStyle(document.querySelector('.controls-handle')).opacity,
      };
    });
    console.log(vp.name, JSON.stringify(info), 'errors:', JSON.stringify(errors));
    await page.screenshot({ path: `center_${vp.name}.png` });
    await context.close();
  }
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
