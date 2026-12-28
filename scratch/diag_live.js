const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const context = await browser.newContext({ viewport: { width: 1680, height: 980 } });
  const page = await context.newPage();
  await page.goto('http://localhost:8001/', { waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
  await page.waitForSelector('.media-column.video-live', { timeout: 10000 });
  const sample = () => page.evaluate(() => {
    const media = document.querySelector('.media-column');
    const ph = document.querySelector('.video-placeholder');
    const feed = document.querySelector('.video-feed');
    return {
      t: Math.round(performance.now()),
      live: media.classList.contains('video-live'),
      cls: media.className,
      ph: getComputedStyle(ph).opacity,
      feed: getComputedStyle(feed).opacity,
      samePh: ph === document.querySelector('.video-placeholder'),
    };
  });
  for (let i = 0; i < 12; i++) {
    console.log(JSON.stringify(await sample()));
    await page.waitForTimeout(80);
  }
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
