const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const URL = (process.env.KESTREL_URL || 'http://localhost:8001').replace(/\/$/, '') + '/';

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const context = await browser.newContext({ viewport: { width: 844, height: 390 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto(URL, { waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(1000);
  await page.locator('#controls-toggle').click();
  await page.waitForTimeout(450);
  const styles = await page.evaluate(() => {
    const btns = [...document.querySelectorAll('.segmented .q-btn')];
    return btns.map((b) => {
      const cs = getComputedStyle(b);
      const content = b.querySelector('.q-btn__content');
      const r = b.getBoundingClientRect();
      return {
        text: b.innerText.trim(),
        pressed: b.getAttribute('aria-pressed'),
        cls: b.className,
        color: cs.color,
        contentColor: content ? getComputedStyle(content).color : null,
        boxShadow: cs.boxShadow.slice(0, 90),
        bg: cs.backgroundColor,
        h: Math.round(r.height),
      };
    });
  });
  console.log('segments:', JSON.stringify(styles, null, 1));
  await page.screenshot({ path: 'landscape_open_v2.png' });
  const handle = await page.evaluate(() => {
    const r = document.getElementById('controls-toggle').getBoundingClientRect();
    return { x: r.x, y: r.y, w: r.width, h: r.height };
  });
  console.log('handle:', JSON.stringify(handle), 'errors:', JSON.stringify(errors));
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
