const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const URL = process.env.KESTREL_URL || 'http://127.0.0.1:8000/';
(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const context = await browser.newContext({ viewport: { width: 1600, height: 900 }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto(URL, { waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
  await page.waitForSelector('.media-column.video-live', { timeout: 15000 });
  await page.waitForTimeout(1600);
  const info = await page.evaluate(() => {
    const feed = document.querySelector('.video-feed');
    const media = document.querySelector('.media-column');
    return {
      live: media.classList.contains('video-live'),
      feedFit: getComputedStyle(feed).objectFit,
      natural: [feed.naturalWidth, feed.naturalHeight],
      status: document.querySelector('.status-overlay').innerText.replace(/\n+/g, ' | '),
      brandFont: getComputedStyle(document.querySelector('.brand')).fontSize,
    };
  });
  console.log(JSON.stringify(info), 'errors:', JSON.stringify(errors));
  await page.screenshot({ path: 'readme_final_closed.png' });
  await page.locator('#controls-toggle').click();
  await page.waitForTimeout(600);
  await page.mouse.move(800, 450);
  await page.waitForTimeout(250);
  await page.screenshot({ path: 'readme_final_open.png' });
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
