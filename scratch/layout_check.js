const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const page = await (await browser.newContext({ viewport: { width: 1680, height: 980 } })).newPage();
  await page.goto('http://localhost:8001/', { waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(1500);
  const info = await page.evaluate(() => {
    const rect = (el) => {
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { top: Math.round(r.top), bottom: Math.round(r.bottom), left: Math.round(r.left), width: Math.round(r.width), height: Math.round(r.height) };
    };
    const img = document.querySelector('img[src="/mjpeg"]');
    const axis = document.querySelector('.axis-pair');
    const boxes = document.querySelectorAll('.axis-box');
    const col = img ? img.parentElement : null;
    const row = col ? col.parentElement : null;
    return {
      viewport: { w: innerWidth, h: innerHeight },
      body: { scrollHeight: document.body.scrollHeight, clientHeight: document.body.clientHeight },
      html: { scrollHeight: document.documentElement.scrollHeight },
      niceguiContent: rect(document.querySelector('.nicegui-content')),
      niceguiContentStyle: (() => { const el = document.querySelector('.nicegui-content'); if (!el) return null; const s = getComputedStyle(el); return { height: s.height, padding: s.padding, overflow: s.overflow, display: s.display }; })(),
      row: rect(row),
      rowStyle: row ? (() => { const s = getComputedStyle(row); return { height: s.height, display: s.display, overflow: s.overflow }; })() : null,
      leftCol: rect(col),
      leftColStyle: col ? (() => { const s = getComputedStyle(col); return { height: s.height, overflow: s.overflow, minHeight: s.minHeight, display: s.display }; })() : null,
      img: rect(img),
      imgStyle: img ? (() => { const s = getComputedStyle(img); return { height: s.height, minHeight: s.minHeight, flex: s.flex, objectFit: s.objectFit }; })() : null,
      axis: rect(axis),
      axesLabel: rect(document.querySelector('.axis-box').closest('.axis-pair').nextElementSibling),
      boxRects: Array.from(boxes).map(rect),
      visibleBoxes: Array.from(boxes).filter((b) => { const r = b.getBoundingClientRect(); return r.bottom <= innerHeight && r.top >= 0 && r.width > 0; }).length,
    };
  });
  console.log(JSON.stringify(info, null, 2));
  await browser.close();
})();
