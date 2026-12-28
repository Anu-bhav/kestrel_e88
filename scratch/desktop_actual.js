const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const URL = process.env.KESTREL_URL || 'http://127.0.0.1:8000/';
(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const context = await browser.newContext({ viewport: { width: 2560, height: 1438 }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  await page.goto(URL, { waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
  await page.waitForSelector('.media-column.video-live', { timeout: 15000 });
  await page.waitForTimeout(1500);
  const info = await page.evaluate(() => {
    const rect = (sel) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) };
    };
    const feed = document.querySelector('.video-feed');
    return {
      inner: [innerWidth, innerHeight],
      scroll: [document.documentElement.scrollWidth, document.documentElement.scrollHeight],
      media: rect('.media-column'),
      feedRect: rect('.video-feed'),
      natural: [feed.naturalWidth, feed.naturalHeight],
      status: rect('.status-overlay'),
      statusText: document.querySelector('.status-overlay').innerText.replace(/\n+/g, ' | '),
      axisPair: rect('.axis-pair'),
      axisBox: rect('.axis-box'),
      readout: rect('.axes-readout'),
      handle: rect('.controls-handle'),
      brandFont: getComputedStyle(document.querySelector('.brand')).fontSize,
      pillFont: getComputedStyle(document.querySelector('.status-pill')).fontSize,
    };
  });
  console.log(JSON.stringify(info, null, 1));
  await page.screenshot({ path: 'actual_desktop_2560_closed.png' });
  await page.locator('#controls-toggle').click();
  await page.waitForTimeout(500);
  await page.screenshot({ path: 'actual_desktop_2560_open.png' });
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
