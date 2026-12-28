const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const URL = process.env.KESTREL_URL || 'http://127.0.0.1:8000/';
(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  for (const spec of [
    { name: 'readme_1024', width: 1024, height: 768, dsf: 1, mobile: true },
    { name: 'readme_1200', width: 1200, height: 900, dsf: 1, mobile: false },
  ]) {
    const context = await browser.newContext({ viewport: { width: spec.width, height: spec.height }, deviceScaleFactor: spec.dsf, isMobile: spec.mobile, hasTouch: spec.mobile });
    const page = await context.newPage();
    await page.goto(URL, { waitUntil: 'domcontentloaded' });
    await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForSelector('.media-column.video-live', { timeout: 15000 });
    await page.waitForTimeout(1200);
    const info = await page.evaluate(() => {
      const feed = document.querySelector('.video-feed').getBoundingClientRect();
      const ax = document.querySelector('.axis-box').getBoundingClientRect();
      return {
        natural: [document.querySelector('.video-feed').naturalWidth, document.querySelector('.video-feed').naturalHeight],
        feedRect: [Math.round(feed.x), Math.round(feed.y), Math.round(feed.width), Math.round(feed.height)],
        axisRect: [Math.round(ax.x), Math.round(ax.y), Math.round(ax.width), Math.round(ax.height)],
        status: document.querySelector('.status-overlay').innerText.replace(/\n+/g, ' | '),
      };
    });
    console.log(spec.name, JSON.stringify(info));
    await page.screenshot({ path: `${spec.name}_closed.png` });
    await page.locator('#controls-toggle').click();
    await page.waitForTimeout(500);
    await page.screenshot({ path: `${spec.name}_open.png` });
    await context.close();
  }
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
