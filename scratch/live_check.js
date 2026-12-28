const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const URL = (process.env.KESTREL_URL || 'http://localhost:8001').replace(/\/$/, '') + '/';

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  for (const size of [
    { name: 'phone-landscape', width: 844, height: 390, mobile: true, dsf: 2 },
    { name: 'tablet-landscape', width: 1024, height: 768, mobile: true, dsf: 2 },
    { name: 'desktop-wide', width: 1600, height: 900, mobile: false, dsf: 1 },
  ]) {
    const context = await browser.newContext({ viewport: { width: size.width, height: size.height }, isMobile: size.mobile, hasTouch: size.mobile, deviceScaleFactor: size.dsf });
    const page = await context.newPage();
    await page.goto(URL, { waitUntil: 'domcontentloaded' });
    await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForSelector('.media-column.video-live', { timeout: 15000 });
    await page.waitForTimeout(700);
    const info = await page.evaluate(() => {
      const media = document.querySelector('.media-column');
      const ph = document.querySelector('.video-placeholder');
      const feed = document.querySelector('.video-feed');
      const status = document.querySelector('.status-overlay').innerText.replace(/\n+/g, ' | ');
      return {
        live: media.classList.contains('video-live'),
        placeholderOpacity: getComputedStyle(ph).opacity,
        feedOpacity: getComputedStyle(feed).opacity,
        natural: [feed.naturalWidth, feed.naturalHeight],
        feedFit: getComputedStyle(feed).objectFit,
        feedFilter: getComputedStyle(feed).filter,
        status,
      };
    });
    console.log(size.name, JSON.stringify(info));
    await page.screenshot({ path: `live_${size.name}.png` });
    await context.close();
  }
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
