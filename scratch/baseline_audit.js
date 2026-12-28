const { chromium } = require('playwright-core');

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const URL = 'http://localhost:8001/';

const sizes = [
  { name: 'phone', width: 390, height: 844, mobile: true },
  { name: 'phone-landscape', width: 844, height: 390, mobile: true },
  { name: 'tablet-portrait', width: 768, height: 1024, mobile: true },
  { name: 'tablet-landscape', width: 1024, height: 768, mobile: true },
  { name: 'desktop', width: 1440, height: 900, mobile: false },
];

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  for (const size of sizes) {
    const context = await browser.newContext({
      viewport: { width: size.width, height: size.height },
      deviceScaleFactor: size.mobile ? 2 : 1,
      isMobile: size.mobile,
      hasTouch: size.mobile,
    });
    const page = await context.newPage();
    await page.goto(URL, { waitUntil: 'domcontentloaded' });
    await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(1500);
    const metrics = await page.evaluate(() => {
      const rect = (sel) => {
        const el = document.querySelector(sel);
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) };
      };
      const img = document.querySelector('img[src="/mjpeg"]');
      const buttons = [...document.querySelectorAll('button')].map((b) => {
        const r = b.getBoundingClientRect();
        return {
          text: (b.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 24),
          vis: r.width > 0 && r.height > 0 && r.right > 0 && r.left < innerWidth && r.bottom > 0 && r.top < innerHeight,
          x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height),
        };
      });
      return {
        innerWidth, innerHeight,
        scrollWidth: document.documentElement.scrollWidth,
        scrollHeight: document.documentElement.scrollHeight,
        media: rect('.media-column'),
        img: img ? { ...rect('img[src="/mjpeg"]'), nw: img.naturalWidth, nh: img.naturalHeight } : null,
        axis: rect('.axis-box'),
        axisPair: rect('.axis-pair'),
        status: rect('.status-overlay'),
        buttons,
      };
    });
    const visButtons = metrics.buttons.filter((b) => b.vis).map((b) => b.text);
    console.log(`\n=== ${size.name} ${size.width}x${size.height} ===`);
    console.log('scroll:', metrics.scrollWidth, 'x', metrics.scrollHeight, 'inner:', metrics.innerWidth, 'x', metrics.innerHeight);
    console.log('media:', JSON.stringify(metrics.media), 'img:', JSON.stringify(metrics.img), 'axis:', JSON.stringify(metrics.axis));
    console.log('visible buttons:', JSON.stringify(visButtons));
    await page.screenshot({ path: `baseline_${size.name}.png`, fullPage: false });
    await context.close();
  }
  await browser.close();
})().catch((err) => { console.error(err); process.exit(1); });
