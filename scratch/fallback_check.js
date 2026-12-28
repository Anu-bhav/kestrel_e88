const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const context = await browser.newContext({ viewport: { width: 844, height: 390 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 });
  const page = await context.newPage();
  await page.goto('http://localhost:8001/', { waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(1200);
  const info = await page.evaluate(() => {
    const media = document.querySelector('.media-column');
    const ph = document.querySelector('.video-placeholder');
    const feed = document.querySelector('.video-feed');
    return {
      live: media.classList.contains('video-live'),
      placeholderOpacity: getComputedStyle(ph).opacity,
      feedOpacity: getComputedStyle(feed).opacity,
      status: document.querySelector('.status-overlay').innerText.replace(/\n+/g, ' | '),
    };
  });
  console.log('fallback:', JSON.stringify(info));
  await page.screenshot({ path: 'landscape_fallback.png' });
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
