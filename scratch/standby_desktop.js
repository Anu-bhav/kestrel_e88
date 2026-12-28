const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const URL = (process.env.KESTREL_URL || 'http://localhost:8001').replace(/\/$/, '') + '/';

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  for (const spec of [
    { name: 'standby-2560', width: 2560, height: 1438 },
    { name: 'standby-1920', width: 1920, height: 1080 },
    { name: 'standby-phone-landscape', width: 844, height: 390, mobile: true, dsf: 2 },
  ]) {
    const context = await browser.newContext({
      viewport: { width: spec.width, height: spec.height },
      isMobile: !!spec.mobile,
      hasTouch: !!spec.mobile,
      deviceScaleFactor: spec.dsf || 1,
    });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto(URL, { waitUntil: 'domcontentloaded' });
    await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(1000);
    const info = await page.evaluate(() => {
      const media = document.querySelector('.media-column');
      const ph = document.querySelector('.video-placeholder');
      const feed = document.querySelector('.video-feed');
      return {
        live: media.classList.contains('video-live'),
        placeholderOpacity: getComputedStyle(ph).opacity,
        placeholderFit: getComputedStyle(ph).objectFit,
        feedOpacity: getComputedStyle(feed).opacity,
        status: document.querySelector('.status-overlay').innerText.replace(/\n+/g, ' | '),
      };
    });
    console.log(spec.name, JSON.stringify(info), 'errors:', JSON.stringify(errors));
    await page.screenshot({ path: `${spec.name}.png` });
    await page.locator('#controls-toggle').click();
    await page.waitForTimeout(450);
    await page.screenshot({ path: `${spec.name}_open.png` });
    await context.close();
  }
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
