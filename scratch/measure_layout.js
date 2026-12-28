const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const URL = 'http://127.0.0.1:8000/';
const VPS = [
  [2560, 1438], [1920, 1080], [1440, 900], [1100, 700],
  [1024, 768], [900, 700], [844, 390], [768, 1024], [700, 1000], [600, 960], [390, 844],
];
(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  for (const [w, h] of VPS) {
    const context = await browser.newContext({ viewport: { width: w, height: h } });
    const page = await context.newPage();
    await page.goto(URL, { waitUntil: 'domcontentloaded' });
    await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(400);
    const m = await page.evaluate(() => {
      const r = (el) => { const b = el.getBoundingClientRect(); return { l: Math.round(b.left), r: Math.round(b.right), t: Math.round(b.top), b: Math.round(b.bottom), w: Math.round(b.width), h: Math.round(b.height) }; };
      const caps = [...document.querySelectorAll('.axis-caption')];
      const units = [...document.querySelectorAll('.axis-unit')];
      const left = document.querySelector('.status-left');
      const right = document.querySelector('.status-right');
      const pills = [...document.querySelectorAll('.status-pill')];
      const readout = document.querySelector('.axes-readout');
      return {
        leftR: Math.round(r(left).r),
        rightL: Math.round(r(right).l),
        rightT: r(right).t, rightB: r(right).b,
        pillH: Math.round(r(pills[0]).h),
        capFont: getComputedStyle(caps[0]).fontSize,
        capFontFamily: getComputedStyle(caps[0]).fontFamily.slice(0, 30),
        capW: caps.map((c) => Math.round(c.getBoundingClientRect().width)),
        unitW: units.map((u) => Math.round(u.getBoundingClientRect().width)),
        readout: readout ? r(readout) : null,
        readoutDisplay: readout ? getComputedStyle(readout).display : null,
      };
    });
    const gap = m.rightL - m.leftR;
    // width of readout if moved to top centre
    console.log(`${w}x${h}`, JSON.stringify({ ...m, gap }));
    await context.close();
  }
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
